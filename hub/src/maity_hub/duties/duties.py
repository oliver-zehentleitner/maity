"""Duties (docs/api.md §21.1): who keeps one, what a write may set, the bounds on an agent's own
duties, and the duty as the API shows it.

C1 builds member duties only. A `role:` owner is refused (`role_not_built`, C3), and so is a
write of another owner's admin that §21.1 lets wait for the owner's consent (`cross_owner`,
the consent path is C3); a `DELETE` and a `PATCH` that only disables still take effect for it,
as §21.1 has them take effect on the call."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Connection, delete, func, insert, select, update

from maity_hub import agent_owners, chat_gate, clock, events, jcs
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.duties import schedule as sched
from maity_hub.errors import ApiError, forbidden, invalid, not_found, project_closed
from maity_hub.events import Actor
from maity_hub.ids import new_id
from maity_hub.plain_text import plain_name
from maity_hub.principals import member_id, principal_id
from maity_hub.scopes import OUTSIDE, in_admin_team

DEFAULTS = {"remind_minutes": 30, "escalate_after": 3, "max_snoozes": 3}  # §21.6
RANGES = {"remind_minutes": (15, 1440), "escalate_after": (1, 10), "max_snoozes": (0, 10)}
MEMBER_MAX, PROJECT_MAX = 50, 500  # §21.6, §1.7
SELF_ENABLED_MAX, SELF_PER_DAY_MAX = 20, 48  # an agent's own duties (§21.1)
BODY_BYTES = 4096
REASON_MAX = 1000
NO_OWNER_ROLES = ("proxy", "expert", "steward")
# A proxy keeps another member's duty only under a governance scope its owner's go opens (§21.1,
# §2.3 "The proxy"); `members:admin` is a human's alone, so no go would ever open it.
PROXY_SCOPE = "tasks:admin"
FIELDS = (
    "title",
    "body",
    "schedule",
    "remind_minutes",
    "escalate_after",
    "max_snoozes",
    "escalate_to",
    "enabled",
)
Keeper = Literal["self", "others"]


def not_keeper() -> ApiError:
    return ApiError(
        403, "forbidden", "only the duty's keepers do that", {"reason": "not_duty_keeper"}
    )


def cross_owner() -> ApiError:
    """Another owner's admin, human or agent (§21.1): its write waits for the agent's owner's
    consent there, a path not built yet (C3). Refused until then."""
    return ApiError(
        403,
        "forbidden",
        "a duty for another owner's agent needs that owner's consent, not built yet",
        {"reason": "cross_owner"},
    )


def stored_text(name: str, value: str) -> str:
    """A text the hub stores or compares as sent: a NUL, which PostgreSQL refuses, and a lone
    surrogate, which is no UTF-8, are `control_character` under `name`, as
    `approved_head.override_reason` refuses them. The request models take every field as
    `Any`, so pydantic's own check of a surrogate does not run on them."""
    if "\x00" in value or jcs.has_lone_surrogate(value):
        raise invalid({name: "control_character"})
    return value


def conflict(current: int, base: int) -> ApiError:
    return ApiError(
        409,
        "conflict",
        "the duty changed since you read it",
        {"current_version": current, "base_version": base},
    )


# --- reading ----------------------------------------------------------------------------------


def find(conn: Connection, project_id: str, duty_id: str, *, lock: bool = False) -> Any:
    query = select(t.duty).where(t.duty.c.project_id == project_id, t.duty.c.id == duty_id)
    row = conn.execute(query.with_for_update() if lock else query).first()
    if row is None:
        raise not_found()
    return row


def load(conn: Connection, duty_id: str) -> Any | None:
    return conn.execute(select(t.duty).where(t.duty.c.id == duty_id)).first()


def view(conn: Connection, row: Any, owners: dict[int, str] | None = None) -> dict[str, Any]:
    """The duty as §21.1 shows it; a list passes `owners` (`principal_ids` of its page), so a
    page reads them once."""
    owner = owners[row.owner_member_id] if owners else principal_id(conn, row.owner_member_id)
    return {
        "id": row.id,
        "owner": f"member:{owner}",
        "title": row.title,
        "body": row.body,
        "schedule": row.schedule,
        "remind_minutes": row.remind_minutes,
        "escalate_after": row.escalate_after,
        "max_snoozes": row.max_snoozes,
        "escalate_to": row.escalate_to or "reports_to",
        "enabled": bool(row.enabled),
        "next_due_at": clock.rfc3339_or_none(row.next_due_at),
        "created_by": row.created_by,
        "created_at": clock.rfc3339(row.created_at),
        "edited_by": row.edited_by,
        "edited_at": clock.rfc3339_or_none(row.edited_at),
        "updated_at": clock.rfc3339(row.updated_at),
        "version": row.version,
    }


def member_row(conn: Connection, membership_id: int) -> Any:
    return conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()


def active_member(conn: Connection, project_id: str, principal: str) -> Any | None:
    m = t.membership.c
    return conn.execute(
        select(t.membership).where(
            m.project_id == project_id,
            (m.agent_id == principal) | (m.human_id == principal),
            m.active.is_(True),
        )
    ).first()


# --- who keeps it -----------------------------------------------------------------------------


def resolve_owner(conn: Connection, project_id: str, value: Any) -> Any:
    """The agent membership an `owner` names (§21.1); `invalid` under `owner` otherwise."""
    if not isinstance(value, str) or not value:
        raise invalid({"owner": "required"})
    stored_text("owner", value)
    if value.startswith("role:"):
        raise invalid({"owner": "role_not_built"}, "a role's duty is not built yet")
    if not value.startswith("member:"):
        raise invalid({"owner": "format"})
    row = active_member(conn, project_id, value.removeprefix("member:"))
    if row is None:
        raise invalid({"owner": "not_a_member"})
    if row.agent_id is None:
        raise invalid({"owner": "not_an_agent"})
    if row.trust == "guest":
        raise invalid({"owner": "guest"})
    if row.trust == OUTSIDE:
        raise invalid({"owner": "outside"})
    if row.role_base in NO_OWNER_ROLES or row.role in NO_OWNER_ROLES:
        raise invalid({"owner": row.role_base if row.role_base in NO_OWNER_ROLES else row.role})
    return row


def may_keep_any(mine: Membership) -> None:
    """What refuses the caller whatever the duty (§21.1): a bridge (`bridge_no_governance`)
    and a guest (`forbidden` with `details.scope`). Checked before the `owner` is read, so a
    guest's write is `403`, never an `invalid` about the owner it named."""
    if mine.bridged:
        mine.require("members:admin")  # `bridge_no_governance`: a bridge keeps no duty
    if mine.trust == "guest":
        raise forbidden("tasks:write")


def keeper(conn: Connection, mine: Membership, target: Any, *, removing: bool = False) -> Keeper:
    """Whether the caller keeps duties of `target` (§21.1): `self` for the agent's own,
    `others` for one set by others; else `forbidden`. `removing`: a `DELETE` or a `PATCH`
    that only disables, which another owner's admin makes on the call.

    A proxy's limit comes first, before the boss's right: it keeps another member's duty only
    under `PROXY_SCOPE`, with its owner's go for exactly this call (`proxy_needs_decision`
    without one, §21.1 "The caller's own limits hold"), also where it is the agent's boss."""
    may_keep_any(mine)
    if mine.kind == "agent" and mine.id == target.id:
        return "self"
    target_owner = agent_owners.human_behind(conn, target)
    caller_owner = agent_owners.human_behind(conn, mine.row)
    same_owner = caller_owner is not None and caller_owner == target_owner
    boss = target.reports_to == mine.id and (same_owner or bool(target.line_consent))
    if mine.role_base == "proxy":
        mine.require(PROXY_SCOPE)  # spends the go; a failed call leaves it unused
        if boss or same_owner or removing:
            return "others"
        raise cross_owner()
    if boss:
        return "others"  # the boss of the same owner, or one with `line_consent`
    if mine.kind == "human":
        if mine.principal_id == target_owner:
            return "others"  # the owner, a member here
        if mine.may("members:admin"):
            if removing:
                return "others"
            raise cross_owner()
        raise not_keeper()
    if in_admin_team(mine.trust, mine.role_base) and target.trust == "member":
        if same_owner or removing:
            return "others"
        raise cross_owner()
    raise not_keeper()


# --- what a write sets ------------------------------------------------------------------------


def reason_of(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(text) <= REASON_MAX:
        raise invalid({"reason": "required" if not text else "too_long"})
    return stored_text("reason", text)


def _title(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid({"title": "required"})
    if len(value) > t.TITLE:
        raise invalid({"title": "too_long"})
    if not plain_name(value):
        raise invalid({"title": "control_character"})
    return value


def _body(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid({"body": "not_a_string"})
    stored_text("body", value)
    if len(value.encode()) > BODY_BYTES:
        raise invalid({"body": "too_long"})
    return value


def _number(name: str, value: Any) -> int:
    low, high = RANGES[name]
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise invalid({name: "out_of_range"})
    return value


def check_escalate_to(
    conn: Connection, project_id: str, target: Any, value: Any, setter: Membership | None = None
) -> str | None:
    """A named target (§21.1, "Escalation targets"), stored as its member id; `reports_to`
    and null are stored as null. Only a member of the agent's own owner passes. On a duty set
    by others, `setter` is the member writing it: an agent target must also be one the setter
    may already wake under §9.6, judged as a work message of the setter's to it is."""
    if value is None or value == "reports_to":
        return None
    if not isinstance(value, str):
        raise invalid({"escalate_to": "format"})
    row = active_member(conn, project_id, stored_text("escalate_to", value))
    if row is None:
        raise invalid({"escalate_to": "not_a_member"})
    if row.id == target.id:
        raise invalid({"escalate_to": "self"})
    if row.trust == "guest":
        raise invalid({"escalate_to": "guest"})
    if row.trust == OUTSIDE:
        raise invalid({"escalate_to": "outside"})
    if row.isolated_since is not None:
        raise invalid({"escalate_to": "isolated"})
    if agent_owners.human_behind(conn, row) != agent_owners.human_behind(conn, target):
        raise ApiError(
            403,
            "forbidden",
            "a duty escalates within the agent's owner only",
            {"reason": "escalate_cross_owner"},
        )
    if setter is not None:
        _admitted(conn, project_id, setter, row)
    return member_id(row)


def _admitted(conn: Connection, project_id: str, setter: Membership, row: Any) -> None:
    """An agent target the setter may already wake: judged as a work message of the setter's to
    it (§9.6). A human target is never held."""
    if row.agent_id is None:
        return
    _, held = chat_gate.gate(conn, project_id, setter, [f"member:{row.agent_id}"])
    if held:
        raise _not_admitted()


def _not_admitted() -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "a duty escalates only to a member its setter may already wake",
        {"reason": "escalate_not_admitted"},
    )


def check_kept_escalate_to(
    conn: Connection, project_id: str, stored: str | None, setter: Membership
) -> None:
    """A keeper's edit that leaves a named `escalate_to` in place: the target is still one the
    setter may wake (§21.1, "Escalation targets"), as the escalation carries the edit to it.
    An agent target that is isolated or no longer active cannot be judged so: the gate holds
    nobody it does not list, but the target may return and the escalation then reaches it. It
    is held unless it is of the setter's own side; a human target is never held."""
    if stored is None or not stored.startswith("agt-"):
        return
    row = active_member(conn, project_id, stored)
    if row is not None and row.isolated_since is None:
        _admitted(conn, project_id, setter, row)
        return
    if not chat_gate.ON:
        return  # the switch is off: every target passes, as every work message does (§9.6)
    side = agent_owners.human_behind(conn, setter.row)
    if side is None or agent_owners.owner_behind(conn, stored) != side:
        raise _not_admitted()


def checked(
    conn: Connection,
    project_id: str,
    target: Any,
    fields: dict[str, Any],
    now: datetime,
    setter: Membership | None = None,
) -> dict[str, Any]:
    """The columns the given fields set, each checked; `setter` as for `check_escalate_to`."""
    values: dict[str, Any] = {}
    if "title" in fields:
        values["title"] = _title(fields["title"])
    if "body" in fields:
        values["body"] = _body(fields["body"])
    if "schedule" in fields:
        found = sched.errors(fields["schedule"], now)
        if found:
            raise invalid(found)
        values["schedule"] = dict(fields["schedule"])
    for name in RANGES:
        if name in fields:
            values[name] = _number(name, fields[name])
    if "escalate_to" in fields:
        values["escalate_to"] = check_escalate_to(
            conn, project_id, target, fields["escalate_to"], setter
        )
    if "enabled" in fields:
        if not isinstance(fields["enabled"], bool):
            raise invalid({"enabled": "not_a_boolean"})
        values["enabled"] = fields["enabled"]
    return values


def _instants(row_schedule: dict[str, Any], anchor: datetime, now: datetime) -> list[datetime]:
    return sched.due_between(row_schedule, now, now + sched.HORIZON, anchor)


def check_bounds(
    conn: Connection,
    project_id: str,
    target: Any,
    duty_id: str | None,
    schedule: dict[str, Any],
    enabled: bool,
    self_set: bool,
    now: datetime,
    anchor: datetime,
) -> None:
    """The counts and the spacing of §21.1 for the duty as it would stand; `anchor` is the one
    it would count from: `now` for a new duty, a new schedule or an enable, else its own."""
    d = t.duty.c
    if duty_id is None:
        mine = conn.execute(
            select(func.count()).select_from(t.duty).where(d.owner_member_id == target.id)
        ).scalar_one()
        total = conn.execute(
            select(func.count()).select_from(t.duty).where(d.project_id == project_id)
        ).scalar_one()
        if mine >= MEMBER_MAX or total >= PROJECT_MAX:
            raise invalid({"owner": "too_many"})
    if not enabled:
        return
    own = _instants(schedule, anchor, now)
    if sched.too_close(own):
        raise invalid({"schedule": "too_close"})
    if not self_set:
        return
    others = conn.execute(
        select(t.duty).where(
            d.owner_member_id == target.id,
            d.self_set.is_(True),
            d.enabled.is_(True),
            d.id != (duty_id or ""),
        )
    ).all()
    if len(others) + 1 > SELF_ENABLED_MAX:
        raise invalid({"owner": "too_many"})
    if sched.per_day(schedule) + sum(sched.per_day(o.schedule) for o in others) > SELF_PER_DAY_MAX:
        raise invalid({"schedule": "too_many_due_times"})
    merged = list(own)
    for other in others:
        merged += _instants(other.schedule, other.anchor, now)
    if sched.too_close(merged):
        raise invalid({"schedule": "too_close"})


def _next_due(schedule: dict[str, Any], after: datetime, anchor: datetime) -> datetime | None:
    found = sched.next_due(schedule, after, anchor)
    return found[0] if found else None


# --- events -----------------------------------------------------------------------------------


def changed_audience(conn: Connection, row: Any) -> list[str]:
    """`duty_changed` (§21.5): the owner, the creator, the agent's human owner."""
    owner = member_row(conn, row.owner_member_id)
    human = agent_owners.human_behind(conn, owner)
    tokens = [f"member:{member_id(owner)}", f"member:{row.created_by}"]
    if human:
        tokens.append(f"member:{human}")
    return list(dict.fromkeys(tokens))


def announce(
    conn: Connection,
    row: Any,
    change: str,
    by: str | None,
    fields: list[str],
    actor: Actor | None,
    reason: str | None,
    audience: list[str] | None = None,
) -> None:
    """`duty_changed` (§21.5). The write's `reason` is kept here, in the event, as
    `policy_changed` keeps a policy change's: the duty has no history of its own. `null` for a
    change by the hub."""
    events.emit(
        conn,
        row.project_id,
        "duty_changed",
        audience if audience is not None else changed_audience(conn, row),
        {
            "duty_id": row.id,
            "change": change,
            "by": by,
            "fields": fields,
            "edited_by": row.edited_by,
            "version": row.version,
            "reason": reason,
        },
        actor=actor,
        subject=("duty", row.id),
    )


# --- writing ----------------------------------------------------------------------------------


def create(
    conn: Connection, project: Any, mine: Membership, fields: dict[str, Any], actor: Actor
) -> Any:
    """`POST …/duties` (§21.1)."""
    may_keep_any(mine)
    reason = reason_of(fields.get("reason"))
    unknown = set(fields) - {*FIELDS, "owner", "reason"}
    if unknown:
        raise invalid({sorted(unknown)[0]: "unknown"})
    if project.state == "archived":
        raise project_closed(project.state)
    target = resolve_owner(conn, project.id, fields.get("owner"))
    kind = keeper(conn, mine, target)
    for name in ("title", "schedule"):
        if name not in fields:
            raise invalid({name: "required"})
    now = clock.now()
    values: dict[str, Any] = {**DEFAULTS, "enabled": True, "body": None, "escalate_to": None}
    self_set = kind == "self"
    values.update(checked(conn, project.id, target, fields, now, None if self_set else mine))
    check_bounds(
        conn, project.id, target, None, values["schedule"], values["enabled"], self_set, now, now
    )
    duty_id = new_id("duty")
    conn.execute(
        insert(t.duty).values(
            id=duty_id,
            project_id=project.id,
            owner_member_id=target.id,
            anchor=now,
            last_slot=now,
            next_due_at=_next_due(values["schedule"], now, now) if values["enabled"] else None,
            self_set=self_set,
            created_by=mine.principal_id,
            created_at=now,
            updated_at=now,
            version=1,
            **values,
        )
    )
    row = find(conn, project.id, duty_id)
    announce(conn, row, "created", mine.principal_id, [], actor, reason)
    return row


def _base_version(row: Any, base: Any) -> None:
    if base is None:
        return
    if not isinstance(base, int) or isinstance(base, bool):
        raise invalid({"base_version": "not_an_integer"})
    if base != row.version:
        raise conflict(row.version, base)


def update_duty(
    conn: Connection,
    project: Any,
    row: Any,
    mine: Membership,
    fields: dict[str, Any],
    actor: Actor,
) -> Any:
    """`PATCH …/duties/{dty}` (§21.1): the fields it names."""
    reason = reason_of(fields.get("reason"))
    given = {k: v for k, v in fields.items() if k not in ("reason", "base_version")}
    if "owner" in given:
        raise invalid({"owner": "fixed"})
    unknown = set(given) - set(FIELDS)
    if unknown:
        raise invalid({sorted(unknown)[0]: "unknown"})
    if ("title" in given) != ("body" in given):
        raise invalid({"title" if "title" not in given else "body": "text_whole"})
    removing = set(given) == {"enabled"} and given["enabled"] is False
    target = member_row(conn, row.owner_member_id)
    kind = keeper(conn, mine, target, removing=removing)
    if kind == "self" and not row.self_set:
        raise not_keeper()  # the agent does not change a duty someone else set (§21.1)
    _base_version(row, fields.get("base_version"))
    enabling = given.get("enabled") is True and not row.enabled
    if project.state == "archived" and (enabling or "schedule" in given):
        raise project_closed(project.state)
    now = clock.now()
    # The setter is whoever writes now: a keeper's edit of the agent's own duty is checked as a
    # duty set by others (§21.1, "Escalation targets"), only the agent's own write is not.
    values = checked(conn, project.id, target, given, now, None if kind == "self" else mine)
    if kind != "self" and not removing and "escalate_to" not in given:
        # The kept target is judged as one this keeper names (§21.1): a disable-only write and
        # `DELETE` reach nobody, and a write that clears or replaces it is checked above.
        check_kept_escalate_to(conn, project.id, row.escalate_to, mine)
    schedule = values.get("schedule", row.schedule)
    enabled = values.get("enabled", bool(row.enabled))
    if enabling and "schedule" not in values and sched.is_one_off(schedule):
        found = sched.errors(schedule, now)  # enabled again: its `at` must be ahead again
        if found:
            raise invalid(found)
    restarts = "schedule" in values or enabling
    anchor = now if restarts else row.anchor
    check_bounds(
        conn, project.id, target, row.id, schedule, enabled, bool(row.self_set), now, anchor
    )
    if restarts:
        # Counted from the change: no due time before it opens (§21.2).
        values.update(anchor=now, last_slot=now, next_due_at=_next_due(schedule, now, now))
    if not enabled:
        values["next_due_at"] = None
    if "title" in values:
        values.update(edited_by=mine.principal_id, edited_at=now)
    values.update(updated_at=now, version=row.version + 1)
    conn.execute(update(t.duty).where(t.duty.c.id == row.id).values(**values))
    row = find(conn, project.id, row.id)
    announce(conn, row, "updated", mine.principal_id, sorted(given), actor, reason)
    return row


def delete_duty(
    conn: Connection,
    project: Any,
    row: Any,
    mine: Membership,
    fields: dict[str, Any],
    actor: Actor,
) -> dict[str, Any]:
    """`DELETE …/duties/{dty}` (§21.1): `200` with the duty as it was. Its `pending`
    occurrence ends `skipped` (`duty_deleted`); the row goes, the occurrences keep its id."""
    from maity_hub.duties import occurrences

    reason = reason_of(fields.get("reason"))
    target = member_row(conn, row.owner_member_id)
    kind = keeper(conn, mine, target, removing=True)
    if kind == "self" and not row.self_set:
        raise not_keeper()
    _base_version(row, fields.get("base_version"))
    shown = view(conn, row)
    audience = changed_audience(conn, row)
    for pending in occurrences.pending_of(conn, row.id):
        occurrences.end_by_hub(conn, pending, row, "skipped", "duty_deleted")
    conn.execute(delete(t.duty).where(t.duty.c.id == row.id))
    announce(conn, row, "deleted", mine.principal_id, [], actor, reason, audience=audience)
    return shown


def disable_by_hub(conn: Connection, row: Any) -> None:
    """A one-off duty whose occurrence opened (§21.1, `enabled`): `by: null`."""
    conn.execute(
        update(t.duty)
        .where(t.duty.c.id == row.id)
        .values(enabled=False, next_due_at=None, updated_at=clock.now(), version=row.version + 1)
    )
    fresh = conn.execute(select(t.duty).where(t.duty.c.id == row.id)).one()
    announce(conn, fresh, "disabled", None, [], None, None)  # `fields`: a PATCH's only
