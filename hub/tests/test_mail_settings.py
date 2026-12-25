"""The instance's mail settings and the test send (docs/api.md §16.2, §16.3)."""

from __future__ import annotations

import base64
import dataclasses
import json
import socket
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from email import message_from_bytes
from email.policy import default
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, secretbox
from maity_hub import instance_settings as store
from maity_hub import tables as t
from maity_hub.config import ConfigError, Settings
from maity_hub.mail import address, environment, headers, kinds, outbox, settings, smtp
from maity_hub.mail.environment import Sender
from maity_hub.notifications.address import claim_verified, row_of
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.smtpfake import FakeSmtp, Script, certificate
from tests.statements import count_statements
from tests.test_mentions import agent_named

KEY = base64.b64encode(b"k" * 32).decode()
OTHER_KEY = base64.b64encode(b"o" * 32).decode()
SIGNING = base64.b64encode(b"s" * 32).decode()
PASSWORD = "smtp secret 9Xq!"
PATH = "/admin/settings/mail"


def env_of(**values: str) -> Settings:
    return Settings.from_env({"MAITY_DATABASE_URL": "sqlite://", **values})


def admin(make_client: ClientFactory, engine: Engine, hub: Settings) -> flow.Human:
    """The instance admin (the first human, made on first use), signed in to a hub with
    these mail settings."""
    with engine.begin() as conn:
        found = conn.execute(select(t.human.c.id).where(t.human.c.handle == "maintainer"))
        human_id = found.scalar() or None
    if human_id is None:
        human_id = factory.human(engine, "maintainer")
    client = make_client(mail=hub.mail, secret_key=hub.secret_key)
    response = factory.login_handle(client, "maintainer")
    assert response.status_code == 200, response.text
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return flow.Human(client, csrf, human_id)


@pytest.fixture
def smtp_server() -> Iterator[list[FakeSmtp]]:
    started: list[FakeSmtp] = []
    yield started
    for server in started:
        server.close()


def serve(started: list[FakeSmtp], script: Script) -> FakeSmtp:
    server = FakeSmtp(script)
    started.append(server)
    return server


def local_env(port: int, **more: str) -> Settings:
    return env_of(
        MAITY_SMTP_HOST="127.0.0.1",
        MAITY_SMTP_PORT=str(port),
        MAITY_SMTP_FROM="Maity <maity@example.org>",
        MAITY_MAIL_SIGNING_KEY=SIGNING,
        **{"MAITY_SMTP_TLS": "none", **more},
    )


# --- the environment ----------------------------------------------------------------


def test_the_environment_sets_every_value(tmp_path: Path) -> None:
    secret_file = tmp_path / "pw"
    secret_file.write_text(PASSWORD + "\n")
    hub = env_of(
        MAITY_SMTP_HOST="smtp.example.org",
        MAITY_SMTP_PORT="2525",
        MAITY_SMTP_TLS="implicit",
        MAITY_SMTP_USERNAME="maity@example.org",
        MAITY_SMTP_PASSWORD_FILE=str(secret_file),
        MAITY_SMTP_FROM="Maity Hub <maity@example.org>",
        MAITY_SMTP_REPLY_TO="ops@example.org",
        MAITY_MAIL_MAX_PER_HOUR="10",
        MAITY_MAIL_SECURITY_MAX_PER_HOUR="20",
        MAITY_MAIL_SIGN_IN_MAX_PER_HOUR="30",
        MAITY_MAIL_SECOND_FACTOR_MAX_PER_HOUR="40",
        MAITY_SECRET_KEY=KEY,
        MAITY_MAIL_SIGNING_KEY=SIGNING,
        KUBERNETES_SERVICE_HOST="10.0.0.1",
    )
    mail = hub.mail
    assert (mail.host, mail.port, mail.tls, mail.password) == (
        "smtp.example.org",
        2525,
        "implicit",
        PASSWORD,
    )
    assert mail.sender == Sender("maity@example.org", "Maity Hub")
    assert (mail.max_per_hour, mail.security_max_per_hour, mail.sign_in_max_per_hour) == (
        10,
        20,
        30,
    )
    assert mail.second_factor_max_per_hour == 40
    assert mail.in_kubernetes and hub.secret_key == b"k" * 32
    assert PASSWORD not in repr(hub) and KEY not in repr(hub) and "kkkk" not in repr(hub)


@pytest.mark.parametrize(
    "values",
    [
        {"MAITY_SMTP_TLS": "none", "MAITY_SMTP_HOST": "smtp.example.org"},
        {"MAITY_SMTP_TLS": "ssl"},
        {"MAITY_SMTP_HOST": "smtp.example.org:25"},
        {"MAITY_SMTP_PORT": "0"},
        {"MAITY_SMTP_PORT": "x"},
        {"MAITY_SMTP_FROM": "a@b.co, c@d.co"},
        {"MAITY_SMTP_FROM": "Maity <maity@localhost>"},
        {"MAITY_SMTP_REPLY_TO": "<ops@example.org>"},
        {"MAITY_SECRET_KEY": base64.b64encode(b"short").decode()},
        {"MAITY_SECRET_KEY": "not base64!"},
        {"MAITY_MAIL_SIGNING_KEY": base64.b64encode(b"s" * 31).decode()},
        {"MAITY_SMTP_PASSWORD": "a", "MAITY_SMTP_PASSWORD_FILE": "/nonexistent"},
        {"MAITY_SMTP_PASSWORD_FILE": "/nonexistent/password"},
        {"MAITY_SMTP_PASSWORD": "line\nbreak"},
        {"MAITY_SMTP_ALLOW_PLAINTEXT": "maybe"},
        {"MAITY_SMTP_CA_FILE": "/nonexistent/ca.pem"},
        {"MAITY_MAIL_MAX_PER_HOUR": "-1"},
        {"MAITY_MAIL_SECOND_FACTOR_MAX_PER_HOUR": "0"},
        {"MAITY_SMTP_PASSWORD": "pässword"},
        {"MAITY_SMTP_USERNAME": "mäity"},
    ],
)
def test_an_unusable_value_in_the_environment_stops_the_hub(values: dict[str, str]) -> None:
    with pytest.raises(ConfigError) as raised:
        env_of(**values)
    assert "line\nbreak" not in str(raised.value) and "pässword" not in str(raised.value)


def test_tls_none_is_allowed_for_a_loopback_host() -> None:
    for host in ("localhost", "LOCALHOST.", "127.0.0.1", "::1"):
        assert env_of(MAITY_SMTP_TLS="none", MAITY_SMTP_HOST=host).mail.tls == "none"


def test_the_environment_and_the_patch_share_one_set_of_checks() -> None:
    # The environment, the admin's PATCH and the settings in effect ask the same three.
    assert environment.tls_refused("none", "smtp.example.org")
    assert not environment.tls_refused("none", "127.0.0.1")
    assert not environment.tls_refused("none", None)
    assert not environment.tls_refused("starttls", "smtp.example.org")
    assert environment.ascii_secret("maity", 5)
    for value in ("mäity", "maitys", "", "li\nne", None, 42):  # "maitys": over the maximum
        assert not environment.ascii_secret(value, 5)
    assert environment.sender_ok("maity@example.org", None)
    assert environment.sender_ok("maity@example.org", "Maity")
    assert not environment.sender_ok("maity@example.org", " Maity")
    assert not environment.sender_ok("maity@localhost", None)
    assert not environment.sender_ok(None, "Maity")


# The eight mail budgets as each place names them, in the canonical order: the kind in the
# outbox, the field of the API and of `MailEnvironment`, the environment's name, the default.
BUDGET_KINDS = (
    ("notification", "max_per_hour", "MAITY_MAIL_MAX_PER_HOUR", 500),
    ("security", "security_max_per_hour", "MAITY_MAIL_SECURITY_MAX_PER_HOUR", 100),
    ("verification", "verification_max_per_hour", "MAITY_MAIL_VERIFICATION_MAX_PER_HOUR", 60),
    ("invitation", "invitation_max_per_hour", "MAITY_MAIL_INVITATION_MAX_PER_HOUR", 60),
    ("sign_in", "sign_in_max_per_hour", "MAITY_MAIL_SIGN_IN_MAX_PER_HOUR", 60),
    ("second_factor", "second_factor_max_per_hour", "MAITY_MAIL_SECOND_FACTOR_MAX_PER_HOUR", 60),
    (
        "password_reset",
        "password_reset_max_per_hour",
        "MAITY_MAIL_PASSWORD_RESET_MAX_PER_HOUR",
        30,
    ),
    ("registration", "registration_max_per_hour", "MAITY_MAIL_REGISTRATION_MAX_PER_HOUR", 30),
)


def test_each_budget_kind_has_its_field_its_environment_name_and_its_default() -> None:
    assert type(outbox.BUDGETS) is dict and type(outbox.DROPPED_OVER_BUDGET) is tuple
    assert {kind: field for kind, field, _, _ in BUDGET_KINDS} == outbox.BUDGETS
    assert list(outbox.BUDGETS) == [kind for kind, _, _, _ in BUDGET_KINDS]
    dropped = ("sign_in", "second_factor", "password_reset", "registration")
    assert dropped == outbox.DROPPED_OVER_BUDGET
    fields = [field for _, field, _, _ in BUDGET_KINDS]
    assert list(settings.VALUE_FIELDS[6:14]) == fields
    assert [name for name in settings.DEFAULTS if name.endswith("max_per_hour")] == fields
    for _, field, name, budget in BUDGET_KINDS:
        assert settings.DEFAULTS[field] == budget, field
        stored = store.SETTINGS[f"mail.{field}"]
        assert stored.default == budget, field
        assert (stored.check(0), stored.check(1), stored.check(environment.MAX_PER_HOUR)) == (
            None,
            1,
            environment.MAX_PER_HOUR,
        )
        assert stored.check(environment.MAX_PER_HOUR + 1) is None
        mail = env_of(**{name: "7"}).mail
        assert getattr(mail, field) == 7, name
        others = [other for _, other, _, _ in BUDGET_KINDS if other != field]
        assert all(getattr(mail, other) is None for other in others), name


def test_the_environments_budget_fields_are_the_kinds() -> None:
    """`MailEnvironment` writes its budget fields out for the type checker: the fields of
    `mail.kinds`, in its order, one after the other, each an optional whole number."""
    found = {f.name: f.type for f in dataclasses.fields(environment.MailEnvironment)}
    names = list(found)
    table = kinds.KINDS
    start = names.index(table[0].field)
    assert names[start : start + len(table)] == [k.field for k in table]
    assert all(found[k.field] == "int | None" for k in table)
    assert [(k.kind, k.field, k.env, k.default) for k in table] == list(BUDGET_KINDS)


def test_the_budgets_in_the_environment_are_checked_in_the_canonical_order() -> None:
    """With several budgets unusable at once, the first in the canonical order is the one
    named: the order `environment.parse` reads them in."""
    bad = {name: "0" for _, _, name, _ in BUDGET_KINDS}
    for _, _, name, _ in BUDGET_KINDS:
        with pytest.raises(environment.MailConfigError) as raised:
            environment.parse(bad)
        assert str(raised.value) == f"{name} must be a whole number from 1 to 1000000"
        del bad[name]
    assert environment.parse(bad) == environment.MailEnvironment()


# --- reading and changing the settings ----------------------------------------------


def test_the_defaults_and_who_may_read_them(make_client: ClientFactory, migrated: Engine) -> None:
    owner = admin(make_client, migrated, env_of())
    flow.project(owner)
    got = owner.get(PATH).json()
    assert (got["enabled"], got["complete"], got["missing"]) == (
        True,
        False,
        ["host", "from", "signing_key"],
    )
    assert got["port"] == {"value": 587, "source": "default"}
    assert got["tls"] == {"value": "starttls", "source": "default"}
    assert got["password"] == {"set": False, "source": None}
    assert got["signing_key"] == {"set": False} and got["secret_key"] == {"set": False}
    assert got["max_per_hour"] == {"value": 500, "source": "default"}
    assert got["security_max_per_hour"]["value"] == 100
    assert got["sign_in_max_per_hour"]["value"] == 60
    assert got["second_factor_max_per_hour"] == {"value": 60, "source": "default"}
    assert got["second_factor_sent_last_hour"] == got["second_factor_dropped_last_hour"] == 0
    assert got["warnings"] == [] and got["last_test"] is None
    assert got["sent_last_hour"] == got["failed_last_hour"] == got["security_queued"] == 0

    other = flow.human(make_client, migrated, "someone")
    for call in (other.get(PATH), other.patch(PATH, {"enabled": False})):
        assert (call.status_code, call.json()["error"]["details"]) == (
            403,
            {"scope": "instance:admin"},
        )
    agent = agent_named(make_client, owner, "agent-a")
    assert agent.get(PATH).status_code == 403
    assert agent.patch(PATH, {"enabled": False}).status_code == 403
    assert agent.post(f"{PATH}/test", {"to": "a@example.org"}).status_code == 403


# The answer's keys in the contract's order (docs/api.md §16.2), the counters' included.
VIEW_KEYS = [
    "enabled",
    "complete",
    "missing",
    "host",
    "port",
    "tls",
    "username",
    "password",
    "from",
    "reply_to",
    "max_per_hour",
    "security_max_per_hour",
    "verification_max_per_hour",
    "invitation_max_per_hour",
    "sign_in_max_per_hour",
    "second_factor_max_per_hour",
    "password_reset_max_per_hour",
    "registration_max_per_hour",
    "online_grace_minutes",
    "signing_key",
    "secret_key",
    "warnings",
    "last_test",
    "sent_last_hour",
    "security_sent_last_hour",
    "security_queued",
    "verification_sent_last_hour",
    "verification_queued",
    "invitation_sent_last_hour",
    "invitation_queued",
    "sign_in_sent_last_hour",
    "sign_in_dropped_last_hour",
    "second_factor_sent_last_hour",
    "second_factor_dropped_last_hour",
    "password_reset_sent_last_hour",
    "password_reset_dropped_last_hour",
    "registration_sent_last_hour",
    "registration_dropped_last_hour",
    "failed_last_hour",
]


def test_the_answer_has_every_key_in_the_contracts_order(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = admin(make_client, migrated, env_of())
    got = owner.get(PATH)
    assert got.status_code == 200, got.text
    assert list(got.json()) == VIEW_KEYS
    patched = owner.patch(PATH, {"max_per_hour": 50})
    assert patched.status_code == 200, patched.text
    assert list(patched.json()) == VIEW_KEYS


KINDS = [kind for kind, _, _, _ in BUDGET_KINDS]


def _mail_rows(engine: Engine) -> None:
    """For each kind (its index `i`): outbox rows in every status, `i + 1` waiting and one each
    sending, sent, dropped and failed; deliveries of the last hour, `i + 1` sent, `i + 2`
    dropped and `i + 3` failed; and one delivery of each outcome two hours ago."""
    now = clock.now()
    mails: list[dict[str, Any]] = []
    deliveries: list[dict[str, Any]] = []
    for i, kind in enumerate(KINDS):
        statuses = ["waiting"] * (i + 1) + ["sending", "sent", "dropped", "failed"]
        mails += [
            {
                "kind": kind,
                "human_id": None,
                "recipient": "a@example.org",
                "subject": "s",
                "body": "b",
                "headers": {},
                "created_at": now,
                "not_before": now,
                "attempts": 0,
                "status": status,
            }
            for status in statuses
        ]
        for outcome, count in (("sent", i + 1), ("dropped", i + 2), ("failed", i + 3)):
            deliveries += [{"kind": kind, "outcome": outcome, "at": now}] * count
            deliveries.append({"kind": kind, "outcome": outcome, "at": now - timedelta(hours=2)})
    with engine.begin() as conn:
        conn.execute(insert(t.mail_outbox), mails)
        conn.execute(insert(t.mail_delivery), deliveries)


def test_the_counters_count_the_last_hour_and_the_waiting_mail(migrated: Engine) -> None:
    """`*_sent_last_hour`, `*_dropped_last_hour` and `failed_last_hour` count the deliveries
    of the last hour; `*_queued` the outbox's waiting and sending rows, however old. A kind
    that is never dropped has no dropped counter, whatever the deliveries say."""
    _mail_rows(migrated)
    with migrated.connect() as conn:
        got = settings.counters(conn)
    assert got == {
        "sent_last_hour": 1,
        "security_sent_last_hour": 2,
        "security_queued": 3,
        "verification_sent_last_hour": 3,
        "verification_queued": 4,
        "invitation_sent_last_hour": 4,
        "invitation_queued": 5,
        "sign_in_sent_last_hour": 5,
        "sign_in_dropped_last_hour": 6,
        "second_factor_sent_last_hour": 6,
        "second_factor_dropped_last_hour": 7,
        "password_reset_sent_last_hour": 7,
        "password_reset_dropped_last_hour": 8,
        "registration_sent_last_hour": 8,
        "registration_dropped_last_hour": 9,
        "failed_last_hour": sum(i + 3 for i in range(8)),
    }
    assert list(got) == VIEW_KEYS[VIEW_KEYS.index("sent_last_hour") :]


def test_the_counters_cost_a_fixed_number_of_statements(migrated: Engine) -> None:
    """Counted on a connection already in use, so what opening it costs is not counted."""
    _mail_rows(migrated)
    with migrated.connect() as conn:
        settings.counters(conn)
        # 2, down from 4 on purpose: the three queued counts are one grouped statement.
        assert count_statements(migrated, lambda: settings.counters(conn)) == 2


def test_the_admin_sets_values_and_the_environment_wins(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = admin(
        make_client,
        migrated,
        env_of(MAITY_SMTP_HOST="smtp.example.org", MAITY_MAIL_SIGNING_KEY=SIGNING),
    )
    changed = owner.patch(
        PATH,
        {
            "port": 2525,
            "from": {"address": "maity@example.org", "name": "Maity"},
            "reply_to": "ops@example.org",
            "max_per_hour": 50,
            "second_factor_max_per_hour": 15,
            "enabled": False,
        },
    )
    assert changed.status_code == 200, changed.text
    got = changed.json()
    assert got["host"] == {"value": "smtp.example.org", "source": "env"}
    assert got["port"] == {"value": 2525, "source": "admin"}
    assert got["second_factor_max_per_hour"] == {"value": 15, "source": "admin"}
    assert got["from"]["value"] == {"address": "maity@example.org", "name": "Maity"}
    assert (got["enabled"], got["complete"], got["missing"]) == (False, True, [])
    assert owner.get(PATH).json() == got

    refused = owner.patch(PATH, {"host": "other.example.org"})
    assert refused.json()["error"]["details"]["fields"] == {"host": "set_by_environment"}
    back = owner.patch(PATH, {"port": None, "reply_to": None}).json()
    assert back["port"] == {"value": 587, "source": "default"}
    assert back["reply_to"] == {"value": None, "source": "default"}


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        (
            {"signing_key": "x", "secret_key": "y"},
            {"signing_key": "environment_only", "secret_key": "environment_only"},
        ),
        ({"hostname": "x"}, {"hostname": "extra_forbidden"}),
        ({"port": 70000}, {"port": "invalid"}),
        ({"port": "25"}, {"port": "invalid"}),
        ({"port": True}, {"port": "invalid"}),
        ({"tls": "ssl"}, {"tls": "invalid"}),
        ({"host": "smtp.example.org/x"}, {"host": "invalid"}),
        ({"from": {"address": "Maity <maity@example.org>"}}, {"from": "invalid"}),
        (
            {"from": {"address": "maity@example.org", "name": "a\r\nBcc: x@y.z"}},
            {"from": "invalid"},
        ),
        ({"from": {"address": "maity@example.org", "extra": 1}}, {"from": "invalid"}),
        ({"reply_to": "a@b.co,c@d.co"}, {"reply_to": "invalid"}),
        ({"max_per_hour": 0}, {"max_per_hour": "invalid"}),
        ({"second_factor_max_per_hour": 0}, {"second_factor_max_per_hour": "invalid"}),
        ({"enabled": "yes"}, {"enabled": "invalid"}),
        ({"tls": "none", "host": "smtp.example.org"}, {"tls": "loopback_host_only"}),
        ({"username": "mäity"}, {"username": "invalid"}),
        ({"password": "pässword"}, {"password": "secret_key_missing"}),
    ],
)
def test_a_refused_patch_names_each_field_and_changes_nothing(
    make_client: ClientFactory, migrated: Engine, body: dict[str, Any], fields: dict[str, str]
) -> None:
    owner = admin(make_client, migrated, env_of())
    response = owner.patch(PATH, body)
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == fields
    with migrated.begin() as conn:
        assert conn.execute(select(t.instance_setting)).all() == []
        # The admin's login made the address lock's pepper (§2.1); no mail secret is stored.
        stored = [r.name for r in conn.execute(select(t.instance_secret))]
        assert stored in ([], [address.LOCK_PEPPER])


def test_tls_none_stays_tied_to_a_loopback_host(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = admin(make_client, migrated, env_of())
    assert owner.patch(PATH, {"tls": "none", "host": "localhost"}).status_code == 200
    assert owner.get(PATH).json()["port"] == {"value": 25, "source": "default"}
    moved = owner.patch(PATH, {"host": "smtp.example.org"})
    assert moved.json()["error"]["details"]["fields"] == {"host": "loopback_host_only"}


def test_the_password_is_stored_encrypted_and_never_returned(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = admin(make_client, migrated, env_of())
    refused = owner.patch(PATH, {"password": PASSWORD})
    assert refused.json()["error"]["details"]["fields"] == {"password": "secret_key_missing"}
    assert PASSWORD not in refused.text

    keyed = admin(make_client, migrated, env_of(MAITY_SECRET_KEY=KEY))
    response = keyed.patch(PATH, {"username": "maity@example.org", "password": PASSWORD})
    assert response.status_code == 200
    assert PASSWORD not in response.text
    got = response.json()
    assert got["password"] == {"set": True, "source": "admin"}
    assert got["secret_key"] == {"set": True}
    with migrated.begin() as conn:
        secrets_row = conn.execute(select(t.instance_secret)).one()
        settings_rows = conn.execute(select(t.instance_setting)).all()
    assert (secrets_row.name, secrets_row.updated_by) == ("mail.smtp_password", keyed.id)
    assert PASSWORD not in secrets_row.sealed
    assert PASSWORD not in json.dumps([r.value for r in settings_rows])
    assert [r.name for r in settings_rows] == ["mail.username"]
    sealed = base64.b64decode(secrets_row.sealed)
    assert secretbox.open_sealed(b"k" * 32, "mail.smtp_password", sealed).decode() == PASSWORD
    with pytest.raises(secretbox.SealedError):  # bound to its field
        secretbox.open_sealed(b"k" * 32, "forge.webhook_secret", sealed)

    # Another instance key cannot decrypt it: not set, and missing while a username is.
    rekeyed = admin(make_client, migrated, env_of(MAITY_SECRET_KEY=OTHER_KEY)).get(PATH).json()
    assert rekeyed["password"] == {"set": False, "source": None}
    assert "password" in rekeyed["missing"]
    assert rekeyed["warnings"] == ["smtp_password_unreadable"]
    keyless = admin(make_client, migrated, env_of()).get(PATH).json()
    assert keyless["warnings"] == ["smtp_password_unreadable"]

    removed = keyed.patch(PATH, {"password": None}).json()
    assert removed["password"] == {"set": False, "source": None}
    assert removed["warnings"] == []


def test_a_password_from_the_environment_wins_and_cannot_be_patched(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = admin(make_client, migrated, env_of(MAITY_SMTP_PASSWORD=PASSWORD, MAITY_SECRET_KEY=KEY))
    assert owner.get(PATH).json()["password"] == {"set": True, "source": "env"}
    refused = owner.patch(PATH, {"password": "another one"})
    assert refused.json()["error"]["details"]["fields"] == {"password": "set_by_environment"}
    assert "another one" not in refused.text


def test_kubernetes_flags_a_password_from_the_database(
    make_client: ClientFactory, migrated: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    keyed = admin(make_client, migrated, env_of(MAITY_SECRET_KEY=KEY))
    keyed.patch(PATH, {"password": PASSWORD})
    in_cluster = env_of(MAITY_SECRET_KEY=KEY, KUBERNETES_SERVICE_HOST="10.0.0.1")
    with caplog.at_level("WARNING"):
        owner = admin(make_client, migrated, in_cluster)
    assert owner.get(PATH).json()["warnings"] == ["smtp_password_in_database"]
    assert any("Secret" in r.getMessage() for r in caplog.records)
    health = owner.client.get("/api/v1/health")
    assert health.status_code == 200 and "smtp" not in health.text
    plaintext = admin(make_client, migrated, env_of(MAITY_SMTP_ALLOW_PLAINTEXT="true"))
    # That hub has no instance key, so the stored password is flagged as well.
    assert plaintext.get(PATH).json()["warnings"] == [
        "smtp_plaintext_allowed",
        "smtp_password_unreadable",
    ]


# --- the test send ------------------------------------------------------------------


def test_the_test_send_delivers_one_fixed_mail(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp]
) -> None:
    server = serve(smtp_server, Script())
    owner = admin(make_client, migrated, local_env(server.port))
    sent = owner.post(f"{PATH}/test", {"to": "admin@example.org"})
    assert sent.status_code == 200, sent.text
    outcome = sent.json()
    assert (outcome["ok"], outcome["stage"], outcome["smtp_code"]) == (True, None, 250)
    assert server.record.commands == ["EHLO", "MAIL", "RCPT", "DATA", "QUIT"]
    mail = message_from_bytes(server.record.data, policy=default)
    assert mail["Subject"] == "Maity test mail from https://hub.example"
    assert mail["From"] == "Maity <maity@example.org>"
    assert mail["To"] == "admin@example.org"
    assert mail["Auto-Submitted"] == "auto-generated"
    assert mail.get_content().strip() == "Maity test mail from https://hub.example"
    last = owner.get(PATH).json()["last_test"]
    assert last == {"at": outcome["at"], "ok": True, "stage": None, "smtp_code": 250}
    # A connection field that changes clears it; an unchanged one does not.
    owner.patch(PATH, {"max_per_hour": 7})
    assert owner.get(PATH).json()["last_test"] == last
    owner.patch(PATH, {"username": "maity"})
    assert owner.get(PATH).json()["last_test"] is None


@pytest.mark.parametrize("body", [None, {}, {"to": None}, {"to": "explicit@example.org"}])
def test_the_test_send_defaults_to_the_admins_verified_address(
    make_client: ClientFactory,
    migrated: Engine,
    smtp_server: list[FakeSmtp],
    body: dict[str, Any] | None,
) -> None:
    server = serve(smtp_server, Script())
    owner = admin(make_client, migrated, local_env(server.port))
    address.prepare(migrated, None)
    with migrated.begin() as conn:
        assert claim_verified(conn, "owner@example.org", owner.id, secret_key=None)
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == owner.id)
            .values(pending_address="pending@example.org")
        )
    response = owner.post(f"{PATH}/test", body)
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    mail = message_from_bytes(server.record.data, policy=default)
    assert mail["To"] == ((body or {}).get("to") or "owner@example.org")


@pytest.mark.parametrize("status", ["pending", "disabled"])
def test_the_test_send_never_defaults_to_an_unverified_or_disabled_address(
    make_client: ClientFactory, migrated: Engine, status: str
) -> None:
    owner = admin(make_client, migrated, env_of())
    with migrated.begin() as conn:
        row_of(conn, owner.id, lock=True)
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == owner.id)
            .values(
                address="old@example.org", address_status=status, pending_address="new@example.org"
            )
        )
    response = owner.post(f"{PATH}/test", {})
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == {"to": "no_verified_address"}


def test_the_test_send_refuses_before_it_connects(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = admin(make_client, migrated, env_of())
    for body, fields in [
        ({}, {"to": "no_verified_address"}),
        (None, {"to": "no_verified_address"}),
        ({"to": "a@b.co, c@d.co"}, {"to": "invalid"}),
        ({"to": "a@example.org", "host": "evil.example"}, {"host": "extra_forbidden"}),
    ]:
        response = owner.post(f"{PATH}/test", body)
        assert response.json()["error"]["details"]["fields"] == fields, body
    unconfigured = owner.post(f"{PATH}/test", {"to": "a@example.org"})
    assert unconfigured.status_code == 409
    assert unconfigured.json()["error"]["code"] == "mail_not_configured"


def test_five_test_sends_per_hour(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp]
) -> None:
    owner = admin(make_client, migrated, local_env(1))  # nothing listens on port 1
    for _ in range(5):
        outcome = owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()
        assert (outcome["ok"], outcome["stage"]) == (False, "connect")
    limited = owner.post(f"{PATH}/test", {"to": "a@example.org"})
    assert limited.status_code == 429 and "Retry-After" in limited.headers


def test_the_test_send_works_while_mail_is_disabled(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp]
) -> None:
    server = serve(smtp_server, Script())
    owner = admin(make_client, migrated, local_env(server.port))
    owner.patch(PATH, {"enabled": False})
    assert owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()["ok"] is True


@pytest.mark.parametrize(
    ("script", "stage", "code"),
    [
        (Script(rcpt_reply="550 5.1.1 no such user"), "rcpt_to", 550),
        (Script(data_reply="554 5.6.0 rejected"), "data", 554),
        (Script(greeting="554 go away"), "connect", 554),
        (Script(silent_after_greeting=True), "connect", None),
    ],
)
def test_a_failed_test_send_names_the_stage(
    make_client: ClientFactory,
    migrated: Engine,
    smtp_server: list[FakeSmtp],
    script: Script,
    stage: str,
    code: int | None,
) -> None:
    server = serve(smtp_server, script)
    owner = admin(make_client, migrated, local_env(server.port))
    response = owner.post(f"{PATH}/test", {"to": "a@example.org"})
    assert response.status_code == 200
    outcome = response.json()
    assert (outcome["ok"], outcome["stage"], outcome["smtp_code"]) == (False, stage, code)
    assert owner.get(PATH).json()["last_test"]["ok"] is False


def test_starttls_is_required_and_never_falls_back(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp]
) -> None:
    server = serve(smtp_server, Script(starttls=False))
    owner = admin(make_client, migrated, local_env(server.port, MAITY_SMTP_TLS="starttls"))
    outcome = owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()
    assert (outcome["ok"], outcome["stage"]) == (False, "tls")
    assert "MAIL" not in server.record.commands


def test_plaintext_only_with_the_insecure_flag_and_never_auth(
    make_client: ClientFactory,
    migrated: Engine,
    smtp_server: list[FakeSmtp],
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = serve(smtp_server, Script(starttls=False))
    flagged = local_env(server.port, MAITY_SMTP_TLS="starttls", MAITY_SMTP_ALLOW_PLAINTEXT="1")
    owner = admin(make_client, migrated, flagged)
    with caplog.at_level("WARNING"):
        outcome = owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()
    assert outcome["ok"] is True
    assert any("in clear" in r.getMessage() for r in caplog.records)

    server = serve(smtp_server, Script(starttls=False))
    with_user = local_env(
        server.port,
        MAITY_SMTP_TLS="starttls",
        MAITY_SMTP_ALLOW_PLAINTEXT="1",
        MAITY_SMTP_USERNAME="maity",
        MAITY_SMTP_PASSWORD=PASSWORD,
    )
    owner = admin(make_client, migrated, with_user)
    outcome = owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()
    assert (outcome["ok"], outcome["stage"]) == (False, "auth")
    assert "AUTH" not in server.record.commands


def test_starttls_with_a_verified_certificate_and_auth(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp], tmp_path: Path
) -> None:
    ca_file, context = certificate(tmp_path)
    server = serve(smtp_server, Script(starttls=True, tls=context))
    mail = local_env(
        server.port,
        MAITY_SMTP_TLS="starttls",
        MAITY_SMTP_CA_FILE=str(ca_file),
        MAITY_SMTP_USERNAME="maity",
        MAITY_SMTP_PASSWORD=PASSWORD,
    )
    owner = admin(make_client, migrated, mail)
    outcome = owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()
    assert outcome["ok"] is True, outcome
    assert server.record.tls_used
    assert server.record.commands[:4] == ["EHLO", "STARTTLS", "EHLO", "AUTH"]

    # Without the CA file the self-signed certificate is not trusted: stage tls.
    server = serve(smtp_server, Script(starttls=True, tls=context))
    untrusted = local_env(server.port, MAITY_SMTP_TLS="starttls")
    owner = admin(make_client, migrated, untrusted)
    outcome = owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()
    assert (outcome["ok"], outcome["stage"]) == (False, "tls")
    assert "MAIL" not in server.record.commands


def test_implicit_tls(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp], tmp_path: Path
) -> None:
    ca_file, context = certificate(tmp_path)
    server = serve(smtp_server, Script(implicit=True, tls=context))
    mail = local_env(server.port, MAITY_SMTP_TLS="implicit", MAITY_SMTP_CA_FILE=str(ca_file))
    owner = admin(make_client, migrated, mail)
    assert owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()["ok"] is True
    assert server.record.tls_used


def test_the_detail_never_carries_the_username_or_the_password(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp], tmp_path: Path
) -> None:
    user = "maity-user"
    forms = [
        user,
        PASSWORD,
        base64.b64encode(user.encode()).decode(),
        base64.b64encode(PASSWORD.encode()).decode(),
        base64.b64encode(f"\0{user}\0{PASSWORD}".encode()).decode(),
    ]
    echo = " ".join(forms)
    ca_file, context = certificate(tmp_path)
    server = serve(
        smtp_server,
        Script(starttls=True, tls=context, auth_reply=f"535 5.7.8 bad credentials {echo}"),
    )
    mail = local_env(
        server.port,
        MAITY_SMTP_TLS="starttls",
        MAITY_SMTP_CA_FILE=str(ca_file),
        MAITY_SMTP_USERNAME=user,
        MAITY_SMTP_PASSWORD=PASSWORD,
    )
    owner = admin(make_client, migrated, mail)
    response = owner.post(f"{PATH}/test", {"to": "a@example.org"})
    outcome = response.json()
    assert (outcome["ok"], outcome["stage"], outcome["smtp_code"]) == (False, "auth", 535)
    assert outcome["detail"].startswith("5.7.8 bad credentials")
    for secret_form in forms:
        assert secret_form not in response.text
    assert len(outcome["detail"]) <= 200


def test_a_non_ascii_password_or_username_is_refused(
    make_client: ClientFactory, migrated: Engine
) -> None:
    keyed = admin(make_client, migrated, env_of(MAITY_SECRET_KEY=KEY))
    refused = keyed.patch(PATH, {"password": "pässword long enough"})
    assert refused.json()["error"]["details"]["fields"] == {"password": "invalid"}
    assert "pässword" not in refused.text


def test_an_encoding_error_at_auth_is_a_stage_and_leaks_nothing(
    smtp_server: list[FakeSmtp],
    migrated: Engine,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ca_file, context = certificate(tmp_path)
    server = serve(smtp_server, Script(starttls=True, tls=context))
    hub = local_env(
        server.port,
        MAITY_SMTP_TLS="starttls",
        MAITY_SMTP_CA_FILE=str(ca_file),
        MAITY_SMTP_USERNAME="maity",
        MAITY_SMTP_PASSWORD="ascii-for-now",
    )
    with migrated.begin() as conn:
        resolved = settings.resolve(conn, hub.mail, hub.secret_key)
    # Whatever let it through, a password SMTP cannot encode stops at `auth`, quietly.
    resolved = replace(resolved, password="pässword-Ä")
    mail = headers.message(
        sender="maity@example.org", sender_name=None, to="a@example.org", subject="s", body="b"
    )
    with caplog.at_level("DEBUG"):
        outcome = smtp.send(resolved, mail)
    assert (outcome.ok, outcome.stage, outcome.detail) == (False, "auth", None)
    assert all("Ä" not in r.getMessage() and "ä" not in r.getMessage() for r in caplog.records)


def test_tls_none_with_a_remote_host_from_two_sources_stops_and_never_sends(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = admin(make_client, migrated, env_of())
    assert owner.patch(PATH, {"tls": "none", "host": "127.0.0.1"}).status_code == 200
    remote = env_of(
        MAITY_SMTP_HOST="10.0.0.200",
        MAITY_SMTP_FROM="maity@example.org",
        MAITY_MAIL_SIGNING_KEY=SIGNING,
    )
    with pytest.raises(ConfigError, match="loopback"):
        make_client(mail=remote.mail)
    with migrated.begin() as conn:
        resolved = settings.resolve(conn, remote.mail, None)
    mail = headers.message(
        sender="maity@example.org", sender_name=None, to="a@example.org", subject="s", body="b"
    )
    outcome = smtp.send(resolved, mail)
    assert (outcome.ok, outcome.stage) == (False, "tls")


def test_a_server_that_sends_one_byte_at_a_time_is_cut_at_the_conversations_deadline(
    migrated: Engine, smtp_server: list[FakeSmtp]
) -> None:
    """Every byte of the greeting arrives well within a step's timeout, the whole of it not
    within the conversation's: the conversation ends at its deadline, stage `timeout`."""
    script = Script(greeting="220 " + "x" * 200, greeting_byte_every=0.05)  # about 10 s
    server = serve(smtp_server, script)
    hub = local_env(server.port)
    with migrated.begin() as conn:
        resolved = settings.resolve(conn, hub.mail, hub.secret_key)
    mail = headers.message(
        sender="maity@example.org", sender_name=None, to="a@example.org", subject="s", body="b"
    )
    started = time.monotonic()
    outcome = smtp.send(resolved, mail, timeout=1.0)
    assert (outcome.ok, outcome.stage) == (False, "timeout")
    assert time.monotonic() - started < 4.0, "held past its deadline"
    assert server.record.commands == []


BLACK_HOLE = "192.0.2.1"  # TEST-NET-1: these tests' connects to it never complete


class _BlackHoles(socket.socket):
    """A socket whose connect to BLACK_HOLE waits out its whole timeout, as a host that drops
    every packet does; any other connect is a real one."""

    def connect(self, address: Any) -> None:
        if address[0] == BLACK_HOLE:
            time.sleep(self.gettimeout() or 0.0)
            raise TimeoutError("timed out")
        super().connect(address)


def _resolved_and_mail(migrated: Engine, port: int) -> tuple[Any, Any]:
    hub = local_env(port)
    with migrated.begin() as conn:
        resolved = settings.resolve(conn, hub.mail, hub.secret_key)
    mail = headers.message(
        sender="maity@example.org", sender_name=None, to="a@example.org", subject="s", body="b"
    )
    return resolved, mail


def test_addresses_that_never_answer_share_the_conversations_one_deadline(
    migrated: Engine, smtp_server: list[FakeSmtp], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name resolves to two addresses that never answer, then the server's: each connect
    attempt gets only what is left of the conversation, so the two take its time between them
    and it ends at its deadline, not after one deadline per address."""
    server = serve(smtp_server, Script())
    resolved, mail = _resolved_and_mail(migrated, server.port)
    live = socket.getaddrinfo("127.0.0.1", server.port, type=socket.SOCK_STREAM)
    hole = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (BLACK_HOLE, server.port))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: hole + hole + live)
    monkeypatch.setattr(socket, "socket", _BlackHoles)
    started = time.monotonic()
    outcome = smtp.send(resolved, mail, timeout=1.0)
    took = time.monotonic() - started
    assert (outcome.ok, outcome.stage) == (False, "timeout")
    assert took < 1.6, took


class _NoIPv6(socket.socket):
    """A host without IPv6: opening an AF_INET6 socket fails, as EAFNOSUPPORT does."""

    def __init__(self, family: int = -1, *args: Any, **kwargs: Any) -> None:
        if family == socket.AF_INET6:
            raise OSError(97, "Address family not supported by protocol")
        super().__init__(family, *args, **kwargs)


def test_the_hubs_own_ehlo_name_is_looked_up_before_the_conversations_time(
    migrated: Engine, smtp_server: list[FakeSmtp], monkeypatch: pytest.MonkeyPatch
) -> None:
    """smtplib looks up the name it gives in EHLO, a lookup a shutdown cannot interrupt. It is
    made before the conversation's time starts, as the server's name is: a lookup longer than
    the whole timeout costs the conversation nothing, and the mail is delivered."""
    server = serve(smtp_server, Script())
    resolved, mail = _resolved_and_mail(migrated, server.port)
    looked: list[bool] = []

    def slow_fqdn(*_args: Any) -> str:
        time.sleep(1.2)
        looked.append(True)
        return "mail.example.org"

    monkeypatch.setattr(socket, "getfqdn", slow_fqdn)
    started = time.monotonic()
    outcome = smtp.send(resolved, mail, timeout=1.0)
    took = time.monotonic() - started
    assert (outcome.ok, outcome.stage) == (True, None)
    assert looked == [True], "looked up once"
    assert took < 1.2 + 1.0, took  # the lookup and at most one deadline
    assert "EHLO" in server.record.commands


def test_an_address_family_the_host_cannot_open_moves_on_to_the_next_address(
    migrated: Engine, smtp_server: list[FakeSmtp], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name resolves to an IPv6 address first, then the server's IPv4 one, on a host that
    cannot open IPv6 sockets: the attempt moves on, as `socket.create_connection` does, and
    the mail is delivered over IPv4."""
    server = serve(smtp_server, Script())
    resolved, mail = _resolved_and_mail(migrated, server.port)
    live = socket.getaddrinfo("127.0.0.1", server.port, type=socket.SOCK_STREAM)
    six = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", server.port, 0, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: six + live)
    monkeypatch.setattr(socket, "socket", _NoIPv6)
    outcome = smtp.send(resolved, mail, timeout=5.0)
    assert (outcome.ok, outcome.stage) == (True, None)
    assert server.record.commands[-1] == "QUIT"


def test_the_conversations_time_starts_after_the_names_resolution(
    migrated: Engine, smtp_server: list[FakeSmtp], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§16.3: the conversation's 20 seconds start at the connection, the name's resolution
    before it: a resolution that takes longer than the whole timeout leaves it all to the
    conversation, which delivers."""
    server = serve(smtp_server, Script())
    resolved, mail = _resolved_and_mail(migrated, server.port)
    real = socket.getaddrinfo

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(1.2)
        return real(*args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    outcome = smtp.send(resolved, mail, timeout=1.0)
    assert (outcome.ok, outcome.stage) == (True, None)


def test_a_reply_to_data_the_deadline_cut_is_no_acceptance(
    migrated: Engine, smtp_server: list[FakeSmtp]
) -> None:
    """The server sends `250` to DATA without its line end and then nothing: the deadline
    ends the read, and smtplib returns the cut line as a whole reply. The mail is not taken
    as delivered: stage `timeout`."""
    server = serve(smtp_server, Script(data_reply="250 2.0.0 queued", data_reply_cut_for=5.0))
    resolved, mail = _resolved_and_mail(migrated, server.port)
    started = time.monotonic()
    outcome = smtp.send(resolved, mail, timeout=1.0)
    assert (outcome.ok, outcome.stage) == (False, "timeout")
    assert time.monotonic() - started < 3.0


def test_the_deadline_holds_the_socket_object_and_shuts_it() -> None:
    """No descriptor number and no `fstat`: the deadline holds the socket object, shuts the
    connection under it at the deadline, and a socket let go of is never shut."""
    held, peer = socket.socketpair()
    other, other_peer = socket.socketpair()
    watch = smtp._Deadline(60)
    try:
        watch.hold(held)
        watch.hold(other)
        watch.release(other)
        assert watch._socks == [held] and watch._socks[0] is held
        watch.expire()
        peer.settimeout(2)
        assert peer.recv(16) == b"", "the held connection was shut down"
        other.sendall(b"still open")
        assert other_peer.recv(16) == b"still open"
    finally:
        watch.end()
        for sock in (held, peer, other, other_peer):
            sock.close()


def test_a_certificate_for_another_name_is_refused(
    make_client: ClientFactory, migrated: Engine, smtp_server: list[FakeSmtp], tmp_path: Path
) -> None:
    ca_file, context = certificate(tmp_path)  # names 127.0.0.1 only
    server = serve(smtp_server, Script(starttls=True, tls=context))
    hub = local_env(server.port, MAITY_SMTP_TLS="starttls", MAITY_SMTP_CA_FILE=str(ca_file))
    hub = replace(hub, mail=replace(hub.mail, host="localhost"))
    owner = admin(make_client, migrated, hub)
    outcome = owner.post(f"{PATH}/test", {"to": "a@example.org"}).json()
    assert (outcome["ok"], outcome["stage"]) == (False, "tls")
    assert "MAIL" not in server.record.commands


# --- addresses and header values ----------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["a@b.co", "first.last@example.org", '"a@b"@example.org', "x+tag@sub.example.org"],
)
def test_one_address(value: str) -> None:
    assert address.valid(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "a@b",
        "a@[192.0.2.1]",
        "A <a@b.co>",
        "<a@b.co>",
        "a,b@c.de",
        "a;b@c.de",
        "a b@c.de",
        "a@b.co\n",
        "ä@b.co",
        "a@@b.co",
        "a@b@c.co",
        ".a@b.co",
        "a..b@c.de",
        '"a b"@c.de',
        '"a,b"@c.de',
        "a@-b.co",
        "x" * 65 + "@b.co",
        "a@" + ("b" * 63 + ".") * 4 + "co",
        None,
        42,
    ],
)
def test_not_one_address(value: object) -> None:
    assert not address.valid(value)


def test_header_values_fold_control_characters_and_are_encoded() -> None:
    mail = headers.message(
        sender="maity@example.org",
        sender_name="Mäity\r\nBcc: x@example.org",
        to="a@example.org",
        subject="Hällo \nBcc: y@example.org",
        body="text",
    )
    raw = mail.as_bytes()
    assert b"\nBcc:" not in raw
    assert b"=?utf-8?" in raw
    parsed = message_from_bytes(raw, policy=default)
    # A run of control characters becomes one space (§18.5): one line, no word glued on.
    assert parsed["Subject"] == "Hällo Bcc: y@example.org"
    assert parsed["Bcc"] is None
