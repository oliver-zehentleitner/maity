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

from maity_hub import (
    briefing_layers,
    briefing_texts,
    clock,
    namespace,
    principal_locks,
    proposals,
)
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

    def owner(row: Any) -> str:
        return (agents[row.agent_id].owner_id or "") if row.agent_id in agents else ""

    # By owner, then membership: what the firewall files locks each owner's row (the personal
    # request's records), and two writes over the same owners lock them in one order.
    foreign = sorted(
        (r for r in rows if briefing_layers.foreign(ctx, owner(r) or None)),
        key=lambda r: (owner(r), r.id),
    )
    return ctx, foreign, agents


def owners_of(conn: Connection, project_ids: list[str]) -> list[str]:
    """The owners of every other owner's agent in the projects, sorted: whose rows a
    change's notices and consents lock."""
    found: set[str] = set()
    for project_id in project_ids:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        _, rows, agents = _foreign_rows(conn, project)
        found |= {agents[r.agent_id].owner_id or "" for r in rows if r.agent_id in agents}
    return sorted(found - {""})


def lock_humans(conn: Connection, human_ids: Any) -> list[str]:
    """Lock the humans' rows once each, in the order of their ids, after the projects' and
    before any write: the caller's (an account text) and every owner the firewall may file to
    (`owners_of`), so two changes over the same humans never wait on each other in a cycle.
    A later lock of a row locked here is the transaction's own. Returns the ids in order."""
    ordered = sorted(set(human_ids))
    for human_id in ordered:
        principal_locks.lock_human(conn, human_id)
    return ordered


def snapshot(conn: Connection, project_ids: list[str]) -> Snapshot:
    """The held layers' sources of every other owner's agent in the projects, as they apply
    now, before any hold: what a change is compared against."""
    found: Snapshot = {}
    for project_id in project_ids:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        briefing_texts.seed_onboarding(conn, project)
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


CUT = "\n… (cut here: the whole text is in this request's `briefing_change`, GET /requests/{id})"
WITHHELD = (
    "The texts are not shown: your agent joined from outside, and the project keeps its "
    "briefing texts with its members (§6.28). The layer and its versions are below."
)


def _summary(was: Source | None, now: Source | None, note: str, *, texts: bool = True) -> str:
    """The old and the new text, each cut so that the whole stays within the cap, and a cut
    one says so and where the whole text is (`briefing_change`, the request's own view, which
    its addressee reads). For an agent from outside, the versions alone (`texts`)."""
    if not texts:

        def version(source: Source | None) -> str:
            if source is None:
                return "(no text)"
            return (
                f"version {source.version}" if source.version is not None else "the hub's default"
            )

        return f"{note}\n\n{WITHHELD}\n\nBefore: {version(was)}\nNow: {version(now)}"
    room = (SUMMARY_CAP - len(note) - 64) // 2
    old, new = _quote(was), _quote(now)
    if len(old) > room:
        old = old[: room - len(CUT)] + CUT
    if len(new) > room:
        new = new[: room - len(CUT)] + CUT
    return f"{note}\n\nBefore:\n{old}\n\nNow:\n{new}"


def _shows_texts(row: Any) -> bool:
    """An agent from outside (trust `outside`) gets no project text through its packet (§2.3,
    `me_session`), so its owner, who reads none of them, is shown none in a request either."""
    return bool(row.trust != "outside")


def _open(conn: Connection, kind: str, membership_id: int, layer: str | None) -> list[Any]:
    """The open hub requests of `kind` for the membership, of `layer` (every layer for None)."""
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
        if (r.proposal or {}).get("kind") == kind
        and (layer is None or (r.proposal or {}).get("layer") == layer)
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
    texts = _shows_texts(row)
    proposal = {
        "membership": row.id,
        "layer": layer,
        "version": now.version if now is not None else None,
    }
    hold = conn.execute(
        select(t.briefing_hold).where(
            t.briefing_hold.c.membership_id == row.id, t.briefing_hold.c.layer == layer
        )
    ).first()
    # What the agent has now: the text a hold keeps, else the one that applied.
    had = briefing_layers.kept(conn, ctx, row, agent, hold) if hold is not None else was
    for older in _open(conn, CONSENT, row.id, layer):
        # A newer change supersedes an open consent, under either setting (§6.28).
        close_request(conn, older.id, "withdrawn", None, reason="superseded")
    if agent.project_texts != "consent_per_change":
        # The change applies at once: a hold left from `consent_per_change` (a `no`, or a go
        # still open when the owner switched) ends with this change, as §6.3 says.
        if hold is not None:
            conn.execute(
                delete(t.briefing_hold).where(
                    t.briefing_hold.c.membership_id == row.id, t.briefing_hold.c.layer == layer
                )
            )
        notices = _open(conn, NOTICE, row.id, layer)
        if notices:  # a further change before it is seen updates it (§6.28)
            first = notices[0]
            stored = first.proposal or {}
            summary = _summary(
                _from_proposal(stored.get("before")),
                now,
                "The change applies already.",
                texts=texts,
            )
            conn.execute(
                update(t.request)
                .where(t.request.c.id == first.id)
                .values(
                    summary=summary,
                    proposal={
                        **stored,
                        "version": proposal["version"],
                        "after": _to_proposal(now, texts),
                    },
                )
            )
            return
        file_hub_notice(
            conn,
            project.id,
            row.id,
            row.agent_id,
            title,
            _summary(had, now, "The change applies already.", texts=texts),
            proposal={
                "kind": NOTICE,
                **proposal,
                "before": _to_proposal(had, texts),
                "after": _to_proposal(now, texts),
            },
        )
        return
    request_id = file_hub_notice(
        conn,
        project.id,
        row.id,
        row.agent_id,
        title,
        _summary(had, now, "Your agent keeps the version before until you answer go.", texts=texts),
        proposal={
            "kind": CONSENT,
            **proposal,
            "before": _to_proposal(had, texts),
            "after": _to_proposal(now, texts),
        },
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


def _to_proposal(source: Source | None, texts: bool = True) -> dict[str, Any] | None:
    """A text as the request keeps it, whole: what `briefing_change` shows its addressee, and
    what a later update of a notice still shows as before. Without the text for an agent from
    outside (`_shows_texts`)."""
    if source is None:
        return None
    return {
        "markdown": source.markdown if texts else None,
        "version": source.version,
        "scope": source.scope,
    }


def _from_proposal(value: Any) -> Source | None:
    if not isinstance(value, dict):
        return None
    markdown = value.get("markdown")
    return Source(
        value.get("scope") or "hub",
        markdown if isinstance(markdown, str) else "",
        version=value.get("version"),
    )


def _view(conn: Connection, request: Any, proposal: dict[str, Any]) -> dict[str, Any]:
    """`briefing_change` in `GET /requests/{id}` (and the project's read of it): the layer and
    the whole texts before and after, which the summary may cut (§1.7's cap); its readers are
    the request's own, the agent's owner and the agent."""
    return {
        "briefing_change": {
            "layer": proposal.get("layer"),
            "before": proposal.get("before"),
            "after": proposal.get("after"),
        }
    }


def release(conn: Connection, membership_id: int, actor: Any = None, layers: Any = None) -> None:
    """A membership that ends drops its holds and withdraws its open briefing requests; a role
    or trust change does so for the layers that follow the role or the trust (`layers`), whose
    kept text belonged to the old one."""
    from maity_hub.routes.requests import close_request

    holds = t.briefing_hold.c
    where = holds.membership_id == membership_id
    if layers is not None:
        where = where & holds.layer.in_(list(layers))
    conn.execute(delete(t.briefing_hold).where(where))
    wanted = set(layers if layers is not None else HELD_LAYERS)
    reason = "member_removed" if layers is None else "superseded"
    for kind in (CONSENT, NOTICE):
        for row in _open(conn, kind, membership_id, None):
            if (row.proposal or {}).get("layer") in wanted:
                close_request(conn, row.id, "withdrawn", actor, reason=reason)


# The layers that follow a membership's role or trust: a change of either makes them another
# text, so what a hold kept for the old one no longer applies.
ROLE_LAYERS = ("guide_trust", "guide_role", "role")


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
    view=_view,
)
proposals.register(
    NOTICE,
    _settle_notice,
    proposals.Answerer(refusal="only the agent's owner answers this notice"),
    view=_view,
)
