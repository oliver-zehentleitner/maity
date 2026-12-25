"""Text from the hub, from GitHub and from the repository reaches the terminal only cleaned.

Every print path below gets the same text with an ESC-led CSI (erase the screen, colour), an
OSC 52 clipboard write and an OSC 0 window title (both ended by BEL), a C1 CSI and a bare BEL;
none of those characters may reach stdout or stderr, and the visible rest of the text must.
"""

from __future__ import annotations

import dataclasses
import errno
import io
import json
import os
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import fakehub
import pytest
from conftest import posix

from maity import cli, fdwalk, ghpr, hub, pointer
from maity import session as session_module
from maity.commands import common as common_module

EVIL = "a\x1b[2J\x1b[31mb\x1b]52;c;aGk=\x07c\x1b]0;title\x07d\x9b31me\x07f"
RAW = ("\x1b", "\x07", "\x9b")


def assert_clean(text: str) -> None:
    assert not [c for c in RAW if c in text], repr(text)


def output(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


# --- hub error code and message -------------------------------------------------------------


def _http_error(body: dict[str, Any], header: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if header is not None:
        headers["Maity-Error"] = header
    data = json.dumps(body).encode()
    return urllib.error.HTTPError("https://hub.example", 400, EVIL, headers, io.BytesIO(data))


def test_a_hub_error_shows_its_code_and_message_as_escapes() -> None:
    err = hub._error_from(_http_error({"error": {"code": EVIL, "message": EVIL + "\nnext"}}), "x")
    assert_clean(str(err))
    assert "\n" not in str(err) and "\\x1b]52;c;aGk=\\x07" in str(err)
    assert err.code is not None
    assert_clean(err.code)


def test_a_hub_error_without_a_body_cleans_the_reason_phrase() -> None:
    err = hub._error_from(_http_error({}), "x")
    assert_clean(str(err))
    assert "400 a\\x1b[2J" in str(err)


def test_a_refusal_from_maity_api_reaches_stderr_cleaned(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    error = {"code": "conflict", "message": EVIL, "details": {}}
    fake.routes[("GET", "/api/v1/projects/oliver/maity/x")] = lambda s: (409, {"error": error})
    assert cli.main(["api", "GET", "/projects/oliver/maity/x"]) != session_module.EXIT_OK
    out = output(capsys)
    assert_clean(out)
    assert "a\\x1b[2J\\x1b[31mb" in out


# --- other hub text ---------------------------------------------------------------------------


def test_maity_api_prints_a_text_answer_cleaned(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", "/api/v1/projects/oliver/maity/rules")] = lambda s: (200, EVIL + "\nl2\n")
    assert cli.main(["api", "GET", "/projects/oliver/maity/rules"]) == session_module.EXIT_OK
    captured = capsys.readouterr()
    assert_clean(captured.out + captured.err)
    assert captured.out.endswith("f\nl2\n")


def test_maity_help_prints_the_hub_help_cleaned(
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MAITY_STATE_DIR", str(tmp_path / "no-state"))  # before a join
    fake.help_text = "# Maity help\n" + EVIL + "\n"
    assert cli.main(["help", "--hub", fake.url]) == session_module.EXIT_OK
    captured = capsys.readouterr()
    assert_clean(captured.out + captured.err)
    assert captured.out.startswith("# Maity help\na\\x1b[2J")


def test_join_prints_the_exchange_headers_cleaned(
    clone: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = hub.exchange

    def exchange(*args: Any, **kwargs: Any) -> hub.JoinResult:
        result = real(*args, **kwargs)
        return dataclasses.replace(result, project=EVIL, member_id=EVIL, credential_id=EVIL)

    monkeypatch.setattr(hub, "exchange", exchange)
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    assert cli.main(["join", url, "--code", fakehub.CODE, "--no-resume"]) == session_module.EXIT_OK
    out = output(capsys)
    assert_clean(out)
    assert "joined a\\x1b[2J" in out


# The runner does not run on Windows (conftest's collect_ignore leaves its test files out there).
@pytest.mark.skipif(sys.platform == "win32", reason="the runner does not run on Windows")
def test_runner_pair_prints_the_exchange_headers_cleaned(
    tmp_path: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MAITY_RUNNER_CONFIG", raising=False)
    real = hub.pair_exchange

    def pair(*args: Any, **kwargs: Any) -> hub.PairResult:
        result = real(*args, **kwargs)
        return dataclasses.replace(
            result, runner_id=EVIL, credential_id=EVIL, attached=[EVIL, "sample"]
        )

    monkeypatch.setattr(hub, "pair_exchange", pair)
    url = f"{fake.url}/r/{fakehub.PAIR_TOKEN}"
    from maity_runner import cli as runner_cli

    assert runner_cli.main(["pair", url, "--code", fakehub.PAIR_CODE]) == session_module.EXIT_OK
    out = output(capsys)
    assert_clean(out)
    assert "paired as runner a\\x1b[2J" in out and "\\x07f, sample" in out


# --- maity gh pr view -------------------------------------------------------------------------


def test_pr_view_text_is_cleaned_field_by_field() -> None:
    pr = {
        "number": 7,
        "title": EVIL + "\nfake line",
        "state": "OPEN",
        "isDraft": False,
        "headRefName": EVIL,
        "baseRefName": "main",
        "url": EVIL,
        "author": {"login": EVIL},
        "body": EVIL + "\nsecond",
        "comments": [{"author": {"login": EVIL}, "createdAt": EVIL, "body": EVIL}],
    }
    text = ghpr._readable(json.dumps(pr).encode())
    assert_clean(text)
    lines = text.split("\n")
    assert lines[0].startswith("#7 a\\x1b[2J") and lines[0].endswith("\\nfake line")
    assert "second" in lines


def test_pr_view_raw_fallback_is_cleaned() -> None:
    text = ghpr._readable(("not json " + EVIL).encode())
    assert_clean(text)
    assert text.startswith("not json a\\x1b[2J")


# --- join --pointer ---------------------------------------------------------------------------


@posix
@pytest.mark.parametrize("name", ["AGENTS.md", "CLAUDE.md"])
def test_pointer_refuses_a_link_to_a_file_outside_the_repository(tmp_path: Path, name: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me\n")
    (root / name).symlink_to(outside)
    changed, refused = pointer.write(root)
    assert outside.read_text() == "keep me\n"
    assert len(refused) == 1 and "symbolic link" in refused[0] and name in refused[0]
    assert (root / name) not in changed
    if name == "CLAUDE.md":  # AGENTS.md is a plain file and still gets the block
        assert changed == [root / "AGENTS.md"]


@posix
def test_pointer_refuses_a_dangling_link(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    target = tmp_path / "created-outside"
    (root / "AGENTS.md").symlink_to(target)
    changed, refused = pointer.write(root)
    assert changed == [] and len(refused) == 1
    assert not target.exists()


@posix
def test_pointer_accepts_claude_md_linked_to_this_agents_md(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    changed, refused = pointer.write(tmp_path)
    assert changed == [tmp_path / "AGENTS.md"] and refused == []
    assert pointer.BEGIN in (tmp_path / "CLAUDE.md").read_text()


@posix
def test_join_pointer_with_a_linked_agents_md_writes_nothing_and_prints_the_block(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me\n")
    (clone / "AGENTS.md").symlink_to(outside)
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    code = cli.main(["join", url, "--code", fakehub.CODE, "--no-resume", "--pointer"])
    err = capsys.readouterr().err
    assert code == session_module.EXIT_OK, err
    assert outside.read_text() == "keep me\n"
    assert "not written" in err and "symbolic link" in err
    assert pointer.BLOCK in err
    assert os.path.islink(clone / "AGENTS.md")


# --- attachment ids in say's status lines -----------------------------------------------------

P = "/api/v1/projects/oliver/maity"


def _upload_answers_evil(fake: fakehub.FakeHub) -> None:
    fake.routes[("POST", f"{P}/attachments")] = lambda s: (201, {"id": EVIL, "name": "a.txt"})


def test_a_kept_upload_after_a_5xx_is_named_cleaned(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.txt").write_bytes(b"x")
    _upload_answers_evil(fake)
    fake.routes[("POST", f"{P}/events")] = lambda s: (
        504, {"error": {"code": "gateway", "message": "g", "details": {}}})  # fmt: skip
    argv = ["say", "all", "x", "--type", "notice", "--attach", str(tmp_path / "a.txt")]
    assert cli.main(argv) == session_module.EXIT_ERROR
    out = output(capsys)
    assert_clean(out)
    assert "its attachments: a\\x1b[2J" in out


def test_an_upload_still_pending_after_a_refusal_is_named_cleaned(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.txt").write_bytes(b"x")
    _upload_answers_evil(fake)
    fake.routes[("POST", f"{P}/events")] = lambda s: (
        422, {"error": {"code": "invalid", "message": "i", "details": {}}})  # fmt: skip
    # no DELETE route for that id: the fake hub answers 404, so the upload stays pending
    argv = ["say", "all", "x", "--type", "notice", "--attach", str(tmp_path / "a.txt")]
    assert cli.main(argv) == session_module.EXIT_ERROR
    out = output(capsys)
    assert_clean(out)
    assert "still pending (they expire after 24 hours): a\\x1b[2J" in out


def test_a_post_that_fails_otherwise_names_its_uploads_cleaned(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.txt").write_bytes(b"x")
    _upload_answers_evil(fake)

    def post(ids: list[str]) -> Any:
        raise RuntimeError("connection dropped")

    with pytest.raises(RuntimeError):
        common_module._post_with(
            session_module.Session(session_module.NO_OPTIONS), [str(tmp_path / "a.txt")], post
        )
    out = output(capsys)
    assert_clean(out)
    assert "its attachments: a\\x1b[2J" in out


# --- join --pointer: the directory and errors -------------------------------------------------


@posix
@pytest.mark.skipif(not pointer._DIR_FD, reason="opens relative to a directory only on POSIX")
def test_pointer_writes_into_the_directory_it_opened_when_the_root_is_swapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, moved, outside = tmp_path / "repo", tmp_path / "repo-moved", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "AGENTS.md").write_text("keep me\n")
    real = pointer._Root

    def swapped(path: Path) -> pointer._Root:
        opened = real(path)
        root.rename(moved)  # after the root is opened, before any file in it is
        root.symlink_to(outside)
        return opened

    monkeypatch.setattr(pointer, "_Root", swapped)
    changed, refused = pointer.write(root)
    assert refused == [] and changed == [root / "AGENTS.md"]
    assert (outside / "AGENTS.md").read_text() == "keep me\n"
    assert pointer.BEGIN in (moved / "AGENTS.md").read_text()


@posix
def test_pointer_turns_an_error_opening_the_file_into_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "CLAUDE.md").write_text("# own rules\n")

    def fails(self: pointer._Root, name: str, flags: int) -> int:
        raise OSError(40, "Too many levels of symbolic links")

    monkeypatch.setattr(pointer._Root, "open", fails)
    changed, refused = pointer.write(tmp_path)
    assert changed == [] and len(refused) == 2
    assert all("could not be written (Too many levels of symbolic links)" in r for r in refused)


@posix
def test_join_pointer_prints_the_block_when_opening_the_file_fails(
    clone: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fails(self: pointer._Root, name: str, flags: int) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(pointer._Root, "open", fails)
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    code = cli.main(["join", url, "--code", fakehub.CODE, "--no-resume", "--pointer"])
    err = capsys.readouterr().err
    assert code == session_module.EXIT_OK, err
    assert "not written" in err and "Permission denied" in err and pointer.BLOCK in err
    assert err.count(pointer.PROJECT_CHANNEL) == 1  # the block's own, not again after it


@posix
def test_pointer_refuses_a_fifo_without_waiting(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "AGENTS.md")
    changed, refused = pointer.write(tmp_path)
    assert changed == [] and refused == [f"{tmp_path / 'AGENTS.md'} is not a regular file"]


@posix
def test_pointer_writes_the_block_as_it_did(tmp_path: Path) -> None:
    """The files as `join --pointer` leaves them: the block after a blank line, line ends read
    as text (a CRLF file comes back with LF), a block already there refreshed in place, a
    CLAUDE.md that imports AGENTS.md left alone, and a second run that changes nothing."""
    agents, claude = tmp_path / "AGENTS.md", tmp_path / "CLAUDE.md"
    agents.write_bytes(b"# Rules\r\nline\r\n")
    claude.write_text("# own\n")
    assert pointer.write(tmp_path) == ([agents, claude], [])
    assert agents.read_bytes() == b"# Rules\nline\n\n" + pointer.BLOCK.encode()
    assert claude.read_text() == "# own\n\n" + pointer.BLOCK
    assert pointer.write(tmp_path) == ([], [])
    agents.write_text(f"head\n{pointer.BEGIN}\nold\n{pointer.END}\n\ntail\n")
    claude.write_text("@AGENTS.md\n")
    assert pointer.write(tmp_path) == ([agents], [])
    assert agents.read_text() == "head\n" + pointer.BLOCK + "tail\n"
    assert claude.read_text() == "@AGENTS.md\n"
    agents.unlink()
    claude.unlink()
    assert pointer.write(tmp_path) == ([agents], [])  # a missing AGENTS.md is made
    assert agents.read_text() == pointer.BLOCK


@posix
@pytest.mark.parametrize("name", ["AGENTS.md", "CLAUDE.md"])
@pytest.mark.parametrize("content", ["oversize", "not utf-8"])
def test_pointer_refuses_a_file_too_large_or_not_utf8_and_leaves_it(
    tmp_path: Path, name: str, content: str
) -> None:
    """Read up to POINTER_MAX bytes of UTF-8: a larger file, or one that is not UTF-8, is
    refused like any other file the block is not written into, and left as it is; the other
    file still gets the block."""
    raw = b"x" * pointer.POINTER_MAX + b"\n" if content == "oversize" else b"caf\xe9 rules\n"
    (tmp_path / name).write_bytes(raw)
    other = "CLAUDE.md" if name == "AGENTS.md" else "AGENTS.md"
    (tmp_path / other).write_text("# own\n")
    changed, refused = pointer.write(tmp_path)
    said = {
        "oversize": "is over 1048576 bytes, more than a file of instructions holds",
        "not utf-8": "is not UTF-8 text",
    }[content]
    assert refused == [f"{tmp_path / name} {said}; it is left as it is"]
    assert changed == [tmp_path / other]
    assert (tmp_path / name).read_bytes() == raw
    assert (tmp_path / other).read_text() == "# own\n\n" + pointer.BLOCK


@posix
def test_pointer_keeps_the_refusal_when_closing_the_refused_file_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the read refuses AGENTS.md as too large and closing its descriptor then reports
    an error (after really closing it), the refusal is what `write` collects: "too large",
    not the close's error. The file is left as it is and CLAUDE.md still gets the block."""
    raw = b"x" * pointer.POINTER_MAX + b"\n"
    (tmp_path / "AGENTS.md").write_bytes(raw)
    (tmp_path / "CLAUDE.md").write_text("# own\n")
    refused_fds: set[int] = set()
    real_read_fd, real_close = fdwalk.read_fd, os.close

    def read_fd(fd: int, name: str, limit: int) -> bytes:
        try:
            return real_read_fd(fd, name, limit)
        except (fdwalk.NotRegular, fdwalk.TooLarge):
            refused_fds.add(fd)
            raise

    def close(fd: int) -> None:
        real_close(fd)
        if fd in refused_fds:
            refused_fds.discard(fd)
            raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(fdwalk, "read_fd", read_fd)  # the module pointer reads it from
    monkeypatch.setattr(os, "close", close)
    changed, refused = pointer.write(tmp_path)
    monkeypatch.undo()
    assert refused == [
        f"{tmp_path / 'AGENTS.md'} is over 1048576 bytes, more than a file of instructions"
        " holds; it is left as it is"
    ]
    assert changed == [tmp_path / "CLAUDE.md"]
    assert (tmp_path / "AGENTS.md").read_bytes() == raw
    assert (tmp_path / "CLAUDE.md").read_text() == "# own\n\n" + pointer.BLOCK


@posix
def test_pointer_reads_a_file_of_exactly_its_limit(tmp_path: Path) -> None:
    raw = b"x" * (pointer.POINTER_MAX - 1) + b"\n"
    (tmp_path / "AGENTS.md").write_bytes(raw)
    assert pointer.write(tmp_path) == ([tmp_path / "AGENTS.md"], [])
    assert (tmp_path / "AGENTS.md").read_bytes() == raw + b"\n" + pointer.BLOCK.encode()


@posix
def test_join_pointer_names_a_file_that_is_not_utf8_and_prints_the_block(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    (clone / "AGENTS.md").write_bytes(b"caf\xe9 rules\n")
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    code = cli.main(["join", url, "--code", fakehub.CODE, "--no-resume", "--pointer"])
    err = capsys.readouterr().err
    assert code == session_module.EXIT_OK, err
    assert "not written: " in err and "AGENTS.md is not UTF-8 text; it is left as it is" in err
    assert "Add the block by hand where it belongs:\n" + pointer.BLOCK in err
    assert (clone / "AGENTS.md").read_bytes() == b"caf\xe9 rules\n"


@posix
@pytest.mark.skipif(not pointer._DIR_FD, reason="opens relative to a directory only on POSIX")
def test_pointer_refuses_a_repository_root_that_is_a_link(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "AGENTS.md").write_text("rules\n")
    root = tmp_path / "repo"
    root.symlink_to(real, target_is_directory=True)
    changed, refused = pointer.write(root)
    assert changed == [] and len(refused) == 1
    assert refused[0].startswith(f"{root} cannot be opened as a directory (")
    assert (real / "AGENTS.md").read_text() == "rules\n"


@posix
def test_pointer_without_dir_fd_writes_by_path_and_still_refuses_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where `open` takes no directory descriptor (Windows), the files are opened by path
    after the check: the block is written the same way, and a link is still refused."""
    monkeypatch.setattr(pointer, "_DIR_FD", False)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "AGENTS.md").write_text("rules\n")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me\n")
    (root / "CLAUDE.md").symlink_to(outside)
    changed, refused = pointer.write(root)
    assert changed == [root / "AGENTS.md"]
    assert (root / "AGENTS.md").read_text() == "rules\n\n" + pointer.BLOCK
    assert len(refused) == 1 and "symbolic link" in refused[0]
    assert outside.read_text() == "keep me\n"


# --- status lines: the release summary, `_done` and `_err` -------------------------------------

EVIL_RELEASE: dict[str, Any] = {
    "id": "rel-1",
    "kind": "release",
    "status": "in_progress",
    "release": {
        "version": "0.9" + EVIL,
        "readiness": {
            "ready": False,
            "blocking": [{"reason": EVIL, "task": EVIL + "\nfake", EVIL: "v"}],
        },
        "checklist": [
            {"id": "chk-1", "done": False, "text": EVIL + "\nfake line"},
            {"id": EVIL, "done": True, "text": "tag"},
        ],
    },
}


def test_release_show_prints_the_summary_and_checklist_cleaned(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", f"{P}/tasks/rel-1")] = lambda s: (200, EVIL_RELEASE)
    assert cli.main(["release", "show", "rel-1"]) == session_module.EXIT_OK
    captured = capsys.readouterr()
    assert_clean(captured.out + captured.err)
    lines = captured.out.splitlines()
    assert lines[0].startswith("rel-1  0.9a\\x1b[2J")
    # The summary, one blocking line, two checklist items, each with its text quoted below it:
    # the text's second line is a quoted line too, never one of the output's own.
    assert len(lines) == 7
    assert lines[2] == "  [ ] chk-1"
    assert lines[3].startswith("    > a\\x1b[2J")
    assert lines[4] == "    > fake line"
    assert lines[5].startswith("  [x] a\\x1b[2J")
    assert lines[6] == "    > tag"
    assert not any(line.startswith("fake") or line.startswith("  fake") for line in lines)


def test_release_show_json_keeps_the_hub_data(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", f"{P}/tasks/rel-1")] = lambda s: (200, EVIL_RELEASE)
    assert cli.main(["release", "show", "rel-1", "--json"]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert_clean(out)  # `_print_json` escapes, and the JSON reads back as sent
    assert json.loads(out)["release"]["checklist"][0]["text"] == EVIL + "\nfake line"


def test_release_list_prints_each_summary_line_cleaned(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    card = {**EVIL_RELEASE, "id": EVIL, "status": EVIL}
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": [card], "next_cursor": None})
    assert cli.main(["release", "list"]) == session_module.EXIT_OK
    captured = capsys.readouterr()
    assert_clean(captured.out + captured.err)
    assert captured.out.startswith("a\\x1b[2J")


def test_release_tick_names_the_card_cleaned(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    card = {**EVIL_RELEASE, "id": EVIL}
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": [card], "next_cursor": None})
    fake.routes[("POST", f"{P}/tasks/{hub.segment(EVIL)}/checklist/chk-1")] = lambda s: (
        200, card)  # fmt: skip
    assert cli.main(["release", "tick", "chk-1"]) == session_module.EXIT_OK
    captured = capsys.readouterr()
    assert_clean(captured.out + captured.err)
    assert captured.out.startswith("ticked chk-1 on a\\x1b[2J")


@pytest.mark.parametrize(
    "argv, route, answer, shown",
    [
        (["unclaim", "tsk-1"], ("POST", "/tasks/tsk-1/release"), {"status": EVIL},
         "gave tsk-1 back; it is a\\x1b[2J"),
        (["claim", "tsk-1"], ("POST", "/tasks/tsk-1/claim"),
         {"claim": {"lease_until": EVIL}}, "claimed tsk-1; lease until a\\x1b[2J"),
        (["answer", "req-1", "--text", "yes"], ("POST", "/requests/req-1/answer"),
         {"status": EVIL}, "answered req-1; it is a\\x1b[2J"),
        (["ask", "q?", "--to", "human", "--class", "info"], ("POST", "/requests"),
         {"id": EVIL, "class": "info", "status": "open"}, "asked a\\x1b[2J"),
        (["say", "all", "x", "--type", "notice"], ("POST", "/events"), {"seq": EVIL},
         "sent notice to all (seq a\\x1b[2J"),
    ],
)  # fmt: skip
def test_status_lines_show_hub_fields_cleaned(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    route: tuple[str, str],
    answer: dict[str, Any],
    shown: str,
) -> None:
    fake.routes[(route[0], P + route[1])] = lambda s: (200, answer)
    assert cli.main(argv) == session_module.EXIT_OK
    captured = capsys.readouterr()
    assert_clean(captured.out + captured.err)
    assert captured.out.startswith(shown) and captured.out.count("\n") == 1


def test_err_shows_escapes_and_keeps_its_own_lines(capsys: pytest.CaptureFixture[str]) -> None:
    session_module._err("first " + EVIL + "\nsecond")
    err = capsys.readouterr().err
    assert_clean(err)
    assert (
        err == "maity: first a\\x1b[2J\\x1b[31mb\\x1b]52;c;aGk=\\x07c\\x1b]0;title\\x07d"
        "\\x9b31me\\x07f\nsecond\n"
    )


@posix
def test_join_pointer_refuses_claude_md_when_looking_it_up_fails(
    clone: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (clone / "CLAUDE.md").write_text("# own rules\n")
    real = pointer._Root.lstat

    def lstat(self: pointer._Root, name: str) -> os.stat_result | None:
        if name == "CLAUDE.md":
            raise PermissionError(13, "Permission denied")
        return real(self, name)

    monkeypatch.setattr(pointer._Root, "lstat", lstat)
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    code = cli.main(["join", url, "--code", fakehub.CODE, "--no-resume", "--pointer"])
    err = capsys.readouterr().err
    assert code == session_module.EXIT_OK, err
    assert "wrote the Maity pointer block into" in err  # AGENTS.md is still written
    assert "not written" in err and "CLAUDE.md could not be written (Permission denied)" in err
    assert pointer.BLOCK in err
    assert (clone / "CLAUDE.md").read_text() == "# own rules\n"


@posix
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads anyway")
def test_pointer_refuses_both_files_in_a_root_it_may_list_but_not_search(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "AGENTS.md").write_text("rules\n")
    (root / "CLAUDE.md").write_text("# own rules\n")
    root.chmod(0o400)  # read, no search: every lookup of a name in it fails
    try:
        changed, refused = pointer.write(root)
    finally:
        root.chmod(0o700)
    assert changed == [] and len(refused) == 2
    assert all("could not be written (Permission denied)" in r for r in refused)
    assert (root / "CLAUDE.md").read_text() == "# own rules\n"
