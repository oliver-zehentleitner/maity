"""What the CLI takes from a hub's answer besides its body: the ids in the join and pairing
exchanges' headers, and the charset a text answer names (tsk-ax5wn8f3mjfs items 1 and 2); and
which codes of an error's details it prints (tsk-dkz7s83cd16z)."""

from __future__ import annotations

import email.message
import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import fakehub
import pytest

from maity import cli, hub, state
from maity import session as session_module


def test_ids_from_the_join_exchange_s_headers_are_validated(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """An id or project name in the exchange's headers that is not of an id's or name's shape
    is dropped (stored as null), never an error: the code is spent and the credential is
    kept."""
    fake.join_headers = {
        "Maity-Credential-Id": "crd-b-0003/../x",
        "Maity-Member-Id": "agt b",
        "Maity-Project": "Maity Project",
    }
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    code = cli.main(line)
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert code == session_module.EXIT_OK, out
    directory = state.resolve_state_dir()
    saved = state.load_state(directory)
    assert (saved["credential_id"], saved["member_id"], saved["project"]) == (None, None, None)
    assert state.has_credential(directory)
    assert "agt b" not in out and "Maity Project" not in out and "/../x" not in out


def test_the_join_exchange_s_ids_of_the_contract_s_shape_are_kept() -> None:
    message = email.message.Message()
    for name, value in (
        ("Maity-Credential-Id", "crd-b-0003"),
        ("Maity-Member-Id", "agt-ns1q21ry6sfa"),
        ("Maity-Project", "oliver/maity"),
        ("Maity-Runner-Id", "rnr-0002"),
    ):
        message[name] = value
    assert hub._header_id(message, "Maity-Credential-Id") == "crd-b-0003"
    assert hub._header_id(message, "Maity-Member-Id") == "agt-ns1q21ry6sfa"
    assert hub._header_id(message, "Maity-Runner-Id") == "rnr-0002"
    assert hub._header_project(message, "Maity-Project") == "oliver/maity"
    assert hub._header_id(message, "Maity-Missing") is None
    for bad in ("AGT-x", "agt-", "agt-x y", "agt-" + "x" * 65, "x-1", "agt-x\n"):
        assert not hub.HEADER_ID.fullmatch(bad), bad
    for bad in ("a/b/c", "/maity", "Maity", "maity/", "a" * 64):
        assert not hub.HEADER_PROJECT.fullmatch(bad), bad


def test_the_pairing_exchange_drops_an_attached_name_or_id_of_another_shape(
    fake: fakehub.FakeHub,
) -> None:
    fake.pair_headers = {
        "Maity-Runner-Id": "rnr 2",
        "Maity-Attached": "maity, Bad Name, a/b/c, s, oz/shop, o/shop",
    }
    paired = hub.pair_exchange(fake.url, fakehub.PAIR_TOKEN, fakehub.PAIR_CODE)
    assert paired.runner_id is None
    # `s` and `o/shop`: no slug and no handle is one character (the hub's bounds, maity.names).
    assert paired.attached == ["maity", "oz/shop"]
    assert paired.credential_id == fakehub.RUNNER_CREDENTIAL_ID


def _refusal(details: dict[str, Any]) -> urllib.error.HTTPError:
    envelope = {"error": {"code": "forbidden", "message": "not yours", "details": details}}
    body = io.BytesIO(json.dumps(envelope).encode())
    headers = email.message.Message()
    return urllib.error.HTTPError("https://hub.example/x", 403, "Forbidden", headers, body)


def test_an_error_s_reason_and_scope_are_shown_as_codes() -> None:
    error = hub._error_from(_refusal({"reason": "humans_only", "scope": "tasks:admin"}), "claim")
    assert str(error).splitlines() == [
        "claim: forbidden: not yours", "  reason: humans_only", "  needs: tasks:admin"
    ]  # fmt: skip


@pytest.mark.parametrize(
    "details",
    [
        {"reason": "humans_only\n", "scope": "tasks:admin"},
        {"reason": "humans_only", "scope": "tasks:admin\n"},
    ],
)
def test_an_error_s_reason_or_scope_with_a_trailing_newline_is_not_shown(
    details: dict[str, Any],
) -> None:
    """`match` with `$` took it, and the newline went out with the line (tsk-dkz7s83cd16z)."""
    kept = "  reason: humans_only" if details["scope"].endswith("\n") else "  needs: tasks:admin"
    error = hub._error_from(_refusal(details), "claim")
    assert str(error).split("\n") == ["claim: forbidden: not yours", kept]


def test_a_field_s_name_with_a_trailing_newline_is_not_shown() -> None:
    assert hub._field_reasons({"title": "required"}) == "\n  title: required"
    assert hub._field_reasons({"title\n": "required"}) == "\n  (field): required"


def test_a_field_s_reason_with_a_trailing_newline_is_not_shown() -> None:
    assert hub._field_reasons({"title": "required\n"}) == "\n  title: (reason not shown)"


@pytest.mark.parametrize(
    ("charset", "body"),
    [
        ("latin-1", "caf\xe9".encode("latin-1")),
        (None, "caf\xe9".encode()),
        ("x-nope", b"x"),
        ("base64", b"eA=="),
        ("rot13", b"x"),
        ("idna", b"x"),
        ("undefined", b"x"),
    ],
)
def test_an_answer_s_charset_is_used_and_an_unknown_one_is_refused_with_an_error(
    charset: str | None, body: bytes
) -> None:
    """A charset Python does not know is a HubError, not a LookupError out of the decode, and
    so is a codec it knows that is no text encoding (base64, rot13) and a text encoding whose
    decode fails (idna, undefined: a UnicodeError); none named is utf-8."""

    class Answer:
        headers = email.message.Message()

        def read(self) -> bytes:
            return body

    Answer.headers["Content-Type"] = "text/plain" + (f"; charset={charset}" if charset else "")
    if charset in ("x-nope", "base64", "rot13", "idna", "undefined"):
        with pytest.raises(hub.HubError, match=rf"names an unknown charset \({charset}\)"):
            hub._json_or_text(Answer())
        return
    assert hub._json_or_text(Answer()).body == "caf\xe9"


@pytest.mark.parametrize("charset", ["idna", "undefined", "base64"])
def test_the_hub_help_in_a_charset_that_cannot_decode_is_a_clean_error(
    charset: str,
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`maity help --hub` reads the help through `get_text`: a charset it cannot decode in is
    the one error line, not a traceback."""
    monkeypatch.setenv("MAITY_STATE_DIR", str(tmp_path / "no-state"))  # before a join
    fake.help_type = f"text/plain; charset={charset}"
    assert cli.main(["help", "--hub", fake.url]) != session_module.EXIT_OK
    captured = capsys.readouterr()
    assert f"names an unknown charset ({charset})" in captured.err
    assert "Traceback" not in captured.out + captured.err


@pytest.mark.parametrize("charset", ["idna", "undefined", "base64"])
def test_a_text_answer_in_a_charset_that_cannot_decode_is_a_clean_error(
    charset: str, joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """`maity api` reads a text answer through `_json_or_text`: the same error line."""
    fake.routes[("GET", "/api/v1/projects/oliver/maity/rules")] = lambda s: (
        200,
        b"x",
        {"Content-Type": f"text/markdown; charset={charset}"},
    )
    assert cli.main(["api", "GET", "/projects/oliver/maity/rules"]) != session_module.EXIT_OK
    captured = capsys.readouterr()
    assert f"names an unknown charset ({charset})" in captured.err
    assert "Traceback" not in captured.out + captured.err
