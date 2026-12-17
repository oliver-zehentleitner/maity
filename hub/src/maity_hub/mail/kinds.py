"""The mail's budget kinds (docs/api.md §16.2), one row each: the outbox's kind, its budget's
field in the API and in `MailEnvironment`, the environment's name, the default, whether a mail
over the budget is dropped rather than held, and whether the admin view counts its waiting mail
(`<kind>_queued`). The outbox, the settings, the environment and the overview read their lists
from here, in this order, which is the contract's.

Imports nothing of the hub's: the environment, which `config` imports, reads it too. The
environment names are written out whole, so the overview's test finds them (`_names_in_code`)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    kind: str
    field: str
    env: str
    default: int
    # Over the budget the mail is dropped, never held: an answer to an anonymous request,
    # whose late link is useless (§16.2). Otherwise it waits for the next hour, in order.
    dropped: bool = False
    # The admin view counts its mail waiting in the outbox (`<kind>_queued`).
    queued: bool = False

    @property
    def prefix(self) -> str:
        """Its counters' prefix in the admin view (`security_sent_last_hour`): the
        notifications' counters have none (`sent_last_hour`)."""
        return "" if self.kind == "notification" else f"{self.kind}_"


KINDS: tuple[Kind, ...] = (
    Kind("notification", "max_per_hour", "MAITY_MAIL_MAX_PER_HOUR", 500),
    Kind("security", "security_max_per_hour", "MAITY_MAIL_SECURITY_MAX_PER_HOUR", 100, queued=True),
    # Address verification mails (§18.4), a budget of their own: any account can ask for them,
    # so they never hold up the security mail above. Over it they wait, as security mail does.
    Kind(
        "verification",
        "verification_max_per_hour",
        "MAITY_MAIL_VERIFICATION_MAX_PER_HOUR",
        60,
        queued=True,
    ),
    # Invitation mails (§3.4), a budget of their own: any project's admins send them to any
    # address, so they never hold up security mail either. Over it they wait.
    Kind(
        "invitation",
        "invitation_max_per_hour",
        "MAITY_MAIL_INVITATION_MAX_PER_HOUR",
        60,
        queued=True,
    ),
    Kind("sign_in", "sign_in_max_per_hour", "MAITY_MAIL_SIGN_IN_MAX_PER_HOUR", 60, dropped=True),
    # The mail factor's codes and links (§2.8.8), a budget of their own: no other kind of mail
    # spends it, and it spends no other kind's.
    Kind(
        "second_factor",
        "second_factor_max_per_hour",
        "MAITY_MAIL_SECOND_FACTOR_MAX_PER_HOUR",
        60,
        dropped=True,
    ),
    # Reset mails (§2.10), a budget of their own: anonymous requests spend it, so it must stop
    # nothing but reset mails.
    Kind(
        "password_reset",
        "password_reset_max_per_hour",
        "MAITY_MAIL_PASSWORD_RESET_MAX_PER_HOUR",
        30,
        dropped=True,
    ),
    Kind(
        "registration",
        "registration_max_per_hour",
        "MAITY_MAIL_REGISTRATION_MAX_PER_HOUR",
        30,
        dropped=True,
    ),
)
