"""Fixtures. `MAITY_TEST_DATABASE_URL` points the suite at PostgreSQL or
MariaDB; without it every test gets its own SQLite file. Under pytest-xdist each
worker gets a database of its own on that server (`<name>_gw0`, `<name>_gw1`, …),
created through `MAITY_TEST_ADMIN_DATABASE_URL` (default: the same URL).
`MAITY_TEST_SHARD=<k>/<n>` runs only the test files of shard k of n
(`pytest_collection_modifyitems`)."""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import threading
import time
import warnings
from collections.abc import Callable, Generator, Iterator
from dataclasses import replace
from inspect import getattr_static
from pathlib import Path
from types import FunctionType, GetSetDescriptorType, ModuleType

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, OperationalError

from maity_hub.app import create_app
from maity_hub.config import Settings, normalize_database_url
from maity_hub.db import current_revision, downgrade, head_revision, make_engine, migrate
from maity_hub.ratelimit import Limiter
from tests.shard import shard_index


def _shard() -> tuple[int, int] | None:
    """`MAITY_TEST_SHARD` as (k, n), 1 <= k <= n; unset or empty for the whole suite. Any other
    value stops the run: a typo must not run a share of the suite and look green."""
    raw = os.environ.get("MAITY_TEST_SHARD", "").strip()
    if not raw:
        return None
    # ASCII digits only, four at most: str.isdigit also takes "²", which int() refuses, and
    # int() refuses more than 4300 digits (review of #1625).
    match = re.fullmatch(r"([0-9]{1,4})/([0-9]{1,4})", raw)
    if not match or not 1 <= int(match[1]) <= int(match[2]):
        raise pytest.UsageError(
            f"MAITY_TEST_SHARD must be <k>/<n>, at most four ASCII digits a side,"
            f" with 1 <= k <= n, not {raw!r}"
        )
    return int(match[1]), int(match[2])


UPDATE_PUBLIC_FRAME = "--update-public-frame"


def pytest_addoption(parser: pytest.Parser) -> None:
    # The one way to rewrite the frame's byte snapshots (tests/test_public_frame_bytes.py,
    # tsk-phjz93fq73zn): an option of the run, so a rewrite is always asked for by name.
    parser.addoption(
        UPDATE_PUBLIC_FRAME,
        action="store_true",
        default=False,
        help="rewrite tests/data/public_frame/ from the frame as the code serves it now",
    )


def pytest_configure(config: pytest.Config) -> None:
    _shard()  # a bad MAITY_TEST_SHARD stops the run before collection, with a usage error
    # Which check refused a join (`routes.joins._gone`, at info, and the attempt slot's join
    # state at debug) shows under a failing test's captured log, so a flaky exchange names its
    # cause in CI (tsk-e9pc50wdk9b9). Only this logger: a propagated record is held back by the
    # handlers' level, not the root's.
    logging.getLogger("maity_hub.routes.joins").setLevel(logging.DEBUG)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """One shard of the suite, by test file: a file's tests stay in one shard, so its
    module-scoped fixtures start in that shard only (in it, once per xdist worker that runs some
    of the file's tests, as without shards; the session fixtures start once per worker in every
    shard). The file
    path's CRC-32 picks the shard (tests/shard.py), the same on every run and machine, so each
    file runs in exactly one shard and the shards together run the whole suite (CI's
    `hub-postgresql` and `hub-sqlite`, and the pull request's MariaDB 11.4 run)."""
    shard = _shard()
    if shard is None:
        return
    k, n = shard
    keep: list[pytest.Item] = []
    drop: list[pytest.Item] = []
    for item in items:
        path = item.nodeid.split("::", 1)[0]
        (keep if shard_index(path, n) == k - 1 else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep


TEST_TZ = "Europe/Vienna"  # the PostgreSQL test databases' default time zone, never UTC


@pytest.fixture(scope="session")
def _server_database_url(worker_id: str) -> str | None:
    """The PostgreSQL or MariaDB database this process runs against, or None for SQLite.
    A parallel worker gets its own database next to the configured one, so the workers
    never see each other's tables."""
    configured = os.environ.get("MAITY_TEST_DATABASE_URL")
    if not configured:
        return None
    url = make_url(normalize_database_url(configured))
    name = url.database if worker_id == "master" else f"{url.database}_{worker_id}"
    admin_configured = os.environ.get("MAITY_TEST_ADMIN_DATABASE_URL", configured)
    admin_url = make_url(normalize_database_url(admin_configured))
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            if url.get_backend_name() == "postgresql":
                exists = connection.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
                ).first()
                if not exists:
                    connection.execute(text(f'CREATE DATABASE "{name}"'))
                # A server default other than UTC, as on a host in Vienna: the hub's times must
                # not depend on it (hub/context/persistence.md).
                connection.execute(text(f"ALTER DATABASE \"{name}\" SET timezone TO '{TEST_TZ}'"))
            elif worker_id != "master":
                connection.execute(text(f"CREATE DATABASE IF NOT EXISTS `{name}`"))
                if admin_url.username != url.username:
                    connection.execute(text(f"GRANT ALL ON `{name}`.* TO '{url.username}'@'%'"))
    finally:
        admin.dispose()
    return url.set(database=name).render_as_string(hide_password=False)


@pytest.fixture
def database_url(tmp_path: Path, _server_database_url: str | None) -> str:
    return _server_database_url or f"sqlite:///{tmp_path / 'hub.db'}"


@pytest.fixture(autouse=True)
def _no_background_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's mail worker would send the outbox behind a test's back; tests drive
    `outbox.send_due` themselves."""
    from maity_hub.mail import outbox
    from maity_hub.notifications import mailer

    monkeypatch.setattr(outbox.Worker, "start", lambda self: None)
    monkeypatch.setattr(mailer.Worker, "start", lambda self: None)


@pytest.fixture(scope="session")
def _migrated_sqlite_file(
    tmp_path_factory: pytest.TempPathFactory, _server_database_url: str | None
) -> Path | None:
    """SQLite only: the schema at head, migrated once per process and copied into each
    test that wants a migrated database, instead of replaying every revision again."""
    if _server_database_url:
        return None
    template = tmp_path_factory.mktemp("template") / "hub.db"
    template_engine = make_engine(f"sqlite:///{template}")
    migrate(template_engine)
    template_engine.dispose()
    return template


@pytest.fixture(scope="session", autouse=True)
def _leave_the_server_database_empty(_server_database_url: str | None) -> Iterator[None]:
    """A server database is shared with whoever runs next: after the session it is empty
    again, as every test used to leave it."""
    yield
    if _server_database_url:
        engine = make_engine(_server_database_url)
        _downgrade_emptied(engine)
        engine.dispose()


def _downgrade_emptied(engine: Engine) -> None:
    """Down to no schema on a server database. The rows first: a downgrade refuses what the
    last test left behind, such as a project an organisation owns (below 0089), and which test
    ran last on a worker is chance."""
    if current_revision(engine) is not None:
        _empty_the_tables(engine)
    downgrade(engine)


TRUNCATE_LOCK_TIMEOUT = "60s"
LOCK_NOT_AVAILABLE = "55P03"  # PostgreSQL's SQLSTATE for a lock timeout


class LeakedConnection(RuntimeError):
    """A connection a test left in a transaction held locks the cleanup between tests needs."""


def _empty_the_tables(engine: Engine) -> None:
    """Delete every row of a server database at head, keeping the schema and the revision.

    On PostgreSQL a connection a test left in a transaction holds its locks, and the TRUNCATE
    waited for them without end (tsk-xz3bxa5cwv4v). It now gives up after
    `TRUNCATE_LOCK_TIMEOUT`; the suite's own sessions that hold a lock on the tables it empties
    or on a sequence they own are named and ended, so this one test fails and the next one runs
    (hub/context/testing.md 210f3def). The test database is the suite's alone (hub/README.md)."""
    tables = [t for t in inspect(engine).get_table_names() if t != "alembic_version"]
    try:
        _truncate(engine, tables)
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) != LOCK_NOT_AVAILABLE:
            raise
        holders = _end_the_lock_holders(engine, _relations(engine, tables))
        found = (
            f"ended so the next test runs (unless named otherwise): {holders}"
            if holders
            else "no session of this suite holds them: another role's, or a lock outside the"
            " emptied tables and their sequences, so the next cleanup may wait again"
        )
        raise LeakedConnection(
            f"the cleanup before this test waited {TRUNCATE_LOCK_TIMEOUT} for locks a connection"
            f" left in a transaction held; {found}"
        ) from error


def _relations(engine: Engine, tables: list[str]) -> list[int]:
    """The ids (`oid`) of the relations the TRUNCATE empties, and of the sequences they own (a
    `serial` or identity column), which `RESTART IDENTITY` locks too: a session that only drew a
    number holds the TRUNCATE up as well (pmwg and dzse at #1289). Each name is resolved as the
    TRUNCATE resolves it, quoted and through `search_path` (`to_regclass`), not in
    `current_schema()` alone, where a table found further along the path is missed."""
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "WITH emptied AS ("
                    " SELECT to_regclass(quote_ident(n))::oid AS oid"
                    " FROM unnest(CAST(:names AS text[])) AS n)"
                    " SELECT oid FROM emptied WHERE oid IS NOT NULL"
                    " UNION"
                    " SELECT d.objid FROM pg_depend d JOIN pg_class s ON s.oid = d.objid"
                    " WHERE d.classid = 'pg_class'::regclass"
                    " AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')"
                    " AND s.relkind = 'S' AND d.refobjid IN (SELECT oid FROM emptied)"
                ),
                {"names": tables},
            ).scalars()
        )


def _end_the_lock_holders(engine: Engine, relations: list[int]) -> list[str]:
    """The sessions that hold a lock on one of `relations` in this database: client sessions
    of this role only, other than this one, so neither another database's nor another role's
    session is touched. Each is named with its state and last statement, then ended; one that
    cannot be ended is named with the reason, and the others are still ended."""
    named: list[str] = []
    with engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT")  # one refusal aborts no other
        rows = conn.execute(
            text(
                "SELECT DISTINCT a.pid, a.state, left(a.query, 200) AS query"
                " FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid"
                " WHERE l.granted AND l.relation = ANY(CAST(:relations AS oid[]))"
                " AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                " AND a.datname = current_database() AND a.usename = current_user"
                " AND a.backend_type = 'client backend' AND a.pid <> pg_backend_pid()"
            ),
            {"relations": relations},
        ).all()
        for row in rows:
            holder = f"pid {row.pid} ({row.state}): {row.query}"
            try:
                conn.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": row.pid})
            except DBAPIError as error:
                holder += f" (not ended: {error.orig})"
            named.append(holder)
    return named


def _truncate(engine: Engine, tables: list[str]) -> None:
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text(f"SET LOCAL lock_timeout = '{TRUNCATE_LOCK_TIMEOUT}'"))
            quoted = ", ".join(f'"{t}"' for t in tables)
            connection.execute(text(f"TRUNCATE {quoted} RESTART IDENTITY CASCADE"))
            if "nonce_epoch" in tables:
                # The nonces known since long before the test (auth.nonces): a test signs no
                # request in the second the epoch would otherwise be set in.
                connection.execute(
                    text(
                        "INSERT INTO nonce_epoch (id, since) "
                        "VALUES (1, (now() AT TIME ZONE 'utc') - interval '1 hour')"
                    )
                )
        else:
            connection.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            for table in tables:
                connection.execute(text(f"TRUNCATE TABLE `{table}`"))
            connection.execute(text("SET FOREIGN_KEY_CHECKS = 1"))


@pytest.fixture
def engine(database_url: str, request: pytest.FixtureRequest) -> Iterator[Engine]:
    """An empty schema; for a test that also asks for `migrated` or `client`, the schema at
    head with no rows. On a server database that second state is kept from one test to the
    next and only emptied, because replaying every revision per test is what made the suite
    take an hour; a test that needs no schema gets it downgraded."""
    # The same ceiling as the default (16 + 16), but only two connections kept: on a server
    # database the pytest workers share its slots, and a burst no longer leaves 16 idle ones
    # per worker (tsk-2qbwrvxk8wfy, context/process.md). SQLite takes no pool options.
    engine = make_engine(database_url, pool_size=2, max_overflow=30)
    on_server = engine.dialect.name != "sqlite"
    keeps_schema = on_server and bool({"migrated", "client"} & set(request.fixturenames))
    if keeps_schema:
        if current_revision(engine) == head_revision(engine):
            _empty_the_tables(engine)
        else:
            _downgrade_emptied(engine)  # a shared server database may hold a previous run's schema
            migrate(engine)
            # The same rows as after any other test: the migration's nonce epoch is now, and a
            # request signed a few seconds back would fall before it (auth.nonces).
            _empty_the_tables(engine)
    elif on_server:
        _downgrade_emptied(engine)
    else:
        downgrade(engine)
    yield engine
    if on_server and not keeps_schema:
        _downgrade_emptied(engine)
    engine.dispose()


def migrate_fast(engine: Engine, template: Path | None) -> None:
    """`migrate`, except that an empty SQLite file is replaced by the template. The engine
    stays the same object; its pooled connections are dropped so the next one opens the copy."""
    if template is None or engine.dialect.name != "sqlite" or engine.url.database is None:
        migrate(engine)
        return
    engine.dispose()
    shutil.copyfile(template, engine.url.database)


@pytest.fixture
def web_dir(tmp_path: Path) -> Path:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8"><title>dashboard</title></head>'
        '<body><script src="js/app.js"></script></body></html>'
    )
    return web


@pytest.fixture
def settings(database_url: str, web_dir: Path) -> Settings:
    return Settings.from_env(
        {
            "MAITY_DATABASE_URL": database_url,
            "MAITY_PUBLIC_URL": "https://hub.example",
            "MAITY_WEB_DIR": str(web_dir),
            # The agent firewall's tests are written against the gate on; the default (off) is
            # tested where it is set (`agent_firewall=False`, tests/test_firewall_switch.py).
            "MAITY_AGENT_FIREWALL": "on",
            # A slow CI runner must not hit the public page render limit (#2315); the limit's
            # behaviour is tested on a clock of its own (tests/test_public_pages_timing.py).
            "MAITY_PUBLIC_PAGES_RENDER_SECONDS": "60",
        }
    )


@pytest.fixture
def client(
    settings: Settings, engine: Engine, _migrated_sqlite_file: Path | None
) -> Iterator[TestClient]:
    migrate_fast(engine, _migrated_sqlite_file)
    with TestClient(create_app(settings, engine)) as client:
        yield client


@pytest.fixture(autouse=True)
def _no_forge_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test ever reaches the real forge, whatever token a test sets."""
    from maity_hub import forge

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise forge.ForgeUnavailableError("no network in tests")

    monkeypatch.setattr(forge._opener, "open", refuse)


@pytest.fixture(autouse=True)
def _no_outbound_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nor does any read under §11.1: resolution and connection both refuse unless a
    test puts its own fakes in their place."""
    from maity_hub import outbound

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise outbound.Refused("unavailable")

    monkeypatch.setattr(outbound, "resolver", refuse)
    monkeypatch.setattr(outbound, "connector", refuse)


@pytest.fixture(autouse=True)
def _no_held_instance_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hub started with `MAITY_FORGE_INSTANCE_NAMESPACES` holds its names process-wide
    (§11.4); the next test starts with none held."""
    from maity_hub import handles

    monkeypatch.setattr(handles, "_instance_names", frozenset())


@pytest.fixture(autouse=True)
def _no_background_ktw_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """A project view schedules a Keep the Why read in the background; in tests that
    would race the next test's cache. Tests of the scheduling replace this themselves."""
    from maity_hub import ktw

    monkeypatch.setattr(ktw, "_refresh_later", lambda *args: None)


def process_limiters() -> Iterator[Limiter]:
    """Every limiter a module of the hub holds, as a module attribute or one attribute further
    down (`routes.email_sign_in.LIMITS`, a `RequestLimits` of three): found rather than listed,
    so a new limit is reset between tests without a line of its own (tsk-knmx8yw3s1xa, where
    the sign-in link's pair limit leaked and a fourth link of the suite sent no mail)."""
    for name, module in list(sys.modules.items()):
        if module is None or not (name == "maity_hub" or name.startswith("maity_hub.")):
            continue
        for value in list(vars(module).values()):
            if isinstance(value, Limiter):
                yield value
            elif not isinstance(value, type) and type(value).__module__.startswith("maity_hub."):
                for inner in list(getattr(value, "__dict__", {}).values()):
                    if isinstance(inner, Limiter):
                        yield inner


class ShadowedMethod(RuntimeError):
    """A test left a method of one of the hub's process-wide objects set on the instance; it
    would hide every later patch of that method on the class."""


def _of_the_hub(name: object) -> bool:
    return type(name) is str and (name == "maity_hub" or name.startswith("maity_hub."))


# The interpreter's own readers of a class's MRO and namespace and of a module's namespace:
# no metaclass, `__getattr__` or property of the scanned object stands between.
_mro_of = type.__dict__["__mro__"].__get__
_namespace_of = type.__dict__["__dict__"].__get__
_module_namespace_of = vars(ModuleType)["__dict__"].__get__
_METHOD_KINDS = (FunctionType, staticmethod, classmethod, property)


def _defined(kind: type, name: str) -> object:
    """What the class or one of its bases holds under `name`, as it is stored: the first in
    the MRO, no descriptor called. None when none holds it."""
    for base in _mro_of(kind):
        namespace = _namespace_of(base)
        if name in namespace:
            return namespace[name]
    return None


def _is_method_kind(defined: object) -> bool:
    """A function, staticmethod, classmethod or property (or a subclass of one), judged by
    `type()` and identity; `isinstance` would ask the object's `__class__`, which it may
    compute."""
    return any(base is kind for base in _mro_of(type(defined)) for kind in _METHOD_KINDS)


def _own_dict(value: object) -> dict[str, object] | None:
    """The object's own instance dictionary, taken only through the descriptor the interpreter
    itself makes for instance dictionaries (a `getset_descriptor` named `__dict__` that a class
    of the MRO owns), never through a `__dict__` a class defines (a property or any other
    descriptor would run the class's code), nor through `getattr`. None for an object without
    one (`__slots__` only), for one whose class defines `__dict__` itself, and for one whose
    dictionary is not exactly a `dict` (a subclass could run code when read)."""
    kind = type(value)
    descriptor = _defined(kind, "__dict__")
    if type(descriptor) is not GetSetDescriptorType or descriptor.__name__ != "__dict__":
        return None
    if not any(base is descriptor.__objclass__ for base in _mro_of(kind)):
        return None
    own = descriptor.__get__(value, kind)
    return own if type(own) is dict else None


def _shadows() -> list[tuple[str, object, str]]:
    """(`module.NAME`, the object, the attribute) for every name in the own `__dict__` of an
    object a hub module holds that the object's class defines as a function, a staticmethod, a
    classmethod or a property, by design or not (`shadowed_methods` tells them apart).

    Nothing of a scanned object is executed, and nothing it raises leaves this function.
    Whether the hub defines the object's type is asked first, from `type(value)` and the
    `__module__` stored in the class, so an object of any other type is never looked into.
    The instance's names then come from its instance dictionary (`_own_dict`), the class's
    from the namespaces along the MRO (`_defined`): no descriptor is called, so no property's
    getter, no `__dict__` a class defines, no `__getattr__`, no `__class__`. Objects are told
    apart by `type()`, `id()` and `is`, never by `==`, `hash`, `isinstance` or `repr`; only
    names that are exactly `str` are looked at. The modules, their attributes and an object's
    names are each walked in the order of their names, so the result is the same on every run
    and an object two names reach is reported once and always under the same one: the first
    module by name, in it the first attribute by name."""
    found: list[tuple[str, object, str]] = []
    seen: set[tuple[int, str]] = set()
    modules = [(name, module) for name, module in list(sys.modules.items()) if _of_the_hub(name)]
    for name, module in sorted(modules, key=lambda item: item[0]):
        if type(module) is not ModuleType:
            continue
        held = [item for item in list(_module_namespace_of(module).items()) if type(item[0]) is str]
        for attribute, value in sorted(held, key=lambda item: item[0]):
            try:
                kind = type(value)
                if not _of_the_hub(_defined(kind, "__module__")):
                    continue
                own = _own_dict(value)
                if own is None:
                    continue
                for key in sorted(key for key in list(own) if type(key) is str):
                    if (id(value), key) not in seen and _is_method_kind(_defined(kind, key)):
                        seen.add((id(value), key))
                        found.append((f"{name}.{attribute}", value, key))
            except (
                Exception
            ):  # noqa: BLE001, S112 (an object the search cannot read is not searched)
                continue
    return found


# `module.NAME.attribute` of an instance attribute that is there by design under the name of
# its class's method or property, but is first set while a test runs, so the baseline below
# cannot hold it. Each entry with its reason on its line. Empty: the hub has none today.
SHADOWED_BY_DESIGN: frozenset[str] = frozenset()

# The baseline: (id of the object, attribute) -> the object, for what `_shadows` found before
# any test ran. Holding the object keeps its id from being given to another.
_by_design: dict[tuple[int, str], object] = {}


def measure_by_design() -> None:
    """Takes what `_shadows` finds now as the baseline. Called when this module is imported
    and again once the tests are collected (`pytest_collection_finish`), by when the test
    modules have imported the hub modules they use; never after a test has run."""
    _by_design.clear()
    _by_design.update({(id(holder), key): holder for _, holder, key in _shadows()})


def pytest_collection_finish(session: pytest.Session) -> None:
    measure_by_design()


def shadowed_methods() -> list[tuple[str, object, str]]:
    """(`module.NAME`, the object, the attribute) for every instance attribute a test left
    under the name of a method or property of the object's class, on the objects the hub's
    modules hold as attributes: found rather than listed, as `process_limiters` finds the
    limiters (tsk-jh7svdhfmgwr, where `ktw.CACHE.get` left on the instance made eight tests of
    `test_forge_org_links.py` fail after `test_keep_the_why.py`).

    How one gets there: a test sets a method on the instance and does not delete it again. A
    plain `instance.method = fake` does that under any pytest. So does
    `monkeypatch.setattr(instance, "method", fake)` on the pytest the lock pins (9.1.1): it
    remembers `getattr(instance, "method")`, a bound method, and its undo sets that on the
    instance, where no attribute was before. A newer pytest may delete it instead (reported in
    the review of #2793 for 9.2.0, not observed here); the search and the check do not depend
    on which. Where the bound method stays, the call behaves as before, so the leaving test
    passes; a later test's patch of the class is never called for that object.

    The contract. A leak is a name in the object's own `__dict__` that its class, anywhere in
    its MRO, defines as a function, a staticmethod, a classmethod or a property, and that was
    not there before the tests began. The same name is by design, and neither reported nor
    removed, when it is in the baseline (`measure_by_design`: what was there before any test
    ran) or listed in `SHADOWED_BY_DESIGN` (set by design only while a test runs). A module
    first imported inside a test has no baseline: an instance attribute of that kind in it is
    reported, and belongs in `SHADOWED_BY_DESIGN` if it is meant.

    Never a leak, whatever the baseline: a name the class does not define or defines as data (a
    dataclass field's default, a class-level default set per instance, a `Limiter`'s `limit`
    and `_lock`), which monkeypatch restores exactly, and what a `functools.cached_property`
    keeps in the `__dict__`. An object without a `__dict__` (`__slots__` only) can hold no
    such name. Only objects whose type the hub defines are looked at, so not `forge._opener`
    (urllib's, which the conftest patches for every test), and no module, class or function.
    An object the hub holds deeper (in a list or a dict, or on another object) is not looked
    at: no test patches one today. The search executes nothing of the objects it looks at and
    lets nothing they raise out (`_shadows`); several names of one object come in the order
    of the names."""
    return [
        (where, holder, key)
        for where, holder, key in _shadows()
        if (id(holder), key) not in _by_design and f"{where}.{key}" not in SHADOWED_BY_DESIGN
    ]


def unshadow_methods() -> list[str]:
    """Removes what `shadowed_methods` finds, so the class's method is the object's again, and
    names each as `module.NAME.attribute`, from the module's and the attributes' names alone.
    The entry is taken out of the instance dictionary itself, not with `delattr`."""
    names: list[str] = []
    for where, holder, attribute in shadowed_methods():
        own = _own_dict(holder)
        if own is not None:
            own.pop(attribute, None)
        names.append(f"{where}.{attribute}")
    return names


def patch_method_of(
    monkeypatch: pytest.MonkeyPatch, instance: object, name: str, fake: Callable[..., object]
) -> None:
    """`fake` in place of the method `name` for this one object, until the test ends: what
    `monkeypatch.setattr(instance, name, fake)` means, with nothing set on the instance, so
    nothing can stay there (`shadowed_methods`). The class is patched with a descriptor that
    answers `fake` when the attribute is read through this object, and for every other object
    of the class, and for the class itself, what the class held before, bound the way that
    does it itself: a function, a staticmethod, a classmethod and an `async def` each keep
    their own way of being called. `fake` takes the method's arguments without `self`."""
    kind = type(instance)
    monkeypatch.setattr(kind, name, _ForTheOne(instance, fake, getattr_static(kind, name)))


class _ForTheOne:
    """`patch_method_of`'s stand-in in the class: `fake` for the one object, else the class's
    own attribute through its own `__get__`."""

    def __init__(self, instance: object, fake: Callable[..., object], real: object) -> None:
        self.instance, self.fake, self.real = instance, fake, real

    def __get__(self, obj: object, objtype: type | None = None) -> object:
        if obj is self.instance:
            return self.fake
        bind = getattr(self.real, "__get__", None)
        return self.real if bind is None else bind(obj, objtype)


# Whether a test that leaves such an attribute behind fails in its teardown. False: it is
# removed all the same and the run only warns.
SHADOWED_METHOD_FAILS = True


def left_shadowed(names: list[str]) -> None:
    """What the check after each test does with the names it removed: the one place that
    decides between failing the test and a warning."""
    if not names:
        return
    message = (
        f"the test left {', '.join(names)} set on the instance, where it hides every later"
        " patch of the class's method (an assignment on the instance does that, and so does"
        " `monkeypatch.setattr(instance, name, fake)` where pytest's undo sets the bound method"
        " on the instance). Patch the class instead:"
        " `patch_method_of(monkeypatch, instance, name, fake)` from tests/conftest.py for this"
        " one object, or `monkeypatch.setattr(type(instance), name, fake)`, the fake taking"
        " `self`, for every object of the class"
    )
    if SHADOWED_METHOD_FAILS:
        raise ShadowedMethod(message)
    warnings.warn(message, stacklevel=1)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item) -> Generator[None, object, object]:
    """After every fixture that ends with the test is torn down: pytest's own implementation of
    this hook runs the test's whole teardown (the function's fixtures, monkeypatch's undo among
    them, and a module's or the session's when this was their last test), and a wrapper goes on
    after its `yield` only when that has returned; `tryfirst` makes this the outermost wrapper.
    Monkeypatch's undo can be what leaves the attribute, so no fixture's teardown sees it
    reliably.
    What `shadowed_methods` finds is removed, so the next test starts without it whatever
    happens here, and the test that left it fails by name (`left_shadowed`). A teardown that
    failed by itself keeps its own error."""
    names: list[str] = []
    try:
        result = yield
    finally:
        names = unshadow_methods()
    left_shadowed(names)
    return result


measure_by_design()


class LingeringFrameRead(RuntimeError):
    """A maintenance-frame read a 503 page started did not end in time; it would write its
    frame, or its failure, after the reset between tests."""


def settle_frame_reads(
    timeout: float = 15.0, *, monotonic: Callable[[], float] = time.monotonic
) -> None:
    """Wait for every running `maintenance-frame` read, all of them within one deadline, and
    raise `LingeringFrameRead` naming a read still alive after it (tsk-cpyqh9c2p9cs: a late
    read wrote its frame into the next test). A read that ends within the wait, with its frame
    or its failure, is accepted. Joins nothing when the thread is renamed, so the regression
    tests in `test_maintenance.py` assert the thread's name first. `monotonic` is the clock of
    the deadline, which a test gives to check each join's share of it (review A3144)."""
    deadline = monotonic() + timeout
    for reading in threading.enumerate():
        if reading.name != "maintenance-frame":
            continue
        reading.join(max(0.0, deadline - monotonic()))
        if reading.is_alive():
            raise LingeringFrameRead(
                f"the frame read {reading!r} did not end within {timeout:g} s; it would land"
                " after the reset between tests"
            )


@pytest.fixture(autouse=True)
def _fresh_process_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """In-process state (limits, nonces, clock, the forge's repository visibility)
    must not leak between tests. It asks for `monkeypatch` so that monkeypatch is set up
    before it and undone after its teardown: pytest orders independent autouse fixtures by
    name, which would put this one first and its teardown last (review A3145)."""
    from maity_hub import (
        availability,
        clock,
        forge,
        images,
        ktw,
        listening,
        not_listening,
        public_pages,
        shared_budget,
        shared_counts,
        statistics,
    )
    from maity_hub.auth import caller, nonces, verifiers
    from maity_hub.auth.credentials import NonceWindow
    from maity_hub.routes import badges, device_codes

    # The counts in the database belong to the previous test's app and engine; the tables
    # are emptied between tests anyway, and the next app configures its own.
    shared_counts.configure(None)
    shared_budget.configure(None)
    from maity_hub import chat_gate

    chat_gate.configure(True)  # as the `settings` above, for a test that builds no app
    verifiers.configure(None)  # a credential written outside an app is stored plain
    from maity_hub import secretbox

    secretbox.configure(None)  # no rotation running, unless a test's app sets MAITY_SECRET_KEY_OLD
    listening.stop(every=True)  # a test's apps left on PostgreSQL share nothing with the next
    listening.reset()
    # The limits are the module's, set by the last app built: back to the defaults, so a test
    # that built an app with its own limit leaves none behind.
    badges.BY_ADDRESS.configure(*Settings.badge_limit)
    public_pages.BY_ADDRESS.configure(*Settings.public_page_limit)
    # Every limiter counts in this process here (the shared counts are off, above): one source
    # address and a few fixed addresses make all the visitors of the suite.
    for limiter in process_limiters():
        limiter.reset()
    from maity_hub import read_limits

    read_limits.reset()  # the reads per credential, and the instance's value kept for them
    device_codes.BREAKER.reset()
    # Tests run the availability sweep themselves; a worker's sweep in the middle of a
    # slow test would write to its database unasked.
    availability.INTERVAL = 24 * 3600.0
    not_listening.INTERVAL = 24 * 3600.0
    from maity_hub.jourfixe import worker as jour_fixe_worker

    jour_fixe_worker.INTERVAL = 24 * 3600.0
    from maity_hub.duties import worker as duties_worker

    duties_worker.INTERVAL = 24 * 3600.0
    from maity_hub.auth import second_factor

    second_factor.WRONG_CODES_IN_SESSION.reset()
    caller.NONCES = NonceWindow()
    # Where the database keeps the nonces, every `SWEEP_EVERY`th claim of the process deletes
    # the expired ones (`nonces.first_use`). The count would come from whatever tests ran
    # before in this worker, so each test starts it at zero and no test's statements hold
    # that delete by chance (review A3228 of #2409); none claims that many itself.
    nonces._claims[0] = 0
    forge._seen.clear()
    forge._marks.clear()
    forge._marks_floor = 0
    forge._budgets.clear()
    from maity_hub import github_app, probe

    with probe._missing_lock:  # a missing ref one test's reader looked at is not the next's
        probe._missing.clear()
    github_app._refused.clear()  # a mint refused in one test is not refused in the next
    github_app._forgets.clear()
    images.reset()
    # A method left on one of the hub's objects outside a test's own teardown (a fixture of a
    # wider scope, an import) goes here; a test that leaves one fails in its teardown
    # (`pytest_runtest_teardown` above), which removes it too.
    unshadow_methods()
    ktw.CACHE.clear()
    ktw.RAW.clear()
    # `GET /admin/statistics` keeps its answer for an hour per window (§16.6): one test's read
    # (every GET route of tests/test_list_rows.py) must not answer the next test's.
    statistics.CACHE.clear()
    from maity_hub import ktw_reads

    ktw_reads.FOREIGN.clear()
    ktw_reads.OUTSIDE_CACHE.clear()  # the peer link to `ktw.CACHE` stays
    ktw_reads._outside_seen.clear()
    ktw_reads._asked_now.set(frozenset())  # no answer of an earlier test counts as this one's
    ktw_reads._slots.clear()
    ktw_reads._flights.clear()
    ktw_reads._failed.clear()
    from maity_hub import contract_text

    contract_text.forget()  # a kept branch head must not answer the next test's reads
    from maity_hub import maintenance

    maintenance.forget()  # one test's window must not refuse the next test's requests
    # A frame read an earlier test's 503 page started may still run; it would write its frame,
    # or its failure, after the reset below (tsk-cpyqh9c2p9cs), so it ends first. The teardown
    # below already waits for a test's own reads; this one catches a read started outside a
    # test's function scope.
    settle_frame_reads()
    maintenance.forget_frame()
    # The window cache's clock stands still: a counting test must not see the window read
    # again because its runner is slow (tsk-aaprca1rs4ny); a test that wants expiry moves it.
    # Through monkeypatch, so a test's own patch of `monotonic` is undone to the process clock,
    # not to this stand-still one.
    monkeypatch.setattr(maintenance, "monotonic", lambda: 0.0)
    yield
    from maity_hub import longpoll

    # A read this test's 503 page started is waited for here, so its late result lands in this
    # test, not the next one; a read that ends within the wait is accepted. This fixture asks for
    # `monkeypatch`, so its undo comes after this teardown and a test's patched `frame_of` is
    # still in place while the read is waited for. Only a read still alive after the wait fails
    # this test's teardown; the resets below run all the same, so the next test does not find
    # this one's clock or a set `stopping` (reviews A3144, A3145).
    try:
        settle_frame_reads()
    finally:
        clock.reset()
        longpoll.stopping.clear()
        from maity_hub import wakeups

        # A listener a test left running would keep the next test's waits on the slow safety
        # re-check; a stopped one has cleared it already (tsk-pekzwky49pa8).
        wakeups._listening.clear()


@pytest.fixture
def migrated(engine: Engine, _migrated_sqlite_file: Path | None) -> Engine:
    migrate_fast(engine, _migrated_sqlite_file)
    return engine


ClientFactory = Callable[..., TestClient]


@pytest.fixture
def make_client(settings: Settings, migrated: Engine) -> Iterator[ClientFactory]:
    """A client with settings overrides, a base URL (https for TLS) and a peer address."""
    opened: list[TestClient] = []

    def factory(
        base_url: str = "https://hub.example",
        peer: str = "203.0.113.7",
        **overrides: object,
    ) -> TestClient:
        app = create_app(replace(settings, **overrides), migrated)  # type: ignore[arg-type]
        client = TestClient(app, base_url=base_url, client=(peer, 50000))
        client.__enter__()
        opened.append(client)
        return client

    yield factory
    for client in opened:
        client.__exit__(None, None, None)
