"""Release cards: versions, pull requests, groups, checklist, readiness (docs/api.md §6.7).

Readiness is computed on every read from observed state only
(`context/integrations.md`): what an agent reported or a human typed counts
for nothing until the forge probe observed it. Without a probe a release is
never ready.

A version is the one the release's tag carries without the `v`, SemVer or
canonical PEP 440 (`valid_version`); the tag looked for is `v` + version as given.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, select, update

from maity_hub import clock, forge, forge_access
from maity_hub import tables as t
from maity_hub.cards import dependencies
from maity_hub.events import emit

# A version is the one its tag carries without the `v` (§6.7), in one of two syntaxes.
# SemVer 2.0 core with an optional pre-release; no build metadata.
# ASCII digits only: `\d` would take every Unicode digit, and `1٠.0.0` looks like 10.0.0.
_NUM = r"(0|[1-9][0-9]*)"
_ID = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(rf"{_NUM}\.{_NUM}\.{_NUM}(?:-{_ID}(?:\.{_ID})*)?")
# PEP 440 in its canonical spelling only, three numbers and an optional a/b/rc pre-release:
# the probe looks the tag up by exact text, so a spelling PEP 440 would normalize
# (`0.1.0alpha1`, `0.1.0.a1`) names a tag that is not there. No .post, .dev, epoch, local.
PEP440 = re.compile(rf"{_NUM}\.{_NUM}\.{_NUM}(?:(?:a|b|rc){_NUM})?")
PR_STATES = ("open", "merged", "closed")


def valid_version(text: str) -> bool:
    """SemVer or canonical PEP 440 (§6.7); compared as text elsewhere, never normalized."""
    return bool(SEMVER.fullmatch(text) or PEP440.fullmatch(text))


# The final form both syntaxes share: three numbers, no pre-release part.
_FINAL = re.compile(rf"{_NUM}\.{_NUM}\.{_NUM}")


def is_final(version: str) -> bool:
    """A final version: no SemVer `-…` and no PEP 440 a/b/rc part. Only its found tag
    marks the project released (§6.1)."""
    return bool(_FINAL.fullmatch(version))


def checklist_item(number: int, text: str) -> dict[str, Any]:
    return {"id": f"chk-{number}", "text": text, "done": False, "by": None, "at": None}


def seed_checklist(texts: list[str]) -> list[dict[str, Any]]:
    return [checklist_item(i, text) for i, text in enumerate(texts, 1)]


def _observation(conn: Connection, project_id: str, kind: str, ref: str) -> dict[str, Any] | None:
    row = conn.execute(
        select(t.forge_observation).where(
            t.forge_observation.c.project_id == project_id,
            t.forge_observation.c.kind == kind,
            t.forge_observation.c.ref == ref,
        )
    ).first()
    if row is None:
        return None
    data: dict[str, Any] = dict(row.data)
    data["observed_at"] = clock.rfc3339(row.observed_at)
    return data


def _entry(
    number: int, source: str, task_id: str | None, attested: dict[str, Any], observed: Any
) -> dict[str, Any]:
    entry = {
        "number": number,
        "url": attested.get("url"),
        "title": attested.get("title"),
        "task_id": task_id,
        "found": None,
        "state": attested.get("state"),
        "checks": None,
        "head_sha": attested.get("head"),
        "merged_at": None,
        "observed_at": None,
        "source": source,
    }
    if observed is not None:  # the forge's word replaces what was typed or reported
        for key in ("url", "title"):
            if observed.get(key) is not None:
                entry[key] = observed[key]
        for key in ("found", "state", "checks", "head_sha", "merged_at", "observed_at"):
            entry[key] = observed.get(key)
    return entry


def _reported(shipped: list[Any]) -> list[tuple[Any, dict[str, Any]]]:
    """The shipped cards with the pull request each reported as found, in card order."""
    found = []
    for item in shipped:
        report = item.report or {}
        pr = report.get("pr")
        if report.get("pr_status") == "found" and pr:
            found.append((item, pr))
    return found


def pr_numbers(conn: Connection, card: Any) -> list[int]:
    """The numbers `pull_requests` has entries for, in its order, without reading an
    observation: for the probe, which reads them from the forge."""
    numbers = {pr["number"] for _, pr in _reported(dependencies(conn, card.id))}
    numbers.update(
        typed["number"] for typed in (card.release_data or {}).get("pull_requests_typed", [])
    )
    return sorted(numbers)


def pull_requests(conn: Connection, card: Any, shipped: list[Any]) -> list[dict[str, Any]]:
    """The shipped cards' reported PRs, then the typed ones; one entry per number."""
    entries: dict[int, dict[str, Any]] = {}
    for item, pr in _reported(shipped):
        observed = _observation(conn, card.project_id, "pr", str(pr["number"]))
        entries.setdefault(pr["number"], _entry(pr["number"], "reported", item.id, pr, observed))
    for typed in (card.release_data or {}).get("pull_requests_typed", []):
        number = typed["number"]
        if number not in entries:
            observed = _observation(conn, card.project_id, "pr", str(number))
            entries[number] = _entry(number, "typed", None, typed, observed)
    return [entries[n] for n in sorted(entries)]


def groups(conn: Connection, shipped: list[Any]) -> list[list[str]]:
    """The connected `ships_with` components of the shipped cards, over all edges.

    A partner outside the release belongs to its group: the group then
    cannot be complete, which is the half-merged pair this gate exists for.
    """
    seen: set[str] = set()
    found = []
    for start in sorted(c.id for c in shipped):
        if start in seen:
            continue
        component, frontier = {start}, {start}
        while frontier:
            edges = conn.execute(
                select(t.card_edge.c.from_card, t.card_edge.c.to_card).where(
                    t.card_edge.c.kind == "ships_with",
                    t.card_edge.c.from_card.in_(frontier) | t.card_edge.c.to_card.in_(frontier),
                )
            ).all()
            frontier = {card for edge in edges for card in edge} - component
            component |= frontier
        seen |= component
        if len(component) > 1:
            found.append(sorted(component))
    return found


def readiness(
    card: Any,
    shipped: list[Any],
    prs: list[dict[str, Any]],
    grouped: list[list[str]],
    probe_configured: bool,
) -> dict[str, Any]:
    if not probe_configured:
        return {"ready": False, "blocking": [{"reason": "probe_not_configured"}]}
    blocking: list[dict[str, Any]] = []
    for item in shipped:
        if item.status != "done":
            blocking.append({"reason": "task_open", "task": item.id})
    merged: dict[int, bool] = {}
    for entry in prs:
        number = entry["number"]
        if entry["observed_at"] is None:
            blocking.append({"reason": "pr_unverified", "pr": number})
        elif not entry["found"]:
            blocking.append({"reason": "pr_not_found", "pr": number})
        elif entry["state"] != "merged":
            blocking.append({"reason": "pr_open", "pr": number})
        merged[number] = entry["observed_at"] is not None and entry["state"] == "merged"
    # A reported head the forge does not show; once per PR, heads compared whole.
    by_number = {entry["number"]: entry for entry in prs}
    reported: dict[int, set[str]] = {}
    for item in shipped:
        pr = (item.report or {}).get("pr")
        if pr and item.report.get("pr_status") == "found" and pr.get("head"):
            reported.setdefault(int(pr["number"]), set()).add(pr["head"])
    for number, heads in sorted(reported.items()):
        seen = by_number[number]["head_sha"] if by_number[number]["found"] else None
        if seen and heads != {seen}:
            blocking.append({"reason": "pr_mismatch", "pr": number})
    # A group is complete when all its cards ship here and all their PRs are observed merged.
    by_card = {item.id: item for item in shipped}
    for group in grouped:
        numbers = [
            int(reported_pr["number"])
            for card_id in group
            if card_id in by_card and (reported_pr := (by_card[card_id].report or {}).get("pr"))
        ]
        complete = all(card_id in by_card for card_id in group) and all(
            merged.get(n, False) for n in numbers
        )
        if not complete:
            blocking.append({"reason": "group_incomplete", "tasks": group})
    for item in (card.release_data or {}).get("checklist", []):
        if not item["done"]:
            blocking.append({"reason": "checklist_open", "item": item["id"]})
    return {"ready": not blocking, "blocking": blocking}


def probe_configured(conn: Connection, project_id: str, fg: forge.Forge) -> bool:
    url, stored, owner_id = conn.execute(
        select(t.project.c.repository_url, t.project.c.probe_via, t.project.c.owner_id).where(
            t.project.c.id == project_id
        )
    ).one()
    via = forge_access.probe_via(
        project_id,
        url,
        stored,
        forge_access.instance_serves(conn, fg, owner_id),
        forge_access.hosts_of(fg),
    )
    return via is not None


def _live(
    conn: Connection, card: Any, fg: forge.Forge, configured: bool | None = None
) -> dict[str, Any]:
    """Pull requests, groups and readiness as the release stands now. `configured` is
    `probe_configured` when the caller sampled it already (`recheck`): readiness must rest on
    the very value the caller keeps, since a source choice can change it between two reads."""
    shipped = dependencies(conn, card.id)
    prs = pull_requests(conn, card, shipped)
    grouped = groups(conn, shipped)
    if configured is None:
        configured = probe_configured(conn, card.project_id, fg)
    ready = readiness(card, shipped, prs, grouped, configured)
    return {"pull_requests": prs, "groups": grouped, "readiness": ready}


_UNREAD = object()  # release_view's `tag` when the caller did not read it ahead


def release_view(
    conn: Connection,
    card: Any,
    fg: forge.Forge,
    tag: Any = _UNREAD,
    configured: bool | None = None,
) -> dict[str, Any]:
    """The release object; a closed release serves what was frozen at its close (§6.7).

    `tag` is the tag observation when the caller read it already (`tags`): a page
    of closed releases then costs no query per card.
    """
    data = card.release_data or {}
    version = data.get("version") or card.release_version
    computed = data.get("frozen") or _live(conn, card, fg, configured)
    if tag is _UNREAD:
        tag = _observation(conn, card.project_id, "tag", f"v{version}")
    return {
        "version": version,
        "pull_requests": computed["pull_requests"],
        "pull_requests_typed": data.get("pull_requests_typed", []),
        "groups": computed["groups"],
        "checklist": data.get("checklist", []),
        "readiness": computed["readiness"],
        "tag": tag,
    }


def tags(conn: Connection, cards: Sequence[Any]) -> dict[str, dict[str, Any] | None]:
    """The tag observation of every release card, `v{version}` each, in one query."""
    wanted = {
        (c.project_id, f"v{(c.release_data or {}).get('version') or c.release_version}"): c.id
        for c in cards
    }
    found: dict[str, dict[str, Any] | None] = dict.fromkeys(wanted.values())
    if not wanted:
        return found
    rows = conn.execute(
        select(t.forge_observation).where(
            t.forge_observation.c.kind == "tag",
            t.forge_observation.c.project_id.in_({p for p, _ in wanted}),
            t.forge_observation.c.ref.in_({ref for _, ref in wanted}),
        )
    )
    for row in rows:
        card_id = wanted.get((row.project_id, row.ref))
        if card_id is not None:
            found[card_id] = {**row.data, "observed_at": clock.rfc3339(row.observed_at)}
    return found


def close(conn: Connection, card_id: str, fg: forge.Forge) -> None:
    """Called by the write that closes a release, after its own update.

    A release that turned ready in this very write is announced here (the
    write also cleared `release_in_flight`, so `recheck` no longer sees it),
    and its pull requests, groups and readiness are frozen into the card: a
    closed release is a record, and later edges or observations do not
    change it.
    """
    card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
    data = dict(card.release_data or {})
    live = _live(conn, card, fg)
    if card.status == "done" and live["readiness"]["ready"] and not data.get("ready_announced"):
        data["ready_announced"] = True
        _announce(conn, card, data.get("version") or card.release_version)
    data["frozen"] = live
    conn.execute(update(t.card).where(t.card.c.id == card.id).values(release_data=data))


# `release_data` key: `probe_configured` as the release's last recheck saw it (`recheck`).
PROBE_SEEN = "probe_seen"


def _reads(conn: Connection, release_id: str, card_id: str) -> bool:
    """Whether the release's readiness reads the card: the release itself or one it ships."""
    if card_id == release_id:
        return True
    e = t.card_edge.c
    shipped = conn.execute(
        select(e.to_card).where(
            e.from_card == release_id, e.to_card == card_id, e.kind == "depends_on"
        )
    ).first()
    return shipped is not None


def open_release(conn: Connection, project_id: str) -> Any:
    """The project's open release card (`release_in_flight`, at most one), or None."""
    return conn.execute(
        select(t.card).where(
            t.card.c.project_id == project_id, t.card.c.release_in_flight.is_(True)
        )
    ).first()


def _announce(conn: Connection, card: Any, version: str) -> None:
    emit(
        conn,
        card.project_id,
        "release_ready",
        ["all"],
        {"release": card.id, "version": version},
        subject=("task", card.id),
    )


def recheck(
    conn: Connection,
    project_id: str,
    fg: forge.Forge,
    *,
    written: str | None = None,
    edges: bool = False,
) -> None:
    """Announce `release_ready` when the open release turned ready (§6.7).

    Called after anything readiness reads changed. The announcement is kept on
    the card, so it fires once per turn to ready, and again only after a turn back.

    `written` is the card a card write changed (create, `PATCH`, report, moderation's
    cancel), with `edges` when that write was given `ships_with`. Such a write rechecks
    only when it can change what `_live` reads: it wrote the release card (its data and
    `depends_on`), a card the release ships (its status and report), or `ships_with`
    edges, whose groups reach past the release. Every other caller passes no card and
    always rechecks: the probe's observations, a checklist tick, a repository change, a
    GitLab project token set or removed.

    The project's probe source can also change where no caller rechecks: a source choice
    on a forge read, a transfer, a deletion of the account that set a GitLab token, a
    token GitLab rejects. So the release keeps `probe_configured` as its last recheck saw
    it (`probe_seen`), and a card write that reads nothing else of the release still
    rechecks when that has changed since.
    """
    card = open_release(conn, project_id)
    if card is None:
        return
    data = dict(card.release_data or {})
    configured = probe_configured(conn, project_id, fg)
    if (
        written is not None
        and not edges
        and data.get(PROBE_SEEN) is configured
        and not _reads(conn, card.id, written)
    ):
        return
    view = release_view(conn, card, fg, configured=configured)  # one sample for both
    announced = bool(data.get("ready_announced"))
    ready = bool(view["readiness"]["ready"])
    if ready == announced and data.get(PROBE_SEEN) is configured:
        return
    data["ready_announced"] = ready
    data[PROBE_SEEN] = configured
    conn.execute(update(t.card).where(t.card.c.id == card.id).values(release_data=data))
    if ready == announced:
        return
    if ready:
        _announce(conn, card, view["version"])
