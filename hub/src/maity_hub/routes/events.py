"""Reading events, the long-poll, posting messages, redaction (docs/api.md §8)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import replace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, func, select, update
from starlette.concurrency import run_in_threadpool

from maity_hub import (
    CLI_VERSION,
    agent_owners,
    attachment_store,
    attachments,
    card_watches,
    chat_gate,
    chat_request,
    chat_verdicts,
    clock,
    delivered,
    events,
    group_chats,
    idempotency,
    instances,
    longpoll,
    mentions,
    namespace,
    not_listening,
    outside_chat,
    own_approvals,
    project_roles,
    review_delivery,
    reviews,
    vendors,
    wakeups,
)
from maity_hub import tables as t
from maity_hub.access import (
    Membership,
    member_row,
    membership,
    membership_or_none,
    reads_from_outside,
)
from maity_hub.auth.caller import Caller, still_holds
from maity_hub.config import Settings
from maity_hub.deps import AnyCaller, EventsCaller, engine_of, settings_of, wait_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found
from maity_hub.event_views import event_views
from maity_hub.ids import INSTANCE_PATTERN
from maity_hub.models import Strict, Written, markdown
from maity_hub.namespace import ProjectRoute
from maity_hub.principals import member_id
from maity_hub.scopes import OUTSIDE

router = APIRouter(route_class=ProjectRoute)
log = logging.getLogger(__name__)

FALLBACK_SECONDS = 2.0
PAGE_DEFAULT, PAGE_MAX = 50, 200
MESSAGE_TYPES = (
    "interface_change",
    "blocker",
    "go_request",
    "review_result",
    "handover",
    "notice",
    "update",
    "chat",
)


class MessageIn(Written):
    kind: Literal["message"]
    type: str
    to: str | None = None
    attachments: list[str] = Field(default_factory=list)
    body: str = markdown()
    task_id: str | None = None
    conversation_id: str | None = None
    to_instance: str | None = None  # a direct chat message to one instance of the agent (§9.1)
    review: Any = None  # a `review_result`'s object (§8.4), checked in `post_message`
    in_reply_to: Any = None  # the seq a `review_result` answers (§8.4), checked by hand

    @field_validator("body")
    @classmethod
    def _text_or_attachments(cls, value: str, info: ValidationInfo) -> str:
        """A message has text, or names attachments and may then have none (§8.7)."""
        if not value and not info.data.get("attachments"):
            raise PydanticCustomError(
                "string_too_short", "String should have at least 1 character", {"min_length": 1}
            )
        return value


class RedactIn(Strict):
    reason: str = markdown(min_length=1)
    # What the caller means to redact (§8.5); the hub redacts nothing else. Checked by
    # hand, so that any other value, `null` included, is `unknown` and not a type error.
    expect: Any = None


def load_event(conn: Connection, seq: str, reader: Any = None) -> dict[str, Any]:
    row = conn.execute(select(t.event).where(t.event.c.seq == int(seq))).one()
    views = event_views(conn, [row], reader)
    if not views:
        raise not_found()
    return views[0]


def _load_for_caller(conn: Connection, seq: str, request: Request) -> dict[str, Any]:
    """A replay shows the event as the caller saw it the first time: the caller's
    membership in the event's project is the reader (§8.5)."""
    row = conn.execute(select(t.event).where(t.event.c.seq == int(seq))).one()
    slug = namespace.name_of(conn, row.project_id)
    reader = membership_or_none(conn, request.state.caller, slug) if slug else None
    views = event_views(conn, [row], reader)
    if not views:
        raise not_found()
    return views[0]


def _single_read(conn: Connection, mine: Membership, number: int, carried: bool) -> list[Any]:
    """What `GET …/events/{seq}` serves (§8.9): the event list's own read, bounded to this one
    `seq`; the event's row, or nothing for whoever may not read it now. `carried`: a bridge's
    read for the agent (`Maity-For`, §2.3)."""
    rows, _, _ = events.read(
        conn,
        mine.project.id,
        mine.row,
        mine.principal_id,
        number - 1,
        1,
        until=number,
        carried=carried,
    )
    return list(rows)


def _reads_event(conn: Connection, mine: Membership, seq: str) -> bool:
    """Whether an idempotent replay shows the event: what `GET …/events/{seq}` reads (§8.9),
    so a replay shows an event only to whom that read serves it now, and a group chat's message
    to whom that chat's history serves it."""
    number = int(seq)
    if _single_read(conn, mine, number, mine.bridged):
        return True
    # A group chat's message is also read through the chat's history, as its redaction
    # counts it (`_redact_in_group`): someone added later redacts an earlier message there.
    row = conn.execute(select(t.event.c.conversation_id).where(t.event.c.seq == number)).first()
    if row is None or not group_chats.is_group(row.conversation_id):
        return False
    return group_chats.access(conn, row.conversation_id, mine) is not None


_EVENTS_PROJECT = idempotency.column_of(t.event, by="seq", key=int)
_IN_EVENTS_PROJECT = idempotency.in_project(_EVENTS_PROJECT)
idempotency.register(
    "event", _load_for_caller, idempotency.in_project(_EVENTS_PROJECT, _reads_event)
)


# --- reading and waiting -------------------------------------------------------------------


SEQ_MAX = 2**63 - 1  # BIGINT


def parse_after(raw: str | None) -> int | Literal["latest"]:
    if raw is None:
        return 0
    if raw == "latest":
        return "latest"
    if not raw.isascii() or not raw.isdigit() or int(raw) > SEQ_MAX:
        raise invalid({"after": "not_a_seq"})
    return int(raw)


def parse_limit(request: Request) -> int:
    raw_limit = request.query_params.get("limit", str(PAGE_DEFAULT))
    if not raw_limit.isdigit() or not 1 <= int(raw_limit) <= PAGE_MAX:
        raise invalid({"limit": "out_of_range"})
    return int(raw_limit)


@router.get("/projects/{owner}/{slug}/events")
async def read_events(slug: str, request: Request, caller: EventsCaller) -> JSONResponse:
    wait = wait_of(request)
    after_param = parse_after(request.query_params.get("after"))
    limit = parse_limit(request)
    engine = engine_of(request)

    served_param = request.query_params.get("for")
    if after_param == "latest" and wait == 0 and served_param is None:
        # From now on, without the history; acknowledges nothing (§8.3). The same code builds
        # the `head` part of `GET /bootstrap` (§5.4).
        def head() -> dict[str, Any]:
            with engine.begin() as conn:
                return head_body(conn, caller, slug)

        return JSONResponse(await run_in_threadpool(head))

    def start() -> tuple[Caller, Membership, int, bool]:
        with engine.begin() as conn:
            reader = _reader(conn, caller, served_param, request, slug, waiting=wait > 0)
            mine = membership(conn, reader, slug)
            mine.require("project:read")
            # A runner supervises the bridge's session, not the agent it reads for (§15.11).
            # The session's `supervisor` as authentication read it (`_present`): set when the
            # session opens and never changed, so no statement of its own here.
            supervised = (
                caller.kind == "agent" and reader.bridge is None and caller.supervisor is not None
            )
            if after_param == "latest":
                after = events.highest_readable(
                    conn,
                    mine.project.id,
                    mine.row,
                    mine.principal_id,
                    carried=reader.bridge is not None,
                )
            else:
                after = after_param
                if reader.bridge is None:  # a bridge's read for an agent moves no cursor (§2.3)
                    _acknowledge(conn, caller, after)
            not_listening.called(conn, caller.session_id, caller.events_at)
            return reader, mine, after, supervised

    reader, mine, after, supervised = await run_in_threadpool(start)
    carried = reader.bridge is not None
    if after_param == "latest" and wait == 0:
        # A bridge's read for an agent (`for`); without it, `head_body` above (§8.3).
        return answer([], after, superseded=False)

    def gone(conn: Connection) -> bool:
        """The caller's credential was revoked or replaced, or its dashboard session ended
        (a sign-out, a suspension), since the call began: the wait reads nothing more,
        on every replica, not only the one whose registry ended it (§8.3). One statement, the
        rule the look reads too (`still_holds`)."""
        return not conn.execute(select(still_holds(caller))).scalar()

    def read(waking: bool, since: int) -> tuple[list[dict[str, Any]], int] | None:
        """The events after `since` and the new cursor; None when a bridge's connection
        ended or the bridge was isolated or removed since the call began (§2.3)."""
        with engine.begin() as conn:
            # A bridge's own windows as of this admission, beside the agent's (§2.3, §6.2).
            bridge_windows: list[dict[str, int]] = []
            if carried:
                admitted = _carried_windows(conn, reader)
                if admitted is None:
                    return None
                bridge_windows = admitted
            # As of now, not as of the call's start: an isolation, a revoked credential, an
            # ended session or a human's removal that committed since reads nothing more
            # (§6.2, "Isolation", §8.3). An agent's removal revokes its credentials; `active`
            # off alone is no end of an agent's own wait. Ended here too, not only by the
            # process that made the change: that one's registry holds only its own waits
            # (hub/context/replicas.md).
            now_row = conn.execute(select(t.membership).where(t.membership.c.id == mine.id)).first()
            row = mine.row if now_row is None else now_row
            left = caller.kind != "agent" and row.active is not True
            if waking and (left or gone(conn)):
                return None
            if caller.kind == "agent" and waking and events.is_isolated(row):
                return None
            if carried:
                row = events.carried_row(row, bridge_windows)
            if waking:
                rows, examined = events.read_waking(
                    conn,
                    mine.project.id,
                    row,
                    mine.principal_id,
                    since,
                    limit,
                    instance=mine.instance,
                    # The bridge's own credential is not the served agent's (dormancy, §6.17).
                    credential_id=None if carried else caller.credential_id,
                    supervised=supervised,
                    carried=carried,
                )
            else:
                rows, examined, _ = events.read(
                    conn, mine.project.id, row, mine.principal_id, since, limit, carried=carried
                )
            # A human's side is the conversation endpoint (§9); a bridge reading for an agent
            # delivers nothing to it (§2.3).
            if caller.kind == "agent" and not carried:
                events.mark_delivered(conn, rows, mine.principal_id)
            cursor = rows[-1].seq if rows else max(examined, since)
            return event_views(conn, rows, mine), cursor

    def quiet(since: int, waiter: longpoll.Waiter) -> bool:
        """Whether a later pass of the wait may skip its read (tsk-x1rsd4r6htcv): no event of
        the project past `since` but those the waiter skipped (its copy taken here, just
        before the statement, at most `longpoll.SKIPPED_MAX`, each one an event this process
        wrote that cannot concern it, `longpoll.could_concern`; one skipped after the copy is
        in none, so the look sees it and the pass reads), and the reader as the read would
        find it, an agent's row
        present and not isolated, a bridge's connection still carrying it. One statement
        (two with the bridge's check) where the read costs four for an agent or a bridge and
        two for a human, without `BEGIN IMMEDIATE` and the `long_poll` row. Under the project's lock
        `seq` follows commit order (`events.emit`), and the read reads only `seq > since`,
        so it could only answer nothing that wakes. Anything else is not quiet and reads in
        full, which ends the wait or delivers exactly as it does without this check."""
        skipped, _ = waiter.skipped_now()
        with engine.begin() as conn:
            if carried and not _still_carried(conn, reader):
                return False
            top = look(conn, since, skipped)
            if top is False or top is None or top <= since:
                return top is not False
            # The event the look found may have been skipped since the copy: committed, its
            # notice not yet heard (on SQLite the look waits for that writer's lock). Asked
            # once more with a fresh copy, one statement against a read's four.
            again, _ = waiter.skipped_now()
            if top not in again:
                return False
            top = look(conn, since, again)
            return top is not False and (top is None or top <= since)

    def look(conn: Connection, since: int, skipped: frozenset[int]) -> int | None | Literal[False]:
        """`quiet`'s one statement: the project's highest `seq` past `since` but `skipped`, or
        False where the reader's own checks fail."""
        past = [t.event.c.project_id == mine.project.id, t.event.c.seq > since]
        left_out = sorted(seq for seq in skipped if seq > since)
        if left_out:
            past.append(t.event.c.seq.not_in(left_out))
        head = select(func.max(t.event.c.seq)).where(*past).scalar_subquery()
        # In the same statement, so the look stays one: the caller's credential or
        # session still holds (`gone`), not null where it does.
        live = still_holds(caller)
        if caller.kind == "agent":
            found = conn.execute(
                select(t.membership, head.label("head"), live.label("live")).where(
                    t.membership.c.id == mine.id
                )
            ).first()
            if found is None or not found.live or events.is_isolated(found):
                return False
        else:
            found = conn.execute(
                select(t.membership.c.active, head.label("head"), live.label("live")).where(
                    t.membership.c.id == mine.id
                )
            ).first()
            if found is None or not found.live or found.active is not True:
                return False
        top: int | None = found.head
        return top

    if wait == 0:
        found = await run_in_threadpool(read, False, after)
        if found is None:
            return answer([], after, superseded=False)
        return answer(*found, superseded=False)

    async def final_read(since: int) -> JSONResponse:
        """The read before an empty answer of a wait that skipped events (c6d62f26). Not for a
        superseded or ended wait, which answer as at the top of the loop; the read checks the
        reader as every read does. After it, the loop's order: a reader gone (None) answers
        `since`, then a supersession during the read wins over rows and over a failure. A
        read that fails while the process stops (any exception:
        a closing pool raises no one class) answers `since`, which no pass went beyond, as
        the pass without it did; at any other time the failure is the call's, as for every
        other read of the wait."""
        if waiter.superseded:
            return answer([], after, superseded=True)
        if waiter.ended:
            return answer([], since, superseded=False)
        try:
            found = await run_in_threadpool(read, True, since)
        except Exception:
            if waiter.superseded:
                return answer([], after, superseded=True)
            if not longpoll.stopping.is_set():
                raise
            log.warning("a stopping wait's final read failed; its cursor stays", exc_info=True)
            return answer([], since, superseded=False)
        # In the loop's order after its read: a reader gone first, then a supersession.
        if found is None:
            return answer([], since, superseded=False)
        if waiter.superseded:
            return answer([], after, superseded=True)
        return answer(*found, superseded=False)

    key = caller.credential_id or f"session:{caller.human_session}"
    waiter = longpoll.Waiter(
        # One wait per served agent beside the bridge's own: none supersedes another (§2.3).
        key=f"{key}|for:{reader.agent_id}" if carried else key,
        project_id=mine.project.id,
        session_id=caller.session_id,
        loop=asyncio.get_running_loop(),
        membership_id=reader.membership_id,
        bridge_id=reader.bridge.bridge_id if reader.bridge else None,
        bridge_membership_id=reader.bridge.membership_id if reader.bridge else None,
        # Fixed for the wait: no trust or role, which may change while it waits (c6d62f26).
        identity=longpoll.Identity(
            # The membership row's id, a human's too: what `event_watcher` lists (§6.4).
            membership_id=mine.id,
            principal=mine.principal_id,
            instance=mine.instance,
            served=reader.agent_id if carried else None,
        ),
    )
    closed = await wakeups.opened(
        engine,
        "events",
        waiter.key,
        lambda: longpoll.registry.supersede(waiter),
        waiter.started_at,
    )
    longpoll.registry.enter(waiter)
    try:
        deadline = time.monotonic() + wait
        since = after
        passes = 0
        while True:
            if waiter.superseded:
                # Nothing read, nothing delivered, the cursor where it was: the wait that
                # took over owns what came in (§8.3).
                return answer([], after, superseded=True)
            if await request.is_disconnected() or waiter.ended:
                return answer([], since, superseded=False)
            waiter.event.clear()  # an event after this read wakes the next pass
            # The first pass reads; a later one first looks whether anything moved, after the
            # clear above, so an event committed after the look still wakes the pause below.
            # The look leaves out the events the waiter skipped (`Waiter.skip`, copied in
            # `quiet`); a saturated set reads in full instead.
            looked = bool(passes) and not waiter.saturated_now()
            if looked and await run_in_threadpool(quiet, since, waiter):
                found = ([], since)
            else:
                looked = False
                found = await run_in_threadpool(read, True, since)
                if found is not None:
                    waiter.read_up_to(found[1])
            passes += 1
            if found is None:
                return answer([], since, superseded=False)
            items, cursor = found
            if waiter.superseded:
                return answer([], after, superseded=True)
            if items:
                return answer(items, cursor, superseded=False)
            since = cursor  # nothing there wakes us: the next pass starts behind it
            remaining = deadline - time.monotonic()
            if remaining <= 0 or longpoll.stopping.is_set():
                # Also when the process stops: the client simply waits again (§8.3).
                if looked and waiter.skipped_past(since):
                    # The last pass was a look that left skipped events out: one read in full
                    # first, so the items and the cursor are the ones a read on every wake
                    # gives (§8.3), at the deadline as at the shutdown.
                    return await final_read(since)
                return answer([], cursor, superseded=False)
            # The fallback re-read: the slow safety re-check while this process listens for
            # the notices that wake the wait, else every `FALLBACK_SECONDS` (tsk-pekzwky49pa8).
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    waiter.event.wait(), min(remaining, wakeups.fallback(FALLBACK_SECONDS))
                )
    finally:
        closed()
        longpoll.registry.leave(waiter)


SEQ_DIGITS = len(str(SEQ_MAX))


def parse_seq(raw: str) -> int:
    """One event's `seq` from the path, before anything is read (§8.9): `0` or ASCII digits
    without a leading zero, at most 2⁶³ − 1. `068216` is invalid, not 68216."""
    if (
        not raw.isascii()
        or not raw.isdigit()
        or len(raw) > SEQ_DIGITS
        or (len(raw) > 1 and raw[0] == "0")
        or int(raw) > SEQ_MAX
    ):
        raise invalid({"seq": "not_a_seq"})
    return int(raw)


@router.get("/projects/{owner}/{slug}/events/{seq}")
def read_event(slug: str, seq: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """One event by its `seq` (§8.9): exactly what `GET /events?after=<seq − 1>` would serve
    this caller now, plus `conversation_id` for a caller who reads that conversation now. It
    is the event list's own read, bounded to this one `seq`, so the rule is the list's and not
    a copy of it (hub/context/events.md). Whoever may not read the event gets the `not_found`
    of a `seq` nobody has. Reading acknowledges nothing, delivers nothing, wakes nobody and
    does not count as listening (§5.3): it writes nothing.

    A bridge reads for an agent with `Maity-For` only, which the caller already resolved
    (§2.3). §8.9 gives this route the list's `Maity-For` rule and no `for` query, so a `for`
    is refused rather than ignored: ignored, the bridge would get its own answer for the
    agent's, a silent `404` or the bridge's view where it asked for the agent's."""
    if "for" in request.query_params:  # before the seq: both come from the request alone
        raise invalid({"for": "not_allowed"}, "this route reads no for; send Maity-For")
    number = parse_seq(seq)
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)  # not a member here: `not_found`, as for any seq
        mine.require("project:read")
        rows = _single_read(
            conn, mine, number, getattr(caller, "bridge", None) is not None  # `Maity-For`
        )
        if not rows:
            raise not_found()
        views = event_views(conn, rows, mine)
        if not views:
            raise not_found()
        view = views[0]
        from maity_hub.routes import conversations  # it imports this module

        conversation = rows[0].conversation_id
        view["conversation_id"] = (
            conversation
            if conversation is not None and conversations.reads_messages(conn, mine, conversation)
            else None
        )
        return JSONResponse(view)


def _reader(
    conn: Connection,
    caller: Caller,
    served: str | None,
    request: Request,
    slug: str,
    waiting: bool,
) -> Caller:
    """Who reads: the caller, or with `for` the agent its bridge reads for, as its
    `member:` token would (§2.3). `Maity-For` already made the caller that agent; a `for`
    beside it must name the same one."""
    if served is None:
        return caller
    if caller.bridge is not None:
        if served != caller.agent_id:
            raise invalid({"for": "not_maity_for"}, "for names another agent than Maity-For")
        return caller
    from maity_hub import bridges

    return bridges.carry(conn, caller, served, request.url.path, slug, renew_leases=not waiting)


def _carried_windows(conn: Connection, reader: Caller) -> list[dict[str, int]] | None:
    """The bridge's own hidden windows as of now (§6.2) while the connection it reads through
    is live and the bridge an active agent that is not isolated; None otherwise. A long-poll
    outlives the check at its start (§2.3), so each pass's read takes both from here, in one
    statement, rather than the windows from the call's start."""
    assert reader.bridge is not None
    found = conn.execute(
        select(t.membership.c.isolation_windows)
        .select_from(t.bridge)
        .join(t.membership, t.membership.c.id == t.bridge.c.bridge)
        .where(
            t.bridge.c.id == reader.bridge.bridge_id,
            t.bridge.c.live.is_(True),
            t.membership.c.active.is_(True),
            t.membership.c.isolated_since.is_(None),
            t.membership.c.trust.not_in(("guest", "outside")),
        )
    ).first()
    return None if found is None else list(found.isolation_windows or [])


def _still_carried(conn: Connection, reader: Caller) -> bool:
    """The bridge still reads for the agent as of now (`_carried_windows`, §2.3)."""
    return _carried_windows(conn, reader) is not None


def answer(items: list[dict[str, Any]], cursor: int, superseded: bool) -> JSONResponse:
    return JSONResponse(answer_body(items, cursor, superseded))


def answer_body(items: list[dict[str, Any]], cursor: int, superseded: bool) -> dict[str, Any]:
    return {
        "items": items,
        "cursor": cursor,
        "server_time": clock.rfc3339(clock.now()),
        "superseded": superseded,
        "cli_version": CLI_VERSION,
    }


def head_body(conn: Connection, caller: Caller, slug: str) -> dict[str, Any]:
    """`?after=latest&wait=0` without `for` (§8.3): the head, no history, nothing
    acknowledged. `read_events` answers that query with it, and it is the `head` part of
    `GET /bootstrap` (§5.4)."""
    mine = membership(conn, caller, slug)
    mine.require("project:read")
    after = events.highest_readable(
        conn,
        mine.project.id,
        mine.row,
        mine.principal_id,
        carried=getattr(caller, "bridge", None) is not None,  # `Maity-For` (§2.3)
    )
    not_listening.called(conn, caller.session_id, getattr(caller, "events_at", None))
    return answer_body([], after, superseded=False)


def _acknowledge(conn: Connection, caller: Caller, after: int) -> None:
    """`after=N` acknowledges everything up to N for this session in the caller's project
    (§8.3): its position row there."""
    if caller.session_id is None or after <= 0:
        return
    position = t.agent_session_project
    conn.execute(
        update(position)
        .where(
            position.c.session_id == caller.session_id,
            position.c.membership_id == caller.membership_id,
            position.c.acknowledged_seq < after,
        )
        .values(acknowledged_seq=after)
    )


# --- posting messages ------------------------------------------------------------------


def chat_parties(conn: Connection, mine: Any, agent_id: str) -> tuple[Any, Any]:
    """The agent's membership and its owning human's; both must be members (§9), except for
    an agent with trust `outside`, whose owner need not be: its human party is then an
    `outside_chat.OwnerParty`, which names no membership (§9.1, "An outsider's agent and its
    owner")."""
    agent = member_row(conn, mine.project.id, agent_id)
    if agent.agent_id is None:
        raise not_found()
    owner_id = agent_owners.require_owner(conn, agent.agent_id)
    try:
        human = member_row(conn, mine.project.id, owner_id)
    except ApiError:
        if not outside_chat.is_outside(agent):
            raise not_found() from None
        return agent, outside_chat.OwnerParty(owner_id)
    return agent, human


def chat_actor(mine: Any, caller: Caller) -> events.Actor:
    """The actor of a chat write: the caller's membership, or for an owner outside the
    project, who holds none, the human itself (`actor_human_id`, §8.1)."""
    if isinstance(mine, Membership):
        return caller.actor(mine.id)
    return caller.nonmember_actor()


def post_message(
    conn: Connection,
    mine: Any,
    caller: Caller,
    body: MessageIn,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Validate and emit one `message` event; returns its view. The attachments it names
    are bound to it in the same transaction (§8.7). `mine` is the writer's `Membership`, or
    for a chat message in an outsider's agent's direct conversation its owner outside the
    project (`routes.conversations.Outsider`, §9.1)."""
    if body.type not in MESSAGE_TYPES:
        raise invalid({"type": "unknown"})
    if body.type == "update" and body.task_id is None:
        raise invalid({"task_id": "required_for_update"}, "an update is news on a card")
    me = mine.principal_id
    group: Any = None
    agent: Any = None  # a direct chat's parties (`chat_parties`)
    human: Any = None
    review: dict[str, Any] | None = None
    review_stamp: dict[str, Any] | None = None
    if body.type == "review_result":
        review, problems = reviews.check(body.review)
        if problems:
            raise invalid(problems)
    elif body.review is not None:
        raise invalid({"review": "not_allowed"})
    if body.type == "review_result":
        # Who it reaches depends on state another writer changes under the project's lock: the
        # restricted-access setting and set (§6.1), a card's restriction (§6.4), a member's
        # state. So that lock is taken before any of it is read, and the project and the
        # sender's own row are read again under it (`_locked`): what decides the audience is
        # then what holds when the event is written (§8.4). The sender's own scope is checked
        # again on that row: a trust or role change committed before the lock, after the
        # route's check on the row read first, decides whether it may post at all.
        mine = _locked(conn, mine)
        mine.require("events:post")
        assert review is not None
        review_stamp = _review_stamp(conn, mine, caller, review)
    # Presence, not value: an explicit null is refused like any other non-integer (§8.4).
    answered = _answered(conn, mine, body) if "in_reply_to" in body.model_fields_set else None
    if body.to_instance is not None and (
        body.type != "chat"
        or (body.conversation_id is not None and group_chats.is_group(body.conversation_id))
    ):
        raise invalid({"to_instance": "direct_chat_only"}, "an instance is named in a direct chat")
    if body.type == "chat":
        if body.conversation_id is None:
            raise invalid({"conversation_id": "required_for_chat"})
        if body.to is not None:
            raise invalid(
                {"to": "not_for_chat"}, "a chat goes to the other party of its conversation"
            )
    if (
        body.type == "chat"
        and reads_from_outside(mine)
        and (caller.bridge is not None or body.conversation_id != me)
    ):
        # An agent with trust `outside` writes in its own direct conversation alone, and no
        # bridge writes for it there: any other, a group chat's included, is one that does not
        # exist (§2.3, §9.1).
        raise not_found()
    if body.type == "chat" and group_chats.is_group(body.conversation_id):
        assert body.conversation_id is not None
        group = _group_for_posting(conn, mine, body.conversation_id)
        to = group.id
        current = group_chats.stays(conn, group.id)
        audience = group_chats.audience(current)
    elif body.type == "chat":
        assert body.conversation_id is not None
        if caller.bridge is not None:
            # A bridge reads the direct conversation as an observer, on either route (§2.3).
            raise ApiError(
                403,
                "forbidden",
                "a bridge does not write in the direct conversation",
                {"reason": "bridge_observer"},
            )
        try:
            agent, human = chat_parties(conn, mine, body.conversation_id)
        except ApiError:
            raise invalid({"conversation_id": "not_a_conversation"}) from None
        parties = [agent.agent_id, human.human_id]
        outside = outside_chat.is_outside(agent)
        if me not in parties:
            if outside:  # the outsider's chat is its two parties' alone, unseen (§9.1)
                raise invalid({"conversation_id": "not_a_conversation"})
            raise forbidden(message="only the two parties write in a conversation")
        to = parties[1] if me == parties[0] else parties[0]
        if outside and body.attachments:
            # Nothing beyond their text, from either party (§9.1): before any upload is read.
            raise invalid({"attachments": "outside_chat"}, "this chat carries no attachments")
        if agent.isolated_since is not None and not (outside and me == parties[1]):
            # Nothing reaches an isolated agent (§6.2), but for its owner's message in the
            # outsider's chat, the owner's own channel (§9.1, the lead's ruling of 2026-11-28).
            raise invalid({"to": "isolated"}, "the agent is isolated")
        audience = [f"member:{p}" for p in parties]
        if body.to_instance is not None:
            # The human's message wakes exactly one instance of the agent, resolved as an
            # address in a message's `to` is; the whole team still reads it (§9.1, §8.2).
            if me != parties[1]:
                raise invalid({"to_instance": "human_only"}, "only the human names an instance")
            if not INSTANCE_PATTERN.fullmatch(body.to_instance):
                raise invalid({"to_instance": "not_an_instance"})
            target = instances.addressed(
                conn, agent.id, parties[0], body.to_instance, "to_instance"
            )
            audience = [target, f"member:{parties[1]}"]
    else:
        if body.conversation_id is not None:
            raise invalid({"conversation_id": "chat_only"})
        if body.to is None and body.type not in ("update", "review_result"):
            raise invalid({"to": "required"})
        to = body.to
        if to is None:
            # An update reaches the card's watchers, which `emit` adds (§6.4); a review result
            # its author and both leads, added below (§8.4).
            target = f"member:{me}"
        elif reads_from_outside(mine) and (to == "all" or to.startswith(("role:", "trust:"))):
            # A writer with trust `outside` names only itself and the members it reads (§2.3,
            # "What it reads"; §8.4): `all`, a role and a trust are refused as a hidden member
            # is, before any role is looked up, so the answer says nothing of the project's
            # roles (hub/context/trust.md).
            raise invalid({"to": "not_a_member"})
        elif to == "all":
            target = "all"
        elif to.startswith(("role:", "trust:")):
            from maity_hub.scopes import token_known

            if not token_known(to, project_roles.names(mine.project)):
                raise invalid({"to": "unknown_role"})
            target = to
        else:
            principal, instance = instances.split_address(to)
            try:
                addressee = member_row(conn, mine.project.id, principal)
            except ApiError:
                raise invalid({"to": "not_a_member"}) from None
            if reads_from_outside(mine) and principal != me:
                from maity_hub import public_members

                person = public_members.members(conn, mine.project.id, only=[addressee.id]).get(
                    addressee.id
                )
                if person is None or not person.shown:
                    raise invalid({"to": "not_a_member"})
            if addressee.isolated_since is not None:
                raise invalid({"to": "isolated"}, "the agent is isolated")
            # One instance of a team: its token wakes only it, the team reads it; a replaced
            # instance's address reaches its successor (§8.2).
            target = (
                instances.token(principal, None)
                if instance is None
                else instances.addressed(conn, addressee.id, principal, instance, "to")
            )
        audience = list(dict.fromkeys([target, f"member:{me}"]))
    if body.task_id is not None:
        query = select(t.card.c.id).where(
            t.card.c.id == body.task_id, t.card.c.project_id == mine.project.id
        )
        if reads_from_outside(mine):
            from maity_hub import public_cards

            query = query.where(public_cards.outside_clause())
        found = conn.execute(query).first()
        if found is None:
            raise invalid({"task_id": "unknown_task"})
    mentioned: list[dict[str, Any]] = []
    if group is not None:
        # Against the chat's participants only; anyone else's handle stays text, and
        # each participant mentioned but the writer counts one ping (§8.6).
        inside = {member_id(s) for s in current if not s.waiting}  # §9.6
        mentioned = mentions.resolve(
            conn, mine.project.id, body.body, "body", reader=mine, among=inside, groups=True
        )
        charged = set(mentions.members(mentioned))
        if mentions.has_all(mentioned):
            # `@all` reaches every participant but the writer, a waiting agent (§9.6) and an
            # agent with trust `outside`, which takes part in no group chat (§2.3): one ping
            # each, together with the names the text gives, the write charged whole (§8.6).
            # Names resolve among the non-waiting participants only, so the union with the
            # names is this one eligible set: an outside agent named beside `@all` is not
            # charged either (§8.6 "Rate"; review A3104).
            charged = {
                member_id(s)
                for s in current
                if not s.waiting and not (s.agent_id and s.trust == OUTSIDE)
            }
        mentions.charge(conn, mentions.PINGS, mine.id, len(charged - {me}))
        # An instance mention wakes the instance it comes down to, a successor when the one
        # named was replaced (§8.2, §8.6): `events.wakes` reads that token, not the written id.
        audience = list(
            dict.fromkeys(
                [
                    *audience,
                    *(
                        mentions.instance_token(
                            conn, mine.project.id, m["member_id"], m["instance"]
                        )
                        for m in mentioned
                        if m["instance"] is not None
                    ),
                ]
            )
        )
    elif body.type != "chat":  # a direct chat stays between its two parties (§8.6)
        mentioned = mentions.resolve(conn, mine.project.id, body.body, "body", reader=mine)
        roles = _roles(conn, mine.project.id, mentions.members(mentioned))
        # Only what `to` does not reach already, judged per token (§8.2): a team mention
        # is reached by `all`, its role or its own `member:`; an instance mention only by
        # `all`, its role or its own `instance:` token — `to` naming the team wakes the
        # instances its wake rule chooses, not necessarily the one named (§8.6); a dormant
        # instance only by its own token (§6.17). The mention stays either way.
        pinged: dict[str, str] = {}  # token -> member
        for m in mentioned:
            token = mentions.instance_token(conn, mine.project.id, m["member_id"], m["instance"])
            reached = (
                "all" in audience
                or token in audience
                or bool(roles[m["member_id"]] & set(audience))
            )
            if m["instance"] is not None and instances.token_is_dormant(
                conn, mine.project.id, token
            ):
                reached = token in audience  # a dormant instance is reached by its token alone
            if not reached:
                pinged[token] = m["member_id"]
        mentions.charge(conn, mentions.PINGS, mine.id, len({m for m in pinged.values() if m != me}))
        audience = list(dict.fromkeys([*audience, *pinged]))
    # The card's own flow stays open (§9.6, "The work channel stays open"): an update's
    # watchers by a watch of their own, a review result's author and two leads (§8.4). `to`
    # and a mention reach anyone else only through the gate below.
    passes: list[str] = []
    # An update's watchers are read once: `events.emit` stores this same list as the event's
    # private watcher list (§6.4), and only a watcher on it passes, so a watch or unwatch
    # committed meanwhile cannot leave an agent exempt but unlisted.
    watching: list[int] | None = None
    # Its watchers by a watch that comes with a dependent card (§6.4): no consent of their
    # side, so they reach it through the gate, and leave the list where it holds them.
    derived: dict[str, int] = {}
    if review is not None:
        audience, passes = _deliver_review(conn, mine, body.task_id, review, audience, answered)
    elif body.type == "update" and body.task_id is not None:
        watching = card_watches.at_write(conn, body.task_id)
        agents = _watching_agents(conn, watching)
        own = card_watches.own(conn, body.task_id)
        passes = [a for a, m in agents.items() if m in own]
        derived = {a: m for a, m in agents.items() if m not in own}
    if body.type == "chat":  # where a chat text may cross the owner boundary (§9.6)
        chat_gate.boundary(conn, mine.project.id, body.body)
    # A work message from another side reaches an agent only on its owner's yes (§9.6).
    audience, held = chat_gate.hold(
        conn, mine.project.id, mine, body.type, audience, passes, derived
    )
    if watching is not None and held:
        dropped = {derived[a] for a in held if a in derived}
        watching = [m for m in watching if m not in dropped]
    named = attachments.bind(conn, mine, body.attachments, settings)
    payload = {
        "type": body.type,
        "to": to,
        "body": body.body,
        "conversation_id": body.conversation_id,
        "task_id": body.task_id,
        "mentions": mentioned,
        "attachments": [attachments.meta(r) for r in named],
        "held": held,
    }
    if group is not None:  # where an agent that lost the chat answers (§9.4)
        payload["conversation"] = {"id": group.id, "kind": "group", "title": group.title}
    if body.type == "chat":  # the instance a direct chat message names, as written (§9.1)
        payload["to_instance"] = body.to_instance
    record: tuple[bool, int | None] | None = None
    if review is not None:  # what a review result judged and read, and what it answers (§8.4)
        payload["review"] = review
        # Beside `review`, not inside it: the hub's stamp, never the sender's (§6.36).
        payload["review_stamp"] = review_stamp
        payload["in_reply_to"] = answered.seq if answered is not None else None
        # §2.3 "Own approvals": whether its author stands as a signer now, under the project
        # lock, recorded with the event and never reconstructed; and the pull request its
        # subject names, so the card it names finds it.
        named_pr = review_delivery.PULL_REQUEST.fullmatch(review["subject"].strip())
        record = (
            own_approvals.signer_when_posted(
                conn, mine.project, mine.row, bridged=caller.bridge is not None
            ),
            own_approvals.pr_in_range(int(named_pr.group(1)) if named_pr is not None else None),
        )
        # Stored, whatever its `to`, and held for every recipient included: the hold is the
        # recipients' gate, the review was written (§6.2, "Last delivered"). `mine` is the
        # membership `_locked` read above; a bridge's counts on the served member alone.
        delivered.record(conn, mine, caller.credential_id, delivered.REVIEW_RESULT, clock.now())
    as_member = isinstance(mine, Membership)  # else an owner outside, who writes as no member
    written = events.emit_row(
        conn,
        mine.project.id,
        "message",
        audience,
        payload,
        actor=chat_actor(mine, caller),
        subject=("task", body.task_id) if body.task_id else None,
        conversation_id=body.conversation_id,
        card_watchers=watching,
        review_record=record,
        actor_row=mine.row if as_member else None,
    )
    seq = written.seq
    attachments.attach(conn, named, seq)
    if held:  # the owner of each agent it was held for is asked (§9.6, "The request")
        chat_request.note_held_by(conn, mine, seq, body.type, held)
    if group is not None:  # whoever speaks has read up to there (§9.2)
        remember_read(conn, mine.id, group.id, seq)
    if agent is not None and me == agent.agent_id:
        # An owner who is no member hears of it by an account record (§9.1, §18.1).
        outside_chat.notify(conn, mine.project.id, agent, human, seq)
    # The view from the row as written, not read back (tsk-vq4aph0fd6bs): what `load_event`
    # gives, which `tests/test_event_view_as_written.py` holds for every kind of message.
    views = event_views(conn, [written], mine if as_member else None)  # an owner outside: none
    if not views:
        raise not_found()
    return views[0]


def _watching_agents(conn: Connection, watching: list[int]) -> dict[str, int]:
    """The agents among an update's watchers (§6.4, `card_watches.at_write`), the list
    `events.emit` stores for it, each with its membership."""
    if not watching:
        return {}
    m = t.membership.c
    return {
        str(a): int(i)
        for a, i in conn.execute(
            select(m.agent_id, m.id).where(m.id.in_(watching), m.agent_id.is_not(None))
        ).all()
    }


def _locked(conn: Connection, mine: Membership) -> Membership:
    """The caller's membership with the project row and its own row as read under the
    project lock, as `locked_membership`: a setting, a restriction or a member's state committed
    before this is seen, and none commits after it until the event is written."""
    project = events.lock_project(conn, mine.project.id)
    row = conn.execute(
        select(t.membership).where(t.membership.c.id == mine.id, t.membership.c.active.is_(True))
    ).first()
    if row is None:  # the membership ended meanwhile
        raise not_found()
    return replace(mine, project=project, row=row)


def _review_stamp(
    conn: Connection, mine: Membership, caller: Caller, review: dict[str, Any]
) -> dict[str, Any]:
    """`review_stamp` for the review result `mine` writes now (§6.36, "The vendor"), read under
    the project lock `_locked` took: the project's `review_approvals` and the sender's row as
    they stand when the event is written. A human names no model (`not_allowed`); an agent whose
    session reports none, or a bridge for the agent it serves, names one while the project asks
    for approvals (`required`), and nothing is stored then. `kind` is the sender's standing then,
    for display only: `human`, `outside` (an outside agent, §2.3 "Own approvals") or `own`."""
    declared = vendors.declared_model(review)  # a blank one counts as none (§6.36)
    if mine.row.human_id is not None:
        if review.get("model") is not None:  # a human names none, blank or not
            raise invalid({"review.model": "not_allowed"}, "a human names no model")
        return vendors.stamp(caller, None, vendors.HUMAN)
    if (
        declared is None
        and vendors.session_model(caller) is None
        and (mine.project.review_approvals or 0) > 0
    ):
        raise invalid({"review.model": "required"}, vendors.REQUIRED_MESSAGE)
    outside = own_approvals.outside_agent(conn, mine.project, str(mine.row.agent_id))
    return vendors.stamp(caller, declared, "outside" if outside else "own")


def _answered(conn: Connection, mine: Membership, body: MessageIn) -> Any:
    """The event row a message's `in_reply_to` names (§8.4): only a `review_result` takes it;
    a positive integer; a message of this project that is no conversation's (a redacted one
    included: the event keeps its conversation and its actor) and that the sender reads under
    §8.9's rule now. One it cannot read answers as one that does not exist."""
    if body.type != "review_result":
        raise invalid({"in_reply_to": "not_allowed"})
    value = body.in_reply_to
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise invalid({"in_reply_to": "format"})
    row = (
        conn.execute(
            select(t.event).where(t.event.c.seq == value, t.event.c.project_id == mine.project.id)
        ).first()
        if value <= SEQ_MAX
        else None
    )
    # The single-event read alone (§8.9), without a replay's group-history fallback: a group
    # chat message seen only through that history is no event this sender reads here.
    if row is None or not _single_read(conn, mine, value, mine.bridged):
        raise invalid({"in_reply_to": "unknown_event"})
    if row.kind != "message" or row.conversation_id is not None:
        raise invalid({"in_reply_to": "not_a_message"})
    return row


def _deliver_review(
    conn: Connection,
    mine: Membership,
    task_id: str | None,
    review: dict[str, Any],
    audience: list[str],
    answered: Any = None,
) -> tuple[list[str], list[str]]:
    """A review result's author, the orderer (the author of the message `in_reply_to` names,
    `answered`) and both leads (§8.4), and those members: the card's own flow, which the §9.6
    gate leaves open; without a resolved card (neither `task_id` nor the exact-PR subject names
    one, §8.4) only the orderer and the leads. The author's and the orderer's instances take
    the place of their member's `member:` token that `to` or a mention put in the audience, and
    each is added unless the audience holds that same instance token. A member token (a lead, or an
    author whose card was claimed for the team) is added unless `to` or a mention reaches the
    member already: one of its role or trust tokens, or a token of its own. `all` counts for
    neither: it does not wake a supervised member, and beside it an added token wakes only such
    a one. One that then reaches nobody but its sender is `invalid`."""
    sender = conn.execute(select(t.membership).where(t.membership.c.id == mine.id)).one()

    # An orderer whose message reached the sender only through `all`, a role or a trust token
    # has no exemption from the gate (§8.4): it is added only where the gate would let the
    # sender reach it anyway, and never held, so its owner is not asked for a consent the
    # sender did not seek by addressing it. It is judged before recipients are de-duplicated,
    # so an orderer left out does not displace a lead of the same member (review A1882).
    def admits(r: review_delivery.Recipient) -> bool:
        return not chat_gate.hold(conn, mine.project.id, mine, "review_result", [r.token])[1]

    # A sender that reads from outside finds a subject's pull request only among the cards it
    # reads (§2.3, §8.4): a miss answers as a number no card names, and reaches no author.
    found = review_delivery.recipients(
        conn,
        mine.project,
        sender,
        task_id,
        review,
        answered,
        mine.instance,
        admits,
        outside=reads_from_outside(mine),
    )
    # The reviewer means the author and the orderer: the member id would wake other instances
    # by the agent's `wake` rule (§6.18). The payload's `to` stays as written.
    meant: dict[str, list[str]] = {}
    for r in found:
        if r.token.startswith("instance:"):
            meant.setdefault(f"member:{r.member_id}", []).append(r.token)
    audience = list(
        dict.fromkeys(replaced for token in audience for replaced in meant.get(token, [token]))
    )
    roles = _roles(conn, mine.project.id, [r.member_id for r in found])
    reached_members = {
        token.split(":", 1)[1].split("#", 1)[0]
        for token in audience
        if token.startswith(("member:", "instance:"))
    }
    added = [
        r.token
        for r in found
        if (
            r.token not in audience
            if r.token.startswith("instance:")
            else not (
                r.member_id in reached_members
                or bool(roles.get(r.member_id, set()) & set(audience))
            )
        )
    ]
    audience = list(dict.fromkeys([*audience, *added]))
    if set(audience) <= {f"member:{mine.principal_id}"}:
        raise invalid({"to": "required"}, "a review result that reaches nobody but its sender")
    return audience, [r.member_id for r in found if r.ungated]


def _group_for_posting(conn: Connection, mine: Membership, conversation_id: str) -> Any:
    """The open group chat the caller takes part in (§9.2), read under the project lock:
    a leave or a close that commits first is seen, so no stale post gets through and
    the audience is the participants as of the write."""
    events.lock_project(conn, mine.project.id)
    group = group_chats.find(conn, mine.project.id, conversation_id)
    found = group_chats.access(conn, conversation_id, mine) if group is not None else None
    # An agent with trust `outside` takes part in no group chat: not told it waits (§2.3).
    waits = found is None and group is not None and not reads_from_outside(mine)
    if waits and chat_gate.waiting(conn, group.id, mine.id):
        raise chat_gate.refuse_waiting()  # it does not post before its owner's yes (§9.6)
    if found is None:
        raise invalid({"conversation_id": "not_a_conversation"})
    if found == "observer":
        raise ApiError(
            403, "forbidden", "an owner reads along and does not post", {"reason": "observer"}
        )
    if group.hub_thread:
        raise group_chats.round_thread()
    group_chats.refuse_closed(group)
    return group


def remember_read(conn: Connection, reader: int, conversation_id: str, seq: int) -> None:
    """Move the reader's read mark in a conversation up to `seq`, never down."""
    from maity_hub.conversation_list import move_read_mark

    if conn.dialect.name == "postgresql":  # a human reader's held bells look again
        human_id = conn.execute(
            select(t.membership.c.human_id).where(t.membership.c.id == reader)
        ).scalar()
        if human_id is not None:
            wakeups.ring(conn, "bell", human_id)
    move_read_mark(conn, reader, conversation_id, seq)


def _roles(conn: Connection, project_id: str, principals: list[str]) -> dict[str, set[str]]:
    """The tokens of each mentioned member, to tell who `to` already reaches."""
    from maity_hub.scopes import tokens_of

    if not principals:
        return {}
    rows = conn.execute(
        select(
            t.membership.c.agent_id,
            t.membership.c.human_id,
            t.membership.c.trust,
            t.membership.c.role,
            t.membership.c.role_base,
        ).where(
            t.membership.c.project_id == project_id,
            t.membership.c.active.is_(True),
            t.membership.c.agent_id.in_(principals) | t.membership.c.human_id.in_(principals),
        )
    ).all()
    return {member_id(r): tokens_of(r.trust, r.role, r.role_base) for r in rows}


def writer(
    conn: Connection,
    caller: Caller,
    slug: str,
    *,
    conversation_id: str | None = None,
    seq: int | None = None,
) -> Membership:
    """The caller's membership for a write in a chat (a post, a change to the chat, a
    redaction). An owner outside the project gets `forbidden` with `reason: observer` only
    for a chat it reads along: the chat named by `conversation_id`, or the one the event
    `seq` belongs to. For anything else, a chat it does not read, a project event, an
    unknown id, it gets `not_found` like every other write and read (§9.2)."""
    try:
        return membership(conn, caller, slug)
    except ApiError:
        from maity_hub.routes.conversations import outsider

        found = outsider(conn, caller, slug)
        if found is None:
            raise
        if seq is not None:
            conversation_id = conn.execute(
                select(t.event.c.conversation_id).where(
                    t.event.c.seq == seq,
                    t.event.c.project_id == found.project.id,
                    t.event.c.kind.in_(CHAT_TEXTS),
                )
            ).scalar()
        if (
            group_chats.is_group(conversation_id)
            and group_chats.find(conn, found.project.id, conversation_id or "") is not None
            and group_chats.access(conn, conversation_id or "", found) == "observer"
        ):
            raise ApiError(
                403, "forbidden", "an owner outside reads along only", {"reason": "observer"}
            ) from None
        if (
            seq is not None
            and conversation_id is not None
            and not group_chats.is_group(conversation_id)
            and outside_chat.owner_reads(
                conn, found.project.id, found.principal_id, conversation_id
            )
        ):
            # Its own agent's chat with trust `outside`: it posts there, but redacts nothing,
            # holding no scope in the project (§9.1, the lead's ruling of 2026-11-28).
            raise ApiError(
                403, "forbidden", "an owner outside redacts nothing", {"reason": "observer"}
            ) from None
        raise


@router.post("/projects/{owner}/{slug}/events")
def post_event(slug: str, body: MessageIn, request: Request, caller: AnyCaller) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        # A chat post is a write in a chat an owner outside may read along; any other
        # message is not, and stays `not_found` for it (§9.2).
        mine = (
            writer(conn, caller, slug, conversation_id=body.conversation_id)
            if body.type == "chat"
            else membership(conn, caller, slug)
        )
        if not (body.type == "chat" and mine.trust == "guest"):
            mine.require("events:post")  # a guest chats in its conversations only (§2.3)
        view = post_message(conn, mine, caller, body, settings_of(request))
        return idempotency.Outcome(201, "event", str(view["seq"]), view)

    return idempotency.run(engine_of(request), request, caller, action)


# --- redaction --------------------------------------------------------------------------------


@router.post("/projects/{owner}/{slug}/events/{seq}/redact")
def redact(
    slug: str,
    seq: Annotated[int, Path(ge=1, le=SEQ_MAX)],
    body: RedactIn,
    request: Request,
    caller: AnyCaller,
) -> JSONResponse:
    if "expect" in body.model_fields_set and body.expect != "closed_chat_message":
        raise invalid({"expect": "unknown"}, "expect names closed_chat_message or is left out")

    store = attachment_store.optional_store(settings_of(request))

    def action(conn: Connection) -> idempotency.Outcome:
        mine = writer(conn, caller, slug, seq=seq)
        row = conn.execute(
            select(t.event).where(t.event.c.seq == seq, t.event.c.project_id == mine.project.id)
        ).first()
        if reads_from_outside(mine) and (row is None or row.actor_membership != mine.id):
            # An agent with trust `outside` names only its own events (§2.3 "What it
            # writes"): any other `seq`, one it reads included, is `not_found` before any
            # scope is asked, so no refusal tells it what the `seq` is. Its own is then
            # refused as any agent's is.
            raise not_found()
        if row is not None and group_chats.is_group(row.conversation_id):
            # A group chat's own rule: a place in the chat, no scope (§8.5).
            return _redact_in_group(conn, mine, caller, row, body, store)
        if row is None or row.kind != chat_verdicts.KIND or row.conversation_id is None:
            # A direct chat's verdict is redacted as its message, by the human party, which
            # needs no scope for it (§9.7); its rule follows below.
            mine.require("events:admin")
        if row is None:
            raise not_found()
        # What the caller cannot read does not exist for it; no later refusal may say
        # otherwise (§8.5).
        if not events.readable_by(
            row, mine.row, mine.principal_id, events.hidden_redactions(conn, [row], mine.row)
        ):
            raise not_found()
        if row.kind == chat_verdicts.KIND and mine.kind != "human":
            raise humans_only("an agent never redacts; it asks a human in the chat")
        # The tombstone's event reaches whoever could read the event, never more (§8.5).
        audience = list(row.audience or [])
        if row.conversation_id is not None:
            # A chat is redacted only by its human party; to anyone else it does not
            # exist, and the tombstone's event goes to the two parties (§8.5). Checked
            # first: no later refusal may tell anyone else that the event exists.
            _, human = chat_parties(conn, mine, row.conversation_id)
            if mine.id != human.id:
                raise not_found()
            audience = [f"member:{row.conversation_id}", f"member:{human.human_id}"]
        if row.kind == "event_redacted":  # a tombstone's record is not itself redacted
            raise ApiError(
                400, "invalid", "a redaction cannot be redacted", {"reason": "already_redacted"}
            )
        # Compared only for an event the caller could redact without it (§8.5): `expect`
        # never tells anyone else what a `seq` is. No group chat's message comes here.
        if "expect" in body.model_fields_set:
            raise invalid({"expect": "mismatch"}, "the event is not a closed group chat's message")
        _tombstone(conn, mine, caller, row, body.reason, audience, store)
        return idempotency.Outcome(200, "event", str(seq), load_event(conn, str(seq), mine))

    return idempotency.run(engine_of(request), request, caller, action)


def _tombstone(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    row: Any,
    reason: str,
    audience: list[str],
    store: attachment_store.BlobStore | None = None,
) -> None:
    """The one mutation the log allows, itself on record (§8.5); a second redaction of
    the same event changes nothing."""
    tombstone(
        conn,
        mine.project.id,
        row,
        reason,
        audience,
        mine.principal_id,
        caller.actor(mine.id),
        store,
    )


def tombstone(
    conn: Connection,
    project_id: str,
    row: Any,
    reason: str,
    audience: list[str],
    by: str | None,
    actor: events.Actor,
    store: attachment_store.BlobStore | None = None,
) -> None:
    """`_tombstone` by any actor: moderation redacts as the hub, `by` null (§16.8)."""
    if row.redacted:
        return
    stone = {
        "redacted": True,
        "reason": reason,
        "by": by,
        "at": clock.rfc3339(clock.now()),
    }
    # Only the first of two concurrent redactions writes and is announced; the other
    # answers with the tombstone that stands, as a repeat does.
    won = conn.execute(
        update(t.event)
        .where(t.event.c.seq == row.seq, t.event.c.redacted.is_(False))
        .values(payload=stone, redacted=True)
    ).rowcount
    if won != 1:
        return
    if row.kind == "message":
        attachments.redact_message(conn, row.seq, by, store)
    if row.kind == chat_verdicts.KIND:
        # The verdict it set stays, its sentence goes with the event's text: the row kept
        # it apart from the payload, and a redaction leaves no copy of the text (§9.7).
        chat_verdicts.redact_sentence(conn, row.seq)
    marker = (row.payload or {}).get("jour_fixe") if row.kind == "message" else None
    if marker:  # a round's statement or post: its copy in the round goes with it (§20.8)
        from maity_hub.jourfixe import exchange

        exchange.redact_copy(
            conn,
            marker,
            {k: v for k, v in stone.items() if k != "redacted"},
            actor,
        )
    events.emit(
        conn,
        project_id,
        "event_redacted",
        audience,
        {"seq": row.seq, "reason": reason},
        actor=actor,
        subject=("event", str(row.seq)),
        # A chat's notice is the chat's, as the message was: no see-all reaches it.
        conversation_id=row.conversation_id,
    )


# What a chat's redaction takes out: a message, and a verdict on one, redacted as a message of
# its conversation (§8.5, §9.7).
CHAT_TEXTS = ("message", chat_verdicts.KIND)


def _not_a_participant() -> ApiError:
    return ApiError(
        403, "forbidden", "only a human in the chat redacts here", {"reason": "not_a_participant"}
    )


def _redact_in_group(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    row: Any,
    body: RedactIn,
    store: attachment_store.BlobStore | None = None,
) -> idempotency.Outcome:
    """§8.5 in a group chat: any human participant now, no agent; once the chat closed,
    its former human participants, and a human with `members:admin` blind, by `seq`."""
    events.lock_project(conn, mine.project.id)
    # The caller's membership and role, the event, the chat and who is in it, all as of
    # the lock: a demotion or a removal that commits first is never overtaken.
    mine = membership(conn, caller, namespace.full_name(conn, mine.project))
    row = conn.execute(select(t.event).where(t.event.c.seq == row.seq)).one()
    group = group_chats.find(conn, mine.project.id, row.conversation_id)
    closed = group.closed_at is not None
    hidden = events.hidden_redactions(conn, [row], mine.row)
    blind = False
    # Readable through the log, or through the chat's history (`before`, §9.2): someone
    # added later reads the earlier messages there, so may take a secret out of them.
    readable = events.readable_by(row, mine.row, mine.principal_id, hidden) or (
        group_chats.access(conn, group.id, mine) is not None
    )
    if not readable:
        if not (closed and mine.kind == "human" and mine.may("members:admin")):
            raise not_found()
        if row.kind not in CHAT_TEXTS:  # only a message or a verdict is redacted blind
            raise not_found()
        blind = True
    if row.kind == "event_redacted":
        raise ApiError(
            400, "invalid", "a redaction cannot be redacted", {"reason": "already_redacted"}
        )
    if row.kind not in CHAT_TEXTS:  # a chat's own record (created, updated) holds no text
        raise ApiError(400, "invalid", "only a message is redacted", {"reason": "not_a_message"})
    if not blind:
        if mine.kind != "human":
            raise humans_only("an agent never redacts; it asks a human in the chat")
        if not closed and group_chats.stay(conn, group.id, mine.id) is None:
            raise _not_a_participant()  # an owner reading through its agent, a former one
        former = group_chats.last_stay(conn, group.id, mine.id) is not None
        if closed and not former and not mine.may("members:admin"):
            raise _not_a_participant()
    if "expect" in body.model_fields_set and not (closed and row.kind in CHAT_TEXTS):
        raise invalid({"expect": "mismatch"}, "the event is not a closed group chat's message")
    current = group_chats.stays(conn, group.id)
    audience = group_chats.audience(current)
    if closed:
        everyone = group_chats.stays(conn, group.id, current=False)
        audience += [f"member:{s.human_id}" for s in everyone if s.human_id]
        audience.append(f"member:{mine.principal_id}")
    _tombstone(conn, mine, caller, row, body.reason, list(dict.fromkeys(audience)), store)
    if blind:  # never the event: its actor and audience are not the admin's to read
        return idempotency.Outcome(200, "blind_redaction", str(row.seq), _blind(row.seq))
    return idempotency.Outcome(200, "event", str(row.seq), load_event(conn, str(row.seq), mine))


def _blind(seq: int) -> dict[str, Any]:
    return {"seq": seq, "redacted": True}


# A blind redaction's answer is `{seq, redacted}` alone, and its event was never the
# redacting admin's to read (§8.5): the replay checks the project, not the event.
idempotency.register(
    "blind_redaction",
    idempotency.plain(lambda _conn, seq: _blind(int(seq))),
    _IN_EVENTS_PROJECT,
)
