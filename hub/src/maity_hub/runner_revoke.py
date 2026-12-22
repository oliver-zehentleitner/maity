"""What revoking or removing a runner does to its agents (docs/api.md §15.3).

Per attached project the rule is `keep` or `stop`: the owner's `agents: "stop"`
override, else the project's `on_runner_revoke` within the instance setting
(`policy.runner_revoke_rule`). `stop` closes the runner's active placements there at
once and revokes the agent credentials they named: at once under the override,
otherwise `stop_grace_seconds` later, so that an agent can park its work first. A
credential due is refused from then on (`credential_revoked`, `runner_revoked`) and
shown as revoked; its revocation is written the first time it is used after that.
The owner's override also revokes, at once, the credential of every placement of the
runner whose clone may still be on the machine, closed or not, in any project.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, or_, select, update

from maity_hub import clock, events, namespace, placements, policy
from maity_hub import tables as t
from maity_hub.events import Actor
from maity_hub.runners import attached_project_ids, human_actor

REASON = "runner_revoked"


class RevocationDue(Exception):
    """An agent credential whose revocation fell due: written in a transaction of its
    own, since the call's own transaction rolls back with its refusal."""

    def __init__(self, credential_id: str, by: str | None) -> None:
        super().__init__(credential_id)
        self.credential_id = credential_id
        self.by = by


def due(row: Any) -> bool:
    """Whether a credential row's revocation after a runner's stop has fallen due. The row is
    an agent credential's or a runner credential's (`auth/caller.py`); only the first has
    `revoke_due_at`, so the `getattr` (in `effective_revoked_at`) is no fallback for an old
    schema."""
    return row.revoked_at is None and effective_revoked_at(row, clock.now()) is not None


def effective_revoked_at(row: Any, now: datetime) -> datetime | None:
    """Since when a credential row counts as revoked at `now` (§15.3): its written
    `revoked_at`, else its `revoke_due_at` once that is `now` or earlier, else None. A written
    revocation wins over a due one. The `getattr` is `due`'s: a runner credential's row has
    no `revoke_due_at`."""
    written: datetime | None = row.revoked_at
    if written is not None:
        return written
    when: datetime | None = getattr(row, "revoke_due_at", None)
    return when if when is not None and when <= now else None


def revoke_agent(
    conn: Connection,
    credential_id: str,
    by: str | None,
    project_ids: Collection[str] | None = None,
) -> None:
    """Revoke an agent credential a runner's stop names, and say so to the agent and the
    owners (`credential_revoked`, §15.10), once: only the revocation that wins says it. The
    event is written in each project the instance is attached to (§6.17), and in each of
    `project_ids`, the projects of the placements the revocation is about (a closed
    placement's project the instance may have left), in the order of their ids. Never one
    project chosen for the others. Those and every project the revocation writes in are
    locked first, in the order of their ids, before any write."""
    from maity_hub.auth.revocation import attached_projects, placement_projects, revoke_and_tell

    told = {*attached_projects(conn, [credential_id]), *(project_ids or ())}
    # `told` holds the projects `revocation.projects_of` reads but its placements' (§15.5)
    events.lock_projects(conn, {*told, *placement_projects(conn, [credential_id])})

    def tell() -> Iterator[tuple[str, str, Actor | None]]:
        agent_id = conn.execute(
            select(t.credential.c.agent_id).where(t.credential.c.id == credential_id)
        ).scalar_one()
        for project_id in sorted(told):
            yield project_id, agent_id, human_actor(conn, project_id, by)

    revoke_and_tell(conn, credential_id, REASON, by, tell)


def revoke_due(conn: Connection, credential_id: str, by: str | None) -> None:
    """In `events.transaction`: the revocation may announce (a lead instance's too)."""
    row = conn.execute(select(t.credential).where(t.credential.c.id == credential_id)).one()
    if due(row):
        revoke_agent(conn, credential_id, by)


def apply(
    conn: Connection,
    runner_id: str,
    *,
    agents: str,
    instance_rule: str,
    removing: bool,
    by: str | None,
) -> list[dict[str, Any]]:
    """Apply each attached project's rule; returns `[{project_id, rule, stopped}]`.
    `by` is the human who revoked, None for the hub (a suspension, §16.8).
    Under `DELETE` the placements close as `runner_removed`, under a revoke as
    `runner_revoked`; under `keep` nothing here changes."""
    now = clock.now()
    reason = "runner_removed" if removing else REASON
    attached = attached_project_ids(conn, runner_id)
    # The caller holds the runner's row; the projects' locks follow, in the order of their
    # ids, before any placement is read: a pickup's exchange (§15.9) takes its project's
    # lock first, so it either committed its credential, which is read here, or waits and
    # then finds its placement closed or the runner without its credential.
    # A caller that already holds project locks took this set's, in the same order, first
    # (`projects_to_lock`, the account's deletion).
    for project_id in _to_lock(conn, runner_id, attached, everywhere=agents == "stop"):
        events.lock_project(conn, project_id)
    results = []
    for project_id in attached:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        rule = "stop" if agents == "stop" else policy.runner_revoke_rule(project, instance_rule)
        stopped: list[str] = []
        if rule == "stop":
            actor = human_actor(conn, project_id, by)
            for placement in placements.active_rows(
                conn,
                t.placement.c.runner_id == runner_id,
                t.placement.c.project_id == project_id,
            ):
                placements.withdraw_open_request(conn, placement, "the runner was revoked", actor)
                placements.close_now(conn, placement, reason, actor, by)
                stopped.append(placement.id)
                if placement.credential_id is None:
                    continue
                if agents == "stop":  # the machine is in doubt: no grace (§15.3)
                    revoke_agent(conn, placement.credential_id, by, [project_id])
                else:
                    grace = timedelta(seconds=placement.stop_grace_seconds)
                    conn.execute(
                        update(t.credential)
                        .where(
                            t.credential.c.id == placement.credential_id,
                            t.credential.c.revoked_at.is_(None),
                        )
                        .values(revoke_due_at=now + grace, revoke_due_by=by)
                    )
        if agents == "stop":
            _due_now(conn, runner_id, project_id, by)
        results.append({"project_id": project_id, "rule": rule, "stopped": stopped})
    if agents == "stop":
        _on_the_machine(conn, runner_id, by)
    return results


def projects_to_lock(conn: Connection, runner_id: str) -> list[str]:
    """What `apply` locks under the owner's stop, and the runner's removal after it, in the
    order of their ids: for a caller that must take them together with other project locks
    of its own, all in one ordered pass, before it calls `apply`."""
    return _to_lock(conn, runner_id, attached_project_ids(conn, runner_id), everywhere=True)


def _to_lock(
    conn: Connection, runner_id: str, attached: list[str], *, everywhere: bool
) -> list[str]:
    """The projects `apply` locks, in the order of their ids: the attached ones, and under
    the owner's stop also every project where a placement of the runner is active or kept
    its clone, and every project the revocation of an agent credential a placement of the
    runner names writes in (`auth.revocation.projects_of`: an instance may be attached to
    projects the runner is not). Another project gains no placement of the runner
    meanwhile: that needs an attachment, and attaching takes the runner's row, which the
    caller holds."""
    from maity_hub.auth.revocation import projects_of

    found = set(attached)
    if everywhere:
        found.update(
            conn.execute(
                select(t.placement.c.project_id).where(_on_disk(runner_id)).distinct()
            ).scalars()
        )
        named = conn.execute(
            select(t.credential.c.id)
            .join(t.placement, t.placement.c.credential_id == t.credential.c.id)
            .where(t.placement.c.runner_id == runner_id, t.credential.c.revoked_at.is_(None))
            .distinct()
        ).scalars()
        found.update(projects_of(conn, list(named)))
    return sorted(found)


def _on_disk(runner_id: str) -> Any:
    """A placement of the runner whose clone may still be on its machine, with the agent
    credential in it: active, or stopped or closed for any reason while the runner has not
    reported the clone removed (§15.5)."""
    p = t.placement.c
    return (p.runner_id == runner_id) & or_(
        p.active.is_(True), p.workspace_state.is_(None), p.workspace_state != "removed"
    )


def _on_the_machine(conn: Connection, runner_id: str, by: str | None) -> None:
    """The owner's stop revokes at once every agent credential that may still be on the
    machine (§15.3): the one each placement of the runner names whose clone was not
    reported removed, in every project, attached or not. A placement closed for another
    reason (a `DELETE`, a detach, a member's removal) keeps its clone for its retention,
    and a runner without its credential can never report that clone removed."""
    named: dict[str, set[str]] = {}
    for row in conn.execute(
        select(t.credential.c.id, t.placement.c.project_id)
        .join(t.placement, t.placement.c.credential_id == t.credential.c.id)
        .where(_on_disk(runner_id), t.credential.c.revoked_at.is_(None))
        .distinct()
        .order_by(t.credential.c.id)
    ):
        named.setdefault(row.id, set()).add(row.project_id)
    for credential_id, project_ids in named.items():
        revoke_agent(conn, credential_id, by, project_ids)


def _due_now(conn: Connection, runner_id: str, project_id: str, by: str | None) -> None:
    """The owner's override revokes at once what an earlier `stop` left to its grace:
    the credentials named by this runner's placements in the project, closed by that
    revocation, and still waiting (§15.3) — never another agent's."""
    waiting = conn.execute(
        select(t.credential.c.id)
        .join(t.placement, t.placement.c.credential_id == t.credential.c.id)
        .where(
            t.placement.c.runner_id == runner_id,
            t.placement.c.project_id == project_id,
            t.placement.c.closed_reason.in_((REASON, "runner_removed")),
            t.credential.c.revoked_at.is_(None),
            t.credential.c.revoke_due_at.is_not(None),
        )
        .distinct()
        .order_by(t.credential.c.id)
    ).scalars()
    for credential_id in list(waiting):
        revoke_agent(conn, credential_id, by, [project_id])


def answer(
    conn: Connection, results: list[dict[str, Any]], human_id: str | None
) -> list[dict[str, Any]]:
    """`on_runner_revoke` of the revoke's or the DELETE's answer: the projects the
    caller is a member of (§15.3)."""
    if human_id is None:
        return []
    member_of = set(
        conn.execute(
            select(t.membership.c.project_id).where(
                t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
            )
        ).scalars()
    )
    slugs = namespace.full_names(conn, {r["project_id"] for r in results})
    return [
        {"project": slugs[r["project_id"]], "rule": r["rule"], "stopped": r["stopped"]}
        for r in results
        if r["project_id"] in member_of
    ]


def merge(before: list[dict[str, Any]] | None, after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a runner's revocations applied, per project: a later owner's stop on a key
    revoked already adds its placements to what the first one stopped (§15.3)."""
    merged = {a["project_id"]: dict(a, stopped=list(a["stopped"])) for a in before or []}
    for applied in after:
        found = merged.setdefault(applied["project_id"], dict(applied, stopped=[]))
        if applied["rule"] == "stop":
            found["rule"] = "stop"
        found["stopped"] += [p for p in applied["stopped"] if p not in found["stopped"]]
    return [merged[k] for k in sorted(merged)]
