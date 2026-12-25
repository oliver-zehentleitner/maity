"""`secretbox` (docs/api.md §16.2, §17.4): AES-256-GCM with a random 96-bit nonce in front of
the ciphertext and the field as associated data, the one place the hub seals with it. A
value sealed earlier must keep opening: the fixtures below are fixed bytes, not made at run
time."""

from __future__ import annotations

import base64
import json
import os

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Engine

from maity_hub import b64url, secretbox
from maity_hub.notifications import positions

KEY = bytes(range(32))
FIELD = "fixture.field"
PLAINTEXT = b"sealed before the change"

# Made once, before the notification positions sealed through `secretbox`, with the code of
# that time: `secretbox.seal(KEY, FIELD, PLAINTEXT)`, base64, and a position the positions
# module issued itself for the human `hum_fixture` under the position key derived from KEY
# (`secretbox.derive(KEY, positions.PURPOSE)`), with the vector below. Each held a random
# nonce, so they are kept as literals: they stand for what is stored or issued already.
SEALED_BEFORE = "MeedRPQDWcvPvqB6ts5yxrKSxU73Xb7GHgRLSCefDXBUsvCa9GNb5cBcO9EMFt4/HBb7Hg=="
POSITION_BEFORE = (
    "8cc92KiYXlYRYI7wsR1iIx-tJTiqEOTfvw_crK3_Zu5mXaaYrKQf0rMHAUCOqEUJYf52igbPFihatVqhk168I9f37_h_"
)
POSITION_HUMAN = "hum_fixture"
POSITION_PROJECTS = {"prj_fixture": 7}
POSITION_ACCOUNT = 3


def test_a_value_sealed_before_still_opens() -> None:
    sealed = base64.b64decode(SEALED_BEFORE)
    assert secretbox.open_sealed(KEY, FIELD, sealed) == PLAINTEXT


def test_a_position_issued_before_still_opens(migrated: Engine) -> None:
    with migrated.connect() as conn:
        found = positions.read(conn, KEY, POSITION_HUMAN, POSITION_BEFORE)
        assert found == positions.Position(POSITION_PROJECTS, POSITION_ACCOUNT)
        assert positions.read(conn, KEY, "hum_other", POSITION_BEFORE) is None


def test_a_position_issued_now_has_the_layout_of_before(migrated: Engine) -> None:
    """The nonce, the ciphertext with its tag, the associated data, the JSON inside and the
    base64url without padding, opened by hand as a reader of the earlier layout would."""
    with migrated.connect() as conn:
        token = positions.issue(
            conn, KEY, POSITION_HUMAN, positions.Position(POSITION_PROJECTS, POSITION_ACCOUNT)
        )
    assert "=" not in token
    raw = b64url.decode(token)
    key = secretbox.derive(KEY, positions.PURPOSE)
    aad = f"{POSITION_HUMAN}|{positions.PURPOSE}".encode()
    plain = AESGCM(key).decrypt(raw[:12], raw[12:], aad)
    body = {"v": positions.VERSION, "p": POSITION_PROJECTS, "a": POSITION_ACCOUNT}
    assert plain == json.dumps(body).encode()


def test_a_short_position_does_not_open(migrated: Engine) -> None:
    with migrated.connect() as conn:
        assert positions.read(conn, KEY, POSITION_HUMAN, b64url.encode(bytes(12))) is None


def test_a_sealed_value_opens_only_with_its_key_and_field() -> None:
    sealed = secretbox.seal(KEY, "a", b"secret")
    again = secretbox.seal(KEY, "a", b"secret")
    assert sealed[: secretbox.NONCE_BYTES] != again[: secretbox.NONCE_BYTES]
    assert sealed != again
    assert secretbox.open_sealed(KEY, "a", sealed) == b"secret"
    for key, name in ((KEY, "b"), (os.urandom(32), "a")):
        with pytest.raises(secretbox.SealedError, match="does not open"):
            secretbox.open_sealed(key, name, sealed)


def test_the_layout_is_nonce_then_ciphertext_and_tag() -> None:
    sealed = secretbox.seal(KEY, FIELD, PLAINTEXT)
    assert len(sealed) == secretbox.NONCE_BYTES + len(PLAINTEXT) + 16
    nonce, rest = sealed[: secretbox.NONCE_BYTES], sealed[secretbox.NONCE_BYTES :]
    assert AESGCM(KEY).decrypt(nonce, rest, FIELD.encode()) == PLAINTEXT


def test_an_empty_plaintext_round_trips() -> None:
    assert secretbox.open_sealed(KEY, FIELD, secretbox.seal(KEY, FIELD, b"")) == b""


@pytest.mark.parametrize("length", [0, 1, secretbox.NONCE_BYTES])
def test_a_value_of_a_nonce_or_less_is_not_a_sealed_value(length: int) -> None:
    with pytest.raises(secretbox.SealedError, match="is not a sealed value"):
        secretbox.open_sealed(KEY, FIELD, bytes(length))


def test_a_value_one_past_the_nonce_does_not_open() -> None:
    with pytest.raises(secretbox.SealedError, match="does not open"):
        secretbox.open_sealed(KEY, FIELD, bytes(secretbox.NONCE_BYTES + 1))


def test_the_error_carries_no_secret_material() -> None:
    sealed = secretbox.seal(KEY, FIELD, PLAINTEXT)
    with pytest.raises(secretbox.SealedError) as caught:
        secretbox.open_sealed(os.urandom(32), FIELD, sealed)
    text = str(caught.value)
    assert PLAINTEXT.decode() not in text and base64.b64encode(KEY).decode() not in text


@pytest.mark.parametrize("value", ["", "   ", "\n"])
def test_an_unset_key_is_none(value: str) -> None:
    assert secretbox.parse_key(value) is None


def test_a_key_of_32_base64_bytes_parses() -> None:
    text = base64.b64encode(KEY).decode()
    assert secretbox.parse_key(text) == KEY
    assert secretbox.parse_key(f"  {text}\n") == KEY


@pytest.mark.parametrize("length", [16, 31, 33, 64])
def test_a_key_of_another_length_is_refused(length: int) -> None:
    text = base64.b64encode(bytes(length)).decode()
    with pytest.raises(ValueError, match="must be 32 bytes") as caught:
        secretbox.parse_key(text, "MAITY_SECRET_KEY_OLD")
    assert "MAITY_SECRET_KEY_OLD" in str(caught.value) and text not in str(caught.value)


def test_a_key_that_is_not_base64_is_refused() -> None:
    with pytest.raises(ValueError, match="MAITY_SECRET_KEY is not base64") as caught:
        secretbox.parse_key("not*base64!")
    assert "not*base64!" not in str(caught.value)
