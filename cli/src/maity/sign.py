"""Request signing, docs/api.md §2.2.

    Authorization: Maity-HMAC <credential_id>
    Maity-Timestamp: <unix seconds>
    Maity-Nonce: <16 random bytes, base64url>
    Maity-Signature: hex(HMAC-SHA256(sha256(<secret>), canonical))
    Maity-On-Request: <request id>      only on a proxy's governance call (§2.3)

The key is the raw 32 bytes of sha256 over the secret's text, the value the hub stores as the
verifier; the secret itself never leaves this process.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass

from maity.state import Secret

SCHEME = "MAITY-HMAC-V1"
# A request id fit for a header: no space or control character can end it early (§2.3).
ON_REQUEST_RE = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)
CREDENTIAL_RE = re.compile(r"^mty1\.([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)$")
# The pattern the hub refuses in any body or query, and revokes a real credential for: with
# no boundary in front, so a credential counts whatever stands right before it, the `n` of a
# JSON `\n` included. ASCII, as the hub's bytes pattern: its `\b` ends a credential before a
# non-ASCII letter (`é`, `ß`, `日`), where a Unicode `\b` would not and the hub would refuse.
CREDENTIAL_IN_TEXT_RE = re.compile(r"mty1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b", re.ASCII)


class CredentialFormatError(Exception):
    """The value is not a credential in the `mty1.<id>.<secret>` format."""


@dataclass(frozen=True, repr=False)
class SigningKey:
    credential_id: str
    _key: bytes

    def __repr__(self) -> str:
        return f"SigningKey({self.credential_id}, <redacted>)"


def is_credential(value: str) -> bool:
    return CREDENTIAL_RE.match(value) is not None


def contains_credential(text: str) -> bool:
    return CREDENTIAL_IN_TEXT_RE.search(text) is not None


def signing_key(credential: Secret) -> SigningKey:
    match = CREDENTIAL_RE.match(credential.reveal())
    if match is None:
        raise CredentialFormatError("the stored credential is not in the mty1.<id>.<secret> format")
    credential_id, secret = match.groups()
    return SigningKey(credential_id, hashlib.sha256(secret.encode("utf-8")).digest())


def encode(text: str) -> str:
    """RFC 3986 encoding as the canonical string expects it: the unreserved characters kept,
    every other byte of the UTF-8 form percent-encoded. For a query key or value here, and
    for one path segment (`hub.segment`), so the path and query agree with what is signed."""
    return urllib.parse.quote(text, safe="-_.~")


def canonical_query(pairs: Sequence[tuple[str, str]]) -> str:
    """Each key and value RFC 3986 encoded, pairs sorted bytewise by the encoded key, repeated
    keys kept in request order (sorted() is stable), `key=` for an empty value."""
    encoded = [(encode(k), encode(v)) for k, v in pairs]
    return "&".join(f"{k}={v}" for k, v in sorted(encoded, key=lambda kv: kv[0]))


def canonical_string(
    method: str,
    path: str,
    query: str,
    timestamp: str,
    nonce: str,
    body: bytes,
    *,
    on_request: str | None = None,
    for_member: str | None = None,
) -> str:
    """The `Maity-On-Request` line, then the `Maity-For` line (`for:` and the member id), each
    only when its header is sent: without both the string is the seven lines every hub and
    CLI already sign (§2.2)."""
    lines = [SCHEME, method.upper(), path, query, timestamp, nonce]
    if on_request is not None:
        lines.append(on_request)
    if for_member is not None:
        lines.append(f"for:{for_member}")
    return "\n".join([*lines, hashlib.sha256(body).hexdigest()])


def new_nonce() -> str:
    return secrets.token_urlsafe(16)


def sign_headers(
    key: SigningKey,
    method: str,
    path: str,
    query: str,
    body: bytes,
    timestamp: int,
    *,
    on_request: str | None = None,
    for_member: str | None = None,
) -> dict[str, str]:
    nonce = new_nonce()
    stamp = str(timestamp)
    canonical = canonical_string(
        method, path, query, stamp, nonce, body, on_request=on_request, for_member=for_member
    )
    signature = hmac.new(key._key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {
        "Authorization": f"Maity-HMAC {key.credential_id}",
        "Maity-Timestamp": stamp,
        "Maity-Nonce": nonce,
        "Maity-Signature": signature,
    }
    if on_request is not None:
        headers["Maity-On-Request"] = on_request
    if for_member is not None:
        headers["Maity-For"] = for_member
    return headers
