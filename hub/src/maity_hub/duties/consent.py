"""The `202` consent path for setting or changing a duty of another owner's agent
(docs/api.md §21.1, "Another owner's agent").

A human with `members:admin` or an admin agent of another owner does not create or edit an
agent's duty on the call: the hub files a personal `consent` request to the agent's owner
(`to: human:<id>`, `asked_by` the caller, `go`/`no`, `while_open: wait`, `task_id: null`)
and applies the write on `go` in the owner's name as approver and the caller's as actor.
`DELETE` and a disable-only `PATCH` take effect on the call and never pass through here."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, select

from maity_hub import agent_owners, clock, handles, jcs, proposals
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.auth.caller import Caller
from maity_hub.duties import duties
from maity_hub.errors import ApiError, project_closed
from maity_hub.events import lock_project
from maity_hub.plain_text import plain_line
from maity_hub.principals import handles_of, member_id, principal_id
from maity_hub.scopes import OUTSIDE, has_scope, in_admin_team

KIND = "duty_change"


def _quote_lines(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines() or [""])


def _summary(
    conn: Connection,
    asker: str,
    title_text: str,
    body_text: str | None,
    author_principal: str,
    fields_shown: dict[str, Any],
    reason: str,
) -> str:
    """Quote the duty's fields and its `title` and `body` as their author's text (§21.1)."""
    author_handle = handles_of(conn, [author_principal]).get(author_principal, author_principal)
    lines = [
        f"Requested by {asker}.",
        "",
        f"duty by {author_handle}:",
        _quote_lines(title_text),
    ]
    if body_text:
        lines.append(">")
        lines.append(_quote_lines(body_text))
    lines.append("")
    for key in (
        "schedule",
        "remind_minutes",
        "escalate_after",
        "max_snoozes",
        "escalate_to",
        "enabled",
    ):
        if key not in fields_shown:
            continue
        val = fields_shown[key]
        rendered = val if isinstance(val, str) else jcs.canonicalize(val)
        lines.append(f"- {key}: {rendered}")
    lines.append(f"- reason: {reason}")
    return "\n".join(lines)


def file_create(
    conn: Connection,
    project: Any,
    mine: Membership,
    caller: Caller,
    target: Any,
    values: dict[str, Any],
    reason: str,
) -> str:
    """File the owner's consent for a `POST …/duties` on another owner's agent."""
    from maity_hub.routes.requests import file_to_human

    owner = agent_owners.human_behind(conn, target)
    assert owner is not None
    handle = str(handles.of_member(conn, target) or principal_id(conn, target.id))
    asker = str(handles.of_member(conn, mine.row) or principal_id(conn, mine.row.id))
    shown = {
        "schedule": values["schedule"],
        "remind_minutes": values["remind_minutes"],
        "escalate_after": values["escalate_after"],
        "max_snoozes": values["max_snoozes"],
        "escalate_to": values["escalate_to"] or "reports_to",
        "enabled": values["enabled"],
    }
    summary = _summary(
        conn,
        asker,
        values["title"],
        values["body"],
        mine.principal_id,
        shown,
        reason,
    )
    proposal = {
        "kind": KIND,
        "op": "create",
        "target": target.id,
        "fields": {
            "title": values["title"],
            "body": values["body"],
            "schedule": values["schedule"],
            "remind_minutes": values["remind_minutes"],
            "escalate_after": values["escalate_after"],
            "max_snoozes": values["max_snoozes"],
            "escalate_to": values["escalate_to"] or "reports_to",
            "enabled": values["enabled"],
        },
        "reason": reason,
    }
    return file_to_human(
        conn,
        mine,
        caller,
        owner,
        f"Set a duty for {handle} in {plain_line(project.name)}",
        summary,
        proposal,
    )


def file_update(
    conn: Connection,
    project: Any,
    mine: Membership,
    caller: Caller,
    target: Any,
    row: Any,
    given: dict[str, Any],
    values: dict[str, Any],
    base_version: int | None,
    reason: str,
) -> str:
    """File the owner's consent for a `PATCH …/duties/{dty}` on another owner's agent."""
    from maity_hub.routes.requests import file_to_human

    owner = agent_owners.human_behind(conn, target)
    assert owner is not None
    handle = str(handles.of_member(conn, target) or principal_id(conn, target.id))
    asker = str(handles.of_member(conn, mine.row) or principal_id(conn, mine.row.id))
    text_changed = "title" in values
    title_text = values["title"] if text_changed else row.title
    body_text = values["body"] if text_changed else row.body
    author = mine.principal_id if text_changed else (row.edited_by or row.created_by)
    shown: dict[str, Any] = {}
    for key in (
        "schedule",
        "remind_minutes",
        "escalate_after",
        "max_snoozes",
        "escalate_to",
        "enabled",
    ):
        if key in values:
            shown[key] = (values[key] or "reports_to") if key == "escalate_to" else values[key]
    summary = _summary(conn, asker, title_text, body_text, author, shown, reason)
    stored_given: dict[str, Any] = {}
    for key in given:
        if key == "escalate_to":
            stored_given[key] = values["escalate_to"] or "reports_to"
        else:
            stored_given[key] = values[key]
    proposal = {
        "kind": KIND,
        "op": "update",
        "target": target.id,
        "duty_id": row.id,
        "fields": stored_given,
        "base_version": base_version,
        "reason": reason,
    }
    return file_to_human(
        conn,
        mine,
        caller,
        owner,
        f"Change a duty of {handle} in {plain_line(project.name)}",
        summary,
        proposal,
    )


def _refuse(why: str) -> ApiError:
    return ApiError(409, "asker_not_allowed", why)


def _asker_membership(
    conn: Connection, project: Any, request: Any, asker: Any, target: Any
) -> Membership:
    """Verify the asker is still allowed to propose this duty change on `go`."""
    if (
        asker is None
        or asker.active is not True
        or asker.isolated_since is not None
        or proposals.proposer_row(conn, request) is None
    ):
        raise _refuse("the one who asked may not change this member's duties any more")
    is_agent = asker.agent_id is not None
    if is_agent:
        if asker.role_base == "proxy":
            pass  # the proxy's go was already verified and spent when the consent was filed
        elif not in_admin_team(asker.trust, asker.role_base) or target.trust != "member":
            raise _refuse("the one who asked is no longer an admin agent for this member")
    elif not has_scope(asker.trust, asker.role_base, "human", "members:admin"):
        raise _refuse("the one who asked no longer holds members:admin")
    return Membership(project, asker, "agent" if is_agent else "human")


def settle(conn: Connection, s: proposals.Settlement) -> None:
    """Apply the duty write on `go`, the owner as approver and the caller as actor (§21.1)."""
    if s.outcome != "go" or s.approver is None:
        return
    proposal, request = s.proposal, s.request
    project = lock_project(conn, request.project_id)
    target = conn.execute(
        select(t.membership).where(t.membership.c.id == proposal["target"])
    ).first()
    if (
        target is None
        or not target.active
        or target.agent_id is None
        or target.trust in ("guest", OUTSIDE)
        or target.role_base in duties.NO_OWNER_ROLES
        or target.role in duties.NO_OWNER_ROLES
    ):
        return
    asker = conn.execute(select(t.membership).where(t.membership.c.id == request.asked_by)).first()
    mine = _asker_membership(conn, project, request, asker, target)
    owner = duties.Owner(member=target)
    now = clock.now()
    reason = proposal["reason"]
    fields = dict(proposal["fields"])
    if proposal["op"] == "create":
        if project.state == "archived":
            raise project_closed(project.state)
        values: dict[str, Any] = {
            **duties.DEFAULTS,
            "enabled": True,
            "body": None,
            "escalate_to": None,
        }
        values.update(duties.checked(conn, project.id, owner, fields, now, mine))
        duties.check_bounds(
            conn, project.id, owner, None, values["schedule"], values["enabled"], False, now, now
        )
        duties.apply_create(
            conn, project.id, owner, values, False, member_id(asker), s.proposer, reason, now
        )
        return
    row = duties.load(conn, proposal["duty_id"])
    if row is None:
        return  # deleted while the consent waited: nothing left to change
    duties.check_base_version(row, proposal.get("base_version"))
    enabling = fields.get("enabled") is True and not row.enabled
    if project.state == "archived" and (enabling or "schedule" in fields):
        raise project_closed(project.state)
    values = duties.checked(conn, project.id, owner, fields, now, mine)
    if "escalate_to" not in fields:
        duties.check_kept_escalate_to(conn, project.id, row.escalate_to, mine)
    duties.apply_update(
        conn,
        project,
        row,
        owner,
        fields,
        values,
        member_id(asker),
        s.proposer,
        reason,
        now,
    )


proposals.register(
    KIND,
    settle,
    proposals.Answerer(refusal="only the agent's owner answers this consent"),
)
