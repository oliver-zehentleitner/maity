"""`GET /me/notifications`, `POST /me/notifications/read` (docs/api.md §18.2, §18.3) and a
human's watch on a card (§6.4). For a human's cookie session only: an agent credential
is `forbidden` with `humans_only`, a runner credential `forbidden`."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, Engine, delete, insert, select
from starlette.concurrency import run_in_threadpool

from maity_hub import card_watches, clock, db, longpoll, namespace, wakeups
from maity_hub import tables as t
from maity_hub.access import membership, reads_from_outside
from maity_hub.auth.caller import Caller, account_status_of, session_alive
from maity_hub.deps import AnyCaller, engine_of, reader_of, settings_of, wait_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, unauthenticated
from maity_hub.namespace import ProjectRoute
from maity_hub.notifications import items, listing, positions, records
from maity_hub.notifications.items import Item, Scope
from maity_hub.notifications.positions import Position
from maity_hub.notifications.preferences import KINDS
from maity_hub.task_views import task_view

router = APIRouter(route_class=ProjectRoute)

LIMIT_DEFAULT, LIMIT_MAX = 20, 50
PINNED_MAX = 50  # the newest unread security items above the list (§18.2)
IDS_MAX = 200
POLL = 0.5  # seconds between looks while a long-poll holds
# Full answers (and marks) at once per hub process. Each derives every item of 30 days
# and holds a pooled connection while it does; more of them would take the pool from
# every other call. A held long-poll looks at `listing.look` between them instead.
AT_ONCE = 4


def _limit(request: Request) -> anyio.Semaphore:
    """The app's semaphore for full answers, made in its event loop at first use."""
    found: anyio.Semaphore | None = getattr(request.app.state, "notifications_at_once", None)
    if found is None:
        found = anyio.Semaphore(AT_ONCE)
        request.app.state.notifications_at_once = found
    return found


async def _limited[T](request: Request, work: Callable[[], T]) -> T:
    async with _limit(request):
        return await run_in_threadpool(work)


def _human(caller: Caller) -> str:
    if caller.kind == "agent":
        raise humans_only("notifications are for humans")
    if caller.kind != "human" or caller.human_session is None:
        raise forbidden(message="notifications are for a human's dashboard session")
    return caller.human_session


@contextmanager
def _snapshot(request: Request) -> Iterator[Connection]:
    """One transaction that only reads one moment, so items, counts and positions describe
    one moment (§18.2): REPEATABLE READ on the server engines, and on SQLite a read-only one
    that holds up no writer (`db.read_snapshot`). Its position writes wait for its end
    (`positions.Later`)."""
    with db.read_snapshot(engine_of(request)) as conn:
        yield conn


def _require_live(conn: Connection, session_hash: str) -> None:
    row = conn.execute(
        select(t.human_session).where(t.human_session.c.id_hash == session_hash)
    ).first()
    if row is None or row.ended_at is not None or not session_alive(row, clock.now()):
        raise unauthenticated("the session has ended or expired")


def _kinds(values: set[str] | None) -> set[str] | None:
    """§18.2: a kind this hub does not know is `unknown`."""
    if values is None:
        return None
    if not values <= set(KINDS):
        raise invalid({"kind": "unknown"})
    return values


def _filters(raw: str | None, allowed: tuple[str, ...] | None, name: str) -> set[str] | None:
    if raw is None:
        return None
    values = {v for v in raw.split(",") if v}
    if not values or len(values) > 50 or (allowed and not values <= set(allowed)):
        raise invalid({name: "invalid"})
    return values


def _open(
    conn: Connection,
    request: Request,
    human_id: str,
    token: str,
    name: str,
    later: positions.Later,
) -> Position:
    found = positions.read(conn, settings_of(request).secret_key, human_id, token, later)
    if found is None:
        raise invalid({name: "position"})  # never which reason, never read as the head
    return found


@router.get("/me/notifications")
async def list_notifications(
    request: Request,
    caller: AnyCaller,
    limit: int = Query(default=LIMIT_DEFAULT, ge=0, le=LIMIT_MAX),
    cursor: str | None = Query(default=None, max_length=512),
    unread: bool = False,
    kind: str | None = Query(default=None, max_length=512),
    project: str | None = Query(default=None, max_length=4096),
    after: str | None = Query(default=None, max_length=positions.MAX_LENGTH),
) -> JSONResponse:
    session = _human(caller)
    wait = wait_of(request)
    if wait and after is None:
        raise invalid({"wait": "needs_after"})
    if wait and limit == 0:
        # A wait with `limit=0` would hold for an item it may not list (§18.2, the
        # maintainer's decision, seq 109132).
        raise invalid({"wait": "needs_limit"})
    kinds = _kinds(_filters(kind, None, "kind"))
    slugs = _filters(project, None, "project")
    older = None
    if cursor is not None:
        older = listing.older_than(cursor)
        if older is None:
            raise invalid({"cursor": "invalid"})
    human_id = caller.principal_id
    prepared = [False]

    def answer(opening: bool = False) -> tuple[dict[str, Any], tuple[Any, ...], bool]:
        """The answer, the stamp a held loop compares and, for the opening snapshot of a
        wait without items, whether a session record past `after` answers it at once."""
        # Every database read runs here, in the worker, never on the event loop: the key's
        # first use in a transaction of its own, before the snapshot.
        if not prepared[0]:
            positions.prepare(engine_of(request), settings_of(request).secret_key)
            prepared[0] = True
        # The positions this answer opens and issues are written after its snapshot, which
        # only reads: every answer, a held loop's included, touches the handles it opened.
        later = positions.Later()
        with _snapshot(request) as conn:
            found = read(conn, opening, later)
        try:
            later.apply(engine_of(request))
        except positions.Gone:
            # The sweep deleted the `after` handle between the snapshot and its touch: the
            # position that no longer opens, as `_open` answers it (§18.2).
            raise invalid({"after": "position"}) from None
        return found

    def read(
        conn: Connection, opening: bool, later: positions.Later
    ) -> tuple[dict[str, Any], tuple[Any, ...], bool]:
        """`answer`'s reads, all in its one snapshot."""
        # Every snapshot, a held one included, checks the session again: one ended
        # while the request waited receives nothing more (§18.2). A call that can hold
        # reads the session, its stamp and who confirms in one statement before it derives
        # (`listing.look`, tsk-03bdryjrp9bt), in the snapshot the answer reads, so the stamp
        # says what the answer says.
        # Who confirms is looked at once, for the counts and the stamp alike: a seat's
        # standing in follows the clock, and two looks could straddle the grace's end, the
        # stamp seeing what the counts did not, so the held loop would see nothing move
        # until its deadline (tsk-xgpebf72w2bc). Each answer, the opening one and every
        # re-derivation, takes its own look; `unchanged` takes a fresh one.
        looked = _look(conn) if wait else None
        if looked is None:
            _require_live(conn, session)
        confirming = looked.confirming if looked is not None else None
        found = _answer(
            conn, request, human_id, limit, older, unread, kinds, slugs, after, later, confirming
        )
        # Only a call that can hold compares stamps; any other reads none (review of #1623),
        # nor does an answer with items, which a held call returns at once and a held loop
        # returns as moved: nothing compares its stamp.
        if looked is None or found["items"]:
            return found, (), False
        # The session record is read in the snapshot that found the session live: read
        # later, the record of the session's own end answered this live snapshot with a
        # 200 (tsk-dry8zarwzrv8).
        recorded = opening and a_session_record_past_after(conn, found["sessions_rev"], later)
        return found, looked.stamp, recorded

    def _look(conn: Connection) -> listing.Look:
        """`listing.look`, refused as `_require_live` refuses when the session is gone."""
        found = listing.look(conn, session, human_id)
        row = found.session
        if row is None or row.ended_at is not None or not session_alive(row, clock.now()):
            raise unauthenticated("the session has ended or expired")
        return found

    def unchanged(seen: tuple[Any, ...]) -> tuple[bool, tuple[Any, ...]]:
        """Whether nothing an answer reads moved since `seen`, and the stamp to compare
        with next: one statement of aggregates (`listing.look`), not the derivation of every
        item. Heads moved only by rows that make no item of the human
        (`listing.quietly_moved`) count as unchanged, and the new stamp is the one seen from
        then on. It only reads: on SQLite it holds up no writer (`db.read_transaction`), which
        a held loop's look would otherwise do every pass."""
        with db.read_transaction(engine_of(request)) as conn:
            now = _look(conn).stamp
            if now == seen:
                return True, seen
            # The positions alone moved, or the stamp too: the rows past the seen positions
            # decide. A relation change (a cover, a role) moves the positions alone, and the
            # deadline answers from this look, so it is read here, not left for a later move
            # of a head (tsk-03bdryjrp9bt; with B3 nothing quiet wakes the bell any more,
            # tsk-g7q473gkannz).
            if listing.quietly_moved(conn, human_id, seen, now):
                return True, now
            return False, seen

    def still_live() -> None:
        """The session's check before a superseded wait answers; it only reads."""
        with db.read_transaction(engine_of(request)) as conn:
            _require_live(conn, session)

    def a_session_record_past_after(
        conn: Connection, rev: str | None, later: positions.Later
    ) -> bool:
        """A sign-in or end recorded past `after` before the wait began: it lists no item, so
        `first` has none, but it answers at once, as an item past `after` does (§18.2)."""
        assert after is not None  # a wait needs `after` (above)
        if rev is None:
            return False
        since = _open(conn, request, human_id, after, "after", later)
        return int(rev.removeprefix("acr-")) > since.account

    first, seen, recorded = await _limited(request, lambda: answer(opening=True))
    if not wait or first["items"] or recorded:
        return JSONResponse(first)

    def moved(again: dict[str, Any]) -> bool:
        """An answer a held long-poll returns: an item past `after`, a session record,
        which lists no item but moves `sessions_rev`, or counts that changed with no item, as
        a claim request settled (§18.2)."""
        return (
            bool(again["items"])
            or again["sessions_rev"] != first["sessions_rev"]
            or again["counts"] != first["counts"]
            or again["by_project"] != first["by_project"]
        )

    engine = engine_of(request)
    shared = engine.dialect.name == "postgresql"
    project_ids, by_clock = (
        await run_in_threadpool(held_projects, engine, human_id)
        if shared
        else (frozenset[str](), False)
    )
    # One notifications long-poll per cookie session: a newer one supersedes it (§18.2,
    # `wakeups.held`, which announces it and enters it). Woken by an event in the human's
    # projects and by the human's own records and read marks; every event there that wakes
    # bells does (`notifications.bell_wake`: not one of a kind on `listing.QUIET_KINDS`, nor a
    # message that names no human), and the stamp tells whether the answer moved. With
    # nothing woken it looks again only at the bell's slow safety re-check while this process
    # listens (`wakeups.BELL_SAFETY_SECONDS`, longer than a wait: only the deadline's look),
    # unless a seat of the human follows the clock.
    hold = await wakeups.held(
        engine,
        "bell",
        wait_key=session,
        ring_key=human_id,
        poll=POLL,
        project_ids=project_ids,
        slow=not by_clock,
        safety=wakeups.BELL_SAFETY_SECONDS,
    )
    # The opening stamp was read before the hold was in place. A ring or an event that
    # committed after that snapshot and whose notice the listener delivered before this
    # registration found no waiter and wakes nothing; one delivered after it wakes the hold as
    # usual. The first pause therefore ends at once and looks (`unchanged`, a few aggregates)
    # from that stamp; from here on every delivered notice finds a registered waiter. The event
    # wait enters its waiter before its first read for the same reason (routes/events.py).
    # Without this, such a change waited for the safety re-check or the deadline
    # (tsk-pekzwky49pa8, tsk-qwvz5t1ghkh1, main CI on caf79e0c).
    hold.wake()

    try:
        # The wait's time runs from its registration, and the loop looks at least once after
        # it: on PostgreSQL the announcement takes a pooled connection in a worker, and a
        # registration that outlasted `wait` left no pass of the loop, so the deadline answered
        # the opening read with a 200 for a session ended meanwhile and without `superseded`
        # (reviews A3223, A3224). Each look checks the session (`_look`).
        deadline = time.monotonic() + wait
        looked = False
        # A stopping hub answers with what it has, a fresh derivation below, which checks the
        # session; the dashboard simply waits again.
        while not longpoll.stopping.is_set() and (not looked or time.monotonic() < deadline):
            if not hold.superseded:
                await hold.pause(deadline - time.monotonic())
            if hold.superseded:
                await run_in_threadpool(still_live)
                return JSONResponse({**first, "superseded": True})
            same, seen = await run_in_threadpool(unchanged, seen)
            looked = True
            if same:
                continue
            again, seen, _ = await _limited(request, answer)
            if moved(again):
                return JSONResponse(again)
        if by_clock or longpoll.stopping.is_set():
            # A seat that stands in by the clock (`held_projects`) and a stopping hub, whose
            # last look may lie a pause back, answer from a fresh derivation, as before.
            last, _, _ = await _limited(request, answer)
            return JSONResponse(last)
        # The deadline answers from the last look, which ran after the registration (`looked`),
        # at the deadline or past it, and found the session live and nothing moved that `moved`
        # answers on: the opening answer again (a re-derivation since had its counts,
        # `by_project` and `sessions_rev`, or it would have answered), with the current
        # `server_time`. Its `next_after` lies at or below
        # every row the loop passed over as quiet, so a row that a relation changed since makes
        # an item of is still past it for the next wait's opening answer, where a later head
        # could step past it. Deriving everything again cost about 40 statements per idle wait
        # (tsk-03bdryjrp9bt, analysis tsk-xgtzhy14nz2b B1).
        return JSONResponse({**first, "server_time": clock.rfc3339(clock.now())})
    finally:
        hold.close()


def held_projects(engine: Engine, human_id: str) -> tuple[frozenset[str], bool]:
    """For a held bell on PostgreSQL: the human's member projects, which wake the wait, and
    whether any of them names the human its coordinator substitute. Such a seat stands in by
    the clock, when the coordinator's grace runs out, with no row or notice
    (`claim_requests._seated`), so that wait keeps looking at the short fallback; decided once,
    when the wait is admitted (tsk-pekzwky49pa8). One statement."""
    p = t.project.c
    with engine.connect() as conn:
        rows = conn.execute(
            select(t.membership.c.project_id, p.coordinator_substitute)
            .join(t.project, p.id == t.membership.c.project_id)
            .where(t.membership.c.human_id == human_id, t.membership.c.active.is_(True))
        ).all()
    return (
        frozenset(row.project_id for row in rows),
        any(row.coordinator_substitute == human_id for row in rows),
    )


def _answer(
    conn: Connection,
    request: Request,
    human_id: str,
    limit: int,
    older: Any,
    unread: bool,
    kinds: set[str] | None,
    slugs: set[str] | None,
    after: str | None,
    later: positions.Later,
    confirming: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    hub = settings_of(request)
    since = _open(conn, request, human_id, after, "after", later) if after is not None else None
    where = items.scope(conn, human_id, hub.public_url)
    project_ids = _project_ids(conn, slugs)

    def wanted(item: Item) -> bool:
        """What a page can list: the filters, and the side of the cursor or of `after`."""
        if listing.select_items([item], kinds=kinds, projects=project_ids, unread=unread) == []:
            return False
        if since is not None:
            return not listing.behind(item, since, where)
        return older is None or item.order < older

    # A page needs `limit` items and to know whether one more follows, so every source is
    # derived only as far as the page reaches; the counts read their own few items.
    # `limit=0` lists nothing, and its cursor and position need no item (below), so it
    # derives no page; the counts and the pinned alerts below are derived as always. The
    # dashboard asks for the counts alone on every page.
    found = (
        items.derive_page(
            conn,
            where,
            count=limit + 1,
            newest_first=since is None,
            wanted=wanted,
            since=since,
            kinds=kinds,
            projects=project_ids,
            unread=unread,
        )
        if limit
        else []
    )
    answer: dict[str, Any] = listing.counts(conn, where, items.count_items(conn, where), confirming)
    chosen = listing.select_items(found, kinds=kinds, projects=project_ids, unread=unread)
    head = listing.head(conn, where)
    next_cursor = None
    if since is not None:
        past = sorted(
            (i for i in chosen if not listing.behind(i, since, where)), key=lambda i: i.order
        )
        page = past[:limit]
        if limit and len(past) > limit:
            next_position = listing.advanced(since, page, where)
        elif limit:
            next_position = listing.at_least(head, since)
        else:  # lists nothing and moves nothing, with the membership rules applied
            next_position = listing.advanced(since, [], where)
    else:
        newest = [i for i in chosen if older is None or i.order < older]
        page = newest[:limit]
        if limit and len(newest) > limit:
            next_cursor = listing.cursor_of(page[-1])
        next_position = head
    shared: dict[Any, Any] = {}
    answer["items"] = [items.view(conn, where, item, shared) for item in page]
    if since is None:
        # Every unread security item, whatever the filters, the page and its age (§18.2).
        alerts = items.pinned(conn, where, PINNED_MAX)
        answer["pinned"] = [items.view(conn, where, item, shared) for item in alerts]
    answer["sessions_rev"] = records.sessions_rev(conn, human_id)
    answer["next_cursor"] = next_cursor
    answer["next_after"] = positions.issue(conn, hub.secret_key, human_id, next_position, later)
    answer["server_time"] = clock.rfc3339(clock.now())
    return answer


def _project_ids(conn: Connection, slugs: set[str] | None) -> set[str] | None:
    """The projects a `projects` filter names by full name (§6.25); an unknown one none."""
    if slugs is None:
        return None
    found = (namespace.resolve(conn, name) for name in slugs)
    return {project.id for project in found if project is not None}


@router.post("/me/notifications/read")
async def read_notifications(
    request: Request, caller: AnyCaller, body: Annotated[dict[str, Any], Body()]
) -> JSONResponse:
    session_hash = _human(caller)
    human_id = caller.principal_id
    given = {"ids", "up_to"} & set(body)
    extra = set(body) - {"ids", "up_to", "kind", "project", "include_security"}
    with_up_to = {"kind", "project", "include_security"}
    if len(given) != 1 or extra or ("ids" in body and (with_up_to & set(body))):
        raise invalid({name: "extra_forbidden" for name in extra} or {"body": "ids_or_up_to"})
    if not isinstance(body.get("include_security", False), bool):
        raise invalid({"include_security": "invalid"})

    def mark() -> dict[str, Any]:
        """Choose in a snapshot, write the marks at READ COMMITTED, count in a fresh
        snapshot: a mark racing another of the same items waits for it and skips what
        it wrote, where a snapshot's insert would fail on the key (§18.3). All of it in
        the worker; the key's first use in a transaction of its own, before them. The two
        snapshots only read: the last use of an `up_to` handle is written in the marks'
        transaction, first, so a handle the sweep deleted since the choice marks nothing
        (`positions.Later`)."""
        positions.prepare(engine_of(request), settings_of(request).secret_key)
        later = positions.Later()
        with _snapshot(request) as conn:
            session = conn.execute(
                select(t.human_session).where(t.human_session.c.id_hash == session_hash)
            ).one()
            where = items.scope(conn, human_id, settings_of(request).public_url)
            found = items.derive(conn, where)
            chosen = _chosen(conn, request, human_id, where, found, body, later)
        try:
            with engine_of(request).begin() as conn:
                # The touch is this transaction's first write, so `write_guard`'s account lock
                # comes before it, as before any mark.
                later.write(conn)
                skipped = listing.mark(
                    conn,
                    where,
                    found,
                    chosen,
                    session,
                    account_status=account_status_of(conn, caller),
                )
        except positions.Gone:
            raise invalid({"up_to": "position"}) from None  # rolled back: nothing marked
        with _snapshot(request) as conn:
            where = items.scope(conn, human_id, settings_of(request).public_url)
            counts = listing.counts(conn, where, items.count_items(conn, where))
            return {**counts, "skipped": skipped}

    return JSONResponse(await _limited(request, mark))


def _chosen(
    conn: Connection,
    request: Request,
    human_id: str,
    where: Scope,
    found: list[Item],
    body: dict[str, Any],
    later: positions.Later,
) -> list[Item]:
    if "ids" in body:
        ids = body["ids"]
        if not isinstance(ids, list) or not 0 < len(ids) <= IDS_MAX:
            raise invalid({"ids": "invalid"})
        wanted = {i for i in ids if isinstance(i, str)}
        # An id without an item is ignored: it may have dropped out (§18.3).
        return [item for item in found if item.id in wanted]
    up_to = body["up_to"]
    if not isinstance(up_to, str):
        raise invalid({"up_to": "position"})
    position = _open(conn, request, human_id, up_to, "up_to", later)
    kinds = {body["kind"]} if body.get("kind") is not None else None
    kinds = _kinds(kinds)
    project_ids = _project_ids(conn, {body["project"]}) if body.get("project") else None
    chosen = listing.select_items(found, kinds=kinds, projects=project_ids, unread=True)
    # Security items only when asked for, after the dashboard's confirm; reading one confirms
    # nothing (§18.3, §18.8).
    with_security = body.get("include_security") is True
    return [
        item
        for item in chosen
        if (with_security or item.kind != "security") and listing.behind(item, position, where)
    ]


# --- watching a card (§6.4) -----------------------------------------------------------


@router.put("/projects/{owner}/{slug}/tasks/{task_id}/watch")
def watch(slug: str, task_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    return _watch(request, caller, slug, task_id, on=True)


@router.delete("/projects/{owner}/{slug}/tasks/{task_id}/watch")
def unwatch(slug: str, task_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    return _watch(request, caller, slug, task_id, on=False)


def _watch(request: Request, caller: Caller, slug: str, task_id: str, *, on: bool) -> JSONResponse:
    """Idempotent; no event. A watch is the member's own, shown as `watching`; it notifies a
    human of nothing, since cards make no notification (§6.4, §18.1). One that comes with a
    dependency cannot be ended here."""
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        from maity_hub.routes.tasks import locked_membership, project_card

        if reads_from_outside(mine):
            mine = locked_membership(conn, mine)
        card = project_card(conn, mine, task_id)
        if not on and card.id in card_watches.implied(conn, [card.id], mine.id):
            raise ApiError(
                400,
                "invalid",
                "the watch comes with a card that depends on this one",
                {"reason": "implied"},
            )
        conn.execute(
            delete(t.card_watch).where(
                t.card_watch.c.card_id == card.id, t.card_watch.c.membership_id == mine.id
            )
        )
        if on:
            conn.execute(
                insert(t.card_watch).values(
                    card_id=card.id, membership_id=mine.id, created_at=clock.now()
                )
            )
        view = task_view(conn, card, reader_of(request), mine)
        return JSONResponse(view)
