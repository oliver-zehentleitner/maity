"""`maity-hub serve` and `maity-hub migrate`, the operator's account commands, the copy of the
attachments into a bucket, the sealing of stored verifiers, the rotation of the instance key,
and the load test's seed."""

from __future__ import annotations

import argparse
import asyncio
import functools
import getpass
import json
import logging
import multiprocessing
import os
import sys
import threading
from pathlib import Path
from types import FrameType
from typing import Any

import uvicorn
from sqlalchemy import exists, insert, inspect, literal, select
from sqlalchemy.exc import SQLAlchemyError
from uvicorn.config import STARTUP_FAILURE
from uvicorn.supervisors import multiprocess

from maity_hub import (
    __version__,
    attachment_store,
    attachments,
    avatars,
    clock,
    handle_register,
    handles,
    loadtest,
    longpoll,
    moderation,
    namespace,
    paths,
    process_guard,
    public_pages,
    secretbox,
    serving,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.app import (
    SchemaNotCurrentError,
    check_startup,
    check_web_dir,
    create_app,
    require_current_schema,
    require_unprivileged_role,
    serving_engine,
    start_once,
    warn_on_connection_budget,
)
from maity_hub.auth import second_factor_reset, verifiers
from maity_hub.auth.passwords import MIN_LENGTH, hash_password
from maity_hub.config import ConfigError, Settings, redact_database_url
from maity_hub.db import current_revision, head_revision, make_engine, migrate
from maity_hub.errors import ApiError, driver_fields, driver_reason
from maity_hub.ids import new_id
from maity_hub.mail import address as addresses
from maity_hub.notifications.address import claim_verified
from maity_hub.plain_text import plain_name

EXIT_FAILURE = 1
EXIT_CONFIG = 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="maity-hub", description="The Maity hub server.")
    parser.add_argument("--version", action="version", version=f"maity-hub {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="serve the API and the dashboard")
    commands.add_parser("migrate", help="bring the database schema to the current version")
    seal = commands.add_parser(
        "seal-verifiers",
        help="seal the credentials' plain verifiers with MAITY_SECRET_KEY; only with "
        "MAITY_SEAL_VERIFIERS=1, a second run seals nothing",
    )
    seal.add_argument(
        "--dry-run",
        action="store_true",
        help="only count the sealed and the plain verifiers; writes nothing, needs no setting",
    )
    rekey_parser = commands.add_parser(
        "rekey",
        help="rotate the instance key: reseal with MAITY_SECRET_KEY what MAITY_SECRET_KEY_OLD "
        "sealed (hub/context/secrets.md); a second run reseals nothing",
    )
    rekey_parser.add_argument(
        "--dry-run", action="store_true", help="only count what a run would change; writes nothing"
    )
    owner = commands.add_parser("owner", help="manage human accounts")
    owner_commands = owner.add_subparsers(dest="owner_command", required=True)
    create = owner_commands.add_parser(
        "create",
        help="create a human account; the password is read from the terminal or standard input",
    )
    create.add_argument("--handle", required=True)
    create.add_argument("--display-name", required=True)
    create.add_argument(
        "--email",
        required=True,
        help="the account's address, stored as verified: the password signs in with it",
    )
    factor = commands.add_parser("second-factor", help="the second factor of a human account")
    factor_commands = factor.add_subparsers(dest="factor_command", required=True)
    reset = factor_commands.add_parser(
        "reset",
        help="reset a human's second factor at once, the last way in (docs/api.md §2.8.3)",
    )
    reset.add_argument("--handle", required=True)
    account = commands.add_parser("account", help="an account's moderation (docs/api.md §16.8)")
    account_commands = account.add_subparsers(dest="account_command", required=True)
    unsuspend = account_commands.add_parser(
        "unsuspend", help="lift an instance admin's suspension of a human account"
    )
    unsuspend.add_argument("--handle", required=True)
    load = commands.add_parser("loadtest", help="the load test's accounts (loadtest/README.md)")
    load_commands = load.add_subparsers(dest="load_command", required=True)
    seed = load_commands.add_parser(
        "seed", help="seed lt-<n> accounts into this hub's database and write their keys to a file"
    )
    seed.add_argument("--humans", type=int, required=True)
    seed.add_argument("--out", required=True, help="a new file; it holds secrets")
    purge = load_commands.add_parser(
        "purge", help="delete every row of the lt-<n> accounts; without --apply only count"
    )
    purge.add_argument("--apply", action="store_true")
    files = commands.add_parser("attachments", help="the attachment store (docs/api.md §8.7)")
    files_commands = files.add_subparsers(dest="attachments_command", required=True)
    copy = files_commands.add_parser(
        "copy-to-s3",
        help="copy the files under MAITY_ATTACHMENT_DIR into the bucket of the s3 store",
    )
    copy.add_argument(
        "--apply",
        action="store_true",
        help="copy, and remove from the bucket what was deleted since an earlier run; without it "
        "only count",
    )
    quick = commands.add_parser(
        "quickstart",
        help="a personal hub on SQLite: set up a new database, the first account, then serve",
    )
    quick.add_argument("--handle", help="the first account's handle (default: your login name)")
    quick.add_argument("--display-name", help="its display name (default: the handle)")
    quick.add_argument(
        "--email", help="its address, the one you sign in with (asked for when not given)"
    )
    args = parser.parse_args(argv)

    if args.command in ("serve", "quickstart"):
        serving.configure_logging()
    else:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        return _fail(str(error), EXIT_CONFIG)
    # Every command reads with the key a rotation replaces, as an app does (`create_app`): the
    # parent of several workers checks the stored secrets before any app exists, and `owner`,
    # `migrate` and `seal-verifiers` read or lock without one (hub/context/secrets.md).
    secretbox.configure(settings.secret_key_old, settings.secret_key)

    if args.command == "migrate":
        return _migrate(settings)
    if args.command == "seal-verifiers":
        return _seal_verifiers(settings, args.dry_run)
    if args.command == "rekey":
        return _rekey(settings, args.dry_run)
    if args.command == "owner":
        return _owner_create(settings, args.handle, args.display_name, args.email)
    if args.command == "second-factor":
        return _second_factor_reset(settings, args.handle)
    if args.command == "account":
        return _unsuspend(settings, args.handle)
    if args.command == "quickstart":
        return _quickstart(settings, args.handle, args.display_name, args.email)
    if args.command == "attachments":
        return _copy_to_s3(settings, apply=args.apply)
    if args.command == "loadtest" and args.load_command == "purge":
        return _loadtest_purge(settings, apply=args.apply)
    if args.command == "loadtest":
        return _loadtest_seed(settings, args.humans, Path(args.out))
    return _serve(settings)


def _copy_to_s3(settings: Settings, *, apply: bool) -> int:
    """From the volume to the bucket, before the hub runs on `s3` alone; idempotent, so it runs
    once while the hub still serves from the volume and once more after it stopped."""
    if settings.attachment_dir is None:
        return _fail("MAITY_ATTACHMENT_DIR is not set: the files to copy are there", EXIT_CONFIG)
    if settings.attachment_s3 is None:
        return _fail(
            "MAITY_ATTACHMENT_STORE is not s3: set it and MAITY_ATTACHMENT_S3_BUCKET", EXIT_CONFIG
        )
    source = attachment_store.LocalStore(settings.attachment_dir)
    target = attachment_store.S3Store(settings.attachment_s3)
    try:
        engine = make_engine(settings.database_url)
        require_current_schema(engine)
        done = attachment_store.copy_local_to_s3(
            source,
            target,
            apply=apply,
            live=lambda project: _live_attachments(engine, project),
            still=lambda key: _still_live(engine, key),
        )
        # The bucket's objects whose attachment was deleted since an earlier run (the hub
        # still on the volume deletes only there), as the hub's sweep under `s3` removes them;
        # without `--apply` only counted.
        cleaned = _clean_bucket(engine, target, apply=apply)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    verb, removed = ("copied", "removed from") if apply else ("to copy", "to remove from")
    print(
        f"{verb}: {done['copied']}, already there: {done['present']}, "
        f"different in the bucket: {done['differs']}, "
        f"deleted, not copied: {done['skipped_deleted']}, "
        f"deleted, {removed} the bucket: {cleaned['tombstoned'] + cleaned['orphans']}, "
        f"failed: {done['failed'] + cleaned['failed']}"
    )
    return EXIT_FAILURE if done["failed"] or cleaned["failed"] or done["differs"] else 0


def _clean_bucket(engine: Any, target: attachment_store.S3Store, *, apply: bool) -> dict[str, int]:
    """The sweep's removals against the bucket, without expiring rows: a tombstone's object,
    and an object no row names once it is older than `BLOB_GRACE` (an upload in flight under
    `s3` is younger). Without `apply` only counted. A failure of the store or the database is
    logged and counted; the copy itself stands, and its counts are printed."""
    try:
        done = attachments.sweep(engine, target, expiring=False, apply=apply)
    except (attachment_store.StoreError, SQLAlchemyError) as error:
        # A database error as `_database_error` gives it, never the driver's text; the store's
        # own errors are the hub's words.
        reason = (
            _database_reason(error)
            if isinstance(error, SQLAlchemyError)
            else (str(error).strip().splitlines() or [type(error).__name__])[0]
        )
        logging.getLogger(__name__).error("cleaning the bucket: %s", reason)
        return {"tombstoned": 0, "orphans": 0, "failed": 1}
    return {"tombstoned": done["tombstoned"], "orphans": done["orphans"], "failed": 0}


def _live_attachments(engine: Any, project: str) -> set[str] | None:
    """The attachments of a project that have a row and are not deleted, for the copy; None
    for a folder no project has."""
    with engine.connect() as conn:
        if conn.execute(select(t.project.c.id).where(t.project.c.id == project)).first() is None:
            return None
        rows = conn.execute(
            select(t.attachment.c.id).where(
                t.attachment.c.project_id == project, t.attachment.c.deleted_at.is_(None)
            )
        )
        return {str(row.id) for row in rows}


def _still_live(engine: Any, key: str) -> bool:
    """Whether the attachment of a blob key still has a row that is not deleted."""
    project, _, attachment_id = key.partition("/")
    with engine.connect() as conn:
        found = conn.execute(
            select(t.attachment.c.id).where(
                t.attachment.c.id == attachment_id,
                t.attachment.c.project_id == project,
                t.attachment.c.deleted_at.is_(None),
            )
        ).first()
    return found is not None


def _loadtest_refusal(settings: Settings) -> str | None:
    if not os.environ.get("MAITY_PUBLIC_URL"):  # the operator's name for the hub, never derived
        return "MAITY_PUBLIC_URL is not set"
    return loadtest.refusal(
        settings.public_url,
        os.environ.get("LOADTEST_CONFIRMED_TEST_SYSTEM"),
        os.environ.get("LOADTEST_CONFIRMED_PRODUCTION"),
    )


def _loadtest_purge(settings: Settings, *, apply: bool) -> int:
    why = _loadtest_refusal(settings)
    if why is not None:
        return _fail(f"refused: {why}", EXIT_CONFIG)
    try:
        engine = make_engine(settings.database_url)
        require_current_schema(engine)
        counted = loadtest.purge(engine, change=apply)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except loadtest.Refused as error:
        return _fail(f"refused: {error}", EXIT_FAILURE)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    for name, count in counted.items():
        print(f"{name}: {count}")
    print(
        ("deleted" if apply else "would delete") + f" the rows of {counted.get('human', 0)} humans"
    )
    return 0


def _loadtest_seed(settings: Settings, humans: int, out: Path) -> int:
    why = _loadtest_refusal(settings)
    if why is not None:
        return _fail(f"refused: {why}", EXIT_CONFIG)
    if humans < 0:
        return _fail("--humans: 0 or more", EXIT_CONFIG)
    if out.exists():  # before the database is asked anything; again when it is created
        return _fail(f"refused: {out} exists", EXIT_CONFIG)
    try:
        engine = make_engine(settings.database_url)
        require_current_schema(engine)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    try:
        # sealed as the hub seals them
        verifiers.configure(settings.secret_key, settings.seal_verifiers)
        made = loadtest.seed(engine, humans, out)
    except FileExistsError:
        return _fail(f"refused: {out} exists", EXIT_CONFIG)
    print(f"seeded {made} humans into {out}")
    return 0


def _read_password() -> str | None:
    """From the terminal, asked twice; or the first line of standard input. Never argv."""
    if sys.stdin.isatty():
        first = getpass.getpass("password: ")
        if getpass.getpass("again: ") != first:
            return None
        return first
    return sys.stdin.readline().rstrip("\n")


def _owner_create(
    settings: Settings, handle: str, display_name: str, email: str, *, first: bool = False
) -> int:
    """The account with its address as verified (docs/api.md §2.1): the password signs in
    by it, with no mail sent, on an instance that has none set up yet."""
    if not handles.FORMAT.fullmatch(handle):  # the hub's one rule, 2 to 31 (§6.24)
        return _fail(
            "--handle: lower-case letters, digits and '-', 2 to 31 characters", EXIT_CONFIG
        )
    if paths.handle_reserved(handle, by_operator=True):  # §16.11, the words; not the length
        return _fail(f"the handle {handle!r} is reserved", EXIT_CONFIG)
    if not display_name.strip() or len(display_name) > 200:
        return _fail("--display-name: 1 to 200 characters", EXIT_CONFIG)
    if not plain_name(display_name):
        return _fail(
            "--display-name: plain text: no control, format or line-break character", EXIT_CONFIG
        )
    email = email.strip()
    if not addresses.valid(email):
        return _fail("--email: one address, local-part@domain (docs/api.md §18.4)", EXIT_CONFIG)
    normalized = addresses.normalized(email)
    password = _read_password()
    if not password:
        return _fail("no password given, or the two entries differ", EXIT_CONFIG)
    if len(password) < MIN_LENGTH:
        return _fail(f"a password has at least {MIN_LENGTH} characters", EXIT_CONFIG)
    try:
        engine = make_engine(settings.database_url)
        require_current_schema(engine)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    try:
        addresses.prepare(engine, settings.secret_key)  # before the lock's transaction
        with engine.begin() as conn:
            human_id = new_id("human")
            values = {
                "id": human_id,
                "handle": handle,
                "display_name": display_name,
                "password_hash": hash_password(password),
                "created_at": clock.now(),
            }
            if first:
                # quickstart's first account: the check that no human exists and the
                # insert are one statement, so an account another process created while
                # the password was asked for is never joined by a second admin.
                columns = [t.human.c[name] for name in values]
                rows = select(*(literal(values[c.name], type_=c.type) for c in columns)).where(
                    ~exists(select(t.human.c.id))
                )
                if conn.execute(insert(t.human).from_select(columns, rows)).rowcount != 1:
                    return _fail(
                        "an account was created meanwhile; sign in with it, "
                        "or run quickstart again",
                        EXIT_FAILURE,
                    )
                if not handle_register.claim(conn, handle, handle_register.HUMAN, human_id):
                    raise _HandleTaken  # an organisation took it meanwhile: the account rolls back
            else:
                if conn.execute(select(t.human.c.id).where(t.human.c.handle == handle)).first():
                    return _fail(f"a human with the handle {handle!r} exists", EXIT_FAILURE)
                if handle_register.taken(conn, handle):
                    return _fail(f"an organisation has the handle {handle!r}", EXIT_FAILURE)
                handles.lock(conn, handles.HUMANS, handle)
                if handles.holder(conn, handles.HUMANS, handle) is not None:
                    return _fail(
                        f"a human kept the handle {handle!r} as an alias",
                        EXIT_FAILURE,
                    )
                conn.execute(insert(t.human).values(**values))
                if not handle_register.claim(conn, handle, handle_register.HUMAN, human_id):
                    raise _HandleTaken  # an organisation took it meanwhile: the account rolls back
            write_guard.make_row(conn, human_id)
            if not claim_verified(conn, normalized, human_id, secret_key=settings.secret_key):
                raise _AddressTaken  # another account's address: the account rolls back
    except _HandleTaken:
        return _fail(f"the handle {handle!r} was taken meanwhile", EXIT_FAILURE)
    except _AddressTaken:
        return _fail(f"another account has the address {normalized}", EXIT_FAILURE)
    except SQLAlchemyError as error:
        return _database_error(settings, error)
    finally:
        engine.dispose()
    print(f"maity-hub: created {handle} ({human_id}), signing in as {normalized}")
    return 0


class _HandleTaken(Exception):
    """The register refused the new account's handle after the checks: roll it back."""


class _AddressTaken(Exception):
    """Another account holds the address as its verified one: roll the new account back."""


def _second_factor_reset(settings: Settings, handle: str) -> int:
    """The operator's reset (§2.8.3): at once, the enrolment and the recovery codes gone,
    every session of the human ended, the record and the mail as for any reset, `by:
    operator`."""
    try:
        engine = make_engine(settings.database_url)
        require_current_schema(engine)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    try:
        with engine.begin() as conn:
            try:
                done = second_factor_reset.operator_reset(conn, handle)
            except ApiError:  # no such human
                return _fail(f"no human with the handle {handle!r}", EXIT_FAILURE)
    except SQLAlchemyError as error:
        return _database_error(settings, error)
    finally:
        engine.dispose()
    if not done:
        return _fail(f"{handle} has no second factor enrolled", EXIT_FAILURE)
    print(f"maity-hub: reset the second factor of {handle}; every session of theirs has ended")
    return 0


def _unsuspend(settings: Settings, handle: str) -> int:
    """The operator lifts a suspension (§16.8); nothing comes back by itself: the account
    signs in again, and its agents and runners join and pair again."""
    try:
        engine = make_engine(settings.database_url)
        require_current_schema(engine)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    try:
        # A process without the app renders the page it brings back (docs: public-pages.md).
        public_pages.configure(settings)
        with engine.begin() as conn:
            human_id = handles.human_id_of(conn, handle)  # the handle or an alias (§6.24)
            if human_id is None:
                return _fail(f"no human with the handle {handle!r}", EXIT_FAILURE)
            lifted = moderation.unsuspend(conn, human_id)
    except SQLAlchemyError as error:
        return _database_error(settings, error)
    finally:
        engine.dispose()
    if not lifted:
        return _fail(f"{handle} is not suspended", EXIT_FAILURE)
    print(f"maity-hub: lifted the suspension of {handle}; they can sign in again")
    return 0


def _fail(message: str, code: int) -> int:
    print(f"maity-hub: {message}", file=sys.stderr)
    return code


def _database_reason(error: Exception) -> str:
    """What a command says of a database error: the classes, the driver's codes and one cause
    from a fixed list, as the hub's log does (`errors.driver_fields`, `errors.driver_reason`).
    Never the driver's text: a malformed URL makes the driver quote the whole connection
    string, the password included, and `migrate` runs as a job whose output is kept in logs."""
    reason = driver_reason(error)
    if not reason:  # no driver behind it: SQLAlchemy's own error, or a missing driver
        reason = f"{type(error).__module__}.{type(error).__qualname__} unclassified"
        if isinstance(error, ImportError) and error.name:
            reason += f" module={error.name}"  # the driver to install; a module name, no secret
    return f"{reason} {driver_fields(error)}"


def _database_error(settings: Settings, error: Exception) -> int:
    # The URL only in its redacted form, the error only as `_database_reason` gives it.
    return _fail(
        f"database {redact_database_url(settings.database_url)}: {_database_reason(error)}",
        EXIT_FAILURE,
    )


def _migrate(settings: Settings) -> int:
    try:
        engine = make_engine(settings.database_url)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    try:
        with engine.connect() as conn:
            holders = namespace.reserved_holders(conn)
            kept = namespace.kept_holders(conn)
        if holders:  # a release that reserves a held word does not go on (docs/api.md §16.11)
            message = (
                "a word that docs/api.md §16.11 reserves is already held, rename it first: "
                + ", ".join(holders)
            )
            if any(holder.startswith(namespace.ALIAS_HOLDER + " ") for holder in holders):
                message += (
                    "; a project alias cannot be renamed: with the hub stopped, delete it by hand"
                    " from project_alias, as docs/upgrade/0.1.0.md does in step 6 of"
                    " 'Stop the hub for the upgrade' (docs/api.md §16.11, 'When the list grows')"
                )
            return _fail(message, EXIT_FAILURE)
        if kept:  # reserved for new claims only: the holders keep them (docs/api.md §16.11)
            print(
                "maity-hub: held, and kept by their holders, though new accounts may not take "
                "them (docs/api.md §16.11): " + ", ".join(kept),
                file=sys.stderr,
            )
        before = current_revision(engine)
        try:
            migrate(engine, secret_key=settings.secret_key)
        except SQLAlchemyError:
            # Where the run left the schema, after the last attempt (db.migrate): on PostgreSQL
            # the chain is one transaction and this is `before`; MariaDB commits per step.
            try:
                now = current_revision(engine) or "empty"
            except SQLAlchemyError:
                now = "unknown"
            print(
                f"maity-hub: schema stays at {now}, head {head_revision(engine)} not reached",
                file=sys.stderr,
            )
            raise
        print(f"maity-hub: schema {before or 'empty'} -> {head_revision(engine)}")
    except SQLAlchemyError as error:
        return _database_error(settings, error)
    finally:
        engine.dispose()
    return 0


def _seal_verifiers(settings: Settings, dry_run: bool = False) -> int:
    """The explicit step that seals the verifiers written before sealing was switched on
    (hub/context/credentials.md); no migration seals. Idempotent: a sealed row stays. Prints
    `sealed N, already sealed M, plain left K` per table and in all; exit 1 when a plain row
    is left after a real run (one written meanwhile). `--dry-run` only counts."""
    key = settings.secret_key
    if not dry_run and (not settings.seal_verifiers or key is None):
        return _fail(
            "refused: sealing is off; set MAITY_SEAL_VERIFIERS=1 and MAITY_SECRET_KEY first",
            EXIT_CONFIG,
        )
    try:
        engine = make_engine(settings.database_url)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    try:
        require_current_schema(engine)
        if dry_run or key is None:
            counted = verifiers.count(engine)
        else:
            counted = verifiers.seal_and_count(engine, key)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except SQLAlchemyError as error:
        return _database_error(settings, error)
    finally:
        engine.dispose()
    total = verifiers.Counted(
        sealed=sum(c.sealed for c in counted.values()),
        already=sum(c.already for c in counted.values()),
        left=sum(c.left for c in counted.values()),
    )
    for name, line in (*counted.items(), ("total", total)):
        print(
            f"{name}: sealed {line.sealed}, already sealed {line.already}, plain left {line.left}"
        )
    if dry_run:
        print("dry run: nothing written")
        return 0
    if total.left:
        return _fail(
            f"{total.left} plain verifier(s) left: written while this ran; run it again",
            EXIT_FAILURE,
        )
    return 0


def _rekey(settings: Settings, dry_run: bool = False) -> int:
    """`maity-hub rekey` (`maity_hub.rekey`): exit 1 when a value opens with neither key
    (before the run: nothing written; after it: written meanwhile by a pod on another key),
    or when values are left under the old key after a real run (written meanwhile by a pod
    without the new key: run it again)."""
    from maity_hub import rekey

    if settings.secret_key is None:
        return _fail(
            "refused: MAITY_SECRET_KEY is not set: there is no key to rekey to", EXIT_CONFIG
        )
    try:
        engine = make_engine(settings.database_url)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    try:
        require_current_schema(engine)
        report = rekey.run(engine, settings.secret_key, settings.secret_key_old, dry_run=dry_run)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except SQLAlchemyError as error:
        return _database_error(settings, error)
    finally:
        engine.dispose()
    for line in rekey.lines(report, dry_run):
        print(line)
    if report.refused:
        return EXIT_FAILURE
    if report.unopenable:
        return _fail(
            f"{report.unopenable} value(s) open with neither key after the run: not done",
            EXIT_FAILURE,
        )
    if not dry_run and report.left:
        return _fail(
            f"{report.left} value(s) left with the old key: written while this ran; run it again",
            EXIT_FAILURE,
        )
    return 0


def _default_handle() -> str:
    """The login name when `owner create` takes it as a handle (not `admin`, nor a product word,
    §16.11; any length from 2), else `owner`, which stays free for this."""
    try:
        login = getpass.getuser().lower()
    except (KeyError, OSError):  # no passwd entry, no LOGNAME
        return "owner"
    usable = handles.FORMAT.fullmatch(login) and not paths.handle_reserved(login, by_operator=True)
    return login if usable else "owner"


def _read_email() -> str | None:
    """From the terminal; standard input stays the password's (`_read_password`)."""
    if not sys.stdin.isatty():
        return None
    return input("email address (you sign in with it): ").strip() or None


def _quickstart(
    settings: Settings, handle: str | None, display_name: str | None, email: str | None
) -> int:
    """`migrate` on a new SQLite database, `owner create` while there is no human, then
    `serve`. New means no tables at all: a file with tables but no schema version, or a
    database behind the current schema, is refused, because migrations never run
    implicitly on a database that already holds something."""
    if not settings.database_url.startswith("sqlite"):
        return _fail(
            "quickstart is the local path on SQLite; for "
            f"{redact_database_url(settings.database_url)} run migrate, owner create and serve",
            EXIT_CONFIG,
        )
    try:
        engine = make_engine(settings.database_url)
        unversioned = current_revision(engine) is None
        tables = inspect(engine).get_table_names()
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    if unversioned and tables:
        engine.dispose()  # not a new file: whatever it holds, only `migrate` touches it
        return _fail(
            f"{redact_database_url(settings.database_url)} holds tables but no Maity schema "
            "version; start in an empty directory, or run `maity-hub migrate` if it is a hub",
            EXIT_FAILURE,
        )
    new = unversioned
    try:
        if new:
            migrate(engine, secret_key=settings.secret_key)
            print(f"maity-hub: schema empty -> {head_revision(engine)}")
        else:
            require_current_schema(engine)
        with engine.connect() as conn:
            someone = conn.execute(select(t.human.c.id).limit(1)).first() is not None
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except SQLAlchemyError as error:
        return _database_error(settings, error)
    finally:
        engine.dispose()
    banner = []
    if someone:
        print("maity-hub: this hub has accounts; sign in with yours")
    else:
        handle = handle or _default_handle()
        email = email or _read_email()
        if email is None:
            return _fail(
                "--email: the first account's address, the one it signs in with", EXIT_CONFIG
            )
        created = _owner_create(settings, handle, display_name or handle, email, first=True)
        if created != 0:
            return created
        banner.append(f"maity-hub: sign in as {addresses.normalized(email.strip())}")
    return _serve(settings, banner)


def _serve(settings: Settings, banner: list[str] | None = None) -> int:
    refused = serving.refusal(settings)
    if refused is not None:
        return _fail(refused, EXIT_CONFIG)
    # Neither the decoder nor any other process of the hub's user reads this one's /proc
    # entries (`process_guard`). The secrets leave the environment before anything is started:
    # the supervisor of several workers holds them in memory and hands them to each worker on a
    # channel of the worker's own (`_WorkerProcess`); neither a worker nor the resource tracker
    # `spawn` starts inherits them.
    process_guard.undumpable()
    secrets = process_guard.drop_secrets()
    if settings.workers > 1:
        return _serve_workers(settings, banner, secrets)
    try:
        engine = serving_engine(settings)
        require_current_schema(engine)
        require_unprivileged_role(engine, settings)
        warn_on_connection_budget(engine, settings)
        app = create_app(settings, engine)
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except ConfigError as error:
        return _fail(str(error), EXIT_CONFIG)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    # Whether the image decoder may run here, asked once in a thread of its own: a refusal is in
    # the log right after the start, which it never delays (`avatars.check_decoder`).
    avatars.start_decoder_check()
    _Server(_config(settings, app), banner=[*(banner or []), _where(settings)]).run()
    return 0


def _config(settings: Settings, app: Any, workers: int = 1) -> uvicorn.Config:
    return uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        proxy_headers=False,
        access_log=False,
        timeout_graceful_shutdown=GRACEFUL_SECONDS,
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
        factory=workers > 1,
        workers=workers,
    )


def _serve_workers(settings: Settings, banner: list[str] | None, secrets: dict[str, str]) -> int:
    """`MAITY_WORKERS` processes on one socket under uvicorn's supervisor, which starts a worker
    again when one dies and passes the stop signal on; each worker releases its long-polls on it,
    as one process does (`_Server`). The parent checks the database and the schema once, so a hub
    that cannot start says so once, not once per worker, and holds no connection itself. Each
    worker gets the `secrets` the parent took out of its environment (`_WorkerProcess`)."""
    try:
        check_web_dir(settings)
        engine = serving_engine(serving.per_worker(settings))
        try:
            check_startup(engine, settings)
            require_unprivileged_role(engine, settings)
            warn_on_connection_budget(engine, settings)
            start_once(engine, settings)
        finally:
            engine.dispose()
    except SchemaNotCurrentError as error:
        return _fail(str(error), EXIT_FAILURE)
    except ConfigError as error:
        return _fail(str(error), EXIT_CONFIG)
    except (SQLAlchemyError, ImportError) as error:
        return _database_error(settings, error)
    config = _config(settings, "maity_hub.serving:app", settings.workers)
    socket = config.bind_socket()
    # Printed once, by the parent: each worker would print it again.
    for line in [*(banner or []), _where(settings), f"maity-hub: {settings.workers} workers"]:
        print(line, flush=True)
    supervisor = _supervise(config, [socket], secrets)
    # uvicorn stops every worker when one fails before it serves; the hub then fails too.
    failed = any(p.process.exitcode == STARTUP_FAILURE for p in supervisor.processes)
    return EXIT_FAILURE if failed else 0


def _supervise(
    config: uvicorn.Config, sockets: list[Any], secrets: dict[str, str]
) -> multiprocess.Multiprocess:
    """Run uvicorn's supervisor until the stop signal. Every worker uvicorn starts, at the start,
    again after one died, on SIGHUP or SIGTTIN, is a `_WorkerProcess` that hands it `secrets`.
    uvicorn builds them by the module's name `Process`, which is bound for this run only."""
    uvicorns = multiprocess.Process
    multiprocess.Process = functools.partial(  # type: ignore[misc,assignment]
        _WorkerProcess, secrets=secrets
    )
    try:
        supervisor = multiprocess.Multiprocess(config, sockets=sockets)
        supervisor.run()
    finally:
        multiprocess.Process = uvicorns  # type: ignore[misc]
    return supervisor


def _where(settings: Settings) -> str:
    """The line printed once the hub listens, last, so it is what the eye lands on."""
    if settings.web_dir is not None and settings.web_dir.is_dir():
        return f"maity-hub: dashboard at {settings.public_url}/"
    return f"maity-hub: API only at {settings.public_url}/api/v1, no dashboard"


# A request still running this long after the stop signal is cut off; the long-polls
# answer at once (`longpoll.begin_shutdown`), so this only bounds a slow request.
GRACEFUL_SECONDS = 10

# How long an idle connection stays open. uvicorn's own 5 s closes it before a proxy's
# pool (Traefik keeps idle backend connections 90 s) has dropped it; the next request on
# it then fails with a 502. Longer than any proxy keeps one.
KEEP_ALIVE_SECONDS = 120


class _Server(uvicorn.Server):
    """On the stop signal, first release every open long-poll, then shut down as
    uvicorn does: a restart takes a second, not the length of the longest wait.

    The signal handler takes no lock: it may have interrupted code that holds the
    long-poll registry's lock. It only hands the release to the event loop, which runs
    it between two callbacks."""

    _loop: asyncio.AbstractEventLoop | None = None

    def __init__(self, config: uvicorn.Config, banner: list[str] | None = None) -> None:
        super().__init__(config)
        self.banner = banner or []

    async def startup(self, sockets: Any = None) -> None:
        self._loop = asyncio.get_running_loop()
        await super().startup(sockets=sockets)
        if self.started:  # after uvicorn's own lines; nothing when the bind failed
            for line in self.banner:
                print(line, flush=True)

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(longpoll.begin_shutdown)
        super().handle_exit(sig, frame)


class _WorkerProcess(multiprocess.Process):
    """One of the `MAITY_WORKERS` processes: uvicorn's worker, serving with `_Server`, so that
    the stop signal releases its long-polls first, as a hub of one process does.

    It hands the secret settings to the worker, but not with itself: the object is the spawned
    process's target, which the worker reads before any of its own code runs, while an `exec`
    has made it dumpable again (`__getstate__` leaves them out). Each worker has a channel of its
    own instead, a pipe only it inherits: the worker first tries to make itself not dumpable,
    then says so on the channel (`READY`), and only then does the supervisor write the secrets
    on it (`_hand`). A worker that does not say so in `ready_seconds` gets nothing and is killed;
    uvicorn starts another. The worker hands them to `serving.app` before uvicorn loads it
    (hub/context/images.md, "The hub's process is not dumpable")."""

    READY = b"r"
    ready_seconds: float = 60.0

    def __init__(
        self, config: uvicorn.Config, sockets: list[Any], secrets: dict[str, str] | None = None
    ) -> None:
        self._secrets = dict(secrets or {})
        # The supervisor's end and the worker's; the worker's travels with the target.
        self._handing, self._channel = multiprocessing.Pipe()
        super().__init__(config, sockets)

    def __getstate__(self) -> dict[str, Any]:
        """What `spawn` writes for the worker: no secret, not the supervisor's end."""
        state = self.__dict__.copy()
        state.pop("_secrets", None)
        state.pop("_handing", None)
        return state

    def start(self) -> None:
        super().start()
        self._channel.close()  # the worker holds its own copy now
        threading.Thread(target=self._hand, name=f"hand-{self.pid}", daemon=True).start()

    def _hand(self) -> None:
        """In the supervisor: the secrets, once the worker said it tried to make itself not
        dumpable; nothing, and the worker killed, when it does not say so in time."""
        secrets, self._secrets = self._secrets, {}
        try:
            if self._handing.poll(self.ready_seconds) and self._handing.recv_bytes(8) == self.READY:
                self._handing.send_bytes(json.dumps(secrets).encode())
                return
            logging.getLogger(__name__).error(
                "worker [%s] did not report ready in %ss; killed, it got no settings",
                self.pid,
                self.ready_seconds,
            )
            self.process.kill()
        except (OSError, EOFError):  # it ended before; uvicorn starts another
            pass
        finally:
            self._handing.close()

    def _receive(self) -> dict[str, str]:
        """In the worker, once it tried to make itself not dumpable: the secrets, from the
        supervisor. A worker that gets none exits with uvicorn's start failure."""
        try:
            self._channel.send_bytes(self.READY)
            secrets: dict[str, str] = json.loads(self._channel.recv_bytes())
        except (OSError, EOFError, ValueError):
            logging.getLogger(__name__).error("the supervisor handed this worker no settings")
            raise SystemExit(STARTUP_FAILURE) from None
        finally:
            self._channel.close()
        return secrets

    def target(self, sockets: list[Any] | None = None) -> None:  # pragma: no cover  in the child
        # First: an `exec` made the worker dumpable again. A refusal is logged and it serves on,
        # as the supervisor does (`process_guard.undumpable`).
        process_guard.undumpable()
        serving.hand_over(self._receive())
        super().target(sockets)

    @property
    def server(self) -> uvicorn.Server:
        if self._server is None:
            self._server = _Server(config=self.config)
        return self._server


if __name__ == "__main__":
    sys.exit(main())
