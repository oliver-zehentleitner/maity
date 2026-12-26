"""The instance's sign-in methods (docs/api.md §2.6.6): device codes, sign-in links by
mail, the reset of a forgotten password by mail (§2.10) and the sign-in providers (§2.11.1),
each switched by the environment or the instance admin, the environment winning, and the second
factor's policy (§2.8.5). The password cannot be switched off."""

from __future__ import annotations

import secrets
from typing import Any

from sqlalchemy import Connection

from maity_hub import instance_settings as store
from maity_hub.auth import (
    device_codes,
    email_links,
    mail_factor,
    oauth_flows,
    oauth_signups,
    password_resets,
)
from maity_hub.config import SECOND_FACTOR_POLICIES, ProviderClient, Settings
from maity_hub.db import xact_lock
from maity_hub.errors import invalid
from maity_hub.mail import settings as mail
from maity_hub.notifications.address import verified_row
from maity_hub.ratelimit import Attempt

SWITCHES = ("device_code", "email_link", "password_reset")
SEEN = "sign_in.second_factor_seen"
# The open confirmation of turning `email` on (§2.8.8), a nonce in its code's MAC: replacing it
# voids every code mailed before, whichever admin asked. Not a secret, and in no view.
PENDING = "sign_in.second_factor_pending"
FIELDS = (*SWITCHES, "second_factor")
# The sign-in providers in the order of §2.11.1, with what the login page calls them.
PROVIDERS = ("github", "gitlab")
LABELS = {"github": "GitHub", "gitlab": "GitLab"}

store.register(
    *(
        store.Setting(f"sign_in.{name}", lambda v: v if isinstance(v, bool) else None, True)
        for name in SWITCHES
    ),
    # Off until the operator sets a provider up (§2.11.1).
    *(
        store.Setting(
            f"sign_in.providers.{provider}", lambda v: v if isinstance(v, bool) else None, False
        )
        for provider in PROVIDERS
    ),
    store.Setting(
        "sign_in.second_factor",
        lambda v: v if v in SECOND_FACTOR_POLICIES else None,
        "optional",
    ),
    # `off` once the hub has told the switch to it, so it is told once, whether the
    # admin made it or the environment did (§2.8.5); no row otherwise.
    store.Setting(SEEN, lambda v: v if v in SECOND_FACTOR_POLICIES else None, None),
    store.Setting(PENDING, lambda v: v if isinstance(v, str) else None, None),
)


def _environment(hub: Settings, name: str) -> bool | str | None:
    return {
        "device_code": hub.sign_in_device_code,
        "email_link": hub.sign_in_email_link,
        "password_reset": hub.sign_in_password_reset,
        "second_factor": hub.sign_in_second_factor,
    }[name]


def _provider_environment(hub: Settings, provider: str) -> bool | None:
    return {"github": hub.sign_in_github, "gitlab": hub.sign_in_gitlab}[provider]


def provider_client(hub: Settings, provider: str) -> ProviderClient | None:
    """The provider's client from the environment, None while it is incomplete (§2.11.1)."""
    return {"github": hub.sign_in_github_client, "gitlab": hub.sign_in_gitlab_client}[provider]


def providers(conn: Connection, hub: Settings) -> dict[str, dict[str, Any]]:
    """`providers` of `GET /admin/settings/sign-in` (§2.11.1): per provider its switch with
    its source, its label, whether the login page offers it, and why not: `client` while the
    client id or secret is unset, `switched_off` while the switch is off."""
    stored = store.stored(conn, "sign_in")
    shown: dict[str, dict[str, Any]] = {}
    for provider in PROVIDERS:
        value, source = store.effective(
            f"sign_in.providers.{provider}", _provider_environment(hub, provider), stored
        )
        missing = [] if provider_client(hub, provider) is not None else ["client"]
        if not value:
            missing.append("switched_off")
        shown[provider] = {
            "value": bool(value),
            "source": source,
            "label": LABELS[provider],
            "available": not missing,
            "missing": missing,
        }
    return shown


def provider_available(conn: Connection, hub: Settings, provider: str) -> bool:
    """Whether the provider is switched on with a complete client: its endpoints answer
    `method_disabled` otherwise (§2.11.1)."""
    return bool(providers(conn, hub)[provider]["available"])


def offered_providers(conn: Connection, hub: Settings) -> list[dict[str, str]]:
    """`providers` of `GET /auth/methods` (§2.6.1, §2.11.1): the available ones, in order."""
    return [
        {"id": provider, "kind": provider, "label": shown["label"]}
        for provider, shown in providers(conn, hub).items()
        if shown["available"]
    ]


def _provider_errors(hub: Settings, value: object) -> dict[str, str]:
    """What a `PATCH` of `providers` refuses, by `providers.<id>` (§2.11.1)."""
    if not isinstance(value, dict):
        return {"providers": "invalid"}
    errors: dict[str, str] = {}
    for provider, switch in value.items():
        field = f"providers.{provider}"
        if provider not in PROVIDERS:
            errors[field] = "extra_forbidden"
        elif _provider_environment(hub, provider) is not None:
            errors[field] = "set_by_environment"
        elif switch is not None and not isinstance(switch, bool):
            errors[field] = "invalid"
        elif switch is True and provider_client(hub, provider) is None:
            errors[field] = "client_missing"
    return errors


def resolve(conn: Connection, hub: Settings) -> dict[str, tuple[Any, str]]:
    stored = store.stored(conn, "sign_in")
    return {
        name: store.effective(f"sign_in.{name}", _environment(hub, name), stored) for name in FIELDS
    }


def view(conn: Connection, hub: Settings) -> dict[str, Any]:
    values = resolve(conn, hub)
    link_missing = []
    if not values["email_link"][0]:
        link_missing.append("switched_off")
    if values["second_factor"][0] == "email":
        link_missing.append("second_factor_email")  # one mailbox is not two factors (§2.8.8)
    mail_ready = mail.ready(mail.resolve(conn, hub.mail, hub.secret_key), signing_key=False)
    if not mail_ready:
        link_missing.append("mail")
    if not hub.mail.signing_key:
        link_missing.append("signing_key")
    # The second factor seals its secrets with the instance key (§2.8.1).
    missing = [*link_missing, *([] if hub.secret_key else ["secret_key"])]
    # The reset is offered under `second_factor: email` too: it asks an enrolled human for the
    # TOTP code, and says to a human whose factor is the mail that one mailbox is both (§2.10).
    reset_missing = []
    if not values["password_reset"][0]:
        reset_missing.append("switched_off")
    if not mail_ready:
        reset_missing.append("mail")
    if not hub.mail.signing_key:
        reset_missing.append("signing_key")  # its link is a signed token (§18.6)
    return {
        "password": {"value": True, "source": "fixed"},
        **{name: {"value": value, "source": source} for name, (value, source) in values.items()},
        "email_link_available": not link_missing,
        "missing": missing,
        "password_reset_available": not reset_missing,
        "password_reset_missing": reset_missing,
        "providers": providers(conn, hub),
    }


def patch(
    conn: Connection, hub: Settings, body: dict[str, Any], by: str, session: Any = None
) -> bool:
    """All of the body or nothing; `invalid` names each refused field. True when `email` waits
    for its confirmation (§2.8.8): the mail is on its way and the setting has not changed."""
    errors: dict[str, str] = {}
    for name, value in body.items():
        if name == "password":
            errors[name] = "fixed"
        elif name == "providers":
            errors.update(_provider_errors(hub, value))
        elif name not in FIELDS:
            errors[name] = "extra_forbidden"
        elif _environment(hub, name) is not None:
            errors[name] = "set_by_environment"
        elif name == "second_factor":
            if value is not None and value not in SECOND_FACTOR_POLICIES:
                errors[name] = "invalid"
            elif value == "required_admins" and hub.secret_key is None:
                errors[name] = "secret_key_missing"
            elif value == "email" and not mail_factor.mail_ready(conn, hub):
                errors[name] = "mail_not_ready"
            elif value == "email" and verified_row(conn, by) is None:
                errors[name] = "no_verified_address"
        elif value is not None and not isinstance(value, bool):
            errors[name] = "invalid"
    if errors:
        raise invalid(errors)
    waits = body.get("second_factor") == "email"
    for name, value in body.items():
        if name == "providers":
            for provider, switch in value.items():
                store.put(conn, f"sign_in.providers.{provider}", switch, by)
        elif not (name == "second_factor" and waits):
            store.put(conn, f"sign_in.{name}", value, by)
    if "second_factor" in body:  # a new `PATCH` replaces an open confirmation
        store.put(conn, PENDING, secrets.token_urlsafe(16) if waits else None, by)
    if waits:
        nonce = store.stored(conn, "sign_in")[PENDING]
        mail_factor.send_confirmation(conn, hub, session, nonce)
    _settled(conn, hub, by)
    return waits


def confirm_email(conn: Connection, hub: Settings, session: Any, code: str, by: str) -> bool:
    """`POST …/second-factor-email/confirm`: the code mailed to this session turns `email` on.
    False for a wrong code, counted as any (§2.8.6); the caller commits the count, then refuses."""
    from maity_hub.auth import second_factor  # it imports this module

    with Attempt(second_factor.WRONG_BY_HUMAN, by) as attempt:
        nonce = store.stored(conn, "sign_in").get(PENDING)
        if _environment(hub, "second_factor") is not None:
            raise invalid({"second_factor": "set_by_environment"})
        # What the `PATCH` checked may have changed in the 15 minutes, and either would lock out.
        if not mail_factor.mail_ready(conn, hub):
            raise invalid({"second_factor": "mail_not_ready"})
        if verified_row(conn, by) is None:
            raise invalid({"second_factor": "no_verified_address"})
        if not nonce or not mail_factor.check_confirmation(conn, hub, session, nonce, code):
            attempt.wrong()
            return False
    store.put(conn, "sign_in.second_factor", "email", by)
    store.put(conn, PENDING, None, by)
    _settled(conn, hub, by)
    return True


def _settled(conn: Connection, hub: Settings, by: str) -> None:
    if not resolve(conn, hub)["device_code"][0]:
        # A method switched off voids its open codes at once (§2.6.5).
        device_codes.void_open(conn)
    if not email_link_enabled(conn, hub):
        email_links.void_open(conn)
    if not password_reset_enabled(conn, hub):
        # Turning the reset off voids every open reset link at once (§2.10).
        password_resets.void_open(conn)
    for provider, shown in providers(conn, hub).items():
        if not shown["available"]:
            # A provider turned off voids its flows and its sign-up drafts (§2.11.1).
            oauth_flows.void_open(conn, provider)
            oauth_signups.void_open(conn, provider)
    note_second_factor(conn, hub, by)


def note_second_factor(conn: Connection, hub: Settings, by: str) -> None:
    """Tell every enrolled human once when the policy has become `off` since the hub
    last looked: after an admin's `PATCH` (`by` the admin) and at startup (`by`
    `environment` when the environment set it). Under a lock, so pods starting together tell
    once."""
    xact_lock(conn, "sign_in.second_factor_seen")
    current = second_factor_policy(conn, hub)
    seen = store.stored(conn, "sign_in").get(SEEN)
    if current == "off" and seen != "off":
        from maity_hub.auth import second_factor  # it imports this module

        second_factor.told_instance_off(conn, by)
    # Only `off` is remembered, so an instance that never switched it off keeps no row.
    if current == "off" and seen != "off":
        store.put(conn, SEEN, "off", None)
    elif current != "off" and seen == "off":
        store.put(conn, SEEN, None, None)


def device_code_enabled(conn: Connection, hub: Settings) -> bool:
    return bool(resolve(conn, hub)["device_code"][0])


def second_factor_policy(conn: Connection, hub: Settings) -> str:
    return str(resolve(conn, hub)["second_factor"][0])


def email_link_enabled(conn: Connection, hub: Settings) -> bool:
    """Under `email` the mailbox is the second factor, so it cannot be the first too (§2.8.8)."""
    values = resolve(conn, hub)
    return bool(values["email_link"][0]) and values["second_factor"][0] != "email"


def password_reset_enabled(conn: Connection, hub: Settings) -> bool:
    """The instance's switch alone; whether a reset can be sent at all is `view`'s
    `password_reset_available`."""
    return bool(resolve(conn, hub)["password_reset"][0])
