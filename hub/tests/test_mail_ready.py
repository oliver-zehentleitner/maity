"""`mail.settings.ready`: the one rule for "the hub can and may send mail now", and the places
that ask it, each with the question it asked before (tsk-fr6hmpdabmgr). The notification
settings' `mail_available` is not one of them: it looks at `complete` alone."""

from __future__ import annotations

import base64
import itertools
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import instance_settings, registration
from maity_hub.auth import mail_factor, second_factor_reset, sign_in_settings
from maity_hub.config import Settings
from maity_hub.mail import address, outbox, settings
from maity_hub.notifications import mailer
from maity_hub.notifications.address import claim_verified
from tests import factory, flow
from tests.conftest import ClientFactory

SIGNING = base64.b64encode(b"s" * 32).decode()
COMPLETE = {
    "MAITY_SMTP_HOST": "127.0.0.1",
    "MAITY_SMTP_PORT": "25",
    "MAITY_SMTP_TLS": "none",
    "MAITY_SMTP_FROM": "Maity <maity@example.org>",
    "MAITY_MAIL_SIGNING_KEY": SIGNING,
}
# The state, what the environment leaves out, the admin's `enabled`, and whether mail is ready.
STATES = [
    pytest.param("MAITY_SMTP_HOST", None, False, id="incomplete"),
    pytest.param(None, False, False, id="complete_but_disabled"),
    pytest.param("MAITY_MAIL_SIGNING_KEY", None, False, id="no_signing_key"),
    pytest.param(None, None, True, id="all_there"),
    pytest.param(None, True, True, id="all_there_enabled_by_the_admin"),
]


def _hub(engine: Engine, without: str | None, enabled: bool | None) -> Settings:
    values = {name: value for name, value in COMPLETE.items() if name != without}
    with engine.begin() as conn:
        instance_settings.put(conn, "mail.enabled", enabled, None)
    return Settings.from_env({"MAITY_DATABASE_URL": "sqlite://", **values})


@pytest.mark.parametrize("signing_key", [True, False])
@pytest.mark.parametrize(("without", "enabled", "expected"), STATES)
def test_ready_over_the_settings_as_they_resolve(
    migrated: Engine, without: str | None, enabled: bool | None, expected: bool, signing_key: bool
) -> None:
    # `complete` lists a missing signing key itself, so today both forms answer alike.
    hub = _hub(migrated, without, enabled)
    with migrated.begin() as conn:
        resolved = settings.resolve(conn, hub.mail, hub.secret_key)
    assert settings.ready(resolved, signing_key=signing_key) is expected


@pytest.mark.parametrize(
    ("complete", "enabled", "key", "signing_key"),
    list(itertools.product([True, False], [True, False], [b"k", None], [True, False])),
)
def test_ready_is_complete_and_enabled_and_the_key_only_where_asked(
    complete: bool, enabled: bool, key: bytes | None, signing_key: bool
) -> None:
    # The rule itself, over every combination: also complete and enabled with no signing key,
    # which the settings cannot resolve to today.
    resolved: Any = SimpleNamespace(
        complete=complete, enabled=enabled, env=SimpleNamespace(signing_key=key)
    )
    expected = complete and enabled and (key is not None or not signing_key)
    assert settings.ready(resolved, signing_key=signing_key) is expected


@pytest.mark.parametrize(("without", "enabled", "expected"), STATES)
def test_every_place_that_asks_answers_as_the_rule(
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    without: str | None,
    enabled: bool | None,
    expected: bool,
) -> None:
    hub = _hub(migrated, without, enabled)
    human_id = factory.human(migrated, "maintainer")
    address.prepare(migrated, None)
    with migrated.begin() as conn:
        assert claim_verified(conn, "owner@example.org", human_id, secret_key=None)
    with migrated.begin() as conn:
        assert mail_factor.mail_ready(conn, hub) is expected
        assert second_factor_reset._mail_ready(conn, hub) is expected
        assert registration.mail_ready(conn, hub) is expected
        view = sign_in_settings.view(conn, hub)
    assert ("mail" in view["missing"]) is not expected
    assert ("mail" in view["password_reset_missing"]) is not expected
    # The signing key is a line of its own in the admin's view, beside `mail`.
    assert ("signing_key" in view["missing"]) is (without == "MAITY_MAIL_SIGNING_KEY")
    assert (outbox._resolved(migrated, hub.mail, hub.secret_key) is not None) is expected
    # The mailer's pass reaches a human with a verified address only when mail is ready.
    passed: list[Any] = []

    def for_human(*args: Any) -> int:
        passed.append(args)
        return 0

    monkeypatch.setattr(mailer, "for_human", for_human)
    assert mailer.run(migrated, hub.mail, hub.secret_key, "https://hub.example") == 0
    assert [args[1:3] for args in passed] == (
        [(human_id, hub.mail.signing_key)] if expected else []
    )


@pytest.mark.parametrize(
    ("without", "enabled", "available"),
    [
        pytest.param("MAITY_SMTP_HOST", None, False, id="incomplete"),
        pytest.param("MAITY_MAIL_SIGNING_KEY", None, False, id="no_signing_key"),
        # Deliberately not the rule above: `enabled` is not asked here (open, tsk-fr6hmpdabmgr).
        pytest.param(None, False, True, id="complete_but_disabled"),
        pytest.param(None, None, True, id="all_there"),
    ],
)
def test_the_notification_settings_look_at_complete_alone(
    make_client: ClientFactory,
    migrated: Engine,
    without: str | None,
    enabled: bool | None,
    available: bool,
) -> None:
    hub = _hub(migrated, without, enabled)
    human_id = factory.human(migrated, "maintainer")
    client = make_client(mail=hub.mail)
    factory.login_handle(client, "maintainer")
    owner = flow.Human(client, client.get("/api/v1/auth/session").json()["csrf_token"], human_id)
    assert owner.get("/me/notification-settings").json()["mail_available"] is available
