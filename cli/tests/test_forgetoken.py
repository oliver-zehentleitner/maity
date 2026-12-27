"""The `forge_token` record and the read of the source it names (forgetoken, tsk-4tsssng2mzkt):
the record's grammar, the one line a token file holds, and that no refusal says what a file
holds.
"""

from __future__ import annotations

import copy
import os
import pickle
import threading
from pathlib import Path
from typing import Any

import pytest
from test_ghpr import placed, runner_layout  # noqa: F401 - `placed` is a fixture

from maity import clonecheck, forgetoken, ghpr
from maity.forgetoken import Refused, Source, Token

TOKEN = "made-up-firstvalueforthesetests-0001"  # in no forge's token shape: a token is opaque
NEEDLE = "firstvalueforthesetests"

pytestmark = pytest.mark.skipif(os.name == "nt", reason="a token file is read on POSIX only")


def leaked(*texts: str) -> bool:
    """Whether the token is in any of `texts`. A bool, so a failing assertion shows no text."""
    return any(NEEDLE in text for text in texts)


def brief(data: bytes) -> str | None:
    """A short id for a case whose own bytes would make a long one; None leaves pytest's. The
    id of a case goes into an environment variable, also for a test that is skipped, and
    Windows takes none over 32767 characters."""
    return f"{len(data)}-bytes" if len(ascii(data)) > 100 else None


# --- the record's grammar -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "source"),
    [
        (b"v1\nfile /etc/maity/gitlab.token\n", Source("file", "/etc/maity/gitlab.token")),
        (b"v1\nfile /home/op/My Tokens/a b.tok\n", Source("file", "/home/op/My Tokens/a b.tok")),
        ("v1\nfile /home/jörg/gitlab.token\n".encode(), Source("file", "/home/jörg/gitlab.token")),
        (b"v1\nfile /t\n", Source("file", "/t")),
        (b"v1\nenv GITLAB_TOKEN\n", Source("env", "GITLAB_TOKEN")),
        (b"v1\nenv _t0\n", Source("env", "_t0")),
    ],
)
def test_the_record_takes_both_forms_under_its_version_line(data: bytes, source: Source) -> None:
    assert forgetoken.record_fields(data) == source
    # The writer's text is the reader's bytes: the two cannot drift.
    assert forgetoken.record_text(source).encode("utf-8") == data


NOT_A_RECORD = [
    b"",
    b"\n",
    b"v1",
    b"v1\n",
    b"v1\nfile /etc/token",  # no line end
    b"v1\r\nfile /etc/token\r\n",
    b"v1\nfile /etc/token\n\n",
    b"v1\nfile /etc/token\nfile /etc/other\n",
    b"v1\n\nfile /etc/token\n",
    b" v1\nfile /etc/token\n",
    b"V1\nfile /etc/token\n",
    b"v0\nfile /etc/token\n",
    b"v01\nfile /etc/token\n",
    b"1\nfile /etc/token\n",
    b"file /etc/token\n",
    b"v1\nfile\n",
    b"v1\nfile \n",
    b"v1\nfile  /etc/token\n",  # two spaces: the value starts with one
    b"v1\nfile\t/etc/token\n",
    b"v1\nFILE /etc/token\n",
    b"v1\nfile etc/token\n",
    b"v1\nfile ./token\n",
    b"v1\nfile ~/token\n",
    b"v1\nfile /etc/../token\n",
    b"v1\nfile /etc/./token\n",
    b"v1\nfile /etc//token\n",
    b"v1\nfile /etc/token/\n",
    b"v1\nfile /\n",
    b"v1\nfile /etc/to\tken\n",
    b"v1\nfile /etc/to\x00ken\n",
    b"v1\nfile /etc/to\x1bken\n",
    b"v1\nfile /etc/to\xffken\n",  # not UTF-8
    "v1\nfile /etc/to\N{RIGHT-TO-LEFT OVERRIDE}ken\n".encode(),  # a direction override, U+202E
    b"v1\nfile /" + b"a" * forgetoken.PATH_MAX + b"\n",
    b"v1\nenv\n",
    b"v1\nenv \n",
    b"v1\nenv 1TOKEN\n",
    b"v1\nenv GITLAB-TOKEN\n",
    b"v1\nenv GITLAB TOKEN\n",
    b"v1\nenv GITLAB_TOKEN=x\n",
    b"v1\nenv " + b"A" * 129 + b"\n",
    "v1\nenv TÖKEN\n".encode(),
    b"v1\nhelper /run/maity/glab.sock\n",
    b"v1\nhub\n",
    b"v1\ntoken " + TOKEN.encode() + b"\n",
    b"v1\n" + TOKEN.encode() + b"\n",
    b"v1\nfile /" + b"a/" * 5000 + b"t\n",  # over the record's size
]


@pytest.mark.parametrize("data", NOT_A_RECORD, ids=brief)
def test_anything_else_is_not_a_record_the_runner_writes(data: bytes) -> None:
    with pytest.raises(Refused) as refusal:
        forgetoken.record_fields(data)
    assert str(refusal.value) == "the runner's record forge_token is not one it writes"
    assert not leaked(str(refusal.value))


@pytest.mark.parametrize("form", ["v2", "v3", "v10", "v9999"])
def test_a_later_form_is_refused_by_its_name(form: str) -> None:
    with pytest.raises(Refused, match=f"has the form {form}, which this maity does not know"):
        forgetoken.record_fields(f"{form}\nfile /etc/token\n".encode())


@pytest.mark.parametrize(
    "source",
    [
        Source("file", "relative"),
        Source("file", "/a\nfile /b"),
        Source("file", "/etc/../x"),
        Source("env", "A B"),
        Source("env", "A\nfile /b"),
        Source("helper", "/run/x"),
        Source("file", "/\ud800"),
    ],
)
def test_the_writer_refuses_a_source_the_grammar_does_not_take(source: Source) -> None:
    with pytest.raises(ValueError, match="not a source the forge_token record takes"):
        forgetoken.record_text(source)


# --- where the record is read -------------------------------------------------------------------


@pytest.fixture
def layout(
    placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> dict[str, Any]:
    """`placed` with the runner's directory in the runner's layout (`agents/plc-0003/git`)."""
    where = runner_layout(tmp_path, placed, "plc-0003")
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(where))
    return {**placed, "runner_dir": where, "token_record": where / forgetoken.RECORD}


def test_the_source_is_read_from_this_placements_own_directory(layout: dict[str, Any]) -> None:
    layout["token_record"].write_text("v1\nfile /etc/maity/gitlab.token\n")
    assert forgetoken.source(layout["clone"]) == Source("file", "/etc/maity/gitlab.token")


@pytest.mark.parametrize("content", [None, ""])
def test_without_a_record_no_token_source_is_named(
    layout: dict[str, Any], content: str | None
) -> None:
    if content is not None:
        layout["token_record"].write_text(content)
    with pytest.raises(Refused, match="names no token source for this clone's repository"):
        forgetoken.source(layout["clone"])


def test_a_record_that_is_no_plain_file_is_refused_without_waiting(layout: dict[str, Any]) -> None:
    os.mkfifo(layout["token_record"])
    done: list[str] = []

    def read() -> None:
        try:
            forgetoken.source(layout["clone"])
        except Refused as exc:
            done.append(str(exc))

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(10)
    assert done and "is not one it writes (a plain file of at most" in done[0]


def test_a_linked_record_is_refused(layout: dict[str, Any], tmp_path: Path) -> None:
    real = tmp_path / "real-record"
    real.write_text("v1\nfile /etc/token\n")
    layout["token_record"].symlink_to(real)
    with pytest.raises(Refused, match="is not one it writes"):
        forgetoken.source(layout["clone"])


def test_a_record_in_the_clone_is_never_read(
    layout: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the records lie in the clone, the session could write one itself."""
    (layout["clone"] / ".git" / "maity" / forgetoken.RECORD).write_text("v1\nfile /etc/token\n")
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, clonecheck.IN_CLONE)
    with pytest.raises(Refused, match="read from the runner's own record"):
        forgetoken.source(layout["clone"])


def test_a_record_outside_the_runners_layout_is_never_read(
    layout: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = layout["record"].parent  # `placed`'s own `agent/git`, which the runner never makes
    (where / forgetoken.RECORD).write_text("v1\nfile /etc/token\n")
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(where))
    with pytest.raises(Refused, match="this placement's directory"):
        forgetoken.source(layout["clone"])


def test_the_record_lies_beside_the_lead_record() -> None:
    assert forgetoken.RECORD == "forge_token" and ghpr.LEAD == "gh_lead"


# --- the token file -----------------------------------------------------------------------------


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    return tmp_path.resolve() / "gitlab.token"


@pytest.mark.parametrize("ending", ["\n", "", "\r\n"])
def test_the_file_holds_one_line_with_or_without_its_line_end(
    token_file: Path, ending: str
) -> None:
    token_file.write_bytes((TOKEN + ending).encode())
    assert forgetoken.read(Source("file", str(token_file))).reveal() == TOKEN


def test_every_printable_ascii_character_but_the_space_is_a_tokens(token_file: Path) -> None:
    every = "".join(chr(code) for code in range(0x21, 0x7F))
    token_file.write_text(every + "\n")
    assert forgetoken.read(Source("file", str(token_file))).reveal() == every


NOT_ONE_LINE = [
    b"",
    b"\n",
    b"\r\n",
    f"{TOKEN}\n\n".encode(),
    f"{TOKEN}\n{TOKEN}\n".encode(),
    f"\n{TOKEN}\n".encode(),
    f"{TOKEN}\r".encode(),
    f"{TOKEN}\r\r\n".encode(),
    f"{TOKEN}\r{TOKEN}\n".encode(),
    f"{TOKEN}\0\n".encode(),
    f"\0{TOKEN}\n".encode(),
    f"{TOKEN} \n".encode(),
    f" {TOKEN}\n".encode(),
    f"{TOKEN} {TOKEN}\n".encode(),
    f"{TOKEN}\t\n".encode(),
    f"{TOKEN}\x7f\n".encode(),
    f"{TOKEN}\x1b[0m\n".encode(),
    f"{TOKEN}ä\n".encode(),
    f"{TOKEN}\n".encode("utf-16"),
    b"\xef\xbb\xbf" + f"{TOKEN}\n".encode(),  # a byte order mark
    (TOKEN * 90).encode()[: forgetoken.TOKEN_MAX + 1] + b"\n",
]


@pytest.mark.parametrize("data", NOT_ONE_LINE, ids=brief)
def test_a_file_that_does_not_hold_exactly_one_token_refuses_without_saying_what_it_holds(
    token_file: Path, data: bytes
) -> None:
    token_file.write_bytes(data)
    with pytest.raises(Refused) as refusal:
        forgetoken.read(Source("file", str(token_file)))
    said = str(refusal.value)
    assert said == (
        f"the token file {token_file} does not hold exactly one line with a token (printable"
        " ASCII without a space, at most 2048 characters)"
    )
    assert not leaked(said, repr(refusal.value))
    # Nothing of the read rides along with the refusal either.
    assert refusal.value.__cause__ is None
    assert refusal.value.__context__ is None or refusal.value.__suppress_context__


def test_a_file_over_the_size_limit_is_not_read_to_its_end(token_file: Path) -> None:
    token_file.write_bytes(TOKEN.encode() * 400)
    with pytest.raises(Refused) as refusal:
        forgetoken.read(Source("file", str(token_file)))
    assert f"is larger than {forgetoken.TOKEN_FILE_MAX} bytes" in str(refusal.value)
    assert not leaked(str(refusal.value))


def test_a_token_at_the_limit_is_taken(token_file: Path) -> None:
    longest = "t" * forgetoken.TOKEN_MAX
    token_file.write_text(longest + "\n")
    assert forgetoken.read(Source("file", str(token_file))).reveal() == longest


def test_a_missing_file_says_so(token_file: Path) -> None:
    with pytest.raises(Refused, match="is not there"):
        forgetoken.read(Source("file", str(token_file)))


def test_a_link_in_the_files_place_is_not_followed(token_file: Path, tmp_path: Path) -> None:
    real = tmp_path / "real.token"
    real.write_text(TOKEN + "\n")
    token_file.symlink_to(real)
    with pytest.raises(Refused) as refusal:
        forgetoken.read(Source("file", str(token_file)))
    assert "cannot be opened (a link in its place, or no file)" in str(refusal.value)
    assert not leaked(str(refusal.value))


def test_a_fifo_in_the_files_place_is_refused_without_waiting(token_file: Path) -> None:
    os.mkfifo(token_file)
    done: list[str] = []

    def read() -> None:
        try:
            forgetoken.read(Source("file", str(token_file)))
        except Refused as exc:
            done.append(str(exc))

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(10)
    assert done and "is not a regular file" in done[0]


def test_a_directory_in_the_files_place_is_refused(token_file: Path) -> None:
    token_file.mkdir()
    with pytest.raises(Refused, match="is not a regular file"):
        forgetoken.read(Source("file", str(token_file)))


def test_a_file_this_user_cannot_read_says_so(token_file: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    token_file.write_text(TOKEN + "\n")
    token_file.chmod(0)
    try:
        with pytest.raises(Refused, match="is not readable by this user"):
            forgetoken.read(Source("file", str(token_file)))
    finally:
        token_file.chmod(0o600)


def test_the_file_is_opened_once(token_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One open, by the name the record gives, with the flags that follow no link and wait on
    nothing; everything after it goes through that descriptor."""
    token_file.write_text(TOKEN + "\n")
    opened: list[tuple[Any, int]] = []
    real = os.open

    def counting(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        opened.append((path, flags))
        return real(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", counting)
    assert forgetoken.read(Source("file", str(token_file))).reveal() == TOKEN
    assert [path for path, _ in opened] == [str(token_file)]
    flags = opened[0][1]
    assert flags & os.O_NOFOLLOW and flags & os.O_NONBLOCK
    assert flags & os.O_ACCMODE == os.O_RDONLY


# --- the source that is not built ---------------------------------------------------------------


def test_an_env_source_is_refused_in_words_and_the_variable_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITLAB_TOKEN", TOKEN)
    with pytest.raises(Refused) as refusal:
        forgetoken.read(Source("env", "GITLAB_TOKEN"))
    said = str(refusal.value)
    assert "names an environment variable as the token's source" in said
    assert "which this maity does not read yet (it reads a `file` source)" in said
    assert not leaked(said)


def test_a_source_of_no_known_kind_is_refused() -> None:
    with pytest.raises(Refused, match="is not one it writes"):
        forgetoken.read(Source("helper", "/run/maity/glab.sock"))


# --- a token shows as a fixed word --------------------------------------------------------------


def test_a_token_is_shown_only_by_reveal() -> None:
    token = Token(TOKEN)
    assert token.reveal() == TOKEN
    shown = [repr(token), str(token), f"{token}", f"{token!r}", f"{token:>20}",
             f"{token}", repr([token]), repr({"token": token}),
             repr(Source("file", "/t")), repr(ValueError(token))]  # fmt: skip
    assert not leaked(*shown)
    assert not hasattr(token, "__dict__")
    assert repr(token) == "<forge token>"
    for serialise in (pickle.dumps, copy.copy, copy.deepcopy):
        with pytest.raises(TypeError, match="not serialised"):
            serialise(token)


def test_a_text_is_asked_for_the_token_and_shown_with_the_word_in_its_place() -> None:
    """`within` and `blanked` take the token's exact text only; what `blanked` gives can hold
    the token again for a token that overlaps the word, which `within` then says."""
    token = Token(TOKEN)
    assert forgetoken.WORD == repr(token) == "<forge token>"
    text = f"a {TOKEN}, twice: {TOKEN}{TOKEN}; not {TOKEN.upper()} and not {TOKEN[1:]}"
    assert token.within(text) and not token.within(TOKEN.upper()) and not token.within("")
    shown = token.blanked(text)
    assert not leaked(shown.replace(TOKEN[1:], "")) and not token.within(shown)
    assert shown == (
        f"a <forge token>, twice: <forge token><forge token>; not {TOKEN.upper()}"
        f" and not {TOKEN[1:]}"
    )
    assert token.blanked("nothing of it") == "nothing of it"
    overlapping = Token(">x")
    assert overlapping.within(overlapping.blanked(">xx"))
