"""Projects, their state, policy, absence and rules (docs/api.md §6.1, §6.9)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import (
    access,
    agent_owners,
    attachments,
    availability,
    bridges,
    ceilings,
    claim_requests,
    clock,
    commitment,
    contract_text,
    forge,
    forge_access,
    forge_project_tokens,
    handles,
    idempotency,
    images,
    ktw,
    languages,
    limits,
    moderation,
    namespace,
    onboarding,
    org_projects,
    orgs,
    placements,
    plain_text,
    policy,
    project_links,
    project_names,
    project_roles,
    public_pages,
    public_projects,
    releases,
    restricted,
    review_lists,
    rules,
    seats,
    setup_cards,
    start_tabs,
    ticker,
    unconfirmed,
    wakeups,
)
from maity_hub import tables as t
from maity_hub.access import Membership, member_row_or_none, membership, membership_or_none
from maity_hub.auth import second_factor
from maity_hub.auth.caller import Caller
from maity_hub.auth.caller import attachments as live_attachments
from maity_hub.chunks import chunks
from maity_hub.deps import AnyCaller, HumanCaller, engine_of, reader_of, settings_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid
from maity_hub.events import Actor, emit, lock_project, newest_seq
from maity_hub.ids import new_id
from maity_hub.member_views import member_view
from maity_hub.models import OUT_OF_RANGE, SLUG_PATTERN, Name, Strict, in_utc, markdown, title
from maity_hub.namespace import ProjectRoute
from maity_hub.onboarding import OnboardingIn
from maity_hub.project_views import confirmed_by_of, project_view
from maity_hub.scopes import OUTSIDE, in_admin_team

router = APIRouter(route_class=ProjectRoute)

BROADCAST = ["all"]
ABSENCE_AHEAD = timedelta(days=90)  # an absence cannot hold the owner's cover open (§6.1)


class RepositoryIn(Strict):
    # No length here: an empty or over-long URL is `not_a_repository_url` (§6.1).
    # The request body cap is the outer bound.
    url: str
    default_branch: str = Field(default="main", min_length=1, max_length=255)
    # §6.1: left out, it keeps the current value on the same `url` (`_repository_columns`).
    required_check: str | None = Field(default=None, min_length=1, max_length=200)


class RepositoryConfirmIn(Strict):
    # The owner sends the URL they saw. Length is the body cap's, not this field's.
    url: str


class PolicyIn(Strict):
    preset: str | None = None
    claim_policy: str | None = None
    done_authority: str | None = None
    contract_arbiter: str | None = None
    tag_authority: str | None = None
    steward_writes: str | None = None
    lease_seconds: int | None = None
    signing: str | None = None
    spawn_requests: str | None = None
    spawn_consent_by: str | None = None
    max_placements: int | None = None
    coordinator: str | None = None
    coordinator_substitute: str | None = None
    review_lead: str | None = None
    on_runner_revoke: str | None = None
    badge: str | None = None
    subtasks: str | None = None
    keep_the_why: str | None = None
    keep_the_why_defaults: str | None = None
    merged_closes: str | None = None
    takeover_window_minutes: int | None = None
    member_agents: str | None = None
    member_agents_max: int | None = None
    agent_owners: str | None = None  # `members` or `anyone`; never null again once set (§6.1)
    outside_roles: list[str] | None = Field(default=None, max_length=50)
    # §6.1: an integer ≥ 1 (`0` and anything else `invalid`), and `owners`, `members` or
    # `{"owners_of": [handle, …]}`, checked in `_apply_policy` so each refusal is named.
    own_approvals: Any = None
    own_agents: Any = None
    # §6.1: an integer from 0 (off) up, never null, checked in `_apply_policy` as the count above.
    head_approvals: Any = None
    # §6.1, §6.36, the review requirement: each checked in `_apply_policy` so that every
    # refusal is named under the field, as for the counts above. `review_outside_names` is
    # read-only and taken here only to be refused by name.
    review_approvals: Any = None
    review_distinct_vendors: Any = None
    review_outside_max: Any = None
    review_outside_allow: Any = None
    review_outside_deny: Any = None
    review_outside_names: Any = None
    review_own_min: Any = None
    review_merge_role: Any = None
    # §6.1, an outsider's claim: two choices, and `null` or an integer ≥ 1, checked in
    # `_apply_policy` so that a bool or a string is named `out_of_range` as for `own_approvals`.
    # The two choices take anything here, so that `null` and a value that is no string are
    # `unknown` as the contract's rows say, not a skipped field or a `string_type`.
    looking_for_coders: Any = None
    outside_claims: Any = None
    outside_claims_max: Any = None
    # §6.1: an integer from 1 to 100, never null, checked in `_apply_policy` as the cap above.
    outside_claim_requests_open_max: Any = None


# Choices of the policy whose `null` in a body is `unknown` (§6.1 rows), checked atomically
# with the rest of the PATCH in `_apply_policy`.
NEVER_NULL_CHOICES = ("looking_for_coders", "outside_claims")


class AbsenceIn(Strict):
    until: datetime
    scope: str = Field(min_length=1, max_length=16384)


class TickerSettingsIn(Strict):
    """`settings.ticker` (§17.3): the switch for the automatic sources, the contract
    files and who implements which section; capped at 10 files, 200 keys, 20 tokens."""

    enabled: bool = False
    contract_files: list[str] = Field(default_factory=list, max_length=10)
    contract_implementers: dict[str, list[str]] = Field(default_factory=dict, max_length=200)


SECTION_KEY = re.compile(r"^(\*|\d+(\.\d+)*)$")
IMPLEMENTER = re.compile(r"^(member|role|trust|area):\S{1,255}$")


def _check_ticker(settings: TickerSettingsIn) -> None:
    errors: dict[str, str] = {}
    if any(not f or len(f) > 255 for f in settings.contract_files):
        errors["settings.ticker.contract_files"] = "invalid"
    for key, tokens in settings.contract_implementers.items():
        if not SECTION_KEY.match(key):
            errors["settings.ticker.contract_implementers"] = "invalid"
        elif len(tokens) > 20:
            errors["settings.ticker.contract_implementers"] = "too_many"
        elif any(not IMPLEMENTER.match(x) for x in tokens):
            errors["settings.ticker.contract_implementers"] = "invalid"
    if errors:
        raise invalid(errors)


class RoleRuleIn(Strict):
    """One role's rule lines (§6.1 "Role rules")."""

    subagent_per_card: bool | None = None
    builtin_off: list[str] | None = None
    checklist: list[str] | None = None


CHECKLIST_MAX = 30
CHECKLIST_ITEM_MAX = 300


def _checked_role_rules(given: dict[str, RoleRuleIn]) -> dict[str, Any]:
    """`settings.role_rules` as stored (§6.1): every refusal named, nothing dropped silently,
    `builtin_off` as given, each checklist item trimmed; a field a role does not name stays
    absent."""
    errors: dict[str, str] = {}
    stored: dict[str, Any] = {}
    for role, rules_in in given.items():
        field = f"settings.role_rules.{role}"
        if role not in rules.RULE_ROLES:
            errors[field] = "unknown_role"
            continue
        entry = rules_in.model_dump(exclude_unset=True, exclude_none=True)
        if "builtin_off" in entry and (error := _builtin_off_error(role, entry["builtin_off"])):
            errors[f"{field}.builtin_off"] = error
        if "checklist" in entry:
            items = [item.strip() for item in entry["checklist"]]
            error = _checklist_error(items)
            if error is not None:
                errors[f"{field}.checklist"] = error
            entry["checklist"] = items
        stored[role] = entry
    if errors:
        raise invalid(errors)
    return stored


def _builtin_off_error(role: str, keys: list[str]) -> str | None:
    """§6.1: each key a built-in item for `role`, matched exactly, none twice; an unknown key
    is named before a repeated one."""
    if any(key not in rules.builtin_keys(role) for key in keys):
        return "unknown_item"
    if len(set(keys)) != len(keys):
        return "duplicate"
    return None


def _checklist_error(items: list[str]) -> str | None:
    if len(items) > CHECKLIST_MAX:
        return "too_many"
    for item in items:
        if not item:
            return "empty_item"
        # One plain line as it reads (§6.1, §1.7.1): no character of the plain-text rule's
        # set, a line break, a lone surrogate, a private-use or an unassigned one included.
        if not plain_text.plain(item):
            return "multiline"
        if len(item) > CHECKLIST_ITEM_MAX:
            return "too_long"
    return None


def _role_lines(stored: dict[str, Any] | None) -> list[list[str]]:
    """Each role's lines as `settings.role_rules` makes them read (§6.1, §6.9): equal before
    and after a PATCH exactly when no role's lines changed, whatever was stored."""
    return [rules.role_rule_lines(stored, role) for role in rules.RULE_ROLES]


def _announced_role_rules(stored: dict[str, Any] | None) -> dict[str, Any] | None:
    """`settings.role_rules` as `project_updated` names it: each checklist as `true`, since
    the log never keeps a project's free text (§6.1, §8)."""
    if stored is None:
        return None
    return {
        role: {**entry, **({"checklist": True} if "checklist" in entry else {})}
        for role, entry in stored.items()
    }


class RestrictedAccessIn(Strict):
    """`settings.restricted_access` (§6.1): `mode` and `members` checked by
    `_checked_restricted`, which names each refusal; `included` and `cards_with_text` are the
    hub's and ignored, so a read sent back is accepted."""

    mode: Any = None
    members: Any = None
    included: Any = None
    cards_with_text: Any = None


MAX_RESTRICTED_MEMBERS = 200


def _checked_restricted(
    conn: Connection, project: Any, given: RestrictedAccessIn | None
) -> dict[str, Any] | None:
    """`settings.restricted_access` as stored, `{mode, members}`, or None for the closed
    default (§6.1 "Changing it"): every refusal named, nothing dropped. An id the stored list
    holds already is accepted as it is, so a list read and sent back passes after a member
    left; only a new id has to be an active member that is no guest, and under
    `nobody_except` an agent's owner too."""
    if given is None:
        return None
    field = "settings.restricted_access"
    if given.mode is None:
        raise invalid({f"{field}.mode": "required"})
    if given.mode not in restricted.MODES:
        raise invalid({f"{field}.mode": "unknown_mode"})
    if given.members is None:
        raise invalid({f"{field}.members": "required"})
    if not isinstance(given.members, list) or not all(isinstance(m, str) for m in given.members):
        raise invalid({f"{field}.members": "list_type"})
    members: list[str] = given.members
    if len(members) > MAX_RESTRICTED_MEMBERS:
        raise invalid({f"{field}.members": "too_many"})
    if len(set(members)) != len(members):
        raise invalid({f"{field}.members": "duplicate"})
    stored = set(((restricted.access(project) or {}).get("members")) or [])
    errors: dict[str, str] = {}
    for member_id in members:
        if member_id in stored:
            continue
        reason = _restricted_refusal(conn, project.id, member_id, given.mode)
        if reason is not None:
            errors[f"{field}.members.{member_id}"] = reason
    if errors:
        raise invalid(errors)
    return {"mode": given.mode, "members": list(members)}


MAX_OWNERS_OF = 200


def _checked_own_agents(conn: Connection, project: Any, given: Any) -> Any:
    """`policy.own_agents` as stored (§6.1): `owners`, `members`, or `{"owners_of": [human
    ids]}`; otherwise the refusal's code, which `_apply_policy` names under `own_agents`.
    The value is sent whole. A handle (current or an alias, §6.24) that resolves to a person
    the stored list holds already is accepted as it is, member or not, so a list read and
    sent back passes after a member has left; a new one must name a human member."""
    if given in policy.OWN_AGENTS:
        return given
    if (
        not isinstance(given, dict)
        or set(given) != {policy.OWNERS_OF}
        or not isinstance(given[policy.OWNERS_OF], list)
        or not all(isinstance(h, str) for h in given[policy.OWNERS_OF])
    ):
        return "unknown"
    named: list[str] = given[policy.OWNERS_OF]
    if len(named) > MAX_OWNERS_OF:
        return "too_many"
    current = policy.own_agents(project)
    held = set(current[policy.OWNERS_OF]) if isinstance(current, dict) else set()
    picked: list[str] = []
    for handle in named:
        human_id = handles.human_id_of(conn, handle)
        if human_id is None:
            return "unknown_handle"
        if human_id not in held:
            # A pending, suspended or deleted account answers as a name nobody has, as
            # elsewhere, so the refusal tells nothing about the account (review of #2135).
            if not _active_account(conn, human_id):
                return "unknown_handle"
            if not _human_member(conn, project.id, human_id):
                return "not_a_member"
        if human_id not in picked:
            picked.append(human_id)
    return {policy.OWNERS_OF: picked}


def _active_account(conn: Connection, human_id: str) -> bool:
    row = conn.execute(
        select(t.human.c.account_status, t.human.c.deleted_at, t.human.c.suspended_at).where(
            t.human.c.id == human_id
        )
    ).first()
    return (
        row is not None
        and row.account_status == "active"
        and row.deleted_at is None
        and row.suspended_at is None
    )


def _human_member(conn: Connection, project_id: str, human_id: str) -> bool:
    return (
        conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.human_id == human_id,
                t.membership.c.active.is_(True),
            )
        ).first()
        is not None
    )


def _restricted_refusal(conn: Connection, project_id: str, member_id: str, mode: str) -> str | None:
    found = conn.execute(
        select(t.membership.c.trust, t.membership.c.agent_id).where(
            t.membership.c.project_id == project_id,
            (t.membership.c.agent_id == member_id) | (t.membership.c.human_id == member_id),
            t.membership.c.active.is_(True),
        )
    ).first()
    if found is None:
        return "not_a_member"
    if found.trust == restricted.GUEST:
        return "guest"
    if found.trust not in restricted.SEATED_TRUSTS:  # an outsider's agent (§2.3 "Outside")
        return "outside"
    if found.agent_id is not None and mode == "nobody_except":
        owner = conn.execute(
            select(t.membership.c.trust)
            .join(t.agent_profile, t.agent_profile.c.owner_id == t.membership.c.human_id)
            .where(
                t.agent_profile.c.id == member_id,
                t.membership.c.project_id == project_id,
                t.membership.c.active.is_(True),
            )
        ).first()
        if owner is None or owner.trust not in restricted.SEATED_TRUSTS:
            return "owner_not_a_member"
    return None


class RepositoryForgeIn(Strict):
    """`settings.repository_forge` (§6.1): the forge kind of the project's own host, for its
    links only. `host` as §6.1 stores one, in lower case, never `github.com`."""

    host: str
    kind: str

    @field_validator("host", mode="before")
    @classmethod
    def a_host(cls, value: Any) -> Any:
        if not isinstance(value, str) or not forge.dns_host(value):
            raise PydanticCustomError("not_a_host", "a lower-case DNS name, no port, no scheme")
        if value == "github.com":
            raise PydanticCustomError("github_not_remapped", "github.com is always github")
        return value

    @field_validator("kind", mode="before")
    @classmethod
    def a_kind(cls, value: Any) -> Any:
        if value not in forge.SET_KINDS:
            raise PydanticCustomError("unknown_forge", "gitlab, gitea or bitbucket")
        return value


class SettingsIn(Strict):
    """Top-level keys (§6.1): a key named replaces its whole value, `null` removes it."""

    release_checklist: list[str] | None = Field(default=None, max_length=50)
    ticker: TickerSettingsIn | None = None
    onboarding: OnboardingIn | None = None
    role_rules: dict[str, RoleRuleIn] | None = None
    language: str | None = None
    # The file the overview links and shows as the project's contract (§6.8).
    contract_path: str | None = None
    # Who reads and writes the cards' restricted text (§6.1, §6.4); checked in the PATCH.
    restricted_access: RestrictedAccessIn | None = None
    # Whether the Why view shows the whole Keep the Why family in one view (§6.1, §11.5);
    # `null` restores the default `true`.
    why_merge_children: bool | None = None
    # The forge kind of the project's own host, for the dashboard's links (§6.1).
    repository_forge: RepositoryForgeIn | None = None

    @field_validator("language", mode="before")
    @classmethod
    def known_language(cls, value: Any) -> Any:
        if value is not None and not languages.known(value):
            raise PydanticCustomError("unknown_language", "not in GET /languages")
        return value

    @field_validator("why_merge_children", mode="before")
    @classmethod
    def a_boolean(cls, value: Any) -> Any:
        if value is not None and not isinstance(value, bool):
            raise PydanticCustomError("not_a_boolean", "true, false or null")
        return value


class MemoryIn(Strict):
    provider: str


PROVIDERS = ("none", "keep-the-why")


def _provider(memory: MemoryIn | None) -> bool | None:
    """Whether the body names `keep-the-why` as the memory provider, or None when it names
    none (§6.1)."""
    named = None if memory is None else memory.provider
    if named is None:
        return None
    if named not in PROVIDERS:
        raise invalid({"memory.provider": "unknown_provider"})
    return named == "keep-the-why"


class ProjectCreate(Strict):
    slug: str = Field(pattern=SLUG_PATTERN)
    name: Name = title()
    # The handle of an organisation to create the project in (§6.26); the caller's own
    # handle or nothing is the default of §6.1.
    owner: str | None = Field(default=None, max_length=64)
    repository: RepositoryIn | None = None
    memory: MemoryIn | None = None
    setup: Any = None  # parsed by setup_cards.parse, for the reasons §6.21 names
    policy: PolicyIn | None = None
    # `off` from anyone, `on` from the namespace owner only; left out: `on` for the namespace
    # owner, `off` for anyone else (§6.1, §16.9).
    public_page: Literal["off", "on"] | None = None


class ProjectPatch(Strict):
    slug: str | None = Field(default=None, pattern=SLUG_PATTERN)  # a rename (§6.25)
    name: Name | None = title(default=None)
    repository: RepositoryIn | None = None
    # The project's own links (§6.11), merged by key; checked by project_links.
    links: Any = None
    memory: MemoryIn | None = None
    setup: Any = None
    state: str | None = None
    state_note: str | None = markdown(default=None)
    policy: PolicyIn | None = None
    absence: AbsenceIn | None = None
    settings: SettingsIn | None = None
    rules_markdown: str | None = markdown(default=None)
    # The project's public page and its text (§16.9): the namespace owner's, not the policy's.
    public_page: Literal["off", "on"] | None = None
    public_about: str | None = None
    reason: str | None = Field(default=None, max_length=16384)


def _load(conn: Connection, project_id: str) -> Any:
    return conn.execute(select(t.project).where(t.project.c.id == project_id)).one()


# What a public project shows outside it (§6.20, §16.8): `hide` turns these off.
PUBLIC_OFF = {"badge": "off"}


def hide_by_moderation(conn: Connection, project_id: str, reason: str, actor: Actor) -> None:
    """`hide` on a project (§16.8): members-only, its README badge off, with the
    `policy_changed` a `PATCH` would write."""
    project = lock_project(conn, project_id)
    current = policy.of(project)
    new = {**current, **PUBLIC_OFF}
    if new == current:
        return
    conn.execute(
        update(t.project).where(t.project.c.id == project_id).values(**policy.columns(new))
    )
    rules.bump(
        conn,
        project,
        "policy_changed",
        BROADCAST,
        {
            "old": policy.shown(conn, current),
            "new": policy.shown(conn, new),
            "reason": reason,
        },
        actor=actor,
    )


def archive_by_moderation(conn: Connection, project_id: str, reason: str, actor: Actor) -> None:
    """`remove` on a project (§16.8): archived as a `PATCH {state: archived}` archives it."""
    project = lock_project(conn, project_id)
    if project.state == "archived":
        return
    conn.execute(
        update(t.project)
        .where(t.project.c.id == project_id)
        .values(state="archived", state_changed_at=clock.now())
    )
    rules.bump(
        conn,
        project,
        "state_changed",
        BROADCAST,
        {"old": project.state, "new": "archived", "reason": reason},
        actor=actor,
    )
    placements.project_archived(conn, project_id, actor, None)
    claim_requests.not_public(conn, lock_project(conn, project_id))  # §6.5, `not_public`
    public_pages.touch(conn, public_projects.KIND, project_id)  # an archived project has no page


def _repository_columns(repository: RepositoryIn | None, current: Any = None) -> dict[str, Any]:
    """The project's repository columns from a request's `repository`; `current` is the
    project a `PATCH` changes. Unlike `default_branch`, a `required_check` left out keeps the
    current name while the `url` stays the project's: a client that predates the field must
    not erase it. Another `url`, or no repository, has none (§6.1)."""
    if repository is None:
        return {
            "repository_url": None,
            "repository_default_branch": None,
            "repository_required_check": None,
        }
    try:
        url = forge.stored_repository_url(repository.url)
    except forge.RepositoryURLError as error:
        fields = {"repository.url": "not_a_repository_url"}
        if error.hint is not None:
            # What to send instead, beside the field (§6.1, "A hint").
            raise ApiError(
                400, "invalid", forge.HINTS[error.hint], {"fields": fields, "hint": error.hint}
            ) from None
        raise invalid(fields, "the repository must be an https URL on a DNS host") from None
    required = repository.required_check
    if (
        "required_check" not in repository.model_fields_set
        and current is not None
        and url == current.repository_url
    ):
        required = current.repository_required_check
    return {
        "repository_url": url,
        "repository_default_branch": repository.default_branch,
        "repository_required_check": required,
    }


def _looks_public(request: Request, repository: RepositoryIn | None, served: bool) -> bool | None:
    """The hub's first look at a repository: whether the forge reports it public. One it has not
    looked at, cannot read or finds private is not (§16.9, §11.4); None when there is none. The
    look is the operator's token's, so only where `served` says the token serves the project's
    namespace and the caller's change could keep a page on (`_create_served`, `_patch_served`)."""
    if repository is None:
        return None
    if not served:
        return False  # nothing reads it before the owner confirms it (§11.4)
    url = _repository_columns(repository)["repository_url"]
    # The first look is a forge read. Off GitHub nothing is asked (§11).
    if forge.kind_of(url) != "github":
        return False
    return reader_of(request).repository_public(forge.repository_of(url))


def _listed(request: Request, conn: Connection, owner_id: str) -> bool:
    """Whether the namespace of `owner_id`, by its current handle, is one of the operator's own
    (§11.4)."""
    names = settings_of(request).forge_instance_namespaces
    return bool(names) and forge_access.serves(names, namespace.current_handle(conn, owner_id))


def _create_served(request: Request, owner: str | None, human_id: str) -> bool:
    """Whether a creation may look at its repository with the operator's token: only one whose
    page can start `on` — in the creator's own namespace, or by an owner of an organisation that
    is not suspended (§6.1, §6.26) — and in a listed namespace. Before the transaction, so that
    nobody makes the token read a URL by naming a namespace they cannot publish in; the
    transaction checks the creator's right again under its lock."""
    if not settings_of(request).forge_instance_namespaces:
        return False
    with engine_of(request).connect() as conn:
        owner_id = human_id if owner is None else namespace.resolve_owner(conn, owner)
        if owner_id is None:
            return False
        if owner_id != human_id:
            role = conn.execute(
                select(t.org_member.c.role)
                .join(t.org, t.org.c.id == t.org_member.c.org_id)
                .where(
                    t.org_member.c.org_id == owner_id,
                    t.org_member.c.human_id == human_id,
                    t.org.c.deleted_at.is_(None),
                )
            ).scalar()
            if role != "owner":  # anyone else's project starts `off`: nothing to look for
                return False
            held = moderation.hold(conn, "org", owner_id)
            if held is not None and held.action == "suspend":  # no new project (§6.26)
                return False
        return _listed(request, conn, owner_id)


def _patch_served(request: Request, caller: Any, slug: str, body: Any, given: set[str]) -> bool:
    """Whether a `PATCH` naming a repository may look at it with the operator's token: a cheap
    check first that the caller may make the whole change, with the transaction's own checks,
    since otherwise anyone signed in could make the token read any URL by naming a project in a
    listed namespace (§11.4); then only when the page would stay on, and only for the project's
    namespace by its owner now — never by the path, which may be an alias the project kept
    from a listed namespace it was transferred out of. The transaction checks again under its
    lock."""
    try:
        with engine_of(request).connect() as conn:
            mine = membership(conn, caller, slug)
            _refuse_for_agents(mine, body, given)
            _authorise_patch(mine, body, given)
            if given & PUBLIC_FIELDS:
                _namespace_owner_only(conn, mine)
            page = body.public_page if "public_page" in given else mine.project.public_page
            return page == "on" and _listed(request, conn, mine.project.owner_id)
    except ApiError:
        return False


def _refuse_outside_roles(
    conn: Connection, project: Any, new_policy: dict[str, Any], values: dict[str, Any]
) -> None:
    """A narrower `outside_roles` is `invalid` while an outsider's agent at work holds a role
    it leaves out (§6.2). It binds only where the project still reads `anyone` after the whole
    PATCH: the same call may switch to `members`, and the pass that follows isolates them."""
    after = SimpleNamespace(
        **{
            **project._mapping,
            "agent_owners": new_policy["agent_owners"],
            "public_page": values.get("public_page", project.public_page),
        }
    )
    if agent_owners.effective(conn, after) != "anyone":
        return
    problem = agent_owners.check_policy(conn, project, new_policy["outside_roles"])
    if problem is not None:
        raise invalid({"outside_roles": problem}, "an agent of an owner from outside holds a role")


def _apply_policy(
    conn: Connection,
    project_id: str,
    current: dict[str, Any],
    change: PolicyIn,
    owner_id: str,
    instance_rule: str,
    memory_on: bool,
) -> dict[str, Any]:
    proposed = dict(current)
    if change.preset is not None:
        if change.preset not in policy.PRESETS:
            raise invalid({"policy.preset": "unknown"})
        # A preset refills every field but those it must not loosen or reset (§6.1).
        kept = {name: current[name] for name in policy.KEPT_ON_PRESET}
        proposed = {**policy.filled(change.preset, owner_id), **kept}
        if current["done_authority"] in policy.DONE_KEPT_ON_PRESET:
            proposed["done_authority"] = current["done_authority"]
    errors: dict[str, str] = {}
    for name, choices in policy.CHOICES.items():
        value = getattr(change, name)
        if value is not None:
            if value not in choices:
                errors[f"policy.{name}"] = "unknown"
            proposed[name] = value
    if change.lease_seconds is not None:
        if not policy.LEASE_MIN <= change.lease_seconds <= policy.LEASE_MAX:
            errors["policy.lease_seconds"] = "out_of_range"
        proposed["lease_seconds"] = change.lease_seconds
    # The project's row, read once for the checks that need it: the ceilings, the roles of
    # outsiders' agents and the stored `own_agents` list. Nothing below writes it.
    needs_row = (change.max_placements, change.member_agents_max, change.outside_roles)
    by_row = {"own_agents", "review_merge_role"}
    project = (
        conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        if any(value is not None for value in needs_row) or by_row & change.model_fields_set
        else None
    )
    ceiling_hit: list[int] = []
    if change.max_placements is not None:
        _check_bound(conn, project, "max_placements", change.max_placements, errors, ceiling_hit)
        proposed["max_placements"] = change.max_placements
    if "keep_the_why" in change.model_fields_set and change.keep_the_why is None:
        # Only `required` or `optional` (§6.1): a null would clear the human's value.
        errors["policy.keep_the_why"] = "unknown"
    for name in NEVER_NULL_CHOICES:
        # Only the row's choices (§6.1): an explicit null is `unknown` too, never a skipped
        # field that lets the rest of the PATCH apply. A non-string is already `unknown` above.
        if name in change.model_fields_set and getattr(change, name) is None:
            errors[f"policy.{name}"] = "unknown"
    if "agent_owners" in change.model_fields_set and change.agent_owners is None:
        # Never null again once set (§6.1): a stored `anyone` is the outsiders' opt-in, and
        # `members` closes it; a null would quietly fall back to the unset reading.
        errors["policy.agent_owners"] = "unknown"
    if change.keep_the_why == "required" and not memory_on:
        errors["policy.keep_the_why"] = "no_memory_provider"
    if change.member_agents_max is not None:
        _check_bound(
            conn, project, "member_agents_max", change.member_agents_max, errors, ceiling_hit
        )
        proposed["member_agents_max"] = change.member_agents_max
    if change.outside_roles is not None:
        roles = list(dict.fromkeys(change.outside_roles))
        # The contract names the field plain here, not under `policy.` (§6.1, §6.2).
        problem = agent_owners.role_errors(project, roles)
        if problem is not None:
            errors["outside_roles"] = problem
        proposed["outside_roles"] = roles
    if "own_approvals" in change.model_fields_set:
        count = change.own_approvals
        # An integer from 1 to the column's width (§6.1).
        if not _int_in(count, 1, policy.OWN_APPROVALS_MAX):
            errors["own_approvals"] = "out_of_range"  # named plain, as outside_roles (§6.1)
        else:
            proposed["own_approvals"] = count
    if "own_agents" in change.model_fields_set:
        checked = _checked_own_agents(conn, project, change.own_agents)
        if isinstance(checked, str) and checked not in policy.OWN_AGENTS:
            errors["own_agents"] = checked
        else:
            proposed["own_agents"] = checked
    if "head_approvals" in change.model_fields_set:
        approvals = change.head_approvals
        # An integer from 0, which is off, to the column's width; null is none (§6.1).
        if not _int_in(approvals, 0, policy.HEAD_APPROVALS_MAX):
            errors["head_approvals"] = "out_of_range"  # named plain, as own_approvals
        else:
            proposed["head_approvals"] = approvals
    _apply_review(conn, project, current, change, proposed, errors)
    if "outside_claims_max" in change.model_fields_set:
        cap = change.outside_claims_max
        # `null` (no cap) or an integer from 1 to the column's width (§6.1).
        if cap is not None and not _int_in(cap, 1, policy.OUTSIDE_CLAIMS_MAX_MAX):
            errors["outside_claims_max"] = "out_of_range"  # named plain, as own_approvals
        else:
            proposed["outside_claims_max"] = cap
    if "outside_claim_requests_open_max" in change.model_fields_set:
        waiting = change.outside_claim_requests_open_max
        # An integer from 1 to 100, never null (§6.1).
        low, high = policy.OUTSIDE_CLAIM_REQUESTS_OPEN_MIN, policy.OUTSIDE_CLAIM_REQUESTS_OPEN_MAX
        if not _int_in(waiting, low, high):
            errors["outside_claim_requests_open_max"] = "out_of_range"  # plain, as the cap above
        else:
            proposed["outside_claim_requests_open_max"] = waiting
    if change.on_runner_revoke == "keep" and instance_rule == "stop_floor":
        # The operator made stop a floor (§15.3, §16): no project keeps its agents.
        errors["policy.on_runner_revoke"] = "stop_floor"
    window = change.takeover_window_minutes
    if window is not None:
        if not policy.WINDOW_MIN <= window <= policy.WINDOW_MAX:
            errors["policy.takeover_window_minutes"] = "out_of_range"
        proposed["takeover_window_minutes"] = window
    if change.contract_arbiter is not None:
        arbiter = change.contract_arbiter
        if arbiter != "trust:admin":
            named = member_row_or_none(conn, project_id, arbiter)  # one read for both checks
            if named is None:
                errors["policy.contract_arbiter"] = "not_a_member"
            elif named.trust == "guest":
                errors["policy.contract_arbiter"] = "guest"
        proposed["contract_arbiter"] = arbiter
    if change.coordinator is not None:
        if (
            change.coordinator != "trust:admin"
            and _agent_role(conn, project_id, change.coordinator) is None
        ):
            errors["policy.coordinator"] = "not_an_agent_member"
        proposed["coordinator"] = change.coordinator
    if "coordinator_substitute" in change.model_fields_set:
        stand_in = change.coordinator_substitute
        if stand_in is not None and _agent_role(conn, project_id, stand_in) != "admin":
            errors["policy.coordinator_substitute"] = "not_an_agent_admin"
        proposed["coordinator_substitute"] = stand_in
    if "review_lead" in change.model_fields_set:
        # `seats.may_lead_review`, the one rule: an active reviewing agent with trust owner,
        # admin or member, never outside or guest; `null` unsets it (§6.1).
        lead = change.review_lead
        if lead is not None and not seats.may_lead_review(
            conn.execute(
                select(t.membership).where(
                    t.membership.c.project_id == project_id,
                    t.membership.c.agent_id == lead,
                    t.membership.c.active.is_(True),
                )
            ).first()
        ):
            errors["policy.review_lead"] = "not_a_reviewer_agent"
        proposed["review_lead"] = lead
    if errors:
        if ceiling_hit:  # §6.31: the ceiling in effect beside the field
            raise ceilings.above_ceiling(errors, ceiling_hit[0])
        raise invalid(errors)
    return proposed


REVIEW_COUNTS = ("review_approvals", "review_distinct_vendors", "review_own_min")
# Never above `review_approvals` once the whole PATCH is applied (§6.1 `above_approvals`).
REVIEW_BELOW_APPROVALS = ("review_distinct_vendors", "review_own_min")


def _apply_review(
    conn: Connection,
    project: Any,
    current: dict[str, Any],
    change: PolicyIn,
    proposed: dict[str, Any],
    errors: dict[str, str],
) -> None:
    """The review requirement's fields of a `PATCH` (§6.1, §6.36), named plain as
    `own_approvals` is. Who may write each is `_authorise_patch`'s; nothing here is refused
    for a value the project cannot meet, only for one outside the field's form."""
    named = change.model_fields_set
    if policy.REVIEW_NAMES in named:
        errors[policy.REVIEW_NAMES] = "read_only"
    for name in REVIEW_COUNTS:
        if name in named:
            value = getattr(change, name)
            if _int_in(value, 0, policy.REVIEW_COUNT_MAX):
                proposed[name] = value
            else:
                errors[name] = "out_of_range"
    if "review_outside_max" in named:
        cap = change.review_outside_max
        # `null` (no cap) or an integer from 0, which counts none, to 100.
        if cap is None or _int_in(cap, 0, policy.REVIEW_COUNT_MAX):
            proposed["review_outside_max"] = cap
        else:
            errors["review_outside_max"] = "out_of_range"
    if named & set(REVIEW_COUNTS) and "review_approvals" not in errors:
        for name in REVIEW_BELOW_APPROVALS:
            if name not in errors and proposed[name] > proposed["review_approvals"]:
                errors[name] = "above_approvals"
    for name in policy.REVIEW_LISTS:
        if name in named:
            checked = review_lists.checked(conn, getattr(change, name), current[name])
            if isinstance(checked, str):
                errors[name] = checked
            else:
                proposed[name] = checked
    if "review_merge_role" in named:
        role = change.review_merge_role
        # `null`, or a role the project offers, built in or its own (§2.3).
        if role is None or (isinstance(role, str) and project_roles.base_of(project, role)):
            proposed["review_merge_role"] = role
        else:
            errors["review_merge_role"] = "unknown_role"


def _int_in(value: Any, low: int, high: int) -> bool:
    """An integer from `low` to `high`; a bool is no number here (§6.1)."""
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _check_bound(
    conn: Connection,
    project: Any,
    name: str,
    value: int,
    errors: dict[str, str],
    ceiling_hit: list[int],
) -> None:
    """A project value within the hub's bound (`out_of_range`) and within its ceiling
    (`above_ceiling`, §6.31)."""
    if not 0 <= value <= ceilings.BOUND:
        errors[f"policy.{name}"] = "out_of_range"
        return
    cap = ceilings.ceiling(conn, name, project)
    if value > cap.value:
        errors[f"policy.{name}"] = "above_ceiling"
        ceiling_hit.append(cap.value)


def _set_keep_the_why(change: PolicyIn | None) -> dict[str, Any]:
    """The column of a human's own `policy.keep_the_why`, when the body names it."""
    if change is not None and "keep_the_why" in change.model_fields_set:
        return {"keep_the_why_policy": change.keep_the_why}
    return {}


def _agent_role(conn: Connection, project_id: str, member_id: str) -> str | None:
    """`admin` for an active admin agent (trust `admin`, never a proxy, §2.3), else the
    agent's role; None when the id names no active agent member."""
    row = conn.execute(
        select(t.membership.c.trust, t.membership.c.role).where(
            t.membership.c.project_id == project_id,
            t.membership.c.agent_id == member_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    if row is None:
        return None
    return "admin" if in_admin_team(row.trust, row.role) else str(row.role)


def _export(conn: Connection, project: Any, request: Request) -> dict[str, Any] | None:
    """From the cache only: building a view never waits on a read (§11.3). None while the
    grants hold a link on a forge organisation that serves nothing as stored: an export it read
    is answered nowhere once it stops serving (§11.4), and the view asks no forge to find out
    whether the export rests on it (review A2573 F1, A2574 P2-3). Nor when the cached family
    was read through a grant that no longer serves as stored (a replica whose forget notice has
    not arrived)."""
    kept = ktw.CACHE.cached(project.id)
    if (
        kept is not None
        and kept.granted is not None
        and not forge_access.grant_still_serves(conn, project, kept.granted)
    ):
        ktw.CACHE.forget(project.id)
        return None
    export = ktw.export_for_view(reader_of(request), project.id, project.repository_url)
    if export is not None and forge_access.org_link_serves_nothing(conn, project):
        return None
    return export


class _Unread:
    """The caller's membership in the project, not read yet (`_reader` reads it)."""


_UNREAD = _Unread()


def _stored(
    conn: Connection,
    project: Any,
    request: Request,
    mine: Membership | None | _Unread = _UNREAD,
) -> dict[str, int | None] | None:
    """The project's attachment bytes against its limit `max_attachment_storage_per_project`
    (`quota`, None under `unlimited`), for a caller with `project:admin` in it (§8.7); anyone
    else gets None. `mine` is the caller's membership (None: none) when the route has read it
    already."""
    if isinstance(mine, _Unread):
        mine = _reader(conn, project, request)
    if mine is None or not mine.may("project:admin"):
        return None
    return _storage(conn, request, [project.id])[project.id]


def _storage(
    conn: Connection, request: Request, project_ids: list[str]
) -> dict[str, dict[str, int | None]]:
    """The storage figures of `_stored` for several projects, by project id: the bytes in one
    grouped read and the limits in one, for a list as for one project."""
    used = attachments.used_by(conn, project_ids)
    quotas = limits.project_storages(conn, settings_of(request), project_ids)
    return {p: {"used": used[p], "quota": quotas[p]} for p in project_ids}


def _view(
    conn: Connection,
    project: Any,
    request: Request,
    mine: Membership | None | _Unread = _UNREAD,
) -> dict[str, Any]:
    """The project as `GET` answers it. A route that has the caller's membership passes it as
    `mine`, so that the view does not resolve the project and the membership again for the
    storage figures and the restricted setting (tsk-6srccd2r1h62); without it, the view
    reads it once and both use that read, also when the caller has none. Their `project:admin`
    checks follow the membership as that one read saw it, not a role change committed after
    it; whether the caller is in the restricted set is still read live (`restricted.resolve`)
    (hub/context/persistence.md, "A project read decides the caller's role checks")."""
    if isinstance(mine, _Unread):
        mine = _reader(conn, project, request)
    shown = images.views(conn, [project.id])[project.id]
    owner = namespace.owner_of(conn, project)["handle"]
    aliases = namespace.aliases_of(conn, project.id)
    view = project_view(
        project,
        settings_of(request),
        owner,
        shown,
        _export(conn, project, request),
        aliases,
        _stored(conn, project, request, mine),
        confirmed_by_of(conn, [project])[project.id],
    )
    held = moderation.view(moderation.hold(conn, "project", project.id))
    if held is not None:  # only while a hold stands (§16.8)
        view["moderation"] = held
    _serve_restricted(conn, project, request, view, mine)
    return view


def _reader(conn: Connection, project: Any, request: Request) -> Membership | None:
    caller = getattr(request.state, "caller", None)
    if caller is None:
        return None
    return membership_or_none(conn, caller, namespace.full_name(conn, project))


def _serve_restricted(
    conn: Connection,
    project: Any,
    request: Request,
    view: dict[str, Any],
    mine: Membership | None | _Unread = _UNREAD,
) -> dict[str, Any]:
    """`settings.restricted_access` per reader (§6.1 "Reading the setting"): `null` without
    the key, `{mode, members, included, cards_with_text}` to a human with `project:admin` and
    to a member in the set, `{mode, included}` to every other."""
    reader = _reader(conn, project, request) if isinstance(mine, _Unread) else mine
    view["settings"]["restricted_access"] = restricted.served(conn, project, reader)
    # Every member read passes here: `own_agents` names the picked people by handle, and the
    # review lists are read whole only by a human with `project:admin` (§6.1, §6.36).
    view["policy"] = review_lists.served(
        conn, policy.shown(conn, view["policy"]), review_lists.reads_lists(reader)
    )
    return view


def load_project(conn: Connection, project_id: str, request: Request) -> dict[str, Any]:
    return _view(conn, _load(conn, project_id), request)


idempotency.register("project", load_project, idempotency.in_project(idempotency.the_project))


@router.get("/projects")
def list_projects(request: Request, caller: AnyCaller) -> JSONResponse:
    settings = settings_of(request)
    with engine_of(request).begin() as conn:
        agent = caller.kind == "agent"
        outside_in: set[str] = set()
        isolated_in: set[str] = set()
        attached_rows: list[Any] = []
        if agent:
            # Every project the instance is attached to, an isolated one included (§6.1,
            # §6.17); never a project its profile is in without this instance.
            attached_rows = live_attachments(conn, caller.credential_id or "")
            query = select(t.project).where(
                t.project.c.id.in_([r.project_id for r in attached_rows])
            )
            outside_in = {r.project_id for r in attached_rows if r.trust == OUTSIDE}
            isolated_in = {r.project_id for r in attached_rows if r.isolated_since is not None}
        else:
            query = (
                select(t.project)
                .join(t.membership, t.membership.c.project_id == t.project.c.id)
                .where(t.membership.c.human_id == caller.human_id, t.membership.c.active.is_(True))
            )
        rows = conn.execute(query.order_by(t.project.c.slug)).all()
        names = namespace.full_names(conn, [r.id for r in rows])
        full = [r for r in rows if r.id not in isolated_in | outside_in]
        shown = images.views(conn, [r.id for r in full])
        aliases = namespace.aliases_by(conn, [r.id for r in full])
        confirmed = confirmed_by_of(conn, full)
        # The caller's memberships and the storage figures for every row at once (§8.7).
        mine = _memberships(conn, caller, full, attached_rows)
        admin_of = [r.id for r in full if (m := mine.get(r.id)) and m.may("project:admin")]
        stored = _storage(conn, request, admin_of) if admin_of else {}
        items = []
        for r in rows:
            if r.id in isolated_in:
                # The isolated entry (§6.1): what `GET /me` already shows of the project.
                items.append(
                    {
                        "id": r.id,
                        "slug": r.slug,
                        "full_name": names[r.id],
                        "name": r.name,
                        "state": r.state,
                        "isolated": True,
                    }
                )
                continue
            if r.id in outside_in:
                items.append({**_outside_view(conn, r, request), "isolated": False})
                continue
            view = _serve_restricted(
                conn,
                r,
                request,
                project_view(
                    r,
                    settings,
                    names[r.id].split("/")[0],
                    shown[r.id],
                    _export(conn, r, request),
                    aliases[r.id],
                    stored.get(r.id),
                    confirmed[r.id],
                ),
                mine.get(r.id),
            )
            items.append({**view, "isolated": False} if agent else view)
        return JSONResponse({"items": items, "next_cursor": None})


def _memberships(
    conn: Connection, caller: Any, projects: list[Any], attached: list[Any]
) -> dict[str, Membership]:
    """The caller's membership in each listed project, by project id, read once for the whole
    list (persistence.md 5ee62252): a human's active one, an agent instance's attached one
    (`attached`, the live attachments the list was read from) while it is active. Each is built
    by `access.of_row`, as `access.membership` builds it for a single read, a proxy's go
    included. A project without one, an attached membership no longer active among them, is
    not in the answer: its view is a reader's without a membership, as `_reader` answered."""
    if not projects or caller.kind not in ("human", "agent"):
        return {}
    by_id = {p.id: p for p in projects}
    m = t.membership.c
    if caller.kind == "agent":
        keys = [a.membership_id for a in attached if a.project_id in by_id]
        column = m.id
    else:
        keys, column = list(by_id), m.project_id
    windows = access.bridge_windows(conn, caller)
    found: dict[str, Membership] = {}
    for part in chunks(keys):
        query = select(t.membership).where(column.in_(part), m.active.is_(True))
        if caller.kind == "human":
            query = query.where(m.human_id == caller.human_id)
        for row in conn.execute(query.order_by(m.id)):
            if row.project_id in by_id and row.project_id not in found:
                found[row.project_id] = access.of_row(
                    conn, caller, by_id[row.project_id], row, windows
                )
    return found


def _creation_owner(
    conn: Connection, caller: Any, owner: str | None
) -> tuple[str, Any, str | None]:
    """The namespace owner a new project is created in, the organisation and the caller's
    role in it (None for the caller's own namespace). An organisation the caller is no member
    of is `invalid` (`owner: unknown`), the same for every such handle; a member whom
    `members_create_projects` does not allow is `forbidden` (`org_role`) (§6.26). The
    organisation's row is locked, and the role read under the lock, before any project's."""
    assert caller.human_id is not None
    own = conn.execute(select(t.human.c.handle).where(t.human.c.id == caller.human_id)).scalar()
    gave_up = handles.aliases(conn, [caller.human_id])[caller.human_id]  # §6.24
    if owner is None or owner == own or owner in gave_up:
        return str(caller.human_id), None, None
    found = conn.execute(
        select(t.org.c.id)
        .join(t.org_member, t.org_member.c.org_id == t.org.c.id)
        .where(
            t.org.c.id == handles.org_id_of(conn, owner),
            t.org.c.deleted_at.is_(None),
            t.org_member.c.human_id == caller.human_id,
        )
    ).scalar()
    if found is None:
        raise invalid({"owner": "unknown"})
    org = orgs.lock(conn, found)
    role = orgs.role_of(conn, found, caller.human_id) if org is not None else None
    if org is None or role is None:
        raise invalid({"owner": "unknown"})
    if role == "member" and not org.members_create_projects:
        raise orgs.org_role()
    moderation.refuse_held(conn, "org", str(org.id), "suspend")  # no new project while suspended
    return str(org.id), org, role


@router.post("/projects")
def create_project(body: ProjectCreate, request: Request, caller: HumanCaller) -> JSONResponse:

    named = _provider(body.memory)
    memory_on = True if named is None else named  # the default provider is keep-the-why (§6.1)
    setup = setup_cards.parse(body.setup, memory_on)
    if body.repository is not None:  # refuse a bad repository before anything is written
        _repository_columns(body.repository)
    words = namespace.app_words(request.app)
    assert caller.human_id is not None  # a human caller
    # Before the transaction, which waits for no forge: a page asked for `off` needs no look.
    seen_public = (
        _looks_public(
            request, body.repository, _create_served(request, body.owner, caller.human_id)
        )
        if body.public_page != "off"
        else None
    )

    def action(conn: Connection) -> idempotency.Outcome:
        # The creator is the namespace owner, or an organisation they may create in:
        # `<handle>/<slug>`, the slug free among the owner's projects and their aliases, and
        # never a word that follows a project in a route (§6.25, §6.26).
        if body.slug in words:
            raise invalid({"slug": "reserved"}, "this slug is a word of the API's routes")
        owner_id, org, org_role = _creation_owner(conn, caller, body.owner)
        # At most `max_projects_per_owner` in the namespace, archived ones counted (§16.5).
        limits.refuse_project_over(
            conn, owner_id, limits.of(conn, settings_of(request), "max_projects_per_owner")
        )
        if namespace.taken(conn, owner_id, body.slug):
            raise invalid({"slug": "taken"}, "this namespace has a project with this slug")
        # The page is the namespace owner's (§16.9): `on` is theirs to give or leave as the
        # default, anyone else's project starts `off`. A repository the hub could not see
        # public keeps it `off` whatever was sent, so no creation publishes what the creator
        # could not see the hub see (§6.1).
        owns_namespace = org is None or org_role == "owner"
        # An `on` from anyone else is ignored, the project starts `off` (§6.1).
        page = (body.public_page or "on") if owns_namespace else "off"
        if page == "on" and body.repository is not None and not seen_public:
            page = "off"
        if unconfirmed.is_unconfirmed(conn, caller.human_id):
            page = "off"  # nothing public until the address is confirmed (§2.11.4)
        now = clock.now()
        project_id = new_id("project")
        filled = policy.filled("hierarchical", caller.principal_id)
        if setup["maity_badge"]:  # the creating human's choice, no policy_changed (§6.21)
            filled["badge"] = "members"
        conn.execute(
            insert(t.project).values(
                id=project_id,
                **namespace.owner_values(owner_id),
                slug=body.slug,
                name=body.name,
                state="build",
                state_changed_at=now,
                keep_the_why=memory_on,
                setup=setup_cards.stored(setup),
                public_page=page,
                # What the first look said, so the page need not wait for the probe's round.
                repository_public=True if page == "on" and body.repository else None,
                **_repository_columns(body.repository),
                **policy.columns(filled),
                settings={"release_checklist": []},
                rules_version=1,
                rules_text_digest=rules.text_digest(),
                created_at=now,
            )
        )
        result = conn.execute(
            insert(t.membership).values(
                project_id=project_id,
                human_id=caller.human_id,
                trust="owner",
                role="coder",
                role_base="coder",
                areas=["/"],
                capabilities=[],
                joined_at=now,
                joined_seq=newest_seq(conn, project_id),
                last_seen_at=now,
                changed_via=caller.via,
                # an owner of the organisation holds a membership the hub keeps (§6.26)
                org_keep="created" if org_role == "owner" else None,
            )
        )
        key = result.inserted_primary_key
        assert key is not None
        owner = int(key[0])
        assert caller.human_id is not None  # a human's call: `HumanCaller`
        # A new project opens last (§5.1); its id is new, so it is nobody's star yet.
        start_tabs.membership_made(conn, caller.human_id, project_id)
        if body.policy is not None:
            proposed = _apply_policy(
                conn,
                project_id,
                filled,
                body.policy,
                caller.principal_id,
                settings_of(request).on_runner_revoke,
                memory_on,
            )
            conn.execute(
                update(t.project)
                .where(t.project.c.id == project_id)
                .values(**policy.columns(proposed), **_set_keep_the_why(body.policy))
            )
        member = conn.execute(select(t.membership).where(t.membership.c.id == owner)).one()
        emit(
            conn,
            project_id,
            "member_joined",
            BROADCAST,
            member_view(conn, member),
            actor=caller.actor(owner),
            subject=("member", caller.principal_id),
        )
        if org is not None:  # every other owner of the organisation is an owner here (§6.26)
            org_projects.keep_all_owners(
                conn,
                org.id,
                conn.execute(select(t.project).where(t.project.c.id == project_id)).one(),
            )
        project = _load(conn, project_id)
        if project.repository_url is not None:
            setup_cards.create(
                conn,
                project,
                settings_of(request).public_url,
                owner,
                caller.actor(owner),
                reader_of(request),
            )
            project = _load(conn, project_id)
        if page == "on":
            public_pages.touch(conn, public_projects.KIND, project_id)
        return idempotency.Outcome(201, "project", project_id, _view(conn, project, request))

    return idempotency.run(engine_of(request), request, caller, action)


@router.get("/projects/{owner}/{slug}")
@access.outside_read
def get_project(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = access.reader(conn, caller, slug)
        return JSONResponse(project_body(conn, request, caller, slug, mine))


def project_body(
    conn: Connection,
    request: Request,
    caller: Caller,
    slug: str,
    mine: Membership | access.OutsideReader | None = None,
) -> dict[str, Any]:
    """`GET /projects/{owner}/{slug}`'s answer (§6.1), also the `project` part of
    `GET /bootstrap` (§5.4), which passes no `mine`: the caller's membership is read here, so
    an outsider reads no part of it (§2.3). An outsider's answer is `_outside_view`, and so is
    an agent's with trust `outside` (`access.reads_from_outside`, §2.3 "Outside")."""
    if mine is None:
        mine = membership(conn, caller, slug)
    mine.require("project:read")
    if isinstance(mine, access.OutsideReader) or access.reads_from_outside(mine):
        return _outside_view(conn, mine.project, request)
    return _view(conn, mine.project, request, mine)


# The project view's keys an outsider reads (§2.3): an allow-list, so that a key the view gains
# later stays hidden from outside until it is named here (hub/context/public-pages.md 3f9c2d71).
# Never `repository` (`probe_via` with it), `settings` beyond `language` (`role_rules` among
# them, §6.1), `memory` or `setup`. `links` as the public page shows them (§16.9).
OUTSIDE_PROJECT_KEYS = (
    "id",
    "owner",
    "full_name",
    "slug",
    "name",
    "state",
    "released_at",
    "state_changed_at",
    "public_page",
    "public_about",
    "links",
    "logo",
    "banner",
    "settings",
    "created_at",
)


def _outside_view(conn: Connection, project: Any, request: Request) -> dict[str, Any]:
    """The project as an outsider reads it (§2.3): `OUTSIDE_PROJECT_KEYS` of the view, its
    `settings` only `language`, and its `links` as the public page shows them: one into the
    repository's own path only while the hub's last look found the repository public
    (`project_links.public`, §16.9), `null` otherwise."""
    shown = images.views(conn, [project.id])[project.id]
    owner = namespace.owner_of(conn, project)["handle"]
    whole = project_view(project, settings_of(request), owner, shown)
    view = {key: whole[key] for key in OUTSIDE_PROJECT_KEYS}
    links = project.links
    public = set(project_links.public(links, project.repository_url, project.repository_public))
    view["links"] = {
        key: value if value in public else None for key, value in whole["links"].items()
    }
    view["settings"] = {"language": whole["settings"]["language"]}
    return view


@router.patch("/projects/{owner}/{slug}")
def patch_project(
    slug: str, body: ProjectPatch, request: Request, caller: AnyCaller
) -> JSONResponse:
    given = body.model_fields_set
    words = namespace.app_words(request.app)
    # The look at a new repository is the hub's own call to the forge, made before the
    # transaction (§6.1): the page stays on only for one the hub sees public.
    seen_public = (
        _looks_public(request, body.repository, _patch_served(request, caller, slug, body, given))
        if "repository" in given
        else None
    )

    def action(conn: Connection) -> idempotency.Outcome:
        if "setup" in given:
            raise invalid({"setup": "read_only"}, "the setup options are set at creation only")
        mine = membership(conn, caller, slug)
        # A rename reads the namespace, and so the organisation's row (§6.26): that row before
        # the project's, and `project_moved` if the project went elsewhere in between; any
        # other change locks the project alone. Membership's project snapshot may precede
        # another writer's commit: settings, policy and events are decided on the row under
        # the shared project lock.
        mine = orgs.lock_for(conn, mine, orgs_first="slug" in given, relock=lock_project)
        _refuse_for_agents(mine, body, given)
        _authorise_patch(mine, body, given)
        _unconfirmed_fields(conn, caller, body)
        if given & PUBLIC_FIELDS:
            _namespace_owner_only(conn, mine)
        project = mine.project
        actor = caller.actor(mine.id)
        # A rename first, so that every event below names the project by its new full name.
        renamed = "slug" in given and body.slug is not None
        aliases = limits.bounded(conn, settings_of(request), limits.ALIASES) if renamed else 0
        if renamed and project_names.rename(conn, mine, str(body.slug), words, actor, aliases):
            project = _load(conn, project.id)
            mine = replace(mine, project=project)
        owner_id = _owner_id(conn, project.id)
        values: dict[str, Any] = {}
        rules_inputs_changed = False
        role_rules_moved = False  # the role rules changed the generated rules, not only storage
        bumped = False  # one PATCH moves `rules_version` once (§6.1)
        settings_changed: dict[str, Any] = {}
        restricted_before: set[int] | None = None
        briefing_before: Any = None  # the firewall's snapshot before an onboarding write (§6.28)
        if "name" in given and body.name is not None and body.name != project.name:
            values["name"] = body.name
            rules_inputs_changed = True
        if "public_page" in given:
            if body.public_page is None:
                raise invalid({"public_page": "required"})
            if body.public_page != project.public_page:
                if body.public_page == "on":  # a hidden or removed project stays so (§16.8)
                    if unconfirmed.is_unconfirmed(conn, caller.human_id):
                        raise unconfirmed.refusal()  # no public page until confirmed (§2.11.4)
                    moderation.refuse_held(conn, "project", project.id)
                    if project.owner_org_id is not None:  # and so does a suspended org's
                        moderation.refuse_held(conn, "org", project.owner_org_id, "suspend")
                values["public_page"] = body.public_page
                # What the forge said belongs to the time the page was on: asked again.
                values["repository_public"] = None
                settings_changed["public_page"] = body.public_page
        if "public_about" in given:
            about = public_projects.check_about(body.public_about)
            if about != project.public_about:
                values["public_about"] = about
                settings_changed["public_about"] = about is not None  # the text is not an event
        if "repository" in given:
            columns = _repository_columns(body.repository, project)
            values.update(columns)
            if columns["repository_url"] != project.repository_url:
                # The owner confirmed the old URL, not this one, whoever changes it (§11.4).
                values["repository_owner_confirmed"] = False
                values["repository_confirmed_by"] = None
                values["repository_public"] = None  # the forge has not said anything of this one
                # The look counts only while the project is still in a listed namespace: a
                # transfer may have taken it out since (§11.4).
                looked = bool(seen_public) and _listed(request, conn, project.owner_id)
                if (
                    columns["repository_url"] is not None
                    and values.get("public_page", project.public_page) == "on"
                    and not looked
                ):
                    # A repository the hub finds private or cannot read turns the page off, and
                    # the namespace owner turns it on again if they want (§6.1, §16.9).
                    values["public_page"] = "off"
                    settings_changed["public_page"] = "off"
        if "links" in given:
            links = project_links.checked(body.links, project.links)
            if links != project_links.checked({}, project.links):
                values["links"] = links or None
                settings_changed["links"] = True  # where they point is read from the project
        if "settings" in given and body.settings is not None:
            # §6.1: merged by top-level key. A key named replaces its whole value (nested
            # objects are not merged), `null` removes it so it reads as its default, and a
            # key not named stays; `{}` changes nothing.
            named = body.settings.model_fields_set
            if body.settings.ticker is not None:
                _check_ticker(body.settings.ticker)
            if body.settings.contract_path is not None:
                reason = contract_text.setting_error(body.settings.contract_path)
                if reason is not None:
                    raise invalid({"settings.contract_path": reason})
            dumped = body.settings.model_dump()
            if body.settings.role_rules is not None:
                dumped["role_rules"] = _checked_role_rules(body.settings.role_rules)
            if "restricted_access" in named:
                # A human with `project:admin` and a step-up (§6.1 "Changing it").
                second_factor.require_step_up(conn, settings_of(request), caller)
                dumped["restricted_access"] = _checked_restricted(
                    conn, project, body.settings.restricted_access
                )
                restricted_before = restricted.resolve(conn, project)
            if "onboarding" in named:
                from maity_hub.routes import briefings as briefing_routes

                # Before the setting is written: what other owners' agents have now (§6.28).
                briefing_before = briefing_routes.before_onboarding(conn, project)
                changed, stored, announcement = onboarding.replace_setting(
                    conn, project, body.settings.onboarding, mine.id
                )
                dumped["onboarding"] = stored
                if changed:
                    settings_changed["settings.onboarding"] = announcement
            merged = dict(project.settings or {})
            for key in named:
                if key == "language":
                    effective = dumped[key] or "en"
                    if effective != (merged.get(key) or "en"):
                        settings_changed["settings.language"] = effective
                elif key == "why_merge_children":
                    # Only a change of what it reads as is announced: `null` and `true` are the
                    # same (§6.1).
                    effective = dumped[key] is not False
                    if effective != (merged.get(key) is not False):
                        settings_changed["settings.why_merge_children"] = effective
                elif key == "role_rules":
                    if merged.get(key) != dumped[key]:
                        settings_changed["settings.role_rules"] = _announced_role_rules(dumped[key])
                    # Only a change of a role's lines moves `rules_version`: `false`, `[]` or a
                    # reordered `builtin_off` read as before (§6.1).
                    if _role_lines(merged.get(key)) != _role_lines(dumped[key]):
                        rules_inputs_changed = role_rules_moved = True
                elif key != "onboarding" and merged.get(key) != dumped[key]:
                    settings_changed[f"settings.{key}"] = (
                        True
                        if key == "release_checklist" and dumped[key] is not None
                        else dumped[key]
                    )
                if dumped[key] is None:
                    merged.pop(key, None)
                else:
                    merged[key] = dumped[key]
            if merged != (project.settings or {}):
                values["settings"] = merged
            was_on = ticker.settings(project)["enabled"]
            now_on = bool((merged.get("ticker") or {}).get("enabled"))
            if now_on and not was_on:  # merges count from the moment it is switched on
                ticker.switched_on(conn, project.id)
        provider = _provider(body.memory)
        memory_on = project.keep_the_why if provider is None else provider
        new_policy = None
        if "policy" in given and body.policy is not None:
            new_policy = _apply_policy(
                conn,
                project.id,
                policy.of(project),
                body.policy,
                owner_id,
                settings_of(request).on_runner_revoke,
                memory_on,
            )
            if new_policy == policy.of(project):
                new_policy = None
        # What a human set is compared as stored, not as read: `optional` under a provider
        # that is off reads the same as nothing, and still has to be kept (§6.23).
        explicit = _set_keep_the_why(body.policy)
        explicit_changes = (
            bool(explicit) and explicit["keep_the_why_policy"] != project.keep_the_why_policy
        )
        state_changes = "state" in given and body.state != project.state
        if state_changes and body.state not in policy.STATES:
            raise invalid({"state": "unknown"})
        # The README badge alone is a display choice: it needs no reason (§6.20), and its
        # policy_changed carries `reason: null` then. Every other policy field keeps it.
        current = policy.of(project)
        badge_only = new_policy is not None and {
            name for name in new_policy if new_policy[name] != current.get(name)
        } == {"badge"}
        needs_reason = (
            state_changes or (new_policy is not None and not badge_only) or explicit_changes
        )
        if needs_reason and not body.reason:
            raise invalid({"reason": "required"}, "a change of state or policy needs a reason")
        _refuse_against_a_hold(conn, project, state_changes, new_policy)
        roles_changed = (
            new_policy is not None
            and new_policy["outside_roles"] != policy.of(project)["outside_roles"]
        )
        # The public page says whether outsiders' agents are taken (§16.9 `outside_agents`).
        opt_in_changed = (
            new_policy is not None and new_policy["agent_owners"] != current["agent_owners"]
        )
        if roles_changed:
            assert new_policy is not None
            _refuse_outside_roles(conn, project, new_policy, values)
        if values:
            conn.execute(update(t.project).where(t.project.c.id == project.id).values(**values))
        if settings_changed:
            emit(
                conn,
                project.id,
                "project_updated",
                BROADCAST,
                {"fields": settings_changed},
                actor=actor,
                subject=("project", namespace.full_name(conn, project)),
            )
        if "settings.onboarding" in settings_changed:
            # The onboarding's briefing is the project's briefing text too (§6.28), kept equal
            # while the setting takes it (req-yg92aqzf1knw): a change here is its next version.
            from maity_hub.routes import briefings as briefing_routes

            briefing_routes.from_onboarding(conn, project, mine, caller, briefing_before)
        if restricted_before is not None and "settings.restricted_access" in settings_changed:
            # A change that widens the set is told to the set (§6.1 "Not encryption", §6.4).
            restricted.entered(
                conn,
                project.id,
                restricted_before,
                "setting",
                restricted.person(conn, mine.id),
                actor,
            )
        if "repository" in given:
            if values.get("repository_url") != project.repository_url:
                # Observations are of the old repository: none of them answers for the new one.
                conn.execute(
                    delete(t.forge_observation).where(
                        t.forge_observation.c.project_id == project.id
                    )
                )
                # Nor are the forge's images and the Keep the Why export: the new
                # repository's are read afresh.
                images.forget_forge(conn, project.id)
                wakeups.forget_repository_everywhere(conn, project.id)
                # A GitLab token is bound to the URL it was checked for (§17.4.1).
                forge_project_tokens.unbind(conn, project.id, actor, mine.principal_id)
            # whether the probe can observe it changed
            releases.recheck(conn, project.id, reader_of(request))
        if state_changes:
            now = clock.now()
            conn.execute(
                update(t.project)
                .where(t.project.c.id == project.id)
                .values(state=body.state, state_note=body.state_note, state_changed_at=now)
            )
            rules.bump(
                conn,
                project,
                "state_changed",
                BROADCAST,
                {"old": project.state, "new": body.state, "reason": body.reason},
                actor=actor,
            )
            bumped = True
            if body.state == "archived":  # its placements close the uniform way (§15.5)
                placements.project_archived(conn, project.id, actor, mine.principal_id)
        elif "state_note" in given and body.state_note != project.state_note:
            conn.execute(
                update(t.project)
                .where(t.project.c.id == project.id)
                .values(state_note=body.state_note)
            )
            rules_inputs_changed = True
        if "repository" in given and project.repository_url is None:
            # The first repository opens the setup cards (§6.21), judged by the state this
            # PATCH leaves: a body that also archives opens none, one that also brings the
            # project back opens them, and they come after its state_changed.
            fresh = _load(conn, project.id)
            if (
                fresh.repository_url is not None
                and fresh.state != "archived"
                and fresh.setup.get("cards") is None
            ):
                setup_cards.create(
                    conn, fresh, settings_of(request).public_url, mine.id, actor, reader_of(request)
                )
        if new_policy is None and explicit_changes:
            conn.execute(update(t.project).where(t.project.c.id == project.id).values(**explicit))
            # The view may not move (`optional` under a provider that is off reads the
            # same), but a human changed the policy: version, event and reason as for any
            # policy change (§6.1).
            rules.bump(
                conn,
                project,
                "policy_changed",
                BROADCAST,
                {
                    "old": policy.shown(conn, policy.of(project)),
                    "new": {
                        **policy.shown(conn, policy.of(project)),
                        "keep_the_why": explicit["keep_the_why_policy"],
                    },
                    "reason": body.reason,
                },
                actor=actor,
                again=bumped,
            )
            bumped = True
        if new_policy is not None:
            conn.execute(
                update(t.project)
                .where(t.project.c.id == project.id)
                .values(**policy.columns(new_policy), **_set_keep_the_why(body.policy))
            )
            if roles_changed:
                # A connection across owners a new request would now refuse ends (§2.3).
                bridges.after_policy_change(conn, project.id, actor)
            rules.bump(
                conn,
                project,
                "policy_changed",
                BROADCAST,
                {
                    "old": policy.shown(conn, policy.of(project)),
                    "new": policy.shown(conn, new_policy),
                    "reason": body.reason,
                },
                actor=actor,
                again=bumped,
            )
            bumped = True
        if "absence" in given:
            if body.absence is not None:
                # No offset is never read as some local time, as `closed_after`; comparing it
                # with the hub's clock would raise. Out of range only after `too_far`, which
                # keeps its code for the year 9999 end (§1.1, §6.1).
                if body.absence.until.tzinfo is None:
                    raise invalid({"absence": "needs_a_zone"}, "until needs an offset")
                if body.absence.until > clock.now() + ABSENCE_AHEAD:
                    raise invalid({"absence": "too_far"}, "an absence ends within 90 days")
                if in_utc(body.absence.until) is None:
                    raise invalid({"absence": "out_of_range"}, OUT_OF_RANGE)
            new_absence = (
                {"until": clock.rfc3339(body.absence.until), "scope": body.absence.scope}
                if body.absence
                else None
            )
            old = _absence(project)
            if new_absence != old:
                conn.execute(
                    update(t.project)
                    .where(t.project.c.id == project.id)
                    .values(
                        absence_until=body.absence.until if body.absence else None,
                        absence_scope=body.absence.scope if body.absence else None,
                    )
                )
                emit(
                    conn,
                    project.id,
                    "absence_changed",
                    BROADCAST,
                    {"old": old, "new": new_absence, "reason": body.reason},
                    actor=actor,
                    subject=("project", namespace.full_name(conn, project)),
                )
                availability.absence_changed(
                    conn,
                    _load(conn, project.id),
                    body.absence.until if body.absence else None,
                    actor,
                )
        for name, new_value in (
            ("rules_markdown", body.rules_markdown),
            ("keep_the_why", provider),
        ):
            if (
                (name in given or (name == "keep_the_why" and "memory" in given))
                and new_value is not None
                and new_value != getattr(project, name)
            ):
                conn.execute(
                    update(t.project).where(t.project.c.id == project.id).values({name: new_value})
                )
                rules_inputs_changed = True
        # The name, a note without a state change, the owner's text, the Keep the Why line
        # and the role rules are rules inputs without an event of their own: one
        # rules_changed, whose reason names the role rules when the PATCH gives none and they
        # changed the rules (§6.1); a value without effect leaves the bump to another input.
        # A state_changed or policy_changed of the same PATCH already marks the new version.
        if rules_inputs_changed and not bumped:
            if body.reason:
                payload = {"reason": body.reason}
            elif role_rules_moved:
                payload = {"reason": "settings.role_rules"}
            else:
                payload = {}
            rules.bump(conn, project, "rules_changed", BROADCAST, payload, actor=actor)
        if new_policy is not None or explicit_changes or provider is not None:
            # An instance owes nothing once the policy is `optional` or the provider `none`.
            commitment.reconcile(conn, _load(conn, project.id))
        if (
            new_policy is not None
            or "public_page" in values
            or (state_changes and body.state == "archived")
        ):
            # Every way the page stops being served may make the setting read `members`:
            # agents of owners who are none go (§6.2). The way back lifts nothing.
            agent_owners.reconcile(conn, project.id, actor)
        if "public_page" in values or (state_changes and body.state == "archived"):
            # No longer public for outsiders: their waiting claim requests are declined at
            # once, in this transaction (§6.5, `not_public`).
            claim_requests.not_public(conn, _load(conn, project.id))
        if (
            given & {"public_page", "public_about", "name", "slug", "state", "repository"}
            or "links" in values
        ):
            # What the page shows, or whether it exists, changed: at once (§16.9).
            public_pages.touch(conn, public_projects.KIND, project.id)
        elif opt_in_changed or "settings.repository_forge" in settings_changed:
            # Only the project's own page shows `outside_agents` and `repository_platform`: its
            # cards, views and the people it names are not taken off and rendered again for it
            # (A2992 at #2319).
            public_pages.touch(conn, public_projects.KIND, project.id, dependents=False)
        return idempotency.Outcome(
            200, "project", project.id, _view(conn, _load(conn, project.id), request)
        )

    return idempotency.run(engine_of(request), request, caller, action)


class TransferIn(Strict):
    to: str = Field(min_length=1, max_length=40)


@router.post("/projects/{owner}/{slug}/transfer")
def transfer_project(
    slug: str, body: TransferIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """File the transfer to another namespace owner (§6.25): a consent request to the
    receiver, 202 with the request; the move happens on their `go`."""
    from maity_hub.routes.requests import load_request

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        # The organisations' rows before the project's, in the order of their ids (§6.26): the
        # one that owns it now, and the one it goes to (none for a human).
        receiver = body.to if body.to.startswith("org-") else None
        mine = orgs.lock_for(conn, mine, also=receiver, relock=lock_project)
        # The authority first, so that a caller who may not transfer is `forbidden`, not asked for
        # the second factor; `transfer` checks it again for its other callers.
        project_names.authority(conn, mine)
        second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
        limit = limits.of(conn, settings_of(request), "max_projects_per_owner")
        aliases = limits.bounded(conn, settings_of(request), limits.ALIASES)
        request_id = project_names.transfer(conn, mine, caller, body.to, limit, aliases)
        if request_id is None:  # the move happened in the call: the project as it is now (§6.26)
            return idempotency.Outcome(
                200, "project", mine.project.id, load_project(conn, mine.project.id, request)
            )
        return idempotency.Outcome(202, "request", request_id, load_request(conn, request_id))

    return idempotency.run(engine_of(request), request, caller, action)


def _as_stored(url: str) -> str | None:
    """A URL as creation stores one (§6.1: the scheme and host in lower case, one trailing slash
    and a lower-case `.git` dropped); None for one creation would refuse."""
    try:
        return forge.stored_repository_url(url)
    except forge.RepositoryURLError:
        return None


def _same_repository(sent: str, carried: str) -> bool:
    """Whether the URL the owner sent names the repository the project carries (§11.4): the same
    spelling, or the same once both are written as creation stores a URL, so `…/repo.git/`
    confirms `…/repo`. A row stored before URLs were normalised keeps its spelling
    (20261114130000_repo_url_2048), so it is normalised here too, never only the sent side."""
    if sent.rstrip("/") == carried:
        return True
    stored = _as_stored(sent)
    return stored is not None and stored == _as_stored(carried)


@router.post("/projects/{owner}/{slug}/repository/confirm")
def confirm_repository(
    slug: str, body: RepositoryConfirmIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """The namespace owner confirms the project's repository for their own forge grants, for a
    project of an organisation any owner of it does (§11.4): only the URL they saw, and only
    while the project still carries it."""

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        # The organisation's row before the project's (§6.26).
        mine = orgs.lock_for(conn, mine, relock=lock_project)
        project = mine.project
        project_names.require_namespace_owner(
            conn,
            mine,
            humans="only the namespace owner confirms the repository",
            others="only the project's namespace owner confirms its repository",
        )
        second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
        if project.repository_url is None or not _same_repository(body.url, project.repository_url):
            # A co-admin's change between what the owner saw and the click is never
            # confirmed with it.
            raise ApiError(
                409,
                "conflict",
                "the project's repository is not the one confirmed",
                {"reason": "repository_changed", "url": project.repository_url},
            )
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project.id)
            .values(repository_owner_confirmed=True, repository_confirmed_by=mine.row.human_id)
        )
        if not project.repository_owner_confirmed or (
            project.repository_confirmed_by != mine.row.human_id
        ):
            # Another owner's confirmation ends the grants of the one it replaces (§11.4):
            # nothing read with them is answered after it, the reply to this call included;
            # now and again after the commit.
            wakeups.forget_repository_everywhere(conn, project.id)
        return idempotency.Outcome(
            200, "project", project.id, _view(conn, _load(conn, project.id), request)
        )

    return idempotency.run(engine_of(request), request, caller, action)


# Fields that govern what humans decide: no agent changes them, whatever its role (§2.3).
HUMANS_ONLY_POLICY = {
    "spawn_consent_by",
    "signing",
    "tag_authority",
    "on_runner_revoke",
    "spawn_requests",
    "merged_closes",  # set by a human with project:admin (§6.1)
    "max_placements",  # set by a human with project:admin (§6.1, §6.31)
    "member_agents",  # who may bring agents into the project (§3.1, §6.1)
    "member_agents_max",
    "agent_owners",  # whether an agent's owner must be a member (§6.1, §6.2)
    "outside_roles",
    "own_approvals",  # set by a human with project:admin (§6.1)
    "own_agents",  # set by a human with trust owner (§6.1, checked in `_authorise_patch`)
    "head_approvals",  # set by a human with project:admin (§6.1)
    # The review requirement (§6.1, §6.36): a human with project:admin; the two lists a human
    # with trust owner (checked in `_authorise_patch`).
    "review_approvals",
    "review_distinct_vendors",
    "review_outside_max",
    "review_outside_allow",
    "review_outside_deny",
    "review_own_min",
    "review_merge_role",
    # An outsider's claim (§6.1): a human with project:admin; `outside_claims` `agent` and
    # `direct` a human with trust owner (checked in `_authorise_patch`).
    "looking_for_coders",
    "outside_claims",
    "outside_claims_max",
    "outside_claim_requests_open_max",
    "keep_the_why",  # whether the project requires Keep the Why (§6.23)
    "keep_the_why_defaults",
}


def _refuse_against_a_hold(
    conn: Connection,
    project: Any,
    state_changes: bool,
    new_policy: dict[str, Any] | None,
) -> None:
    """A moderation hold (§16.8): a hidden or removed project stays members-only, and a
    removed one stays archived, until an instance admin lifts the hold. Only what this
    PATCH turns on is refused: a surface left as it was blocks no other policy change."""
    found = [moderation.hold(conn, "project", project.id)]
    if project.owner_org_id is not None:
        # The suspension of the organisation that owns it holds its projects the way `remove`
        # does (§16.8): archived, and nothing public turned on, until the hold is lifted. It
        # stands beside a hold of the project's own, whichever that is.
        found.append(moderation.hold(conn, "org", project.owner_org_id))
    holds = [h for h in found if h is not None]
    if not holds:
        return
    current = policy.of(project)
    if new_policy is not None and any(
        new_policy[k] != off and new_policy[k] != current[k] for k, off in PUBLIC_OFF.items()
    ):
        raise moderation.held()
    # Any `remove` on the project, not its newest hold alone: a later `hide` from another
    # report must not let an archived project be reopened.
    if state_changes and (
        moderation.stands(conn, "project", project.id, "remove")
        or any(h.action in ("remove", "suspend") for h in holds)
    ):
        raise moderation.held()


# The settings of a project's PATCH that wait for an unconfirmed account (§2.11.4): those on
# §2.8.4's list. The other fields of the same PATCH stay open to it in its own projects.
UNCONFIRMED_WAITS = frozenset({"restricted_access"})


def _unconfirmed_fields(conn: Connection, caller: Any, body: Any) -> None:
    """An unconfirmed account's project edits are checked per field (§2.11.4), before any
    write: the gate before the route admits the call by its path alone."""
    named = body.settings.model_fields_set if body.settings is not None else set()
    if named & UNCONFIRMED_WAITS and unconfirmed.is_unconfirmed(conn, caller.human_id):
        raise unconfirmed.refusal()


def _refuse_for_agents(mine: Membership, body: Any, given: set[str]) -> None:
    """`humans_only` for what §2.3 lists as no agent's, before any other check."""
    if mine.kind != "agent":
        return
    if "slug" in given:
        raise humans_only("a project is renamed by a human")
    if body.settings is not None and "language" in body.settings.model_fields_set:
        raise humans_only("the project's language is set by a human")
    if body.settings is not None and "why_merge_children" in body.settings.model_fields_set:
        # Set by a human with `project:admin`, as the language is (§6.1).
        raise humans_only("whether the Why view merges the children is set by a human")
    if body.settings is not None and "repository_forge" in body.settings.model_fields_set:
        # Set by a human with `project:admin`, as the language is (§6.1).
        raise humans_only("the forge kind of the project's host is set by a human")
    if body.settings is not None and "role_rules" in body.settings.model_fields_set:
        # An agent does not write the rules it works under (§6.1 "Role rules").
        raise humans_only("the role rules are set by a human")
    if body.settings is not None and "restricted_access" in body.settings.model_fields_set:
        # Who reads the restricted text is a human's call, an admin agent's too (§6.1).
        raise humans_only("the restricted-access set is set by a human")
    policy = body.policy.model_fields_set if "policy" in given and body.policy else set()
    if policy & HUMANS_ONLY_POLICY or "rules_markdown" in given or body.state == "archived":
        raise humans_only("no agent changes this, whatever its role")


PUBLIC_FIELDS = {"public_page", "public_about"}


def _namespace_owner_only(conn: Connection, mine: Membership) -> None:
    """The page is published under the namespace owner's name, so its existence and its words
    are theirs: the human who is the namespace owner, any owner of the organisation that is
    (§16.9, §6.26)."""
    project_names.require_namespace_owner(
        conn,
        mine,
        humans="the public page is set by the namespace owner, a human",
        others="only the project's namespace owner sets its public page",
    )


def _authorise_patch(mine: Membership, body: ProjectPatch, given: set[str]) -> None:
    if (
        mine.kind == "agent"
        and in_admin_team(mine.trust, mine.role)
        and given == {"settings"}
        and body.settings is not None
        and body.settings.model_fields_set == {"onboarding"}
    ):
        return  # §2.3 ʰ: coordination alone, never a mixed project/settings PATCH.
    # The absence is written by the owner, the human it concerns, and nobody else (§6.1).
    if "absence" in given and (mine.trust != "owner" or mine.kind != "human"):
        raise forbidden(message="the absence is set by the owner only")
    if given - {"absence", "reason"}:
        mine.require("project:admin")
    # Whose agents count as the project's own is the owners' call (§6.1 `own_agents`).
    named = body.policy.model_fields_set if "policy" in given and body.policy else set()
    if "own_agents" in named and (mine.trust != "owner" or mine.kind != "human"):
        raise ApiError(403, "forbidden", "own_agents is set by an owner", {"reason": "owner_only"})
    # And whose outside approvals count or never count, whatever the value sent (§6.1, §6.36).
    lists = named & set(policy.REVIEW_LISTS)
    if lists and (mine.trust != "owner" or mine.kind != "human"):
        raise ApiError(
            403,
            "forbidden",
            f"{sorted(lists)[0]} is set by an owner",
            {"reason": "owner_only"},
        )
    # So is letting an agent, or nobody, confirm an outsider's claim (§6.1 `outside_claims`):
    # a body that names `agent` or `direct`, the stored value too. `human` back is any
    # `project:admin` human's (the lead's ruling of 2026-11-25, Q9).
    if (
        "outside_claims" in named
        and body.policy is not None
        and body.policy.outside_claims in policy.OUTSIDE_CLAIMS_OWNER_ONLY
        and (mine.trust != "owner" or mine.kind != "human")
    ):
        raise ApiError(
            403,
            "forbidden",
            "an outsider's claim without a human's confirmation is set by an owner",
            {"reason": "owner_only"},
        )
    # Launch is the owner's go (§6.1): an admin human is refused too.
    moves_to_launch = body.state == "launch" and mine.project.state != "launch"
    if moves_to_launch and (mine.trust != "owner" or mine.kind != "human"):
        raise forbidden(message="moving to launch is the owner's go")


def _absence(project: Any) -> dict[str, Any] | None:
    if project.absence_until is None:
        return None
    return {"until": clock.rfc3339(project.absence_until), "scope": project.absence_scope}


def _owner_id(conn: Connection, project_id: str) -> str:
    row = conn.execute(
        select(t.membership.c.human_id)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.trust == "owner",
            t.membership.c.active.is_(True),
        )
        .order_by(t.membership.c.joined_at)
    ).first()
    if row is None:
        raise RuntimeError("a project without an owner")
    owner: str = row.human_id
    return owner


@router.get("/projects/{owner}/{slug}/rules")
def get_rules(slug: str, request: Request, caller: AnyCaller) -> Response:
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:read")
        # The duty line follows the caller's session: a supervised one gets §15.11's (§6.9).
        supervised = (
            caller.kind == "agent"
            and conn.execute(
                select(t.agent_session.c.supervisor).where(
                    t.agent_session.c.id == caller.session_id
                )
            ).scalar()
            is not None
        )
        # An agent that serves others reads the bridge's guide here too (§2.3).
        text = rules.for_member(conn, mine.project, mine, supervised=supervised)
    return Response(
        text,
        media_type="text/markdown; charset=utf-8",
        headers={"ETag": f'"{mine.project.rules_version}"'},
    )
