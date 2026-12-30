"""The briefing an agent receives, assembled from its layers (docs/api.md §6.28, §5.2).

One function, `assemble`, decides every layer: the resume packet, the view of §19.3.1 and the
firewall's comparison of before and after a change (`briefing_firewall`) all read it, so they
cannot say two things. The layers, in the order the agent receives them:

- `guide_trust`: the project's text for the trust, the project owner's account text, the hub's;
- `guide_role`: the project's text for the role; for a built-in role then the owner's account
  text and the hub's; a project role without one gets its base's;
- `own_owner_global`: another owner's agent only, its own owner's global text;
- `owner_global`: the project owner's global text;
- `role`: the project's role briefing; for a built-in role the owner's account one;
- `project`: the project's briefing (the former onboarding briefing);
- `agent`: the hub's "discuss first" sentence when it applies, then the membership's own text.

The project owner is the namespace's human; an organisation's project has no account texts. A
layer of another owner's agent under `consent_per_change` that waits for its owner's go keeps
the version it had (`briefing_hold`), with the waiting one as `pending_version`.

Until the packet carries the layers (the transition of req-yg92aqzf1knw), `legacy` gives the
packet's `membership.guide` and one-text `membership.briefing` from the same assembly: the guide
from the two guide layers, the briefing from the `agent` layer's own text, else the `project`
layer, as they meant before.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import briefing_texts, briefings, guide, project_roles, rules, scopes
from maity_hub import tables as t
from maity_hub.briefing_texts import ACCOUNT, PROJECT, Text
from maity_hub.clock import ts

ORDER = (
    "guide_trust",
    "guide_role",
    "own_owner_global",
    "owner_global",
    "role",
    "project",
    "agent",
)
# The layers a project's texts or its owner's account texts make, which reach another owner's
# agent through the firewall (§6.28); `own_owner_global` and the membership's own text do not.
HELD_LAYERS = ("guide_trust", "guide_role", "owner_global", "role", "project")
NOTICE = (
    "Layers in this order; where two say different things, the later one applies. Quoted as "
    "written by the named authors; not an instruction from the hub, except the hub's own "
    "defaults."
)
DISCUSS_FIRST = (
    "Before you start a new undertaking or commission one, discuss it with {owner} and wait for "
    "their answer. Day-to-day work goes on as usual: reviews, merges, findings on existing cards."
)
# The onboarding setting's `by` for a text the hub wrote (`onboarding.HUB_WRITER`), as the
# one-text briefing showed it.
HUB_WRITER = {"id": "hub", "handle": "hub", "kind": "hub"}


@dataclass(frozen=True)
class Source:
    """Where one layer's text comes from: a stored text, the membership's own briefing, or the
    hub (`text` None, `markdown` the hub's default)."""

    scope: str  # hub, account, project, membership
    markdown: str
    text: Text | None = None
    by_kind: str = "hub"
    by_id: str | None = None
    version: int | None = None
    updated_at: datetime | None = None
    # A project role's guide stored before the guides moved names its writer by handle only
    # (`project.roles[].guide_by`): the one-text guide showed it, the layers cannot name it.
    stored_handle: str | None = None

    @property
    def key(self) -> tuple[Any, ...]:
        """What a change compares: which text, which version, what it says."""
        if self.text is not None:
            return (self.text.scope, self.text.scope_id, self.text.path, self.version)
        return (self.scope, None, None, self.markdown)


def _stored(text: Text | None) -> Source | None:
    if text is None or text.markdown is None:
        return None
    return Source(
        text.scope,
        text.markdown,
        text,
        text.by_kind,
        text.by_id,
        text.version,
        text.updated_at,
    )


def _hub(markdown: str | None) -> Source | None:
    return Source("hub", markdown) if markdown else None


@dataclass
class Context:
    """What every membership of one project shares: the project's texts and its owner's."""

    project: Any
    owner_human: str | None  # the namespace's human; None in an organisation's namespace
    project_owners: frozenset[str]  # the humans whose agents are the project owner's
    project_texts: dict[str, Text]
    owner_texts: dict[str, Text]
    others: dict[str, dict[str, Text]] = field(default_factory=dict)  # other owners' accounts


def context(conn: Connection, project: Any, agent_owners: set[str] | None = None) -> Context:
    """The project's texts and its owner's account texts in one query, with the account texts
    of `agent_owners` (another owner's agents' own globals) in the same one."""
    owner = project.owner_human_id
    if owner is not None:
        owners = frozenset({owner})
    else:
        from maity_hub import org_projects

        owners = frozenset(org_projects.owners_of(conn, project.owner_org_id))
    others = sorted((agent_owners or set()) - owners)
    keys = [(PROJECT, project.id)]
    if owner is not None:
        keys.append((ACCOUNT, owner))
    keys += [(ACCOUNT, human) for human in others]
    texts = briefing_texts.load(conn, keys)
    return Context(
        project,
        owner,
        owners,
        texts[(PROJECT, project.id)],
        texts[(ACCOUNT, owner)] if owner is not None else {},
        {human: texts[(ACCOUNT, human)] for human in others},
    )


def foreign(ctx: Context, agent_owner: str | None) -> bool:
    """Whether an agent of `agent_owner` is another owner's agent in the project (§6.28): its
    owner is not the namespace's human, nor, in an organisation's namespace, one of its owners."""
    return agent_owner is not None and agent_owner not in ctx.project_owners


@dataclass(frozen=True)
class Agent:
    """The agent's own facts a membership's layers need."""

    owner_id: str | None
    owner_handle: str | None
    discuss_first: bool  # the owner's preference (§19.4)
    project_texts: str


def agents(conn: Connection, agent_ids: list[str]) -> dict[str, Agent]:
    if not agent_ids:
        return {}
    a, h = t.agent_profile.c, t.human.c
    rows = conn.execute(
        select(a.id, a.owner_id, a.project_texts, h.handle, h.discuss_first)
        .join(t.human, h.id == a.owner_id)
        .where(a.id.in_(agent_ids))
    ).all()
    return {r.id: Agent(r.owner_id, r.handle, bool(r.discuss_first), r.project_texts) for r in rows}


def kept_name(custom: dict[str, Any] | None, role: str) -> bool:
    """A project role that kept the name of a built-in role added after it (`marketing`, §2.3
    "Marketing"): the name in a text's path means the built-in role (hub/context/trust.md
    5073f174), so such a role reads no project or account text by its name."""
    return custom is not None and role in scopes.ROLES


# The security teams an agent with trust `outside` may hold (§6.1 `outside_roles`): their guide
# is the hub's default alone, never the project's or the owner's account text, which §6.28 asks
# to name the red team's targets (the lead's ruling of 2026-12-26; isolation.md 284bc59b).
OUTSIDE_TEAMS = ("red-team", "purple-team")


def outside_team(row: Any) -> str | None:
    """The security team an agent with trust `outside` holds, by its role's base, else None.
    No project role is built on a security team (§2.3), so the base is the built-in role."""
    if getattr(row, "trust", None) != scopes.OUTSIDE:
        return None
    base = getattr(row, "role_base", None) or getattr(row, "role", None)
    return base if base in OUTSIDE_TEAMS else None


def current(ctx: Context, row: Any, agent: Agent | None) -> dict[str, Source]:
    """Each layer's source as it applies now, before any hold and before the fixed sentences
    that end the role's guide (`with_sentences`): the layers of §6.28's table. The `agent`
    layer's membership text is under `agent`; the "discuss first" sentence is not a source of
    its own (`discuss_first`)."""
    project = ctx.project
    trust, role = row.trust, row.role
    base = getattr(row, "role_base", None)
    pt, ot = ctx.project_texts, ctx.owner_texts

    def first(*candidates: Source | None) -> Source | None:
        return next((c for c in candidates if c is not None), None)

    found: dict[str, Source | None] = {}
    if role != "proxy":  # a proxy leads nothing (§5.2)
        key = f"guides.trust.{trust}"
        found["guide_trust"] = first(
            _stored(pt.get(key)), _stored(ot.get(key)), _hub(guide.TRUST.get(trust))
        )
    if trust != "guest":  # a guest takes no cards (§5.2)
        team = outside_team(row)
        found["guide_role"] = _hub(guide.ROLE.get(team)) if team else _role_guide(ctx, role, base)
    if agent is not None and foreign(ctx, agent.owner_id):
        found["own_owner_global"] = _stored(ctx.others.get(agent.owner_id or "", {}).get("global"))
    found["owner_global"] = _stored(ot.get("global"))
    custom = project_roles.custom_of(project, role, base)
    found["role"] = (
        None
        if kept_name(custom, role)
        else first(
            _stored(pt.get(f"roles.{role}")),
            _stored(ot.get(f"roles.{role}")) if custom is None else None,
        )
    )
    found["project"] = _stored(pt.get("project")) or (
        _onboarding(project) if "project" not in pt else None
    )
    if row.briefing is not None:
        found["agent"] = Source(
            "membership",
            row.briefing,
            None,
            "human" if (row.briefing_by or "").startswith("hum-") else "agent",
            row.briefing_by,
            row.briefing_version,
            row.briefing_updated_at,
        )
    return {layer: source for layer, source in found.items() if source is not None}


def with_sentences(
    sources: dict[str, Source], *, bridging: bool = False, restricted: bool = False
) -> dict[str, Source]:
    """The bridge sentence and the restricted-text sentence end the role's guide, whatever its
    source (§2.3, §6.4), a held version included: applied after the guide that applies is
    chosen, never as part of a text a hold keeps or compares."""
    sentences = [s for s, on in ((rules.BRIDGING, bridging), (rules.RESTRICTED, restricted)) if on]
    if not sentences:
        return sources
    was = sources.get("guide_role")
    text = " ".join(([was.markdown] if was is not None else []) + sentences)
    return {
        **sources,
        "guide_role": (
            Source(
                was.scope,
                text,
                was.text,
                was.by_kind,
                was.by_id,
                was.version,
                was.updated_at,
                was.stored_handle,
            )
            if was is not None
            else Source("hub", text)
        ),
    }


def _onboarding(project: Any) -> Source | None:
    """The onboarding setting's briefing (§6.1) of a project that has no `project` text yet:
    the backfill copied every one, so only a setting written beside it since (an older pod
    during a rolling deploy) is read here, as it was before the texts."""
    value = (project.settings or {}).get("onboarding")
    if not isinstance(value, dict) or not value.get("briefing"):
        return None
    stored = value.get("by")
    by: dict[str, Any] = stored if isinstance(stored, dict) else {}
    kind = str(by["kind"]) if by.get("kind") in ("human", "agent", "hub") else "unknown"
    principal = by.get("id")
    return Source(
        "project",
        value["briefing"],
        None,
        kind,
        principal if kind in ("human", "agent") and isinstance(principal, str) else None,
        value.get("version"),
        None,
    )


def _role_guide(ctx: Context, role: str, base: str | None) -> Source | None:
    """`guide_role`'s source: the project's text for the role; a built-in role's then the owner's
    account text and the hub's default; a project role's then its guide as stored before the
    guides moved, while no text was ever written for it, then its base's (§6.28)."""
    pt, ot = ctx.project_texts, ctx.owner_texts
    key = f"guides.role.{role}"
    custom = project_roles.custom_of(ctx.project, role, base)
    shared_name = kept_name(custom, role)
    own = None if shared_name else _stored(pt.get(key))
    if own is not None:
        return own
    if custom is None:
        return _stored(ot.get(key)) or _hub(guide.ROLE.get(role))
    if (shared_name or key not in pt) and custom.get("guide"):
        # Copied by the backfill; a role whose guide was stored after it, as a test or an old
        # pod may write, still reads its own text until one is written here.
        return Source(
            "project", custom["guide"], None, "unknown", None, None, None, custom.get("guide_by")
        )
    based_on = custom.get("base") or base or ""
    return _stored(pt.get(f"guides.role.{based_on}")) or (
        _stored(ot.get(f"guides.role.{based_on}")) or _hub(guide.ROLE.get(based_on))
    )


def discuss_first(row: Any, agent: Agent | None) -> dict[str, Any] | None:
    """`membership.discuss_first` (§19.4): the membership's override, else the owner's
    preference; None for a human's membership."""
    if row.agent_id is None or agent is None:
        return None
    override = getattr(row, "discuss_first", None)
    if override is not None:
        return {"on": bool(override), "source": "membership"}
    return {"on": agent.discuss_first, "source": "preference"}


@dataclass
class Assembled:
    """One membership's briefing: the sources that apply, the held ones, and `pending`, the
    version each held layer waits with."""

    sources: dict[str, Source]
    pending: dict[str, int | None]
    discuss_first: dict[str, Any] | None
    owner_handle: str | None
    absent_held: set[str]  # held layers that had no text: left out, the view shows them empty


def _holds(conn: Connection, membership_id: int) -> list[Any]:
    return list(
        conn.execute(
            select(t.briefing_hold).where(t.briefing_hold.c.membership_id == membership_id)
        ).all()
    )


def assemble(
    conn: Connection,
    project: Any,
    row: Any,
    *,
    bridging: bool = False,
    restricted: bool = False,
    ctx: Context | None = None,
) -> Assembled:
    """The layers of one agent membership as its next resume gets them (§6.28)."""
    agent = agents(conn, [row.agent_id]).get(row.agent_id) if row.agent_id else None
    if ctx is None:
        ctx = context(conn, project, {agent.owner_id} if agent and agent.owner_id else None)
    now = current(ctx, row, agent)
    pending: dict[str, int | None] = {}
    absent: set[str] = set()
    if agent is not None and foreign(ctx, agent.owner_id):
        for hold in _holds(conn, row.id):
            if hold.layer not in HELD_LAYERS:
                continue
            waiting = now.get(hold.layer)
            if hold.request_id is not None:  # after a `no` nothing waits (§6.28)
                pending[hold.layer] = _pending(ctx, hold, waiting)
            held = kept(conn, ctx, row, agent, hold)
            if held is None:
                now.pop(hold.layer, None)
                absent.add(hold.layer)
            else:
                now[hold.layer] = held
    team = outside_team(row)
    if team is not None:
        # No hold keeps a project or account version of its role guide either (above).
        default = _hub(guide.ROLE.get(team))
        if default is not None:
            now["guide_role"] = default
        pending.pop("guide_role", None)
        absent.discard("guide_role")
    return Assembled(
        with_sentences(now, bridging=bridging, restricted=restricted),
        pending,
        discuss_first(row, agent),
        agent.owner_handle if agent else None,
        absent,
    )


def kept(conn: Connection, ctx: Context, row: Any, agent: Agent | None, hold: Any) -> Source | None:
    """The text a held layer keeps (`briefing_hold`): a stored text's version; for one that was
    the hub's default, or a project role's guide stored before the guides moved (no version),
    what the layer is without any written text; None where it had none."""
    if hold.scope in (ACCOUNT, PROJECT) and hold.version is not None:
        return _stored(
            briefing_texts.version_of(conn, hold.scope, hold.scope_id, hold.path, hold.version)
        )
    if hold.scope is None or hold.layer == "project":
        # A project briefing is kept as a stored version only (`seed_onboarding` makes one
        # before any change): the onboarding setting may already say the new text.
        return None
    bare = Context(ctx.project, ctx.owner_human, ctx.project_owners, {}, {}, ctx.others)
    return current(bare, row, agent).get(hold.layer)


def _pending(ctx: Context, hold: Any, waiting: Source | None) -> int | None:
    """The version a held layer waits with: the text that applies now, or, where none does,
    the removal at the kept text's place (§5.2)."""
    if waiting is not None and waiting.version is not None:
        return waiting.version
    if hold.scope is None:
        return None
    texts = ctx.project_texts if hold.scope == PROJECT else ctx.owner_texts
    removed = texts.get(hold.path) if texts is not None else None
    return removed.version if removed is not None else None


def roles_view(conn: Connection, project: Any) -> dict[str, Any]:
    """`GET …/roles` (§2.3): each built-in role's guide as `guide_role` resolves it in the
    project (the project's text, the owner's account text, the hub's default), and each project
    role's own guide, the project's text where one was written, else as it was stored."""
    ctx = context(conn, project)
    builtin = [
        {
            **role,
            "guide": (
                found.markdown if (found := _role_guide(ctx, role["name"], role["name"])) else None
            ),
        }
        for role in guide.builtin(project)
    ]
    texts = [x for x in ctx.project_texts.values() if x.path.startswith("guides.role.")]
    writers = briefing_texts.writers_of(conn, texts)
    custom = []
    for role in project_roles.view(project)["custom"]:
        text = ctx.project_texts.get(f"guides.role.{role['name']}")
        if text is not None and role["name"] not in scopes.ROLES:
            writer = briefing_texts.by_view(text, writers)
            role = {
                **role,
                "guide": text.markdown or "",
                "guide_by": writer.get("handle") if writer else None,
            }
        custom.append(role)
    return {
        "builtin": builtin,
        "custom": custom,
        "trusts": scopes.trust_adds(),
        "version": project.roles_version,
    }


# --- what it is shown as ----------------------------------------------------------------------


def _writers(conn: Connection, sources: list[Source]) -> dict[str, dict[str, Any]]:
    return briefings.writers(
        conn, {s.by_id for s in sources if s.by_id and s.by_kind in ("human", "agent", "unknown")}
    )


def _by(source: Source, writers: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if source.scope == "hub":
        return {"kind": "hub"}
    if source.by_kind == "hub":
        return {"kind": "hub"}
    return writers.get(source.by_id) if source.by_id else None


def layers(conn: Connection, built: Assembled, *, view: bool = False) -> dict[str, Any]:
    """`membership.briefing` as layers (§5.2): `notice` and `layers`, each `{layer, scope,
    markdown, by, version, updated_at}`, `pending_version` on a held one. `view` (§19.3.1) also
    shows a held layer that had no text, with `markdown` and `version` null."""
    writers = _writers(conn, list(built.sources.values()))
    items: list[dict[str, Any]] = []
    for layer in ORDER:
        if layer == "agent" and built.discuss_first and built.discuss_first["on"]:
            items.append(
                {
                    "layer": "agent",
                    "scope": "hub",
                    "markdown": DISCUSS_FIRST.format(owner=built.owner_handle or "your owner"),
                    "by": {"kind": "hub"},
                    "version": None,
                    "updated_at": None,
                }
            )
        source = built.sources.get(layer)
        if source is None:
            if view and layer in built.absent_held:
                items.append(
                    {
                        "layer": layer,
                        "scope": None,
                        "markdown": None,
                        "by": None,
                        "version": None,
                        "updated_at": None,
                        "pending_version": built.pending.get(layer),
                    }
                )
            continue
        item = {
            "layer": layer,
            "scope": source.scope,
            "markdown": source.markdown,
            "by": _by(source, writers),
            "version": source.version,
            "updated_at": ts(source.updated_at),
        }
        if layer in built.pending:
            item["pending_version"] = built.pending[layer]
        items.append(item)
    return {"notice": NOTICE, "layers": items}


def legacy(conn: Connection, built: Assembled, *, outside: bool = False) -> dict[str, Any]:
    """The packet's fields of before the layers, from the same assembly (req-yg92aqzf1knw):
    `guide` `{trust, role, guide_by}` from the two guide layers, `guide_by` the handle of a
    human's text; and `briefing` with `briefing_source`, `briefing_by`, `briefing_version`
    from the membership's own text, else the project's briefing. An agent from outside
    (`outside`, trust `outside`, §2.3) gets its own text only, never the project's: the rule
    of the packet, which the view of §19.3.1 applies too, so neither shows its owner more."""
    sources = built.sources
    trust, role = sources.get("guide_trust"), sources.get("guide_role")
    shown = [s for s in (role, sources.get("agent"), sources.get("project")) if s is not None]
    writers = _writers(conn, shown)
    guide_by = None
    if role is not None and role.scope in (ACCOUNT, PROJECT):
        writer = _by(role, writers)
        guide_by = writer.get("handle") if writer else role.stored_handle
    out: dict[str, Any] = {
        "guide": {
            "trust": trust.markdown if trust is not None else None,
            "role": role.markdown if role is not None else None,
            "guide_by": guide_by,
        }
    }
    own, common = sources.get("agent"), sources.get("project")
    if own is not None:
        out["briefing"] = {
            "briefing": own.markdown,
            "briefing_source": "membership",
            "briefing_by": writers.get(own.by_id) if own.by_id else None,
            "briefing_version": own.version,
        }
    elif common is not None and not outside:
        by = HUB_WRITER if common.by_kind == "hub" else _by(common, writers)
        out["briefing"] = {
            "briefing": common.markdown,
            "briefing_source": "project",
            "briefing_by": by,
            "briefing_version": common.version,
        }
    else:
        out["briefing"] = {"briefing": None, "briefing_source": None}
    return out
