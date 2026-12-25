"""What the hub asks a sign-in provider, and what it believes of the answer (docs/api.md §2.11.2).

- **GitHub** (`github.com`, `api.github.com`): the code exchanged with the PKCE verifier at
  `https://github.com/login/oauth/access_token` (`Accept: application/json`), then `GET /user`
  and `GET /user/emails` with the token. Through `forge.request`, the one transport to GitHub
  (hub/context/probe.md ca19bd24): no redirect followed, 10 seconds, the body capped, a failure
  never in GitHub's words. None of these calls counts against a budget source (hub/context/auth.md).
- **GitLab** (`gitlab.com` only): OpenID Connect. The discovery document at
  `https://gitlab.com/.well-known/openid-configuration`, its issuer and endpoints pinned to
  `gitlab.com`, the code exchanged at its `token_endpoint`, and the ID token's RS256 signature
  verified with the key its `kid` names before any claim is read. Through `outbound.read` (§11.1),
  with `gitlab.com` the only host and no redirect followed.

Every refusal is `Unavailable` (the page's `503 provider_unavailable`), except GitHub's
`bad_verification_code` (`Dead`, the dead-flow page). Neither carries the provider's text. The
token, the ID token and every answer body stay in this module's locals: nothing here logs,
stores or returns them, and the token is dropped when `identify` returns.
"""

from __future__ import annotations

import binascii
import hmac
import json
import logging
import math
import re
import threading
import time
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey, RSAPublicNumbers

from maity_hub import b64url, clock, forge, outbound
from maity_hub.auth import oauth_flows
from maity_hub.config import ProviderClient
from maity_hub.mail import address as addresses

log = logging.getLogger(__name__)

GITHUB_AUTHORIZE = "https://github.com/login/oauth/authorize"
GITHUB_SCOPE = "user:email"
GITLAB = "gitlab.com"
GITLAB_ISSUER = "https://gitlab.com"
GITLAB_DISCOVERY = "https://gitlab.com/.well-known/openid-configuration"
# The authorization endpoint the browser is sent to, pinned: `start` asks gitlab.com nothing
# (hub/context/auth.md).
GITLAB_AUTHORIZE = "https://gitlab.com/oauth/authorize"
GITLAB_SCOPE = "openid email profile"
# What the hub reads of an answer at most: a token answer, a discovery document or a key set.
ANSWER_CAP = 256 * 1024
KEYS_SECONDS = 3600.0  # the keys are kept at most an hour
REREAD_SECONDS = 300.0  # a `kid` not kept reads them again at most once every 5 minutes
SKEW = 60  # seconds an `iat` or `nbf` may be ahead of the hub's clock
TOKEN_AGE = 600  # seconds an `iat` may be old
NAME_MAX = 255  # a provider user id or login name the hub keeps
RSA_BITS = (2048, 8192)  # the sizes of an RS256 key the hub verifies with
GITHUB_ID_MAX = 2**63 - 1  # a GitHub user id past a signed 64-bit integer is no id
# A domain no mail reaches: GitHub's private addresses (§2.11.2, "The address").
GITHUB_NOREPLY = "users.noreply.github.com"
_PART = re.compile(r"[A-Za-z0-9_-]*")
_REFUSED_HEADERS = ("jku", "jwk", "x5u", "x5c", "crit")


class Unavailable(Exception):
    """The provider did not answer, refused, or answered one of no shape: `503
    provider_unavailable`, nothing created."""


class Dead(Exception):
    """GitHub refused the code as `bad_verification_code`: the dead-flow page."""


@dataclass(frozen=True)
class Identity:
    """Who the provider says signed in: the immutable user id, the login name (only shown),
    and the verified address it reports, or None when it has no usable one."""

    provider: str
    user_id: str = ""
    login: str = ""
    address: str | None = None


def redirect_uri(public_url: str, provider: str) -> str:
    """The callback URL the operator registers, exactly; never derived from a request
    (§2.11.1)."""
    return f"{public_url.rstrip('/')}/api/v1/auth/oauth/{provider}/callback"


def authorize_url(
    provider: str, client: ProviderClient, public_url: str, flow: oauth_flows.Started
) -> str:
    """Where `start` sends the browser: the provider's authorization endpoint with the client,
    the callback, the scope, `state`, the PKCE S256 challenge and, for GitLab, the `nonce`."""
    query = {
        "client_id": client.client_id,
        "redirect_uri": redirect_uri(public_url, provider),
        "state": flow.state,
        "code_challenge": oauth_flows.challenge(flow.verifier),
        "code_challenge_method": "S256",
    }
    if provider == "github":
        return f"{GITHUB_AUTHORIZE}?{urllib.parse.urlencode({**query, 'scope': GITHUB_SCOPE})}"
    gitlab = {**query, "response_type": "code", "scope": GITLAB_SCOPE, "nonce": flow.nonce}
    return f"{GITLAB_AUTHORIZE}?{urllib.parse.urlencode(gitlab)}"


def usable_address(value: object) -> str | None:
    """A reported address as §18.4 takes it (trimmed, the syntax, compared lower-cased), or
    None: one that fails, and a GitHub `noreply` address, is no verified address (§2.11.2)."""
    if not isinstance(value, str) or not addresses.valid(value.strip()):
        return None
    found = addresses.normalized(value)
    domain = found.rpartition("@")[2]
    if domain == GITHUB_NOREPLY or domain.endswith("." + GITHUB_NOREPLY):
        return None
    return found


def _name(value: object) -> str | None:
    """A non-empty JSON string of at most `NAME_MAX` characters that UTF-8 can hold, else
    None: JSON may carry a lone surrogate (`"\\ud800"`), which no database column takes."""
    if not isinstance(value, str) or not 0 < len(value) <= NAME_MAX:
        return None
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return None
    # No control character (NUL fails on PostgreSQL) and no space around it (MariaDB's PAD
    # SPACE compares `a ` equal to `a`): a provider's ids and login names have neither.
    if value != value.strip() or any(unicodedata.category(c) == "Cc" for c in value):
        return None
    return value


@contextmanager
def _readable() -> Iterator[None]:
    """Any error while the parts of a provider's token are read refuses the token as
    `Unavailable` (§2.11.2), never a 500 past the callback's handling; the error's type alone
    is logged, never the token or its text."""
    try:
        yield
    except Unavailable:
        raise
    except Exception as error:  # noqa: BLE001 - whatever a malformed token raises
        log.warning("a sign-in provider's token could not be read: %s", type(error).__name__)
        raise Unavailable("the token could not be read") from None


def identify(
    provider: str,
    client: ProviderClient,
    public_url: str,
    *,
    code: str,
    verifier: str,
    nonce: str | None,
) -> Identity:
    """Exchange `code` with the flow's verifier and read who signed in (§2.11.2)."""
    redirect = redirect_uri(public_url, provider)
    if provider == "github":
        return _github(client, code, verifier, redirect)
    if nonce is None:
        raise Unavailable("a GitLab flow without its nonce")
    return _gitlab(client, code, verifier, redirect, nonce)


# --- GitHub ----------------------------------------------------------------------------------


def _github_call(path: str, **kwargs: Any) -> Any:
    try:
        return forge.request(path, source=None, **kwargs)
    except forge.ForgeUnavailableError:
        raise Unavailable("GitHub did not answer") from None


def _github(client: ProviderClient, code: str, verifier: str, redirect: str) -> Identity:
    body = urllib.parse.urlencode(
        {
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "code": code,
            "redirect_uri": redirect,
            "code_verifier": verifier,
        }
    ).encode("ascii")
    # Only a `200` is an answer (`status=200`: any other status, a 2xx too, is refused by the
    # transport with its body unread); GitHub answers some refusals with 200 and an `error`
    # field, and those count too (§2.11.2).
    answer = _github_call(
        "/login/oauth/access_token",
        authorization=None,
        data=body,
        content_type="application/x-www-form-urlencoded",
        accept="application/json",
        host="github.com",
        method="POST",
        status=200,
    )
    if not isinstance(answer, dict):
        raise Unavailable("GitHub's token answer has no shape")
    if "error" in answer:
        if answer["error"] == "bad_verification_code":
            raise Dead("the code is no longer good")
        raise Unavailable("GitHub refused the code")
    token = answer.get("access_token")
    if not isinstance(token, str) or not token:
        raise Unavailable("GitHub's token answer has no token")
    authorization = f"Bearer {token}"
    user = _github_call("/user", authorization=authorization)
    if not isinstance(user, dict):
        raise Unavailable("GitHub's user has no shape")
    user_id = user.get("id")
    # A JSON integer greater than 0: never a boolean (an `int` in Python), a string or a float.
    # And no larger than a signed 64-bit integer: GitHub's ids are, and the column holds 255.
    if type(user_id) is not int or not 0 < user_id <= GITHUB_ID_MAX:
        raise Unavailable("GitHub's user id is no positive integer")
    login = _name(user.get("login"))
    if login is None:
        raise Unavailable("GitHub's login is no name")
    emails = _github_call("/user/emails", authorization=authorization)
    if not isinstance(emails, list):
        raise Unavailable("GitHub's addresses are no list")
    found = None
    for entry in emails:
        # Both exactly the JSON value `true`: `1` or `"true"` is not.
        if (
            isinstance(entry, dict)
            and entry.get("primary") is True
            and entry.get("verified") is True
        ):
            found = usable_address(entry.get("email"))
            break
    return Identity("github", str(user_id), login, found)


# --- GitLab ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Keys:
    read_at: float  # `monotonic()` when the keys were read
    token_endpoint: str
    keys: dict[str, dict[str, Any]]


_lock = threading.Lock()  # guards `_kept` and `_attempted`; no I/O while held
_reading = threading.Lock()  # one read of the keys at a time; a waiting caller takes its result
_kept: _Keys | None = None
_attempted: float | None = None  # `monotonic()` of the last read begun, failed ones included


def monotonic() -> float:
    """The clock of the kept keys; a test moves it."""
    return time.monotonic()


def forget_keys() -> None:
    """Drop the kept discovery and keys, and the last attempt (in tests)."""
    global _kept, _attempted
    with _lock:
        _kept = None
        _attempted = None


def _gitlab_json(url: str, *, body: bytes | None = None) -> Any:
    """One read of `gitlab.com` under §11.1: `https` on 443, `gitlab.com` the only host, no
    redirect; anything but a `200` with JSON is `Unavailable`."""
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        answer = outbound.read(
            url,
            cap=ANSWER_CAP,
            method="POST" if body is not None else "GET",
            headers=headers,
            body=body,
            host=GITLAB,
            redirects=0,
        )
    except outbound.Refused:
        raise Unavailable("gitlab.com did not answer") from None
    if answer.status != 200:
        raise Unavailable("gitlab.com refused")
    try:
        return json.loads(answer.body, parse_constant=_no_constant, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise Unavailable("gitlab.com's answer is no JSON") from None


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is no JSON value")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object whose names are unique (RFC 7515 §4, RFC 8259 §4): one that names a key
    twice is no answer, since which value counts would be the parser's choice."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a JSON object names a key twice")
    return found


def _on_gitlab(value: object) -> bool:
    """An `https` URL on `gitlab.com`, port 443, with no user part."""
    if not isinstance(value, str):
        return False
    try:
        parts = urllib.parse.urlsplit(value)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == GITLAB
        and port in (None, 443)
        and parts.username is None
        and parts.password is None
    )


def _read_keys() -> _Keys:
    """The discovery document and the key set it names, read now and kept."""
    global _kept
    found = _gitlab_json(GITLAB_DISCOVERY)
    if (
        not isinstance(found, dict)
        or found.get("issuer") != GITLAB_ISSUER
        or not _on_gitlab(found.get("token_endpoint"))
        or not _on_gitlab(found.get("jwks_uri"))
    ):
        raise Unavailable("gitlab.com's discovery document is not gitlab.com's")
    key_set = _gitlab_json(found["jwks_uri"])
    listed = key_set.get("keys") if isinstance(key_set, dict) else None
    if not isinstance(listed, list):
        raise Unavailable("gitlab.com's key set has no keys")
    read = _Keys(monotonic(), found["token_endpoint"], _signing_keys(listed))
    with _lock:
        _kept = read
    return read


def _signing_keys(listed: list[Any]) -> dict[str, dict[str, Any]]:
    """The set's RSA keys that may verify an RS256 signature, by `kid` (§2.11.2): `kty` `RSA`,
    `use` `sig` or absent, and, where the key names them, `alg` `RS256` and `key_ops` holding
    `verify` (RFC 7517 §4.3, §4.4). A `kid` that is empty, or that two entries share, names no
    key: which one it meant is not known."""
    keys: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    shared: set[str] = set()
    for key in listed:
        if not isinstance(key, dict):
            continue
        kid, ops = key.get("kid"), key.get("key_ops")
        if not isinstance(kid, str) or not kid:
            continue
        if kid in seen:
            shared.add(kid)
            continue
        seen.add(kid)
        if (
            key.get("kty") == "RSA"
            and key.get("use", "sig") == "sig"
            and key.get("alg", "RS256") == "RS256"
            # Absent, or there and a list with `verify`: a present `null` is no list.
            and ("key_ops" not in key or (isinstance(ops, list) and "verify" in ops))
        ):
            keys[kid] = key
    return {kid: key for kid, key in keys.items() if kid not in shared}


def _fresh(kept: _Keys | None, now: float) -> bool:
    return kept is not None and now - kept.read_at < KEYS_SECONDS


def _keys() -> _Keys:
    """The kept keys while they are younger than an hour, else read again (`_refresh`)."""
    with _lock:
        kept = _kept
    if kept is not None and _fresh(kept, monotonic()):
        return kept
    return _refresh(None)


def _key_for(kid: str) -> dict[str, Any] | None:
    """The kept key `kid` names; one not kept reads the keys again, at most once every 5
    minutes (§2.11.2, `_refresh`)."""
    kept = _keys()
    if kid in kept.keys:
        return kept.keys[kid]
    return _refresh(kid).keys.get(kid)


def _refresh(kid: str | None) -> _Keys:
    """Read the keys again, at most once every `REREAD_SECONDS` counted from the last read
    begun, a failed one included. The attempt is taken under `_lock` before any request, and
    `_reading` lets one read run at a time: a caller that waited for it takes what it brought.
    Without a read, the kept keys while they are fresh, else `Unavailable`."""
    global _attempted
    with _reading:
        with _lock:
            kept, now = _kept, monotonic()
            if _fresh(kept, now) and kept is not None and (kid is None or kid in kept.keys):
                return kept  # another caller's read, while this one waited, brought it
            if _attempted is not None and now - _attempted < REREAD_SECONDS:
                if kept is not None and _fresh(kept, now):
                    return kept
                raise Unavailable("gitlab.com's keys were asked for moments ago")
            _attempted = now
        return _read_keys()


def _gitlab(
    client: ProviderClient, code: str, verifier: str, redirect: str, nonce: str
) -> Identity:
    endpoint = _keys().token_endpoint
    body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect,
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "code_verifier": verifier,
        }
    ).encode("ascii")
    answer = _gitlab_json(endpoint, body=body)
    id_token = answer.get("id_token") if isinstance(answer, dict) else None
    if not isinstance(id_token, str):
        raise Unavailable("gitlab.com's token answer has no ID token")
    claims = verify_id_token(
        id_token, client_id=client.client_id, nonce=nonce, key_for=_key_for, now=clock.now()
    )
    with _readable():
        login = _name(claims.get("nickname"))
        if login is None:
            raise Unavailable("the ID token's nickname is no name")
        # The address counts only with `email_verified` exactly the JSON value `true` (§2.11.2).
        verified = claims.get("email_verified") is True
        found = usable_address(claims.get("email")) if verified else None
        return Identity("gitlab", claims["sub"], login, found)


# --- the ID token ----------------------------------------------------------------------------


def _part(text: str) -> bytes:
    """One base64url part of a compact JWS, without padding: only the URL-safe alphabet, so
    `b64url.decode`'s leniency (another alphabet, discarded characters) never applies."""
    if not _PART.fullmatch(text) or len(text) % 4 == 1:
        raise Unavailable("a part of the ID token is no base64url")
    try:
        return b64url.decode(text)
    except (binascii.Error, ValueError):
        raise Unavailable("a part of the ID token is no base64url") from None


def _object(raw: bytes) -> dict[str, Any]:
    try:
        found = json.loads(
            raw.decode("utf-8"), parse_constant=_no_constant, object_pairs_hook=_unique
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Unavailable("a part of the ID token is no JSON") from None
    if not isinstance(found, dict):
        raise Unavailable("a part of the ID token is no JSON object")
    return found


def _rsa(jwk: dict[str, Any]) -> RSAPublicKey:
    n, e = jwk.get("n"), jwk.get("e")
    if not isinstance(n, str) or not isinstance(e, str):
        raise Unavailable("the key has no RSA numbers")
    try:
        numbers = RSAPublicNumbers(int.from_bytes(_part(e), "big"), int.from_bytes(_part(n), "big"))
        public = numbers.public_key()
    except ValueError:
        raise Unavailable("the key is no RSA key") from None
    # RS256 with a key of 2048 bits at least (RFC 7518 §3.3), and no key past 8192.
    if not RSA_BITS[0] <= public.key_size <= RSA_BITS[1]:
        raise Unavailable("the key's size is outside what RS256 takes")
    return public


def _number(value: object) -> float | None:
    """A JSON number that is finite, never a boolean, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        found = float(value)  # an integer past a float's range raises OverflowError
    except OverflowError:
        return None
    return found if math.isfinite(found) else None


def verify_id_token(
    token: str,
    *,
    client_id: str,
    nonce: str,
    key_for: Callable[[str], dict[str, Any] | None],
    now: Any,
) -> dict[str, Any]:
    """The claims of a GitLab ID token, after every check of §2.11.2, or `Unavailable`.

    The header is read first, only to choose the key: `alg` exactly `RS256`, a `kid`, and none
    of `jku`, `jwk`, `x5u`, `x5c` and `crit`, so no key or URL in the token is followed. The
    signature is verified with exactly that key before the claims are decoded at all; only
    then are `iss`, `aud`, `azp`, `exp`, `nbf`, `iat`, `nonce` and `sub` checked."""
    with _readable():
        parts = token.split(".")
        if len(parts) != 3 or not token.isascii():
            raise Unavailable("the ID token is no compact JWS")
        header = _object(_part(parts[0]))
        if header.get("alg") != "RS256":
            raise Unavailable("the ID token is not RS256")
        if any(name in header for name in _REFUSED_HEADERS):
            raise Unavailable("the ID token names a key or an extension")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise Unavailable("the ID token names no key")
    jwk = key_for(kid)  # outside: a read of gitlab.com, with refusals of its own
    if jwk is None:
        raise Unavailable("the ID token's key is not gitlab.com's")
    with _readable():
        public = _rsa(jwk)
        signature = _part(parts[2])
        try:
            public.verify(
                signature,
                f"{parts[0]}.{parts[1]}".encode("ascii"),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
        except InvalidSignature:
            raise Unavailable("the ID token's signature does not verify") from None
        claims = decode_claims(parts[1])  # only now: nothing of an unverified token is read
        _check_claims(claims, client_id=client_id, nonce=nonce, now=now.timestamp())
        return claims


def decode_claims(text: str) -> dict[str, Any]:
    """The claims of a verified token (a seam the tests watch: it runs after the signature)."""
    return _object(_part(text))


def _check_claims(claims: dict[str, Any], *, client_id: str, nonce: str, now: float) -> None:
    if claims.get("iss") != GITLAB_ISSUER:
        raise Unavailable("the ID token's issuer is not gitlab.com")
    audience = claims.get("aud")
    if isinstance(audience, str):
        if audience != client_id:
            raise Unavailable("the ID token is for another client")
    elif isinstance(audience, list) and all(isinstance(a, str) for a in audience):
        if client_id not in audience:
            raise Unavailable("the ID token is for another client")
        if len(audience) > 1 and claims.get("azp") != client_id:
            raise Unavailable("the ID token's azp is another client")
    else:
        raise Unavailable("the ID token has no audience")
    # An `azp` that is there is the client's, whatever the audience (OIDC Core §3.1.3.7, 5).
    if "azp" in claims and claims["azp"] != client_id:
        raise Unavailable("the ID token's azp is another client")
    expires = _number(claims.get("exp"))
    if expires is None or expires <= now:
        raise Unavailable("the ID token has expired")
    if "nbf" in claims:
        not_before = _number(claims["nbf"])
        if not_before is None or not_before > now + SKEW:
            raise Unavailable("the ID token is not valid yet")
    issued = _number(claims.get("iat"))
    if issued is None or issued > now + SKEW or issued < now - TOKEN_AGE:
        raise Unavailable("the ID token was issued too far from now")
    given = claims.get("nonce")
    # The flow's nonce is ASCII (`secrets.token_urlsafe`); anything else, a lone surrogate
    # included, is no match and is never encoded.
    if (
        not isinstance(given, str)
        or not given.isascii()
        or not hmac.compare_digest(given.encode("ascii"), nonce.encode("ascii"))
    ):
        raise Unavailable("the ID token's nonce is not the flow's")
    if _name(claims.get("sub")) is None:
        raise Unavailable("the ID token names no subject")
