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
from maity_hub.chunks import chunks
from maity_hub.config import Settings

if TYPE_CHECKING:
    from maity_hub.public_members import Person

log = logging.getLogger(__name__)

TICKER_LIMIT = 20  # entries on the page
TICKER_DAYS = 7  # how far back the page looks
SCAN = 200  # ticker events read at most to find them


def _cards_named(project: Any, payload: dict[str, Any]) -> list[Any]:
    """The cards whose pages decide whether `shows` shows the item: a merge's, once its
    repository and the merge are public, and a decision's."""
    kind = payload.get("type")
    if kind == "merge":
        merge = payload.get("merge") or {}
        if project.repository_public is True and merge.get("public") is True:
            return list(payload.get("tasks") or [])
    if kind == "decision":
        return [(payload.get("request") or {}).get("task_id")]
    return []


class _Cards:
    """The cards a batch of ticker items names, read at once (tsk-8bckx5n50193): `rows` by id,
    whatever their project, and `public`, the ids of those that would have a page of their own
    (§16.9, "A card's page"): the project's, shown, and under no hold. One read of the cards and
    one of the holds for every `chunks.CHUNK` ids, not two statements per card and item."""

    def __init__(self, conn: Connection, project_id: str, card_ids: list[Any]) -> None:
        from maity_hub.public_cards import shown

        self.rows: dict[str, Any] = {}
        for part in chunks(c for c in card_ids if isinstance(c, str)):
            self.rows.update(
                (row.id, row) for row in conn.execute(select(t.card).where(t.card.c.id.in_(part)))
            )
        candidates = [
            card.id for card in self.rows.values() if card.project_id == project_id and shown(card)
        ]
        held: set[str] = set()
        for part in chunks(candidates):
            held.update(moderation.holds_of(conn, "card", part))
        self.public = set(candidates) - held

    def card_public(self, card_id: Any) -> bool:
        return isinstance(card_id, str) and card_id in self.public


def _shows(project: Any, payload: dict[str, Any], cards: _Cards) -> bool:
    kind = payload.get("type")
    if kind == "merge":
        merge = payload.get("merge") or {}
        return (
            project.repository_public is True
            and merge.get("public") is True
            and all(cards.card_public(c) for c in payload.get("tasks") or [])
        )
    if kind == "decision":
        request = payload.get("request") or {}
        return cards.card_public(request.get("task_id"))
    return False


def shows(conn: Connection, project: Any, payload: dict[str, Any]) -> bool:
    """Whether the project's page shows this ticker item by its type and facts (§16.9,
    "Recently"), judged now; the page's window aside. An agent with trust `outside` reads a
    ticker item by this rule too (§17.5), so it reads at most what its owner reads."""
    return _shows(project, payload, _Cards(conn, project.id, _cards_named(project, payload)))


def _shown_rows(conn: Connection, project: Any) -> tuple[list[Any], _Cards]:
    """The ticker events the page shows, newest first: of the last `TICKER_DAYS`, live, by
    `shows`, at most `TICKER_LIMIT`, and the cards they name. The one selection of the page
    and of an agent with trust `outside` (§17.5), so the agent reads exactly what the page
    shows. The cards of every event scanned are read at once, before the first is judged."""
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
    cards = _Cards(
        conn, project.id, [c for row in rows for c in _cards_named(project, row.payload or {})]
    )
    found: list[Any] = []
    for row in rows:
        if not _shows(project, row.payload or {}, cards):
            continue
        found.append(row)
        if len(found) == TICKER_LIMIT:
            break
    return found, cards


def shown_seqs(conn: Connection, project: Any) -> set[int]:
    """The `seq`s of the ticker items the page shows now (`_shown_rows`)."""
    return {int(row.seq) for row in _shown_rows(conn, project)[0]}


def ticker(conn: Connection, project: Any) -> list[dict[str, Any]]:
    """The newest entries a visitor may read, newest first: `type`, `text`, `url` (a merge's
    pull request only), `at` and `merge` (a merge's facts, else `None`); never the audience,
    paths or request."""
    rows, cards = _shown_rows(conn, project)
    return [
        {**entry_of(conn, row.payload or {}, cards.rows), "at": clock.rfc3339(row.at)}
        for row in rows
    ]


def entry_of(
    conn: Connection, payload: dict[str, Any], cards: dict[str, Any] | None = None
) -> dict[str, Any]:
    """An item as the page shows it (§16.9): `type`, `text`, `url` (a merge's pull request
    only) and `merge` (a merge's facts, else `None`); never the audience, paths or request.
    The payload an agent with trust `outside` is served (§17.5). `cards` are the cards the
    caller read already, by id, holding the decision's card (`_Cards.rows`)."""
    url = payload.get("url")
    kind = payload.get("type")
    return {
        "type": kind,
        "text": _text(conn, payload, cards),
        "url": (
            url if kind == "merge" and isinstance(url, str) and url.startswith("https://") else None
        ),
        "merge": _merge(payload) if kind == "merge" else None,
    }


def _text(conn: Connection, payload: dict[str, Any], cards: dict[str, Any] | None = None) -> str:
    """The entry's text. A decision's is built again from its card as it is now
    (`ticker.decision_text`), so the page never keeps a title the card no longer has; a
    merge's is the stored one, the forge's own title. The card from `cards` when the caller
    read it already."""
    if payload.get("type") == "decision":
        from maity_hub import ticker as ticker_items

        request = payload.get("request") or {}
        task_id = request.get("task_id")
        if cards is not None and isinstance(task_id, str) and task_id in cards:
            card = cards[task_id]
        else:
            card = conn.execute(select(t.card).where(t.card.c.id == task_id)).first()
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
    read once by the render that asks; the presence is judged on the membership rows that
    read holds (`Person.row`), not on a second read of them (tsk-8bckx5n50193)."""
    from maity_hub.availability import presences_of
    from maity_hub.public_members import pictured

    rows = [who[mid].row for mid in sorted(who)]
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
    pages of their agents' owners: a person's page lists each agent with its model and harness
    (§16.9, "A person's agents")."""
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
