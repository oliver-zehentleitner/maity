"""Placements: the desired state the hub asks of a runner, and what the runner reports
(docs/api.md §15.5–15.7).

A placement says that agent N should run on runner R with harness X in clone Z. Its
row carries the desired spec, the runner's latest report and the closing rules; the
history is in the events. Every function here runs inside the caller's transaction,
under the project lock, and emits what it changed.

Closing has two ways (§15.5). *At once* sets `active` to NULL. *Uniform* sets
`desired: stopped` and remembers the reason in `closing`; the runner's next terminal
report closes it, or it closes at once when the runner never acted on it or has no
live credential to report with.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any

from pydantic import AwareDatetime, TypeAdapter, ValidationError
from sqlalchemy import Connection, and_, delete, func, insert, not_, or_, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import (
    allowed_projects,
    availability,
    avatars,
    clock,
    events,
    forge,
    mentions,
    namespace,
)
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.clock import ts
from maity_hub.errors import ApiError, invalid
from maity_hub.errors import require_open as require_project_open
from maity_hub.events import Actor
from maity_hub.ids import new_id
from maity_hub.principals import principal_id
from maity_hub.runners import (
    attached_project_ids,
    human_actor,
    isolation_without_user,
    live_credential_id,
    repository_for,
    repository_offered,
)
from maity_hub.runners import audience as runner_audience

HARNESSES = (
    "claude-code", "codex", "opencode", "antigravity", "pi", "hermes", "kimi", "cline", "omp",
    "stub",
)  # fmt: skip
MODES = ("interactive", "supervised")
STATES = (
    "pending",
    "starting",
    "running",
    "stopping",
    "stopped",
    "exited",
    "failed",
    "rate_limited",
)
# reason -> the states it comes with (§15.7)
REASONS: dict[str, tuple[str, ...]] = {
    "capacity": ("pending",),
    "awaiting_operator": ("pending",),
    "harness_refused": ("failed",),
    "repository_refused": ("failed",),
    "project_refused": ("failed",),
    "harness_missing": ("failed",),
    "clone_failed": ("failed",),
    "workspace_in_use": ("failed",),
    "join_failed": ("failed",),
    "crash_loop": ("failed",),
    "hung": ("exited", "failed"),  # §15.14: the runner ended a run that produced nothing
    # §15.14: the harness's own exits as far as its adapter recognises them
    "network": ("exited",),
    "context_full": ("exited", "failed"),
    "auth": ("failed",),
    "harness_config": ("failed",),
    "quota": ("rate_limited", "exited", "failed"),
    "agent_credential_revoked": ("failed",),
    "oom_killed": ("failed", "exited"),
    "evicted": ("failed", "exited"),
    "image_pull": ("failed", "exited"),
    "stopped_by_hub": ("stopped",),
    "adopted": ("running",),
    # §15.16: a session an older `maity` started, ended at its idle point and resumed
    "updated": ("exited",),
    "orphaned": ("stopped",),
}
# `join_failed`'s detail is the hub's own error code (§15.7): any code in this form, matched
# with `fullmatch` only (`$` would take a final LF)
JOIN_DETAIL_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
# detail -> ("reason", r) or ("state", s): what it comes with (§15.7)
_JOIN_DETAILS = (
    "code_invalid",
    "expired",
    "not_found",
    "rate_limited",
    "insecure_transport",
    "pickup_not_allowed",
    "pickup_used",
    "network",
    "credential_missing",
)
DETAILS: dict[str, tuple[str, str]] = {
    "binary_not_found": ("reason", "harness_missing"),
    "version_failed": ("reason", "harness_missing"),
    # A tool the runner installed that waits for its owner's login (§15.16): the code of the
    # capacity report's `harnesses[].reason` (§15.3), which the runner's start gate hands on.
    "login_needed": ("reason", "harness_missing"),
    **{d: ("reason", "join_failed") for d in _JOIN_DETAILS},
    "origin_mismatch": ("reason", "workspace_in_use"),
    "other_agent": ("reason", "workspace_in_use"),
    "workspace_unrecorded": ("reason", "workspace_in_use"),
    "locked_by_process": ("reason", "workspace_in_use"),
    "not_a_plain_clone": ("reason", "workspace_in_use"),
    "workspace_in_repository": ("reason", "workspace_in_use"),
    "workspace_not_bare": ("reason", "workspace_in_use"),
    "stale_index_lock": ("state", "starting"),
    "sandbox_unavailable": ("state", "running"),
    # Started without the Keep the Why skill the placement names (§15.5): it could not be fetched.
    "keep_the_why_unavailable": ("state", "running"),
    "hot_loop": ("reason", "crash_loop"),
    "idle": ("reason", "hung"),
    "tool": ("reason", "hung"),
    # The runner's watch (§15.14): a session that stayed not listening, or never joined.
    "not_listening": ("reason", "hung"),
    "never_joined": ("reason", "hung"),
    "mode_unsupported": ("reason", "harness_refused"),
    "model_unsupported": ("reason", "harness_refused"),
    "effort_unsupported": ("reason", "harness_refused"),
    "target_unknown": ("reason", "harness_refused"),
    "codex_host_too_old": ("reason", "harness_refused"),
    "reset_unknown": ("state", "rate_limited"),
}
# A finding (§15.7): what the runner's watch concluded, and the signals it saw. Closed lists.
FINDING_CAUSES = (
    "harness_exited",
    "not_waiting",
    "wait_deaf",
    "never_joined",
    "usage_limit",
    "login_invalid",
    "pickup_refused",
    "unknown",
)
PANE_CODES = ("usage_limit", "login_prompt", "question_prompt")
SIGNAL_VALUES: dict[str, tuple[str, ...]] = {
    "process": ("alive", "gone"),
    "below": ("waiting", "working", "idle", "unknown"),
    "login": ("ok", "needed", "unknown"),
}
SIGNAL_KEYS = ("process", "exit_code", "below", "pane_match", "login", "pickup_code")
PANE_MATCH_MAX = 8
# The runner's own log lines in a finding (§15.7): at most 200, each 1 to 1024 bytes of
# printable ASCII, 24 KiB together.
LOG_LINES_MAX = 200
LOG_LINE_BYTES = 1024
LOG_TOTAL_BYTES = 24 * 1024
TIMESTAMP: TypeAdapter[datetime] = TypeAdapter(AwareDatetime)
# The form §1.1 gives every timestamp, `2026-10-21T13:41:10Z`; ASCII digits only, `fullmatch`.
WIRE_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
RUNNING_STATES = ("starting", "running", "stopping")
# Closing at once tells a running agent, except where it never ran or cannot listen:
# a refused or withdrawn proposal, and a removed membership (§15.10).
STOP_TOLD = ("removed", "detached", "project_archived", "runner_removed", "runner_revoked")
CLOSED_LIST_DAYS = 30
SPEC_FIELDS = ("harness", "mode", "model", "effort", "target", "stop_grace_seconds")
# The clone after a stop or a close (§15.5).
RETENTIONS = ("immediate", "3h", "24h", "7d")
WORKSPACE_STATES = ("retained", "removed", "kept")
WORKSPACE_REASONS = ("unsaved_work", "in_use", "not_inspectable", "not_recorded", "remove_failed")
HELD = ("retained", "kept")  # the clone is still on the runner's disk
# Closed with its runner's end: no runner is left to ask about the clone, the operator
# removes it (§15.5), so the runner's closed list never offers it for removal.
NO_RUNNER_LEFT = ("runner_revoked", "runner_removed")


class Refusal(ApiError):
    """A rule of §15.5 or §15.7 refuses the call, wherever the rule is checked."""


# --- reading ---------------------------------------------------------------------------


def row(conn: Connection, placement_id: str) -> Any:
    return conn.execute(select(t.placement).where(t.placement.c.id == placement_id)).one()


def open_request_id(conn: Connection, placement_id: str) -> str | None:
    found: str | None = conn.execute(
        select(t.request.c.id).where(
            t.request.c.placement_id == placement_id, t.request.c.status == "open"
        )
    ).scalar()
    return found


def terminal(report: dict[str, Any] | None) -> bool:
    """`stopped`, `failed`, or a final `exited` (§15.5)."""
    if report is None:
        return False
    state = report.get("state")
    return state in ("stopped", "failed") or (state == "exited" and report.get("retry_at") is None)


def is_current(placement: Any) -> bool:
    """`reported_current` (§15.5): computed, never stored."""
    report = placement.reported
    return report is not None and report.get("observed_generation") == placement.generation


def agent_of(conn: Connection, placement: Any) -> str | None:
    """The profile a placement runs: its membership's, or the one it admits that was not a
    member when placed (§15.6); None for a profile still to be created."""
    if placement.membership_id is None:
        admitted: str | None = placement.agent_id
        return admitted
    found: str = conn.execute(
        select(t.membership.c.agent_id).where(t.membership.c.id == placement.membership_id)
    ).scalar_one()
    return found


def _agent(conn: Connection, placement: Any) -> dict[str, Any]:
    if placement.membership_id is not None or placement.agent_id is not None:
        profile = t.agent_profile.c
        found = conn.execute(
            select(profile.id, profile.handle, profile.display_name).where(
                profile.id == agent_of(conn, placement)
            )
        ).one()
        return {
            "id": found.id,
            "handle": found.handle,
            "name": _name(conn, placement, found.handle),
            "display_name": found.display_name,
            "avatar_url": avatars.urls(conn, [found.id])[found.id],
        }
    return {  # a profile still to be created has no picture yet (§6.10)
        "id": None,
        "handle": placement.new_handle,
        "name": _name(conn, placement, placement.new_handle),
        "display_name": (placement.new_profile or {}).get("display_name"),
        "avatar_url": None,
    }


def _agent_ref(conn: Connection, placement: Any) -> tuple[str | None, str]:
    """The agent's id and handle alone, as its runner reads them (§15.8): the runner gets no
    name, display name or picture, so none is read on a route every runner polls. One query
    for a placement with a membership (the profile joined through it) or with an admitted
    profile (the profile itself); none for a profile still to be created, whose handle the
    placement already holds."""
    profile = t.agent_profile.c
    if placement.membership_id is not None:
        found = conn.execute(
            select(profile.id, profile.handle)
            .select_from(t.membership.join(t.agent_profile, t.membership.c.agent_id == profile.id))
            .where(t.membership.c.id == placement.membership_id)
        ).one()
        return found.id, found.handle
    if placement.agent_id is not None:
        found = conn.execute(
            select(profile.id, profile.handle).where(profile.id == placement.agent_id)
        ).one()
        return found.id, found.handle
    return None, placement.new_handle


def agent_handle(conn: Connection, placement: Any) -> str:
    """The agent's handle alone, no name, picture or owner: one query (the profile joined
    through the placement's membership, or the admitted profile itself), and none for a
    profile still to be created, whose handle the placement already holds."""
    return _agent_ref(conn, placement)[1]


def _name(conn: Connection, placement: Any, handle: str) -> str:
    """The agent's global name (§6.3): the runner view shows it outside one project."""
    owner = profile_owner(conn, placement)
    owner_handle: str = conn.execute(
        select(t.human.c.handle).where(t.human.c.id == owner)
    ).scalar_one()
    return mentions.global_name(owner_handle, handle)


def profile_owner_of(conn: Connection, values: dict[str, Any]) -> str:
    """The owner of the profile a new placement's membership runs."""
    owner: str = conn.execute(
        select(t.agent_profile.c.owner_id)
        .join(t.membership, t.membership.c.agent_id == t.agent_profile.c.id)
        .where(t.membership.c.id == values["membership_id"])
    ).scalar_one()
    return owner


def profile_owner(conn: Connection, placement: Any) -> str:
    """The human who owns the agent profile; for a profile still to be made, its creator."""
    agent_id = agent_of(conn, placement)
    if agent_id is None:
        creator: str = placement.created_by
        return creator
    # agent_owners -> public_projects -> ... -> deps -> runner_revoke: a module-level import cycles
    from maity_hub import agent_owners

    return agent_owners.require_owner(conn, agent_id)


def _runner(conn: Connection, runner_id: str) -> Any:
    return conn.execute(select(t.runner).where(t.runner.c.id == runner_id)).one()


def _continues(conn: Connection, placement: Any) -> bool:
    if placement.membership_id is None:
        return False
    return (
        conn.execute(
            select(t.placement.c.id).where(
                t.placement.c.membership_id == placement.membership_id,
                t.placement.c.runner_id == placement.runner_id,
                t.placement.c.clone == placement.clone,
                t.placement.c.active.is_(None),
                t.placement.c.id != placement.id,
                # A clone the runner reported removed is gone: nothing to continue (§15.5).
                or_(
                    t.placement.c.workspace_state.is_(None),
                    t.placement.c.workspace_state != "removed",
                ),
            )
        ).first()
        is not None
    )


def instance_of(conn: Connection, credential_id: str | None) -> str | None:
    """The instance a placement runs (§15.5): its credential's id, `null` before the first
    pickup's exchange."""
    if credential_id is None:
        return None
    found: str | None = conn.execute(
        select(t.credential.c.instance).where(t.credential.c.id == credential_id)
    ).scalar_one_or_none()
    return found


def _principal(conn: Connection, membership_id: int | None) -> str | None:
    return None if membership_id is None else principal_id(conn, membership_id)


def fresh_session(placement: Any) -> bool:
    """Whether the current generation is a reset's (§15.6): it starts on a fresh session."""
    return bool(placement.fresh_session_generation == placement.generation)


# The settings that apply to a placement (§15.14), in minutes. The owner's `agent_health` and a
# profile's `health` are not built yet, so the contract's defaults always apply.
HEALTH_DEFAULTS = {
    "hang_after_minutes": 30,
    "reply_within_minutes": 10,
    "tool_call_max_minutes": 120,
}


def health(placement: Any, *, runner: bool) -> dict[str, Any]:
    """`health` on a placement (§15.5, §15.14). The hub asks no check-in yet, so `state` is
    always `ok`; `flapping` is the placement's own (`restarted`). The runner reads only
    `flapping` and `settings` (§15.8)."""
    flapping = placement.flapping_since is not None
    if runner:
        return {"flapping": flapping, "settings": dict(HEALTH_DEFAULTS)}
    return {
        "state": "ok",
        "asked_at": None,
        "reply_by": None,
        "flapping": flapping,
        "flapping_since": ts(placement.flapping_since),
        "settings": dict(HEALTH_DEFAULTS),
    }


def view(
    conn: Connection, placement: Any, *, viewer_id: str, briefing: bool, logs: bool = False
) -> dict[str, Any]:
    """The placement as humans and agents read it (§15.5). `viewer_id` decides the
    runner owner's fields; `briefing` whether a profile still to be made shows it; `logs`
    whether a finding in `reported` keeps the runner's log lines (`reads_logs`, §15.7)."""
    runner = _runner(conn, placement.runner_id)
    project_name = namespace.name_of(conn, placement.project_id)
    approved = placement.approval_status
    found: dict[str, Any] = {
        "id": placement.id,
        "project": project_name,
        "project_id": placement.project_id,
        "agent": _agent(conn, placement),
        "runner": {"id": runner.id, "name": runner.name},
        "target": placement.target,
        "harness": placement.harness,
        "mode": placement.mode,
        "model": placement.model,
        "effort": placement.effort,
        "workspace": {
            "clone": placement.clone,
            "branch": placement.branch,
            "continues_existing": _continues(conn, placement),
        },
        "desired": placement.desired,
        "generation": placement.generation,
        "rejoin": placement.rejoin,
        "fresh_session": fresh_session(placement),
        "stop_grace_seconds": placement.stop_grace_seconds,
        "workspace_retention": placement.workspace_retention,
        "workspace_epoch": placement.workspace_epoch,
        "workspace_outcome": workspace_outcome(placement) if stopped_or_closed(placement) else None,
        "approval": {
            "status": approved,
            "request_id": open_request_id(conn, placement.id),
            "pending_change": placement.pending_change,
        },
        "credential_id": placement.credential_id,
        "instance": instance_of(conn, placement.credential_id),
        "reported_current": is_current(placement),
        "active": placement.active is True,
        "closed_at": ts(placement.closed_at),
        "closed_reason": placement.closed_reason,
        "created_by": placement.created_by,
        "proposed_by": _principal(conn, placement.proposed_by),
        # Placed by someone but the runner's owner, before only its owner could (§15.5).
        "foreign": profile_owner(conn, placement) != runner.owner_id,
        "created_at": ts(placement.created_at),
        "updated_by": placement.updated_by,
        "updated_at": ts(placement.updated_at),
        "reported": shown_report(placement.reported, logs=logs),
        "health": health(placement, runner=False),
        "nudge": None,  # no nudge route yet (§15.14)
    }
    if placement.membership_id is None and briefing:
        found["briefing"] = (placement.new_profile or {}).get("briefing")
    if viewer_id == runner.owner_id:
        found["session_hint"] = placement.session_hint
        found["logs_hint"] = f"maity-runner logs {placement.id}"
    return found


def owner_line(conn: Connection, placement: Any) -> dict[str, Any]:
    """The runner owner's line (§15.3): where an agent runs on their runner and who placed
    it, nothing else of the placement or its project, since the owner need not be a
    member there. It is what the runner on the owner's machine holds already."""
    runner = _runner(conn, placement.runner_id)
    return {
        "id": placement.id,
        "project": namespace.name_of(conn, placement.project_id),
        "agent": {"handle": _agent(conn, placement)["handle"]},
        "instance": instance_of(conn, placement.credential_id),
        "desired": placement.desired,
        "state": (placement.reported or {}).get("state"),
        "foreign": profile_owner(conn, placement) != runner.owner_id,
        "created_at": ts(placement.created_at),
    }


def workspace_outcome(placement: Any) -> dict[str, Any] | None:
    """`workspace_outcome` (§15.5): the runner's latest report on the clone, with a removal
    asked by hand; `null` until the runner reports and while the placement runs."""
    if placement.workspace_state is None:
        return None
    return {
        "state": placement.workspace_state,
        "reason": placement.workspace_reason,
        "unsaved": placement.workspace_unsaved or 0,
        "size_bytes": placement.workspace_size_bytes,
        "removes_at": ts(placement.workspace_removes_at),
        "epoch": placement.workspace_outcome_epoch,
        "remove_requested": placement.remove_requested_at is not None,
        "remove_requested_at": ts(placement.remove_requested_at),
        "reported_at": ts(placement.workspace_reported_at),
    }


def stopped_or_closed(placement: Any) -> bool:
    """`workspace_outcome` is about a placement that no longer runs: `null` while it runs,
    also after a `removed` taken while a start came in (§15.5)."""
    return placement.active is None or placement.desired == "stopped"


def held(placement: Any) -> bool:
    """The clone of a stopped or closed placement is still on the runner's disk (§15.6)."""
    return stopped_or_closed(placement) and placement.workspace_state in HELD


# The runner's own `since` in a stored report (`report`): the hub's, never served.
SINCE_REPORTED = "since_reported"


def shown_report(report: dict[str, Any] | None, *, logs: bool) -> dict[str, Any] | None:
    """`reported` as a reader sees it; without `logs` a finding comes without its `log`."""
    if report is None:
        return None
    hidden = ("seq", "session_hint", SINCE_REPORTED)
    shown = {k: v for k, v in report.items() if k not in hidden}
    if not logs and shown.get("finding") is not None:
        shown["finding"] = without_log(shown["finding"])
    return shown


def without_log(finding: dict[str, Any] | None) -> dict[str, Any] | None:
    """A finding without the runner's log lines (§15.7): what every reader but three gets,
    and what the `placement_reported` event carries."""
    if finding is None:
        return None
    return {k: v for k, v in finding.items() if k != "log"}


def reads_logs(
    conn: Connection, placement: Any, *, principal_id: str, trust: str | None, bridged: bool
) -> bool:
    """Whether a caller reads a finding's `log` (§15.5, §15.7): the runner's owner, the agent
    profile's owner, and the project's members with trust `owner` or `admin`; never through a
    bridge (`Maity-For`), whoever it serves."""
    if bridged:
        return False
    if trust in ("owner", "admin"):
        return True
    runner_owner = conn.execute(
        select(t.runner.c.owner_id).where(t.runner.c.id == placement.runner_id)
    ).scalar()
    return principal_id in (runner_owner, profile_owner(conn, placement))


# --- the agent's session, as the runner reads it (§15.8) ----------------------------------


def runner_sessions(conn: Connection, placements: list[Any]) -> dict[str, dict[str, Any] | None]:
    """Per placement its `session` (§15.8): when the newest session of its credential
    started, the episode of not listening that runs now, and whether the instance or the
    membership is paused and the instance dormant; `null` for a foreign placement, whose agent
    profile the runner's owner does not own. Computed at each read, for the whole page in a
    fixed number of statements whatever its rows; nothing of it is stored or an event."""
    if not placements:
        return {}
    runner_ids = {p.runner_id for p in placements}
    runner_owners = dict(
        conn.execute(
            select(t.runner.c.id, t.runner.c.owner_id).where(t.runner.c.id.in_(runner_ids))
        ).all()
    )
    membership_ids = {p.membership_id for p in placements if p.membership_id is not None}
    members = {
        m.id: m
        for m in conn.execute(
            select(
                t.membership.c.id,
                t.membership.c.paused_since,
                t.membership.c.availability_state,
                t.agent_profile.c.owner_id,
            )
            .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
            .where(t.membership.c.id.in_(membership_ids))
        )
    }
    credential_ids = {p.credential_id for p in placements if p.credential_id is not None}
    # The instance's pause and dormancy in the placement's project: its attachment there
    # (§6.17). Live attachments only; a revoked credential's attachment still counts, as the
    # credential row's pause and dormancy did before an instance could sit in several projects.
    a = t.instance_attachment.c
    attachments = {
        (r.credential_id, r.membership_id): r
        for r in conn.execute(
            select(a.credential_id, a.membership_id, a.paused_since, a.dormant_since).where(
                a.credential_id.in_(credential_ids),
                a.membership_id.in_(membership_ids),
                a.detached_at.is_(None),
            )
        )
    }
    s = t.agent_session.c
    started = dict(
        conn.execute(
            select(s.credential_id, func.max(s.started_at))
            .where(s.credential_id.in_(credential_ids))
            .group_by(s.credential_id)
        ).all()
    )
    # The open session of each credential, and its not-listening episode per project of the
    # page (`agent_session_project`, §5.3), in the same one read.
    sp = t.agent_session_project.c
    live: dict[str, Any] = {}
    episodes: dict[tuple[str, int], datetime] = {}
    for r in conn.execute(
        select(s.credential_id, s.supervisor, sp.membership_id, sp.not_listening_since)
        .outerjoin(
            t.agent_session_project,
            and_(sp.session_id == s.id, sp.membership_id.in_(membership_ids)),
        )
        .where(s.credential_id.in_(credential_ids), s.live.is_(True), s.ended_at.is_(None))
    ):
        live[r.credential_id] = r
        if r.not_listening_since is not None:
            episodes[(r.credential_id, r.membership_id)] = r.not_listening_since
    # §5.3 asks whether *an* active placement names the credential, not the row shown: a
    # closed placement's credential carried over to an active one (`carried_credential`).
    named_active = set(
        conn.execute(
            select(t.placement.c.credential_id).where(
                t.placement.c.credential_id.in_(credential_ids), t.placement.c.active.is_(True)
            )
        ).scalars()
    )
    found: dict[str, dict[str, Any] | None] = {}
    for p in placements:
        member = members.get(p.membership_id)
        owner = member.owner_id if member is not None else p.created_by
        if owner != runner_owners.get(p.runner_id):
            found[p.id] = None  # a foreign placement: its agent is not the runner owner's
            continue
        attachment = attachments.get((p.credential_id, p.membership_id))
        paused = (member is not None and member.paused_since is not None) or (
            attachment is not None and attachment.paused_since is not None
        )
        session = live.get(p.credential_id)
        since = episodes.get((p.credential_id, p.membership_id))
        # §5.3's exclusions, also before the worker's next pass has ended the episode.
        if (
            paused
            or (member is not None and (member.availability_state or "available") != "available")
            or (
                session is not None
                and session.supervisor is not None
                and p.credential_id in named_active
            )
        ):
            since = None
        found[p.id] = {
            "started_at": clock.rfc3339_or_none(started.get(p.credential_id)),
            "not_listening_since": clock.rfc3339_or_none(since),
            "paused": paused,
            "dormant": attachment is not None and attachment.dormant_since is not None,
        }
    return found


def runner_forge_kind(repository: str | None, forge_hosts: Iterable[tuple[str, str]]) -> str | None:
    """`forge_kind` beside a `repository` a runner reads (§15.8): the kind the operator's read
    list `MAITY_FORGE_HOSTS` gives its host (`forge.listed_kind`), `null` for a host the list
    does not name (github.com, which it never names, included) and wherever `repository` is
    `null`, withheld or absent, so the kind never says more than the URL would. Only a
    cross-check for the runner, whose own `[forges]` decides (hub/context/placements.md)."""
    return forge.listed_kind(repository, forge_hosts)


def for_runner(
    conn: Connection,
    placement: Any,
    skill: dict[str, str],
    sessions: dict[str, dict[str, Any] | None] | None = None,
    *,
    forge_hosts: Iterable[tuple[str, str]],
) -> dict[str, Any]:
    """A placement as its runner reads it (§15.8): never the briefing, the approval or
    who created it. `skill` is the Keep the Why skill the instance names
    (ktw_skill.for_runner), given only for a project that uses Keep the Why. `sessions` is
    `runner_sessions` of the page the placement is read in; without it the placement's own
    is computed. `forge_hosts` is the operator's read list `MAITY_FORGE_HOSTS`, whose kind
    for the repository's host the workspace carries as `forge_kind` (`runner_forge_kind`)."""
    if sessions is None or placement.id not in sessions:
        sessions = runner_sessions(conn, [placement])
    project = conn.execute(
        select(
            t.project.c.id,
            t.project.c.repository_url,
            t.project.c.repository_public,
            t.project.c.keep_the_why,
        ).where(t.project.c.id == placement.project_id)
    ).one()
    runner_owner = conn.execute(
        select(t.runner.c.owner_id).where(t.runner.c.id == placement.runner_id)
    ).scalar()
    agent_id, handle = _agent_ref(conn, placement)
    repository = repository_for(conn, project, runner_owner)
    found: dict[str, Any] = {
        "id": placement.id,
        # The full name, the fixed id the runner keys the clone on, and the earlier full
        # names its configured project list may still name (§6.25, §15.5).
        "project": namespace.name_of(conn, placement.project_id),
        "project_id": placement.project_id,
        "project_aliases": namespace.aliases_of(conn, placement.project_id),
        "generation": placement.generation,
        "desired": placement.desired,
        "agent": {
            "id": agent_id,
            "handle": handle,
            "member": placement.membership_id is not None,
            "credential_expected": placement.credential_id is not None,
        },
        "instance": instance_of(conn, placement.credential_id),  # §15.5
        "harness": placement.harness,
        "mode": placement.mode,
        "model": placement.model,
        "effort": placement.effort,
        "target": placement.target,
        "workspace": {
            "clone": placement.clone,
            "branch": placement.branch,
            # Withheld from an outsider's runner while not found public (§15.8, ruling Q1).
            "repository": repository,
            "forge_kind": runner_forge_kind(repository, forge_hosts),
        },
        "rejoin": placement.rejoin,
        "fresh_session": fresh_session(placement),
        # The skill the runner delivers to the session, fetched at this commit (§15.5).
        "keep_the_why": dict(skill) if project.keep_the_why else None,
        "stop_grace_seconds": placement.stop_grace_seconds,
        "workspace_retention": placement.workspace_retention,
        "workspace_epoch": placement.workspace_epoch,
        # What the hub knows of the agent behind it, for the runner's watch (§15.8, §15.14).
        "session": sessions[placement.id],
        # Its presence tells the runner the hub takes `run` and `last_activity_at` (§15.14).
        "health": health(placement, runner=True),
        "nudge": None,
        "seq": placement.reported_seq,
    }
    if stopped_or_closed(placement):
        # What the runner removes, keeps or was asked to remove by hand (§15.8).
        found["workspace_outcome"] = workspace_outcome(placement)
    return found


def runner_reads(conn: Connection, runner_id: str) -> list[Any]:
    """The placements a runner reads (§15.8): active and approved. A detached runner's
    closing placements are among them until each is closed."""
    return list(
        conn.execute(
            select(t.placement)
            .where(
                t.placement.c.runner_id == runner_id,
                t.placement.c.active.is_(True),
                t.placement.c.approval_status == "approved",
            )
            .order_by(t.placement.c.created_at, t.placement.c.id)
        ).all()
    )


def runner_reads_closed(conn: Connection, runner_id: str) -> list[Any]:
    """`closed=true` (§15.8): the runner's closed placements, closed at any time, whose
    clone it has not reported removed, wherever they are, so a detach does not orphan a
    clone. Never one closed with the runner's own end (`NO_RUNNER_LEFT`, §15.5)."""
    p = t.placement.c
    return list(
        conn.execute(
            select(t.placement)
            .where(
                p.runner_id == runner_id,
                p.active.is_(None),
                p.approval_status == "approved",
                or_(p.workspace_state.is_(None), p.workspace_state != "removed"),
                p.closed_reason.not_in(NO_RUNNER_LEFT),
            )
            .order_by(p.closed_at, p.id)
        ).all()
    )


def reading_projects(conn: Connection, runner_id: str) -> list[str]:
    """The projects a runner reads: attached ones, and those with an active placement of
    it (§15.8)."""
    attached = set(attached_project_ids(conn, runner_id))
    with_placements = set(
        conn.execute(
            select(t.placement.c.project_id).where(
                t.placement.c.runner_id == runner_id, t.placement.c.active.is_(True)
            )
        ).scalars()
    )
    return sorted(attached | with_placements)


def active_count(conn: Connection, project_id: str, runner_id: str | None = None) -> int:
    query = select(func.count()).where(
        t.placement.c.project_id == project_id, t.placement.c.active.is_(True)
    )
    if runner_id is not None:
        query = query.where(t.placement.c.runner_id == runner_id)
    count: int = conn.execute(query).scalar_one()
    return count


def request_summary(conn: Connection, placement_id: str | None) -> dict[str, Any] | None:
    """`placement` inline in the request view (§15.11)."""
    if placement_id is None:
        return None
    placement = row(conn, placement_id)
    runner = _runner(conn, placement.runner_id)
    spec = {**view_spec(placement), **(placement.pending_change or {})}
    return {
        "id": placement.id,
        "agent": _agent(conn, placement),
        "runner_name": runner.name,
        "harness": spec["harness"],
        "model": spec["model"],
        "effort": spec["effort"],
        "mode": spec["mode"],
        "target": spec["target"],
        "isolation": _isolation(runner.capabilities, spec["target"]),
    }


def _isolation(capabilities: dict[str, Any] | None, target: str | None) -> dict[str, Any] | None:
    """The chosen target's `isolation` without the OS `user`: the request is read by the
    agent's owner and the project's admins, and the user is the runner owner's configuration
    (§15.3, as `runners.without_user` keeps it from them in the runner view, by the same
    `runners.isolation_without_user`). An isolation that is not a dict fails here, as before;
    the view passes one through."""
    found = _target_isolation(capabilities, target)
    return None if found is None else isolation_without_user(found)


def _target_isolation(
    capabilities: dict[str, Any] | None, target: str | None
) -> dict[str, Any] | None:
    targets = (capabilities or {}).get("targets") or []
    if target is None and len(targets) == 1:
        isolation: dict[str, Any] | None = targets[0].get("isolation")
        return isolation
    for found in targets:
        if found.get("name") == target:
            chosen: dict[str, Any] | None = found.get("isolation")
            return chosen
    return None


def view_spec(placement: Any) -> dict[str, Any]:
    """The fields a change of spec may touch, as the placement has them now."""
    return {name: getattr(placement, name) for name in SPEC_FIELDS}


# --- what a runner offers (§15.3) ----------------------------------------------------------


def check_offered(runner: Any, spec: dict[str, Any]) -> None:
    """Refuse a spec outside what the runner last advertised; never a grant (§15.3). A
    runner from before `efforts` advertises none, so a named effort is refused there, never
    sent to a runner that would drop it (tsk-0fr0xzy2ce95)."""
    harness, mode, model, target = spec["harness"], spec["mode"], spec["model"], spec["target"]
    effort = spec.get("effort")
    capabilities = runner.capabilities or {}
    offers = [h for h in capabilities.get("harnesses") or [] if h.get("available")]
    names = {x.get("name") for x in capabilities.get("targets") or []}
    offer = next((h for h in offers if h.get("id") == harness), None)
    ok = (
        offer is not None
        and mode in (offer.get("modes") or [])
        and (model is None or model in (offer.get("models") or []))
        and (effort is None or effort in (offer.get("efforts") or []))
        and (target is None or (target in names and target in (offer.get("targets") or [])))
    )
    if not ok:
        keys = ("id", "modes", "models", "efforts", "targets")
        offered = [{k: h.get(k) for k in keys} for h in offers]
        raise Refusal(
            409,
            "harness_not_offered",
            "the runner does not offer this harness, mode, model, effort or target",
            {"offered": offered},
        )


def default_mode(runner: Any, harness: str) -> str | None:
    for offer in (runner.capabilities or {}).get("harnesses") or []:
        if offer.get("id") == harness:
            found: str | None = offer.get("default_mode")
            return found
    return None


def check_repository(runner: Any, repository_url: str | None) -> None:
    """The project's repository must match one of the runner's advertised patterns
    (`runners.repository_offered`). A project without a repository is refused here, where
    the view skips it; an empty URL is matched as its name `""`, and a `repositories`
    value that is not a list is iterated as it is, both as before."""
    if repository_url is None:
        raise Refusal(409, "repository_not_offered", "the project has no repository")
    patterns = (runner.capabilities or {}).get("repositories") or []
    if not repository_offered(patterns, repository_url):
        raise Refusal(
            409, "repository_not_offered", "the runner does not offer the project's repository"
        )


# --- events ---------------------------------------------------------------------------------


def _payload(placement: Any) -> dict[str, Any]:
    return {
        "placement_id": placement.id,
        "generation": placement.generation,
        "desired": placement.desired,
        "harness": placement.harness,
        "target": placement.target,
        "approval": {"status": placement.approval_status},
        "closed_reason": placement.closed_reason,
    }


def _audience(conn: Connection, placement: Any, *, runner: bool) -> list[str]:
    names = [f"member:{placement.created_by}", f"member:{profile_owner(conn, placement)}"]
    if runner and placement.approval_status == "approved":
        names.insert(0, runner_audience(placement.runner_id))
    return list(dict.fromkeys(names))


def announce(
    conn: Connection,
    placement_id: str,
    kind: str,
    actor: Actor | None,
    reason: str | None = None,
) -> None:
    """`placement_created` or `placement_updated`: never the briefing, a hint or a code."""
    placement = row(conn, placement_id)
    payload = _payload(placement)
    if reason is not None:
        payload["reason"] = reason
    events.emit(
        conn,
        placement.project_id,
        kind,
        _audience(conn, placement, runner=True),
        payload,
        actor=actor,
        subject=("placement", placement.id),
    )


def _stop_requested(conn: Connection, placement: Any, actor: Actor | None, by: str | None) -> None:
    """Tell the agent it is about to be stopped, so it can checkpoint (§15.10)."""
    if placement.membership_id is None:
        return
    agent_id = _principal(conn, placement.membership_id)
    events.emit(
        conn,
        placement.project_id,
        "agent_stop_requested",
        [f"member:{agent_id}"],
        {"placement_id": placement.id, "grace_seconds": placement.stop_grace_seconds, "by": by},
        actor=actor,
        subject=("placement", placement.id),
    )


# --- changing --------------------------------------------------------------------------------


# `desired: running` cancels the clock and clears `workspace_outcome` (§15.5); a removal
# asked by hand goes with it, since the start keeps the clone.
OUTCOME_CLEARED: dict[str, Any] = {
    "workspace_state": None,
    "workspace_reason": None,
    "workspace_unsaved": None,
    "workspace_size_bytes": None,
    "workspace_removes_at": None,
    "workspace_outcome_epoch": None,
    "workspace_reported_at": None,
    "remove_requested_at": None,
}


def _write(conn: Connection, placement_id: str, by: str | None, **values: Any) -> Any:
    conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement_id)
        .values(**values, updated_by=by, updated_at=clock.now())
    )
    return row(conn, placement_id)


def create(
    conn: Connection, values: dict[str, Any], actor: Actor | None, reason: str | None
) -> Any:
    placement_id = new_id("placement")
    now = clock.now()
    try:
        with conn.begin_nested():
            conn.execute(
                insert(t.placement).values(
                    id=placement_id,
                    generation=1,
                    rejoin=False,
                    reported_seq=0,
                    created_at=now,
                    updated_at=now,
                    active=True,
                    **values,
                )
            )
    except IntegrityError:  # the checks passed, a concurrent placement got there first
        raise Refusal(409, "placement_exists", "an active placement holds this") from None
    announce(conn, placement_id, "placement_created", actor, reason)
    return row(conn, placement_id)


def carried_credential(
    conn: Connection, membership_id: int, runner_id: str, clone: str
) -> str | None:
    """The latest closed placement of (membership, runner, clone) passes its unrevoked
    credential on (§15.5)."""
    latest = conn.execute(
        select(t.placement.c.credential_id)
        .where(
            t.placement.c.membership_id == membership_id,
            t.placement.c.runner_id == runner_id,
            t.placement.c.clone == clone,
            t.placement.c.active.is_(None),
        )
        .order_by(t.placement.c.closed_at.desc())
        .limit(1)
    ).scalar()
    if latest is None:
        return None
    revoked = conn.execute(
        select(t.credential.c.revoked_at).where(t.credential.c.id == latest)
    ).scalar()
    if revoked is not None:
        return None
    # One placement per instance (§15.5): a credential another active placement runs stays
    # with it, and this one joins as an instance of its own.
    named = conn.execute(
        select(t.placement.c.id).where(
            t.placement.c.credential_id == latest, t.placement.c.active.is_(True)
        )
    ).first()
    return None if named is not None else latest


def free_clone(
    conn: Connection, project_id: str, runner_id: str, membership_id: int | None, handle: str
) -> str:
    """The clone a placement gets when it names none (§15.5): the first of `<handle>`,
    `<handle>-2`, `<handle>-3`, … on that runner that no active placement of the project
    names, and that no closed placement of another membership names whose clone the runner
    has not reported removed. A clone this membership left there is taken up again."""
    rows = conn.execute(
        select(
            t.placement.c.clone,
            t.placement.c.membership_id,
            t.placement.c.active,
            t.placement.c.workspace_state,
        ).where(
            t.placement.c.project_id == project_id,
            t.placement.c.runner_id == runner_id,
            or_(t.placement.c.clone == handle, t.placement.c.clone.like(f"{handle}-%")),
        )
    ).all()
    taken = {
        r.clone
        for r in rows
        if r.active is True
        or (
            (membership_id is None or r.membership_id != membership_id)
            and r.workspace_state != "removed"
        )
    }
    n = 1
    while True:
        clone = handle if n == 1 else f"{handle}-{n}"
        if clone not in taken:
            return clone
        n += 1


def instances_held(conn: Connection, membership_id: int) -> int:
    """What a membership holds of its `max_instances` (§15.5, §6.31): its active instances,
    joined by hand or by a pickup, plus its active placements that hold no live credential
    yet (before their first pickup, or waiting to rejoin), which will each start one. The
    count a placement's creation meets and the limits overview shows."""
    return instances_held_by(conn, [membership_id]).get(membership_id, 0)


def instances_held_by(conn: Connection, membership_ids: Iterable[int]) -> dict[int, int]:
    """`instances_held` of several memberships, in two statements per chunk of ids: a
    membership that holds nothing is not in the answer."""
    from maity_hub import instances

    a, p = t.instance_attachment.c, t.placement.c
    held: dict[int, int] = {}
    for ids in chunks(membership_ids):
        active = conn.execute(
            select(a.membership_id, func.count())
            .select_from(instances.credential_join())
            .where(a.membership_id.in_(ids), instances.attached_now())
            .group_by(a.membership_id)
        ).all()
        # A placement's credential is live when it is an active instance of the placement's
        # own membership.
        live = (
            select(t.credential.c.id)
            .select_from(instances.credential_join())
            .where(
                a.membership_id == p.membership_id,
                t.credential.c.id == p.credential_id,
                instances.attached_now(),
            )
            .exists()
        )
        waiting = conn.execute(
            select(p.membership_id, func.count())
            .where(
                p.membership_id.in_(ids),
                p.active.is_(True),
                or_(p.credential_id.is_(None), not_(live)),
            )
            .group_by(p.membership_id)
        ).all()
        for membership_id, count in (*active, *waiting):
            held[membership_id] = held.get(membership_id, 0) + int(count)
    return held


def refuse_over_placements(conn: Connection, project: Any, *, sees_ceiling: bool) -> None:
    """`placement_quota` with the quota details (§6.31) when the project holds as many
    active placements as `max_placements` in effect allows. The details name the project
    by its current full name, never the alias the request came by (§6.25)."""
    from maity_hub import ceilings

    limit = ceilings.resolve(conn, "max_placements", project, project.max_placements)
    count = active_count(conn, project.id)
    if count >= limit.limit:
        raise ceilings.refuse(
            409,
            "placement_quota",
            "the project's placements are at its limit",
            limit,
            count,
            namespace.full_name(conn, project),
            sees_ceiling=sees_ceiling,
        )


def set_desired(
    conn: Connection,
    placement: Any,
    desired: str,
    actor: Actor | None,
    by: str | None,
    *,
    tell_agent: bool = True,
) -> Any:
    if placement.desired == desired:
        return placement
    cleared = OUTCOME_CLEARED if desired == "running" else {}
    changed = _write(conn, placement.id, by, desired=desired, **cleared)
    if desired == "stopped":
        revoke_unused_joins(conn, t.join_link.c.placement_id == placement.id)
        withdraw_flapping_request(conn, placement.id, "the agent was stopped")
        if terminal(placement.reported) and is_current(placement):
            end_outage(conn, changed, "the agent was stopped")  # nothing left to stop
            end_unsandboxed(conn, changed, "the agent was stopped")
    if desired == "stopped" and tell_agent:
        _stop_requested(conn, changed, actor, by)
    announce(conn, placement.id, "placement_updated", actor)
    availability.recompute_runner_limit(conn, placement.membership_id, actor)  # §6.12
    return changed


def change_spec(
    conn: Connection,
    placement: Any,
    change: dict[str, Any],
    actor: Actor | None,
    by: str | None,
    reason: str | None = None,
) -> Any:
    """Apply a change of the spec: a new generation, so a running agent restarts on it. One
    by a human or an agent with trust `admin` or `owner` clears flapping (§15.14)."""
    changed = _write(conn, placement.id, by, generation=placement.generation + 1, **change)
    if placement.flapping_since is not None and clears_flapping(conn, placement, actor):
        _clear_flapping(conn, placement.id)
        changed = row(conn, placement.id)
    announce(conn, placement.id, "placement_updated", actor, reason)
    return changed


def propose_change(conn: Connection, placement: Any, change: dict[str, Any], by: str) -> Any:
    """An agent's change of spec under `consent`: stored beside the running spec until it
    is settled; the runner keeps the current generation (§15.6)."""
    return _write(conn, placement.id, by, pending_change=change)


def approve(conn: Connection, placement: Any, actor: Actor | None, by: str | None) -> Any:
    approved = _write(conn, placement.id, by, approval_status="approved")
    announce(conn, placement.id, "placement_updated", actor)
    return approved


def restart(
    conn: Connection,
    placement: Any,
    rejoin: bool,
    actor: Actor | None,
    by: str | None,
    *,
    fresh_session: bool = False,
) -> Any:
    """A restart; `fresh_session` makes it a reset (§15.6): the new generation starts the
    harness on a fresh session instead of resuming the last one."""
    generation = placement.generation + 1
    fresh = {"fresh_session_generation": generation} if fresh_session else {}
    changed = _write(
        conn,
        placement.id,
        by,
        generation=generation,
        desired="running",
        rejoin=rejoin or placement.rejoin,
        **fresh,
        **OUTCOME_CLEARED,
    )
    # It counts toward flapping (§15.14); one that clears it is the first of a new window.
    if placement.flapping_since is not None and clears_flapping(conn, placement, actor):
        _clear_flapping(conn, placement.id)
    restarted(conn, placement.id, "restart", [None])
    changed = row(conn, placement.id)
    announce(conn, placement.id, "placement_updated", actor)
    if placement.desired != "running":
        availability.recompute_runner_limit(conn, placement.membership_id, actor)  # §6.12
    return changed


def close_now(
    conn: Connection,
    placement: Any,
    closed_reason: str,
    actor: Actor | None,
    by: str | None,
    *,
    desired: str = "stopped",
) -> Any:
    if placement.active is None:
        return placement
    end_outage(conn, placement, "the placement was closed")
    end_unsandboxed(conn, placement, "the placement was closed")
    withdraw_flapping_request(conn, placement.id, "the placement was closed")
    if placement.desired == "running" and closed_reason in STOP_TOLD:
        # Every change to `desired: stopped` tells the agent (§15.10), a close at once too.
        _stop_requested(conn, placement, actor, by)
    closed = _write(
        conn,
        placement.id,
        by,
        active=None,
        desired=desired,
        closed_at=clock.now(),
        closed_reason=closed_reason,
        closing=None,
    )
    revoke_unused_joins(conn, t.join_link.c.placement_id == placement.id)
    announce(conn, placement.id, "placement_updated", actor)
    availability.placement_closed(conn, closed, actor)
    return closed


def close_uniform(
    conn: Connection, placement: Any, closed_reason: str, actor: Actor | None, by: str | None
) -> Any:
    """Close the uniform way (§15.5): stop it and close on the runner's terminal report,
    or at once when nobody will report."""
    if placement.active is None:
        return placement
    nobody_reports = (
        placement.reported is None
        or placement.approval_status != "approved"
        or live_credential_id(conn, placement.runner_id) is None
        # After a terminal report nothing runs that a stop could end.
        or (terminal(placement.reported) and is_current(placement))
    )
    if nobody_reports:
        return close_now(conn, placement, closed_reason, actor, by)
    # Deleted, or its project archived (§15.7): over now, not when the runner reports.
    end_outage(conn, placement, "the placement is closing")
    end_unsandboxed(conn, placement, "the placement is closing")
    withdraw_flapping_request(conn, placement.id, "the placement is closing")
    stopping = placement.desired != "stopped"
    changed = _write(conn, placement.id, by, desired="stopped", closing=closed_reason)
    if stopping:
        _stop_requested(conn, changed, actor, by)
    announce(conn, placement.id, "placement_updated", actor)
    if stopping:
        availability.recompute_runner_limit(conn, placement.membership_id, actor)  # §6.12
    return changed


def active_rows(conn: Connection, *conditions: Any) -> list[Any]:
    return list(
        conn.execute(
            select(t.placement)
            .where(t.placement.c.active.is_(True), *conditions)
            .order_by(t.placement.c.created_at, t.placement.c.id)
        ).all()
    )


# --- hooks from other parts of the hub ------------------------------------------------------


def credential_revoked(conn: Connection, credential_id: str, by: str | None) -> None:
    """Revoking the agent credential a placement names stops it, in the same transaction,
    without closing it (§15.5). The agent cannot read a stop request any more."""
    for placement in active_rows(conn, t.placement.c.credential_id == credential_id):
        set_desired(conn, placement, "stopped", None, by, tell_agent=False)


def forget_boss(conn: Connection, project_id: str, membership_id: int) -> None:
    """A removed member is no longer the boss of a profile an active placement will
    create: its stored `reports_to` becomes null (§6.2). No event and no `generation`:
    the stored join fields are in no view and the runner never reads them."""
    for row in active_rows(conn, t.placement.c.project_id == project_id):
        profile = row.new_profile or {}
        if profile.get("reports_to") == membership_id:
            conn.execute(
                update(t.placement)
                .where(t.placement.c.id == row.id)
                .values(new_profile={**profile, "reports_to": None})
            )


def _membership_and_waiting(conn: Connection, membership_id: int) -> list[Any]:
    """A membership's active placements, and the project's placements of its profile that
    hold no credential yet, those made while it was not a member included (§6.2): a removal
    or an isolation is not undone by a placement still waiting for its pickup."""
    member = conn.execute(
        select(t.membership.c.project_id, t.membership.c.agent_id).where(
            t.membership.c.id == membership_id
        )
    ).one()
    closing = active_rows(conn, t.placement.c.membership_id == membership_id)
    if member.agent_id is not None:
        closing += active_rows(
            conn,
            t.placement.c.project_id == member.project_id,
            t.placement.c.agent_id == member.agent_id,
            t.placement.c.membership_id.is_(None),
            t.placement.c.credential_id.is_(None),
        )
    return closing


def membership_removed(conn: Connection, membership_id: int, actor: Actor | None, by: str) -> None:
    for placement in _membership_and_waiting(conn, membership_id):
        if placement.closing == "detached":
            # Its runner's attachment closed first in the same call (an outsider's block,
            # §3.1, §15.4): it is already ending the uniform way, stopped and told, and closes
            # `detached` on the runner's report; not overwritten here (review A2949, F4).
            continue
        withdraw_open_request(conn, placement, "the membership was removed", actor)
        close_now(conn, placement, "membership_removed", actor, by)
    # Its proposals go with it, a placement's and every other kind's (`proposals`): a go
    # must not approve what nobody proposes now.
    proposed = conn.execute(
        select(t.request).where(
            t.request.c.asked_by == membership_id,
            t.request.c.status == "open",
            or_(t.request.c.placement_id.isnot(None), t.request.c.proposal.isnot(None)),
        )
    ).all()
    for request in proposed:
        from maity_hub.routes.requests import close_request

        close_request(conn, request.id, "withdrawn", actor, reason="the proposer was removed")
        settle(conn, request, "withdrawn", actor, by)


def membership_isolated(conn: Connection, membership_id: int, actor: Actor | None, by: str) -> None:
    """An isolated agent's placements close at once, as for a removal; lifting the
    isolation does not reopen them (§6.2, §15.5). The project's placements of its profile
    still waiting for a credential close with them."""
    for placement in _membership_and_waiting(conn, membership_id):
        withdraw_open_request(conn, placement, "the agent was isolated", actor)
        close_now(conn, placement, "membership_isolated", actor, by)


def creator_left(
    conn: Connection, project_id: str, human_id: str, actor: Actor | None, by: str
) -> None:
    """The person who proposed a placement is no member any more: one that has not made its
    membership yet closes at once, its consent request withdrawn, so no runner outlives the
    person who set it going (§6.2, §15.6)."""
    for placement in active_rows(
        conn,
        t.placement.c.project_id == project_id,
        t.placement.c.created_by == human_id,
        t.placement.c.membership_id.is_(None),
    ):
        if placement.closing == "detached":
            # Already ending the uniform way after its runner's detach in the same call (an
            # outsider's block, §3.1, §15.4), as `membership_removed` keeps it (review N1).
            continue
        withdraw_open_request(conn, placement, "the proposer left the project", actor)
        close_now(conn, placement, "withdrawn", actor, by)


def profile_deleted(
    conn: Connection, agent_id: str, actor_in: Callable[[str], Actor], by: str
) -> None:
    """A deleted profile is never placed again (§6.3): the placements that admit it while
    it is not a member yet close at once, as a removal (`removed`). The runner never ran an
    agent for them; those of its memberships close with the memberships' removal."""
    for placement in active_rows(
        conn, t.placement.c.agent_id == agent_id, t.placement.c.membership_id.is_(None)
    ):
        events.lock_project(conn, placement.project_id)
        actor = actor_in(placement.project_id)
        withdraw_open_request(conn, placement, "the profile was deleted", actor)
        close_now(conn, row(conn, placement.id), "removed", actor, by)


def runner_removed(conn: Connection, runner_id: str, by: str) -> None:
    """Close every placement of a removed runner at once. Those whose last report said they
    were still running (`still_running`, §15.3) are read back from the closed rows by the
    answer's loader (`routes/runners._load_removal`), which a replay needs too."""
    revoke_unused_joins(conn, t.join_link.c.runner_id == runner_id)
    for placement in active_rows(conn, t.placement.c.runner_id == runner_id):
        actor = human_actor(conn, placement.project_id, by)
        withdraw_open_request(conn, placement, "the runner was removed", actor)
        close_now(conn, placement, "runner_removed", actor, by)


def close_for(
    conn: Connection,
    placement: Any,
    closed_reason: str,
    why: str,
    actor: Actor | None,
    by: str | None,
    *,
    escape_closing: bool = False,
) -> Any:
    """End a placement a person or the hub ends from outside (§15.5): withdraw its open
    request (`why` is what the request says), then close the uniform way, which closes at
    once what nobody will report on (a proposal not approved yet, never seen by the runner,
    included). `escape_closing` is the `DELETE` escape, for a runner that never reports: a
    placement already closing closes at once."""
    withdraw_open_request(conn, placement, why, actor)
    current = row(conn, placement.id)
    if escape_closing and placement.closing is not None:
        return close_now(conn, current, closed_reason, actor, by)
    return close_uniform(conn, current, closed_reason, actor, by)


def detached(
    conn: Connection, project_id: str, runner_id: str, actor: Actor | None, by: str | None
) -> None:
    for placement in active_rows(
        conn, t.placement.c.project_id == project_id, t.placement.c.runner_id == runner_id
    ):
        close_for(conn, placement, "detached", "the runner was detached", actor, by)


def project_archived(
    conn: Connection, project_id: str, actor: Actor | None, by: str | None
) -> None:
    for placement in active_rows(conn, t.placement.c.project_id == project_id):
        close_for(conn, placement, "project_archived", "the project was archived", actor, by)


def revoke_unused_joins(conn: Connection, *where: Any, now: datetime | None = None) -> None:
    """Revoke the runner pickups (§15.9) that `where` selects and nobody exchanged yet: a
    stopped or closed placement, or a runner without its credential, mints no agent. The
    exchange checks the placement and the runner again under the lock as well. `now` is the
    time the caller stamps its other rows with in the same transaction."""
    j = t.join_link.c
    conn.execute(
        update(t.join_link)
        .where(j.placement_id.is_not(None), j.used_at.is_(None), j.revoked_at.is_(None), *where)
        .values(revoked_at=clock.now() if now is None else now)
    )


def runner_credential_gone(
    conn: Connection, runner_id: str, by: str | None, *, replaced: bool = False
) -> None:
    """The runner's credential was revoked (`revoke_runner_credential` calls this). Its
    unused pickups end with the credential that fetched them (§15.9). A runner without a
    live credential reports nothing: what was closing closes now. A re-pair (`replaced`)
    leaves it closing, as its new credential takes over the same placements (§15.3)."""
    revoke_unused_joins(conn, t.join_link.c.runner_id == runner_id)
    if replaced:
        return
    for placement in active_rows(
        conn, t.placement.c.runner_id == runner_id, t.placement.c.closing.isnot(None)
    ):
        close_now(conn, placement, placement.closing, None, by)


# --- consent (§15.6) ------------------------------------------------------------------------


def withdraw_open_request(
    conn: Connection, placement: Any, reason: str, actor: Actor | None
) -> bool:
    """Withdraw the placement's open consent request, if any; True when there was one.
    The placement side is the caller's to settle."""
    from maity_hub.routes.requests import close_request

    request_id = open_request_id(conn, placement.id)
    if request_id is None:
        return False
    close_request(conn, request_id, "withdrawn", actor, reason=reason)
    if placement.pending_change is not None:
        _write(conn, placement.id, None, pending_change=None)
    return True


def answer_open_request(conn: Connection, placement: Any, actor: Actor, by: str) -> None:
    """A human with the right acted on a proposed creation: their action is their go."""
    from maity_hub.routes.requests import close_request

    request_id = open_request_id(conn, placement.id)
    if request_id is not None:
        close_request(conn, request_id, "go", actor, by=by)


def settle(
    conn: Connection, request: Any, outcome: str, actor: Actor | None, by: str | None
) -> None:
    """A consent request that carries a placement was answered (`go`; any other answer
    counts as `no`) or withdrawn: settle the placement in the same transaction (§15.6)."""
    if request.placement_id is None:
        return
    placement = row(conn, request.placement_id)
    if placement.active is None:
        return
    if outcome == "go":
        _still_allowed(conn, placement)
    if placement.pending_change is not None:  # a proposed change of the spec
        change = dict(placement.pending_change)
        cleared = _write(conn, placement.id, by, pending_change=None)
        if outcome == "go":
            change_spec(conn, cleared, change, actor, by)
        else:
            announce(conn, placement.id, "placement_updated", actor)
        return
    if placement.approval_status != "pending":
        return
    if outcome == "go":
        approve(conn, placement, actor, by)
    elif outcome == "withdrawn":
        close_now(conn, placement, "withdrawn", actor, by)
    else:
        _write(conn, placement.id, by, approval_status="refused")
        close_now(conn, row(conn, placement.id), "refused", actor, by)


def require_live(conn: Connection, runner_id: str) -> None:
    """A start needs a runner with a live credential (§15.5)."""
    if live_credential_id(conn, runner_id) is None:
        raise Refusal(409, "runner_revoked", "the runner has no live credential")


def require_open(project: Any) -> None:
    """`desired: running` in an accepted or archived project is `project_closed` (§15.5)."""
    require_project_open(project.state)


def require_allowed(conn: Connection, placement: Any, project: Any) -> None:
    """The agent's owner still allows the placement's project for its membership (§6.3)."""
    if not allowed_projects.admits_membership(conn, placement.membership_id, project):
        raise allowed_projects.not_allowed()


def _still_allowed(conn: Connection, placement: Any) -> None:
    """A `go` approves what the rules allow now, not what they allowed when it was
    proposed: the runner still has a live credential and offers the spec, and the project
    is still open. Otherwise the answer is refused and the request stays open."""
    require_live(conn, placement.runner_id)
    project = conn.execute(select(t.project).where(t.project.c.id == placement.project_id)).one()
    require_open(project)
    require_allowed(conn, placement, project)  # nobody gives a go for what cannot start (§6.3)
    spec = {**view_spec(placement), **(placement.pending_change or {})}
    runner = _runner(conn, placement.runner_id)
    check_offered(runner, spec)
    check_repository(runner, project.repository_url)


def consent_summary(fields: dict[str, Any]) -> str:
    """One `field: value` line per field, readable where the structured view is missing."""
    return "\n".join(f"{name}: {_one_line(value)}" for name, value in fields.items())


def _one_line(value: Any) -> str:
    """A value as one line: a reason cannot add lines that read as fields."""
    return "-" if value is None else " ".join(str(value).split()) or "-"


# --- reports (§15.7, §15.8) ------------------------------------------------------------------


def clamp_since(since: datetime, previous: dict[str, Any] | None, now: datetime) -> datetime:
    floor = None
    if previous is not None and previous.get("reported_at"):
        floor = clock.parse_rfc3339(previous["reported_at"])
    if floor is not None and since < floor:
        return floor
    return min(since, now)


def runner_quota(runner_id: str, quota: dict[str, Any]) -> dict[str, Any]:
    """A `capacity` report's `quota` as the quota details of §6.31: the runner's own limit,
    which only its owner lifts, in its configuration (`raise.path` null, `field` its key)."""
    target = quota["scope"] == "target"
    scope: dict[str, Any] = {"scope": quota["scope"], "runner": runner_id}
    if target:
        scope["target"] = quota["target"]
    return {
        "name": "max_agents",
        "limit": quota["max"],
        "count": quota["count"],
        "max": quota["max"],
        **scope,
        "source": "runner",
        "raise": {
            "right": "runner_owner",
            "path": None,
            "field": "backend.ssh.hosts[].max_agents" if target else "limits.max_agents",
        },
    }


def _timestamp(value: Any) -> bool:
    """A timestamp in the wire form of §1.1: RFC 3339 in UTC, `Z`, second precision. The form
    is checked before the parse, which alone also takes an epoch, an offset or no zone."""
    if not isinstance(value, str) or not WIRE_TIMESTAMP.fullmatch(value):
        return False
    try:
        TIMESTAMP.validate_python(value)
    except ValidationError:
        return False
    return True


def _exit_code(value: Any) -> bool:
    return value is None or (
        isinstance(value, int) and not isinstance(value, bool) and -(2**31) <= value < 2**31
    )


def check_finding(finding: Any) -> dict[str, str]:
    """A report's `finding` against §15.7: the lists and the forms only, not whether the
    signals fit the cause. Returns `details.fields` (dotted paths), empty when it holds. A key
    the contract does not name is refused as any unknown field of a body is
    (`extra_forbidden`)."""
    if finding is None:
        return {}
    if not isinstance(finding, dict):
        return {"finding": "invalid"}
    errors: dict[str, str] = {}
    for key in finding:
        if key not in ("cause", "seen_at", "signals", "log"):
            errors[f"finding.{key}"] = "extra_forbidden"
    if "cause" not in finding:
        errors["finding.cause"] = "required"
    elif finding["cause"] not in FINDING_CAUSES:
        errors["finding.cause"] = "unknown"
    if "seen_at" not in finding:
        errors["finding.seen_at"] = "required"
    elif not _timestamp(finding["seen_at"]):
        errors["finding.seen_at"] = "invalid"
    if "signals" not in finding:
        errors["finding.signals"] = "required"
    else:
        errors.update(_check_signals(finding["signals"]))
    if "log" in finding:
        errors.update(_check_log(finding["log"]))
    return errors


def _check_signals(signals: Any) -> dict[str, str]:
    if not isinstance(signals, dict):
        return {"finding.signals": "invalid"}
    errors: dict[str, str] = {}
    for key in signals:
        if key not in SIGNAL_KEYS:
            errors[f"finding.signals.{key}"] = "extra_forbidden"
    for key in SIGNAL_KEYS:
        path = f"finding.signals.{key}"
        if key not in signals:
            errors[path] = "required"
            continue
        value = signals[key]
        if key in SIGNAL_VALUES:
            if value not in SIGNAL_VALUES[key]:
                errors[path] = "unknown"
        elif key == "exit_code":
            if not _exit_code(value):
                errors[path] = "invalid"
        elif key == "pickup_code":
            if value is not None and not (
                isinstance(value, str) and JOIN_DETAIL_CODE.fullmatch(value)
            ):
                errors[path] = "format"
        elif not isinstance(value, list):  # pane_match
            errors[path] = "invalid"
        elif len(value) > PANE_MATCH_MAX:
            errors[path] = "too_many"
        elif any(code not in PANE_CODES for code in value):
            errors[path] = "unknown"
        elif len(set(value)) != len(value):
            errors[path] = "duplicate"
    return errors


PRINTABLE = re.compile(r"[\x20-\x7e]+")


def _check_log(log: Any) -> dict[str, str]:
    """`finding.log` (§15.7): at most 200 entries of `{at, line}`, each line 1 to 1024 bytes
    of printable ASCII, 24 KiB together."""
    if not isinstance(log, list):
        return {"finding.log": "invalid"}
    if len(log) > LOG_LINES_MAX:
        return {"finding.log": "too_many"}
    errors: dict[str, str] = {}
    total = 0
    for index, entry in enumerate(log):
        path = f"finding.log.{index}"
        if not isinstance(entry, dict):
            errors[path] = "invalid"
            continue
        for key in entry:
            if key not in ("at", "line"):
                errors[f"{path}.{key}"] = "extra_forbidden"
        if "at" not in entry:
            errors[f"{path}.at"] = "required"
        elif not _timestamp(entry["at"]):
            errors[f"{path}.at"] = "invalid"
        line = entry.get("line")
        if "line" not in entry:
            errors[f"{path}.line"] = "required"
        elif not isinstance(line, str):
            errors[f"{path}.line"] = "invalid"
        elif line == "":
            errors[f"{path}.line"] = "empty"
        elif not PRINTABLE.fullmatch(line):
            errors[f"{path}.line"] = "format"
        elif len(line) > LOG_LINE_BYTES:  # printable ASCII: one byte a character
            errors[f"{path}.line"] = "too_long"
        else:
            total += len(line)
    if total > LOG_TOTAL_BYTES:
        errors["finding.log"] = "too_large"
    return errors


def stored_finding(finding: dict[str, Any] | None, now: datetime) -> dict[str, Any] | None:
    """A validated finding (`routes.runner.check_finding`) as `reported` keeps it: as sent,
    its times in the hub's form, a `seen_at` after hub time set to hub time (§15.7)."""
    if finding is None:
        return None
    signals = finding["signals"]
    stored: dict[str, Any] = {
        "cause": finding["cause"],
        "seen_at": clock.rfc3339(min(_parsed(finding["seen_at"]), now)),
        "signals": {
            "process": signals["process"],
            "exit_code": signals["exit_code"],
            "below": signals["below"],
            "pane_match": list(signals["pane_match"]),
            "login": signals["login"],
            "pickup_code": signals["pickup_code"],
        },
    }
    if "log" in finding:
        stored["log"] = [
            {"at": clock.rfc3339(_parsed(entry["at"])), "line": entry["line"]}
            for entry in finding["log"]
        ]
    return stored


def _parsed(value: str) -> datetime:
    parsed: datetime = TIMESTAMP.validate_python(value)
    return parsed


def report(conn: Connection, placement: Any, body: dict[str, Any], actor: Actor) -> Any:
    """A status report, as a compare-and-set on `seq`. Returns the placement after it."""
    if placement.active is None or body["seq"] <= placement.reported_seq:
        return placement
    if body["observed_generation"] > placement.generation:
        raise Refusal(
            409,
            "stale_generation",
            "the report names a generation the hub never issued",
            {"generation": placement.generation},
        )
    now = clock.now()
    current = body["observed_generation"] == placement.generation
    fields = {
        "state": body["state"],
        "reason": body.get("reason"),
        "detail": body.get("detail"),
        "exit_code": body.get("exit_code"),
        "observed_generation": body["observed_generation"],
        "restarts": body["restarts"],
        "retry_at": clock.rfc3339_or_none(body.get("retry_at")),
        "crash_count": body.get("crash_count"),
        "crash_window_seconds": body.get("crash_window_seconds"),
        "deadline_at": clock.rfc3339_or_none(body.get("deadline_at")),
        "since": clock.rfc3339(clamp_since(body["since"], placement.reported, now)),
        # The runner's own `since`, unclamped: kept only to tell a state entered again from the
        # same one reported again (`_activity_only`), never served (`shown_report`).
        SINCE_REPORTED: clock.rfc3339(body["since"]),
        "target": body["target"],
        # What the runner found (§15.7), stored as sent; `null` when the report has none.
        "finding": stored_finding(body.get("finding"), now),
        "reported_at": clock.rfc3339(now),
    }
    if body.get("sessions") is not None:
        fields["sessions"] = body["sessions"]
    if body.get("quota") is not None:
        fields["quota"] = runner_quota(placement.runner_id, body["quota"])
    if body.get("last_activity_at") is not None:
        # Clamped like `since` (§15.7).
        clamped = clamp_since(body["last_activity_at"], placement.reported, now)
        fields["last_activity_at"] = clock.rfc3339(clamped)
    if body.get("run") is not None:
        # Stored as reported; the hub opens no run yet (`open_run` comes with §15.15).
        fields["run"] = body["run"]
    # A `nudge` outcome names the placement's current nudge or is ignored (§15.7); the hub
    # has issued no nudge yet, so every one is ignored.
    activity_only = current and _activity_only(placement, fields, body)
    if activity_only:
        # The state was not entered again: keep its `since`, which the clamp would move.
        fields["since"] = placement.reported["since"]
    values: dict[str, Any] = {"reported_seq": body["seq"]}
    if current:
        values["reported"] = fields
        values["session_hint"] = body.get("session_hint")
    conn.execute(update(t.placement).where(t.placement.c.id == placement.id).values(**values))
    if activity_only:
        # It moves `reported` and writes no event, so a busy agent does not fill the
        # history (§15.14, "Activity"). Only the unsandboxed episode is reconciled: a
        # placement that ran without its sandbox before the episode was kept (the upgrade
        # leaves it null) opens it here, or a busy agent would never tell its owner (§15.7).
        unsandboxed_reported(conn, row(conn, placement.id), fields)
        return row(conn, placement.id)
    events.emit(
        conn,
        placement.project_id,
        "placement_reported",
        _audience(conn, placement, runner=False),
        {
            "placement_id": placement.id,
            **{
                k: fields[k]
                for k in (
                    "state",
                    "reason",
                    "detail",
                    "exit_code",
                    "observed_generation",
                    "restarts",
                    "retry_at",
                )
            },
            # Never with its `log` (§15.7, §15.10): the event goes to every reader of events.
            "finding": without_log(fields["finding"]),
        },
        actor=actor,
        subject=("placement", placement.id),
    )
    if current and restarted(conn, placement.id, "runner", runner_starts(placement, fields)):
        # The hub's own event, not the runner's: a runner never reads what it caused
        # (`events.runner_reads`), and it is the runner that must read the flag.
        announce(conn, placement.id, "placement_updated", None)
    if current:
        # A rate limit is the agent's limit (§6.12, §15.7); the next other report ends it.
        availability.runner_reported(conn, placement, body["state"], body.get("retry_at"), actor)
    after = row(conn, placement.id)
    if current:
        outage_reported(conn, after, fields)
        unsandboxed_reported(conn, row(conn, after.id), fields)
        after = row(conn, after.id)
    if current and after.closing is not None and terminal(fields):
        return close_now(conn, after, after.closing, actor, None)
    return after


_NOT_COMPARED = ("last_activity_at", "since", SINCE_REPORTED, "reported_at")


def _activity_only(placement: Any, fields: dict[str, Any], body: dict[str, Any]) -> bool:
    """Whether a current `running` report changes nothing but `last_activity_at` (§15.14).
    Only `running`: any other state repeated goes the whole way, outage and close included.
    `since` is compared as the runner sent it, never as the hub clamped it, in either
    direction: the same value is no new entry, another one is the state entered again. A
    report stored before the runner's own value was kept compares with its `since`.
    `reported_at` is the hub's own time."""
    stored = placement.reported
    if stored is None or fields["state"] != "running":
        return False
    if body.get("session_hint") != placement.session_hint:
        return False
    if fields.get("last_activity_at") == stored.get("last_activity_at"):
        return False
    if fields[SINCE_REPORTED] != stored.get(SINCE_REPORTED, stored["since"]):
        return False
    keys = (set(fields) | set(stored)) - set(_NOT_COMPARED)
    return all(fields.get(k) == stored.get(k) for k in keys)


# --- outages (§15.7) -------------------------------------------------------------------------


def stops_the_agent(report: dict[str, Any]) -> bool:
    """`failed` with any reason, or `exited` with `quota`: the runner will not start the
    agent again by itself. `rate_limited` restarts at `retry_at` and opens nothing."""
    return report["state"] == "failed" or (
        report["state"] == "exited" and report.get("reason") == "quota"
    )


def outage_reported(conn: Connection, placement: Any, report: dict[str, Any]) -> None:
    """A current report opens an outage, or ends one (§15.7). The same outage reported
    again files nothing; a report the stop asked for is no outage."""
    if report["state"] == "running":
        end_outage(conn, placement, "the agent runs again")
    elif placement.desired == "stopped" and terminal(report):
        end_outage(conn, placement, "the agent was stopped")
    elif (
        stops_the_agent(report)
        and placement.desired == "running"
        and placement.outage_since is None
        and placement.membership_id is not None  # a profile still to be made has no owner
    ):
        _open_outage(conn, placement, report)


def _agent_and_runner_name(conn: Connection, placement: Any) -> tuple[Any, str | None]:
    """The placement's agent profile (`id`, `handle`), its membership's or the one it admits
    (`agent_of`), and its runner's name, for a notice."""
    profile = t.agent_profile.c
    agent = conn.execute(
        select(profile.id, profile.handle).where(profile.id == agent_of(conn, placement))
    ).one()
    runner_name: str | None = conn.execute(
        select(t.runner.c.name).where(t.runner.c.id == placement.runner_id)
    ).scalar()
    return agent, runner_name


def _open_outage(conn: Connection, placement: Any, report: dict[str, Any]) -> None:
    from maity_hub.routes.requests import file_hub_notice

    agent, runner_name = _agent_and_runner_name(conn, placement)
    reason = _one_line(report.get("reason"))
    why = reason if report.get("detail") is None else f"{reason}, {_one_line(report['detail'])}"
    runner_log = ""
    if (
        reason == "workspace_in_use"
        and report.get("detail") == "not_a_plain_clone"
        and (report.get("finding") or {}).get("log")
    ):
        runner_log = " See the Runner log in Managed agents for the clone check's reason."
    request_id = file_hub_notice(
        conn,
        placement.project_id,
        placement.membership_id,
        agent.id,
        f"{agent.handle} on {runner_name or placement.id} stopped: {reason}",
        f"Placement {placement.id} on runner {runner_name or '-'} reported {report['state']}"
        f" ({why}) at {report['reported_at']} (UTC); restarts {report['restarts']}.{runner_log}",
    )
    conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement.id)
        .values(outage_since=clock.now(), outage_request_id=request_id)
    )


def end_outage(conn: Connection, placement: Any, reason: str) -> None:
    """End the placement's open outage and withdraw its notice when still open; the next
    failing report opens a new one."""
    if placement.outage_since is None:
        return
    from maity_hub.routes.requests import withdraw_hub_notice

    withdraw_hub_notice(conn, placement.outage_request_id, reason)
    conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement.id)
        .values(outage_since=None, outage_request_id=None)
    )


# --- running without the sandbox (§15.7) -----------------------------------------------------

# The harness the runner reports no sandbox state for, since it has none (§15.13): the hub
# counts its every `running` report as one without a sandbox the runner confirmed.
NO_SANDBOX_HARNESSES = ("opencode",)


def runs_unsandboxed(placement: Any, report: dict[str, Any]) -> bool:
    """A current `running` report without a sandbox the runner confirmed (§15.7): the
    runner says so (`sandbox_unavailable`), or the harness has none to confirm."""
    return report["state"] == "running" and (
        report.get("detail") == "sandbox_unavailable" or placement.harness in NO_SANDBOX_HARNESSES
    )


def unsandboxed_reported(conn: Connection, placement: Any, report: dict[str, Any]) -> None:
    """A current report opens an unsandboxed episode, or ends one (§15.7). The episode spans
    generations, so a restart still without the sandbox files nothing again; a report that is
    not `running` neither opens nor ends it, except the terminal one a stop asked for."""
    if runs_unsandboxed(placement, report):
        # Only while it should run, as for an outage: a report still in flight after a stop,
        # a delete or an archive ended the episode must not open a second one (review A of
        # #2852). An episode already open when the stop came stays open until it is carried out.
        if placement.unsandboxed_since is None and placement.desired == "running":
            _open_unsandboxed(conn, placement, report)
    elif report["state"] == "running":
        end_unsandboxed(conn, placement, "the agent runs with its sandbox again")
    elif placement.desired == "stopped" and terminal(report):
        end_unsandboxed(conn, placement, "the agent was stopped")


def _open_unsandboxed(conn: Connection, placement: Any, report: dict[str, Any]) -> None:
    """The owner's inbox notice and the security record (§18.1), once per episode. A profile
    still to be made has no owner to tell: the episode opens all the same, so its end stays
    one rule, and nothing is filed or written."""
    request_id = None
    agent_id = agent_of(conn, placement)
    if agent_id is not None:
        from maity_hub.notifications import security_events
        from maity_hub.routes.requests import file_hub_notice

        agent, runner_name = _agent_and_runner_name(conn, placement)
        where = runner_name or placement.id
        if report.get("detail") == "sandbox_unavailable":
            how = "without the harness's sandbox"
        else:
            how = f"with {placement.harness}, which has no sandbox the runner confirms,"
        request_id = file_hub_notice(
            conn,
            placement.project_id,
            placement.membership_id,
            agent.id,
            f"{agent.handle} on {where} runs without its sandbox",
            f"Placement {placement.id} on runner {runner_name or '-'} reported running {how}"
            f" at {report['reported_at']} (UTC).",
        )
        security_events.sandbox_unavailable(
            conn, placement, profile_owner(conn, placement), agent_id
        )
    conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement.id)
        .values(unsandboxed_since=clock.now(), unsandboxed_request_id=request_id)
    )


def end_unsandboxed(conn: Connection, placement: Any, reason: str) -> None:
    """End the placement's open unsandboxed episode and withdraw its notice when still open;
    the security record stays. The next report without the sandbox opens a new one."""
    if placement.unsandboxed_since is None:
        return
    from maity_hub.routes.requests import withdraw_hub_notice

    withdraw_hub_notice(conn, placement.unsandboxed_request_id, reason)
    conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement.id)
        .values(unsandboxed_since=None, unsandboxed_request_id=None)
    )


# --- flapping (§15.14) -----------------------------------------------------------------------

FLAPPING_RESTARTS = 6  # restarts of one placement within FLAPPING_WINDOW set the flag
FLAPPING_WINDOW = timedelta(hours=1)
# The stored report states that carry an exit reason: a single step over one counts with it.
EXIT_STATES = ("exited", "rate_limited")
NOT_COUNTED = "network"  # an outage of the provider says nothing about the agent


def runner_starts(placement: Any, fields: dict[str, Any]) -> list[str | None]:
    """The starts after an exit a current report makes known, each with the reason of the
    exit it followed: the step in `restarts` over the stored report of the same generation
    (from 0 in a new one). Only a single step after a stored exit has a known reason; the
    starts of reports the runner coalesced count without one, at most FLAPPING_RESTARTS of
    them, which is all a flag needs."""
    stored = placement.reported
    same = stored is not None and stored.get("observed_generation") == fields["observed_generation"]
    steps = fields["restarts"] - (stored["restarts"] if same else 0)
    if steps <= 0:
        return []
    if steps == 1 and same and stored["state"] in EXIT_STATES:
        return [stored.get("reason")]
    return [None] * min(steps, FLAPPING_RESTARTS)


def restarted(conn: Connection, placement_id: str, source: str, reasons: list[str | None]) -> bool:
    """Record restarts of the placement and set `flapping_since` once FLAPPING_RESTARTS of
    them counted within FLAPPING_WINDOW. Rows older than the window go. True when this set
    the flag, so the caller tells the runner."""
    if not reasons:
        return False
    now = clock.now()
    r = t.placement_restart.c
    conn.execute(
        delete(t.placement_restart).where(
            r.placement_id == placement_id, r.at <= now - FLAPPING_WINDOW
        )
    )
    conn.execute(
        insert(t.placement_restart),
        [
            {"placement_id": placement_id, "at": now, "source": source, "reason": why}
            for why in reasons
        ],
    )
    counted = conn.execute(
        select(func.count())
        .select_from(t.placement_restart)
        .where(
            r.placement_id == placement_id,
            or_(r.reason.is_(None), r.reason != NOT_COUNTED),
        )
    ).scalar_one()
    if counted < FLAPPING_RESTARTS:
        return False
    flagged = conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement_id, t.placement.c.flapping_since.is_(None))
        .values(flapping_since=now)
    ).rowcount
    if flagged:
        _flagged(conn, row(conn, placement_id))
    return bool(flagged)


def _flagged(conn: Connection, placement: Any) -> None:
    """The flag was set: `placement_flapping` to the runner, the agent and the profile's
    owner, and the owner's personal request to look at why (§15.14)."""
    r = t.placement_restart.c
    last = conn.execute(
        select(r.source, r.reason)
        .where(r.placement_id == placement.id, or_(r.reason.is_(None), r.reason != NOT_COUNTED))
        .order_by(r.n.desc())
        .limit(FLAPPING_RESTARTS)
    ).all()
    reasons = [x.reason or ("restart" if x.source == "restart" else None) for x in reversed(last)]
    agent_id = _principal(conn, placement.membership_id)
    the_agent = [f"member:{agent_id}"] if agent_id else []
    owner = f"member:{profile_owner(conn, placement)}"
    events.emit(
        conn,
        placement.project_id,
        "placement_flapping",
        list(dict.fromkeys([runner_audience(placement.runner_id), *the_agent, owner])),
        {
            "placement_id": placement.id,
            "flapping_since": clock.rfc3339_or_none(placement.flapping_since),
            "reasons": reasons,
        },
        subject=("placement", placement.id),
    )
    # A late start after a stop, or while closing, asks no one, as an outage does (§15.7). A
    # profile admitted before its first membership has an owner to ask; one still to be made
    # has no profile the request could name.
    if placement.desired != "running" or agent_of(conn, placement) is None:
        return
    from maity_hub.routes.requests import file_hub_notice

    agent, runner_name = _agent_and_runner_name(conn, placement)
    why = ", ".join(_one_line(reason or "unknown") for reason in reasons)
    request_id = file_hub_notice(
        conn,
        placement.project_id,
        placement.membership_id,
        agent.id,
        f"{agent.handle} on {runner_name or placement.id} keeps restarting",
        f"Placement {placement.id} on runner {runner_name or '-'} restarted"
        f" {FLAPPING_RESTARTS} times within an hour; last reasons: {why}.",
    )
    conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement.id)
        .values(flapping_request_id=request_id)
    )


def withdraw_flapping_request(conn: Connection, placement_id: str, reason: str) -> None:
    """Withdraw the owner's request for the flag while it is open: on a clearing, a stop
    or a close, as for an outage (§15.7); a stop keeps the flag itself."""
    request_id = conn.execute(
        select(t.placement.c.flapping_request_id).where(t.placement.c.id == placement_id)
    ).scalar()
    if request_id is None:
        return
    from maity_hub.routes.requests import withdraw_hub_notice

    withdraw_hub_notice(conn, request_id, reason)
    conn.execute(
        update(t.placement).where(t.placement.c.id == placement_id).values(flapping_request_id=None)
    )


def refuse_flapping(conn: Connection, placement: Any, actor: Actor | None) -> None:
    """An agent's restart or change of spec, a proposed one too, while the placement is
    flapping: refused unless the agent's trust is `admin` or `owner` (§15.14). The caller
    never asks this for a human, whose own action is never refused."""
    if placement.flapping_since is None or clears_flapping(conn, placement, actor):
        return
    raise Refusal(
        409,
        "placement_flapping",
        "the placement keeps restarting: a human or an agent with trust admin or owner looks"
        " first",
        {"flapping_since": clock.rfc3339_or_none(placement.flapping_since)},
    )


def clears_flapping(conn: Connection, placement: Any, actor: Actor | None) -> bool:
    """Whether the action clears flapping (§15.14): a human's, or an agent's with trust
    `admin` or `owner` in the placement's project. Any other agent's does not, nor one
    bridged for a served member, nor a membership inactive or of another project."""
    if actor is None or actor.bridge is not None:
        return False
    if actor.human_id is not None:
        return True  # a human who is no member of the project
    if actor.membership_id is None:
        return False
    member = conn.execute(
        select(t.membership.c.human_id, t.membership.c.trust).where(
            t.membership.c.id == actor.membership_id,
            t.membership.c.project_id == placement.project_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    return member is not None and (
        member.human_id is not None or member.trust in ("owner", "admin")
    )


def _clear_flapping(conn: Connection, placement_id: str) -> None:
    """The flag goes, and with it every restart recorded: the next window starts afresh."""
    withdraw_flapping_request(conn, placement_id, "someone with the right restarted or changed it")
    conn.execute(
        update(t.placement).where(t.placement.c.id == placement_id).values(flapping_since=None)
    )
    conn.execute(
        delete(t.placement_restart).where(t.placement_restart.c.placement_id == placement_id)
    )


def recently_closed() -> datetime:
    return clock.now() - timedelta(days=CLOSED_LIST_DAYS)


# --- the workspace after a stop (§15.5, §15.6, §15.8) ---------------------------------------


def request_removal(conn: Connection, placement: Any, actor: Actor | None, by: str) -> Any:
    """A person asks the runner to remove a held clone, unsaved work included (§15.6). A
    new request replaces an earlier one: it stays asked until a report names it."""
    if not held(placement):
        raise Refusal(
            409,
            "conflict",
            "the runner holds no clone of a stopped or closed placement here",
            {"reason": "workspace_not_held"},
        )
    changed = _write(conn, placement.id, by, remove_requested_at=clock.now())
    announce(conn, placement.id, "placement_updated", actor)
    return changed


def workspace_report(conn: Connection, placement: Any, body: dict[str, Any], actor: Actor) -> Any:
    """The runner's report on a placement's clone (§15.8); returns the placement after it.
    `epoch` names the clone: an earlier one changes nothing, a later one was never issued."""
    if body["epoch"] < placement.workspace_epoch:
        return placement  # a late retry about a clone already removed
    if body["epoch"] > placement.workspace_epoch:
        raise invalid({"epoch": "ahead"}, "the report names a clone the hub never issued")
    now = clock.now()
    if body["state"] == "removed":
        return _removed(conn, placement, body["epoch"], now, actor)
    if placement.active is True and placement.desired != "stopped":
        raise Refusal(409, "conflict", "the placement runs: its clone is in use")
    requested = placement.remove_requested_at
    named = body.get("remove_requested_at")
    if requested is not None and named is not None and clock.rfc3339(named) == ts(requested):
        requested = None  # the report decided on this request
    kept = body["state"] == "kept"
    conn.execute(
        update(t.placement)
        .where(t.placement.c.id == placement.id)
        .values(
            workspace_state=body["state"],
            workspace_reason=body.get("reason") if kept else None,
            workspace_unsaved=(
                (body.get("unsaved") or 0) if body.get("reason") == "unsaved_work" else 0
            ),
            workspace_size_bytes=body.get("size_bytes"),
            workspace_removes_at=body.get("removes_at") if body["state"] == "retained" else None,
            workspace_outcome_epoch=body["epoch"],
            workspace_reported_at=now,
            remove_requested_at=requested,
        )
    )
    announce(conn, placement.id, "placement_updated", actor)
    return row(conn, placement.id)


def _removed(conn: Connection, placement: Any, epoch: int, now: datetime, actor: Actor) -> Any:
    """`removed` is a fact about the disk, taken in any state and final for its clone: the
    credential whose file was in it is revoked, unless another running placement names it;
    an active placement rejoins at its next start, in a new clone of the next epoch, and so
    does every other active placement that names the revoked credential (a stopped
    successor that took it over would otherwise start on a dead credential). After a
    revocation only the profile's owner may undo, a running placement is also stopped: its
    rejoin waits for a start that `routes/placements._check_rejoin` lets through (§15.5).
    The others never run here (`_named_elsewhere`)."""
    waits = owner_only_revocation(conn, placement)
    values: dict[str, Any] = {
        **OUTCOME_CLEARED,
        "workspace_state": "removed",
        "workspace_unsaved": 0,
        "workspace_outcome_epoch": epoch,
        "workspace_reported_at": now,
        "workspace_epoch": epoch + 1,
    }
    if placement.active is True:
        values["rejoin"] = True
    conn.execute(update(t.placement).where(t.placement.c.id == placement.id).values(**values))
    if placement.credential_id is not None and not _named_elsewhere(conn, placement):
        _revoke_removed(conn, placement, actor)
        for other in _rejoin_the_others(conn, placement):  # none of them runs
            announce(conn, other, "placement_updated", actor)
    current = row(conn, placement.id)
    if waits and current.active is True and current.desired == "running":
        # The stop says it (`placement_updated`); the agent cannot read a stop any more.
        return set_desired(conn, current, "stopped", actor, None, tell_agent=False)
    announce(conn, placement.id, "placement_updated", actor)
    return current


def revocation_of(conn: Connection, placement: Any) -> Any:
    """The revocation of the credential the placement names (`revoked_at`, `revoked_by`,
    `revoked_reason`); None where it names no credential or one that is not revoked. The one
    read behind the removal's stop (`owner_only_revocation`) and the check of every start
    (`routes/placements._check_rejoin`), so both decide on the same row."""
    if placement.credential_id is None:
        return None
    revoked = conn.execute(
        select(
            t.credential.c.revoked_at, t.credential.c.revoked_by, t.credential.c.revoked_reason
        ).where(t.credential.c.id == placement.credential_id)
    ).first()
    if revoked is None or revoked.revoked_at is None:
        return None
    return revoked


def owner_only_revocation(conn: Connection, placement: Any) -> bool:
    """The credential the placement names is revoked, and only the agent profile's owner
    may undo that revocation (`undone_by_anyone`)."""
    revoked = revocation_of(conn, placement)
    if revoked is None:
        return False
    runner = conn.execute(
        select(t.runner.c.owner_id).where(t.runner.c.id == placement.runner_id)
    ).first()
    return not undone_by_anyone(revoked, runner)


def undone_by_anyone(revoked: Any, runner: Any) -> bool:
    """Whether a revoked credential may be replaced by a rejoin of someone other than the
    agent's owner (§15.6): only where no person chose to end that agent. The runner removed
    the clone (`workspace_removed`, revoked by the hub itself), or the runner's owner revoked
    the runner and its agents' credentials with it (`runner_revoked`, by that owner). A
    revocation by a person through the member routes, a leak's or a suspension's is the
    owner's to undo alone. The reason alone decides nothing: a person revoking writes it
    freely (`auth.revocation.revoke`), so who revoked is checked with it."""
    from maity_hub import runner_revoke  # it imports this module

    if revoked.revoked_reason == "workspace_removed":
        return revoked.revoked_by is None
    if revoked.revoked_reason == runner_revoke.REASON:
        return runner is not None and revoked.revoked_by == runner.owner_id
    return False


def _rejoin_the_others(conn: Connection, placement: Any) -> list[str]:
    """Every other active placement naming the revoked credential joins anew at its next
    start; none of them runs (`_named_elsewhere`), so each is stopped. Their own clones and
    epochs are untouched: only the credential is gone."""
    p = t.placement.c
    ids = list(
        conn.execute(
            select(p.id).where(
                p.credential_id == placement.credential_id,
                p.id != placement.id,
                p.active.is_(True),
                p.rejoin.is_(False),
            )
        ).scalars()
    )
    if ids:
        conn.execute(update(t.placement).where(p.id.in_(ids)).values(rejoin=True))
    return ids


def _named_elsewhere(conn: Connection, placement: Any) -> bool:
    """Another running placement names the credential: its clone still holds the file.

    One active placement per credential (`uq_placement_credential_id_active`, one placement
    per instance) means it cannot find a match while the reported placement is itself
    active; it stays as a defensive check there. It does find one for a closed placement
    whose successor took the credential over and runs on it."""
    p = t.placement.c
    found = conn.execute(
        select(p.id).where(
            p.credential_id == placement.credential_id,
            p.id != placement.id,
            p.active.is_(True),
            p.desired == "running",
        )
    ).first()
    return found is not None


def _revoke_removed(conn: Connection, placement: Any, actor: Actor) -> None:
    """`revoked_reason: workspace_removed` (§10), told like any revocation (§15.10). The
    placement is not stopped by it: a start that came in meanwhile joins anew (`rejoin`)."""
    from maity_hub.auth.revocation import revoke_and_tell

    def told() -> list[tuple[str, str, Actor | None]]:
        # In the project of the instance's attachment to the placement's membership (§6.17).
        a = t.instance_attachment
        member = conn.execute(
            select(t.membership.c.project_id, t.membership.c.agent_id)
            .join(a, a.c.membership_id == t.membership.c.id)
            .where(
                a.c.credential_id == placement.credential_id,
                a.c.membership_id == placement.membership_id,
            )
        ).one()
        return [(member.project_id, member.agent_id, actor)]

    revoke_and_tell(
        conn, placement.credential_id, "workspace_removed", None, told, stops_placements=False
    )


def set_retention(
    conn: Connection, placement: Any, retention: str, actor: Actor | None, by: str | None
) -> Any:
    """`workspace_retention`: no new generation, nothing restarts; the runner moves the
    deadline of a running clock from the same start (§15.5)."""
    if placement.workspace_retention == retention:
        return placement
    changed = _write(conn, placement.id, by, workspace_retention=retention)
    announce(conn, placement.id, "placement_updated", actor)
    return changed
