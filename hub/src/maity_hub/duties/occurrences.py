"""Occurrences (docs/api.md §21.2, §21.3): one due time of a duty, its view, offer and atomic
take for role duties, its close by the holder, a keeper or the hub, the snooze, and the
escalation with its owner's inbox request.

`unanswered` goes back to 0 when the holder or a keeper closes the occurrence (`done`,
`skipped`), never when the hub ends it; a snooze leaves it as it is (§21.3, "Snooze"); an
acknowledgement of a `duty_due` alone answers nothing."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, func, insert, select, update

from maity_hub import agent_owners, clock, events, instances, member_views, namespace
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.duties import duties
from maity_hub.duties import schedule as sched
from maity_hub.errors import ApiError, invalid, not_found
from maity_hub.events import Actor
from maity_hub.ids import new_id
from maity_hub.principals import handles_of, member_id, principal_id
from maity_hub.scopes import OUTSIDE

EXPIRY = timedelta(hours=24)  # a `pending` occurrence ends `missed` (§21.2)
SNOOZE_MIN, SNOOZE_MAX = 15, 1440
SNOOZE_MARGIN = timedelta(minutes=15)  # one reminder still before the end (§21.3)
NOTE_BYTES = 1024
PACKET_BODY_BYTES = 1024


def not_holder() -> ApiError:
    return ApiError(
        403, "forbidden", "only the occurrence's holder does that", {"reason": "not_holder"}
    )


def not_in_role() -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "only an active agent member of the duty's role takes it",
        {"reason": "not_in_role"},
    )


def closed_conflict() -> ApiError:
    return ApiError(409, "conflict", "the occurrence is closed", {"reason": "occurrence_closed"})


def taken_conflict(holder_principal: str | None, instance: str | None) -> ApiError:
    return ApiError(
        409,
        "conflict",
        "the occurrence is already taken",
        {
            "reason": "occurrence_taken",
            "holder": {"member_id": holder_principal, "instance": instance},
        },
    )


def snooze_limit() -> ApiError:
    return ApiError(
        409, "conflict", "no snooze is left, or it would end too late", {"reason": "snooze_limit"}
    )


# --- reading ----------------------------------------------------------------------------------


def find(conn: Connection, project_id: str, occurrence_id: str, *, lock: bool = False) -> Any:
    c = t.duty_occurrence.c
    query = select(t.duty_occurrence).where(c.project_id == project_id, c.id == occurrence_id)
    row = conn.execute(query.with_for_update() if lock else query).first()
    if row is None:
        raise not_found()
    return row


def pending_of(conn: Connection, duty_id: str) -> list[Any]:
    c = t.duty_occurrence.c
    return list(
        conn.execute(
            select(t.duty_occurrence).where(c.duty_id == duty_id, c.state == "pending")
        ).all()
    )


def view(conn: Connection, row: Any, holders: dict[int, str] | None = None) -> dict[str, Any]:
    """The occurrence as §21.2 shows it; a list passes `holders` (`principal_ids` of its
    page), so a page reads them once."""
    if row.holder_member_id is None:
        holder_view = None
    else:
        holder = (
            holders[row.holder_member_id] if holders else principal_id(conn, row.holder_member_id)
        )
        holder_view = {"member_id": holder, "instance": row.holder_instance}
    return {
        "id": row.id,
        "duty_id": row.duty_id,
        "due_at": clock.rfc3339(row.due_at),
        "holder": holder_view,
        "offered_to": list(row.offered_to or []),
        "state": row.state,
        "reminders": row.reminders,
        "unanswered": row.unanswered,
        "snoozes": row.snoozes,
        "next_remind_at": clock.rfc3339_or_none(row.next_remind_at),
        "escalated_at": clock.rfc3339_or_none(row.escalated_at),
        "missed_slots": row.missed_slots,
        "cover": row.cover,
        "closed": row.closed,
    }


def text_of(duty: Any | None) -> dict[str, Any]:
    """The duty's text and its authors (§21.2, "Its duty's text"); null for a deleted duty."""
    if duty is None:
        return {"title": None, "body": None, "created_by": None, "edited_by": None}
    return {
        "title": duty.title,
        "body": duty.body,
        "created_by": duty.created_by,
        "edited_by": duty.edited_by,
    }


def item(
    conn: Connection, row: Any, duty: Any | None, holders: dict[int, str] | None = None
) -> dict[str, Any]:
    """An item of `GET …/duty-occurrences`: the occurrence and its duty's text."""
    return {**view(conn, row, holders), **text_of(duty)}


def cut_body(body: str | None) -> tuple[str | None, bool]:
    """A packet's `body`, cut at 1 KiB of UTF-8 on a character boundary (§21.5)."""
    if body is None:
        return None, False
    raw = body.encode()
    if len(raw) <= PACKET_BODY_BYTES:
        return body, False
    return raw[:PACKET_BODY_BYTES].decode(errors="ignore"), True


def ends_at(row: Any, duty: Any | None) -> datetime:
    """When the occurrence would end `missed`: the duty's next due time, or 24 hours after
    `due_at`, whichever comes first (§21.3, "Snooze")."""
    expiry: datetime = row.due_at + EXPIRY
    upcoming = duty.next_due_at if duty is not None and duty.enabled else None
    return min(expiry, upcoming) if upcoming is not None else expiry


# --- audiences ----------------------------------------------------------------------------------


def _human_owner(conn: Connection, holder: Any) -> str | None:
    return agent_owners.human_behind(conn, holder)


def _is_member(conn: Connection, project_id: str, principal: str | None) -> bool:
    return principal is not None and duties.active_member(conn, project_id, principal) is not None


def _project_owner_humans(conn: Connection, project_id: str) -> list[Any]:
    """Active non-isolated humans of the project with trust `owner` (§21.2)."""
    m = t.membership.c
    return list(
        conn.execute(
            select(t.membership)
            .where(
                m.project_id == project_id,
                m.active.is_(True),
                m.human_id.is_not(None),
                m.trust == "owner",
                m.isolated_since.is_(None),
            )
            .order_by(m.id)
        ).all()
    )


def _untaken_human_recipients(conn: Connection, project_id: str, duty: Any | None) -> list[str]:
    """The human recipient of an untaken role occurrence's end (§21.2, "Nobody takes it, to
    the end"): `created_by` when a human member not `guest`, else the creating agent's human
    owner when such a member, else the project's humans with trust `owner`."""
    if duty is not None:
        creator = duties.active_member(conn, project_id, duty.created_by)
        if (
            creator is not None
            and creator.human_id is not None
            and creator.trust not in ("guest", OUTSIDE)
        ):
            return [member_id(creator)]
        owner_id = agent_owners.owner_behind(conn, duty.created_by)
        if owner_id is not None:
            owner_row = duties.active_member(conn, project_id, owner_id)
            if owner_row is not None and owner_row.trust not in ("guest", OUTSIDE):
                return [member_id(owner_row)]
    return [member_id(h) for h in _project_owner_humans(conn, project_id)]


def _reached_targets(row: Any) -> list[str]:
    if row.escalated_targets:
        return list(row.escalated_targets)
    if row.escalated_to:
        return [row.escalated_to]
    return []


def closed_audience(conn: Connection, row: Any, duty: Any | None, missed: bool) -> list[str]:
    """`duty_done`, `duty_skipped` and `duty_missed` (§21.2, §21.5)."""
    if row.holder_member_id is None:
        tokens = [f"member:{mid}" for mid in (row.offered_to or [])]
        if row.escalated_at is not None:
            tokens += [f"member:{mid}" for mid in _reached_targets(row)]
        tokens += [f"member:{hid}" for hid in _untaken_human_recipients(conn, row.project_id, duty)]
        return list(dict.fromkeys(tokens))
    holder = duties.member_row(conn, row.holder_member_id)
    tokens = [f"member:{member_id(holder)}"]
    for reached in _reached_targets(row):
        tokens.append(f"member:{reached}")
    if missed:
        human = _human_owner(conn, holder)
        if _is_member(conn, row.project_id, human):
            tokens.append(f"member:{human}")
    elif duty is not None:
        tokens.append(f"member:{duty.created_by}")
    return list(dict.fromkeys(tokens))


# --- closing ----------------------------------------------------------------------------------


def _withdraw_requests(conn: Connection, row: Any) -> None:
    from maity_hub.routes.requests import withdraw_hub_notice

    ids = list(row.request_ids or [])
    if row.request_id and row.request_id not in ids:
        ids.append(row.request_id)
    for req_id in ids:
        withdraw_hub_notice(conn, req_id, "the duty's occurrence closed")


def _close(
    conn: Connection,
    row: Any,
    state: str,
    closed: dict[str, Any],
    *,
    answered: bool,
) -> Any:
    """The conditional update that closes a `pending` occurrence; `occurrence_closed` when
    another close came first. Only a confirmation (`answered`) sets `unanswered` back to 0
    (§21.3): an end by the hub keeps the count that led to it."""
    c = t.duty_occurrence.c
    values: dict[str, Any] = {"state": state, "closed": closed, "next_remind_at": None}
    if answered:
        values["unanswered"] = 0
    done = conn.execute(
        update(t.duty_occurrence).where(c.id == row.id, c.state == "pending").values(**values)
    ).rowcount
    if done != 1:
        raise closed_conflict()
    _withdraw_requests(conn, row)
    return conn.execute(select(t.duty_occurrence).where(c.id == row.id)).one()


def _payload(row: Any, duty: Any | None) -> dict[str, Any]:
    text = text_of(duty)
    return {
        "occurrence": row.id,
        "duty_id": row.duty_id,
        "title": text["title"],
        "created_by": text["created_by"],
        "edited_by": text["edited_by"],
    }


def end_by_hub(conn: Connection, row: Any, duty: Any | None, state: str, reason: str) -> None:
    """`skipped` or `missed` by the hub (§21.2): `closed` `{by: null, at, reason}`."""
    try:
        closed = {"by": None, "at": clock.rfc3339(clock.now()), "reason": reason}
        fresh = _close(conn, row, state, closed, answered=False)
    except ApiError:
        return  # closed by a confirmation in between
    payload = _payload(fresh, duty)
    if state == "missed":
        payload.update(
            due_at=clock.rfc3339(fresh.due_at), reason=reason, missed_slots=fresh.missed_slots
        )
        kind = "duty_missed"
    else:
        payload.update(by=None, reason=reason)
        kind = "duty_skipped"
    events.emit(
        conn,
        fresh.project_id,
        kind,
        closed_audience(conn, fresh, duty, missed=state == "missed"),
        payload,
        subject=("duty_occurrence", fresh.id),
    )


def _holds(mine: Membership, row: Any) -> bool:
    return (
        mine.kind == "agent"
        and row.holder_member_id is not None
        and mine.id == row.holder_member_id
    )


def _may_close(conn: Connection, mine: Membership, row: Any, duty: Any | None) -> None:
    """The holder (or its bridge), or a keeper of the duty (§21.3); else `not_holder`."""
    if _holds(mine, row):
        return
    if duty is None or mine.bridged:
        raise not_holder()
    try:
        duties.keeper(conn, mine, duties.owner_of(conn, duty), removing=True)
    except ApiError as refused:
        if refused.details.get("reason") in ("not_duty_keeper", "cross_owner"):
            raise not_holder() from None
        raise


def confirm(
    conn: Connection,
    mine: Membership,
    row: Any,
    state: str,
    text: str | None,
    actor: Actor,
) -> Any:
    """`done` with an optional `note`, `skipped` with a `reason` (§21.3)."""
    duty = duties.load(conn, row.duty_id)
    _may_close(conn, mine, row, duty)
    if row.state != "pending":
        raise closed_conflict()
    closed: dict[str, Any] = {"by": mine.principal_id, "at": clock.rfc3339(clock.now())}
    if state == "done":
        if text is not None and len(duties.stored_text("note", text).encode()) > NOTE_BYTES:
            raise invalid({"note": "too_long"})
        closed["note"] = text
    else:
        closed["reason"] = duties.reason_of(text)
    if actor.bridge is not None:
        closed["via"] = actor.bridge.get("bridge_id")
    fresh = _close(conn, row, state, closed, answered=True)
    payload = _payload(fresh, duty)
    payload["by"] = mine.principal_id
    payload["note" if state == "done" else "reason"] = closed.get("note", closed.get("reason"))
    events.emit(
        conn,
        fresh.project_id,
        "duty_done" if state == "done" else "duty_skipped",
        closed_audience(conn, fresh, duty, missed=False),
        payload,
        actor=actor,
        subject=("duty_occurrence", fresh.id),
    )
    return fresh


def take(
    conn: Connection,
    mine: Membership,
    row: Any,
    actor: Actor,
    instance: str | None = None,
) -> Any:
    """Atomic take of a role duty's occurrence (§21.2): one conditional `UPDATE` where
    `state = 'pending'` and `holder_member_id IS NULL`. The first caller wins; a later one
    gets `409 occurrence_taken` with `details.holder`."""
    duty = duties.load(conn, row.duty_id)
    if duty is None or duty.owner_role is None:
        raise invalid({"occurrence": "not_offered"})
    if not duties.in_role(mine.row, duty.owner_role):
        raise not_in_role()
    prev_offered = list(row.offered_to or [])
    now = clock.now()
    c = t.duty_occurrence.c
    done = conn.execute(
        update(t.duty_occurrence)
        .where(c.id == row.id, c.state == "pending", c.holder_member_id.is_(None))
        .values(
            holder_member_id=mine.id,
            holder_instance=instance,
            offered_to=[],
            due_done=True,
            last_attempt=0,
            next_remind_at=now + timedelta(minutes=duty.remind_minutes),
        )
    ).rowcount
    fresh = conn.execute(select(t.duty_occurrence).where(c.id == row.id)).one()
    if done != 1:
        if fresh.state != "pending":
            raise closed_conflict()
        raise taken_conflict(principal_id(conn, fresh.holder_member_id), fresh.holder_instance)
    audience = list(
        dict.fromkeys([*(f"member:{mid}" for mid in prev_offered), f"member:{mine.principal_id}"])
    )
    payload = _payload(fresh, duty)
    payload["holder"] = {"member_id": mine.principal_id, "instance": fresh.holder_instance}
    events.emit(
        conn,
        fresh.project_id,
        "duty_taken",
        audience,
        payload,
        actor=actor,
        subject=("duty_occurrence", fresh.id),
    )
    return fresh


def snooze(conn: Connection, mine: Membership, row: Any, minutes: int | None) -> Any:
    """`next_remind_at` `minutes` from now, at most until 15 minutes before the end; no event,
    `unanswered` as it is (§21.3)."""
    if not _holds(mine, row):
        raise not_holder()
    if row.state != "pending":
        raise closed_conflict()
    duty = duties.load(conn, row.duty_id)
    if minutes is None:
        minutes = duty.remind_minutes if duty is not None else 30
    if (
        not isinstance(minutes, int)
        or isinstance(minutes, bool)
        or not SNOOZE_MIN <= minutes <= SNOOZE_MAX
    ):
        raise invalid({"minutes": "out_of_range"})
    limit = duty.max_snoozes if duty is not None else 0
    now = clock.now()
    at = now + timedelta(minutes=minutes)
    if row.snoozes >= limit or at > ends_at(row, duty) - SNOOZE_MARGIN:
        raise snooze_limit()
    c = t.duty_occurrence.c
    done = conn.execute(
        update(t.duty_occurrence)
        .where(c.id == row.id, c.state == "pending", c.snoozes == row.snoozes)
        .values(next_remind_at=at, snoozes=row.snoozes + 1)
    ).rowcount
    if done != 1:
        fresh = conn.execute(select(t.duty_occurrence).where(c.id == row.id)).one()
        raise closed_conflict() if fresh.state != "pending" else snooze_limit()
    return conn.execute(select(t.duty_occurrence).where(c.id == row.id)).one()


# --- escalation ---------------------------------------------------------------------------------


def _passes(conn: Connection, row: Any | None, holder: Any) -> bool:
    """An escalation target checked at the moment (§21.1, "Escalation targets"): an active
    member, not `guest` or `outside`, not isolated, not the holder, of the holder's owner."""
    return (
        row is not None
        and bool(row.active)
        and row.trust not in ("guest", OUTSIDE)
        and row.isolated_since is None
        and row.id != holder.id
        and agent_owners.human_behind(conn, row) == agent_owners.human_behind(conn, holder)
    )


def _passes_role_named(row: Any | None) -> bool:
    """A named `escalate_to` on a role duty checked at the moment (§21.1): an active human
    member with trust `owner` or `admin`, not isolated."""
    return (
        row is not None
        and bool(row.active)
        and row.agent_id is None
        and row.trust in ("owner", "admin")
        and row.isolated_since is None
    )


def target(conn: Connection, duty: Any | None, holder: Any) -> Any | None:
    """The one target of an escalation (§21.3): the named `escalate_to` while it passes, else
    the holder's boss while it passes; None for the owner's inbox."""
    if duty is not None and duty.escalate_to:
        named = duties.active_member(conn, holder.project_id, duty.escalate_to)
        if duty.owner_role is not None:
            if _passes_role_named(named):
                return named
        elif _passes(conn, named, holder):
            return named
    if holder.reports_to is not None:
        boss = conn.execute(
            select(t.membership).where(t.membership.c.id == holder.reports_to)
        ).first()
        if _passes(conn, boss, holder):
            return boss
    return None


def _role_escalation_targets(conn: Connection, row: Any, duty: Any | None) -> list[Any]:
    """Escalation targets for an untaken role occurrence (§21.2):
    1. `duty.escalate_to` if it still passes;
    2. bosses of each member in `row.offered_to` (same owner), each once;
    3. `duty.created_by` if active, not paused, not isolated, not guest/outside;
    4. the project's humans with trust `owner`."""
    if duty is not None and duty.escalate_to:
        named = duties.active_member(conn, row.project_id, duty.escalate_to)
        if _passes_role_named(named):
            return [named]
    bosses: list[Any] = []
    seen: set[int] = set()
    for mid in row.offered_to or []:
        offered_member = duties.active_member(conn, row.project_id, mid)
        if offered_member is None or offered_member.reports_to is None:
            continue
        boss = conn.execute(
            select(t.membership).where(t.membership.c.id == offered_member.reports_to)
        ).first()
        if boss is not None and _passes(conn, boss, offered_member) and boss.id not in seen:
            seen.add(boss.id)
            bosses.append(boss)
    if bosses:
        return bosses
    if duty is not None:
        creator = duties.active_member(conn, row.project_id, duty.created_by)
        if (
            creator is not None
            and creator.trust not in ("guest", OUTSIDE)
            and creator.isolated_since is None
            and not paused(creator)
        ):
            return [creator]
    return _project_owner_humans(conn, row.project_id)


def _summary(conn: Connection, row: Any, duty: Any | None, reason: str) -> str:
    """The request's `summary`: the duty's title quoted as its author's text (§21.1, "Whose
    text"), its `due_at`, the reminders and the reason."""
    title = duty.title if duty is not None else ""
    author = (duty.edited_by or duty.created_by) if duty is not None else None
    handle = handles_of(conn, [author]).get(author or "", author or "unknown")
    quoted = "\n".join(f"> {line}" for line in title.splitlines() or [""])
    return (
        f"duty by {handle}:\n{quoted}\n\n"
        f"Due {clock.rfc3339(row.due_at)}, {row.reminders} reminders, reason: {reason}."
    )


def _title(conn: Connection, row: Any, holder: Any | None, duty: Any | None = None) -> str:
    full = namespace.full_names(conn, [row.project_id]).get(row.project_id, row.project_id)
    if holder is None:
        role = duty.owner_role if duty is not None and duty.owner_role else "role"
        return f"role:{role} has not confirmed a duty in {full}"
    agent = handles_of(conn, [holder.agent_id]).get(holder.agent_id, holder.agent_id)
    if row.holder_instance:
        agent = f"{agent}#{row.holder_instance}"
    return f"{agent} has not confirmed a duty in {full}"


def _file_to_human(conn: Connection, row: Any, human_id: str, title: str, summary: str) -> str:
    """The personal `info` request to a human target of an escalation (§21.3), `to:
    human:<id>`, `asked_by: null`, `filed_by: hub`, one option `seen`."""
    from maity_hub.notifications import records
    from maity_hub.routes.requests import SEEN, _payload, _row, request_view

    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": row.project_id,
                "class": "info",
                "title": title[: t.TITLE],
                "summary": summary,
                "options": SEEN,
                "priority": "normal",
                "to_kind": "human",
                "to_human": human_id,
                "personal": True,
                "filed_by": "hub",
                "asked_by": None,
                "asked_session_id": None,
                "while_open": "wait",
                "status": "open",
                "created_at": clock.now(),
            }
        )
    )
    request_row = _row(conn, request_id)
    records.personal_request(conn, request_row)
    events.emit(
        conn,
        row.project_id,
        "request_created",
        [f"member:{human_id}"],
        _payload(request_row, request_view(conn, request_row)),
        subject=("request", request_id),
    )
    return request_id


def _escalation_subject(conn: Connection, row: Any, duty: Any | None, holder: Any) -> Any:
    """Who the escalation target is checked for (§21.4): on a covered occurrence, the covered
    member, not the substitute."""
    if row.cover and row.cover.get("for"):
        covered = duties.active_member(conn, row.project_id, row.cover["for"])
        if covered is not None:
            return covered
    if duty is not None and duty.owner_member_id is not None and duty.owner_member_id != holder.id:
        return duties.member_row(conn, duty.owner_member_id)
    return holder


def escalate(conn: Connection, row: Any, duty: Any | None, reason: str) -> None:
    """`duty_escalated` once per occurrence (§21.2, §21.3), and the inbox request(s) for any
    human target or the owner without a boss."""
    now = clock.now()
    c = t.duty_occurrence.c
    summary = _summary(conn, row, duty, reason)
    text = text_of(duty)

    if row.holder_member_id is None:
        targets = _role_escalation_targets(conn, row, duty)
        title = _title(conn, row, None, duty)
        reached: list[str] = []
        req_ids: list[str] = []
        for chosen in targets:
            mid = member_id(chosen)
            reached.append(mid)
            if chosen.agent_id is None:
                req_ids.append(_file_to_human(conn, row, mid, title, summary))
        conn.execute(
            update(t.duty_occurrence)
            .where(c.id == row.id)
            .values(
                escalated_at=now,
                escalated_to=reached[0] if reached else None,
                escalated_targets=reached,
                request_id=req_ids[0] if req_ids else None,
                request_ids=req_ids or None,
            )
        )
        events.emit(
            conn,
            row.project_id,
            "duty_escalated",
            list(dict.fromkeys(f"member:{mid}" for mid in reached)),
            {
                "occurrence": row.id,
                "duty_id": row.duty_id,
                "title": text["title"],
                "created_by": text["created_by"],
                "edited_by": text["edited_by"],
                "due_at": clock.rfc3339(row.due_at),
                "holder": None,
                "reason": reason,
                "reminders": row.reminders,
            },
            subject=("duty_occurrence", row.id),
        )
        return

    holder = duties.member_row(conn, row.holder_member_id)
    subject = _escalation_subject(conn, row, duty, holder)
    chosen = target(conn, duty, subject)
    request_id: str | None = None
    title = _title(conn, row, holder, duty)
    if chosen is None:
        from maity_hub.routes.requests import file_hub_notice

        reached_one = _human_owner(conn, subject)
        request_id = file_hub_notice(conn, row.project_id, None, subject.agent_id, title, summary)
    else:
        reached_one = member_id(chosen)
        if chosen.agent_id is None:
            request_id = _file_to_human(conn, row, reached_one, title, summary)
    conn.execute(
        update(t.duty_occurrence)
        .where(c.id == row.id)
        .values(
            escalated_at=now,
            escalated_to=reached_one,
            escalated_targets=[reached_one] if reached_one else None,
            request_id=request_id,
            request_ids=[request_id] if request_id else None,
        )
    )
    audience = [f"member:{member_id(holder)}"]
    if reached_one:
        audience.append(f"member:{reached_one}")
    events.emit(
        conn,
        row.project_id,
        "duty_escalated",
        list(dict.fromkeys(audience)),
        {
            "occurrence": row.id,
            "duty_id": row.duty_id,
            "title": text["title"],
            "created_by": text["created_by"],
            "edited_by": text["edited_by"],
            "due_at": clock.rfc3339(row.due_at),
            "holder": {"member_id": member_id(holder), "instance": row.holder_instance},
            "reason": reason,
            "reminders": row.reminders,
        },
        subject=("duty_occurrence", row.id),
    )


# --- the due wake, the offer and the reminder ---------------------------------------------------


def _resolve_instance(conn: Connection, membership_id: int, instance: str) -> list[str]:
    """Follow the `replaces` chain (§6.17, §8.2) from `instance` to its active successor,
    returning every traversed instance in order."""
    a, cr = t.instance_attachment.c, t.credential.c
    in_membership = select(cr.instance, cr.revoked_at).select_from(instances.credential_join())
    row = conn.execute(
        in_membership.where(a.membership_id == membership_id, cr.instance == instance)
    ).first()
    if row is None:
        return [instance]
    chain = [instance]
    seen = {instance}
    while row.revoked_at is not None:
        successor = conn.execute(
            in_membership.where(a.membership_id == membership_id, cr.replaces == row.instance)
        ).first()
        if successor is None or successor.instance in seen:
            break
        seen.add(successor.instance)
        chain.append(str(successor.instance))
        row = successor
    return chain


def _instance_reads(
    conn: Connection, holder: Any, instance: str, since_seq: int | None
) -> str | None:
    """The active, non-dormant instance to send the reminder to (§21.3, §21.4): `instance` (or
    its active replacement along the handover chain, §6.17) when its live session — or the
    replaced instance's session before handover — acknowledged the previous `duty_due`."""
    if since_seq is None:
        return None
    chain = _resolve_instance(conn, holder.id, instance)
    target_inst = chain[-1]
    a, cr = t.instance_attachment.c, t.credential.c
    attached = conn.execute(
        select(a.credential_id)
        .join(t.credential, cr.id == a.credential_id)
        .where(
            a.membership_id == holder.id,
            a.instance == target_inst,
            a.detached_at.is_(None),
            a.dormant_since.is_(None),
            cr.revoked_at.is_(None),
        )
    ).first()
    if attached is None:
        return None
    s, sp = t.agent_session.c, t.agent_session_project.c
    acked = conn.execute(
        select(sp.acknowledged_seq)
        .join(t.agent_session, s.id == sp.session_id)
        .where(
            s.credential_id == attached.credential_id,
            s.live.is_(True),
            sp.membership_id == holder.id,
        )
    ).scalar()
    if acked is not None and int(acked) >= since_seq:
        return target_inst
    if len(chain) > 1:
        # Replaced along the handover chain (§6.17): if any earlier instance in the traversed
        # chain acknowledged the previous `duty_due` before handover, route the reminder to
        # its active successor.
        old_acked = conn.execute(
            select(func.max(sp.acknowledged_seq))
            .select_from(
                t.agent_session_project.join(t.agent_session, s.id == sp.session_id).join(
                    t.instance_attachment, a.credential_id == s.credential_id
                )
            )
            .where(
                a.membership_id == holder.id,
                a.instance.in_(chain[:-1]),
                sp.membership_id == holder.id,
            )
        ).scalar()
        if old_acked is not None and int(old_acked) >= since_seq:
            return target_inst
    return None


def _chosen_instance(written: Any, holder: Any) -> str | None:
    """The one instance the wake rule picked (`wakes`, §8.2), else None."""
    chosen = (written.wakes or {}).get(member_id(holder))
    return chosen[0] if chosen and len(chosen) == 1 else None


def write_due(conn: Connection, row: Any, duty: Any, attempt: int, now: datetime) -> None:
    """One `duty_due` (§21.3), at `attempt` 0 to `member:`, a reminder to the holder's
    `instance:` while it reads (following handover, §21.4); counts and next reminder recorded."""
    holder = duties.member_row(conn, row.holder_member_id)
    target_inst = (
        _instance_reads(conn, holder, row.holder_instance, row.last_due_seq)
        if attempt > 0 and row.holder_instance is not None
        else None
    )
    token = instances.token(member_id(holder), target_inst)
    unanswered = row.unanswered + (1 if attempt > 0 else 0)
    # The attempt whose reminder escalates: this one when it brings `unanswered` to
    # `escalate_after` (the worker escalates right after it), else the one that will.
    remaining = duty.escalate_after - unanswered
    escalate_at = None if row.escalated_at is not None else attempt + max(remaining, 0)
    text = text_of(duty)
    written = events.emit_row(
        conn,
        row.project_id,
        "duty_due",
        [token],
        {
            "occurrence": row.id,
            "duty_id": row.duty_id,
            "title": text["title"],
            "body": text["body"],
            "created_by": text["created_by"],
            "edited_by": text["edited_by"],
            "due_at": clock.rfc3339(row.due_at),
            "attempt": attempt,
            "escalate_at_attempt": escalate_at,
        },
        subject=("duty_occurrence", row.id),
    )
    values: dict[str, Any] = {
        "last_attempt": attempt,
        "last_due_seq": written.seq,
        "due_done": True,
        "next_remind_at": now + timedelta(minutes=duty.remind_minutes),
    }
    if attempt > 0:
        values.update(reminders=row.reminders + 1, unanswered=unanswered)
    if target_inst is None:
        values["holder_instance"] = _chosen_instance(written, holder)
    elif target_inst != row.holder_instance:
        values["holder_instance"] = target_inst
    c = t.duty_occurrence.c
    conn.execute(update(t.duty_occurrence).where(c.id == row.id).values(**values))


def write_offered(
    conn: Connection,
    row: Any,
    duty: Any,
    offered_rows: list[Any],
    attempt: int,
    now: datetime,
) -> list[str]:
    """One `duty_offered` to the role's available members' `member:` tokens, never `role:`
    (§21.2). Returns the list of offered member ids (empty when nobody is available)."""
    offered_ids = sorted(member_id(m) for m in offered_rows)
    unanswered = row.unanswered + (1 if attempt > 0 else 0)
    values: dict[str, Any] = {
        "offered_to": offered_ids,
        "last_attempt": attempt,
        "due_done": True,
        "next_remind_at": now + timedelta(minutes=duty.remind_minutes),
    }
    if attempt > 0:
        values.update(reminders=row.reminders + 1, unanswered=unanswered)
    c = t.duty_occurrence.c
    conn.execute(update(t.duty_occurrence).where(c.id == row.id).values(**values))
    if offered_ids:
        text = text_of(duty)
        events.emit(
            conn,
            row.project_id,
            "duty_offered",
            [f"member:{mid}" for mid in offered_ids],
            {
                "occurrence": row.id,
                "duty_id": row.duty_id,
                "title": text["title"],
                "body": text["body"],
                "created_by": text["created_by"],
                "edited_by": text["edited_by"],
                "role": duty.owner_role,
                "due_at": clock.rfc3339(row.due_at),
                "attempt": attempt,
            },
            subject=("duty_occurrence", row.id),
        )
    return offered_ids


def paused(holder: Any) -> bool:
    return member_views.human_paused(holder)


def first_due_values(now: datetime) -> dict[str, Any]:
    """The counters of a new occurrence."""
    return {
        "offered_to": [],
        "state": "pending",
        "reminders": 0,
        "unanswered": 0,
        "snoozes": 0,
        "due_done": False,
        "created_at": now,
    }


def next_after(duty: Any, now: datetime) -> datetime | None:
    found = sched.next_due(duty.schedule, now, duty.anchor)
    return found[0] if found else None
