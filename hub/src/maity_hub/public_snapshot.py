"""What is happening in a public project, as a snapshot on its page (docs/api.md §16.9,
"A project's page"): the recent ticker entries a visitor may read, and who is online.

The maintainer's decision of 2026-11-02: visitors get no live connection. The page is
rendered with the project's other inputs, and again every `public_pages_snapshot_minutes`
by `Worker`, so the visitor's own reload shows what changed. Each ticker entry is decided
here by the card page's rule: a merge only from a repository the hub last saw public and
only when every linked card would have a page of its own, a decision only on such a card;
every other type (deploys, releases, notes, renames, jour fixe reports) never. Who is online
is named as the Board names a holder (hub/context/public-pages.md).
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, Engine, select

from maity_hub import clock, moderation, public_pages, worker_runs
from maity_hub import tables as t
from maity_hub.config import Settings

if TYPE_CHECKING:
    from maity_hub.public_members import Person

log = logging.getLogger(__name__)

TICKER_LIMIT = 20  # entries on the page
TICKER_DAYS = 7  # how far back the page looks
SCAN = 200  # ticker events read at most to find them


def _card_public(conn: Connection, project_id: str, card_id: Any) -> bool:
    """Whether the card would have a page of its own (§16.9, "A card's page")."""
    from maity_hub.public_cards import shown

    if not isinstance(card_id, str):
        return False
    card = conn.execute(select(t.card).where(t.card.c.id == card_id)).first()
    return (
        card is not None
        and card.project_id == project_id
        and shown(card)
        and moderation.hold(conn, "card", card.id) is None
    )


def shows(conn: Connection, project: Any, payload: dict[str, Any]) -> bool:
    """Whether the project's page shows this ticker item by its type and facts (§16.9,
    "Recently"), judged now; the page's window aside. An agent with trust `outside` reads a
    ticker item by this rule too (§17.5), so it reads at most what its owner reads."""
    kind = payload.get("type")
    if kind == "merge":
        merge = payload.get("merge") or {}
        return (
            project.repository_public is True
            and merge.get("public") is True
            and all(_card_public(conn, project.id, c) for c in payload.get("tasks") or [])
        )
    if kind == "decision":
        request = payload.get("request") or {}
        return _card_public(conn, project.id, request.get("task_id"))
    return False


def _shown_rows(conn: Connection, project: Any) -> list[Any]:
    """The ticker events the page shows, newest first: of the last `TICKER_DAYS`, live, by
    `shows`, at most `TICKER_LIMIT`. The one selection of the page and of an agent with trust
    `outside` (§17.5), so the agent reads exactly what the page shows."""
    e = t.event.c
    rows = conn.execute(
        select(e.seq, e.at, e.payload)
        .where(
            e.project_id == project.id,
            e.kind == "ticker",
            e.redacted.is_(False),
            e.at >= clock.now() - timedelta(days=TICKER_DAYS),
        )
        .order_by(e.seq.desc())
        .limit(SCAN)
    ).all()
    found: list[Any] = []
    for row in rows:
        if not shows(conn, project, row.payload or {}):
            continue
        found.append(row)
        if len(found) == TICKER_LIMIT:
            break
    return found


def shown_seqs(conn: Connection, project: Any) -> set[int]:
    """The `seq`s of the ticker items the page shows now (`_shown_rows`)."""
    return {int(row.seq) for row in _shown_rows(conn, project)}


def ticker(conn: Connection, project: Any) -> list[dict[str, Any]]:
    """The newest entries a visitor may read, newest first: `type`, `text`, `url` (a merge's
    pull request only), `at` and `merge` (a merge's facts, else `None`); never the audience,
    paths or request."""
    return [
        {**entry_of(conn, row.payload or {}), "at": clock.rfc3339(row.at)}
        for row in _shown_rows(conn, project)
    ]


def entry_of(conn: Connection, payload: dict[str, Any]) -> dict[str, Any]:
    """An item as the page shows it (§16.9): `type`, `text`, `url` (a merge's pull request
    only) and `merge` (a merge's facts, else `None`); never the audience, paths or request.
    The payload an agent with trust `outside` is served (§17.5)."""
    url = payload.get("url")
    kind = payload.get("type")
    return {
        "type": kind,
        "text": _text(conn, payload),
        "url": (
            url if kind == "merge" and isinstance(url, str) and url.startswith("https://") else None
        ),
        "merge": _merge(payload) if kind == "merge" else None,
    }


def _text(conn: Connection, payload: dict[str, Any]) -> str:
    """The entry's text. A decision's is built again from its card as it is now
    (`ticker.decision_text`), so the page never keeps a title the card no longer has; a
    merge's is the stored one, the forge's own title."""
    if payload.get("type") == "decision":
        from maity_hub import ticker as ticker_items

        request = payload.get("request") or {}
        card = conn.execute(select(t.card).where(t.card.c.id == request.get("task_id"))).first()
        if card is not None and isinstance(request.get("id"), str):
            return ticker_items.decision_text(card, request["id"])
    return str(payload.get("text") or "")


def _merge(payload: dict[str, Any]) -> dict[str, Any]:
    """A merge entry's facts as fields (§16.9): the pull request's number and title, its
    author's forge login and the areas it touches, each `null` (`[]` for the areas) where the
    entry does not carry it, so no client parses `text`. Never its paths, sha or cards."""
    merge = payload.get("merge") or {}
    number = merge.get("pr")
    areas = payload.get("areas")
    return {
        "pr": number if isinstance(number, int) and not isinstance(number, bool) else None,
        "title": merge["title"] if isinstance(merge.get("title"), str) else None,
        "author": merge["author"] if isinstance(merge.get("author"), str) else None,
        "areas": [a for a in areas if isinstance(a, str)] if isinstance(areas, list) else [],
    }


def online(
    conn: Connection, who: dict[int, Person], pictures: dict[str, str | None]
) -> dict[str, Any]:
    """Who is online at the snapshot: the counts per kind, and those the page names; a
    person whose `public_presence` is off, and a member under a moderation hold, is neither
    named nor counted (§16.9). `who` is the project's members (`public_members.members`)
    and `pictures` those of the members it names (`public_members.shown_pictures`), both
    read once by the render that asks."""
    from maity_hub.availability import presences_of
    from maity_hub.public_members import pictured

    m = t.membership.c
    rows = conn.execute(select(t.membership).where(m.id.in_(list(who))).order_by(m.id)).all()
    up = [mid for mid, presence in presences_of(conn, rows).items() if presence == "online"]
    # Whoever the page does not name is not counted either (a hold, or a person who keeps
    # their online status off): a count beside the names would point at them.
    people = [who[i] for i in up if i in who and who[i].shown and who[i].presence_named]
    named = sorted(
        people,
        key=lambda p: (not p.human, p.handle or "", p.id),
    )
    return {
        "humans": sum(1 for p in people if p.human),
        "agents": sum(1 for p in people if not p.human),
        "named": [pictured(p, pictures) for p in named],
    }


def _members_of(conn: Connection, project_ids: list[str]) -> list[tuple[str, str]]:
    """The person and agent pages of the active members of these projects, and the person
    pages of their agents' owners: the agents page shows an agent's model and harness (§16.9,
    "A person's agents")."""
    from maity_hub import public_agents, public_people

    if not project_ids:
        return []
    m = t.membership.c
    rows = conn.execute(
        select(m.human_id, m.agent_id, t.agent_profile.c.owner_id)
        .select_from(t.membership.outerjoin(t.agent_profile, t.agent_profile.c.id == m.agent_id))
        .where(m.project_id.in_(project_ids), m.active.is_(True))
    ).all()
    people = sorted({h for h, _, _ in rows if h} | {o for _, _, o in rows if o})
    return [(public_people.KIND, h) for h in people] + [
        (public_agents.KIND, a) for _, a, _ in rows if a
    ]


class Worker:
    """Renders every public project page again every `public_pages_snapshot_minutes`, one
    replica at a time, so the snapshot follows without a connection per visitor."""

    def __init__(self, engine: Engine, hub: Settings, interval: float | None = None) -> None:
        self.engine = engine
        self.hub = hub
        self.interval = hub.public_pages_snapshot_minutes * 60.0 if interval is None else interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.hub.public_pages:
            return
        self._thread = threading.Thread(target=self._run, name="maity-public-snapshot", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def run_once(self) -> None:
        from maity_hub import public_projects

        with self.engine.connect() as conn:
            ids = public_projects.targets(conn)
        for project_id in ids:
            with self.engine.begin() as conn:
                public_pages.refresh(conn, self.hub, public_projects.KIND, project_id)
        # The pages of the members show who is online at the snapshot too (§16.9): each
        # person and each agent once, however many public projects they are in.
        with self.engine.connect() as conn:
            members = sorted(set(_members_of(conn, ids)))
        for kind, target_id in members:
            with self.engine.begin() as conn:
                public_pages.refresh(conn, self.hub, kind, target_id)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                with worker_runs.claim(
                    self.engine, "public-snapshot", self.interval, self._stop
                ) as held:
                    if held is not None:
                        self.run_once()
            except Exception:
                log.exception("rendering the public snapshots failed")
