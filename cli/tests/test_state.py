from __future__ import annotations

import linecache
import os
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import assert_private, posix

from maity import cli, state
from maity import session as session_module


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_state_dir_is_the_git_common_dir(clone: Path) -> None:
    assert state.resolve_state_dir() == (clone / ".git" / "maity").resolve()


def test_worktrees_share_the_state_dir(clone: Path, tmp_path: Path) -> None:
    from conftest import git

    other = tmp_path / "second-worktree"
    git(clone, "worktree", "add", "--quiet", str(other), "-b", "second")
    assert state.resolve_state_dir(other) == state.resolve_state_dir(clone)


def test_outside_a_clone_is_refused(
    tmp_path: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lone = tmp_path / "lone"
    lone.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))  # a sandbox's /tmp/.git
    with pytest.raises(state.StateError, match="not inside a Git clone"):
        state.resolve_state_dir(lone)


def test_env_override_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(state.STATE_DIR_ENV, str(tmp_path / "custom"))
    assert state.resolve_state_dir() == (tmp_path / "custom").resolve()


@posix
def test_credential_is_written_private(tmp_path: Path) -> None:
    directory = tmp_path / "s"
    path = state.write_credential(directory, state.Secret("tok-123"))
    assert mode(directory) == 0o700
    assert mode(path) == 0o600
    assert state.read_credential(directory).reveal() == "tok-123"
    assert not list(directory.glob(".*.tmp"))


def test_credential_is_replaced_atomically(tmp_path: Path) -> None:
    state.write_credential(tmp_path, state.Secret("old"))
    state.write_credential(tmp_path, state.Secret("new"))
    assert state.read_credential(tmp_path).reveal() == "new"


@posix
def test_loose_credential_is_refused(tmp_path: Path) -> None:
    path = state.write_credential(tmp_path, state.Secret("tok-123"))
    os.chmod(path, 0o644)
    with pytest.raises(state.StateError, match="mode 0644") as info:
        state.read_credential(tmp_path)
    assert "tok-123" not in str(info.value)


@pytest.mark.parametrize("value", ["", "  ", "a\nb", "a b"])
def test_unusable_credential_values_are_refused(tmp_path: Path, value: str) -> None:
    with pytest.raises(state.StateError):
        state.write_credential(tmp_path, state.Secret(value))


def test_credential_is_stored_without_newline(tmp_path: Path) -> None:
    path = state.write_credential(tmp_path, state.Secret("mty1.a.b\n"))
    assert path.read_bytes() == b"mty1.a.b"


def test_missing_credential_names_the_fix(tmp_path: Path) -> None:
    with pytest.raises(state.StateError, match="maity join"):
        state.read_credential(tmp_path)


def test_secret_does_not_print() -> None:
    secret = state.Secret("tok-123")
    for shown in (str(secret), repr(secret), f"{secret}", f"{secret!r}", format(secret, "")):
        assert "tok-123" not in shown


def test_state_round_trip(tmp_path: Path) -> None:
    path = state.save_state(tmp_path / "s", {"hub": "https://hub.example", "cursor": 7})
    assert_private(path)
    assert state.load_state(tmp_path / "s") == {"hub": "https://hub.example", "cursor": 7}


def test_missing_state_is_empty(tmp_path: Path) -> None:
    assert state.load_state(tmp_path) == {}


def test_broken_state_is_refused(tmp_path: Path) -> None:
    path = state.save_state(tmp_path, {})
    path.write_text("[1, 2]")
    with pytest.raises(state.StateError, match="JSON object"):
        state.load_state(tmp_path)


@posix
def test_a_loose_state_dir_is_refused_not_chmodded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = tmp_path / "named"
    named.mkdir()
    named.chmod(0o755)
    monkeypatch.setenv(state.STATE_DIR_ENV, str(named))
    directory = state.resolve_state_dir()
    with pytest.raises(state.StateError, match="chmod 700"):
        state.write_credential(directory, state.Secret("tok"))
    assert mode(named) == 0o755
    assert not (named / "credential").exists()


@posix
def test_reading_refuses_a_loose_state_dir(tmp_path: Path) -> None:
    directory = tmp_path / "s"
    state.write_credential(directory, state.Secret("tok"))
    directory.chmod(0o750)
    with pytest.raises(state.StateError, match="0750"):
        state.read_credential(directory)


def test_secret_cannot_be_pickled_or_copied() -> None:
    import copy
    import pickle

    secret = state.Secret("tok-123")
    with pytest.raises(TypeError):
        pickle.dumps(secret)
    with pytest.raises(TypeError):
        copy.copy(secret)


def test_only_a_permission_error_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses a replace while another process holds the file for a moment."""
    monkeypatch.setattr(state, "REPLACE_TRIES", 3)
    monkeypatch.setattr(state, "REPLACE_PAUSE", 0)
    real = os.replace
    calls = []

    def busy_twice(src: Path, dst: Path) -> None:
        calls.append(src)
        if len(calls) < 3:
            raise PermissionError("held")
        real(src, dst)

    monkeypatch.setattr(os, "replace", busy_twice)
    path = state.save_state(tmp_path / "s", {"a": 1})
    assert len(calls) == 3
    assert state.load_state(path.parent) == {"a": 1}


def test_a_replace_still_held_after_the_last_try_fails_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "REPLACE_TRIES", 2)
    monkeypatch.setattr(state, "REPLACE_PAUSE", 0)

    def held(src: Path, dst: Path) -> None:
        raise PermissionError("held")

    monkeypatch.setattr(os, "replace", held)
    directory = tmp_path / "s"
    with pytest.raises(PermissionError):
        state.save_state(directory, {"a": 1})
    assert list(directory.iterdir()) == []


def test_the_temporary_file_is_beside_its_target_and_holds_the_text(tmp_path: Path) -> None:
    """`_write_temp`, the one writer behind a replaced file and a secret made once: what it
    hands to the last step is a new file in the target's directory, private, complete and
    closed, not yet in the target's place; once that step returned, the file is left to it."""
    (tmp_path / "d").mkdir()
    target = tmp_path / "d" / "state.json"
    handed: list[Path] = []

    def publish(tmp: Path) -> None:
        handed.append(tmp)
        assert tmp.parent == target.parent and tmp != target
        assert tmp.name.startswith(".state.json.") and tmp.name.endswith(".tmp")
        assert tmp.read_text(encoding="utf-8") == "text\n"
        assert not target.exists()
        if os.name != "nt":
            assert mode(tmp) == 0o600

    state._write_temp(target, "text\n", publish)
    assert [p.name for p in target.parent.iterdir()] == [handed[0].name]
    state._write_temp(target, "text\n", publish)
    assert handed[0] != handed[1]  # a name of its own each time


def _interrupt_after_the_close() -> Any:
    """A trace function that raises KeyboardInterrupt at the first statement `maity.state`
    runs once the temporary file it wrote (`fh`) is closed: after the write, before the file
    is put in its place. A bare `try:` line is passed over: it holds no operation, and an
    exception a trace function raises on it is not seen by the handlers around it (CPython
    3.13), which no interruption of the program itself could show."""
    fired: list[bool] = []

    def local(frame: Any, event: str, arg: Any) -> Any:
        written = frame.f_locals.get("fh")
        if event == "line" and not fired and written is not None and written.closed:
            if linecache.getline(state.__file__, frame.f_lineno).strip() != "try:":
                fired.append(True)
                raise KeyboardInterrupt
        return local

    def trace(frame: Any, event: str, arg: Any) -> Any:
        return local if frame.f_code.co_filename == state.__file__ else None

    return trace


@pytest.mark.parametrize("what", ["credential", "state", "secret"])
def test_an_interruption_between_the_write_and_its_place_leaves_no_temporary_file(
    tmp_path: Path, what: str
) -> None:
    """The file is written, synced and closed, and the interruption comes before it is
    replaced or linked into place: it is removed, as after any other failure."""
    directory = tmp_path / "s"
    directory.mkdir()
    state.make_private(directory)
    old = sys.gettrace()
    sys.settrace(_interrupt_after_the_close())
    try:
        with pytest.raises(KeyboardInterrupt):
            if what == "credential":
                state.write_credential(directory, state.Secret("tok-123"))
            elif what == "state":
                state.save_state(directory, {"a": 1})
            else:
                state.secret_once(directory / "env-secret")
    finally:
        sys.settrace(old)
    assert list(directory.iterdir()) == []


def test_a_temporary_file_that_cannot_be_written_out_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that fails leaves nothing: not from the helper, not from a state file or a
    credential replaced through it, and not from a secret made once."""

    def full(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    (tmp_path / "d").mkdir()
    with pytest.raises(OSError, match="No space left"):
        state._write_temp(tmp_path / "d" / "state.json", "text\n", os.unlink)
    assert list((tmp_path / "d").iterdir()) == []
    with pytest.raises(OSError, match="No space left"):
        state.write_credential(tmp_path / "c", state.Secret("tok-123"))
    with pytest.raises(OSError, match="No space left"):
        state.secret_once(tmp_path / "s" / "env-secret")
    assert list((tmp_path / "c").iterdir()) == [] and list((tmp_path / "s").iterdir()) == []


def test_a_secret_made_once_is_linked_into_place_and_never_replaces_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two processes race for the secret: the one that comes second finds the other's file
    at the link, keeps it and reads it back. A replace would have put its own over it."""
    path = tmp_path / "s" / "env-secret"
    theirs = "f" * 64
    real = os.link

    def link_after_the_other(src: Path, dst: Path) -> None:
        # the other process, just before
        state._write_temp(dst, theirs + "\n", lambda tmp: tmp.rename(dst))
        real(src, dst)

    def no_replace(src: Path, dst: Path) -> None:
        raise AssertionError("a secret made once is never put over another")

    monkeypatch.setattr(os, "link", link_after_the_other)
    monkeypatch.setattr(os, "replace", no_replace)
    assert state.secret_once(path) == theirs
    assert [p.name for p in path.parent.iterdir()] == ["env-secret"]


def test_a_secret_made_once_is_private_and_leaves_no_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "s" / "env-secret"
    value = state.secret_once(path)
    assert len(value) == 64 and path.read_text(encoding="utf-8") == value + "\n"
    assert [p.name for p in path.parent.iterdir()] == ["env-secret"]
    if os.name != "nt":
        assert mode(path) == 0o600 and mode(path.parent) == 0o700


def test_a_secret_whose_link_fails_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(src: Path, dst: Path) -> None:
        raise PermissionError("no links here")

    monkeypatch.setattr(os, "link", refused)
    with pytest.raises(PermissionError):
        state.secret_once(tmp_path / "s" / "env-secret")
    assert list((tmp_path / "s").iterdir()) == []


@posix
def test_a_new_state_dir_is_exactly_0700_whatever_the_umask(tmp_path: Path) -> None:
    """A umask can only take from `mkdir`'s mode; a directory the owner could not enter or
    write is what the chmod afterwards prevents."""
    before = os.umask(0o277)
    try:
        state._ensure_dir(tmp_path / "s")
    finally:
        os.umask(before)
    assert mode(tmp_path / "s") == 0o700


@posix
@pytest.mark.parametrize("loose", [False, True])
def test_another_users_file_names_the_way_out_and_who_else_reaches_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loose: bool
) -> None:
    """No chmod to offer for someone else's file, but the revoke hint, the owner and,
    when the mode lets them in, group and others."""
    directory = tmp_path / "s"
    state.write_credential(directory, state.Secret("tok"))
    if loose:
        directory.chmod(0o750)
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)
    with pytest.raises(state.StateError) as raised:
        state.check_private(directory, revoke="revoke it there")
    text = str(raised.value)
    assert f"belongs to another user (uid {me})" in text
    assert text.endswith("; revoke it there")
    assert ("group or others (mode 0750)" in text) is loose
    assert "chmod" not in text


@posix
@pytest.mark.parametrize("which", ["directory", "credential", "state"])
def test_a_state_directory_or_file_that_is_a_link_is_refused_and_not_followed(
    tmp_path: Path, which: str
) -> None:
    """tsk-ax5wn8f3mjfs item 4, the first case: the state directory and its files are checked
    without following a link; a link to a private directory or file is refused all the same."""
    real = tmp_path / "real"
    state.write_credential(real, state.Secret("tok"))
    state.save_state(real, {"a": 1})
    if which == "directory":
        directory = tmp_path / "linked"
        directory.symlink_to(real)
        with pytest.raises(state.StateError, match="is a symbolic link"):
            state.read_credential(directory)
        with pytest.raises(state.StateError, match="is a symbolic link"):
            state.write_credential(directory, state.Secret("tok2"))
        with pytest.raises(state.StateError, match="is a symbolic link"):
            state.prepare_for_join(directory)
        assert state.read_credential(real).reveal() == "tok"
        return
    directory = tmp_path / "s"
    state._ensure_dir(directory)
    name = {"credential": state.CREDENTIAL_FILE, "state": state.STATE_FILE}[which]
    (directory / name).symlink_to(real / name)
    with pytest.raises(state.StateError, match="is a symbolic link"):
        if which == "credential":
            state.read_credential(directory)
        else:
            state.load_state(directory)


@posix
def test_an_empty_linked_state_directory_is_not_tightened_through_the_link(
    tmp_path: Path,
) -> None:
    """A join's tightening (chmod 700 of an empty directory open to others) never reaches
    through a link to the directory behind it."""
    real = tmp_path / "real"
    real.mkdir()
    real.chmod(0o755)
    linked = tmp_path / "linked"
    linked.symlink_to(real)
    assert state.tighten_for_join(linked) is None
    with pytest.raises(state.StateError, match="is a symbolic link"):
        state.prepare_for_join(linked)
    assert mode(real) == 0o755


@posix
@pytest.mark.parametrize("target", ["private", "open-empty", "dangling"])
def test_a_linked_state_dir_named_in_the_environment_reaches_every_check_as_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """Review A2918: `resolve_state_dir` keeps the last part of MAITY_STATE_DIR as named, so a
    link there is refused by every reader and writer: one to a private directory with a
    session, one to an empty 0755 directory (not tightened through it), a dangling one (its
    target not created)."""
    real = tmp_path / "real"
    if target == "private":
        state.write_credential(real, state.Secret("tok"))
        state.save_state(real, {"a": 1})
    elif target == "open-empty":
        real.mkdir()
        real.chmod(0o755)
    linked = tmp_path / "linked"
    linked.symlink_to(real)
    monkeypatch.setenv(state.STATE_DIR_ENV, str(linked))
    directory = state.resolve_state_dir()
    assert directory == tmp_path.resolve() / "linked"
    assert directory.is_symlink()
    calls = (
        lambda: state.read_credential(directory),
        lambda: state.load_state(directory),
        lambda: state.write_credential(directory, state.Secret("tok2")),
        lambda: state.save_state(directory, {"b": 2}),
        lambda: state.prepare_for_join(directory),
    )
    for call in calls:
        with pytest.raises(state.StateError, match="is a symbolic link"):
            call()
    assert state.tighten_for_join(directory) is None
    if target == "private":
        assert state.read_credential(real).reveal() == "tok"
        assert state.load_state(real) == {"a": 1}
    elif target == "open-empty":
        assert mode(real) == 0o755
        assert list(real.iterdir()) == []
    else:
        assert not os.path.lexists(real)


@posix
@pytest.mark.parametrize("which", ["credential", "state"])
def test_a_dangling_link_as_a_state_file_is_refused_not_taken_for_absence(
    tmp_path: Path, which: str
) -> None:
    """Review A2918: `is_file()` follows a link and calls a dangling one missing; the link is
    refused before that, not read as no session or as an empty state."""
    directory = tmp_path / "s"
    state._ensure_dir(directory)
    name = {"credential": state.CREDENTIAL_FILE, "state": state.STATE_FILE}[which]
    (directory / name).symlink_to(tmp_path / "nowhere")
    with pytest.raises(state.StateError, match="is a symbolic link"):
        if which == "credential":
            state.read_credential(directory)
        else:
            state.load_state(directory)


@posix
@pytest.mark.parametrize("target", ["dangling", "file"])
def test_a_credential_link_is_refused_by_the_check_for_a_credential(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    target: str,
) -> None:
    """Review A2928: `has_credential` refuses a link as `read_credential` does, so a command
    says the link is refused, not that the clone has not joined; the hint that scans the
    state home for other hubs passes over it."""
    directory = tmp_path / "s"
    state._ensure_dir(directory)
    real = tmp_path / "real"
    if target == "file":
        state.write_credential(real, state.Secret("tok"))
    (directory / state.CREDENTIAL_FILE).symlink_to(real / state.CREDENTIAL_FILE)
    with pytest.raises(state.StateError, match="is a symbolic link"):
        state.has_credential(directory)
    monkeypatch.setenv(state.STATE_DIR_ENV, str(directory))
    assert cli.main(["api", "GET", "/me"]) != session_module.EXIT_OK
    captured = capsys.readouterr()
    assert "is a symbolic link" in captured.err
    assert "has not joined" not in captured.err and "Traceback" not in captured.err
    home = tmp_path / "home"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    (home / "maity").mkdir(parents=True)
    (home / "maity" / "h.example").symlink_to(directory)
    assert state.other_hub_hosts("x.example") == []


@posix
def test_loading_state_checks_the_state_dir_and_its_parent(tmp_path: Path) -> None:
    """Review A2918: `load_state` checks the directory as `read_credential` does: a loose one,
    and one in a parent anyone can write without a sticky bit, are refused."""
    parent = tmp_path / "open"
    parent.mkdir()
    directory = parent / "s"
    state.save_state(directory, {"a": 1})
    directory.chmod(0o755)
    with pytest.raises(state.StateError, match="mode 0755"):
        state.load_state(directory)
    directory.chmod(0o700)
    parent.chmod(0o777)
    try:
        with pytest.raises(state.StateError, match="written by anyone"):
            state.load_state(directory)
    finally:
        parent.chmod(0o700)
    assert state.load_state(directory) == {"a": 1}


@posix
def test_directories_created_above_the_state_dir_are_not_writable_by_others_under_umask_000(
    tmp_path: Path,
) -> None:
    """Review A2917: `mkdir(parents=True)` makes the missing parents 0777 minus the umask,
    under umask 000 a parent the checks refuse; they are made 0755, the state directory 0700,
    and a directory that was there already keeps its mode."""
    there = tmp_path / "there"
    there.mkdir()
    there.chmod(0o775)
    directory = there / "a" / "b" / "s"
    before = os.umask(0)
    try:
        state.write_credential(directory, state.Secret("tok"))
        assert state.read_credential(directory).reveal() == "tok"
    finally:
        os.umask(before)
    assert mode(there / "a") == 0o755
    assert mode(there / "a" / "b") == 0o755
    assert mode(directory) == 0o700
    assert mode(there) == 0o775


@posix
@pytest.mark.parametrize("umask", [0o022, 0o002])
def test_the_state_home_chain_a_join_makes_is_0700_and_an_existing_level_keeps_its_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, umask: int
) -> None:
    """tsk-dg2t4s0g35gy: every level a join outside a clone makes on the state home's chain
    (above the state home too) is 0700 under umask 022 and 002, so the home's environment
    secret in `<state home>/maity` is not refused; a level that was there keeps its mode."""
    there = tmp_path / "there"
    there.mkdir()
    there.chmod(0o755)
    monkeypatch.setenv("XDG_STATE_HOME", str(there / "local" / "state"))
    home = state._state_home()
    directory = home / "maity" / "hub.example" / "agent-b"
    before = os.umask(umask)
    try:
        state.prepare_for_join(directory)
        state.secret_once(home / "maity" / "env-secret")
    finally:
        os.umask(before)
    for level in (there / "local", home, home / "maity", home / "maity" / "hub.example"):
        assert mode(level) == 0o700, level
    assert mode(directory) == 0o700
    assert mode(there) == 0o755  # existed: never chmodded
    # A second identity below an existing 0755 host directory: that level keeps its mode.
    other = there / "other"
    other.mkdir()
    other.chmod(0o755)
    monkeypatch.setenv("XDG_STATE_HOME", str(other))
    (other / "maity").mkdir(mode=0o700)
    (other / "maity" / "hub.example").mkdir()
    (other / "maity" / "hub.example").chmod(0o755)
    state.prepare_for_join(state._state_home() / "maity" / "hub.example" / "agent-c")
    assert mode(other / "maity" / "hub.example") == 0o755
    assert mode(other / "maity" / "hub.example" / "agent-c") == 0o700


@posix
@pytest.mark.parametrize("sticky", [False, True])
def test_a_parent_anyone_can_write_is_refused_unless_it_is_sticky(
    tmp_path: Path, sticky: bool
) -> None:
    """Item 4, the second case: a parent others can write is refused unless it has the sticky
    bit, as the system's temp directory has (where a rescued credential may go)."""
    parent = tmp_path / "open"
    parent.mkdir()
    directory = parent / "s"
    state.write_credential(directory, state.Secret("tok"))
    parent.chmod(0o1777 if sticky else 0o777)
    try:
        if sticky:
            assert state.read_credential(directory).reveal() == "tok"
            state.check_private(directory)
        else:
            with pytest.raises(state.StateError, match="written by anyone") as raised:
                state.read_credential(directory)
            assert str(raised.value).endswith(f"; {state.REVOKE_SESSION_FOREIGN}")
            with pytest.raises(state.StateError, match="written by anyone"):
                state.prepare_for_join(directory)
    finally:
        parent.chmod(0o700)


@posix
@pytest.mark.parametrize("owner", ["mine", "another", "another-sticky"])
def test_a_parent_its_group_can_write_is_refused_only_when_another_user_owns_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner: str
) -> None:
    """Item 4, the third case: a group-writable parent of this user's own (a clone under
    umask 002) is accepted; one another user owns is refused, unless it is sticky (as `/tmp`
    is, root's and mode 1777)."""
    parent = tmp_path / "shared"
    parent.mkdir()
    directory = parent / "s"
    state.write_credential(directory, state.Secret("tok"))
    parent.chmod(0o1775 if owner == "another-sticky" else 0o775)
    me = os.getuid()
    real_stat = os.stat
    parent_real = os.path.realpath(parent)

    def stat_(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        """The parent as another user's (uid + 1) for "another…"; the rest as it is."""
        found = real_stat(path, *args, **kwargs)
        if owner == "mine" or str(path) != parent_real:
            return found
        fields = list(found)
        fields[stat.ST_UID] = me + 1
        return os.stat_result(fields)

    monkeypatch.setattr(os, "stat", stat_)
    if owner != "another":
        assert state.read_credential(directory).reveal() == "tok"
    else:
        with pytest.raises(state.StateError, match=f"another user \\(uid {me + 1}\\)") as raised:
            state.read_credential(directory)
        assert "its group can write" in str(raised.value)


@posix
def test_another_users_state_dir_by_default_names_a_directory_of_ones_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revoking alone leaves a `sudo maity join`'s directory where it was: the way on is an own
    directory and a new join."""
    directory = tmp_path / "s"
    state.write_credential(directory, state.Secret("tok"))
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)
    with pytest.raises(state.StateError) as raised:
        state.read_credential(directory)
    assert str(raised.value).endswith(f"; {state.REVOKE_SESSION_FOREIGN}")
    assert "MAITY_STATE_DIR" in state.REVOKE_SESSION_FOREIGN
