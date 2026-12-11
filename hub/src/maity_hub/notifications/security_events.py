"""The security events of a project (docs/api.md §18.1, "Security events of a project"):
four things that mostly happen with no human at hand, told to the humans responsible for
them as `security` items, in the bell and by mail.

Each is an account record written in the transaction of the change, one per human it
reaches: never twice to one human, never to the human who made the change, never to an
agent. A record carries ids only; the names in its title are read when the item is shown
or mailed, and the item is listed only while the human still is what made them a
recipient (`still_for`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import tables as t
from maity_hub.notifications import records

LEAKED = "credential_leaked"
TRUST_RAISED = "trust_raised"
POLICY_BY_AGENT = "policy_changed_by_agent"
SANDBOX = "sandbox_unavailable"
KINDS = (LEAKED, TRUST_RAISED, POLICY_BY_AGENT, SANDBOX)
assert KINDS == records.PROJECT_SECURITY

# The trusts whose gain is told, by rank: a raise is a move to a higher rank among these.
_RANK = {"owner": 2, "admin": 1}


def _write(conn: Connection, humans: Iterable[str | None], kind: str, data: dict[str, Any]) -> None:
    """One record per human, in a fixed order (the rows are locked one by one), the
    `None`s and agents left out."""
    for human_id in sorted({h for h in humans if h and h.startswith("hum-")}):
        records.write(conn, human_id, kind, data)


def project_owners(conn: Connection, project_id: str) -> list[str]:
    """The humans with trust `owner` in the project, active members."""
    m = t.membership.c
    return [
        str(h)
        for h in conn.execute(
            select(m.human_id).where(
                m.project_id == project_id,
                m.active.is_(True),
                m.trust == "owner",
                m.human_id.is_not(None),
            )
        ).scalars()
    ]


def agent_owner(conn: Connection, agent_id: str | None) -> str | None:
    if agent_id is None:
        return None
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == agent_id)
    ).scalar()
    return None if owner is None else str(owner)


def runner_owner(conn: Connection, runner_id: str | None) -> str | None:
    if runner_id is None:
        return None
    owner = conn.execute(select(t.runner.c.owner_id).where(t.runner.c.id == runner_id)).scalar()
    return None if owner is None else str(owner)


# --- the four writers ------------------------------------------------------------------


def credential_leaked(
    conn: Connection, credential_id: str, agent_id: str, projects: list[str]
) -> None:
    """An agent's credential found in a request and revoked (§2.2): its profile's owner,
    once for the credential, whatever the projects it was attached to."""
    _write(
        conn,
        [agent_owner(conn, agent_id)],
        LEAKED,
        {"credential_id": credential_id, "agent_id": agent_id, "projects": sorted(projects)},
    )


def runner_credential_leaked(conn: Connection, credential_id: str, runner_id: str) -> None:
    """A runner's credential found in a request and revoked (§15.10): the runner's owner."""
    _write(
        conn,
        [runner_owner(conn, runner_id)],
        LEAKED,
        {"credential_id": credential_id, "runner_id": runner_id},
    )


def raised(old: str | None, new: str | None) -> bool:
    """Whether a trust moved up to `admin` or `owner` (`old` None: a new membership)."""
    return _RANK.get(new or "", 0) > _RANK.get(old or "", 0)


def trust_raised(
    conn: Connection,
    project_id: str,
    membership: Any,
    old: str | None,
    by: Iterable[str | None],
) -> None:
    """A membership's trust became `admin` or `owner` from a lower one, or a membership
    started with one of them. `membership` is the row after the change; `by` the principals
    who made it (the actor, the approver of a consent, the maker of a join), none of whom is
    told, nor the human whose trust it is."""
    if not raised(old, membership.trust):
        return
    by = list(by)  # read twice below: a generator would be spent by the first
    member_id = membership.agent_id or membership.human_id
    left_out = {p for p in by if p} | {membership.human_id}
    told = [*project_owners(conn, project_id), agent_owner(conn, membership.agent_id)]
    _write(
        conn,
        [h for h in told if h not in left_out],
        TRUST_RAISED,
        {
            "project_id": project_id,
            "member_id": member_id,
            "old": old,
            "new": membership.trust,
            "by": next((p for p in by if p), None),
        },
    )


def changed_fields(payload: dict[str, Any]) -> list[str]:
    """The names of the policy fields a `policy_changed` changed, never their values."""
    if isinstance(payload.get("fields"), list):
        return sorted(str(f) for f in payload["fields"])
    old, new = payload.get("old"), payload.get("new")
    if not isinstance(old, dict) or not isinstance(new, dict):
        return []
    return sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))


def policy_changed(
    conn: Connection, project_id: str, seq: int, actor: Any, payload: dict[str, Any]
) -> None:
    """A `policy_changed` whose actor is an agent (§6.1, §2.3): the project's owners."""
    membership_id = getattr(actor, "membership_id", None)
    if membership_id is None:
        return
    agent_id = conn.execute(
        select(t.membership.c.agent_id).where(t.membership.c.id == membership_id)
    ).scalar()
    if agent_id is None:
        return
    _write(
        conn,
        project_owners(conn, project_id),
        POLICY_BY_AGENT,
        {
            "project_id": project_id,
            "seq": seq,
            "actor": agent_id,
            "fields": changed_fields(payload),
        },
    )


def sandbox_unavailable(
    conn: Connection, placement: Any, owner_id: str, agent_id: str | None
) -> None:
    """A placement's agent runs without its sandbox (§15.7): its profile's owner, once per
    placement and generation, read from the owner's own records (they live 90 days)."""
    c = t.account_record.c
    # Compared in Python, not as JSON paths in SQL: the owner's few records of this type, and
    # one reading on every engine.
    for data in conn.execute(
        select(c.data).where(c.human_id == owner_id, c.type == SANDBOX)
    ).scalars():
        data = data or {}
        if data.get("placement_id") == placement.id and data.get("generation") == int(
            placement.generation
        ):
            return
    _write(
        conn,
        [owner_id],
        SANDBOX,
        {
            "project_id": placement.project_id,
            "placement_id": placement.id,
            "generation": int(placement.generation),
            "agent_id": agent_id,
            "runner_id": placement.runner_id,
        },
    )


# --- reading ---------------------------------------------------------------------------


def still_for(conn: Connection, human_id: str, kind: str, data: dict[str, Any]) -> bool:
    """Whether the human still is what made them a recipient (fails closed): the agent's or
    the runner's owner, or a member with trust `owner` of the project."""
    if kind == LEAKED:
        if data.get("runner_id"):
            return runner_owner(conn, data.get("runner_id")) == human_id
        return agent_owner(conn, data.get("agent_id")) == human_id
    if kind == SANDBOX:
        if data.get("agent_id"):
            return agent_owner(conn, data.get("agent_id")) == human_id
        created = conn.execute(
            select(t.placement.c.created_by).where(t.placement.c.id == data.get("placement_id"))
        ).scalar()
        return created == human_id
    project_id = str(data.get("project_id"))
    if human_id in project_owners(conn, project_id):
        return True
    member = str(data.get("member_id") or "")
    return (
        kind == TRUST_RAISED and member.startswith("agt-") and agent_owner(conn, member) == human_id
    )
