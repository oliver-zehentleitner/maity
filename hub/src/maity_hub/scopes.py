"""What a membership may do: its trust × its role (docs/api.md §2.3)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

TRUSTS = ("owner", "admin", "member", "guest")
# The trusts only a human's membership holds (§2.3, the trust table's "Who"): a join, an
# invitation or a PATCH that gives one to an agent is `invalid` (`humans_only`).
HUMAN_TRUSTS = ("owner",)
# The trusts a proxy holds (§2.3, the role table's `proxy` row, "with its trust `admin`"): a
# join or a PATCH that leaves a proxy at another trust is `invalid`
# (`proxy_needs_admin`), and `GET …/roles` shows no proxy grant for any other trust.
PROXY_TRUSTS = ("admin",)
# A proxy is an agent (§2.3 "The proxy", the maintainer's decision of 2026-12-22): an
# invitation naming the role, or a PATCH that gives it to a human or keeps a human in it, is
# `invalid` (`proxy_is_for_agents`), and accepting an invitation that names it is `forbidden`.
PROXY_IS_FOR_AGENTS = "proxy_is_for_agents"
# An outsider's agent (§2.3 "Outside", §3.1 "An outsider's agent"): a trust of its own, never
# in `TRUSTS`, the list a PATCH, an invitation or any other join may set. Only the outsider's
# join gives it (`outsiders`), and nothing changes it afterwards. A check that names a trust
# and not this one refuses it (fail closed).
OUTSIDE = "outside"
# The tokens a request, a message or a setting names (§7, §8.2): `trust:<trust>`
# for the two governing trusts, `role:<role>` for every role.
TOKEN_TRUSTS = ("owner", "admin")

_CODER = ("project:read", "tasks:write", "requests:ask", "events:post")
_TESTER = (*_CODER, "tasks:test")
_REVIEWER = (*_CODER, "tasks:review", "releases:write")
# Every built-in role of §2.3 and its scopes, in one place: the other lists below, the
# roles an invitation or a join names and the tokens a role gives are derived from it.
_ROLE_SCOPES: dict[str, tuple[str, ...]] = {
    "coder": _CODER,
    "reviewer": _REVIEWER,
    "tester": _TESTER,
    "designer": _CODER,
    "ops": (*_CODER, "releases:write", "agents:propose", "ticker:post"),
    "writer": _CODER,
    # Marketing (§2.3 "Marketing") writes posts, texts and campaigns: exactly the writer's
    # scopes; that publishing waits for the owner is a rule of the role, not a scope.
    "marketing": _CODER,
    "proxy": _CODER,
    # The manager leads its line (§2.3 "The manager"): `line:lead` is no governance scope.
    "manager": (*_CODER, "line:lead"),
    # The security teams (§2.3): the scopes of the role they count as.
    "red-team": _TESTER,
    "blue-team": _CODER,
    "purple-team": _REVIEWER,
    # The expert (§2.3 "The expert") answers and posts: no card, no request of its own.
    "expert": ("project:read", "events:post"),
    # The steward (§2.3 "The steward") keeps the reasoning complete: the coder's scopes, so
    # that it posts notes, opens cards and files requests; it carries the expert's fields.
    "steward": _CODER,
}
ROLES = tuple(_ROLE_SCOPES)
# The roles that carry `expert_for` and `expert_sources` (§6.2): a change between them keeps
# the fields, a change to any other role clears them.
EXPERT_FIELD_ROLES = ("expert", "steward")
# What a join that gives the steward fills where it names neither field (§2.3 "The steward").
STEWARD_EXPERT_FOR = "`context/`: the project's reasoning"
STEWARD_SOURCES = ("context/",)


def joined_expert_fields(role: str) -> dict[str, object]:
    """The expert's fields a new membership with `role` starts with (§2.3 "The steward"): a
    steward's are filled, every other role's are empty, and a join names neither."""
    if role != "steward":
        return {}
    return {"expert_for": STEWARD_EXPERT_FOR, "expert_sources": list(STEWARD_SOURCES)}


# What a project role may be built on (§2.3 "Project roles"): never `proxy`, `manager`, a
# security team or `marketing`, whose scopes are already those of a base, never `expert`,
# whose scopes are fewer than any base's, and never `steward`, whose duty no project role
# carries.
BASES = ("coder", "reviewer", "tester", "designer", "ops", "writer")
# Where the hub resolves a built-in role to find who holds done authority, whom a change
# waits for the owner's go, a substitute (§6.12), a security team counts as the role whose
# scopes it has (§2.3). A `role:` token in an address is not widened that way.
COUNTS_AS = {"red-team": "tester", "blue-team": "coder", "purple-team": "reviewer"}
# The roles below governance: what a member's own agent may hold (§3.1), and what an
# admin agent sets on the memberships it manages (§2.3 ᵃ) besides `ops`.
WORK_ROLES = tuple(role for role in ROLES if role not in ("ops", "proxy", "manager"))
# What a member brings with their own agent (§3.1): the work roles and the manager.
MEMBER_RULE_ROLES = (*WORK_ROLES, "manager")
# A change of these members waits for a human's go (§2.3 ᵃ): the roles that decide `done`.
SENSITIVE_ROLES = tuple(
    role for role in ROLES if COUNTS_AS.get(role, role) in ("reviewer", "tester")
)


def role_tokens(role: str) -> list[str]:
    """The `role:` tokens an event names to reach the holders of a built-in role (§2.3):
    the role's own and those of the security teams built on it, so that a merge or a
    report reaches `purple-team` as it reaches `reviewer`. A request or a message addressed
    to `role:reviewer` is not widened: it names the token, and uses no such list."""
    return [f"role:{role}", *(f"role:{team}" for team, base in COUNTS_AS.items() if base == role)]


def counts_as(role: str) -> str:
    """The built-in role whose scopes `role` has, for the places that resolve a role by
    name (§2.3): a security team counts as the role it is built on, any other as itself."""
    return COUNTS_AS.get(role, role)


# Trust `owner` and `admin` add these on top of the role's (§2.3).
GOVERNANCE = (
    "tasks:review",
    "tasks:test",
    "releases:write",
    "agents:propose",
    "ticker:post",
    "project:admin",
    "members:admin",
    "tasks:admin",
    "requests:answer",
    "events:admin",
    "credentials:admin",
)
# A guest reads; its notes and chat are checked where they are posted (§2.3 "Guest").
_GUEST = ("project:read",)
# Granted only to a human's membership, whatever the trust (ʰ).
HUMAN_ONLY = {"project:admin", "members:admin", "events:admin", "credentials:admin"}

SCOPES = (
    "project:read",
    "project:admin",
    "members:admin",
    "tasks:write",
    "tasks:review",
    "tasks:test",
    "tasks:admin",
    "releases:write",
    "requests:ask",
    "requests:answer",
    "events:post",
    "events:admin",
    "ticker:post",
    "credentials:admin",
    "agents:propose",
    "line:lead",
)


def _granted(trust: str, role: str) -> set[str]:
    """`role` is a built-in role: a project role is passed as its base (`role_base`), and
    any other name is a fault of the caller, never a coder. A trust outside `TRUSTS` and
    `OUTSIDE`, null included, gets no scopes."""
    if role not in _ROLE_SCOPES:
        raise ValueError(f"no built-in role {role!r}: pass a project role's role_base")
    if trust not in (*TRUSTS, OUTSIDE):
        # A trust the hub does not know, or none, gives nothing, whatever the role (fail
        # closed): never the role's scopes.
        return set()
    if trust == "guest":
        return set(_GUEST)
    if trust == OUTSIDE:
        # What trust `member` holds for the role, never more (§2.3 "Outside"): no governance
        # scope, no `line:lead`, and no `requests:answer` a proxy would add.
        return set(_ROLE_SCOPES[role]) - {"line:lead"}
    granted = set(_ROLE_SCOPES[role])
    if role == "proxy":
        # A proxy relays answers. It holds no other governance scope of its own: the owner's
        # go opens one for one call (`Maity-On-Request`, `proxy_go`, `Membership.may`).
        return granted | {"requests:answer"}
    if trust in ("owner", "admin"):
        granted |= set(GOVERNANCE)
    return granted


def role_scopes(role: str) -> list[str]:
    """A built-in role's own scopes in the contract's order, as the role table of §2.3 gives
    them: no trust's and none a proxy is opened for (`_granted`)."""
    return [scope for scope in SCOPES if scope in _ROLE_SCOPES[role]]


def trust_adds() -> list[dict[str, Any]]:
    """`GET …/roles` `trusts` (§2.3): what each trust adds on top of a role's own scopes, read
    from the grants themselves (`scopes_for`, `listed_scopes`), never from a list of its own.
    A trust that adds nothing (`member`, `guest`) is left out. `adds` is what a human's
    membership gains in any role but `proxy`; `agent` the same for an agent's, with the scopes
    it holds only within ᵃ in `limited`, or null where only a human holds the trust; and
    `proxy_adds` what the trust gives a proxy, or null where no proxy holds it
    (`PROXY_TRUSTS`, the fact that refuses a proxy at another trust)."""
    roles = [role for role in ROLES if role != "proxy"]

    def gained(trust: str, kind: str, listed: bool = False) -> set[str]:
        held = listed_scopes if listed else scopes_for
        return {s for role in roles for s in held(trust, role, kind) if s not in _ROLE_SCOPES[role]}

    def ordered(found: set[str]) -> list[str]:
        return [scope for scope in SCOPES if scope in found]

    answer: list[dict[str, Any]] = []
    for trust in TRUSTS:
        adds = gained(trust, "human")
        if not adds:
            continue
        agent = None
        if trust not in HUMAN_TRUSTS:
            listed = gained(trust, "agent", listed=True)
            agent = {"adds": ordered(listed), "limited": ordered(listed - gained(trust, "agent"))}
        proxy = None
        if trust in PROXY_TRUSTS:
            proxy = ordered(set(scopes_for(trust, "proxy", "agent")) - set(_ROLE_SCOPES["proxy"]))
        answer.append({"name": trust, "adds": ordered(adds), "agent": agent, "proxy_adds": proxy})
    return answer


def scopes_for(trust: str, role: str, kind: str) -> list[str]:
    """The scopes of a membership, in the contract's order."""
    granted = _granted(trust, role)
    return [
        scope
        for scope in SCOPES
        if scope in granted and (kind == "human" or scope not in HUMAN_ONLY)
    ]


def listed_scopes(trust: str, role: str, kind: str) -> list[str]:
    """The scopes a membership is shown to hold (§5.2): an admin agent (never a proxy) is
    listed with `members:admin`, which it holds only within ᵃ, checked per endpoint and
    never granted by `has_scope`."""
    limited = {"members:admin"} if kind == "agent" and in_admin_team(trust, role) else set()
    return [s for s in SCOPES if s in scopes_for(trust, role, kind) or s in limited]


def has_scope(trust: str, role: str, kind: str, scope: str) -> bool:
    return scope in scopes_for(trust, role, kind)


def in_admin_team(trust: str, role: str) -> bool:
    """Trust `owner` or `admin`, but never a proxy (§2.3 "The admin team")."""
    return trust in ("owner", "admin") and role != "proxy"


def token_known(token: str, custom: Iterable[str] = ()) -> bool:
    """`trust:owner`, `trust:admin` or `role:<role>`, a built-in role or one of the
    project's own (`custom`); any other token is unknown (§2.3)."""
    if token.startswith("trust:"):
        return token.removeprefix("trust:") in TOKEN_TRUSTS
    if token.startswith("role:"):
        role = token.removeprefix("role:")
        return role in ROLES or role in custom
    return False


def tokens_of(trust: str, role: str, base: str) -> set[str]:
    """The `role:` and `trust:` tokens a membership answers to (§8.2): a project role's
    member answers to its base's token as well (§2.3), a security team only to its own;
    `trust:admin` resolves to the admin team's admins, never a proxy."""
    tokens = {f"role:{role}", f"role:{base}"}
    if trust == "owner":
        tokens.add("trust:owner")
    if trust == "admin" and role != "proxy":
        tokens.add("trust:admin")
    return tokens
