"""The ASGI application."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from importlib.resources import files
from string import Template
from typing import Protocol

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.routing import Mount

from maity_hub import (
    API_VERSION,
    __version__,
    attachment_store,
    attachments,
    availability,
    chat_gate,
    commitment,
    cross_owner,  # noqa: F401  (registers the cross-owner consent proposal)
    errors,
    foreign_agent,  # noqa: F401  (registers the consent for another owner's agent)
    forge,
    forge_access,
    forge_identity,
    forge_recheck,
    handles,
    idempotency,
    images,
    invitations,  # also registers the proposal of an invitation by handle (§3.4)
    join_line,
    landing_files,
    languages,
    listening,
    longpoll,  # noqa: F401  (subscribes the long-poll to new events)
    motifs,
    namespace,
    not_listening,
    not_listening_digest,
    org_invitations,
    probe,
    public_agents,  # noqa: F401  (registers the kind of page)
    public_cards,  # noqa: F401  (registers the kind of page)
    public_orgs,  # noqa: F401  (registers the kind of page)
    public_pages,
    public_people,  # noqa: F401  (registers the kind of page)
    public_project_views,  # noqa: F401  (registers the kind of page)
    public_projects,  # noqa: F401  (registers the kind of page)
    public_snapshot,
    read_limits,
    registration_accounts,
    reports,
    request_stats,
    route_limits,
    rules,
    secretbox,
    serving,
    shared_budget,
    shared_counts,
    takeovers,
    timing,
    wakeups,
    write_guard,
)
from maity_hub import admin as instance_admin
from maity_hub.auth import device_codes as codes
from maity_hub.auth import known_sources, mail_factor, second_factor, verifiers
from maity_hub.auth import sign_in_settings as sign_in
from maity_hub.compression import Compression
from maity_hub.config import ConfigError, Settings
from maity_hub.db import (
    APPLICATION_SERVING,
    current_revision,
    head_revision,
    make_async_engine,
    make_engine,
    make_health_engine,
    make_shared_engine,
)
from maity_hub.errors import database_unavailable, error_response
from maity_hub.events import transaction
from maity_hub.forge_webhook import check_secrets
from maity_hub.mail import outbox
from maity_hub.mail import settings as mail
from maity_hub.mail.environment import MailConfigError
from maity_hub.middleware import HubMiddleware
from maity_hub.notifications import mailer
from maity_hub.routes import (
    admin,
    agent_chats,
    agents,
    avatars,
    badges,
    board,
    bridges,
    briefing_view,
    briefings,
    chat_access,
    contract_text,
    conversations,
    cross_chats,
    decision_model,
    device_codes,
    duties,
    email_sign_in,
    forge_credentials,
    forge_links,
    forge_token,
    forge_webhook,
    joins,
    jour_fixe,
    keep_the_why,
    limit,
    mail_links,
    mail_settings,
    me_session,
    member_settings,
    members,
    memory,
    notification_settings,
    notifications,
    oauth,
    overview,
    pages,
    password_reset,
    placements,
    preferences,
    project_images,
    project_limits,
    project_messages,
    projects,
    register_page,
    requests,
    roles,
    runner,
    runners,
    seo,
    sign_in_settings,
    swarm,
    tasks,
    ticker,
)
from maity_hub.routes import approved_head as approved_head_routes
from maity_hub.routes import (
    attachments as attachment_routes,
)
from maity_hub.routes import auth as auth_routes
from maity_hub.routes import auth_pages as auth_pages_routes
from maity_hub.routes import bootstrap as bootstrap_routes
from maity_hub.routes import events as events_routes
from maity_hub.routes import (
    identities as identity_routes,
)
from maity_hub.routes import invitations as invitation_routes
from maity_hub.routes import landing as landing_routes
from maity_hub.routes import legal as legal_routes
from maity_hub.routes import (
    limits as limits_routes,
)
from maity_hub.routes import maintenance as maintenance_routes
from maity_hub.routes import me as me_routes
from maity_hub.routes import orgs as orgs_routes
from maity_hub.routes import people as people_routes
from maity_hub.routes import probe as probe_routes
from maity_hub.routes import registration as registration_routes
from maity_hub.routes import reports as report_routes
from maity_hub.routes import restricted as restricted_routes
from maity_hub.routes import second_factor as second_factor_routes
from maity_hub.routes import site_values as site_values_routes
from maity_hub.routes import takeovers as takeover_routes
from maity_hub.shell import AssetFiles, ShellRoute, asset_versions

log = logging.getLogger(__name__)

MARKDOWN = "text/markdown; charset=utf-8"


class SchemaNotCurrentError(RuntimeError):
    """The database is not at the migration head; `maity-hub migrate` has not run."""


# The order a lifespan stops its background objects in (`Background.stop`), one name per object
# it may start. It is the hand-written order kept exactly, which is the reverse of the starts
# except in three runs that stop in their start order (`pages` and `snapshot`; `reports` to
# `handle_invitations`; `availability` to `digest`). A new object is started in the lifespan
# and named here; a name missing here stops the start (`Background.started`).
STOP_ORDER = (
    "listening",
    "listener",
    "pages",
    "snapshot",
    "load_watch",
    "stats",
    "notify",
    "sweeper",
    "mail",
    "takeovers",
    "duties",
    "jour_fixe",
    "reports",
    "sources",
    "keys",
    "forge_credentials",
    "org_invitations",
    "handle_invitations",
    "registrations",
    "commitment",
    "availability",
    "not_listening",
    "digest",
    "images",
    "probe",
)


class _Runs(Protocol):
    """A background object of the lifespan: a worker thread, the stats reporter, the listener."""

    def start(self) -> object: ...

    def stop(self) -> object: ...


class Background:
    """The background objects one lifespan has started, by their name in `STOP_ORDER`, so that
    whatever ends the lifespan stops exactly those: the shutdown, or a start that raised
    half-way, which used to leave the ones before it running."""

    def __init__(self) -> None:
        self._stops: dict[str, Callable[[], object]] = {}

    def start(self, name: str, runs: _Runs) -> None:
        """Start `runs` and note it; one whose start raises is not stopped."""
        self._known(name)
        runs.start()
        self._stops[name] = runs.stop

    def started(self, name: str, stop: Callable[[], object]) -> None:
        """Note what the lifespan started itself, with how it is stopped (a coroutine function
        is awaited)."""
        self._known(name)
        self._stops[name] = stop

    def _known(self, name: str) -> None:
        if name not in STOP_ORDER or name in self._stops:
            raise ValueError(f"{name!r} is not in STOP_ORDER, or was started twice")

    async def stop(self) -> None:
        """Stop what was started, in `STOP_ORDER`. A stop that raises ends it there, as the
        hand-written list did."""
        for name in STOP_ORDER:
            stop = self._stops.pop(name, None)
            if stop is None:
                continue
            ended = stop()
            if inspect.isawaitable(ended):
                await ended


def serving_engine(settings: Settings) -> Engine:
    """The engine of a serving hub: its share of the pool (`serving.pool_shares`, the async
    engine holds the rest) and the PostgreSQL timeouts of the settings. `maity-hub serve`
    builds it here too, so a setting reaches the engine the hub runs on."""
    return make_engine(
        settings.database_url,
        serving.pool_shares(settings)[0],
        settings.db_max_overflow,
        settings.db_pool_recycle,
        settings.db_statement_timeout,
        settings.db_idle_in_transaction_timeout,
        APPLICATION_SERVING,
    )


def serving_async_engine(engine: Engine, settings: Settings) -> AsyncEngine:
    """The async engine beside `engine`, on the same database: the part carved out of the pool
    share (`serving.pool_shares`) and no overflow on a server database, the sync engine keeping
    the rest; the same timeouts and names."""
    return make_async_engine(
        engine.url,
        serving.pool_shares(settings)[1],
        settings.db_pool_recycle,
        settings.db_statement_timeout,
        settings.db_idle_in_transaction_timeout,
        APPLICATION_SERVING,
    )


def check_startup(engine: Engine, settings: Settings) -> None:
    """What stops a hub before it serves: the schema, the mail settings, the secrets. Raised as
    `SchemaNotCurrentError` or `ConfigError`. Run by every process at its start, and by the
    parent of several workers before it starts them, so a hub that cannot start says so once
    instead of each worker failing and being started again."""
    require_current_schema(engine)
    with engine.connect() as conn:
        holders = namespace.reserved_holders(conn)
        if holders:  # `maity-hub migrate` refuses these; a hub started past it says so
            log.error("words that docs/api.md §16.11 reserves are held: %s", ", ".join(holders))
        kept = namespace.kept_holders(conn)
        if kept:  # reserved for new claims only: the holders keep them
            log.info(
                "handles new accounts may not take are kept by their holders (docs/api.md "
                "§16.11): %s",
                ", ".join(kept),
            )
        held, aliases = handles.unserved_instance_names(conn, settings.forge_instance_namespaces)
        for name in held:
            log.warning(
                "MAITY_FORGE_INSTANCE_NAMESPACES lists %r, which nobody has: it is held for "
                "the operator until it is created or taken off the list (§11.4)",
                name,
            )
        for name in aliases:
            log.warning(
                "MAITY_FORGE_INSTANCE_NAMESPACES lists %r, a former name: its namespace is "
                "served only under its current handle (§11.4)",
                name,
            )
        # Not a refusal: a session of theirs may still set one.
        if instance_admin.without_address(conn):
            log.warning(
                "the instance admin has no verified address, so their password signs them in "
                "nowhere (docs/api.md §2.1); give the account one"
            )
        try:
            mail.check_at_startup(conn, settings.mail, settings.secret_key)
        except MailConfigError as error:
            raise ConfigError(str(error)) from None
        # The environment's `email` takes effect at once, so it may not lock out every
        # human without TOTP at the start (§2.8.8).
        if settings.sign_in_second_factor == "email" and not mail_factor.mail_ready(conn, settings):
            raise ConfigError(
                "MAITY_SIGN_IN_SECOND_FACTOR=email needs complete, enabled mail settings"
            )
    check_secrets(engine, settings.secret_key)
    _, plain = verifiers.check_at_startup(  # read only (§2.2)
        engine, settings.secret_key, settings.seal_verifiers
    )
    # Refused here, not by locking agents out while serving: each would answer as an unknown
    # credential (hub/context/credentials.md).
    if settings.sealed_verifiers_only and plain:
        raise ConfigError(
            f"MAITY_SEALED_VERIFIERS_ONLY=1, but {plain} live credential verifier(s) are "
            "stored unsealed; run `maity-hub seal-verifiers` first"
        )


def start_once(engine: Engine, settings: Settings) -> None:
    """What a start does to the database once, before the hub serves: in the one process, or in
    the parent of several workers before any is spawned, so that they do not race each other
    (hub/context/replicas.md, "Several workers per pod"). Pods starting together are safe too:
    each step is claimed under a lock or is a no-op the second time."""
    with transaction(engine) as conn:  # an event wakes the long-polls once it commits
        # The hub's own generated text is a rules input: a start with other text bumps
        # every project that has not counted it, once (§6.9).
        rules.sync_text(conn)
    # The agents' motifs, read and checked before a page shows one (§6.10): a set that fails
    # the check is logged here and not served. Each worker reads it again on its first use.
    motifs.current()
    # Every public page again before any is served (§16.9), then the safety net's worker.
    public_pages.startup(engine, settings)
    with engine.begin() as conn:
        # A method the environment switched off voids its open codes at once (§2.6.5).
        if not sign_in.device_code_enabled(conn, settings):
            codes.void_open(conn)
        if not sign_in.email_link_enabled(conn, settings):
            from maity_hub.auth import email_links

            email_links.void_open(conn)
        if not sign_in.password_reset_enabled(conn, settings):
            from maity_hub.auth import password_resets

            password_resets.void_open(conn)
        from maity_hub.auth import oauth_flows, oauth_signups

        # A sign-in provider off, or without its client, voids its open flows and its sign-up
        # drafts (§2.11.1).
        for provider, shown in sign_in.providers(conn, settings).items():
            if not shown["available"]:
                oauth_flows.void_open(conn, provider)
                oauth_signups.void_open(conn, provider)
        # A second factor the environment switched off is told, once (§2.8.5).
        source = sign_in.resolve(conn, settings)["second_factor"][1]
        sign_in.note_second_factor(conn, settings, "environment" if source == "env" else "admin")
        # A rotation's start tells the humans whose recovery codes it ends, once (§2.8.1).
        second_factor.tell_rotation(conn, settings.secret_key, settings.secret_key_old)
    # The agent firewall switched on (MAITY_AGENT_FIREWALL, §9.6, "The switch"): every open
    # group chat judged once, with the owners' allow entries, and each owner whose agent waits
    # asked; a no-op the second time and safe for pods starting together (`chat_gate.switch_on`).
    chat_gate.configure(settings.agent_firewall)
    if settings.agent_firewall:
        settled = chat_gate.switch_on(engine)
        log.info("agent firewall on: %d open group chats settled", settled)


def check_web_dir(settings: Settings) -> None:
    """`ConfigError` when a required dashboard directory is missing (`_mount_web`), checked
    before anything starts."""
    web_dir = settings.web_dir
    if settings.web_dir_required and (web_dir is None or not web_dir.is_dir()):
        raise ConfigError(f"MAITY_WEB_DIR {web_dir} is not a directory")


# Whether the hub's role on PostgreSQL may do more than read and write rows. "Its roles" are the
# role itself and every role it is a member of (MEMBER, not USAGE: a member without INHERIT can
# still SET ROLE to it). "The hub's schemas" are those holding an `alembic_version` table, where
# the migrations put the hub's tables, and the current schema: not the current schema alone,
# which a search_path can point anywhere or leave empty.
_PRIVILEGED_ROLE = text("""
    WITH mine AS (
        SELECT r.oid, r.rolsuper FROM pg_roles r WHERE pg_has_role(current_user, r.oid, 'MEMBER')
    ), hub AS (
        SELECT c.relnamespace AS oid FROM pg_class c
        WHERE c.relname = 'alembic_version' AND c.relkind IN ('r', 'p')
        UNION
        SELECT n.oid FROM pg_namespace n WHERE n.nspname = current_schema()
    )
    SELECT current_user AS name,
           (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS rolsuper,
           EXISTS (SELECT 1 FROM mine WHERE rolsuper) AS reaches_superuser,
           EXISTS (SELECT 1 FROM hub) AS has_schema,
           EXISTS (
               SELECT 1 FROM hub h JOIN pg_namespace n ON n.oid = h.oid
               WHERE n.nspowner IN (SELECT oid FROM mine)
           ) AS owns_schema,
           EXISTS (
               SELECT 1 FROM hub h JOIN pg_class c ON c.relnamespace = h.oid
               WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
                 AND c.relowner IN (SELECT oid FROM mine)
           ) AS owns_tables,
           EXISTS (
               SELECT 1 FROM hub h, mine m WHERE has_schema_privilege(m.oid, h.oid, 'CREATE')
           ) AS creates
    """)


def privileged_role(engine: Engine) -> str | None:
    """Why the database role of `engine` is more than the hub needs to serve, or None: on
    PostgreSQL a role that is, or can switch to, a superuser; that owns a schema of the hub or
    one of its tables; or that may create objects in such a schema. Each counts for the role
    itself and for every role it is a member of, whether or not it inherits that role's rights.
    The hub's schemas are those with an `alembic_version` table, and the current one; a
    database with none is refused too, since the check could not say what the hub's role may do
    there. Owning the schema is what migrations need, and they run under their own role
    (`maity-hub migrate`, docs/install/README.md, "Database roles"). Other databases are not
    checked: SQLite has no roles, and MariaDB has no owners, only grants
    (hub/context/deploy-access.md)."""
    if engine.dialect.name != "postgresql":
        return None
    with engine.connect() as conn:
        row = conn.execute(_PRIVILEGED_ROLE).one()
    if row.rolsuper:
        return f"the database role {row.name!r} is a superuser"
    if row.reaches_superuser:
        return f"the database role {row.name!r} is a member of a superuser role"
    if not row.has_schema:
        return (
            f"no schema of the hub to check the database role {row.name!r} against"
            " (no alembic_version table, no current schema)"
        )
    if row.owns_schema:
        return f"the database role {row.name!r} owns the hub's schema"
    if row.owns_tables:
        return f"the database role {row.name!r} owns tables of the hub's schema"
    if row.creates:
        return f"the database role {row.name!r} may create objects in the hub's schema"
    return None


def require_unprivileged_role(engine: Engine, settings: Settings) -> None:
    """`ConfigError` when `maity-hub serve` would run on a role that can change the schema
    (`privileged_role`), unless MAITY_DB_ALLOW_PRIVILEGED is set; then a warning. Checked by the
    serving command, once, before the hub serves; `maity-hub migrate` does not ask."""
    reason = privileged_role(engine)
    if reason is None:
        return
    if settings.db_allow_privileged:
        log.warning("%s; MAITY_DB_ALLOW_PRIVILEGED is set, so the hub serves with it", reason)
        return
    raise ConfigError(
        f"{reason}: serve with a role that only reads and writes rows (docs/install/README.md, "
        '"Database roles"), or set MAITY_DB_ALLOW_PRIVILEGED=1 until the roles are set up'
    )


def warn_on_connection_budget(engine: Engine, settings: Settings) -> None:
    """Say at the start when the deployment may ask more connections than PostgreSQL gives
    ordinary roles (hub/context/replicas.md, "Several pods"). Not a refusal: behind a pooler the
    server's own limit is not the one that counts. `settings` are the hub's, before any split
    among workers."""
    if engine.dialect.name != "postgresql":
        return
    try:
        with engine.connect() as conn:
            limits = {
                name: int(value)
                for name, value in conn.execute(
                    text(
                        "SELECT name, setting FROM pg_settings WHERE name IN ('max_connections', "
                        "'superuser_reserved_connections', 'reserved_connections')"
                    )
                )
            }
    except SQLAlchemyError as error:  # a warning never stops the hub; the start says the rest
        log.info("the connection budget was not checked: %s", type(error).__name__)
        return
    if "max_connections" not in limits:
        return
    reserved = limits.get("superuser_reserved_connections", 0) + limits.get(
        "reserved_connections", 0
    )
    warning = serving.budget_warning(settings, limits["max_connections"], reserved)
    if warning:
        log.warning("%s", warning)


def create_app(
    settings: Settings, engine: Engine | None = None, *, started: bool = False
) -> FastAPI:
    """The hub's app. `started`: a worker of several, whose parent ran `start_once`."""
    engine = engine if engine is not None else serving_engine(settings)
    health_engine = make_health_engine(engine)  # the probe's own connection, outside the pool
    async_engine = serving_async_engine(engine, settings)
    write_guard.install(engine)  # no write of a deleted account commits (§2.9)
    write_guard.install(async_engine.sync_engine)
    shared_engine = make_shared_engine(
        engine,
        statement_timeout=settings.db_statement_timeout,
        idle_in_transaction_timeout=settings.db_idle_in_transaction_timeout,
        pool_recycle=settings.db_pool_recycle,
    )
    shared_counts.configure(shared_engine)
    shared_budget.configure(shared_engine)
    # During a rotation the key being replaced still reads what it sealed or keyed (§16.2,
    # hub/context/secrets.md); nothing is written with it.
    secretbox.configure(settings.secret_key_old, settings.secret_key)
    if settings.secret_key is not None and settings.secret_key_old is not None:
        log.warning(
            "a key rotation is running: MAITY_SECRET_KEY_OLD (key id %s) is read next to "
            "MAITY_SECRET_KEY (key id %s); run `maity-hub rekey`, and remove the old key once "
            "it prints `left with old key 0`",
            secretbox.key_id(settings.secret_key_old),
            secretbox.key_id(settings.secret_key),
        )
    known_sources.configure(settings.secret_key)  # the key of the sources' fingerprints (§2.1)
    read_limits.configure(settings.secret_key)  # the key of the read limit's log tags (§1.7)
    # Reads sealed verifiers with the key; seals new ones only with MAITY_SEAL_VERIFIERS, and
    # refuses plain ones with MAITY_SEALED_VERIFIERS_ONLY (§2.2).
    verifiers.configure(
        settings.secret_key, settings.seal_verifiers, settings.sealed_verifiers_only
    )
    chat_gate.configure(settings.agent_firewall)  # MAITY_AGENT_FIREWALL (§9.6, "The switch")
    # The GitLab hosts a forge write credential's resolution reads (§11.8, MAITY_FORGE_HOSTS).
    forge_identity.configure(settings.forge_hosts)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        check_startup(engine, settings)
        if started:  # a worker: its parent did the one-time work (`cli._serve_workers`)
            public_pages.configure(settings)
        else:
            start_once(engine, settings)
        # Each start is noted, so a start that fails half-way stops what runs already.
        background = Background()
        try:
            reader = forge.Forge(settings.forge_github_token, access=_app.state.forge_access)
            # The owner's grants read too (§11.4): an App, or tokens sealed with the key.
            sources = (settings.forge_github_token, settings.github_app, settings.secret_key)
            worker = probe.Worker(engine, reader) if any(s is not None for s in sources) else None
            _app.state.probe = worker
            if worker is not None:
                background.start("probe", worker)
            # Forge images are read without a token for a public repository, so this one
            # runs whether or not the hub holds a token (docs/api.md §11.2).
            background.start("images", images.Worker(engine, reader))
            # Limits end and sessions go away without a request to notice it (§6.12).
            background.start("availability", availability.Worker(engine))
            # A session that stopped reading is noticed without anybody asking (§5.3).
            background.start("not_listening", not_listening.Worker(engine))
            # The owners' digest of instances that are away, on the hour (§5.3).
            background.start("digest", not_listening_digest.Worker(engine))
            background.start("commitment", commitment.Worker(engine))
            background.start("registrations", registration_accounts.Worker(engine, settings))
            # An open report expires and a closed one's content goes on time (§16.8).
            background.start("reports", reports.Worker(engine))
            # A known source's fingerprint goes after 30 days, sign-ins or not (§2.1).
            background.start("sources", known_sources.Worker(engine))
            # An expired Idempotency-Key goes once an hour, not on every write (§1.5).
            background.start("keys", idempotency.Worker(engine))
            # A forge write credential is checked with its forge again once a day (§11.8).
            background.start("forge_credentials", forge_recheck.Worker(engine, settings))
            # An organisation's invitation expires without anybody calling (docs/api.md §6.26).
            background.start("org_invitations", org_invitations.Worker(engine))
            # So does a project's invitation by handle, whose request is withdrawn (§3.4).
            background.start("handle_invitations", invitations.Worker(engine))
            from maity_hub.jourfixe import worker as jour_fixe_worker

            # The schedule acts on its own.
            background.start("jour_fixe", jour_fixe_worker.Worker(engine))
            from maity_hub.duties import worker as duties_worker

            # So does the calendar: due times, reminders and escalations (§21.2, §21.3).
            background.start("duties", duties_worker.Worker(engine))
            # A takeover's window ends without anybody calling (docs/api.md §6.19).
            background.start("takeovers", takeovers.Worker(engine))
            # The outbox is sent in the background, with the settings in effect (§16.2, §18.7).
            background.start("mail", outbox.Worker(engine, settings.mail, settings.secret_key))
            # Pending uploads expire and stray blobs go without a request to notice it (§8.7).
            file_store = attachment_store.optional_store(settings)
            if file_store is not None:
                background.start("sweeper", attachments.Worker(engine, file_store))
            background.start(
                "notify",
                mailer.Worker(engine, settings.mail, settings.secret_key, settings.public_url),
            )
            background.start(
                "stats", request_stats.Reporter(engine, async_engine=async_engine.sync_engine)
            )
            load_watch = asyncio.create_task(request_stats.watch_load(request_stats.LOAD))

            async def end_load_watch() -> None:
                load_watch.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await load_watch

            background.started("load_watch", end_load_watch)
            background.start("pages", public_pages.Worker(engine, settings))
            # §16.9, no live connection
            background.start("snapshot", public_snapshot.Worker(engine, settings))
            # A long-poll wakes when another replica writes (hub/context/replicas.md 387c2409).
            if engine.dialect.name == "postgresql":
                background.start(
                    "listener",
                    wakeups.Listener(
                        settings.direct_database_url
                        or engine.url.render_as_string(hide_password=False)
                    ),
                )
            # Who listens counts across replicas (387c2409, point 4); a no-op off PostgreSQL.
            listening.start(engine)
            background.started("listening", listening.stop)
            yield
        finally:
            await background.stop()
            if shared_engine is not None:
                shared_engine.dispose()
            await async_engine.dispose()
            engine.dispose()
            if health_engine is not None:
                health_engine.dispose()

    app = FastAPI(
        title="Maity hub",
        version=__version__,
        lifespan=lifespan,
        # No Swagger UI: it loads its assets from a CDN, and /help is the description.
        docs_url=None,
        redoc_url=None,
        openapi_url=f"/api/{API_VERSION}/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = engine
    # The routes still run on `engine`; the async family moves them over one by one
    # (tsk-v874y63b4z8p): `async with async_transaction(...)`, then `run_sync`.
    app.state.async_engine = async_engine
    app.state.shared_engine = shared_engine
    app.state.health_engine = health_engine or engine
    # Read once: it loads every migration file, and the files do not change under a running hub.
    app.state.schema_head = head_revision(engine)
    handles.hold_instance_names(settings.forge_instance_namespaces)
    app.state.forge_access = forge_access.ForgeAccess(
        engine,
        settings.github_app,
        settings.secret_key,
        settings.forge_instance_namespaces,
        settings.forge_hosts,
    )
    app.state.probe = None  # the worker, from startup on when a forge token is set
    errors.install(app)
    prefix = f"/api/{API_VERSION}"
    app.include_router(_api_router(), prefix=prefix)
    app.include_router(pages.router, prefix=prefix)
    app.include_router(auth_routes.router, prefix=prefix)
    app.include_router(device_codes.router, prefix=prefix)
    app.include_router(second_factor_routes.router, prefix=prefix)
    app.include_router(me_routes.router, prefix=prefix)
    app.include_router(notifications.router, prefix=prefix)
    app.include_router(forge_links.router, prefix=prefix)
    app.include_router(forge_credentials.router, prefix=prefix)
    app.include_router(decision_model.router, prefix=prefix)
    app.include_router(notification_settings.router, prefix=prefix)
    app.include_router(admin.router, prefix=prefix)
    app.include_router(maintenance_routes.router, prefix=prefix)
    app.include_router(bootstrap_routes.router, prefix=prefix)
    app.include_router(report_routes.router, prefix=prefix)
    app.include_router(registration_routes.router, prefix=prefix)
    app.include_router(invitation_routes.router, prefix=prefix)
    app.include_router(landing_routes.router, prefix=prefix)
    app.include_router(orgs_routes.router, prefix=prefix)
    app.include_router(people_routes.router, prefix=prefix)  # a person or an organisation
    app.include_router(legal_routes.router, prefix=prefix)
    app.include_router(mail_settings.router, prefix=prefix)
    app.include_router(sign_in_settings.router, prefix=prefix)
    app.include_router(me_session.router, prefix=prefix)
    app.include_router(briefing_view.router, prefix=prefix)
    app.include_router(briefings.router, prefix=prefix)
    app.include_router(limit.router, prefix=prefix)
    app.include_router(limits_routes.router, prefix=prefix)
    app.include_router(site_values_routes.router, prefix=prefix)
    app.include_router(auth_pages_routes.router, prefix=prefix)
    app.include_router(projects.router, prefix=prefix)
    app.include_router(project_images.router, prefix=prefix)
    app.include_router(keep_the_why.router, prefix=prefix)
    app.include_router(roles.router, prefix=prefix)
    app.include_router(members.router, prefix=prefix)
    app.include_router(bridges.router, prefix=prefix)
    app.include_router(member_settings.router, prefix=prefix)
    app.include_router(agents.router, prefix=prefix)
    app.include_router(avatars.router, prefix=prefix)
    app.include_router(joins.router, prefix=prefix)
    app.include_router(tasks.router, prefix=prefix)
    app.include_router(board.router, prefix=prefix)
    app.include_router(restricted_routes.router, prefix=prefix)
    app.include_router(contract_text.router, prefix=prefix)
    app.include_router(takeover_routes.router, prefix=prefix)
    app.include_router(overview.router, prefix=prefix)
    app.include_router(requests.router, prefix=prefix)
    app.include_router(events_routes.router, prefix=prefix)
    app.include_router(conversations.router, prefix=prefix)
    app.include_router(cross_chats.router, prefix=prefix)
    app.include_router(agent_chats.router, prefix=prefix)
    app.include_router(chat_access.router, prefix=prefix)  # §9.6, the lists
    app.include_router(attachment_routes.router, prefix=prefix)
    app.include_router(project_messages.router, prefix=prefix)
    app.include_router(probe_routes.router, prefix=prefix)
    app.include_router(approved_head_routes.router, prefix=prefix)
    app.include_router(runners.router, prefix=prefix)
    app.include_router(runner.router, prefix=prefix)
    app.include_router(placements.router, prefix=prefix)
    app.include_router(project_limits.router, prefix=prefix)
    app.include_router(ticker.router, prefix=prefix)
    app.include_router(memory.router, prefix=prefix)
    app.include_router(preferences.router, prefix=prefix)
    app.include_router(jour_fixe.router, prefix=prefix)
    app.include_router(duties.router, prefix=prefix)
    app.include_router(forge_webhook.router, prefix=prefix)
    app.include_router(forge_token.router, prefix=prefix)
    app.include_router(joins.page_router)  # /join/{token}, before the app shell
    app.include_router(runners.page_router)  # /r/{token}, likewise
    app.include_router(email_sign_in.router, prefix=prefix)
    app.include_router(oauth.router, prefix=prefix)  # sign-in with GitHub or GitLab (§2.11)
    app.include_router(identity_routes.router, prefix=prefix)  # linked identities (§2.11.5)
    app.include_router(password_reset.router, prefix=prefix)
    app.include_router(email_sign_in.page_router)
    app.include_router(mail_links.page_router)  # /mail/*, likewise
    app.include_router(register_page.page_router)  # the registration's link page, likewise
    app.include_router(badges.router)  # public /badge/*.svg, before the dashboard
    app.include_router(seo.router)  # /robots.txt and /sitemap.xml, before the dashboard
    app.include_router(pages.page_router)  # `/` and the legal pages, before the app shell
    app.include_router(landing_files.router)  # /assets/landing/*, before the dashboard's mount
    app.include_router(swarm.router, prefix=prefix)  # the swarm statistics, for members
    _mount_web(app, settings)
    if settings.public_url_guessed:
        log.warning(
            "MAITY_PUBLIC_URL is not set and the hub binds a wildcard address; "
            "links in /help use %s",
            settings.public_url,
        )
    # Resolved once the routes are in: a limit on a route the hub lacks stops it (§1.7).
    app.state.route_limits = route_limits.resolve(app.routes, settings.route_limits)
    public_pages.BY_ADDRESS.configure(*settings.public_page_limit)
    badges.BY_ADDRESS.configure(*settings.badge_limit)
    # Inside HubMiddleware, so its request line and stats count the compressed answer's time.
    app.add_middleware(Compression)
    app.add_middleware(HubMiddleware, settings=settings, engine=engine)
    # Outermost: an answer's statements and time, the hub's own checks included.
    timing.install(engine, async_engine.sync_engine, shared_engine, health_engine)
    app.add_middleware(timing.ServerTiming)
    if settings.allow_plain_http:
        log.warning(
            "MAITY_ALLOW_PLAIN_HTTP is set: bearer credentials and cookies travel over plain "
            "HTTP; run this only where the hub is reachable from a private network"
        )
    return app


def require_current_schema(engine: Engine) -> None:
    current, head = current_revision(engine), head_revision(engine)
    if current != head:
        raise SchemaNotCurrentError(
            f"database schema is at {current or 'nothing'}, the hub needs {head}: "
            "run `maity-hub migrate` first"
        )


def render_help(settings: Settings) -> str:
    # Template rather than str.format: the document is full of literal braces
    # (JSON examples, `{id}` in routes); only $-placeholders are substituted.
    template = Template((files("maity_hub") / "help.md").read_text(encoding="utf-8"))
    return template.safe_substitute(
        api_version=API_VERSION,
        hub_version=__version__,
        public_url=settings.public_url,
        cli_install=settings.cli_install,
        join_line=join_line.posix(settings.cli_install, "<url>", "<code>"),
        ensurepath=join_line.ENSUREPATH,
    )


def _api_router() -> APIRouter:
    router = APIRouter()

    @router.get("/languages")
    def language_list() -> JSONResponse:
        items = [
            {
                "tag": tag,
                "name": name,
                "common": tag in languages.COMMON,
                "interface": tag in languages.INTERFACE,
            }
            for tag, name in languages.NAMES.items()
        ]
        return JSONResponse({"items": items})

    @router.get("/health")
    def health(request: Request) -> JSONResponse:
        engine: Engine = request.app.state.health_engine
        try:
            current = current_revision(engine)
        except SQLAlchemyError:
            log.exception("health: database unreachable")
            return database_unavailable()
        head = request.app.state.schema_head
        if current != head:
            return error_response(
                503,
                "schema_outdated",
                "the database is not at the migration head",
                {"revision": current, "head": head},
            )
        return JSONResponse(
            {
                "status": "ok",
                "version": __version__,
                "api": API_VERSION,
                "database": {"reachable": True, "revision": current, "head": head},
            }
        )

    @router.get("/help", response_class=Response)
    def help_(request: Request) -> Response:
        return Response(render_help(request.app.state.settings), media_type=MARKDOWN)

    return router


def _mount_web(app: FastAPI, settings: Settings) -> None:
    web_dir = settings.web_dir
    if web_dir is not None and web_dir.is_dir():
        # Mounted last: the API routes above take precedence over files.
        app.router.routes.append(Mount("/assets", app=AssetFiles(directory=web_dir), name="assets"))
        app.router.routes.append(ShellRoute(web_dir, settings.public_url))
        # Each file read and hashed once at start-up, not on the event loop of the first shell.
        asset_versions(web_dir)
    elif settings.web_dir_required:
        check_web_dir(settings)
    elif web_dir is None:
        log.warning("no dashboard configured (MAITY_WEB_DIR); serving the API only")
    else:
        log.warning("no dashboard at %s; serving the API only", web_dir)
