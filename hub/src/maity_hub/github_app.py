"""The instance's GitHub App (docs/api.md §11.4): its settings, the App's own token,
the installations and the short-lived installation tokens.

The operator registers one App and sets five values in the environment, all or none.
The private key and the client secret come from a Secret: never logged, never in a
`repr`, never in an answer. The App's token (a JWT signed with the key) and the
installation tokens live in memory only. An installation token is kept until five
minutes before it expires, then minted again. Requests go through the forge's one
transport (`forge.request`), which follows no redirect and counts every call of the API
against its source's budget (§11.4): an installation or user token's own, the App's own
for its JWT (`GitHubApp.source`).
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from maity_hub import b64url, forge

SETTINGS = (
    "MAITY_FORGE_GITHUB_APP_ID",
    "MAITY_FORGE_GITHUB_APP_SLUG",
    "MAITY_FORGE_GITHUB_APP_PRIVATE_KEY",
    "MAITY_FORGE_GITHUB_APP_CLIENT_ID",
    "MAITY_FORGE_GITHUB_APP_CLIENT_SECRET",
)
OAUTH_HOST = "github.com"
JWT_SECONDS = 540  # GitHub takes at most 10 minutes; one minute back for clock skew
TOKEN_MARGIN = 300  # an installation token is minted again 5 minutes before it expires
SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")  # GitHub's App slug, matched in full; never a URL


class AppConfigError(ValueError):
    """The App's settings are incomplete or unusable; names the settings, never a value."""


class InstallationGoneError(forge.ForgeUnavailableError):
    """The forge refused to mint a token for an installation: `status` is `suspended`
    or `removed` (§11.4)."""

    def __init__(self, state: str) -> None:
        super().__init__(f"the installation is {state}")
        self.state = state


@dataclass(frozen=True)
class GitHubApp:
    app_id: str
    slug: str
    private_key: str = field(repr=False)
    client_id: str = ""
    client_secret: str = field(default="", repr=False)

    def install_url(self, state: str) -> str:
        """The App's installation page; GitHub sends the browser back to the App's setup
        URL with `installation_id`, `code` and this `state`."""
        query = urllib.parse.urlencode({"state": state})
        return (
            f"https://{OAUTH_HOST}/apps/{urllib.parse.quote(self.slug)}/installations/new?{query}"
        )

    def jwt(self, now: float | None = None) -> str:
        """The App's own token: RS256, issued a minute back, valid 9 minutes."""
        moment = int(time.time() if now is None else now)
        header = {"alg": "RS256", "typ": "JWT"}
        payload = {"iat": moment - 60, "exp": moment + JWT_SECONDS, "iss": self.app_id}
        signing_input = f"{_b64(header)}.{_b64(payload)}".encode()
        key = _load_key(self.private_key)
        signature = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        return signing_input.decode() + "." + b64url.encode(signature)

    @property
    def source(self) -> str:
        """The budget of the App's own calls with its JWT (§11.4): one per App, as the forge
        keeps one limit per App for them. A JWT is signed anew for every call, so its digest
        would name a new budget each time; this one is the digest of the App's id under a
        prefix (`forge.app_source_of`) that no `source_of` of any credential has. It is not the
        budget of any installation token, so a spent JWT budget holds no probe read."""
        return forge.app_source_of(self.app_id)

    @staticmethod
    def user(token: str) -> Any | None:
        """`GET /user` with a user's token (an OAuth user token, an owner's fine-grained
        token), against that token's own budget (`forge.source_of`); None for a `404`."""
        return _call("/user", token, forge.source_of(token))

    # --- the App's reads (with its JWT) --------------------------------------------------

    def installation(self, installation_id: int) -> dict[str, Any] | None:
        """The installation as the forge has it: `{id, account: {id, login, type},
        repository_selection, suspended}`; None when it is not there. An answer without a
        numeric `id` and `account.id`, or without a non-empty `account.login` and
        `account.type`, is no answer (`ForgeUnavailableError`): the account check and the
        owner check compare these, and a missing one must never read as a match or a "no"."""
        found = _call(f"/app/installations/{installation_id}", self.jwt(), self.source)
        if found is None:
            return None
        account = found.get("account") if isinstance(found, dict) else None
        if (
            not isinstance(account, dict)
            or not is_id(found.get("id"))
            or not is_id(account.get("id"))
            or not is_name(account.get("login"))
            or not is_name(account.get("type"))
        ):
            raise forge.ForgeUnavailableError("the forge answered an installation of no shape")
        return {
            "id": found["id"],
            "account": {"id": account["id"], "login": account["login"], "type": account["type"]},
            "repository_selection": found.get("repository_selection"),
            "suspended": found.get("suspended_at") is not None,
        }

    def installation_of(self, repository: str) -> int | None:
        """The App's installation that includes `owner/name`, or None (§11.4: the only
        one ever tried for that repository)."""
        found = _call(f"/repos/{repository}/installation", self.jwt(), self.source)
        if found is None:
            return None
        if not isinstance(found, dict) or not is_id(found.get("id")):
            raise forge.ForgeUnavailableError("the forge answered an installation of no shape")
        installation_id: int = found["id"]
        return installation_id

    # --- the user who installed it (OAuth, once per link) --------------------------------

    def user_of_code(self, code: str, organisation: str | None = None) -> dict[str, Any]:
        """Exchange the OAuth `code` for a user token, read that user, discard the token:
        `{id, login}` (§11.4). The token is used for this one check and never stored.

        With `organisation` (the login of an installation's forge organisation) the same token
        also reads the user's own membership in it (`GET /user/memberships/orgs/{login}`), as
        `membership`: the forge's answer as `membership_of` gives it, or None for a `404` (no
        membership: an outside collaborator, a stranger). Any other refusal of that read, a
        missing permission and a spent budget included, is `ForgeUnavailableError`: no
        answer, never a "no"."""
        body = urllib.parse.urlencode(
            {"client_id": self.client_id, "client_secret": self.client_secret, "code": code}
        ).encode()
        answer = forge.request(
            "/login/oauth/access_token",
            host=OAUTH_HOST,
            authorization=None,
            # No read of the API, but a call of the App's client all the same: a budget of
            # its own, which a refusal naming a wait holds as any other source's.
            source=forge.oauth_source_of(self.client_id),
            data=body,
            accept="application/json",
        )
        token = answer.get("access_token") if isinstance(answer, dict) else None
        if not isinstance(token, str) or not token:
            raise forge.ForgeUnavailableError("the forge exchanged no user token")
        try:
            user = GitHubApp.user(token)
            if not isinstance(user, dict) or not is_id(user.get("id")):
                raise forge.ForgeUnavailableError("the forge answered no user")
            if not is_name(user.get("login")):
                raise forge.ForgeUnavailableError("the forge answered a user of no shape")
            found: dict[str, Any] = {"id": user["id"], "login": user["login"]}
            if organisation is not None:
                path = f"/user/memberships/orgs/{urllib.parse.quote(organisation, safe='')}"
                found["membership"] = membership_of(_call(path, token, forge.source_of(token)))
        finally:
            del token
        return found

    # --- the owner check of a link on a forge organisation (with an installation token) ---

    def user_login(self, installation_token: str, user_id: int) -> str | None:
        """The forge user's current login by their id (`GET /user/{id}`), None for a `404`."""
        found = _call(
            f"/user/{int(user_id)}", installation_token, forge.source_of(installation_token)
        )
        if found is None:
            return None
        if not isinstance(found, dict) or not is_name(found.get("login")):
            # an empty login would cut the membership's path short and read as a `404`, a "no"
            raise forge.ForgeUnavailableError("the forge answered a user of no shape")
        login: str = found["login"]
        return login

    def org_membership(
        self, installation_token: str, organisation: str, username: str
    ) -> dict[str, Any] | None:
        """`GET /orgs/{organisation}/memberships/{username}`, as `membership_of` gives it;
        None for a `404`."""
        org = urllib.parse.quote(organisation, safe="")
        user = urllib.parse.quote(username, safe="")
        return membership_of(
            _call(
                f"/orgs/{org}/memberships/{user}",
                installation_token,
                forge.source_of(installation_token),
            )
        )

    # --- installation tokens (memory only) -----------------------------------------------

    def token(self, installation_id: int, keep: bool = True) -> str:
        """An installation token, minted when none is held or the held one expires within
        TOKEN_MARGIN. A mint the forge refuses because the installation was suspended or
        removed is `InstallationGoneError`. `keep=False` mints one that is neither taken from
        nor put into the held tokens: the owner check of a link that serves nothing uses it for
        its own reads alone (§11.4)."""
        key = (self.app_id, installation_id)
        with _tokens_lock:
            held = _tokens.get(key) if keep else None
            if held is not None and held[1] - time.time() > TOKEN_MARGIN:
                return held[0]
            refused = _refused.get(key)
            # What a forget during the mint (a relink, a status change) leaves to be kept: the
            # answer of a mint asked before it is not.
            generation = _generation(key)
        if refused is not None and time.monotonic() < refused[0]:
            raise _replayed(refused[1], refused[2])  # nothing is sent
        try:
            minted = _call(
                f"/app/installations/{installation_id}/access_tokens",
                self.jwt(),
                self.source,
                post=True,
            )
        except forge.ForgeUnavailableError as error:
            if error.status == 403 and not error.rate_limited:
                _refuse(key, generation, "suspended", 403)
                raise InstallationGoneError("suspended") from None
            if error.status is not None and not error.rate_limited:
                _refuse(key, generation, None, error.status)  # a refusal the forge answered
            raise
        if minted is None:
            _refuse(key, generation, "removed", 404)
            raise InstallationGoneError("removed")
        token = minted.get("token") if isinstance(minted, dict) else None
        expires = _expiry(minted.get("expires_at")) if isinstance(minted, dict) else None
        if not isinstance(token, str) or expires is None:
            raise forge.ForgeUnavailableError("the forge minted no installation token")
        with _tokens_lock:
            if _generation(key) == generation:
                _refused.pop(key, None)  # a lapsed refusal: the forge mints again
                if keep:
                    _tokens[key] = (token, expires)
        return token

    def repositories(self, installation_id: int, limit: int = 100) -> list[str]:
        """At most `limit` full names the installation covers, read with its token."""
        token = self.token(installation_id)
        found = _call(f"/installation/repositories?per_page={limit}", token, forge.source_of(token))
        repos = found.get("repositories") if isinstance(found, dict) else None
        if not isinstance(repos, list):
            return []
        return [r["full_name"] for r in repos if isinstance(r, dict) and "full_name" in r][:limit]


# (app id, installation id) -> (token, when it expires as a Unix time); never stored
_tokens: dict[tuple[str, int], tuple[str, float]] = {}
_tokens_lock = threading.Lock()


def membership_of(found: Any) -> dict[str, Any] | None:
    """A forge membership in an organisation as the owner check reads it: `{state, role,
    organization_id, user_id}`, None for none (a `404`). An answer of another shape is no
    answer (`ForgeUnavailableError`), never a "no": `state` and `role` non-empty strings,
    `organization.id` and `user.id` numbers (a JSON `true` is none)."""
    if found is None:
        return None
    organization = found.get("organization") if isinstance(found, dict) else None
    user = found.get("user") if isinstance(found, dict) else None
    if (
        not isinstance(organization, dict)
        or not isinstance(user, dict)
        or not is_name(found.get("state"))
        or not is_name(found.get("role"))
        or not is_id(organization.get("id"))
        or not is_id(user.get("id"))
    ):
        raise forge.ForgeUnavailableError("the forge answered a membership of no shape")
    return {
        "state": found["state"],
        "role": found["role"],
        "organization_id": organization["id"],
        "user_id": user["id"],
    }


def is_id(value: Any) -> bool:
    """Whether a forge id is one: an integer, and not a JSON `true` or `false`."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_name(value: Any) -> bool:
    """Whether a forge name is one: a string with something in it."""
    return isinstance(value, str) and value != ""


# (app id, installation id) -> (until, monotonic; the installation's state or None; the status):
# a mint the forge refused, answered again from here until `until` without a call, so a link
# whose mint is refused is not minted for on every request. Only an answered refusal is kept,
# never a spent budget (which the budget holds itself) or no answer at all. A relink and every
# other forget of the installation's tokens drop it.
_refused: dict[tuple[str, int], tuple[float, str | None, int]] = {}
REFUSED_SECONDS = 60.0
REFUSED_KEPT = 4096

# How often each installation's tokens were forgotten, and an epoch that `forget_all_tokens`
# and a dropped count raise: a mint keeps its answer only if neither changed while it ran
# (`_generation`). At most REFUSED_KEPT counts; dropping one raises the epoch, so no mint in
# flight can take the dropped count's 0 for its own.
_forgets: dict[tuple[str, int], int] = {}
_epoch = 0


def _generation(key: tuple[str, int]) -> tuple[int, int]:
    """Under `_tokens_lock`."""
    return _epoch, _forgets.get(key, 0)


def _forgot(key: tuple[str, int]) -> None:
    """Under `_tokens_lock`: a forget of `key`'s tokens, so a mint in flight keeps nothing."""
    global _epoch
    _forgets[key] = _forgets.pop(key, 0) + 1
    while len(_forgets) > REFUSED_KEPT:
        _forgets.pop(next(iter(_forgets)))
        _epoch += 1


def _refuse(
    key: tuple[str, int], generation: tuple[int, int], state: str | None, status: int
) -> None:
    """Keep a refused mint, unless the installation's tokens were forgotten since it was
    asked (`generation`). A key kept already is replaced and moves to the end; only a new key
    can push one out at REFUSED_KEPT, the lapsed ones first."""
    now = time.monotonic()
    with _tokens_lock:
        if _generation(key) != generation:
            return  # a relink or a status change came during the mint: it asks again
        if _refused.pop(key, None) is None and len(_refused) >= REFUSED_KEPT:
            for old in [k for k, v in _refused.items() if v[0] <= now]:
                del _refused[old]
            if len(_refused) >= REFUSED_KEPT:
                _refused.pop(next(iter(_refused)))
        _refused[key] = (now + REFUSED_SECONDS, state, status)


def _replayed(state: str | None, status: int) -> forge.ForgeUnavailableError:
    """The refusal a kept mint gives, as the forge gave it."""
    if state is not None:
        return InstallationGoneError(state)
    return forge.ForgeUnavailableError(f"the forge answered {status}", status)


def drop_token(app_id: str, installation_id: int) -> None:
    """The held token only, so the next read mints anew; a refused mint kept for the
    installation stays (a due retry of a suspended link, which mints only if no refusal is
    kept)."""
    with _tokens_lock:
        _tokens.pop((app_id, installation_id), None)


def forget_token(app_id: str, installation_id: int) -> None:
    """Everything kept for the installation, the held token and a refused mint, and a mint in
    flight keeps nothing: a relink, an unlink, a replacement, a change of the link's status."""
    with _tokens_lock:
        _tokens.pop((app_id, installation_id), None)
        _refused.pop((app_id, installation_id), None)
        _forgot((app_id, installation_id))


def forget_refusal(app_id: str, installation_id: int) -> None:
    """A change of the installation's link's status: a refused mint kept before it, or one in
    flight, is not answered from any more; a held token stays."""
    with _tokens_lock:
        _refused.pop((app_id, installation_id), None)
        _forgot((app_id, installation_id))


def forget_all_tokens() -> None:
    global _epoch
    with _tokens_lock:
        _tokens.clear()
        _refused.clear()
        _forgets.clear()  # the epoch's step keeps every mint in flight from keeping its answer
        _epoch += 1


def parse(env: dict[str, str]) -> GitHubApp | None:
    """The five settings, all or none; a partial set, a slug that is no slug (lower-case
    letters, digits and `-`, not the App's URL) or a key that is no RSA private key stops
    the hub (`AppConfigError`, naming settings only, never a value)."""
    values = {name: env.get(name, "").strip() for name in SETTINGS}
    given = [name for name, value in values.items() if value]
    if not given:
        return None
    missing = [name for name in SETTINGS if not values[name]]
    if missing:
        raise AppConfigError(
            "the GitHub App needs all five settings or none; missing: " + ", ".join(missing)
        )
    # The raw value, not the stripped one: a slug padded with spaces or ending in a newline
    # is no slug either (A3107); a value of whitespace only already counts as missing above.
    if SLUG.fullmatch(env["MAITY_FORGE_GITHUB_APP_SLUG"]) is None:
        raise AppConfigError(
            "MAITY_FORGE_GITHUB_APP_SLUG is no GitHub App slug (lower-case letters, digits and -)"
        )
    key = values["MAITY_FORGE_GITHUB_APP_PRIVATE_KEY"].replace("\\n", "\n").strip()
    try:
        _load_key(key)
    except (ValueError, TypeError):
        raise AppConfigError("MAITY_FORGE_GITHUB_APP_PRIVATE_KEY is no RSA private key") from None
    return GitHubApp(
        app_id=values["MAITY_FORGE_GITHUB_APP_ID"],
        slug=values["MAITY_FORGE_GITHUB_APP_SLUG"],
        private_key=key,
        client_id=values["MAITY_FORGE_GITHUB_APP_CLIENT_ID"],
        client_secret=values["MAITY_FORGE_GITHUB_APP_CLIENT_SECRET"],
    )


def _load_key(pem: str) -> rsa.RSAPrivateKey:
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("not an RSA key")
    return key


def _b64(value: dict[str, Any]) -> str:
    raw = json.dumps(value, separators=(",", ":")).encode()
    return b64url.encode(raw)


def _expiry(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _call(path: str, token: str, source: str, post: bool = False) -> Any | None:
    """A call on the forge API with `token` as the bearer, counted against `source` (§11.4);
    None for a 404. Through `forge.request`, the hub's one transport."""
    forge.repository_checked(path)
    return forge.request(
        path,
        authorization=f"Bearer {token}",
        source=source,
        data=b"" if post else None,
        method="POST" if post else "GET",
    )
