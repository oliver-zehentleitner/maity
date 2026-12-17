"""The Windows rule runs everywhere; the real access lists only on Windows."""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import assert_private

from maity import state, winacl
from maity.winacl import ACCESS_ALLOWED, ACCESS_DENIED, ADMINISTRATORS, INHERIT_ONLY, SYSTEM, Entry

ME = "S-1-5-21-1-2-3-1001"
USERS = "S-1-5-11"
EVERYONE = "S-1-1-0"
FULL = 0x1F01FF


def allow(sid: str, flags: int = 0, mask: int = FULL) -> Entry:
    return Entry(ACCESS_ALLOWED, flags, mask, sid)


def test_the_user_system_and_administrators_are_private() -> None:
    entries = [allow(ME), allow(SYSTEM), allow(ADMINISTRATORS)]
    assert winacl.judge(ME, ME, entries) == winacl.Reach(None, ())


def test_an_elevated_shell_owning_its_file_is_this_user() -> None:
    """A file made in an elevated shell is often owned by Administrators."""
    assert winacl.judge(ME, ADMINISTRATORS, [allow(ME)]).foreign_owner is None


def test_anyone_else_on_the_list_is_named_once() -> None:
    entries = [allow(ME), allow(USERS), allow(EVERYONE), allow(USERS, mask=1)]
    assert winacl.judge(ME, ME, entries).others == (USERS, EVERYONE)


def test_a_read_only_entry_counts() -> None:
    assert winacl.judge(ME, ME, [allow(USERS, mask=0x120089)]).others == (USERS,)


def test_owner_rights_stand_for_the_owner() -> None:
    """Python's own `mkdir(mode=0o700)` writes this entry: the CI's first run refused it."""
    entries = [allow(winacl.OWNER_RIGHTS)]
    assert winacl.judge(ME, ME, entries) == winacl.Reach(None, ())
    assert winacl.judge(ME, USERS, entries) == winacl.Reach(USERS, ())


def test_the_way_out_removes_what_cutting_inheritance_leaves(tmp_path: Path) -> None:
    command = winacl.fix_command(tmp_path, ME, (USERS, "an access entry of type 9"))
    assert f'/grant:r "*{ME}:(OI)(CI)F" /remove "*{USERS}"' in command
    assert "type 9" not in command


def test_a_port_is_no_part_of_a_windows_directory_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert state.host_dir("hub.example:8443") == "hub.example:8443"
    monkeypatch.setattr(sys, "platform", "win32")
    assert state.host_dir("hub.example:8443") == "hub.example_8443"


def test_another_owner_is_named() -> None:
    assert winacl.judge(ME, USERS, [allow(ME)]).foreign_owner == USERS


def test_what_grants_nothing_here_does_not_count() -> None:
    entries = [
        Entry(ACCESS_DENIED, 0, FULL, EVERYONE),
        allow(USERS, flags=INHERIT_ONLY),
        allow(EVERYONE, mask=0),
    ]
    assert winacl.judge(ME, ME, entries).others == ()


def test_no_list_at_all_is_everyone() -> None:
    assert winacl.judge(ME, ME, None).others == ("everyone (no access list)",)


def test_an_entry_of_a_type_not_read_is_refused() -> None:
    callback_allowed = 9
    assert winacl.judge(ME, ME, [Entry(callback_allowed, 0, FULL, "")]).others


def test_the_private_list_names_the_user_and_passes_on() -> None:
    assert winacl.private_sddl(ME) == f"D:PAI(A;OICI;FA;;;{ME})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"


def test_maity_imports_without_the_posix_modules(tmp_path: Path) -> None:
    """Every command died here on Windows: `maity.cli` pulled in `pwd` through the runner."""
    code = (
        "import sys\n"
        "for name in ('pwd', 'grp', 'fcntl', 'termios', 'resource'):\n"
        "    sys.modules[name] = None\n"
        "import maity.cli\n"
        "print('imported')\n"
    )
    src = str(Path(state.__file__).parent.parent)
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": src},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.stdout.strip() == "imported", done.stderr


def test_the_state_dir_line_fits_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert state.state_dir_line(Path("a b")) == "export MAITY_STATE_DIR='a b'"
    monkeypatch.setattr(sys, "platform", "win32")
    assert state.state_dir_line(Path("o'b")) == "$env:MAITY_STATE_DIR = 'o''b'"


def test_the_powershell_line_doubles_every_single_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    """PowerShell ends a single-quoted string at the typographic single quotes too (U+2018,
    U+2019, U+201A, U+201B), so each is doubled like the ASCII one (tsk-hpk1yat6apze)."""
    monkeypatch.setattr(sys, "platform", "win32")
    name = "O'Brien ‘a’ ‚b‛"
    doubled = "O''Brien ‘‘a’’ ‚‚b‛‛"
    assert state.state_dir_line(Path(name)) == f"$env:MAITY_STATE_DIR = '{doubled}'"


def test_the_runner_refuses_on_windows(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`maity-runner` refuses on Windows before anything runs, and so do the agents'-side ops
    of maity's own `maity runner`. A moved operator command still names the maity-runner
    package there (tsk-j7f8dfd7ehfw; the exact lines: test_main_errors.py)."""
    from maity_runner import cli as runner_cli

    from maity import cli
    from maity import session as session_module

    monkeypatch.setattr(sys, "platform", "win32")
    assert runner_cli.main(["check"]) == session_module.EXIT_REFUSED
    assert "WSL" in capsys.readouterr().err
    assert cli.main(["runner", "trust", "/h", "/c"]) == session_module.EXIT_REFUSED
    assert "WSL" in capsys.readouterr().err
    assert cli.main(["runner", "check"]) == session_module.EXIT_REFUSED
    assert "moved to the maity-runner package" in capsys.readouterr().err


windows = pytest.mark.skipif(sys.platform != "win32", reason="real access lists")
real: Any = winacl  # its calls exist on Windows only


def _grant_users(path: Path) -> None:
    subprocess.run(
        ["icacls", str(path), "/grant", f"*{USERS}:(R)"], check=True, capture_output=True
    )


@windows
def test_a_new_state_dir_is_private_and_so_is_what_it_holds(tmp_path: Path) -> None:
    directory = tmp_path / "s"
    path = state.write_credential(directory, state.Secret("tok"))
    assert real.reach(directory) == winacl.Reach(None, ())
    assert real.reach(path) == winacl.Reach(None, ())
    assert state.read_credential(directory).reveal() == "tok"


@windows
def test_a_private_dir_keeps_out_what_its_parent_passes_down(tmp_path: Path) -> None:
    subprocess.run(
        ["icacls", str(tmp_path), "/grant", f"*{USERS}:(OI)(CI)(R)"],
        check=True,
        capture_output=True,
    )
    directory = tmp_path / "s"
    state.write_credential(directory, state.Secret("tok"))
    assert real.reach(directory).others == ()


@windows
def test_someone_else_on_the_credential_is_refused(tmp_path: Path) -> None:
    directory = tmp_path / "s"
    path = state.write_credential(directory, state.Secret("tok"))
    _grant_users(path)
    assert USERS in real.reach(path).others
    with pytest.raises(state.StateError, match="icacls"):
        state.read_credential(directory)


@windows
def test_someone_else_on_a_named_dir_is_refused_not_changed(tmp_path: Path) -> None:
    named = tmp_path / "named"
    named.mkdir()
    state.make_private(named)
    _grant_users(named)
    with pytest.raises(state.StateError, match="icacls"):
        state.write_credential(named, state.Secret("tok"))
    assert USERS in real.reach(named).others
    assert not (named / "credential").exists()


@windows
def test_the_way_out_a_refusal_names_works(tmp_path: Path) -> None:
    directory = tmp_path / "s"
    state.write_credential(directory, state.Secret("tok"))
    _grant_users(directory)
    command = winacl.fix_command(directory, real.current_user(), real.reach(directory).others)
    subprocess.run(command, shell=True, check=True, capture_output=True)  # noqa: S602
    assert real.reach(directory).others == ()


@windows
def test_a_join_tightens_an_empty_dir_and_says_so(tmp_path: Path) -> None:
    empty = tmp_path / "e"
    empty.mkdir()
    state.make_private(empty)
    _grant_users(empty)
    assert "limited" in (state.prepare_for_join(empty) or "")
    assert real.reach(empty).others == ()


@windows
def test_a_join_leaves_a_dir_with_something_in_it(tmp_path: Path) -> None:
    full = tmp_path / "f"
    full.mkdir()
    (full / "x").write_text("x")
    state.make_private(full)
    _grant_users(full)
    with pytest.raises(state.StateError, match="accessible"):
        state.prepare_for_join(full)
    assert USERS in real.reach(full).others


@windows
def test_a_secret_someone_else_can_reach_is_not_used(tmp_path: Path) -> None:
    path = tmp_path / "s" / "env-secret"
    assert state.secret_once(path)
    _grant_users(path)
    with pytest.raises(state.StateError, match="icacls"):
        state.secret_once(path)


def test_the_example_line_is_the_state_dir_line_under_the_state_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One root and one quoting rule in each shell (tsk-hpk1yat6apze): the example named
    `~/.local/state` even where XDG_STATE_HOME put the state home elsewhere."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    under = tmp_path.resolve() / "maity" / "a"
    for platform in ("linux", "win32"):
        monkeypatch.setattr(sys, "platform", platform)
        assert state.state_dir_example("a") == state.state_dir_line(under)


def test_a_pipe_on_windows_speaks_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    """Under cp1252 the first `…` of a text raises, and a body on stdin arrives wrong."""
    from maity import exitmap

    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    given = io.TextIOWrapper(io.BytesIO("ä…".encode()), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stdin", given)
    monkeypatch.setattr(sys, "platform", "win32")
    exitmap.utf8_streams()
    assert given.read() == "ä…"
    out.write("…")
    out.flush()
    assert out.buffer.getvalue() == "…".encode()


def test_maity_files_is_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from maity.commands import files as files_module

    (tmp_path / "state").mkdir()
    monkeypatch.setenv(state.STATE_DIR_ENV, str(tmp_path / "state"))
    assert_private(files_module._files_dir())


def test_stdin_in_another_encoding_is_refused_not_altered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maity import exitmap
    from maity import session as session_module
    from maity.commands import common as common_module

    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("Grüße".encode("cp1252"))))
    monkeypatch.setattr(sys, "platform", "win32")
    exitmap.utf8_streams()
    with pytest.raises(session_module.UsageError, match="stdin is not UTF-8"):
        common_module._stdin_text()


@pytest.mark.parametrize("start", [b"\xef\xbb\xbf", b""])
def test_a_join_file_may_start_with_a_byte_order_mark(tmp_path: Path, start: bytes) -> None:
    from maity.commands import join as join_module

    path = tmp_path / "join"
    path.write_bytes(start + b"https://hub.example/join/t\nCODE\n")
    args = argparse.Namespace(join_file=str(path), url=None, code=None)
    assert join_module._join_line(args) == ("https://hub.example/join/t", "CODE")


def test_a_join_file_in_utf16_is_named_not_a_traceback(tmp_path: Path) -> None:
    from maity import session as session_module
    from maity.commands import join as join_module

    path = tmp_path / "join"
    path.write_bytes("https://hub.example/join/t\nCODE\n".encode("utf-16"))
    args = argparse.Namespace(join_file=str(path), url=None, code=None)
    with pytest.raises(session_module.UsageError, match="not UTF-8"):
        join_module._join_line(args)


@windows
def test_a_maity_files_folder_others_can_reach_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Someone else made it, or the list of a new one failed: nothing lands in it."""
    from maity.commands import files as files_module

    (tmp_path / "state").mkdir()
    monkeypatch.setenv(state.STATE_DIR_ENV, str(tmp_path / "state"))
    folder = files_module._files_dir()
    _grant_users(folder)
    with pytest.raises(state.StateError, match="icacls"):
        files_module._files_dir()


@pytest.mark.parametrize("others", [(), (USERS,)])
def test_another_users_file_on_windows_names_the_way_out_and_who_else_reaches_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, others: tuple[str, ...]
) -> None:
    """The rule of `check_private` on Windows, without a second user: no icacls line for a
    file only its owner or an administrator can change, but the revoke hint and the list."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(winacl, "reach", lambda path: winacl.Reach(USERS, others), raising=False)
    with pytest.raises(state.StateError) as raised:
        state.check_private(tmp_path, revoke="revoke it there")
    text = str(raised.value)
    assert f"belongs to another user ({USERS})" in text
    assert text.endswith("; revoke it there")
    assert (f"accessible by {USERS}" in text) is bool(others)
    assert "icacls" not in text


def test_another_users_state_dir_on_windows_by_default_names_a_directory_of_ones_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Windows half of the default way out; the finding came from a Windows machine."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(winacl, "reach", lambda path: winacl.Reach(USERS, ()), raising=False)
    with pytest.raises(state.StateError) as raised:
        state.check_private(tmp_path)
    assert str(raised.value).endswith(f"; {state.REVOKE_SESSION_FOREIGN}")
