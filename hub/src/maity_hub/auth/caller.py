"""Who is calling: a human with a cookie session, or an agent or a runner with a
credential.

`authenticate` resolves the caller from one request and applies the side
effects every authenticated call has (docs/api.md §2.4): presence on the
human, the membership and the session; for a runner, its own last use and nothing on any
membership (§15.1). Before any of them, a read of the API counts against the credential's
read limit (§1.7, `read_limits`).

An agent instance may be attached to several projects (§6.17), so authentication of an agent
credential decides only what holds in every project: the credential, its profile and its
owner, and `signature_required` for a Bearer call while any live attachment is in a project
with `signing: required` (§2.2). Which membership a call acts in, the isolation there and the
call's presence, lease renewal (except on the events long-poll) and the move of its claims to
the live session are settled after it, in the same transaction (`deps._resolve`):
`settle_in_project` on a project route, in the live attachment of the route's project alone
(`attachment_in`), and `settle_project_less` for a call outside any project. An agent's read is
counted there too, after the isolation refusal and before those effects, so an isolated call
leaves no trace; on a project route the instance is not attached to it is counted before the
`not_found` (`count_agent_read`), so probing other projects stays limited. Each of those
effects is sent only when a row the call has read says there is something to write
(`_present`): the last use and the presence once every `SEEN_EVERY`, the leases and the move
on every call that holds a claim to renew or to move.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import ColumnElement, Connection, Label, Update, and_, or_, select, true, update
from starlette.requests import Request

from maity_hub import availability, clock, ids, read_limits, request_stats, timing
from maity_hub import tables as t
from maity_hub.admin import instance_admin_id_query
from maity_hub.auth import credentials, nonces, verifiers
from maity_hub.auth.permitted import Calls
from maity_hub.cards import open_claims
from maity_hub.config import DEFAULT_CLI_INSTALL, Settings
from maity_hub.errors import ApiError, hub_revoked_reason, unauthenticated
from maity_hub.events import Actor
from maity_hub.net import Origin
from maity_hub.seen import SEEN_EVERY, latest_call

SESSION_COOKIE = "maity_session"
CSRF_COOKIE = "maity_csrf"
CSRF_HEADER = "x-csrf-token"
SESSION_IDLE = timedelta(days=14)
SESSION_ABSOLUTE = timedelta(days=30)
UNSAFE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}
NO_RAW_PATH = "the server passed no raw request path"


def raw_path_of(scope: Mapping[str, Any]) -> bytes:
    """The request path as sent (the ASGI `raw_path`): what a signature covers (§2.2), the
    isolation gate compares and the shell splits. A server that passes none, or an empty one,
    is refused with a `500` naming the cause, never served from the decoded path, where
    `%2F` is a slash and `/api/v1/m%65` is `/me` (fails closed)."""
    raw = scope.get("raw_path")
    if not isinstance(raw, bytes) or not raw:
        raise ApiError(500, "internal", NO_RAW_PATH)
    return raw


@dataclass(frozen=True)
class RequestFacts:
    """What authentication needs from a request; the checks read only these fields, and
    `from_scope` is the one place they are taken from the ASGI scope."""

    method: str
    raw_path: bytes  # as sent: what a signature covers and the isolation gate compares
    path: str  # as the router matches it, decoded (`scope["path"]`): what the read limit counts
    raw_query: bytes
    headers: dict[str, str]  # lower-case names
    cookies: dict[str, str]
    body: bytes
    origin: Origin
    allow_plain_http: bool
    cli_install: str = DEFAULT_CLI_INSTALL
    request: object = field(default_factory=object)  # one per request, whatever runs again
    # The credentials this request's read was counted for (§1.7 "Reads per credential"): one
    # per request like `request`, so a run again of its transaction is not counted again.
    reads_paid: set[str] = field(default_factory=set, compare=False)
    # The (credential, nonce) pairs this request spent in the database (§2.2, PostgreSQL),
    # kept across its transaction's runs like `reads_paid`, so that `keep_nonces_spent` can
    # spend them again once a refusal has rolled the transaction back. The process's window
    # (SQLite, MariaDB) is outside the transaction and records nothing here.
    nonces_spent: set[tuple[str, str]] = field(default_factory=set, compare=False)
    # MAITY_MAX_READS_PER_MINUTE as the environment set it (None: the admin's or the default),
    # and the route's pattern for the read limit's log line (§1.7 "Reads per credential").
    max_reads_env: int | str | None = None
    route: str = "-"

    @classmethod
    def from_scope(
        cls, scope: MutableMapping[str, Any], settings: Settings, *, body: bytes = b""
    ) -> RequestFacts:
        """The facts of the request `scope` describes, built the same way wherever they are
        needed: the middleware's pre-check before the body is read (`body` empty there) and
        every route's authentication after it. `raw_path` as sent (`raw_path_of`, refused when
        missing); `raw_query` the query as sent, the bytes the middleware keeps in
        `state["raw_query"]` before it encodes a `+` in `query_string` for the parser, or
        `query_string` itself before that, so both read the same bytes (§2.2). `route` is the
        matched route's pattern, `-` before the router has run."""
        request = Request(scope)
        state = scope.get("state", {})
        return cls(
            method=scope.get("method", ""),
            raw_path=raw_path_of(scope),
            path=scope.get("path", ""),
            raw_query=state.get("raw_query", scope.get("query_string", b"")),
            headers={k.lower(): v for k, v in request.headers.items()},
            cookies=dict(request.cookies),
            body=body,
            origin=state["origin"],
            allow_plain_http=settings.allow_plain_http,
            cli_install=settings.cli_install,
            max_reads_env=settings.max_reads_per_minute,
            route=request_stats.route_of(scope),
        )


@dataclass(frozen=True)
class Bridged:
    """The bridge behind a `Maity-For` call (§2.3): the caller is then the served agent."""

    membership_id: int
    agent_id: str
    instance: str | None
    bridge_id: str

    def view(self) -> dict[str, str | None]:
        return {"member_id": self.agent_id, "instance": self.instance, "bridge_id": self.bridge_id}


@dataclass(eq=False)
class OnRequest:
    """A signed `Maity-On-Request` and the call it came with, as §2.3 compares them.
    `spent_seq` names the event of this call's spend: a route may read its membership more than
    once. It proves nothing alone, since a retried transaction has rolled that spend back; only
    the request's row, showing the same seq, does."""

    request_id: str
    method: str
    path: str  # below /api/v1
    query: str | None
    body_sha256: str | None
    spent_seq: int | None = None


@dataclass(frozen=True)
class Caller:
    kind: str  # human, agent, runner
    via: str  # cookie, bearer, signed
    human_id: str | None = None
    human_session: str | None = None  # id_hash of the dashboard session
    agent_id: str | None = None
    owner_id: str | None = None  # the human who owns the agent profile
    credential_id: str | None = None
    instance: str | None = None  # an agent credential's instance id (§6.17)
    session_id: str | None = None
    # An agent's membership and project for this call: on a project route the live attachment
    # of its credential in the route's project, once resolved; None until then, and always
    # outside a project, however many attachments the instance has (`maity_hub.attached`).
    membership_id: int | None = None
    project_id: str | None = None
    harness: str | None = None
    model: str | None = None
    # The agent session's `supervisor` (§15.11), read with the session by `_present`; set when
    # the session opens and never changed, so the events wait takes it from here.
    supervisor: str | None = None
    # The session's stored call for events (`events_at`, §5.3), read with it by `_present`, so
    # a call for events writes it only when it is due (`not_listening.called`).
    events_at: datetime | None = field(default=None, compare=False)
    runner_id: str | None = None
    bridge: Bridged | None = None  # a bridge calling as this agent (`Maity-For`, §2.3)
    on_request: OnRequest | None = None  # a proxy's go for this call, signed (§2.3)
    # A cookie call's session row and account status as authentication read them, after
    # its presence writes locked both rows, so that the second-factor gate and the pending
    # check do not read them again on every call (tsk-6srccd2r1h62).
    session_row: Any = field(default=None, compare=False, repr=False)
    account_status: str | None = field(default=None, compare=False)
    # An agent's credential row as authentication read it, for the call's last use and the
    # reseal of its verifier, written once the call's attachments are settled.
    credential_row: Any = field(default=None, compare=False, repr=False)
    # An agent's project route: the name the route was called with and the id of the project
    # it resolved to when the call's attachment was settled (`deps._resolve`). The id alone,
    # never the row: a project's settings decide what a route admits, so the route reads the
    # row in its own transaction (`project_id_named`, `namespace.resolve_known`).
    route_project_id: tuple[str, str] | None = field(default=None, compare=False, repr=False)

    def project_id_named(self, full_name: str) -> str | None:
        """The id of the project this call's authentication resolved `full_name` to, when it
        is the very name the route was called with; None for any other name, another spelling
        or an alias of the same project included, and for a call that resolved none (a
        human's, a call outside a project). A project's id never changes, but what a name
        means can: a reader of the project's row passes this to `namespace.resolve_known`,
        which reads the row now and checks the name with it."""
        if self.route_project_id is not None and self.route_project_id[0] == full_name:
            return self.route_project_id[1]
        return None

    @property
    def principal_id(self) -> str:
        """The member id; a runner is no member and has none (§15.1)."""
        principal = {"human": self.human_id, "agent": self.agent_id}.get(self.kind)
        if principal is None:
            raise RuntimeError("a caller without a principal")
        return principal

    @property
    def idempotency_unscoped(self) -> str:
        """The caller a key is stored under without a served member or a go: the credential, or
        the human for cookies; every key before the scope below was stored under it."""
        return self.credential_id or self.principal_id

    @property
    def idempotency_caller(self) -> str:
        """Idempotency keys are unique per credential, or per human for cookies (§1.5). A call
        for a served member (`Maity-For`) or on a proxy's go (`Maity-On-Request`) keeps its keys
        apart under the credential, one scope per served membership and request, so that the
        same key and body for another member or another go runs instead of replaying the first
        (hub/context/idempotency.md). The scope is hashed into the stored caller's length."""
        own = self.idempotency_unscoped
        served = self.membership_id if self.bridge is not None else None
        go = self.on_request.request_id if self.on_request is not None else None
        if served is None and go is None:
            return own
        scope = hashlib.sha256(f"for:{served}\non:{go}".encode()).hexdigest()
        return f"{own}~{scope}"[: t.ID]

    def runner_actor(self) -> Actor:
        """A runner as the actor of an event: no membership (§15.10)."""
        return Actor(
            membership_id=None,
            session_id=self.session_id,
            credential_id=self.credential_id,
            via=self.via,
            runner_id=self.runner_id,
        )

    def nonmember_actor(self) -> Actor:
        """The caller as the actor of an event in a project it holds no membership in, such
        as an agent's owner from outside (§8.1): `actor_human_id`, with the session and the
        credential carried as `actor` carries them for a member, so the audit columns do not
        depend on the route. The builder for the line's owner routes and the cross-owner
        consent request they file, the chat and its verdicts, placements, a runner's attach and
        detach, a bridge's end and an agent profile's delete by an owner from outside
        (tsk-jc3f15y1j8gy). Not yet every such actor: a cross-project chat (`cross_chats`) and
        an invitation's accept (`invitations`) still build the human who is no member
        directly, out of that card's scope. Only a human has one."""
        if self.kind != "human" or self.human_id is None:
            raise RuntimeError("a non-member actor without a human")
        return Actor(
            membership_id=None,
            session_id=self.session_id,
            credential_id=self.credential_id,
            via=self.via,
            human_id=self.human_id,
        )

    def actor(self, membership_id: int) -> Actor:
        return Actor(
            membership_id=membership_id,
            session_id=self.session_id,
            credential_id=self.credential_id,
            via=self.via,
            harness=self.harness,
            model=self.model,
            bridge=self.bridge.view() if self.bridge else None,
        )


def account_status_of(conn: Connection, caller: Caller) -> str:
    """The calling human's `account_status`, which a session's good standing depends on
    (§2.7.5, `sessions.good_standing`): as authentication read it with the session on this
    call, else the account's row now. Never stored with a session, so an approval holds from
    the account's next call on."""
    if caller.account_status is not None:
        return caller.account_status
    status: str = conn.execute(
        select(t.human.c.account_status).where(t.human.c.id == caller.principal_id)
    ).scalar_one()
    return status


def _count_read(conn: Connection, facts: RequestFacts, key: str) -> None:
    """The read limit per credential (§1.7 "Reads per credential"): a `GET` or `HEAD` of the
    API counts against `key`, the credential's id or the session's hash; past the limit it is
    `rate_limited`. Called once the credential is known and before any side effect (§2.4), so
    a refused read writes nothing; a write is not counted. Whether it is a read of the API is
    decided on the path the router matches, so every spelling of a route counts as the route."""
    if read_limits.counts(facts.method, facts.path):
        read_limits.take(
            conn,
            key,
            env_value=facts.max_reads_env,
            paid=facts.reads_paid,
            method=facts.method.upper(),
            route=facts.route,
        )


def session_id_hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("ascii")).hexdigest()


def presented_hash(value: str | None) -> str | None:
    """The `id_hash` a presented session cookie value names, or None when it names no
    session: absent, empty, or not ASCII (`session_id_hash` encodes ASCII only). Every read
    of a value a browser presented takes its hash here, not from `session_id_hash`, so the
    guard is written once."""
    if not value or not value.isascii():
        return None
    return session_id_hash(value)


def live_session_row(conn: Connection, value: str | None) -> Any:
    """The `human_session` row a presented cookie value names while it is not ended and
    `session_alive` now, or None. It reads only the session: whether its human's account is
    deleted is for the caller to ask (`has_live_session` does). `email_sign_in._anonymous`
    does not use it: it asks the same of the row, but only after it gave the connection back,
    as it did before the helper, and it returns before any connection when the value names no
    session (`presented_hash`)."""
    id_hash = presented_hash(value)
    if id_hash is None:
        return None
    row = conn.execute(select(t.human_session).where(t.human_session.c.id_hash == id_hash)).first()
    if row is None or row.ended_at is not None or not session_alive(row, clock.now()):
        return None
    return row


def authenticate(
    conn: Connection,
    facts: RequestFacts,
    *,
    renew_leases: bool = True,
    seen: bool = True,
    counted: bool = True,
) -> Caller:
    """The caller of the request. `seen=False` (a dashboard tab's presence, §18.4) checks a
    cookie session as any call does but writes no `last_seen_at`: that call shows nobody as
    online and keeps no session alive (§2.4). `counted=False` (the forge's setup, §11.4)
    counts no read of a cookie session either (§1.7)."""
    authorization = facts.headers.get("authorization")
    if authorization:  # the header authenticates; a cookie alongside is ignored
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer":
            return _bearer(conn, facts, value.strip())
        if scheme == "Maity-HMAC":
            return _signed(conn, facts, value.strip())
        raise unauthenticated("unsupported authorization scheme")
    if SESSION_COOKIE in facts.cookies:
        return _cookie(conn, facts, renew_leases, seen, counted)
    raise unauthenticated()


def precheck(conn: Connection, facts: RequestFacts) -> None:
    """Refuse, from the headers alone, a caller whom no body could authenticate, so that a
    large body is not read for it (§8.7). It runs the first checks of `authenticate`, in
    the same order and with the same refusals; the rest (the signature, which covers the
    body, a revoked credential, the CSRF token among them) wait for the full check after
    the body. It renews nothing and spends no nonce."""
    authorization = facts.headers.get("authorization")
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer":
            _possessed(conn, facts, value.strip())
            return
        if scheme == "Maity-HMAC":
            _signed_credential(conn, facts, value.strip())
            return
        raise unauthenticated("unsupported authorization scheme")
    if SESSION_COOKIE not in facts.cookies:
        raise unauthenticated()
    _cookie_headers(facts)
    if not has_live_session(conn, facts.cookies):
        raise unauthenticated("the session has ended or expired")


# --- humans ----------------------------------------------------------------------


def require_secure_transport(origin: Origin, allow_plain_http: bool) -> None:
    """A credential or a cookie crosses plain HTTP only on loopback or with the flag (§2.5)."""
    if not (origin.tls or origin.loopback or allow_plain_http):
        raise ApiError(403, "insecure_transport", "credentials and cookies travel over TLS only")


# The calls a cookie may come with from another site (§2.1): the forge sends the browser back
# to the App's setup (§11.4), and there its single-use `state`, bound to the session, stands in
# for the check; a sign-in provider sends it back to the callback (§2.11.2), where the `state`
# and the flow's own cookie do. Read on the raw request path, as `ISOLATED_MAY` is, so only the
# path the redirect sends matches (hub/context/auth.md e3a7c1d5).
CROSS_SITE_NAVIGATIONS = Calls(
    ("GET", "/forge/github/setup"),
    ("GET", "/auth/oauth/{provider}/callback"),  # a provider the hub has not is `not_found`
)


def cross_site_navigation(method: str, raw_path: str, headers: Any) -> bool:
    """Whether a request is one of `CROSS_SITE_NAVIGATIONS` as the browser's top-level
    navigation: never a `fetch`, a form's `POST`, a frame or a `HEAD`. A raw path with a `%` is
    no such call: a template's parameter matches `[^/]+`, which a percent-encoded spelling
    (`git%68ub`) passes, and no redirect of a forge or provider sends one (§2.1)."""
    return (
        "%" not in raw_path
        and CROSS_SITE_NAVIGATIONS.admits_api(method, raw_path)
        and headers.get("sec-fetch-mode") == "navigate"
        and headers.get("sec-fetch-dest") == "document"
    )


def _cross_site_allowed(facts: RequestFacts) -> bool:
    """Whether a `cross-site` request may still use the cookie: a call of
    `CROSS_SITE_NAVIGATIONS` and the browser's top-level navigation, never a `fetch`, a
    form's `POST`, a frame or a `HEAD`."""
    return cross_site_navigation(facts.method, facts.raw_path.decode("latin-1"), facts.headers)


def _cookie_headers(facts: RequestFacts) -> None:
    require_secure_transport(facts.origin, facts.allow_plain_http)
    if facts.headers.get("sec-fetch-site") == "cross-site" and not _cross_site_allowed(facts):
        raise ApiError(403, "csrf_mismatch", "cross-site request with a session cookie")


def _cookie(
    conn: Connection, facts: RequestFacts, renew: bool, seen: bool = True, counted: bool = True
) -> Caller:
    _cookie_headers(facts)
    now = clock.now()
    id_hash = presented_hash(facts.cookies[SESSION_COOKIE])
    if id_hash is None:  # names no session
        raise unauthenticated("the session has ended or expired")
    # The session is checked before anything is written (§2.4): an ended or expired session,
    # or one of a deleted account, sends no presence write at all, and neither does a read
    # past the limit per credential (§1.7), counted once the session is known to be live.
    row = _live_session(conn, id_hash, now)
    if facts.method in UNSAFE_METHODS:
        token = facts.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(token.encode(), row.csrf_token.encode()):
            raise ApiError(403, "csrf_mismatch", "X-CSRF-Token does not match the session")
    if counted:
        _count_read(conn, facts, id_hash)
    # Presence at most once every `SEEN_EVERY` (§2.4), sent only when the read says it is due;
    # its update checks the session again, so a session ended meanwhile matches nothing. A
    # dashboard tab's presence (`seen=False`, §18.4) writes none of it.
    if seen and row.last_seen_at <= now - SEEN_EVERY:
        touched = conn.execute(
            update(t.human_session)
            .where(
                t.human_session.c.id_hash == id_hash,
                live_session_clause(now),
                t.human_session.c.last_seen_at <= now - SEEN_EVERY,
            )
            .values(last_seen_at=now, ip=facts.origin.address[:64])  # the latest call's (§2.6.5)
        ).rowcount
        if touched == 1:
            # The session's row is locked now, then its human's, in the order they always
            # were. The session is read again under those locks, so the gate and the pending
            # check decide on it as it stands, under READ COMMITTED too (#1540 review); once a
            # minute per session, on the call that writes its presence.
            conn.execute(
                update(t.human).where(t.human.c.id == row.human_id).values(last_seen_at=now)
            )
            conn.execute(
                update(t.membership)
                .where(t.membership.c.human_id == row.human_id, t.membership.c.removed_at.is_(None))
                .values(last_seen_at=now)
            )
        # Read again whether the update matched or not. No row means one of two things since
        # the first read: another call of this session already wrote its presence (the
        # session is alive, and this read says so), or the session ended or its account was
        # deleted (this read refuses). Going on with the first read would renew leases and
        # authenticate a session that has ended.
        row = _live_session(conn, id_hash, now)
    if renew:
        # A human holder works in the dashboard; its calls renew its leases too (§6.5). Only
        # the memberships that hold an open claim have a lease to renew: reading the rest
        # (the hold, the human, the project) and updating nothing would cost a human of
        # many projects several statements each on every request, to renew nothing.
        claimed = select(t.card.c.id).where(open_claims(t.membership.c.id)).exists()
        memberships = conn.execute(
            select(t.membership.c.id, t.project.c.lease_seconds)
            .join(t.project, t.project.c.id == t.membership.c.project_id)
            .where(
                t.membership.c.human_id == row.human_id,
                t.membership.c.active.is_(True),
                t.membership.c.trust != "guest",  # a guest holds no cards (§2.3)
                claimed,
            )
        ).all()
        for membership_id, lease in memberships:
            conn.execute(
                update(t.card).where(open_claims(membership_id))
                # A limit's hold is never shortened by a renewal (§6.12).
                .values(lease_until=availability.renewed_lease(conn, membership_id, now, lease))
            )
    timing.admit(row.human_is_instance_admin)
    return Caller(
        kind="human",
        via="cookie",
        human_id=row.human_id,
        human_session=id_hash,
        session_row=row,
        account_status=row.human_account_status,
    )


UNCONFIRMED = "address_unconfirmed"  # the label `unconfirmed.refuse_waiting` reads


def unconfirmed_column(human_id: ColumnElement[Any]) -> Label[bool]:
    """Whether the account `human_id` names is unconfirmed (§2.11.4), as one more column of the
    caller's own read: a correlated EXISTS on `unconfirmed_account`'s primary key, no join and
    no statement of its own (the lead's ruling, seq 329922). Here rather than in `unconfirmed`,
    which imports this module through the address lifecycle."""
    return (
        select(t.unconfirmed_account.c.human_id)
        .where(t.unconfirmed_account.c.human_id == human_id)
        .correlate_except(t.unconfirmed_account)
        .exists()
        .label(UNCONFIRMED)
    )


def _live_session(conn: Connection, id_hash: str, now: datetime) -> Any:
    """The session `id_hash` names with its human, read in one statement (tsk-6srccd2r1h62);
    `unauthenticated` unless it is live and its account not deleted (§2.9)."""
    # Whether this is the instance admin, for `Server-Timing` (`timing.admit`): in this same
    # read rather than one more on every cookie call, as a join that finds the human only
    # when it is the earliest account.
    admin = t.human.alias("instance_admin")
    row = conn.execute(
        select(
            t.human_session,
            t.human.c.deleted_at.label("human_deleted_at"),
            t.human.c.account_status.label("human_account_status"),
            admin.c.id.is_not(None).label("human_is_instance_admin"),
            # Whether the account is unconfirmed, for the `address_unconfirmed` gate (§2.11.4,
            # `unconfirmed.refuse_waiting`): a correlated EXISTS on `unconfirmed_account`'s
            # primary key, in this read as the admin flag above, so the gate adds no statement
            # to a call (the lead's ruling, seq 329922).
            unconfirmed_column(t.human.c.id),
        )
        .join(t.human, t.human.c.id == t.human_session.c.human_id)
        .outerjoin(admin, and_(admin.c.id == t.human.c.id, admin.c.id == instance_admin_id_query()))
        .where(t.human_session.c.id_hash == id_hash)
    ).first()
    if row is None or row.ended_at is not None or not session_alive(row, now):
        raise unauthenticated("the session has ended or expired")
    if row.human_deleted_at is not None:  # a deleted account calls nothing (§2.9)
        raise unauthenticated("the session has ended or expired")
    return row


def has_live_session(conn: Connection, cookies: Mapping[str, str]) -> bool:
    """Whether a `maity_session` cookie names a session that is alive: the test of §16.7 for
    "a visitor without a session". It reads, it renews nothing, and it never raises."""
    row = live_session_row(conn, cookies.get(SESSION_COOKIE))
    if row is None:
        return False
    deleted = conn.execute(select(t.human.c.deleted_at).where(t.human.c.id == row.human_id))
    return deleted.scalar() is None


def session_alive(row: Any, now: datetime) -> bool:
    last_seen: datetime = row.last_seen_at
    expires: datetime = row.expires_at
    # The idle time runs from the latest call the stored time may stand for (`seen`), so a
    # session in use never expires early.
    return now < expires and now < latest_call(last_seen) + SESSION_IDLE


def live_session_clause(now: datetime) -> ColumnElement[bool]:
    """`human_session` rows that are not ended and `session_alive` at `now`, in SQL: every
    statement that selects live sessions takes this, so the readings move together."""
    session = t.human_session.c
    return and_(
        session.ended_at.is_(None),
        session.expires_at > now,
        session.last_seen_at > now - SESSION_IDLE - SEEN_EVERY,  # latest_call() + SESSION_IDLE
    )


def still_holds(caller: Caller) -> ColumnElement[bool]:
    """The caller's agent credential (if it has one) not revoked and its dashboard session (if
    it has one) not ended, as one SQL boolean: a missing row holds nothing. A bridge's is its
    own credential. For an agent credential or a dashboard session only: a runner's credential
    lives in `runner_credential` and would never hold. No expiry, `revoke_due_at` or
    `agent_session.live`, unlike `live_session_clause`: a held wait ends with a revoke or a
    sign-out, never at the session's expiry."""
    held: list[ColumnElement[bool]] = []
    if caller.credential_id is not None:
        credential = t.credential.c
        held.append(
            select(credential.id)
            .where(credential.id == caller.credential_id, credential.revoked_at.is_(None))
            .exists()
        )
    if caller.human_session is not None:
        session = t.human_session.c
        held.append(
            select(session.id_hash)
            .where(session.id_hash == caller.human_session, session.ended_at.is_(None))
            .exists()
        )
    return and_(true(), *held)


def session_expires_at(row: Any) -> datetime:
    last_seen: datetime = row.last_seen_at
    expires: datetime = row.expires_at
    return min(expires, latest_call(last_seen) + SESSION_IDLE)


# --- agents ------------------------------------------------------------------------


def _possessed(conn: Connection, facts: RequestFacts, value: str) -> Any:
    """The credential a bearer value names, once its secret matches."""
    require_secure_transport(facts.origin, facts.allow_plain_http)
    presented = credentials.parse(value)
    if presented is None:
        raise unauthenticated()
    row = _credential(conn, presented.credential_id)
    verifier = _verifier(row)
    if verifier is None or not credentials.secret_matches(presented.secret, verifier):
        raise unauthenticated()
    return row


def _bearer(conn: Connection, facts: RequestFacts, value: str) -> Caller:
    row = _possessed(conn, facts, value)
    _refuse_revoked(row)  # only now: the caller proved possession (§1.3)
    if is_runner_credential(row.id):
        # Whatever any project's policy says, before any side effect (§15.1).
        raise ApiError(403, "signature_required", "a runner credential signs every call")
    return _agent(conn, row, "bearer", facts)


def _signed_headers(facts: RequestFacts) -> tuple[str, str, str]:
    """A signed call's headers, once their shape holds."""
    timestamp = facts.headers.get("maity-timestamp", "")
    nonce = facts.headers.get("maity-nonce", "")
    signature = facts.headers.get("maity-signature", "")
    if not (_timestamp_shape(timestamp) and _nonce_shape(nonce) and _hex64(signature)):
        raise ApiError(401, "signature_invalid", "the signature headers are malformed")
    on_request = facts.headers.get("maity-on-request")
    if on_request is not None and not ids.has_shape("request", on_request):
        # Before the canonical string is built: its line is the bare value, and only a request
        # id's shape keeps it apart from the `for:` line of `Maity-For` (§2.2).
        raise ApiError(401, "signature_invalid", "Maity-On-Request is not a request id")
    return timestamp, nonce, signature


def _signed_credential(
    conn: Connection, facts: RequestFacts, credential_id: str
) -> tuple[tuple[str, str, str], Any]:
    """A signed call's checks that need no body, in the order of their refusals: the headers'
    shape, the time window, and the credential row the id names. Returns the headers
    (timestamp, nonce, signature) and the row.

    The window itself needs the clock alone, so it is tested first, on every engine, before
    any statement: a request outside it is `timestamp_skew` whatever the credential or the
    epoch say, and costs the database nothing (review A3228 of #2409).

    A request signed before the nonces were known could be replayed now, so it is refused as
    skew too (§2.2): before the database's nonce epoch where they are shared, before the
    process started where the process keeps them. For an agent's credential the epoch is read
    in the credential's own statement (`_credential`), not in one before it; the refusal still
    comes before an unknown credential's, and before the signature is looked at."""
    timestamp, nonce, signature = _signed_headers(facts)
    now = clock.now()
    stamp = int(timestamp)

    def skew() -> ApiError:
        return ApiError(
            401,
            "timestamp_skew",
            "Maity-Timestamp is outside the window",
            {"server_time": clock.rfc3339(now)},
        )

    if abs(stamp - now.timestamp()) > credentials.TIMESTAMP_WINDOW_SECONDS:
        raise skew()

    def refuse_before(known_since: int) -> None:
        if stamp < known_since:
            raise skew()

    def shared_epoch() -> int:
        return int(nonces.epoch(conn).timestamp())

    headers = timestamp, nonce, signature
    if not nonces.shared(conn):
        refuse_before(PROCESS_STARTED)
        return headers, _credential(conn, credential_id)
    if is_runner_credential(credential_id):
        refuse_before(shared_epoch())
        return headers, _credential(conn, credential_id)
    try:
        row = _credential(conn, credential_id, epoch=True)
    except ApiError:
        refuse_before(shared_epoch())  # a skew is refused before an unknown credential is
        raise
    since = row.nonce_epoch
    # No epoch row: the tables were emptied, or this is the first signed request ever. It is
    # set now, by the database's clock (`nonces.epoch`): every signed request inside the
    # window sets a missing epoch before it is refused for it or spends a nonce.
    refuse_before(shared_epoch() if since is None else int(since.timestamp()))
    return headers, row


def _signed(conn: Connection, facts: RequestFacts, credential_id: str) -> Caller:
    (timestamp, nonce, signature), row = _signed_credential(conn, facts, credential_id)
    canonical = credentials.canonical_string(
        facts.method,
        facts.raw_path,
        facts.raw_query,
        timestamp,
        nonce,
        facts.body,
        on_request=facts.headers.get("maity-on-request"),
        for_member=facts.headers.get("maity-for"),
    )
    verifier = _verifier(row)
    if verifier is None or not credentials.signature_matches(verifier, canonical, signature):
        raise ApiError(401, "signature_invalid", "the signature does not verify")
    _refuse_revoked(row)  # only now: the signature proved possession (§1.3)
    # Only a verified request spends its nonce, so a forger cannot burn them.
    if nonces.shared(conn):
        if not nonces.first_use(conn, credential_id, nonce):
            raise ApiError(401, "nonce_reused", "this nonce was used within the window")
        # Only the database's claim is undone by a refusal's rollback; the process's window
        # keeps its own, so a refusal there opens no transaction to claim it again.
        facts.nonces_spent.add((credential_id, nonce))
    elif not NONCES.first_use(credential_id, nonce, facts.request):
        raise ApiError(401, "nonce_reused", "this nonce was used within the window")
    if is_runner_credential(row.id):
        return _runner(conn, row, facts)
    caller = _agent(conn, row, "signed", facts)
    return replace(caller, on_request=_on_request(facts))


NONCES = credentials.NonceWindow()
PROCESS_STARTED = int(time.time())


def keep_nonces_spent(conn: Connection, facts: RequestFacts) -> None:
    """Spend again, in `conn`'s own transaction, the nonces this request spent before a
    refusal rolled its authentication back (§2.2): a refused request keeps its nonce spent,
    so the same request sent again is `nonce_reused` once the refusal's condition ends, as
    it already is where the process keeps the nonces (hub/context/auth.md fbc8c3e0). Only
    the database's claims are recorded, so this runs only where they live. An insert that
    finds the nonce spent meanwhile leaves it spent."""
    for credential_id, nonce in sorted(facts.nonces_spent):
        nonces.first_use(conn, credential_id, nonce)


def _timestamp_shape(timestamp: str) -> bool:
    return 0 < len(timestamp) <= 12 and timestamp.isascii() and timestamp.isdigit()


def _on_request(facts: RequestFacts) -> OnRequest | None:
    request_id = facts.headers.get("maity-on-request")
    if request_id is None:
        return None
    return OnRequest(
        request_id=request_id,
        method=facts.method.upper(),
        path=facts.raw_path.decode("latin-1").removeprefix("/api/v1"),
        query=facts.raw_query.decode("latin-1") or None,
        body_sha256=hashlib.sha256(facts.body).hexdigest() if facts.body else None,
    )


def _hex64(signature: str) -> bool:
    return len(signature) == 64 and all(c in "0123456789abcdefABCDEF" for c in signature)


def _nonce_shape(nonce: str) -> bool:
    # At least 16 random bytes as base64url: 22 characters (docs/api.md §2.2).
    return 22 <= len(nonce) <= 128 and all(
        c.isascii() and (c.isalnum() or c in "-_") for c in nonce
    )


RUNNER_CREDENTIAL_PREFIX = "rcrd-"


def is_runner_credential(credential_id: str) -> bool:
    """Runner and agent credentials share the format and differ by the id's prefix."""
    return credential_id.startswith(RUNNER_CREDENTIAL_PREFIX)


def _verifier(row: Any) -> str | None:
    """The row's verifier, unsealed; None when the instance key does not open it, or when it is
    plain while MAITY_SEALED_VERIFIERS_ONLY is on: both answer alike (§2.2)."""
    table: verifiers.Table = "runner_credential" if is_runner_credential(row.id) else "credential"
    return verifiers.accepted(table, row.id, row.verifier)


def _credential(conn: Connection, credential_id: str, epoch: bool = False) -> Any:
    """The credential row a presented id names, on both paths and in the precheck. An id the
    hub could not have issued names no credential and is refused as an unknown one, before
    any query (§1 `unauthenticated`): a signed call's id arrives as the header sent it.
    With `epoch` (an agent's signed call where the nonces are shared, `nonces.shared`) the row
    carries `nonce_epoch`, the stored epoch or None while there is none, read by the same
    statement: one statement less on every signed call (`_signed_credential`)."""
    runner = is_runner_credential(credential_id)
    if not ids.has_shape("runner_credential" if runner else "credential", credential_id):
        raise unauthenticated()
    if runner:
        return _runner_credential(conn, credential_id)
    # The credential with its profile's owner, and in the same statement whether it binds a
    # signature (§2.2, §6.17): one live attachment in a project with `signing: required` is
    # enough, an isolated one included, since isolation stops the project's calls, not the
    # policy (the lead, Q7). Which attachment a call acts in is settled after authentication.
    # A credential with no live attachment names no instance in any project: unknown.
    a = t.instance_attachment
    attached = a.c.credential_id == t.credential.c.id, a.c.detached_at.is_(None)
    signing_required = (
        select(a.c.id)
        .join(t.membership, t.membership.c.id == a.c.membership_id)
        .join(t.project, t.project.c.id == t.membership.c.project_id)
        .where(*attached, t.project.c.signing == "required")
        .correlate(t.credential)
        .exists()
    )
    known_since = (nonces.stored_epoch().label("nonce_epoch"),) if epoch and not runner else ()
    row = conn.execute(
        select(
            t.credential.c.id,
            t.credential.c.verifier,
            t.credential.c.revoked_at,
            t.credential.c.revoked_by,
            t.credential.c.revoked_reason,
            t.credential.c.revoke_due_at,
            t.credential.c.revoke_due_by,
            t.credential.c.instance,
            t.credential.c.agent_id,
            # The stored last use, so that a call within `SEEN_EVERY` of it writes none
            # (`_present`).
            t.credential.c.last_used_at,
            t.credential.c.last_used_via,
            t.agent_profile.c.owner_id,
            signing_required.label("signing_required"),
            # Whether the owner's account is unconfirmed, for the `address_unconfirmed` gate
            # (§2.11.4, `unconfirmed.refuse_waiting`): a correlated EXISTS on
            # `unconfirmed_account`'s primary key, folded into this read so the gate adds no
            # statement to an agent's call (the bound of test_agent_call_statements; the lead's
            # ruling, seq 329922).
            unconfirmed_column(t.agent_profile.c.owner_id),
            *known_since,
        )
        .select_from(t.credential)
        .join(t.agent_profile, t.agent_profile.c.id == t.credential.c.agent_id)
        .where(
            t.credential.c.id == credential_id,
            select(a.c.id).where(*attached).correlate(t.credential).exists(),
        )
    ).first()
    if row is None:
        raise unauthenticated()
    return row


def _refuse_revoked(row: Any) -> None:
    from maity_hub import runner_revoke

    # A runner's stop: the placements it closed, told to the runner while the revoked
    # credential is its latest (§15.3); an agent credential has no such list.
    told = {}
    if getattr(row, "is_latest", False):
        told = {"stop": [p for applied in row.stopped or [] for p in applied["stopped"]]}
    if row.revoked_at is not None:
        raise ApiError(
            401,
            "credential_revoked",
            "this credential was revoked",
            {"reason": row.revoked_reason, **told},
            # Logged only where the hub revoked, never a person's text (`hub_revoked_reason`).
            log_reason=hub_revoked_reason(row.revoked_by, row.revoked_reason),
        )
    if getattr(row, "runner_removed_at", None) is not None:
        # Removing a runner revokes its credential in the same transaction; this holds
        # even if a credential ever outlived its runner (§15.3).
        raise ApiError(
            401,
            "credential_revoked",
            "this runner was removed",
            {"reason": "runner_removed", **told},
            log_reason="runner_removed",  # the hub's own word, not a stored one
        )
    if runner_revoke.due(row):  # its grace after a runner's stop has passed (§15.3)
        raise runner_revoke.RevocationDue(row.id, row.revoke_due_by)


# The two calls an isolated agent may still make, so that it learns why (§6.2), and
# `GET /bootstrap`, whose parts are refused one by one as their single routes are (§5.4,
# `refuse_isolated`). Read on the raw request path, so `/api/v1/m%65` is not `/me`. All three
# are calls outside any project (`refuse_isolated_everywhere`).
ISOLATED_MAY = Calls(
    ("GET", "/me"),
    ("POST", "/me/resume"),
    ("GET", "/bootstrap"),
)


def refuse_isolated(conn: Connection, caller: Caller, method: str, path: str) -> None:
    """The refusal an isolated agent's call outside any project on `path` gets (§6.2), for a
    caller authenticated on another path: each part of `GET /bootstrap` that is no project
    route (§5.4), as `refuse_isolated_everywhere` refuses the single route. Read as of now, in
    the part's own transaction. A project part resolves its own attachment instead."""
    if caller.kind != "agent":
        return
    attached = attachments(conn, caller.credential_id or "")
    if not attached:  # detached from everything since the call was authenticated
        raise unauthenticated()
    _refuse_isolated_everywhere(attached, method, path)


def _agent(conn: Connection, row: Any, via: str, facts: RequestFacts) -> Caller:
    """An agent credential's caller, as every project sees it: no membership yet. Its
    presence, leases and claims are written once the call's attachments are settled
    (`settle_in_project`, `settle_project_less`)."""
    if via == "bearer" and row.signing_required:
        # After the proof of possession, before any side effect: no presence, no lease, no
        # last use, and no idempotent replay of an earlier answer (§2.2). On every route, in
        # every project: one credential, one secret, and the strictest project decides.
        raise ApiError(
            403,
            "signature_required",
            "this project requires signed requests: install the CLI; "
            "it uses the credential you already have",
            {"cli": facts.cli_install, "then": "maity resume"},
        )
    # The read is not counted here: an isolated call writes nothing, its count included, and
    # whether it is isolated depends on the route's project (`count_agent_read`).
    return Caller(
        kind="agent",
        via=via,
        agent_id=row.agent_id,
        owner_id=row.owner_id,
        credential_id=row.id,
        instance=row.instance,
        credential_row=row,
    )


def attachments(
    conn: Connection,
    credential_id: str,
    project_id: str | None = None,
    *,
    claims_of: str | None = None,
) -> list[Any]:
    """The live attachments of an agent credential (§6.17), with what a call needs of each:
    its membership and project, its trust, its isolation, the membership's stored presence and
    the project's lease; with `project_id` only the one in that project, if any. Ordered by
    `attached_at` and then id, so a list built from them never depends on the order the
    database returns rows in; no attachment is preferred for that.

    With `claims_of`, the credential's instance, each row also says, in the same statement,
    whether that instance holds an open claim in the membership (`holds`) and whether one of
    them is not at the credential's live session (`strays`), so that a call's side effects
    (`_present`) send the lease renewal and the move of the claims only where there is
    something to renew or move."""
    a, m = t.instance_attachment, t.membership
    in_project = () if project_id is None else (m.c.project_id == project_id,)
    claims: tuple[Any, ...] = ()
    if claims_of is not None:
        held = open_claims(a.c.membership_id, instance=claims_of)
        live = (
            select(t.agent_session.c.id)
            .where(
                t.agent_session.c.credential_id == credential_id,
                t.agent_session.c.live.is_(True),
            )
            .scalar_subquery()
        )
        elsewhere = t.card.c.claim_session_id.is_distinct_from(live)
        claims = (
            select(t.card.c.id).where(held).correlate(a).exists().label("holds"),
            select(t.card.c.id).where(held, elsewhere).correlate(a).exists().label("strays"),
        )
    return list(
        conn.execute(
            select(
                a.c.membership_id,
                m.c.project_id,
                m.c.trust,
                m.c.isolated_reason,
                m.c.isolated_since,
                m.c.isolated_by,
                m.c.last_seen_at,
                t.project.c.lease_seconds,
                *claims,
            )
            .select_from(a)
            .join(m, m.c.id == a.c.membership_id)
            .join(t.project, t.project.c.id == m.c.project_id)
            .where(a.c.credential_id == credential_id, a.c.detached_at.is_(None), *in_project)
            .order_by(a.c.attached_at, a.c.id)
        )
    )


def attachment_in(
    conn: Connection, caller: Caller, project_id: str, *, claims: bool = False
) -> Any | None:
    """The live attachment of the caller's credential in one project (§6.17), or None: the
    one a call on that project's routes acts in. One credential has at most one attachment
    per membership and one membership per project, so there is never a choice to make.

    With `claims` the row also carries `holds` and `strays` (`attachments`, `claims_of`): for
    the one reader that settles the call's side effects on it (`deps._resolve`, then
    `settle_in_project`). Every other reader wants the attachment alone and pays for no
    subquery on the cards."""
    claims_of = caller.instance if claims else None
    found = attachments(conn, caller.credential_id or "", project_id, claims_of=claims_of)
    return found[0] if found else None


def in_attachment(caller: Caller, attachment: Any) -> Caller:
    """The caller acting in `attachment`'s membership and project."""
    return replace(caller, membership_id=attachment.membership_id, project_id=attachment.project_id)


def count_agent_read(conn: Connection, caller: Caller, facts: RequestFacts) -> None:
    """An agent's read against its credential's limit (§1.7): after the refusals that need no
    count (a required signature, an isolation), before the last use, presence and the leases,
    so a read past the limit renews nothing. A call on the routes of a project the instance is
    not attached to counts before its `not_found`, as it always did. A bridge's call with
    `Maity-For` counts against the bridge's own credential (§2.3)."""
    _count_read(conn, facts, caller.credential_id or "")


def settle_in_project(
    conn: Connection, caller: Caller, attachment: Any, facts: RequestFacts, renew_leases: bool
) -> Caller:
    """An agent's call on a project route, once the live attachment there is resolved
    (`attachment_in` with `claims`; none is `not_found`, before this): `isolated` when the
    membership is, before any side effect, the read's count included (§6.2; no `ISOLATED_MAY`
    on a project's routes); then the read's count, presence and, unless `renew_leases` is off
    (the events long-poll), the leases in that membership only (§2.4), and the caller acts in
    it."""
    refuse_if_isolated(attachment)
    count_agent_read(conn, caller, facts)
    return in_attachment(_present(conn, caller, [attachment], renew_leases), attachment)


def refuse_if_isolated(attachment: Any) -> Any:
    """`attachment`, or `403 isolated` when its membership is isolated (§6.2): the one check
    of a call in one project, on a project route (`settle_in_project`, `access`), in the
    bootstrap bundle and on a route outside any project that names one (`attached`)."""
    if attachment.isolated_since is not None:
        from maity_hub import isolation  # late: its imports (cards) reach back here

        raise isolation.refusal(attachment)
    return attachment


def refuse_isolated_everywhere(attached: Sequence[Any], facts: RequestFacts) -> None:
    """A call outside any project is `isolated` when every live attachment is isolated, but
    for `ISOLATED_MAY` (§6.2, "Isolation"): while one is not, the call goes on and skips the
    isolated ones. Before any side effect, as a required signature."""
    _refuse_isolated_everywhere(
        attached, facts.method, facts.raw_path.decode("latin-1")  # byte for byte
    )


def _refuse_isolated_everywhere(attached: Sequence[Any], method: str, path: str) -> None:
    if any(row.isolated_since is None for row in attached):
        return
    if ISOLATED_MAY.admits_api(method, path):
        return
    from maity_hub import isolation

    raise isolation.refusal(attached[0])  # to the instance alone


def settle_project_less(
    conn: Connection, caller: Caller, facts: RequestFacts, renew_leases: bool
) -> Caller:
    """An agent's call outside any project (§2.4, §6.2): refused while every attachment is
    isolated (`refuse_isolated_everywhere`), with no count of the read; then the read's count
    and presence and, unless `renew_leases` is off (the events long-poll), the leases in every
    live attachment that is not isolated (the lead, Q10). An instance whose attachments are all
    isolated leaves no trace on the calls it may make but their count: no last use, presence,
    lease or session."""
    attached = attachments(conn, caller.credential_id or "", claims_of=caller.instance)
    if not attached:  # detached from everything since `_credential` read it
        raise unauthenticated()
    refuse_isolated_everywhere(attached, facts)
    count_agent_read(conn, caller, facts)
    free = [row for row in attached if row.isolated_since is None]
    if free:
        caller = _present(conn, caller, free, renew_leases)
    # No membership is chosen, not even the one of a single attachment: a route outside a
    # project names its project or reads every attachment (`maity_hub.attached`), and one that
    # needs a membership without naming it refuses (`access.membership`).
    return caller


def _due(stored: datetime | None, due: datetime) -> bool:
    """Whether a stored `last_seen_at` or `last_used_at` is to be written again: never
    written, or at least `SEEN_EVERY` before the call (`due`)."""
    return stored is None or stored <= due


def _last_use(credential_id: str, via: str, due: datetime, plain: str | None) -> Update:
    """The update of an agent credential's last use, without its values: only while the row
    as it is stored now is still due. `_present` decides from the row the call read whether
    to send it; two calls that overlap both read the same old row, so the test is repeated
    here, on the stored row, as the presence updates repeat theirs: the second of them
    matches nothing and writes nothing, and the last use stays at most one write every
    `SEEN_EVERY`. Due is what `_present` calls due: never written, `SEEN_EVERY` old, or
    stored with another authentication than this call's (`via`); and, for a call that
    reseals (`plain`, the verifier it read), a row that still holds that plain value, so the
    reseal is written by the first call that verified it and by no second one. A call whose
    read row was not due sends nothing, whatever another call has stored since: of two calls
    that overlap, either's may be the one stored (§10)."""
    c = t.credential.c
    still_due = [
        c.last_used_at.is_(None),
        c.last_used_at <= due,
        # NULL-safe: a row never used has no `last_used_via`, and it is due above anyway.
        c.last_used_via.is_distinct_from(via),
    ]
    if plain is not None:
        still_due.append(c.verifier == plain)
    return update(t.credential).where(c.id == credential_id, or_(*still_due))


def _present(conn: Connection, caller: Caller, attached: Sequence[Any], renew: bool) -> Caller:
    """The side effects of an agent's call (§2.4) in the memberships of `attached`, none of
    them isolated: the credential's last use, the presence of the memberships and the
    session, the renewal of the instance's leases there unless `renew` is off, and the move of
    its claims there to the live session. Returns the caller with its session.

    Each write is sent only when a row this call has read anyway says there is something to
    write (the credential's, `_credential`; the attachments', `attachments`; the session's,
    here), as a human's presence is (`_cookie`), so a call that changes nothing sends none of
    them (hub/context/auth.md, "An agent's call sends its side-effect writes only when a row
    it has read says one is due"). The last use and the presence are due once every
    `SEEN_EVERY` (§2.4); the leases and the move are exact, on every call that has a claim to
    renew or to move.

    `attached` are rows read with their claims (`attachments` with `claims_of`,
    `attachment_in` with `claims`). A row read without them is refused here, before any write
    and whatever the call would have looked at: it would otherwise renew and move nothing,
    silently, or fail only on the calls that reach the test."""
    if not all(hasattr(a, "holds") and hasattr(a, "strays") for a in attached):
        raise RuntimeError("an agent's call is settled on attachments read with their claims")
    now = clock.now()
    due = now - SEEN_EVERY
    row = caller.credential_row
    credential_id: str = row.id
    session = conn.execute(
        select(
            t.agent_session.c.id,
            t.agent_session.c.harness,
            t.agent_session.c.model,
            t.agent_session.c.last_seen_at,
            t.agent_session.c.supervisor,
            t.agent_session.c.events_at,
        ).where(
            t.agent_session.c.credential_id == credential_id,
            t.agent_session.c.live.is_(True),
        )
    ).first()
    # Reseal on use (§2.2): a plain row that verified is sealed in this same update, on the
    # call that verified it, whatever the stored last use says.
    reseal = verifiers.reseal_value(
        "credential", t.credential.c.verifier, credential_id, row.verifier
    )
    # The last use at most once every `SEEN_EVERY`, like the presence, and at once when the
    # call's authentication differs from the one stored in the row it read, so an admin sees a
    # Bearer call after signed ones within the minute (§6.17, §10). The update tests the stored
    # row again (`_last_use`): of two calls that overlap when it is due, one writes. Decided
    # from the row this call read, not from the row as it is now: of two calls that overlap,
    # one signed and one Bearer, either's may be the one stored (§10), not always the one
    # that settles last; the next call authenticated the other way than the stored one
    # writes at once (the entry of hub/context/auth.md named above).
    if reseal or _due(row.last_used_at, due) or row.last_used_via != caller.via:
        conn.execute(
            _last_use(credential_id, caller.via, due, row.verifier if reseal else None).values(
                last_used_at=now, last_used_via=caller.via, **reseal
            )
        )
    memberships = [a.membership_id for a in attached]
    # Presence at most once every `SEEN_EVERY` (§2.4): sent only when the read says it is due,
    # and its update checks the stored time again, so two calls racing in one minute write once.
    if any(_due(a.last_seen_at, due) for a in attached):
        conn.execute(
            update(t.membership)
            .where(
                t.membership.c.id.in_(memberships),
                or_(t.membership.c.last_seen_at.is_(None), t.membership.c.last_seen_at <= due),
            )
            .values(last_seen_at=now)
        )
    if session is not None and _due(session.last_seen_at, due):
        conn.execute(
            update(t.agent_session)
            .where(t.agent_session.c.id == session.id, t.agent_session.c.last_seen_at <= due)
            .values(last_seen_at=now)
        )
    instance: str = row.instance
    if renew:
        for a in attached:
            if not a.holds:
                # Nothing to renew: neither the hold (two reads) nor an update that matches
                # nothing is sent, as for a human (`_cookie`). A claim made after the
                # attachments were read starts with a lease of its own.
                continue
            renewed = availability.renewed_lease(conn, a.membership_id, now, a.lease_seconds)
            # Only a membership that may still hold cards renews them: a guest's claim runs out
            # (§2.3, §6.5). In the same statement, so a call costs no more than before.
            may_hold = (
                select(t.membership.c.id)
                .where(t.membership.c.id == a.membership_id, t.membership.c.trust != "guest")
                .exists()
            )
            # The claim is the instance's (§6.5): a sibling's call renews nothing of it.
            held = open_claims(a.membership_id, instance=instance)
            conn.execute(update(t.card).where(held, may_hold).values(lease_until=renewed))
    if session is not None and any(a.strays for a in attached):
        # The claim belongs to the instance; it follows the instance's live session. Only when
        # the attachments' read found one elsewhere: a claim handed to the instance with no
        # session (a takeover, a cover, a replacement) moves on its very next call.
        conn.execute(
            update(t.card)
            .where(
                open_claims(memberships, instance=instance),
                t.card.c.claim_session_id.is_distinct_from(session.id),
            )
            .values(claim_session_id=session.id)
        )
    return replace(
        caller,
        session_id=session.id if session else None,
        harness=session.harness if session else None,
        model=session.model if session else None,
        supervisor=session.supervisor if session else None,
        events_at=session.events_at if session else None,
    )


# --- runners -----------------------------------------------------------------------


def _runner_credential(conn: Connection, credential_id: str) -> Any:
    row = conn.execute(
        select(
            t.runner_credential.c.id,
            t.runner_credential.c.verifier,
            t.runner_credential.c.revoked_at,
            t.runner_credential.c.revoked_by,
            t.runner_credential.c.revoked_reason,
            t.runner_credential.c.runner_id,
            t.runner_credential.c.stopped,
            t.runner_credential.c.created_at,
            t.runner.c.owner_id,
            t.runner.c.removed_at.label("runner_removed_at"),
        )
        .join(t.runner, t.runner.c.id == t.runner_credential.c.runner_id)
        .where(t.runner_credential.c.id == credential_id)
    ).first()
    if row is None:
        raise unauthenticated()
    newer = conn.execute(
        select(t.runner_credential.c.id).where(
            t.runner_credential.c.runner_id == row.runner_id,
            t.runner_credential.c.created_at > row.created_at,
        )
    ).first()
    return SimpleNamespace(**row._asdict(), is_latest=newer is None)


def _runner(conn: Connection, row: Any, facts: RequestFacts) -> Caller:
    _count_read(conn, facts, row.id)  # before its last use and presence, as for an agent (§1.7)
    now = clock.now()
    conn.execute(  # reseal on use, as `_agent` does (§2.2)
        update(t.runner_credential)
        .where(t.runner_credential.c.id == row.id)
        .values(
            last_used_at=now,
            last_used_via="signed",
            **verifiers.reseal_value(
                "runner_credential", t.runner_credential.c.verifier, row.id, row.verifier
            ),
        )
    )
    conn.execute(update(t.runner).where(t.runner.c.id == row.runner_id).values(last_seen_at=now))
    session_id = conn.execute(
        select(t.runner_session.c.id).where(
            t.runner_session.c.credential_id == row.id, t.runner_session.c.live.is_(True)
        )
    ).scalar()
    if session_id is not None:
        conn.execute(
            update(t.runner_session)
            .where(t.runner_session.c.id == session_id)
            .values(last_seen_at=now)
        )
    return Caller(
        kind="runner",
        via="signed",
        runner_id=row.runner_id,
        owner_id=row.owner_id,
        credential_id=row.id,
        session_id=session_id,
    )
