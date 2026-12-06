"""A change of a project's briefing texts reaches another owner's agent as its owner chose
(docs/api.md §6.28 "Another owner's agent", §6.3 `project_texts`).

Around each change of a project text, or of an account text of the project's owner, the hub
compares, for every agent of another owner in each project the text reaches, the layers it
received before with those it receives after (`briefing_layers.current`, the function the
resume reads). For each layer that changed:

- `consent_at_join` (the default): the change applies at once, and the hub files the agent's
  owner one notice (`info`, `seen`, `filed_by: hub`) with the old and the new text. A further
  change of the same layer before it is seen updates that notice.
- `consent_per_change`: the agent keeps the version it had (`briefing_hold`) and the hub files a
  `consent` request with both texts; `go` gives it the new one, `no` keeps the old one until
  the next change, and a further change withdraws the open request (`superseded`) and files a
  new one.

The membership's own briefing keeps its consent per change of §6.2 (`foreign_agent`), and an
agent of the project's owner gets every change at once and files nothing. Not built here: a
transfer of the project, which §6.28 counts as a change of every layer it swaps.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import briefing_layers, clock, namespace, proposals
from maity_hub import tables as t
from maity_hub.briefing_layers import HELD_LAYERS, Source

CONSENT = "briefing_layer"
NOTICE = "briefing_notice"
SUMMARY_CAP = 16384  # characters, the Markdown cap (§1.7)
NAMES = {
    "guide_trust": "trust guide",
    "guide_role": "role guide",
    "owner_global": "global",
    "role": "role",
    "project": "project",
}

Snapshot = dict[tuple[str, int], dict[str, Source]]


def _foreign_rows(conn: Connection, project: Any) -> tuple[Any, list[Any], dict[str, Any]]:
    rows = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.membership.c.agent_id.is_not(None),
        )
    ).all()
    agents = briefing_layers.agents(conn, [r.agent_id for r in rows])
    ctx = briefing_layers.context(conn, project)
    foreign = [
        r
        for r in rows
        if briefing_layers.foreign(
            ctx, agents[r.agent_id].owner_id if r.agent_id in agents else None
        )
    ]
    return ctx, foreign, agents


def snapshot(conn: Connection, project_ids: list[str]) -> Snapshot:
    """The held layers' sources of every other owner's agent in the projects, as they apply
    now, before any hold: what a change is compared against."""
    found: Snapshot = {}
    for project_id in project_ids:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        ctx, rows, agents = _foreign_rows(conn, project)
        for row in rows:
            now = briefing_layers.current(ctx, row, agents.get(row.agent_id))
            found[(project_id, row.id)] = {k: v for k, v in now.items() if k in HELD_LAYERS}
    return found


def after(conn: Connection, before: Snapshot) -> int:
    """File what each changed layer of `before`'s agents needs; returns how many layers."""
    filed = 0
    for project_id in sorted({p for p, _ in before}):
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        ctx, rows, agents = _foreign_rows(conn, project)
        for row in rows:
            old = before.get((project_id, row.id))
            if old is None:
                continue
            agent = agents[row.agent_id]
            new = briefing_layers.current(ctx, row, agent)
            for layer in HELD_LAYERS:
                was, now = old.get(layer), new.get(layer)
                if (was.key if was else None) == (now.key if now else None):
                    continue
                _changed(conn, ctx, row, agent, layer, was, now)
                filed += 1
    return filed


def _quote(source: Source | None) -> str:
    if source is None:
        return "(no text)"
    head = f"version {source.version}" if source.version is not None else "the hub's default"
    return f"({head})\n" + "\n".join(f"> {line}" for line in source.markdown.splitlines())


def _summary(was: Source | None, now: Source | None, note: str) -> str:
    """The old and the new text, each cut so that the whole stays within the cap."""
    room = (SUMMARY_CAP - len(note) - 64) // 2
    old, new = _quote(was), _quote(now)
    cut = "\n… (cut)"
    if len(old) > room:
        old = old[: room - len(cut)] + cut
    if len(new) > room:
        new = new[: room - len(cut)] + cut
    return f"{note}\n\nBefore:\n{old}\n\nNow:\n{new}"


def _open(conn: Connection, kind: str, membership_id: int, layer: str) -> list[Any]:
    rows = conn.execute(
        select(t.request).where(
            t.request.c.status == "open",
            t.request.c.personal.is_(True),
            t.request.c.filed_by == "hub",
            t.request.c.asked_by == membership_id,
        )
    ).all()
    return [
        r
        for r in rows
        if (r.proposal or {}).get("kind") == kind and (r.proposal or {}).get("layer") == layer
    ]


def _title(conn: Connection, project: Any, layer: str, agent_id: str) -> str:
    handle = conn.execute(
        select(t.agent_profile.c.handle).where(t.agent_profile.c.id == agent_id)
    ).scalar_one()
    return f"{namespace.full_name(conn, project)} changed the {NAMES[layer]} briefing of {handle}"


def _changed(
    conn: Connection,
    ctx: briefing_layers.Context,
    row: Any,
    agent: Any,
    layer: str,
    was: Source | None,
    now: Source | None,
) -> None:
    project = ctx.project
    from maity_hub.routes.requests import close_request, file_hub_notice

    title = _title(conn, project, layer, row.agent_id)
    proposal = {
        "membership": row.id,
        "layer": layer,
        "version": now.version if now is not None else None,
    }
    if agent.project_texts != "consent_per_change":
        notices = _open(conn, NOTICE, row.id, layer)
        if notices:  # a further change before it is seen updates it (§6.28)
            first = notices[0]
            kept = first.proposal or {}
            summary = _summary(
                _from_proposal(kept.get("before")), now, "The change applies already."
            )
            conn.execute(
                update(t.request)
                .where(t.request.c.id == first.id)
                .values(
                    summary=summary,
                    proposal={**kept, "version": proposal["version"]},
                )
            )
            return
        file_hub_notice(
            conn,
            project.id,
            row.id,
            row.agent_id,
            title,
            _summary(was, now, "The change applies already."),
            proposal={"kind": NOTICE, **proposal, "before": _to_proposal(was)},
        )
        return
    hold = conn.execute(
        select(t.briefing_hold).where(
            t.briefing_hold.c.membership_id == row.id, t.briefing_hold.c.layer == layer
        )
    ).first()
    for older in _open(conn, CONSENT, row.id, layer):
        close_request(conn, older.id, "withdrawn", None, reason="superseded")
    kept = briefing_layers.kept(conn, ctx, row, agent, hold) if hold is not None else was
    request_id = file_hub_notice(
        conn,
        project.id,
        row.id,
        row.agent_id,
        title,
        _summary(kept, now, "Your agent keeps the version before until you answer go."),
        proposal={"kind": CONSENT, **proposal},
        consent=True,
    )
    if hold is None:
        text = was.text if was is not None else None
        conn.execute(
            insert(t.briefing_hold).values(
                membership_id=row.id,
                layer=layer,
                scope=text.scope if text is not None else (was.scope if was else None),
                scope_id=text.scope_id if text is not None else None,
                path=text.path if text is not None else None,
                version=text.version if text is not None else None,
                request_id=request_id,
                created_at=clock.now(),
            )
        )
    else:
        conn.execute(
            update(t.briefing_hold)
            .where(t.briefing_hold.c.membership_id == row.id, t.briefing_hold.c.layer == layer)
            .values(request_id=request_id)
        )


def _to_proposal(source: Source | None) -> dict[str, Any] | None:
    """The text a notice started from, kept so a later update still shows it as before."""
    if source is None:
        return None
    return {"markdown": source.markdown, "version": source.version, "scope": source.scope}


def _from_proposal(value: Any) -> Source | None:
    if not isinstance(value, dict) or not isinstance(value.get("markdown"), str):
        return None
    return Source(value.get("scope") or "hub", value["markdown"], version=value.get("version"))


def _settle_consent(conn: Connection, s: proposals.Settlement) -> None:
    """`go` gives the agent the text the request was filed for; `no` keeps the old one until
    the next change; a withdrawal (superseded by a newer change, the member removed) leaves the
    hold to whoever withdrew it."""
    membership_id, layer = s.proposal.get("membership"), s.proposal.get("layer")
    holds = t.briefing_hold.c
    where = (holds.membership_id == membership_id) & (holds.layer == layer)
    if s.outcome == "go":
        conn.execute(delete(t.briefing_hold).where(where, holds.request_id == s.request.id))
    elif s.outcome == "no":
        conn.execute(
            update(t.briefing_hold)
            .where(where, holds.request_id == s.request.id)
            .values(request_id=None)
        )


def _settle_notice(conn: Connection, s: proposals.Settlement) -> None:
    """A notice changes nothing when it is seen or withdrawn: the change applied already."""


proposals.register(
    CONSENT,
    _settle_consent,
    proposals.Answerer(refusal="only the agent's owner answers this consent"),
)
proposals.register(
    NOTICE,
    _settle_notice,
    proposals.Answerer(refusal="only the agent's owner answers this notice"),
)
