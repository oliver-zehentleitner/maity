"""The rules of requests to humans: addressing, who may see and answer them (docs/api.md §7).

Pure decisions over rows; `routes/requests.py` applies them in a transaction.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Protocol

from sqlalchemy import Connection, select

from maity_hub import proposals
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.chunks import chunks
from maity_hub.scopes import has_scope, token_known, tokens_of


class Reader(Protocol):
    """Who the read rule below decides for: the caller's `access.Membership`, or a member as
    the ticker reads it (`ticker_read.RequestReader`)."""

    @property
    def id(self) -> int: ...
    @property
    def principal_id(self) -> str: ...
    @property
    def trust(self) -> str: ...
    @property
    def role(self) -> str: ...
    @property
    def role_base(self) -> str: ...
    @property
    def kind(self) -> str: ...
    def may(self, scope: str) -> bool: ...


CLASSES = ("decision", "consent", "contract", "info")
PRIORITIES = ("low", "normal", "high", "urgent")
PRIORITY_RANK = {p: i for i, p in enumerate(reversed(PRIORITIES))}  # urgent first
WHILE_OPEN = ("wait", "proceed_provisionally")
STATUSES = ("open", "answered", "withdrawn")
MAX_OPTIONS = 8
# `to` of a consent: a token or member that holds requests:answer (§7), the proxy as relay.
CONSENT_TOKENS = ("trust:owner", "trust:admin", "role:proxy")


@dataclass(frozen=True)
class Addressee:
    kind: str  # member, role, owner, profile_owner, human
    member: int | None = None
    role: str | None = None  # role: the whole token, `trust:admin` or `role:designer`
    profile: str | None = None  # profile_owner: the agent profile whose owner is meant
    human: str | None = None  # human: the human asked in person (§19.4)
    instance: str | None = None  # member: the one instance addressed, as written (§7)

    def text(self, conn: Connection) -> str:
        if self.kind in ("owner", "profile_owner", "human", "role"):
            return self.shown(None)
        from maity_hub.views import principal_id

        return self.shown(principal_id(conn, self.member))

    def shown(self, member: str | None) -> str:
        """`text` with the member id already read (`member`), for a page read in a batch."""
        if self.kind == "owner":
            return "owner"
        if self.kind == "profile_owner":
            return f"profile_owner:{self.profile}"
        if self.kind == "human":
            return f"human:{self.human}"
        if self.kind == "role":
            return str(self.role)
        assert member is not None
        return f"{member}#{self.instance}" if self.instance else member


def addressee_of(row: Any) -> Addressee:
    return Addressee(
        row.to_kind, row.to_member, row.to_role, row.to_profile, row.to_human, row.to_instance
    )


def owner_membership(conn: Connection, project_id: str) -> Any:
    return conn.execute(
        select(t.membership)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.trust == "owner",
            t.membership.c.active.is_(True),
        )
        .order_by(t.membership.c.joined_at, t.membership.c.id)
    ).first()


def forwarded(request: Any) -> bool:
    """Whether a request has left its `to` (§7): a member or the admins hold it now."""
    return request.holder_member is not None or bool(request.holder_pool)


def addressed_to(request: Any, mine: Reader) -> bool:
    """`to=me`: whoever holds the request now (§7). Before a forward that is `to`;
    after one, the holding member, or every admin while the admins hold it as a pool;
    an earlier holder no longer. Never an agent it is held for (§9.6).

    `request_sql.addressed` restates this in plain columns for a request without `held` and
    `cover` (with `_in_own_right` below): a change here is a change there."""
    if request.personal or held_back(request, mine.principal_id):
        return False
    if request.holder_member is not None:
        return bool(request.holder_member == mine.id)
    if request.holder_pool:
        return "trust:admin" in tokens_of(mine.trust, mine.role, mine.role_base)
    return originally_addressed(request, mine) or relays_for_owner(request, mine)


def open_requests(conn: Connection, mine: Membership) -> int:
    """Open requests addressed to this membership: `GET …/requests` with `to=me` (§7),
    through the listing's own rule so that the two cannot drift (`open_requests_of`)."""
    return open_requests_of(conn, [mine.id])[mine.id]


# The membership columns `addressed_to` reads (`Membership.id`, `trust`, `role`, `role_base`,
# `principal_id`), read with the requests under labels no request column has.
_READER = ("id", "project_id", "human_id", "agent_id", "trust", "role", "role_base")


def open_requests_of(conn: Connection, membership_ids: Iterable[int]) -> dict[int, int]:
    """`open_requests` for several memberships at once, by membership id: for every
    `chunks.CHUNK` memberships one statement reads the open requests of their projects joined
    to the membership rows themselves, and `addressed_to` decides each request for the row read
    with it. So a request is decided on the membership as the same statement sees it, never on
    a row the caller read before: under READ COMMITTED a demotion that commits between the
    caller's read and this one cannot count requests against the old trust (the review of
    #2745). A membership that is no longer active then counts 0. The row is the stored one, a
    plain membership of its own kind, never a bridge's view of it, which reads an owner's or
    an admin's trust as a member's (§2.3). No project is read. A membership named twice is
    read and counted once (the keys of `found`, which `chunks` takes without repeats)."""
    found = dict.fromkeys(membership_ids, 0)
    r, m = t.request.c, t.membership.c
    reader = [m[name].label(f"reader_{name}") for name in _READER]
    for part in chunks(found):
        rows = conn.execute(
            select(t.request, *reader)
            .join(t.membership, m.project_id == r.project_id)
            .where(
                m.id.in_(part),
                m.active.is_(True),
                r.status == "open",
                # A personal request is never addressed to a membership (§7): not read here.
                r.personal.is_(False),
            )
        )
        for row in rows:
            held = SimpleNamespace(**{name: getattr(row, f"reader_{name}") for name in _READER})
            mine = Membership(None, held, "agent" if held.agent_id else "human")
            found[mine.id] += int(addressed_to(row, mine))
    return found


def held_back(request: Any, principal: str | None) -> bool:
    """`to` reached this agent of another owner without its owner's yes when the request was
    filed (§7, §9.6): the request is not its to read, find or answer, whatever that owner
    says later."""
    return principal is not None and principal in (getattr(request, "held", None) or ())


def originally_addressed(request: Any, mine: Reader) -> bool:
    """`to` as filed: the caller's member id, `owner` for the owner, a role the caller
    holds, or the substitute covering the addressee (§6.12). A personal request is
    addressed to a human, never through a project (§7); one held for the caller is not
    addressed to it (§9.6)."""
    if request.personal or held_back(request, mine.principal_id):
        return False
    return covers(request, mine) or _in_own_right(request, mine)


def _in_own_right(request: Any, mine: Reader) -> bool:
    # Restated in SQL by `request_sql.in_own_right`.
    if request.to_kind == "member":
        return bool(request.to_member == mine.id)
    if request.to_kind == "owner":
        return mine.trust == "owner"
    return request.to_role in tokens_of(mine.trust, mine.role, mine.role_base)


def relays_for_owner(request: Any, mine: Reader) -> bool:
    """`to=me` for a proxy: an open request still addressed to `owner` or `trust:owner`,
    which it relays (§2.3, §7), but never a project's consent to a bridge across owners,
    which a human answers directly. A listing rule only: the proxy does not hold the
    request, so it neither answers nor forwards it in its own right.

    `request_sql.relays_for_owner` restates this: a change here is a change there."""
    from maity_hub.bridges import PROJECT_KIND  # bridges reads this module's neighbours

    if mine.role_base != "proxy" or mine.trust != "admin" or request.status != "open":
        return False
    to_owner = request.to_kind == "owner" or (
        request.to_kind == "role" and request.to_role == "trust:owner"
    )
    return to_owner and (request.proposal or {}).get("kind") != PROJECT_KIND


def is_asker(request: Any, mine: Reader) -> bool:
    """A notice the hub files on an agent's behalf has no asker who reads it: not the
    agent it names, nor any of its instances (§7). Restated in SQL by `request_sql.asked`."""
    if getattr(request, "filed_by", None) == "hub":
        return False
    return mine.id in (request.asked_by, request.on_behalf_of)


# The classes an agent with trust `outside` asks its own owner (§7, "An outside asker"): a
# `contract` goes to the project's arbiter, never to an outsider, so it is refused.
OUTSIDE_CLASSES = ("decision", "info", "consent")

# The columns an outside ask leaves empty (§7, "An outside asker"): not filed by the hub, asked
# in its own name, no proposal, placement, organisation, takeover or claim notice.
# `outside_ask_shape` and `request_sql.outside_ask_shape` both read this one list.
OUTSIDE_ASK_EMPTY = (
    "filed_by", "on_behalf_of", "proposal", "placement_id", "org_id", "takeover_id",
    "claim_notice", "claim_request_id",
)  # fmt: skip


def outside_ask_shape(request: Any) -> bool:
    """The row's shape `create_request` gives an outside agent's ask alone, whoever asked it:
    personal, to the owner of an agent profile, and every column of `OUTSIDE_ASK_EMPTY` empty.

    `request_sql.outside_ask_shape` restates this: a change here is a change there."""
    return (
        bool(request.personal)
        and request.to_kind == "profile_owner"
        and all(getattr(request, name) is None for name in OUTSIDE_ASK_EMPTY)
    )


def outside_ask(request: Any, mine: Membership) -> bool:
    """`mine`, a membership with trust `outside`, asked `request` of its own owner (§7, "An
    outside asker"): the one kind of request such an agent reads or withdraws, on the project's
    routes and in its resume packet. Decided by the row's shape alone (`outside_ask_shape`),
    to the owner of the asking profile and asked by this membership. A membership of any other
    trust, and any other request, is no outside ask (fail closed).

    `request_sql.outside_ask` restates this for the events (`events._outside_requests`): a
    change here is a change there. The owner's `by_project` count
    (`notifications.listing._open_personal`) takes the shape alone
    (`request_sql.outside_ask_shape`) and matches by the profile, not by `mine`: it counts what
    the owner's dashed tab lists, the asks of a profile whose current membership there the
    outsider reads (tsk-7bdmppqfma8r)."""
    from maity_hub.scopes import OUTSIDE

    return (
        getattr(mine.row, "trust", None) == OUTSIDE
        and outside_ask_shape(request)
        and request.to_profile is not None
        and request.to_profile == mine.principal_id
        and request.asked_by == mine.id
    )


def owners_alone(conn: Connection, requests: Iterable[Any]) -> set[str]:
    """The ids among `requests` filed from an owner's round (§20.6, §20.7): `requests:answer`
    opens none of them, only its asker and its addressee see it. The round is judged by the
    `config` it opened with, so this holds after its series is gone."""
    rounds: dict[str, list[str]] = {}
    for request in requests:
        round_id = (getattr(request, "jour_fixe", None) or {}).get("round_id")
        if round_id:
            rounds.setdefault(round_id, []).append(request.id)
    if not rounds:
        return set()
    found: set[str] = set()
    for round_id, config in conn.execute(
        select(t.jour_fixe_round.c.id, t.jour_fixe_round.c.config).where(
            t.jour_fixe_round.c.id.in_(rounds)
        )
    ):
        if owners_round(config):
            found.update(rounds[round_id])
    return found


def owners_round(config: Any) -> bool:
    """A round's `config` as it opened: an owner's round (§20.7). `owners_alone` asks it of the
    rounds it reads; `ticker_read.withheld` of the `config` it reads with the requests."""
    return bool((config or {}).get("circle") == "owner")


def may_read(conn: Connection, request: Any, mine: Reader, alone: set[str] | None = None) -> bool:
    """`alone`: `owners_alone` read already for a batch holding `request`, else read here."""
    # Restated in SQL for a request `request_sql.plain` lets through by `request_sql.may_read`.
    if is_asker(request, mine):
        return True
    if held_back(request, mine.principal_id):  # no scope opens it to the agent held (§9.6)
        return False
    # `originally_addressed`: it follows what it passed on.
    if addressed_to(request, mine) or originally_addressed(request, mine):
        return True
    if not mine.may("requests:answer"):
        return False
    return request.id not in (owners_alone(conn, [request]) if alone is None else alone)


def may_read_in_project(
    conn: Connection, request: Any, mine: Reader, alone: set[str] | None = None
) -> bool:
    """Whether a member reads `request` on the project route, `GET …/requests/{id}` (§7): a
    personal request only its asker, never one the hub filed; any other by `may_read`. The
    reader with trust `outside` is decided before this, by `outside_ask`. A ticker decision
    item reaches exactly the members this answers yes for (§17.5, `ticker_read.withheld`,
    `ticker.on_request_answered`)."""
    hub_filed = getattr(request, "filed_by", None) == "hub"
    if request.personal and (hub_filed or not is_asker(request, mine)):
        return False
    return may_read(conn, request, mine, alone)


def needs_a_human(request: Any, mine: Membership) -> str | None:
    """Why no agent answers this, or None: a request marked `humans_only` (§7), a
    placement's consent request — only the runner's owner gives that go, never an agent,
    whatever `spawn_consent_by` says (§15.6) — and a proposal whose kind only a human
    answers (`proposals.Answerer`)."""
    if mine.kind != "agent":
        return None
    if request.humans_only:
        return "only a human answers or holds this request"
    if request.placement_id is not None:
        return "only the runner's owner answers a placement's consent request"
    rule = proposals.answerer(request)
    return rule.refusal if rule is not None and rule.humans_only else None


def not_the_runner_owner(conn: Connection, request: Any, mine: Membership) -> bool:
    """A placement's consent request answered by anyone but its runner's owner (§15.6).
    One filed before the rule is a project request; it is held to the same rule."""
    if request.placement_id is None:
        return False
    owner = conn.execute(
        select(t.runner.c.owner_id)
        .select_from(t.placement.join(t.runner, t.runner.c.id == t.placement.c.runner_id))
        .where(t.placement.c.id == request.placement_id)
    ).scalar()
    return owner != mine.principal_id


def needs_the_owner(request: Any, mine: Membership) -> bool:
    """A proxy's call waits for a human with trust `owner`, directly: nobody else answers it,
    in any capacity (§2.3, §7)."""
    return request.action is not None and (mine.kind != "human" or mine.trust != "owner")


def answer_scope(request: Any) -> str:
    """The scope an answer needs: a proposal's kind may ask for more (§19.2)."""
    rule = proposals.answerer(request)
    return rule.scope if rule is not None else "requests:answer"


def may_answer(conn: Connection, request: Any, mine: Membership) -> bool:
    """`requests:answer` for every class (or the scope a proposal's kind asks for); the
    addressee in its own right for the others. Never an agent where the request needs a
    human, nobody where it carries a proposal of a kind the hub does not know, and nobody
    through a project for a personal request: its human answers it through
    `POST /requests/{id}/answer` (§7)."""
    if request.personal or not proposals.known(request):
        return False
    if held_back(request, mine.principal_id):  # held for it when filed (§9.6)
        return False
    if mine.trust == "guest":  # answers none, whatever reaches it (§2.3 "Guest")
        return False
    if needs_the_owner(request, mine) or needs_a_human(request, mine) is not None:
        return False
    if not_the_runner_owner(conn, request, mine):
        return False
    if proposals.refusal(conn, request, mine) is not None:  # the kind's own rule
        return False
    if forwarded(request):  # once forwarded, only its holder answers (§7)
        return bool(request.holder_member == mine.id)
    if owners_alone(conn, [request]):  # a scope opens nothing here (§20.7)
        return addressed_to(request, mine)
    if proposals.of(request) is not None:
        return mine.may(answer_scope(request))
    if mine.may("requests:answer"):
        return True
    return getattr(request, "class") != "consent" and addressed_to(request, mine)


def covers(request: Any, mine: Reader) -> bool:
    """The caller is the substitute answering for the addressee (§6.12): it reads the
    request, finds it under `to=me` and answers as the addressee would. Never for a request
    held for that addressee (§9.6): what the gate keeps from it the substitute does not get."""
    cover: dict[str, Any] | None = getattr(request, "cover", None)
    return (
        cover is not None
        and cover.get("by") == mine.principal_id
        and not held_back(request, cover.get("for"))
    )


def answered_in_own_right(request: Any, mine: Membership) -> bool:
    """Addressed to the caller itself, not only through a cover it holds."""
    return not request.personal and _in_own_right(request, mine)


def consent_target_ok(conn: Connection, to: Addressee) -> bool:
    """A consent goes only to a role that may answer it (§7, architecture §5)."""
    if to.kind == "owner":
        return True
    if to.kind == "role":
        return to.role in CONSENT_TOKENS
    row = conn.execute(select(t.membership).where(t.membership.c.id == to.member)).one()
    kind = "agent" if row.agent_id else "human"
    return has_scope(row.trust, row.role_base, kind, "requests:answer")


def valid_token(token: str, project: Any) -> bool:
    """`trust:owner`, `trust:admin` or `role:<role>`, the project's own roles included;
    an old token is not (§2.3)."""
    from maity_hub import project_roles

    return token_known(token, project_roles.names(project))


def humans_only(request: Any) -> bool:
    """`humans_only` as the request shows it: the flag, or a proposal's kind that only a
    human answers (§2.3)."""
    rule = proposals.answerer(request)
    return bool(request.humans_only) or (rule is not None and rule.humans_only)
