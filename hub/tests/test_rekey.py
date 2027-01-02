"""Rotating the instance key (hub/context/secrets.md): `maity-hub rekey` for every kind (a
rotation, a mixed table, a rerun, a dry run, a wrong old key), and the hub while
MAITY_SECRET_KEY_OLD is set, which reads what either key sealed or keyed."""

from __future__ import annotations

import base64
import gc
import hashlib
import hmac
import weakref
from dataclasses import dataclass, replace
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import (
    clock,
    decision_model_store,
    forge_credentials,
    forge_project_tokens,
    forge_tokens,
    forge_webhook,
    ids,
    rekey,
    secretbox,
)
from maity_hub import instance_settings as store
from maity_hub import tables as t
from maity_hub.auth import known_sources, second_factor
from maity_hub.cli import main
from maity_hub.config import ConfigError, Settings
from maity_hub.db import make_engine
from maity_hub.mail import address as addresses
from maity_hub.mail import settings as mail_settings
from maity_hub.notifications import positions
from maity_hub.routes.registration import lock_address
from tests import concurrency, factory, flow
from tests.conftest import ClientFactory
from tests.test_runners import call, paired
from tests.test_sealed_verifiers import RUNNER_ROUTE, Holder, _me
from tests.test_two_factor import Clock, code_now, enrol, second_step, signed_in

OLD = bytes(range(32))
NEW = bytes(range(100, 132))
WRONG = bytes(32)
TOTP = b"totp-secret-twenty-b"
TOKEN = b"ghp_the-forge-token"
HOOK = b"the-webhook-secret"
PROJECT_TOKEN = b"glpat-the-project-token"
WRITE_TOKEN = b"github_pat_the-write-credential"
PASSWORD = b"the smtp password"
MODEL_KEY = b"sk-the-decision-model-key"
DECISION_ENDPOINT = b"https://models.example.org/v1"
SOURCE = "198.51.100.7"

# What rekey touches, for "nothing written": every table it reads or writes.
TOUCHED = (
    t.credential,
    t.runner_credential,
    t.second_factor,
    t.forge_token,
    t.forge_webhook,
    t.forge_project_token,
    t.forge_credential,
    t.decision_model,
    t.instance_secret,
    t.recovery_code,
    t.known_source,
    t.address_lock,
    t.registration_lock,
)


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """The instance before the rotation: everything sealed with OLD."""
    return replace(settings, secret_key=OLD, seal_verifiers=True)


@pytest.fixture
def moment() -> Clock:
    return Clock()


@dataclass
class Seeded:
    human_id: str
    project_id: str
    agent: Holder
    runner: Any
    address: str


def _fingerprint(key: bytes, source: str) -> str:
    derived = secretbox.derive(key, known_sources.PURPOSE)
    return hmac.new(derived, source.encode(), hashlib.sha256).hexdigest()


def _lock_digest(key: bytes, value: str) -> str:
    derived = secretbox.derive(key, addresses.LOCK_PURPOSE)
    return hmac.new(derived, addresses.normalized(value).encode(), hashlib.sha256).hexdigest()


def _seed(
    make_client: ClientFactory, engine: Engine, key: bytes = OLD, handle: str = "maintainer"
) -> Seeded:
    """One value of every kind under `key`: credentials sealed by the app, the rest written
    as the hub writes them; a recovery code and a known source from before the `key_id`
    column; the lock rows of a stored address and of one no table holds any more."""
    pod = lambda **o: make_client(**{"secret_key": key, "seal_verifiers": True, **o})  # noqa: E731
    owner = flow.human(pod, engine, handle)
    project_id = flow.project(owner)["id"]
    agent = flow.agent(pod, owner, f"{handle}/maity")
    runner = paired(pod, owner)
    now = clock.now()
    address = f"{handle}@example.org"
    with engine.begin() as conn:
        conn.execute(  # an address the database holds: its new-key lock row is kept
            insert(t.account_registration).values(
                human_id=owner.id,
                address=address,
                address_normalized=address,
                created_at=now,
                expires_at=now,
                status="active",
            )
        )
        conn.execute(
            insert(t.second_factor).values(
                human_id=owner.id,
                secret=secretbox.seal(key, second_factor.SECRET_FIELD, TOTP),
                pending_secret=secretbox.seal(key, second_factor.SECRET_FIELD, TOTP[::-1]),
                enrolled_at=now,
            )
        )
        conn.execute(
            insert(t.forge_token).values(
                human_id=owner.id,
                forge="github",
                login="ada",
                token_sealed=secretbox.seal(key, forge_tokens._field(owner.id), TOKEN),
                status="active",
                set_at=now,
                checked_at=now,
            )
        )
        conn.execute(
            insert(t.forge_webhook).values(
                project_id=project_id,
                secret_sealed=secretbox.seal(key, forge_webhook.field(project_id), HOOK),
                created_at=now,
            )
        )
        conn.execute(
            insert(t.forge_project_token).values(
                project_id=project_id,
                url="https://gitlab.example/acme/widget",
                token_sealed=secretbox.seal(
                    key, forge_project_tokens.field(project_id), PROJECT_TOKEN
                ),
                set_by=owner.id,
                set_at=now,
                generation="a" * 32,
                checked_at=now,
                scopes=["read_api"],
                last_result="ok",
            )
        )
        write_credential = ids.derived_id("forge_credential", handle.encode())
        conn.execute(
            insert(t.forge_credential).values(
                id=write_credential,
                human_id=owner.id,
                name="coder bot",
                forge="github",
                host="github.com",
                kind="token",
                token_type="github_fine_grained",
                login="coder-bot",
                status="active",
                token_sealed=secretbox.seal(
                    key, forge_credentials.field(write_credential), WRITE_TOKEN
                ),
                generation="b" * 32,
                checked_at=now,
                set_at=now,
                created_at=now,
            )
        )
        conn.execute(  # an owner's own endpoint with its key, both sealed, labelled with `key`
            insert(t.decision_model).values(
                human_id=owner.id,
                provider="custom",
                model="their-model",
                form="decisions",
                endpoint_sealed=secretbox.seal(
                    key,
                    decision_model_store.field(decision_model_store.ENDPOINT, owner.id),
                    DECISION_ENDPOINT,
                ),
                key_sealed=secretbox.seal(
                    key, decision_model_store.field(decision_model_store.KEY, owner.id), MODEL_KEY
                ),
                key_id=secretbox.key_id(key),
                daily_limit=500,
                set_at=now,
            )
        )
        store.put_sealed(
            conn,
            mail_settings.PASSWORD_SECRET,
            secretbox.seal(key, mail_settings.PASSWORD_SECRET, PASSWORD),
            None,
        )
        conn.execute(
            insert(t.recovery_code).values(human_id=owner.id, code_hash="a" * 64, key_id=None)
        )
        conn.execute(
            insert(t.known_source).values(
                human_id=owner.id, fingerprint=_fingerprint(key, SOURCE), last_at=now
            )
        )
        for table in (t.address_lock, t.registration_lock):
            conn.execute(insert(table).values(digest=_lock_digest(key, address)))
            conn.execute(insert(table).values(digest=_lock_digest(key, "gone@example.org")))
    return Seeded(
        owner.id,
        project_id,
        Holder(agent.credential_id, agent.credential),
        runner,
        address,
    )


def _snapshot(engine: Engine) -> dict[str, list[tuple[Any, ...]]]:
    with engine.connect() as conn:
        return {
            table.name: sorted(tuple(row) for row in conn.execute(select(table)))
            for table in TOUCHED
        }


def _opens_with(engine: Engine, key: bytes) -> dict[str, list[bool]]:
    """Per sealed kind: whether each value opens with `key` alone."""
    with engine.connect() as conn:
        return {
            kind.name: [state == rekey.NEW for _, _, state, _ in rekey._scan(conn, kind, key, None)]
            for kind in rekey.SEALED_KINDS
        }


def _plaintexts(engine: Engine, key: bytes) -> dict[str, list[bytes]]:
    """Per sealed kind: what the values `key` opens hold."""
    with engine.connect() as conn:
        return {
            kind.name: sorted(
                plain
                for _, _, state, plain in rekey._scan(conn, kind, key, None)
                if state == rekey.NEW
            )
            for kind in rekey.SEALED_KINDS
        }


# --- rekey ---------------------------------------------------------------------------------


def test_a_rotation_reseals_every_kind_and_deletes_what_it_cannot_rekey(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    before = _plaintexts(migrated, OLD)
    sources = len(_snapshot(migrated)["known_source"])  # the seed's, and its sign-in's own
    report = rekey.run(migrated, NEW, OLD)
    assert not report.refused
    assert {name: c.done for name, c in report.sealed.items()} == {
        "credential verifiers": 1,
        "runner credential verifiers": 1,
        "second-factor secrets": 1,
        "pending second-factor secrets": 1,
        "forge tokens": 1,
        "GitLab project tokens": 1,
        "forge write credentials": 1,
        "forge webhook secrets": 1,
        "decision model keys": 1,
        "decision model endpoints": 1,
        "stored SMTP password": 1,
    }
    assert report.left == 0
    # Every value now opens with the new key alone, to what it was.
    assert all(all(opened) for opened in _opens_with(migrated, NEW).values())
    assert _plaintexts(migrated, NEW) == before
    # The decision model's row names the key it is sealed with now (§11.9, "Kept as a secret").
    with migrated.connect() as conn:
        labels = conn.execute(select(t.decision_model.c.key_id)).scalars().all()
    assert labels == [secretbox.key_id(NEW)] != [secretbox.key_id(OLD)]
    # Locks: only the new key's rows of stored addresses may be left; the old ones and the
    # orphan went. Known sources not under the new key went.
    assert report.deleted["address locks"].done == 2
    assert report.deleted["registration locks"].done == 2
    assert sources >= 1 and report.deleted["known sources"].done == sources
    with migrated.connect() as conn:
        assert conn.execute(select(t.address_lock)).all() == []
        assert conn.execute(select(t.known_source)).all() == []
        # Recovery codes are never changed: counted.
        assert conn.execute(select(t.recovery_code.c.code_hash)).scalars().all() == ["a" * 64]
    assert report.recovery_humans == 1
    # The hub with the new key alone serves the resealed credentials.
    assert _me(make_client, seeded.agent, secret_key=NEW) == (200, 200)
    ok = call(make_client(secret_key=NEW), seeded.runner, "GET", RUNNER_ROUTE)
    assert ok.status_code == 200


def test_a_mixed_table_reseals_only_the_rows_under_the_old_key(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Rows written by a pod that has the new key already are skipped."""
    _seed(make_client, migrated, OLD)
    newer = _seed(make_client, migrated, NEW, "second")  # another human and project, under NEW
    before = _plaintexts(migrated, OLD)
    report = rekey.run(migrated, NEW, OLD)
    for name, line in report.sealed.items():
        if name == "stored SMTP password":  # one row only: the second seed replaced it
            assert (line.done, line.already) == (0, 1)
        else:
            assert (line.done, line.already) == (1, 1), name
    assert report.left == 0
    assert all(all(opened) for opened in _opens_with(migrated, NEW).values())
    after = _plaintexts(migrated, NEW)
    for name, plains in before.items():
        assert set(plains) <= set(after[name]), name
    # The stored address's new-key lock row of the second seed is kept.
    with migrated.connect() as conn:
        kept = set(conn.execute(select(t.address_lock.c.digest)).scalars())
    assert kept == {_lock_digest(NEW, newer.address)}


def test_a_second_run_reseals_nothing_and_deletes_nothing(
    make_client: ClientFactory, migrated: Engine
) -> None:
    _seed(make_client, migrated)
    rekey.run(migrated, NEW, OLD)
    before = _snapshot(migrated)
    again = rekey.run(migrated, NEW, OLD)
    assert all(c.done == 0 for c in again.sealed.values())
    assert all(c.done == 0 for c in again.deleted.values())
    assert again.left == 0
    assert _snapshot(migrated) == before


def test_a_dry_run_counts_and_writes_nothing(make_client: ClientFactory, migrated: Engine) -> None:
    _seed(make_client, migrated)
    before = _snapshot(migrated)
    sources = len(before["known_source"])
    report = rekey.run(migrated, NEW, OLD, dry_run=True)
    assert _snapshot(migrated) == before
    assert all((c.done, c.old) == (1, 1) for c in report.sealed.values())
    assert report.deleted["address locks"].done == 2
    assert report.deleted["known sources"].done == sources
    sealed = len(rekey.SEALED_KINDS)  # one value of each kind
    assert report.left == sealed + sources  # the sealed values and the fingerprints
    out = rekey.lines(report, dry_run=True)
    assert "credential verifiers: would reseal 1, already new 0" in out
    assert "GitLab project tokens: would reseal 1, already new 0" in out
    assert f"known sources: would delete {sources}, kept 0" in out
    assert out[-2:] == [f"left with old key {sealed + sources}", "dry run: nothing written"]


@pytest.mark.parametrize("old", [WRONG, None], ids=["wrong old key", "no old key"])
def test_a_value_no_key_opens_refuses_and_nothing_is_written(
    make_client: ClientFactory, migrated: Engine, old: bytes | None
) -> None:
    _seed(make_client, migrated)
    before = _snapshot(migrated)
    report = rekey.run(migrated, NEW, old)
    assert report.refused
    assert _snapshot(migrated) == before
    out = rekey.lines(report, dry_run=False)
    assert out[-1].startswith("refused: value(s) that open with neither key: credential ")
    assert "forge tokens 1" in out[-1] and "nothing written" in out[-1]


def test_one_altered_row_refuses_the_whole_run(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    with migrated.begin() as conn:
        conn.execute(
            update(t.forge_webhook)
            .where(t.forge_webhook.c.project_id == seeded.project_id)
            .values(secret_sealed=secretbox.seal(WRONG, "x", b"y"))
        )
    before = _snapshot(migrated)
    report = rekey.run(migrated, NEW, OLD)
    assert report.refused
    assert {n: c.neither for n, c in report.sealed.items() if c.neither} == {
        "forge webhook secrets": 1
    }
    assert _snapshot(migrated) == before


def test_a_present_but_malformed_smtp_password_row_refuses_with_nothing_written(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The setting reader takes a row that is not base64 as no password (A3135): the rotation
    must not, nor fall back to the environment; it is a row that opens with neither key."""
    _seed(make_client, migrated)
    with migrated.begin() as conn:
        conn.execute(
            update(t.instance_secret)
            .where(t.instance_secret.c.name == mail_settings.PASSWORD_SECRET)
            .values(sealed="not base64 at all!")
        )
    before = _snapshot(migrated)
    report = rekey.run(migrated, NEW, OLD)
    assert report.refused
    assert {n: c.neither for n, c in report.sealed.items() if c.neither} == {
        "stored SMTP password": 1
    }
    assert _snapshot(migrated) == before


def test_the_registration_budget_lock_is_kept_under_the_new_key_and_its_old_row_goes(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The hourly new-account budget locks a constant, no stored address (A3135)."""
    from maity_hub.registration_accounts import BUDGET_LOCK

    _seed(make_client, migrated)
    with migrated.begin() as conn:
        for key in (OLD, NEW):
            conn.execute(insert(t.registration_lock).values(digest=_lock_digest(key, BUDGET_LOCK)))
    rekey.run(migrated, NEW, OLD)
    with migrated.connect() as conn:
        kept = set(conn.execute(select(t.registration_lock.c.digest)).scalars())
    assert _lock_digest(NEW, BUDGET_LOCK) in kept
    assert _lock_digest(OLD, BUDGET_LOCK) not in kept


def test_a_run_without_the_old_key_after_the_rotation_clears_the_window_s_locks(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Lock rows taken under the old key during the window: the run after the old key is
    removed deletes them, needing nothing but the new key."""
    seeded = _seed(make_client, migrated)
    rekey.run(migrated, NEW, OLD)
    with migrated.begin() as conn:
        conn.execute(insert(t.address_lock).values(digest=_lock_digest(OLD, seeded.address)))
    report = rekey.run(migrated, NEW, None)
    assert not report.refused
    assert report.deleted["address locks"].done == 1
    assert rekey.lines(report, dry_run=False)[0] == (
        f"new key id {secretbox.key_id(NEW)}, old key id none (MAITY_SECRET_KEY_OLD is not set: "
        "nothing to reseal)"
    )


def test_the_output_names_keys_by_id_and_holds_no_secret(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    text = "\n".join(rekey.lines(rekey.run(migrated, NEW, OLD), dry_run=False))
    assert text.startswith(
        f"new key id {secretbox.key_id(NEW)}, old key id {secretbox.key_id(OLD)}\n"
    )
    for secret in (OLD, NEW, TOTP, TOKEN, HOOK, PASSWORD):
        assert secret.hex() not in text and base64.b64encode(secret).decode() not in text
        assert secret.decode("latin-1") not in text
    assert seeded.address not in text and "@" not in text
    assert "recovery codes on the old key: 1 human(s)" in text
    assert text.endswith("left with old key 0")


def test_keys_that_share_a_key_id_refuse_before_anything_is_read_or_written(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key id is a 48-bit label; two keys may share one. Rows told apart by it alone
    (fingerprints, recovery codes) would then pass as new: refuse (synthetic collision)."""
    _seed(make_client, migrated)
    before = _snapshot(migrated)
    monkeypatch.setattr(secretbox, "key_id", lambda key: "0123456789ab")
    report = rekey.run(migrated, NEW, OLD)
    assert report.refused and report.ids_collide
    assert _snapshot(migrated) == before
    assert rekey.lines(report, dry_run=False)[-1].startswith(
        "refused: the two keys have the same key id"
    )


def _factors(engine: Engine, keys: list[bytes]) -> list[str]:
    """One enrolled factor per key, each human's secret sealed with it; the human ids in key
    order, the order the pages walk."""
    ids = []
    for n, key in enumerate(keys):
        human_id = factory.human(engine, f"paged-{n}")
        with engine.begin() as conn:
            conn.execute(
                insert(t.second_factor).values(
                    human_id=human_id,
                    secret=secretbox.seal(key, second_factor.SECRET_FIELD, TOTP),
                    enrolled_at=clock.now(),
                )
            )
        ids.append(human_id)
    return sorted(ids)


class _Page(list):  # type: ignore[type-arg]
    """A judged page that a weak reference can follow."""


def _pages_in_hand(monkeypatch: pytest.MonkeyPatch) -> tuple[list[int], list[int]]:
    """For each page judged: its rows, and how many pages judged before it are still alive
    while it is decrypted. One page in hand means 0 every time."""
    sizes: list[int] = []
    alive: list[int] = []
    earlier: list[weakref.ref[_Page]] = []
    judge = rekey._judge

    def tracking(kind: Any, rows: Any, new: bytes, old: bytes | None) -> Any:
        rows = list(rows)
        sizes.append(len(rows))
        gc.collect()
        alive.append(sum(1 for ref in earlier if ref() is not None))
        page = _Page(judge(kind, rows, new, old))
        earlier.append(weakref.ref(page))
        return page

    monkeypatch.setattr(rekey, "_judge", tracking)
    return sizes, alive


def test_a_run_over_more_rows_than_a_page_reseals_them_all_one_page_at_a_time(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rekey, "PAGE", 2)
    _factors(migrated, [OLD] * 5)
    sizes, alive = _pages_in_hand(monkeypatch)
    report = rekey.run(migrated, NEW, OLD)
    assert not report.refused and report.left == 0
    assert report.sealed["second-factor secrets"].done == 5
    assert sizes and max(sizes) <= 2  # no page larger than PAGE
    # and no earlier page alive while the next is decrypted, in the check, the reseal and
    # the scan after: one page of plaintexts in hand, not two
    assert len(alive) >= 9 and max(alive) == 0
    assert all(_opens_with(migrated, NEW)["second-factor secrets"])
    before = _snapshot(migrated)
    again = rekey.run(migrated, NEW, OLD)
    assert again.sealed["second-factor secrets"].done == 0
    assert _snapshot(migrated) == before


def test_a_value_no_key_opens_on_a_later_page_refuses_with_nothing_written(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check before the first write still covers every page: a bad value on the last one
    stops the run before the first page is resealed."""
    monkeypatch.setattr(rekey, "PAGE", 2)
    ids = _factors(migrated, [OLD] * 5)
    with migrated.begin() as conn:  # the last human in key order: the third page
        conn.execute(
            t.second_factor.update()
            .where(t.second_factor.c.human_id == ids[-1])
            .values(secret=secretbox.seal(WRONG, second_factor.SECRET_FIELD, TOTP))
        )
    before = _snapshot(migrated)
    report = rekey.run(migrated, NEW, OLD)
    assert report.refused and report.sealed["second-factor secrets"].neither == 1
    assert _snapshot(migrated) == before


def test_a_value_changed_between_the_scan_and_the_reseal_is_left_as_it_is(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The reseal writes a row only while it still holds the value read: a value set
    meanwhile (here an SMTP password saved under the new key) is not overwritten."""
    _seed(make_client, migrated)
    kind = next(k for k in rekey.SEALED_KINDS if k.name == "stored SMTP password")
    with migrated.connect() as conn:
        rows = rekey._scan(conn, kind, NEW, OLD)
    replaced = secretbox.seal(NEW, mail_settings.PASSWORD_SECRET, b"set meanwhile")
    with migrated.begin() as conn:
        store.put_sealed(conn, mail_settings.PASSWORD_SECRET, replaced, None)
    assert rekey._reseal(migrated, kind, NEW, rows) == 0
    with migrated.connect() as conn:
        assert store.sealed(conn, mail_settings.PASSWORD_SECRET) == replaced


def test_a_value_under_neither_key_after_the_run_is_reported_and_never_all_clear() -> None:
    """A pod on a third key may write while the run reseals: the scan after the run counts
    it, the output says so before `left with old key`, and it is not in `left`."""
    report = rekey.Report(new_key_id=secretbox.key_id(NEW), old_key_id=secretbox.key_id(OLD))
    report.sealed = {"stored SMTP password": rekey.Count(done=1, neither=1)}
    report.deleted = {"known sources": rekey.Count()}
    assert (report.left, report.unopenable) == (0, 1)
    out = rekey.lines(report, dry_run=False)
    assert out[-2].startswith(
        "found after resealing, opening with neither key: stored SMTP password 1;"
    )
    assert out[-1] == "left with old key 0"


def test_a_value_written_under_a_third_key_during_the_run_stops_it_before_any_deletion(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(make_client, migrated)
    reseal = rekey._reseal

    def reseal_then_a_third_key_writes(engine: Engine, kind: Any, new: bytes, rows: Any) -> int:
        done = reseal(engine, kind, new, rows)
        if kind.name == "stored SMTP password":
            with engine.begin() as conn:
                stranger = secretbox.seal(WRONG, mail_settings.PASSWORD_SECRET, PASSWORD)
                store.put_sealed(conn, mail_settings.PASSWORD_SECRET, stranger, None)
        return done

    monkeypatch.setattr(rekey, "_reseal", reseal_then_a_third_key_writes)
    locks_before = _snapshot(migrated)["address_lock"]
    report = rekey.run(migrated, NEW, OLD)
    assert not report.refused and report.unopenable == 1 and report.left == 0
    assert report.deleted == {}
    assert _snapshot(migrated)["address_lock"] == locks_before
    assert "so nothing was deleted" in rekey.lines(report, dry_run=False)[-2]


def test_the_key_id_is_short_stable_and_no_part_of_the_key() -> None:
    assert secretbox.key_id(OLD) == secretbox.key_id(OLD)
    assert secretbox.key_id(OLD) != secretbox.key_id(NEW)
    assert len(secretbox.key_id(OLD)) == 12
    assert secretbox.key_id(OLD) not in OLD.hex()


def test_recovery_codes_made_under_the_new_key_are_not_counted(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    old, new = secretbox.key_id(OLD), secretbox.key_id(NEW)
    with migrated.begin() as conn:
        assert rekey._recovery_humans(conn, old) == 1  # from before key ids: the old key's
        second_factor._new_recovery_codes(conn, NEW, seeded.human_id)
        assert rekey._recovery_humans(conn, old) == 0
        assert rekey._recovery_dead(conn, new, old) == 0
        assert rekey._recovery_dead(conn, old, None) == 1  # under a key no longer held


# --- the command -------------------------------------------------------------------------


def _b64(key: bytes) -> str:
    return base64.b64encode(key).decode()


def test_the_command_rotates_and_exits_0(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MAITY_SECRET_KEY", _b64(OLD))
    assert main(["migrate"]) == 0
    engine = make_engine("sqlite:///maity-hub.db")
    try:
        with engine.begin() as conn:
            store.put_sealed(
                conn,
                mail_settings.PASSWORD_SECRET,
                secretbox.seal(OLD, mail_settings.PASSWORD_SECRET, PASSWORD),
                None,
            )
        monkeypatch.setenv("MAITY_SECRET_KEY", _b64(NEW))
        monkeypatch.setenv("MAITY_SECRET_KEY_OLD", _b64(OLD))
        capsys.readouterr()
        assert main(["rekey", "--dry-run"]) == 0
        dry = capsys.readouterr().out.splitlines()
        assert "stored SMTP password: would reseal 1, already new 0" in dry
        assert dry[-2:] == ["left with old key 1", "dry run: nothing written"]
        assert main(["rekey"]) == 0
        out = capsys.readouterr().out.splitlines()
        assert "stored SMTP password: resealed 1, already new 0" in out
        assert out[-1] == "left with old key 0"
        assert main(["rekey"]) == 0
        assert "stored SMTP password: resealed 0, already new 1" in capsys.readouterr().out
    finally:
        engine.dispose()


def test_the_command_refuses_a_wrong_old_key_with_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MAITY_SECRET_KEY", _b64(OLD))
    assert main(["migrate"]) == 0
    engine = make_engine("sqlite:///maity-hub.db")
    try:
        with engine.begin() as conn:
            store.put_sealed(
                conn,
                mail_settings.PASSWORD_SECRET,
                secretbox.seal(OLD, mail_settings.PASSWORD_SECRET, PASSWORD),
                None,
            )
        monkeypatch.setenv("MAITY_SECRET_KEY", _b64(NEW))
        monkeypatch.setenv("MAITY_SECRET_KEY_OLD", _b64(WRONG))
        capsys.readouterr()
        assert main(["rekey"]) == 1
        assert "refused: value(s) that open with neither key: stored SMTP password 1" in (
            capsys.readouterr().out
        )
        with engine.connect() as conn:
            stored = store.sealed(conn, mail_settings.PASSWORD_SECRET)
        assert stored is not None
        assert secretbox.open_sealed(OLD, mail_settings.PASSWORD_SECRET, stored) == PASSWORD
    finally:
        engine.dispose()


def test_the_command_needs_the_new_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MAITY_SECRET_KEY", raising=False)
    monkeypatch.delenv("MAITY_SECRET_KEY_OLD", raising=False)
    assert main(["rekey"]) == 2
    assert "MAITY_SECRET_KEY is not set" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("found", "message"),
    [
        ("old", "1 value(s) left with the old key: written while this ran; run it again"),
        ("neither", "1 value(s) open with neither key after the run: not done"),
    ],
    ids=["left with the old key", "neither key after the run"],
)
def test_the_command_exits_1_unless_everything_is_under_the_new_key(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    found: str,
    message: str,
) -> None:
    monkeypatch.setenv("MAITY_SECRET_KEY", _b64(NEW))
    monkeypatch.setenv("MAITY_SECRET_KEY_OLD", _b64(OLD))
    assert main(["migrate"]) == 0

    def run(engine: Engine, new: bytes, old: bytes | None, *, dry_run: bool = False) -> Any:
        report = rekey.Report(new_key_id=secretbox.key_id(new), old_key_id="0123456789ab")
        report.sealed = {"stored SMTP password": rekey.Count(**{found: 1})}
        report.deleted = {"known sources": rekey.Count()}
        return report

    monkeypatch.setattr(rekey, "run", run)
    capsys.readouterr()
    assert main(["rekey"]) == 1
    assert message in capsys.readouterr().err


def test_every_command_reads_with_the_old_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not only an app: the parent of several workers checks the stored secrets before any
    app exists, and `owner`, `migrate` and `seal-verifiers` read or lock without one."""
    monkeypatch.setenv("MAITY_SECRET_KEY", _b64(NEW))
    monkeypatch.setenv("MAITY_SECRET_KEY_OLD", _b64(OLD))
    assert secretbox.previous() is None
    assert main(["migrate"]) == 0
    assert secretbox.previous() == OLD


@pytest.mark.parametrize(
    ("env", "message"),
    [
        (
            {"MAITY_SECRET_KEY_OLD": _b64(OLD)},
            "MAITY_SECRET_KEY_OLD needs MAITY_SECRET_KEY, the key to rotate to",
        ),
        (
            {"MAITY_SECRET_KEY": _b64(OLD), "MAITY_SECRET_KEY_OLD": _b64(OLD)},
            "MAITY_SECRET_KEY_OLD is the same key as MAITY_SECRET_KEY",
        ),
        (
            {"MAITY_SECRET_KEY": _b64(NEW), "MAITY_SECRET_KEY_OLD": "not base64!"},
            "MAITY_SECRET_KEY_OLD is not base64",
        ),
        (
            {"MAITY_SECRET_KEY": _b64(NEW), "MAITY_SECRET_KEY_OLD": _b64(b"short")},
            "MAITY_SECRET_KEY_OLD must be 32 bytes, base64",
        ),
    ],
    ids=["no new key", "the same key", "not base64", "too short"],
)
def test_a_bad_old_key_setting_stops_the_hub(env: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigError) as raised:
        Settings.from_env(env)
    assert str(raised.value) == message
    for value in env.values():
        assert value not in str(raised.value)


def test_keys_that_share_a_key_id_stop_the_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refused at start, not only by `rekey`: pods on such a pair would stamp one id under
    both keys, and no later run could tell those rows apart (synthetic collision)."""
    monkeypatch.setattr(secretbox, "key_id", lambda key: "0123456789ab")
    with pytest.raises(ConfigError) as raised:
        Settings.from_env({"MAITY_SECRET_KEY": _b64(NEW), "MAITY_SECRET_KEY_OLD": _b64(OLD)})
    assert str(raised.value) == (
        "MAITY_SECRET_KEY_OLD and MAITY_SECRET_KEY have the same key id: make another new key"
    )


# --- the hub during the rotation ---------------------------------------------------------


def test_open_either_opens_the_old_key_s_values_only_while_it_is_set() -> None:
    sealed = secretbox.seal(OLD, "f", b"value")
    with pytest.raises(secretbox.SealedError):
        secretbox.open_either(NEW, "f", sealed)
    secretbox.configure(OLD)
    assert secretbox.open_either(NEW, "f", sealed) == b"value"
    assert secretbox.open_either(NEW, "f", secretbox.seal(NEW, "f", b"new")) == b"new"
    with pytest.raises(secretbox.SealedError):
        secretbox.open_either(NEW, "other field", sealed)
    with pytest.raises(secretbox.SealedError):
        secretbox.open_either(NEW, "f", secretbox.seal(WRONG, "f", b"value"))


def test_credentials_sealed_with_the_old_key_verify_while_it_is_set(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    assert _me(make_client, seeded.agent, secret_key=NEW) == (401, 401)
    assert _me(make_client, seeded.agent, secret_key=NEW, secret_key_old=OLD) == (200, 200)
    window = make_client(secret_key=NEW, secret_key_old=OLD)
    assert call(window, seeded.runner, "GET", RUNNER_ROUTE).status_code == 200


def test_the_window_logs_both_key_ids_and_no_key(
    make_client: ClientFactory, caplog: pytest.LogCaptureFixture
) -> None:
    make_client(secret_key=NEW, secret_key_old=OLD)
    assert f"MAITY_SECRET_KEY_OLD (key id {secretbox.key_id(OLD)})" in caplog.text
    assert f"MAITY_SECRET_KEY (key id {secretbox.key_id(NEW)})" in caplog.text
    assert _b64(OLD) not in caplog.text and _b64(NEW) not in caplog.text


def test_a_second_factor_from_before_works_in_the_window_and_its_codes_until_the_old_key_goes(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    human = signed_in(make_client, migrated, secret_key=OLD)
    secret, codes = enrol(human, moment)
    window = make_client(secret_key=NEW, secret_key_old=OLD)
    csrf = second_step(window)
    moment.move(seconds=30)
    done = window.post(
        "/api/v1/auth/second-factor/verify",
        json={"code": code_now(secret, moment.at)},
        headers={"X-CSRF-Token": csrf},
    )
    assert done.status_code == 200, done.text
    by_code = make_client(secret_key=NEW, secret_key_old=OLD)
    csrf = second_step(by_code)
    used = by_code.post(
        "/api/v1/auth/second-factor/verify",
        json={"recovery_code": codes[0]},
        headers={"X-CSRF-Token": csrf},
    )
    assert used.status_code == 200, used.text
    # The rotation is done and the old key removed: an old code answers as any wrong code.
    assert not rekey.run(migrated, NEW, OLD).refused
    after = make_client(secret_key=NEW)
    csrf = second_step(after)
    old_code = after.post(
        "/api/v1/auth/second-factor/verify",
        json={"recovery_code": codes[1]},
        headers={"X-CSRF-Token": csrf},
    )
    assert old_code.json()["error"]["code"] == "code_invalid"
    moment.move(seconds=30)
    totp_after = after.post(
        "/api/v1/auth/second-factor/verify",
        json={"code": code_now(secret, moment.at)},
        headers={"X-CSRF-Token": csrf},
    )
    assert totp_after.status_code == 200, totp_after.text  # the secret was resealed


def test_new_recovery_codes_carry_the_key_they_are_under(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    human = signed_in(make_client, migrated, secret_key=NEW, secret_key_old=OLD)
    enrol(human, moment)
    with migrated.connect() as conn:
        ids = set(conn.execute(select(t.recovery_code.c.key_id)).scalars())
    assert ids == {secretbox.key_id(NEW)}


def test_a_known_source_stays_known_in_the_window_and_is_rewritten_under_the_new_key(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    known_sources.configure(NEW)
    secretbox.configure(OLD)
    with migrated.begin() as conn:
        assert known_sources.known(conn, seeded.human_id, SOURCE)
        known_sources.remember(conn, seeded.human_id, SOURCE)
    prints = (_fingerprint(OLD, SOURCE), _fingerprint(NEW, SOURCE))
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.known_source.c.fingerprint, t.known_source.c.key_id).where(
                t.known_source.c.human_id == seeded.human_id,
                t.known_source.c.fingerprint.in_(prints),
            )
        ).all()
    assert [tuple(r) for r in rows] == [(_fingerprint(NEW, SOURCE), secretbox.key_id(NEW))]
    # Kept by the rotation, and still known with the new key alone.
    assert rekey.run(migrated, NEW, OLD).deleted["known sources"].already == 1
    secretbox.configure(None)
    with migrated.connect() as conn:
        assert known_sources.known(conn, seeded.human_id, SOURCE)


def test_a_known_source_from_before_is_not_known_once_the_old_key_is_gone(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    known_sources.configure(NEW)
    with migrated.connect() as conn:
        assert not known_sources.known(conn, seeded.human_id, SOURCE)


def test_webhook_secrets_and_the_smtp_password_open_with_either_key(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    with migrated.connect() as conn:
        sealed_hook = conn.execute(select(t.forge_webhook.c.secret_sealed)).scalar_one()
        sealed_password = store.sealed(conn, mail_settings.PASSWORD_SECRET)
    assert not forge_webhook._opens(NEW, seeded.project_id, sealed_hook)
    assert mail_settings._unseal(NEW, sealed_password) is None
    assert forge_webhook.check_secrets(migrated, NEW) == 1
    secretbox.configure(OLD)
    assert forge_webhook._opens(NEW, seeded.project_id, sealed_hook)
    assert mail_settings._unseal(NEW, sealed_password) == PASSWORD.decode()
    assert forge_webhook.check_secrets(migrated, NEW) == 0


def test_a_confirmation_in_the_window_seals_the_secret_with_the_new_key(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """An enrolment an old pod started has its pending secret under the old key; the
    confirmation writes the secret under the new key, not a copy of that ciphertext."""
    human = signed_in(make_client, migrated, secret_key=NEW, secret_key_old=OLD)
    started = human.post("/auth/second-factor/totp")
    assert started.status_code == 200, started.text
    text = started.json()["secret"]
    secret = base64.b32decode(text + "=" * (-len(text) % 8))
    with migrated.begin() as conn:  # as an old pod stores it
        conn.execute(
            update(t.second_factor)
            .where(t.second_factor.c.human_id == human.id)
            .values(pending_secret=secretbox.seal(OLD, second_factor.SECRET_FIELD, secret))
        )
    code = code_now(secret, moment.at)
    confirmed = human.post("/auth/second-factor/totp/confirm", {"code": code})
    assert confirmed.status_code == 200, confirmed.text
    with migrated.connect() as conn:
        stored = conn.execute(
            select(t.second_factor.c.secret).where(t.second_factor.c.human_id == human.id)
        ).scalar_one()
    assert secretbox.open_sealed(NEW, second_factor.SECRET_FIELD, stored) == secret


def test_a_forge_token_from_before_reads_in_the_window_only(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_hub import forge, forge_access

    seeded = _seed(make_client, migrated)
    owner = t.forge_token.c.human_id == seeded.human_id
    with migrated.connect() as conn:
        sealed = conn.execute(select(t.forge_token.c.token_sealed).where(owner)).scalar_one()
    facts = forge_access._Facts(
        repository_url="https://github.com/acme/widget",
        owner_id=seeded.human_id,
        confirmed=True,
        links=(),
        token=("active", clock.now(), sealed),
        namespace="acme",
    )
    monkeypatch.setattr(forge.Forge, "_send", lambda self, path, *a, **k: {"id": 1})
    access = forge_access.ForgeAccess(migrated, None, NEW)
    assert access._by_token(facts, "acme/widget") == (None, None)
    secretbox.configure(OLD)
    assert access._by_token(facts, "acme/widget") == (TOKEN.decode(), None)


def test_a_gitlab_project_token_from_before_counts_as_none_unless_a_key_opens_it(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """A stored GitLab token the instance key cannot open counts as none (§17.4.1): not
    configured, and no grant; while the old key is set it opens, and after `rekey` the new key
    alone does."""
    seeded = _seed(make_client, migrated)
    with migrated.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == seeded.project_id)
            .values(
                repository_url="https://gitlab.example/acme/widget",
                repository_owner_confirmed=True,
                repository_confirmed_by=seeded.human_id,
            )
        )
    with migrated.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == seeded.project_id)).one()
        assert forge_project_tokens.view(conn, project.id, NEW)["configured"] is False
        with pytest.raises(forge_project_tokens.NoGrant) as refused:
            forge_project_tokens.grant(conn, NEW, project)
        assert refused.value.reason == "no_grant"
        secretbox.configure(OLD)
        assert forge_project_tokens.view(conn, project.id, NEW)["configured"] is True
        assert forge_project_tokens.grant(conn, NEW, project).token == PROJECT_TOKEN.decode()
    assert not rekey.run(migrated, NEW, OLD).refused
    secretbox.configure(None)
    with migrated.connect() as conn:
        assert forge_project_tokens.grant(conn, NEW, project).token == PROJECT_TOKEN.decode()


def test_a_notification_position_from_before_opens_in_the_window_only(migrated: Engine) -> None:
    from tests import factory

    human_id = factory.human(migrated)
    position = positions.Position(projects={}, account=3)
    with migrated.begin() as conn:
        token = positions.issue(conn, OLD, human_id, position)
    with migrated.begin() as conn:
        assert positions.read(conn, NEW, human_id, token) is None
        secretbox.configure(OLD)
        found = positions.read(conn, NEW, human_id, token)
    assert found is not None and found.account == 3


# --- the locks during the rotation -------------------------------------------------------


def test_a_lock_in_the_window_takes_both_rows_in_one_order_whichever_key_is_old(
    migrated: Engine,
) -> None:
    pair = sorted((_lock_digest(OLD, "ada@example.org"), _lock_digest(NEW, "ada@example.org")))
    secretbox.configure(OLD)
    with migrated.connect() as conn:
        assert addresses.lock_keys(conn, NEW, "Ada@Example.org") == pair
    # An aborted rotation swaps the roles: the pods of its rollout take the pair in the same
    # order as those still on the forward settings, so the two cannot deadlock.
    secretbox.configure(NEW)
    with migrated.connect() as conn:
        assert addresses.lock_keys(conn, OLD, "Ada@Example.org") == pair
    secretbox.configure(OLD)
    with migrated.connect() as conn:
        # A pod with the old key alone takes its one row; so does one outside a rotation.
        assert addresses.lock_keys(conn, OLD, "ada@example.org") == [
            _lock_digest(OLD, "ada@example.org")
        ]
    secretbox.configure(None)
    with migrated.connect() as conn:
        assert addresses.lock_keys(conn, NEW, "ada@example.org") == [
            _lock_digest(NEW, "ada@example.org")
        ]


def test_forgetting_an_address_in_the_window_removes_both_rows(migrated: Engine) -> None:
    secretbox.configure(OLD)
    with migrated.begin() as conn:
        addresses.lock(conn, NEW, "ada@example.org")
    with migrated.begin() as conn:
        assert len(conn.execute(select(t.address_lock)).all()) == 2
        addresses.forget_locks(conn, NEW, {"ada@example.org"})
        assert conn.execute(select(t.address_lock)).all() == []


def test_the_cleanup_waits_for_a_held_lock_and_the_next_lock_makes_its_row_again(
    migrated: Engine,
) -> None:
    """`rekey` deletes an old-key lock row a pod holds right now: the delete waits for that
    transaction, and the next lock of the address makes its row again.

    The row exists before the pod locks it, as one from an earlier registration does: a row
    the pod has only just inserted is not committed, so rekey's read does not see it and
    leaves it to the run after the old key is removed (hub/context/secrets.md)."""
    secretbox.configure(OLD)
    with migrated.begin() as conn:
        lock_address(conn, OLD, "ada@example.org")  # the row from an earlier registration
    with concurrency.race(migrated) as race:
        lock_address(race.first, OLD, "ada@example.org")  # an old pod, mid-registration
        cleanup = race.run(race.second, lambda: rekey._locks(migrated, NEW, OLD, False))
        assert concurrency.waiting(cleanup)
        race.first.commit()
        counted = concurrency.finished(cleanup)
        race.second.commit()
    assert counted["registration locks"].done == 1
    with migrated.begin() as conn:
        lock_address(conn, NEW, "ada@example.org")
        rows = set(conn.execute(select(t.registration_lock.c.digest)).scalars())
    assert rows == {_lock_digest(OLD, "ada@example.org"), _lock_digest(NEW, "ada@example.org")}


@pytest.mark.parametrize("first", ["old pod", "new pod"])
def test_pods_on_different_key_sets_serialise_on_one_pending_registration(
    migrated: Engine, first: str
) -> None:
    """During the rollout a pod with the old key alone and one with both keys change the
    same address's pending registrations: whichever locks first, the other waits."""
    secretbox.configure(OLD)  # the new pod's view; the old pod passes OLD as its only key
    keys = {"old pod": OLD, "new pod": NEW}
    second = "new pod" if first == "old pod" else "old pod"
    with concurrency.race(migrated) as race:
        lock_address(race.first, keys[first], "ada@example.org")
        step = race.run(
            race.second, lambda: lock_address(race.second, keys[second], "ada@example.org")
        )
        assert concurrency.waiting(step)
        race.first.commit()
        concurrency.finished(step)
        race.second.commit()
