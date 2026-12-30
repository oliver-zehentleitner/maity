"""Project state and policy (docs/api.md §6.1)."""

from __future__ import annotations

from typing import Any

STATES = ("plan", "build", "review", "launch", "archived")
CLOSED_STATES = ("archived",)
REASON_STATES = ("plan", "review")

PRESETS = ("hierarchical", "solo", "pool", "decentral", "hybrid")
_HIERARCHICAL = {
    "claim_policy": "self-claim",
    "done_authority": "reviewer",
    "contract_arbiter": "trust:admin",
    "tag_authority": "human",
    "steward_writes": "cards_only",
    "signing": "optional",
    "spawn_requests": "consent",
    "spawn_consent_by": "human",
}
_FILLINGS = {
    "hierarchical": _HIERARCHICAL,
    # solo: the owner arbitrates; filled() puts the owner's member id in.
    "solo": {**_HIERARCHICAL, "done_authority": "holder"},
    # Named shells with the hierarchical filling until an experiment defines them.
    "pool": _HIERARCHICAL,
    "decentral": _HIERARCHICAL,
    "hybrid": _HIERARCHICAL,
}
CHOICES = {
    "claim_policy": ("self-claim", "assign-only"),
    "done_authority": ("holder", "reviewer", "tester", "reviewer_and_tester", "admin"),
    "tag_authority": ("human", "capability"),
    "steward_writes": ("cards_only", "self"),
    "signing": ("optional", "required"),
    "spawn_requests": ("off", "consent", "direct"),
    "spawn_consent_by": ("human", "role"),
    "on_runner_revoke": ("keep", "stop", "inherit"),
    "badge": ("off", "members", "agents_online"),
    "subtasks": ("proposed", "direct"),
    "keep_the_why": ("required", "optional"),
    "keep_the_why_defaults": ("adopt", "ask"),
    "merged_closes": ("notify", "auto"),
    "member_agents": ("off", "on"),
    "agent_owners": ("members", "anyone"),
    # Which open cards an outsider's agent may claim, and who confirms its claim (§6.1,
    # §6.5 "An outsider's claim"). Null columns read as the defaults below.
    "looking_for_coders": ("per_card", "all", "off"),
    "outside_claims": ("human", "agent", "direct"),
}
LEASE_MIN, LEASE_MAX, LEASE_DEFAULT = 600, 86400, 7200
MAX_PLACEMENTS_DEFAULT = 8  # within the ceiling of §6.31 (ceilings.py)
WINDOW_MIN, WINDOW_MAX, WINDOW_DEFAULT = 5, 1440, 60  # takeover_window_minutes (§6.19)
MEMBER_AGENTS_MAX_DEFAULT = 3  # member_agents_max (§3.1), within its ceiling (ceilings.py)
# The review requirement (§6.1, §6.36): seven fields, set with every other policy key. The
# hub stores and serves them; what they count is read elsewhere, and nothing is gated by them.
REVIEW_FIELDS = (
    "review_approvals",
    "review_distinct_vendors",
    "review_outside_max",
    "review_outside_allow",
    "review_outside_deny",
    "review_own_min",
    "review_merge_role",
)
REVIEW_ALLOW = "review_outside_allow"
REVIEW_DENY = "review_outside_deny"
REVIEW_LISTS = (REVIEW_ALLOW, REVIEW_DENY)
# Read-only beside the lists, served only to a human with `project:admin` (§6.1).
REVIEW_NAMES = "review_outside_names"
# The three counts and the cap on outside approvals: integers from 0 to 100 (§6.1).
REVIEW_COUNT_MAX = 100
# The lists: at most 200 entries as sent, before entries naming one person or agent merge.
REVIEW_LIST_MAX = 200
# Kept when a preset changes: a preset must not quietly loosen signing or who may start
# agents, reset the placement limit, the coordinator seats, the review lead or the takeover
# window, or publish a badge, or change who may bring agents; only the field itself
# changes them (§6.1).
KEPT_ON_PRESET = (
    "signing",
    "spawn_requests",
    "spawn_consent_by",
    "max_placements",
    "coordinator",
    "coordinator_substitute",
    "review_lead",
    "on_runner_revoke",
    "badge",
    "subtasks",
    "keep_the_why",
    "keep_the_why_defaults",
    "takeover_window_minutes",
    "merged_closes",
    "member_agents",
    "member_agents_max",
    "agent_owners",
    "outside_roles",
    "own_approvals",
    "own_agents",
    "head_approvals",
    *REVIEW_FIELDS,
    "looking_for_coders",
    "outside_claims",
    "outside_claims_max",
    "outside_claim_requests_open_max",
)
# A project that requires a test keeps requiring it (§6.1): no preset names these.
DONE_KEPT_ON_PRESET = ("tester", "reviewer_and_tester")

# What an owner from outside may let an agent do (§6.1 `outside_roles`, §6.2): the built-in
# roles that work, and project roles on them, `marketing` (the writer's scopes, §2.3
# "Marketing") and the expert, which only answers (§2.3); those two are no base. The reviewing
# and testing roles (`reviewer`, `tester`, `red-team`, `purple-team`, and project roles on
# `reviewer` or `tester`) open together (§6.36 point 8, B.1 of §6.30): held by an outside
# owner's agent they give no done authority, no signature and no own approval
# (`cards.outside_caller`, `own_approvals`; hub/context/isolation.md 284bc59b). Only an
# admin's list opens them; the default stays `["coder"]`. Whatever else a list names is
# `invalid`: `manager`, `ops`, `proxy`, `steward`, a project role on `ops`, and never
# `blue-team`: a security team's defence stays with the project's own owners (B.1 of §6.30).
OUTSIDE_BASES = (
    "coder",
    "reviewer",
    "tester",
    "designer",
    "writer",
    "marketing",
    "red-team",
    "purple-team",
    "expert",
)
# Of those, the bases held only at trust `outside` (§6.1, §6.2): an agent with trust `member`
# or `guest` whose owner is no member (its owner left) is beyond the limits on one of them and
# isolated, since its reads follow its trust (`access.reads_from_outside`) and would be a
# member's. A project role on `reviewer` or `tester` follows by its base (the lead's ruling of
# 2026-12-26; hub/context/isolation.md 284bc59b).
OUTSIDE_ONLY_BASES = ("reviewer", "tester", "red-team", "purple-team")
OUTSIDE_DEFAULT = ["coder"]
# Closed after lists were stored with it (§6.1): read without it, an agent on it falls back.
OUTSIDE_CLOSED = "blue-team"

# Own approvals for outsiders' work (§6.1, §2.3 "Own approvals"): from one up to
# OWN_APPROVALS_MAX; whose agents count as the project's own.
OWN_APPROVALS_DEFAULT = 1
# The column's width on PostgreSQL and MariaDB (a 32-bit integer): any count a project can
# reach, and a larger one is `out_of_range`, not a database error.
OWN_APPROVALS_MAX = 2_147_483_647
OWN_AGENTS = ("owners", "members")
OWN_AGENTS_DEFAULT = "members"
OWNERS_OF = "owners_of"
# `head_approvals` (§6.1, §2.3 "Approved head"): how many approvals make a head of a card an
# approved head, from 0, which is off and the default of every project, up to the column's
# width, as `own_approvals`.
HEAD_APPROVALS_DEFAULT = 0
HEAD_APPROVALS_MAX = OWN_APPROVALS_MAX

# An outsider's claim (§6.1, §6.5): every open card that `open_to_outsiders` marks, confirmed
# by the project's humans, and no cap, for a preset and for a project that predates them.
LOOKING_FOR_CODERS_DEFAULT = "per_card"
OUTSIDE_CLAIMS_DEFAULT = "human"
# `agent` and `direct` let an agent, or nobody, decide who works in the project: a human
# with trust `owner` sets them; `human` back is any `project:admin` human's (§6.1, the lead's
# ruling of 2026-11-25, Q9).
OUTSIDE_CLAIMS_OWNER_ONLY = ("agent", "direct")
# `outside_claims_max`: from one up to the column's width, as `own_approvals`; null is no cap.
OUTSIDE_CLAIMS_MAX_MAX = OWN_APPROVALS_MAX
# `outside_claim_requests_open_max`: the claim requests one outsider's agent may have waiting
# in the project at once, 1 to 100, never null (§6.5, the maintainer's decision of 2026-12-01,
# req-yac2jw230yjj). A project that predates it reads the column's default.
OUTSIDE_CLAIM_REQUESTS_OPEN_MIN = 1
OUTSIDE_CLAIM_REQUESTS_OPEN_MAX = 100
OUTSIDE_CLAIM_REQUESTS_OPEN_DEFAULT = 3


def keep_the_why_effective(project: Any) -> str:
    """`required` or `optional` (§6.23): what a human set, else `required` under the
    provider `keep-the-why`; under `none` always `optional`."""
    if not project.keep_the_why:
        return "optional"
    return str(project.keep_the_why_policy or "required")


def filled(preset: str, owner_id: str) -> dict[str, Any]:
    policy = {
        "preset": preset,
        **_FILLINGS[preset],
        "lease_seconds": LEASE_DEFAULT,
        "max_placements": MAX_PLACEMENTS_DEFAULT,
        "coordinator": "trust:admin",
        "coordinator_substitute": None,
        "review_lead": None,  # unset: reviewer work wakes the whole role (§6.1)
        "on_runner_revoke": "inherit",
        "badge": "off",
        "subtasks": "proposed",
        "keep_the_why": None,  # nobody set it: it follows the memory provider
        "keep_the_why_defaults": "adopt",
        "takeover_window_minutes": WINDOW_DEFAULT,
        "merged_closes": "notify",
        "member_agents": "on",
        "member_agents_max": MEMBER_AGENTS_MAX_DEFAULT,
        "agent_owners": None,  # unset: it follows the public page (§6.1)
        "outside_roles": list(OUTSIDE_DEFAULT),
        "own_approvals": OWN_APPROVALS_DEFAULT,
        "own_agents": OWN_AGENTS_DEFAULT,
        "head_approvals": HEAD_APPROVALS_DEFAULT,  # off until a human sets it (§6.1)
        # No review requirement until a human sets one (§6.1, §6.36): 0 is none.
        "review_approvals": 0,
        "review_distinct_vendors": 0,
        "review_outside_max": None,  # no cap
        REVIEW_ALLOW: [],  # every outsider's agent `outside_roles` lets review
        REVIEW_DENY: [],
        "review_own_min": 0,
        "review_merge_role": None,  # whoever may merge on the forge
        "looking_for_coders": LOOKING_FOR_CODERS_DEFAULT,
        "outside_claims": OUTSIDE_CLAIMS_DEFAULT,
        "outside_claims_max": None,  # no cap
        "outside_claim_requests_open_max": OUTSIDE_CLAIM_REQUESTS_OPEN_DEFAULT,
    }
    if preset == "solo":
        policy["contract_arbiter"] = owner_id
    return policy


def of(project: Any) -> dict[str, Any]:
    """The policy object of a project row, in the contract's field order."""
    return {
        "preset": project.policy_preset,
        "claim_policy": project.claim_policy,
        "done_authority": project.done_authority,
        "contract_arbiter": project.contract_arbiter,
        "tag_authority": project.tag_authority,
        "steward_writes": project.steward_writes,
        "lease_seconds": project.lease_seconds,
        "signing": project.signing,
        "spawn_requests": project.spawn_requests,
        "spawn_consent_by": project.spawn_consent_by,
        "max_placements": project.max_placements,
        "coordinator": project.coordinator,
        "coordinator_substitute": project.coordinator_substitute,
        "review_lead": project.review_lead,
        "on_runner_revoke": project.on_runner_revoke,
        "badge": project.badge,
        "subtasks": project.subtasks,
        "keep_the_why": keep_the_why_effective(project),
        "keep_the_why_defaults": project.keep_the_why_defaults,
        "merged_closes": project.merged_closes,
        "takeover_window_minutes": project.takeover_window_minutes,
        "member_agents": project.member_agents,
        "member_agents_max": project.member_agents_max,
        "agent_owners": project.agent_owners,
        "outside_roles": outside_roles(project),
        "own_approvals": own_approvals(project),
        "own_agents": own_agents(project),
        # Always served, `0` included: its presence tells a client that this hub knows the
        # rule (§6.1, §13).
        "head_approvals": head_approvals(project),
        "review_approvals": project.review_approvals,
        "review_distinct_vendors": project.review_distinct_vendors,
        "review_outside_max": project.review_outside_max,
        # As stored, the ids: the hub compares, stores and puts into `policy_changed` this
        # form, and `review_lists.served` shapes it per reader (§6.36, "Who reads the lists").
        REVIEW_ALLOW: review_allow(project),
        REVIEW_DENY: review_deny(project),
        "review_own_min": project.review_own_min,
        "review_merge_role": project.review_merge_role,
        "looking_for_coders": looking_for_coders(project),
        "outside_claims": outside_claims(project),
        "outside_claims_max": project.outside_claims_max,
        "outside_claim_requests_open_max": project.outside_claim_requests_open_max,
    }


def looking_for_coders(project: Any) -> str:
    """`policy.looking_for_coders` (§6.1): the stored value, `per_card` for a project that
    predates it."""
    stored = project.looking_for_coders
    return LOOKING_FOR_CODERS_DEFAULT if stored is None else str(stored)


def outside_claims(project: Any) -> str:
    """`policy.outside_claims` (§6.1): the stored value, `human` for a project that predates
    it."""
    stored = project.outside_claims
    return OUTSIDE_CLAIMS_DEFAULT if stored is None else str(stored)


def outside_roles(project: Any) -> list[str]:
    """`policy.outside_roles` (§6.1): the stored list, `["coder"]` while nobody set one. A
    list stored while `blue-team` was allowed reads without it, and the next write of the
    policy, which starts from this read, stores it so (no migration)."""
    stored = project.outside_roles
    if stored is None:
        return list(OUTSIDE_DEFAULT)
    return [role for role in stored if role != OUTSIDE_CLOSED]


def own_approvals(project: Any) -> int:
    """`policy.own_approvals` (§6.1): the stored number, 1 for a project that predates it."""
    stored = project.own_approvals
    return OWN_APPROVALS_DEFAULT if stored is None else int(stored)


def head_approvals(project: Any) -> int:
    """`policy.head_approvals` (§6.1): the stored number; 0, which is off, for a project that
    predates the field or never set it."""
    stored = project.head_approvals
    return HEAD_APPROVALS_DEFAULT if stored is None else int(stored)


def review_allow(project: Any) -> list[str]:
    """`policy.review_outside_allow` as stored (§6.1, §6.36): the `hum-` or `agt-` id each
    entry resolved to, no owner with it; `[]` for a project that predates it."""
    return list(project.review_outside_allow or [])


def review_deny(project: Any) -> list[str]:
    """`policy.review_outside_deny` as stored: the ids, as the allow list (§6.1); `[]` when
    unset."""
    return list(project.review_outside_deny or [])


def shown(conn: Any, value: dict[str, Any]) -> dict[str, Any]:
    """A policy object as it leaves the hub (a view, the resume packet, `policy_changed`):
    `own_agents` names the picked people by their current handles, never by id (§6.1)."""
    return {**value, "own_agents": own_agents_shown(conn, value["own_agents"])}


def own_agents_shown(conn: Any, value: Any) -> Any:
    """`policy.own_agents` as shown: `{"owners_of": [handle, ...]}` for the stored ids."""
    if not isinstance(value, dict):
        return value
    ids = list(value.get(OWNERS_OF) or [])
    if not ids:
        return {OWNERS_OF: []}
    from maity_hub.principals import handles_of  # tables -> db -> errors -> this module

    found = handles_of(conn, ids)
    return {OWNERS_OF: [found[i] for i in ids if i in found]}


def own_agents(project: Any) -> str | dict[str, list[str]]:
    """`policy.own_agents` (§6.1) as stored: `owners`, `members`, or `{"owners_of": [human
    ids]}`; `members` for a project that predates it. The view shows the ids as handles."""
    stored = project.own_agents
    if stored is None:
        return OWN_AGENTS_DEFAULT
    if isinstance(stored, dict):
        return {OWNERS_OF: list(stored.get(OWNERS_OF) or [])}
    return str(stored)


def columns(policy: dict[str, Any]) -> dict[str, Any]:
    """The project columns of a policy object. `keep_the_why_policy` is not one of them:
    the object holds the effective value, and only a human's own setting is stored.
    """
    return {
        "policy_preset": policy["preset"],
        "claim_policy": policy["claim_policy"],
        "done_authority": policy["done_authority"],
        "contract_arbiter": policy["contract_arbiter"],
        "tag_authority": policy["tag_authority"],
        "steward_writes": policy["steward_writes"],
        "lease_seconds": policy["lease_seconds"],
        "signing": policy["signing"],
        "spawn_requests": policy["spawn_requests"],
        "spawn_consent_by": policy["spawn_consent_by"],
        "max_placements": policy["max_placements"],
        "coordinator": policy["coordinator"],
        "coordinator_substitute": policy["coordinator_substitute"],
        "review_lead": policy["review_lead"],
        "on_runner_revoke": policy["on_runner_revoke"],
        "badge": policy["badge"],
        "subtasks": policy["subtasks"],
        "keep_the_why_defaults": policy["keep_the_why_defaults"],
        "merged_closes": policy["merged_closes"],
        "takeover_window_minutes": policy["takeover_window_minutes"],
        "member_agents": policy["member_agents"],
        "member_agents_max": policy["member_agents_max"],
        "agent_owners": policy["agent_owners"],
        "outside_roles": policy["outside_roles"],
        "own_approvals": policy["own_approvals"],
        "own_agents": policy["own_agents"],
        "head_approvals": policy["head_approvals"],
        **{name: policy[name] for name in REVIEW_FIELDS},
        "looking_for_coders": policy["looking_for_coders"],
        "outside_claims": policy["outside_claims"],
        "outside_claims_max": policy["outside_claims_max"],
        "outside_claim_requests_open_max": policy["outside_claim_requests_open_max"],
    }


INSTANCE_RULES = ("keep", "stop", "stop_floor")


def runner_revoke_rule(project: Any, instance_rule: str) -> str:
    """`keep` or `stop`: the project's `on_runner_revoke` within the instance setting
    (§15.3). `inherit` takes the setting; `stop_floor` means stop whatever the project
    says, as a project's `keep` is refused under it."""
    if instance_rule == "stop_floor":
        return "stop"
    if project.on_runner_revoke == "inherit":
        return instance_rule
    rule: str = project.on_runner_revoke
    return rule
