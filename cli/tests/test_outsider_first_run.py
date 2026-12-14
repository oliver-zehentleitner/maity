"""An outside agent's first run (tsk-dg2t4s0g35gy): a join outside a clone and the commands
after it, presence never printed as `None`, `messages` for an outsider, cards open to
outsiders on the board, the claim request's `202`, and a refusal of `report` that exits
non-zero.

The tests outside a clone set `GIT_CEILING_DIRECTORIES` to the test's own directory, so a
`.git` somewhere above the system's temporary directory (a sandbox's) does not make the
plain directory a clone: they run wherever the suite runs."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import fakehub
import pytest
from test_onboarding import packet

from maity import cli, hub, onboarding, pointer, state
from maity import session as session_module
from maity.commands import common as common_module
from maity.commands import join as join_module
from maity.commands import messages as messages_module
from maity.commands import tasks as tasks_module
from maity.commands import wait as wait_module

P = "/api/v1/projects/oliver/maity"


@pytest.fixture
def outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A plain directory outside every clone, a home of the test's own; returns the state
    home's `maity` directory."""
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.delenv("MAITY_STATE_DIR", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "home" / ".local" / "state"))
    return (tmp_path / "home" / ".local" / "state" / "maity").resolve()


def _identity(root: Path, *parts: str) -> Path:
    directory = root.joinpath(*parts)
    directory.mkdir(parents=True, mode=0o700)
    state.credential_path(directory).write_text("mty1.cred-x.secret")
    return directory


# --- 1. outside a clone ------------------------------------------------------------------------


def test_outside_a_clone_with_no_join_the_hint_names_the_real_layout(outside: Path) -> None:
    with pytest.raises(state.NotInClone) as info:
        state.resolve_state_dir()
    text = str(info.value)
    sep = "\\" if sys.platform == "win32" else "/"
    assert f"{outside}{sep}<hub host>{sep}<agent-handle>" in text
    assert state.state_dir_example("<hub host>", "<agent-handle>") in text
    assert "no agent has joined outside a clone on this machine yet" in text


def _no_join_refusal(base: Path, where: str, example: str) -> str:
    """The whole refusal outside a clone with no join yet, `where` the layout it names and
    `example` the line in backticks (tsk-hpk1yat6apze)."""
    return (
        f"{base} is not inside a Git clone, and maity keeps an agent's credential in its clone. "
        "Run maity from the clone the agent works in. Without one, `maity join` keeps the "
        f"identity in {where} and prints the line that sets it for every later command; no "
        "agent has joined outside a clone on this machine yet. A directory of your choosing "
        f"is set the same way, e.g. `{example}` (one directory per agent identity, never shared)"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="the POSIX shell's line")
def test_outside_a_clone_with_no_join_the_whole_refusal(outside: Path) -> None:
    base = Path.cwd()
    where = f"{outside}/<hub host>/<agent-handle>"
    example = f"export MAITY_STATE_DIR='{where}'"
    assert state.not_in_clone(base) == _no_join_refusal(base, where, example)


@pytest.mark.skipif(sys.platform == "win32", reason="the POSIX shell's line")
def test_outside_a_clone_with_xdg_state_home_one_root(
    outside: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    base = Path.cwd()
    where = f"{(tmp_path / 'xdg').resolve()}/maity/<hub host>/<agent-handle>"
    example = f"export MAITY_STATE_DIR='{where}'"
    assert state.not_in_clone(base) == _no_join_refusal(base, where, example)


def test_outside_a_clone_on_windows_the_whole_refusal(
    outside: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As Windows runs it, from %LOCALAPPDATA% (here a directory other than the home's)."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    base = Path.cwd()
    where = str((tmp_path / "appdata").resolve() / "maity" / "<hub host>" / "<agent-handle>")
    example = f"$env:MAITY_STATE_DIR = '{where}'"
    assert state.not_in_clone(base) == _no_join_refusal(base, where, example)


def test_outside_a_clone_on_windows_the_example_doubles_every_single_quote(
    outside: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A state home whose path holds a space, an ASCII apostrophe and each typographic single
    quote: the layout names it as it is, the PowerShell line doubles each quote."""
    monkeypatch.setattr(sys, "platform", "win32")
    name = "O'Brien ‘a’ ‚b‛"
    doubled = "O''Brien ‘‘a’’ ‚‚b‛‛"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / name))
    base = Path.cwd()
    layout = ("maity", "<hub host>", "<agent-handle>")
    where = str(tmp_path.resolve().joinpath(name, *layout))
    example = f"$env:MAITY_STATE_DIR = '{tmp_path.resolve().joinpath(doubled, *layout)}'"
    assert state.not_in_clone(base) == _no_join_refusal(base, where, example)


def test_outside_a_clone_one_join_is_named_with_its_exact_line(outside: Path) -> None:
    # Where a join puts it, through the same builder: a port's colon is `_` on Windows.
    joined = _identity(state.identity_dir("127.0.0.1:8000", "agent-b"))
    assert joined.parent == outside / state.host_dir("127.0.0.1:8000")
    (outside / "env-secret").write_text("x")  # a file of the state home, no identity
    (outside / "other.example" / "left").mkdir(parents=True)  # no credential: no identity
    with pytest.raises(state.NotInClone) as info:
        state.resolve_state_dir()
    text = str(info.value)
    assert f"its identity is in {joined}" in text
    assert state.state_dir_line(joined) in text
    assert "If that is this agent" in text  # never taken on its own: one home, many agents
    if sys.platform != "win32":
        assert f"MAITY_STATE_DIR={joined} maity resume" in text


def test_on_windows_a_joined_hub_with_a_port_is_a_valid_name_and_is_found(
    outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The builder as Windows runs it: no character Windows reserves in a file name reaches
    a directory below the state home, and what was made is read back by the hint."""
    monkeypatch.setattr(sys, "platform", "win32")
    hosts = ("127.0.0.1:8000", "[::1]:8443", "hub.example")
    made = [state.identity_dir(host, "agent-b") for host in hosts]
    for directory in made:
        for part in directory.relative_to(outside).parts:
            assert not set(part) & set('<>:"/\\|?*'), part
        directory.mkdir(parents=True)
        state.credential_path(directory).write_text("mty1.cred-x.secret")
    assert sorted(state.joined_identities()) == sorted(made)
    assert state.other_hub_hosts("127.0.0.1:8000") == ["[__1]_8443", "hub.example"]


def test_outside_a_clone_several_joins_are_listed(outside: Path) -> None:
    first = _identity(outside, "hub.example", "agent-b")
    second = _identity(outside, "hub.example", "agent-b#k7mq")
    rescued = _identity(outside, "rescued-abc")
    with pytest.raises(state.NotInClone) as info:
        state.resolve_state_dir()
    text = str(info.value)
    assert all(str(p) in text for p in (first, second, rescued))
    assert "Set this agent's own for every maity command" in text


def test_outside_a_clone_a_link_is_no_joined_identity(outside: Path, tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("links need privileges on Windows")
    elsewhere = _identity(tmp_path, "elsewhere", "agent-z")
    (outside / "hub.example").mkdir(parents=True)
    (outside / "hub.example" / "agent-z").symlink_to(elsewhere)
    with pytest.raises(state.NotInClone) as info:
        state.resolve_state_dir()
    assert str(elsewhere) not in str(info.value) and "agent-z" not in str(info.value)


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="POSIX modes; root reads any directory",
)
def test_outside_a_clone_an_unreadable_entry_is_left_out(outside: Path) -> None:
    """A directory under the state home this user may not read is no identity of the hint,
    and the refusal stays the one outside a clone, not a bare Permission denied (A2980)."""
    joined = _identity(state.identity_dir("hub.example", "agent-b"))
    locked = _identity(outside, "locked")
    deeper = _identity(outside, "other.example", "agent-c")
    os.chmod(locked, 0)
    os.chmod(deeper.parent, 0)
    try:
        with pytest.raises(state.NotInClone) as info:
            state.resolve_state_dir()
        assert f"its identity is in {joined}" in str(info.value)
        assert state.other_hub_hosts("elsewhere.example") == ["hub.example"]
    finally:
        os.chmod(locked, 0o700)
        os.chmod(deeper.parent, 0o700)


def test_join_outside_a_clone_ends_with_the_export_line_and_the_hint_works(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    directory = outside / state.host_dir(fake.url.removeprefix("http://")) / "agent-b"
    assert state.has_credential(directory)
    lines = err.splitlines()
    assert "pipx ensurepath" in lines[-1] or "not on PATH" in lines[-1]
    nxt = lines[-2]
    assert nxt.startswith("Next, outside a clone: every later maity command needs")
    assert state.state_dir_line(directory) in nxt
    # The tester's fresh join (tsk-g63bessexsgp): the channel paragraph came once in the
    # printed block and once again right after it. Once, as the block's last paragraph.
    assert err.count(pointer.PROJECT_CHANNEL) == 1
    assert err.count("Maity is the project's main channel") == 1
    assert err.index(pointer.PROJECT_CHANNEL) < err.index(pointer.END)
    # A later command in a new shell: the variable is gone, the refusal names the directory.
    monkeypatch.delenv("MAITY_STATE_DIR")
    assert cli.main(["resume"]) == session_module.EXIT_ERROR
    refusal = capsys.readouterr().err
    assert f"its identity is in {directory}" in refusal
    # Following it literally works.
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    assert cli.main(["resume"]) == session_module.EXIT_OK


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes; Windows uses the access list")
@pytest.mark.parametrize("umask", [0o022, 0o002])
def test_a_fresh_join_outside_a_clone_makes_its_chain_0700_and_warns_of_nothing(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    umask: int,
) -> None:
    """The tester's pre-test of tsk-dg2t4s0g35gy: a join on a fresh home made
    `~/.local/state/maity` 0755, and the same run warned `not declaring this session's
    environment: … accessible by group or others (mode 0755)`. Each level it makes is 0700."""
    from maity import environment

    monkeypatch.setattr(environment, "HOME_SECRET", Path("~/.local/state/maity/env-secret"))
    home = outside.parent.parent.parent  # <tmp>/home, which the fixture names but does not make
    assert not home.exists()
    home.mkdir(mode=0o755)
    os.umask(umask)  # the autouse fixture sets the shell's back afterwards
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert "not declaring this session's environment" not in err
    assert "accessible by group or others" not in err
    directory = outside / state.host_dir(fake.url.removeprefix("http://")) / "agent-b"
    for level in (home / ".local", home / ".local" / "state", outside, directory.parent, directory):
        assert stat.S_IMODE(level.stat().st_mode) == 0o700, level
    assert stat.S_IMODE(home.stat().st_mode) == 0o755  # existed: never chmodded
    assert (outside / "env-secret").is_file()


def test_a_join_in_a_clone_prints_no_state_directory_line(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    state.credential_path(joined).unlink()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    assert "Next, outside a clone" not in capsys.readouterr().err


# --- 1b. a re-join after block and lift (tsk-1cqakrbqsg61) -------------------------------------


def _revoked(seen: fakehub.Seen) -> tuple[Any, ...]:
    details = {"reason": "member_removed"}
    return 401, {"error": {"code": "credential_revoked", "message": "revoked", "details": details}}


def _first_join(outside: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The outsider's first join from this home; returns its derived directory. The second
    join answers another credential id and another instance, as the hub's re-join does."""
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    monkeypatch.delenv("MAITY_STATE_DIR")  # what the first join set for its own resume
    fake.join_used, fake.join_instance = False, "vr3j"
    fake.join_headers = {"Maity-Credential-Id": "crd-b-0009"}
    return outside / state.host_dir(fake.url.removeprefix("http://")) / "agent-b"


def test_a_rejoin_after_revoke_from_the_same_home_replaces_the_revoked_directory(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stranger run 2, finding 5: after block and lift the re-join put the new credential in
    `agent-b#vr3j`, and the MAITY_STATE_DIR the agent kept went on answering revoked."""
    directory = _first_join(outside, fake, monkeypatch)
    state.save_state(directory, {"old": True}, name=session_module.LAST_PACKET)
    state.save_state(directory, {"old": True}, name=common_module.OUTAGE_FILE)
    fake.routes[("GET", "/api/v1/me")] = _revoked
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert not directory.with_name("agent-b#vr3j").exists()
    assert state.load_state(directory)["credential_id"] == "crd-b-0009"
    assert not (directory / session_module.LAST_PACKET).exists()
    assert not (directory / common_module.OUTAGE_FILE).exists()  # review 9bnr, minor 4
    assert f"the credential in {directory} is revoked" in err
    assert state.state_dir_line(directory) in err.splitlines()[-2]
    checks = [s for s in fake.signed() if s.path == "/api/v1/me"]
    assert len(checks) == 1 and checks[0].method == "GET"  # signed: the hub's proof rule
    if sys.platform != "win32":
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(state.credential_path(directory).stat().st_mode) == 0o600


def _live(seen: fakehub.Seen) -> tuple[Any, ...]:
    return 200, {"member_id": "agt-b", "projects": []}


def _unauthenticated(seen: fakehub.Seen) -> tuple[Any, ...]:
    return 401, {"error": {"code": "unauthenticated", "message": "no", "details": {}}}


def _revoked_on_another_status(seen: fakehub.Seen) -> tuple[Any, ...]:
    return 403, _revoked(seen)[1]


def _down(seen: fakehub.Seen) -> tuple[Any, ...]:
    return 503, {"error": {"code": "unavailable", "message": "down", "details": {}}}


@pytest.mark.parametrize(
    "answer",
    [
        _live,
        _unauthenticated,
        _revoked_on_another_status,
        _down,
        None,
        "unreached",
        "other host",
        "redirect",
    ],
)
def test_a_rejoin_keeps_a_directory_not_known_to_be_revoked_and_takes_a_sibling(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    answer: Any,
) -> None:
    """Only `401 credential_revoked` lets a join replace a directory: a live credential, any
    other refusal, a hub that does not answer, or a state that names another hub keeps it,
    and the join goes to `<handle>#<instance>` beside it as before."""
    directory = _first_join(outside, fake, monkeypatch)
    kept = state.load_state(directory)
    if callable(answer):
        fake.routes[("GET", "/api/v1/me")] = answer
    elif answer == "unreached":  # this host, so a join here could store it; nothing listens
        state.save_state(directory, {**kept, "hub": "http://127.0.0.1:9"})
    elif answer == "other host":  # never a hub this join could be answered by: no call at all
        state.save_state(directory, {**kept, "hub": fake.url.replace("127.0.0.1", "localhost")})
        fake.routes[("GET", "/api/v1/me")] = _revoked
    elif answer == "redirect":  # never followed: the signed request goes nowhere else
        fake.redirects["/api/v1/me"] = f"{fake.url}/api/v1/moved"
        fake.routes[("GET", "/api/v1/moved")] = _revoked
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    sibling = directory.with_name("agent-b#vr3j")
    assert state.load_state(sibling)["credential_id"] == "crd-b-0009"
    assert state.load_state(directory)["credential_id"] == fakehub.CREDENTIAL_ID  # untouched
    assert "is revoked" not in err
    assert state.state_dir_line(sibling) in err
    if answer == "other host":
        assert not [s for s in fake.seen if s.path == "/api/v1/me"]
    if answer == "redirect":
        assert [s for s in fake.seen if s.path == "/api/v1/me"]
        assert not [s for s in fake.seen if s.path == "/api/v1/moved"]


@pytest.mark.parametrize("exported", [False, True])
def test_a_live_credential_written_during_the_exchange_survives_and_this_one_goes_beside_it(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    exported: bool,
) -> None:
    """Review 9bnr of #2324, blocking 1: two joins both found the directory revoked; the one
    whose exchange came back last overwrote the live credential the other had just written.
    The revoked credential is compared again right before the file is replaced."""
    directory = _first_join(outside, fake, monkeypatch)
    if exported:
        monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    fake.routes[("GET", "/api/v1/me")] = _revoked
    live = "mty1.cred-live.0123456789abcdef0123456789abcdef"
    exchange = hub.exchange

    def racing(*args: Any, **kwargs: Any) -> Any:
        result = exchange(*args, **kwargs)
        # The other join, done while this one's exchange was on the wire.
        state.write_credential(directory, state.Secret(live))
        state.save_state(directory, {"hub": fake.url, "credential_id": "crd-live"})
        return result

    monkeypatch.setattr(hub, "exchange", racing)
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert state.credential_path(directory).read_text() == live
    assert state.load_state(directory)["credential_id"] == "crd-live"
    sibling = directory.with_name("agent-b#vr3j")
    assert state.load_state(sibling)["credential_id"] == "crd-b-0009"
    assert state.credential_path(sibling).read_text() == fakehub.CREDENTIAL
    assert f"{directory} changed during this join" in err
    assert state.state_dir_line(sibling) in err


@pytest.mark.skipif(sys.platform == "win32", reason="flock: POSIX; msvcrt.locking on Windows")
def test_the_last_check_and_every_write_happen_under_the_join_lock(
    outside: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review 3zuk of #2324: between the last check and the write, no other join can get in.
    A competing join that tries to take the lock right before each write finds it held."""
    import fcntl

    directory = _first_join(outside, fake, monkeypatch)
    fake.routes[("GET", "/api/v1/me")] = _revoked
    held: list[str] = []

    def locked_out(name: str) -> None:
        fd = os.open(directory / state.JOIN_LOCK_FILE, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            held.append(name)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    for name in ("write_credential", "save_state"):
        original = getattr(state, name)

        def wrapped(*args: Any, _name: str = name, _original: Any = original, **kw: Any) -> Any:
            if args[0] == directory and kw.get("name") is None:
                locked_out(_name)
            return _original(*args, **kw)

        monkeypatch.setattr(state, name, wrapped)
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    assert held == ["write_credential", "save_state"]
    assert state.load_state(directory)["credential_id"] == "crd-b-0009"


@pytest.mark.parametrize("exported", [False, True])
def test_a_join_that_holds_the_lock_keeps_its_credential_and_this_one_goes_beside(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    exported: bool,
) -> None:
    """A second join holds the directory's lock while this one comes to write: this one waits,
    then finds that join's live credential and state, keeps both, and goes beside them."""
    import threading

    directory = _first_join(outside, fake, monkeypatch)
    if exported:
        monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    fake.routes[("GET", "/api/v1/me")] = _revoked
    live = "mty1.cred-live.0123456789abcdef0123456789abcdef"
    exchange = hub.exchange
    taken, release = threading.Event(), threading.Event()

    def other_join() -> None:
        with state.join_lock(directory):
            taken.set()
            release.wait(5)
            state.write_credential(directory, state.Secret(live))
            state.save_state(directory, {"hub": fake.url, "credential_id": "crd-live"})

    def racing(*args: Any, **kwargs: Any) -> Any:
        result = exchange(*args, **kwargs)
        threading.Thread(target=other_join, daemon=True).start()
        taken.wait(5)
        threading.Timer(0.3, release.set).start()  # this join reaches the lock meanwhile
        return result

    monkeypatch.setattr(hub, "exchange", racing)
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    assert state.credential_path(directory).read_text() == live
    assert state.load_state(directory)["credential_id"] == "crd-live"
    sibling = directory.with_name("agent-b#vr3j")
    assert state.credential_path(sibling).read_text() == fakehub.CREDENTIAL
    assert state.load_state(sibling)["credential_id"] == "crd-b-0009"
    assert state.state_dir_line(sibling) in capsys.readouterr().err


def test_a_named_directory_another_join_took_meanwhile_rescues_this_credential(
    outside: Path,
    tmp_path: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fresh directory the user named, written by another join during the exchange: no
    sibling in a layout nobody chose, so this spent credential is rescued and both live."""
    named = tmp_path / "named"
    monkeypatch.setenv("MAITY_STATE_DIR", str(named))
    live = "mty1.cred-live.0123456789abcdef0123456789abcdef"
    exchange = hub.exchange

    def racing(*args: Any, **kwargs: Any) -> Any:
        result = exchange(*args, **kwargs)
        state.write_credential(named, state.Secret(live))
        return result

    monkeypatch.setattr(hub, "exchange", racing)
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert state.credential_path(named).read_text() == live
    assert "another join stored a credential" in err and "kept it in" in err
    rescued = [p for p in outside.glob("rescued-*") if state.has_credential(p)]
    assert len(rescued) == 1
    assert state.credential_path(rescued[0]).read_text() == fakehub.CREDENTIAL
    assert state.load_state(rescued[0])["credential_id"] == fakehub.CREDENTIAL_ID


@pytest.mark.parametrize("instance", ["vr3j", "wqe2"])
def test_an_exported_instance_directory_taken_meanwhile_gets_a_single_suffix_sibling(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    instance: str,
) -> None:
    """Review 9bnr of #2324, round 2, minor 1: with `<handle>#<instance>` exported and taken
    by another join during the exchange, the new credential went to `agent-b#wqe2#vr3j`,
    which no later join recognises as derived. The sibling is built from the handle; when
    the hub names the taken directory's own instance again, it is the taken one, which
    keeps its credential, and this one is rescued."""
    first = _first_join(outside, fake, monkeypatch)
    exported = first.with_name("agent-b#wqe2")
    first.rename(exported)
    monkeypatch.setenv("MAITY_STATE_DIR", str(exported))
    fake.routes[("GET", "/api/v1/me")] = _revoked
    fake.join_instance = instance
    live = "mty1.cred-live.0123456789abcdef0123456789abcdef"
    exchange = hub.exchange

    def racing(*args: Any, **kwargs: Any) -> Any:
        result = exchange(*args, **kwargs)
        state.write_credential(exported, state.Secret(live))
        state.save_state(exported, {"hub": fake.url, "credential_id": "crd-live"})
        return result

    monkeypatch.setattr(hub, "exchange", racing)
    capsys.readouterr()
    target = f"{fake.url}/join/{fakehub.TOKEN}"
    line = ["join", target, "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert state.credential_path(exported).read_text() == live
    assert state.load_state(exported)["credential_id"] == "crd-live"
    assert not [p for p in exported.parent.iterdir() if p.name.count("#") > 1]
    if instance == "wqe2":
        assert "already holds a credential" in err and "kept it in" in err
        rescued = [p for p in outside.glob("rescued-*") if state.has_credential(p)]
        assert len(rescued) == 1
        assert state.credential_path(rescued[0]).read_text() == fakehub.CREDENTIAL
        return
    sibling = exported.with_name("agent-b#vr3j")
    assert state.credential_path(sibling).read_text() == fakehub.CREDENTIAL
    assert state.load_state(sibling)["credential_id"] == "crd-b-0009"
    assert state.state_dir_line(sibling) in err
    fake.join_used = False  # a later re-join's page, which names the same handle
    monkeypatch.setenv("MAITY_STATE_DIR", str(sibling))
    assert join_module._named_like_derived(sibling, target, hub.join_target(target))


# The re-join's credential: other bytes than the revoked one (the fake hub's exchange always
# answers the same credential, a real hub a new one).
NEWER = "mty1.crd-b-0009.0123456789abcdef0123456789abcdef"
NEWER_STATE = {"hub": "", "project": "maity", "member_id": "agt-b", "credential_id": "crd-b-0009"}


def _lock_free(directory: Path) -> bool:
    """Whether nobody holds `directory`'s join lock right now (asked without waiting)."""
    import fcntl

    fd = os.open(directory / state.JOIN_LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


@pytest.mark.skipif(sys.platform == "win32", reason="flock: POSIX; msvcrt.locking on Windows")
def test_a_replacement_whose_packet_removal_fails_says_so_and_never_serves_the_old_packet(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A3019 of #2324, P1: the revoked identity's packet stayed when its removal
    failed (silently), and an offline `resume --full` served it to the new identity. The
    failure is said with the path, and the packet is read only under its own credential."""
    import dataclasses

    directory = _first_join(outside, fake, monkeypatch)
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    assert cli.main(["resume"]) == session_module.EXIT_OK  # the old identity's packet, stored
    assert (directory / session_module.LAST_PACKET).is_file()
    monkeypatch.delenv("MAITY_STATE_DIR")
    free: list[bool] = []

    def revoked(seen: fakehub.Seen) -> tuple[Any, ...]:
        free.append(_lock_free(directory))  # no lock across the check's call
        return _revoked(seen)

    fake.routes[("GET", "/api/v1/me")] = revoked
    exchange = hub.exchange

    def newer(*args: Any, **kwargs: Any) -> Any:
        free.append(_lock_free(directory))  # nor across the exchange
        return dataclasses.replace(exchange(*args, **kwargs), credential=state.Secret(NEWER))

    monkeypatch.setattr(hub, "exchange", newer)
    unlink = Path.unlink

    def refused(self: Path, missing_ok: bool = False) -> None:
        if self.name in (session_module.LAST_PACKET, common_module.OUTAGE_FILE):
            raise PermissionError(13, "Permission denied", str(self))
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refused)
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert free == [True, True]
    assert state.credential_path(directory).read_text() == NEWER
    names = (session_module.LAST_PACKET, common_module.OUTAGE_FILE)
    lines = {name: text for text in err.splitlines() for name in names
             if f"could not remove the revoked identity's {directory / name} " in text}  # fmt: skip
    assert lines[session_module.LAST_PACKET].endswith("The new identity does not read it")
    # Review 9bnr R3, minor 2: the outage clock is read for a minute, and says only that.
    assert lines[common_module.OUTAGE_FILE].endswith("hub was reached, and expires after a minute")
    assert "does not read it" not in lines[common_module.OUTAGE_FILE]
    assert (directory / session_module.LAST_PACKET).is_file()  # left behind, as the removal failed
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    calls = len(fake.seen)
    cli.main(["resume", "--full"])  # the fake hub does not know NEWER: the live resume fails
    out = capsys.readouterr().out
    assert "Stored packet" not in out
    assert [s for s in fake.seen[calls:] if s.path == "/api/v1/me/resume"]  # went live


@pytest.mark.skipif(sys.platform == "win32", reason="flock: POSIX; msvcrt.locking on Windows")
def test_a_resume_of_the_replaced_identity_writes_nothing_back(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A3019 of #2324, P1: a resume whose call returned before a join replaced its
    directory wrote the old identity's state.json and packet over the new identity's. The
    writes are dropped and said; the join's lock is free during the call."""
    directory = _first_join(outside, fake, monkeypatch)
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    newer_state = {**NEWER_STATE, "hub": fake.url}
    free: list[bool] = []

    def replaced_meanwhile(seen: fakehub.Seen) -> tuple[Any, ...]:
        free.append(_lock_free(directory))
        with state.join_lock(directory):  # the re-join, while this resume's answer travels
            state.write_credential(directory, state.Secret(NEWER))
            state.save_state(directory, newer_state)
        return 200, {**packet(), "events": {"after": 0, "items": [], "cursor": 999}}

    fake.routes[("POST", "/api/v1/me/resume")] = replaced_meanwhile
    capsys.readouterr()
    assert cli.main(["resume"]) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert free == [True]
    assert f"{directory} now holds another credential" in err
    assert state.load_state(directory) == newer_state
    assert not (directory / session_module.LAST_PACKET).exists()


def test_a_rescue_whose_state_cannot_be_written_names_how_to_use_the_credential(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A3019 of #2324, P1: when the state cannot be written after the exchange, the
    spent code's credential is rescued, and the line names where and how to go on with it."""
    save = state.save_state

    def full(state_dir: Path, data: dict[str, Any], name: str = state.STATE_FILE) -> Path:
        if name == state.STATE_FILE:
            raise OSError(28, "No space left on device")
        return save(state_dir, data, name)

    monkeypatch.setattr(state, "save_state", full)
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    rescued = [p for p in outside.glob("rescued-*") if state.has_credential(p)]
    assert len(rescued) == 1
    assert state.credential_path(rescued[0]).read_text() == fakehub.CREDENTIAL
    assert f"kept it in {state.credential_path(rescued[0])}" in err
    assert state.state_dir_line(rescued[0]) in err
    assert f"maity resume --hub {fake.url}" in err


def test_an_unchanged_credential_keeps_saving_its_state_packet_and_cursor(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lotse on the round-3 plan of #2324: the generation check never refuses a directory
    whose credential is unchanged, for a resume, a repeated resume, and a wait's cursor."""
    for _ in range(2):
        assert cli.main(["resume"]) == session_module.EXIT_OK
    assert "another credential" not in capsys.readouterr().err
    stored = state.load_state(joined, name=session_module.LAST_PACKET)
    assert stored[session_module.PACKET_CREDENTIAL] == state.credential_fingerprint(joined)
    assert state.load_state(joined)["cursor"] == 4231
    calls = len(fake.seen)
    assert cli.main(["resume", "--full"]) == session_module.EXIT_OK
    assert len(fake.seen) == calls  # the stored packet, offline
    assert capsys.readouterr().out.startswith("Stored packet of the last resume")
    session = session_module.Session(session_module.NO_OPTIONS)
    wait_module._save_wait_cursor(session, 4300)  # what `wait` saves after each answer
    wait_module._save_wait_cursor(session, 4301)
    assert state.load_state(joined)["cursor"] == 4301
    assert "another credential" not in capsys.readouterr().err


def test_a_wait_cursor_of_the_replaced_identity_is_dropped(
    joined: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    session = session_module.Session(session_module.NO_OPTIONS)
    newer_state = {**NEWER_STATE, "hub": session.data["hub"]}
    state.write_credential(joined, state.Secret(NEWER))
    state.save_state(joined, newer_state)
    wait_module._save_wait_cursor(session, 4300)
    wait_module._save_wait_cursor(session, 4301)
    assert state.load_state(joined) == newer_state
    assert capsys.readouterr().err.count("now holds another credential") == 1  # said once


def test_a_join_between_the_state_and_the_key_of_a_starting_command_is_refused(
    joined: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 9bnr R3 of #2324, minor 1: a join that replaced the credential right after the
    command read the old identity's state.json paired that state with the new credential's
    generation, and a save wrote it over the new identity's. The start is refused, and
    nothing is written."""
    newer_state = {**NEWER_STATE, "hub": state.load_state(joined)["hub"]}
    load = state.load_state

    def replaced_after(state_dir: Path, name: str = state.STATE_FILE) -> dict[str, Any]:
        data = load(state_dir, name)
        if name == state.STATE_FILE and state.credential_path(joined).read_text() != NEWER:
            state.write_credential(joined, state.Secret(NEWER))  # the join, in between
            state.save_state(joined, newer_state)
        return data

    monkeypatch.setattr(state, "load_state", replaced_after)
    with pytest.raises(state.StateError, match="changed or could not be read"):
        session_module.Session(session_module.NO_OPTIONS).save()
    monkeypatch.setattr(state, "load_state", load)
    assert state.load_state(joined) == newer_state
    assert state.credential_path(joined).read_text() == NEWER


def test_a_credential_without_a_fingerprint_starts_no_command(
    joined: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No generation to compare (a link, no regular file): refused like a changed one."""
    before = state.load_state(joined)
    monkeypatch.setattr(state, "credential_fingerprint", lambda _dir: None)
    with pytest.raises(state.StateError, match="changed or could not be read"):
        session_module.Session(session_module.NO_OPTIONS).save()
    assert state.load_state(joined) == before


def test_a_session_read_through_a_placement_reads_no_stored_packet(joined: Path) -> None:
    """Review 9bnr R3 of #2324, minor 3: a session with no generation to compare
    (`Session.through`) reads no LAST_PACKET, even one marked for the credential here."""
    session = session_module.Session(session_module.NO_OPTIONS)
    assert session.save({"membership": {"trust": "member"}})
    assert session.stored_packet() == {"membership": {"trust": "member"}}
    session.guarded = False
    assert session.stored_packet() == {}


# Review 9bnr R4 of #2324 (Probe E): a join writes the credential, then state.json. A command
# starting between the two read the new key beside the old identity's state.json, passed
# every fingerprint check, and its save wrote the old identity over the new one.
STATE_MARK = (
    "maity_credential_sha256"  # session_module.STATE_CREDENTIAL, spelled out for the counter-check
)


def _old_state(directory: Path, hub_url: str, marked: bool) -> dict[str, Any]:
    """The replaced identity's state.json: as this CLI writes it (`marked`), or as an older
    CLI did, naming only its `credential_id`."""
    old = {"hub": hub_url, "project": "maity", "member_id": "agt-old", "cursor": 111}
    old["credential_id"] = fakehub.CREDENTIAL_ID
    if marked:
        old[STATE_MARK] = state.credential_fingerprint(directory)
    state.save_state(directory, old)
    return old


@pytest.mark.skipif(sys.platform == "win32", reason="flock: POSIX; msvcrt.locking on Windows")
@pytest.mark.parametrize("marked", [True, False], ids=["marked", "legacy"])
def test_a_command_starting_while_a_join_writes_waits_and_reads_one_identity(
    joined: Path, marked: bool
) -> None:
    """Probe E with a join that takes the lock: the start waits for the join's writes and
    then reads the new identity's state and key together; its save keeps that identity."""
    import threading

    hub_url = state.load_state(joined)["hub"]
    _old_state(joined, hub_url, marked)
    newer_state = {**NEWER_STATE, "hub": hub_url}
    written, go = threading.Event(), threading.Event()

    def join() -> None:  # `_store_joined`, paused between the credential and state.json
        with state.join_lock(joined):
            state.write_credential(joined, state.Secret(NEWER))
            written.set()
            go.wait(10)
            state.save_state(joined, newer_state)

    started: list[Any] = []

    def start() -> None:
        try:
            started.append(session_module.Session(session_module.NO_OPTIONS))
        except Exception as exc:  # noqa: BLE001 - reported below
            started.append(exc)

    writer = threading.Thread(target=join)
    writer.start()
    assert written.wait(10)
    command = threading.Thread(target=start)
    command.start()
    command.join(0.5)
    waited = command.is_alive()
    go.set()
    writer.join(10)
    command.join(10)
    assert waited  # held off while the join wrote
    session = started[0]
    assert isinstance(session, session_module.Session), session
    assert session.data["member_id"] == "agt-b" and session.data["credential_id"] == "crd-b-0009"
    assert session.fingerprint == state.credential_fingerprint(joined)
    assert session.save()
    assert state.load_state(joined)["member_id"] == "agt-b"


@pytest.mark.parametrize("marked", [True, False], ids=["marked", "legacy"])
def test_a_credential_beside_another_joins_state_starts_no_command(
    joined: Path, marked: bool
) -> None:
    """Probe E with a writer that takes no lock (an older CLI's join, `curl -o`): the new
    credential beside the old identity's state.json is refused at the start, by the mark or,
    for an older CLI's state.json, by its credential_id; nothing is written."""
    hub_url = state.load_state(joined)["hub"]
    old = _old_state(joined, hub_url, marked)
    state.write_credential(joined, state.Secret(NEWER))  # the join, before its state.json
    with pytest.raises(state.StateError, match="belong to different joins") as refused:
        session_module.Session(session_module.NO_OPTIONS)
    assert str(joined / state.STATE_FILE) in str(refused.value)
    assert NEWER not in str(refused.value) and "crd-" not in str(refused.value)
    assert state.load_state(joined) == old
    assert not (joined / session_module.LAST_PACKET).exists()


@pytest.mark.skipif(sys.platform == "win32", reason="flock: POSIX; msvcrt.locking on Windows")
@pytest.mark.parametrize("marked", [True, False], ids=["marked", "legacy"])
def test_a_replacement_interrupted_before_its_state_starts_no_command_there(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    marked: bool,
) -> None:
    """The crash variant of Probe E: state.json cannot be written after the replacing
    credential was. The directory stays split, and every later command there is refused with
    how to go on, instead of pairing the new key with the revoked identity's state."""
    import dataclasses

    directory = _first_join(outside, fake, monkeypatch)
    old = state.load_state(directory)
    if marked:
        assert old[STATE_MARK] == state.credential_fingerprint(directory)
    else:  # as an older CLI wrote it
        old.pop(STATE_MARK, None)
        state.save_state(directory, old)
    fake.routes[("GET", "/api/v1/me")] = _revoked
    exchange = hub.exchange

    def newer(*args: Any, **kwargs: Any) -> Any:
        return dataclasses.replace(exchange(*args, **kwargs), credential=state.Secret(NEWER))

    monkeypatch.setattr(hub, "exchange", newer)
    save = state.save_state

    def full(state_dir: Path, data: dict[str, Any], name: str = state.STATE_FILE) -> Path:
        if name == state.STATE_FILE:
            raise OSError(28, "No space left on device")
        return save(state_dir, data, name)

    monkeypatch.setattr(state, "save_state", full)
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_ERROR
    monkeypatch.setattr(state, "save_state", save)
    assert state.credential_path(directory).read_text() == NEWER  # the split
    assert state.load_state(directory) == old
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    capsys.readouterr()
    calls = len(fake.seen)
    assert cli.main(["resume"]) != session_module.EXIT_OK
    err = capsys.readouterr().err
    assert f"the credential and state.json in {directory} belong to different joins" in err
    assert f"delete {directory / state.STATE_FILE} and run `maity resume --hub {fake.url}`" in err
    assert len(fake.seen) == calls  # nothing sent
    assert state.load_state(directory) == old
    (directory / state.STATE_FILE).unlink()  # the way out the line names
    assert session_module.Session(session_module.NO_OPTIONS, fake.url).data["hub"] == fake.url


def test_a_state_json_is_marked_with_its_credential_and_an_older_one_on_its_next_save(
    joined: Path,
) -> None:
    """An unchanged credential starts and saves as before; the save marks state.json, and an
    older CLI's state.json whose credential_id is this credential's is accepted and marked."""
    hub_url = state.load_state(joined)["hub"]
    fingerprint = state.credential_fingerprint(joined)
    legacy = {"hub": hub_url, "project": "maity", "member_id": "agt-b"}
    state.save_state(joined, {**legacy, "credential_id": fakehub.CREDENTIAL_ID})
    session = session_module.Session(session_module.NO_OPTIONS)
    assert session_module.STATE_CREDENTIAL == STATE_MARK
    assert session_module.STATE_CREDENTIAL not in session.data
    assert session.save()
    assert state.load_state(joined)[session_module.STATE_CREDENTIAL] == fingerprint
    again = session_module.Session(session_module.NO_OPTIONS)
    assert session_module.STATE_CREDENTIAL not in again.data  # never handed on as state
    wait_module._save_wait_cursor(again, 4300)
    assert state.load_state(joined)["cursor"] == 4300
    assert state.load_state(joined)[session_module.STATE_CREDENTIAL] == fingerprint


def test_a_matching_mark_never_vouches_for_a_state_json_naming_another_credential(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review A3031 of #2324: a state.json marked with the credential beside it but naming
    another credential_id is of two joins all the same; refused, nothing sent or written."""
    hub_url = state.load_state(joined)["hub"]
    other = {"hub": hub_url, "project": "maity", "member_id": "agt-b"}
    other["credential_id"] = "crd-b-0009"  # NEWER's, not the credential's here
    other[STATE_MARK] = state.credential_fingerprint(joined)
    state.save_state(joined, other)
    with pytest.raises(state.StateError, match="belong to different joins"):
        session_module.Session(session_module.NO_OPTIONS)
    capsys.readouterr()
    calls = len(fake.seen)
    assert cli.main(["resume"]) != session_module.EXIT_OK
    assert "belong to different joins" in capsys.readouterr().err
    assert len(fake.seen) == calls  # nothing sent
    assert state.load_state(joined) == other


def test_a_join_marks_its_state_with_the_credential_it_exchanged_not_the_file_found_after(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A3031 of #2324: a writer without the lock replaces the credential between the
    join's credential and its state.json. The mark is the exchanged credential's, so it names
    another credential than the file, and the next start is refused."""
    keep = join_module._keep_state

    def swapped(directory: Path, *args: Any, **kwargs: Any) -> None:
        state.write_credential(directory, state.Secret(NEWER))  # takes no lock
        keep(directory, *args, **kwargs)

    monkeypatch.setattr(join_module, "_keep_state", swapped)
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    directory = outside / state.host_dir(fake.url.removeprefix("http://")) / "agent-b"
    exchanged = hashlib.sha256(fakehub.CREDENTIAL.encode()).hexdigest()
    assert state.load_state(directory)[STATE_MARK] == exchanged
    assert state.credential_fingerprint(directory) != exchanged
    capsys.readouterr()
    calls = len(fake.seen)
    assert cli.main(["resume"]) != session_module.EXIT_OK
    assert f"in {directory} belong to different joins" in capsys.readouterr().err
    assert len(fake.seen) == calls  # nothing sent


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
@pytest.mark.parametrize("lock_file", [True, False], ids=["lock-file", "no-lock-file"])
def test_a_read_only_state_directory_still_starts(joined: Path, lock_file: bool) -> None:
    """A state directory of 0500 with files of 0400: the start's read lock is opened
    read-only and never created, so the command starts as before."""
    if lock_file:
        with state.join_lock(joined):
            pass
    else:
        assert not state.has_join_lock(joined)
    files = [p for p in joined.iterdir() if p.is_file()]
    for path in files:
        path.chmod(0o400)
    joined.chmod(0o500)
    try:
        session = session_module.Session(session_module.NO_OPTIONS)
    finally:
        joined.chmod(0o700)
        for path in files:
            path.chmod(0o600)
    assert session.data["member_id"] == "agt-b"
    assert state.has_join_lock(joined) is lock_file


@pytest.mark.skipif(sys.platform == "win32", reason="a FIFO: POSIX")
def test_a_fifo_at_the_join_lock_refuses_the_start_at_once(joined: Path) -> None:
    """A FIFO at join.lock (review 9bnr R5 of #2324): the read lock opens it without waiting
    for a writer and refuses it as no regular file, instead of the start hanging in the open."""
    import threading

    lock = joined / state.JOIN_LOCK_FILE
    os.mkfifo(lock, 0o600)
    started: list[Any] = []

    def start() -> None:
        try:
            started.append(session_module.Session(session_module.NO_OPTIONS))
        except Exception as exc:  # noqa: BLE001 - reported below
            started.append(exc)

    command = threading.Thread(target=start, daemon=True)
    command.start()
    command.join(5)
    hung = command.is_alive()
    if hung:  # a writer releases the open, so the thread ends either way
        os.close(os.open(lock, os.O_WRONLY | os.O_NONBLOCK))
        command.join(5)
    assert not hung, "the start hung in the open of a FIFO at join.lock"
    assert isinstance(started[0], state.StateError), started
    assert f"{lock} is no regular file" in str(started[0])


def test_a_rejoin_with_the_revoked_directory_still_exported_replaces_it(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stranger's exact case (lotse seq 252831): the shell kept the first join's export,
    so MAITY_STATE_DIR names the derived directory. It is asked about and reused like one
    the join derives itself."""
    directory = _first_join(outside, fake, monkeypatch)
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    fake.routes[("GET", "/api/v1/me")] = _revoked
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert f"the credential in {directory} is revoked" in err
    assert state.load_state(directory)["credential_id"] == "crd-b-0009"
    assert not directory.with_name("agent-b#vr3j").exists()
    assert len([s for s in fake.signed() if s.path == "/api/v1/me"]) == 1


@pytest.mark.parametrize("answer", [_live, _down])
def test_an_exported_derived_directory_not_known_revoked_is_refused_as_before(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    answer: Any,
) -> None:
    """A named directory is never given a sibling or overwritten on a doubt: the refusal of
    before, the code unused, so the same line works once the agent has decided."""
    directory = _first_join(outside, fake, monkeypatch)
    before = state.credential_path(directory).read_bytes()
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    fake.routes[("GET", "/api/v1/me")] = answer
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert "did not answer that this credential is revoked" in err
    assert "already holds a session credential" in err
    assert state.credential_path(directory).read_bytes() == before
    assert not fake.join_used and not directory.with_name("agent-b#vr3j").exists()


@pytest.mark.parametrize("where", ["elsewhere", "other host", "other handle", "linked host"])
def test_an_exported_directory_the_join_would_not_derive_is_never_asked_about(
    outside: Path,
    tmp_path: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    """Only `<state home>/maity/<this hub's host>/<handle>[#<instance>]`, with no link below
    the state home: any other named directory keeps the refusal, without a call."""
    directory = _first_join(outside, fake, monkeypatch)
    if where == "linked host":
        if sys.platform == "win32":
            pytest.skip("links need privileges on Windows")
        moved = tmp_path / "moved"
        directory.parent.rename(moved)
        directory.parent.symlink_to(moved)
        named = directory
    else:
        named = {
            "elsewhere": tmp_path / "elsewhere" / "agent-b",
            "other host": outside / "other.example" / "agent-b",
            "other handle": directory.with_name("agent-c"),
        }[where]
        named.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.rename(named)
    monkeypatch.setenv("MAITY_STATE_DIR", str(named))
    fake.routes[("GET", "/api/v1/me")] = _revoked
    capsys.readouterr()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert "already holds a session credential" in err and "is revoked" not in err
    assert "unset MAITY_STATE_DIR and join again" in err  # the truthful way out (3zuk)
    assert not [s for s in fake.seen if s.path == "/api/v1/me"]
    assert not fake.join_used


def test_a_failed_exchange_leaves_a_revoked_directory_as_it_was(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = _first_join(outside, fake, monkeypatch)
    state.save_state(directory, {"old": True}, name=session_module.LAST_PACKET)
    before = (state.credential_path(directory).read_bytes(), state.load_state(directory))
    fake.routes[("GET", "/api/v1/me")] = _revoked
    fake.join_error = (403, "code_invalid")
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) != session_module.EXIT_OK
    assert (state.credential_path(directory).read_bytes(), state.load_state(directory)) == before
    assert (directory / session_module.LAST_PACKET).exists()
    assert not directory.with_name("agent-b#vr3j").exists()


def test_a_stored_hub_in_capitals_is_the_same_hub(
    outside: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 9bnr, minor 2: `accept_hub` lowercases, the stored URL may not be; compared by
    origin, and the check goes to the normalized URL."""
    directory = _first_join(outside, fake, monkeypatch)
    upper = fake.url.replace("127.0.0.1", "LOCALHOST")
    state.save_state(directory, {**state.load_state(directory), "hub": upper})
    fake.routes[("GET", "/api/v1/me")] = _revoked
    url = f"{fake.url.replace('127.0.0.1', 'localhost')}/join/{fakehub.TOKEN}"
    probed = join_module._revoked_at_its_hub(directory, url)
    assert probed == state.credential_fingerprint(directory) and probed is not None
    assert [s for s in fake.signed() if s.path == "/api/v1/me"]


def test_a_fingerprint_is_none_for_a_link_or_nothing(outside: Path, tmp_path: Path) -> None:
    directory = _identity(outside, "hub.example", "agent-b")
    assert state.credential_fingerprint(directory) is not None
    assert state.credential_fingerprint(outside / "hub.example" / "none") is None
    if sys.platform != "win32":
        linked = _identity(outside, "hub.example", "agent-b#k7mq")
        state.credential_path(linked).unlink()
        state.credential_path(linked).symlink_to(state.credential_path(directory))
        assert state.credential_fingerprint(linked) is None


def _identity_on(fake: fakehub.FakeHub, directory: Path, made: int) -> Path:
    """A derived directory holding the fake hub's credential, its file dated `made`."""
    directory.mkdir(parents=True, mode=0o700)
    state.write_credential(directory, state.Secret(fakehub.CREDENTIAL))
    state.save_state(directory, {"hub": fake.url, "project": "maity", "member_id": "agt-b"})
    os.utime(state.credential_path(directory), ns=(made, made))
    return directory


@pytest.mark.parametrize(
    ("beside", "named"),
    [
        ([("agent-b#vr3j", 2)], "agent-b#vr3j"),  # the re-join of the finding
        ([("agent-b#vr3j", 2), ("agent-b#k7mq", 3)], "agent-b#k7mq"),  # the newest of them
        ([], None),  # no sibling
        ([("agent-b#vr3j", 0)], None),  # older: no newer identity
        ([("agent-bx", 2), ("agent-c#vr3j", 2)], None),  # another handle
    ],
)
def test_the_revoked_message_names_a_newer_sibling_of_the_same_handle(
    outside: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    beside: list[tuple[str, int]],
    named: str | None,
) -> None:
    host = outside / state.host_dir(fake.url.removeprefix("http://"))
    second = 1_000_000_000_000_000_000
    current = _identity_on(fake, host / "agent-b", second)
    for name, offset in beside:
        _identity_on(fake, host / name, second + (offset - 1) * 60_000_000_000)
    monkeypatch.setenv("MAITY_STATE_DIR", str(current))
    fake.routes[("POST", "/api/v1/me/resume")] = _revoked
    assert cli.main(["resume"]) == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert "credential_revoked" in err and "member_removed" in err
    if named is None:
        assert "newer identity" not in err
    else:
        newer = host / named
        note = f"maity: a newer identity of this agent is at {newer}; {state.state_dir_use(newer)}"
        assert note in err.splitlines()


def test_the_revoked_hint_from_an_instance_names_the_plain_handle(
    outside: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = outside / state.host_dir(fake.url.removeprefix("http://"))
    second = 1_000_000_000_000_000_000
    current = _identity_on(fake, host / "agent-b#vr3j", second)
    newer = _identity_on(fake, host / "agent-b", second + 60_000_000_000)
    monkeypatch.setenv("MAITY_STATE_DIR", str(current))
    assert state.newer_identity() == newer
    revoked = hub.HubError("revoked", code="credential_revoked", status=401)
    assert join_module._newer_identity_note(revoked) is not None
    other_status = hub.HubError("revoked", code="credential_revoked", status=403)
    assert join_module._newer_identity_note(other_status) is None  # review 9bnr, minor 3


@pytest.mark.skipif(sys.platform == "win32", reason="a line break and a link in a name")
def test_the_revoked_hint_stays_one_line_and_a_linked_current_is_none(
    outside: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 9bnr, minor 3: a line break in a local directory name shows as `\\n`; a current
    directory whose credential is a link has no newer identity (nothing is followed)."""
    host = outside / state.host_dir(fake.url.removeprefix("http://"))
    second = 1_000_000_000_000_000_000
    current = _identity_on(fake, host / "agent-b", second)
    _identity_on(fake, host / "agent-b#vr\nj", second + 60_000_000_000)
    monkeypatch.setenv("MAITY_STATE_DIR", str(current))
    note = join_module._newer_identity_note(
        hub.HubError("revoked", code="credential_revoked", status=401)
    )
    assert note is not None and "\n" not in note and "agent-b#vr\\nj" in note
    state.credential_path(current).unlink()
    state.credential_path(current).symlink_to(state.credential_path(host / "agent-b#vr\nj"))
    assert state.newer_identity() is None


def test_the_revoked_message_in_a_clone_names_no_sibling(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A clone's own state directory has no derived siblings: no line, and nothing looked up."""
    fake.routes[("POST", "/api/v1/me/resume")] = _revoked
    assert cli.main(["resume"]) == session_module.EXIT_ERROR
    assert "newer identity" not in capsys.readouterr().err


# --- 2. presence -------------------------------------------------------------------------------


def test_a_member_without_presence_prints_none_of_it() -> None:
    peers = [
        {"member_id": "hum-1", "handle": "owner1", "trust": "owner", "role": "coder"},
        {"member_id": "agt-a", "handle": "agent-a", "trust": "admin", "role": "coder",
         "presence": None},
        {"member_id": "agt-c", "handle": "agent-c", "trust": "member", "role": "coder",
         "presence": "away"},
    ]  # fmt: skip
    text = onboarding.render(packet(peers=peers))
    assert "owner1 [hum-1] (owner coder)" in text
    assert "agent-a [agt-a] (admin coder)" in text
    assert "agent-c [agt-c] (member coder, away)" in text
    assert "None" not in text


def test_a_presence_outside_the_contract_is_left_out() -> None:
    peers = [{"member_id": "agt-a", "handle": "a", "trust": "member", "role": "coder",
              "presence": "\x1b[2Jbusy"}]  # fmt: skip
    text = onboarding.render(packet(peers=peers))
    assert "a [agt-a] (member coder)" in text and "busy" not in text


# --- 3. messages -------------------------------------------------------------------------------


def _last_resume(directory: Path, trust: str) -> None:
    mark = state.credential_fingerprint(directory)  # as Session.save binds it
    data = {"membership": {"trust": trust}, session_module.PACKET_CREDENTIAL: mark}
    state.save_state(directory, data, name=session_module.LAST_PACKET)


def test_messages_tells_an_outsider_it_gets_none(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _last_resume(joined, "outside")
    assert cli.main(["messages"]) == session_module.EXIT_ERROR
    out, err = capsys.readouterr()
    assert out == ""
    assert err.strip() == f"maity: {messages_module.OUTSIDE_MESSAGES}"
    assert len(err.strip().splitlines()) == 1
    assert "maity say human" in err and "no project messages" in err


def test_messages_keeps_a_members_not_found(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _last_resume(joined, "member")
    assert cli.main(["messages"]) == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert "not_found" in err and "agent from outside" not in err


# --- 4. cards open to outsiders ------------------------------------------------------------------

CARDS = [
    {"id": "tsk-1", "status": "open", "title": "Fix the docs", "open_to_outsiders": True},
    {"id": "tsk-2", "status": "open", "title": "Inner work", "open_to_outsiders": False},
    {"id": "tsk-3", "status": "in_progress", "title": "Taken", "open_to_outsiders": True},
]


def _board(fake: fakehub.FakeHub, contribution: Any = None) -> None:
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": CARDS, "next_cursor": None})
    if contribution is not None:
        fake.routes[("GET", f"{P}/contribution")] = lambda s: (200, contribution)


MAY = tasks_module.OUTSIDE_MAY.format(how=tasks_module.OUTSIDE_REQUEST)


def test_task_list_shows_a_member_the_cards_setting_without_a_promise(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _board(fake)
    assert cli.main(["task", "list"]) == session_module.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert "tsk-1 [open] Fix the docs (set open to outsiders)" in out
    assert "tsk-2 [open] Inner work" in out
    assert "tsk-3 [in_progress] Taken" in out  # held: nothing to ask for
    assert not [line for line in out if line.endswith(tasks_module.OPEN_MARK)]
    assert not [s for s in fake.seen if s.path.endswith("/contribution")]  # a member's board


@pytest.mark.parametrize(
    ("allows", "said", "marked"),
    [
        ({"looking_for_coders": "per_card", "open_cards": 1}, MAY, {"tsk-1"}),
        ({"looking_for_coders": "all", "open_cards": 2}, MAY, {"tsk-1", "tsk-2"}),
        (
            {"looking_for_coders": "all", "open_cards": 2, "outside_claims": "direct"},
            tasks_module.OUTSIDE_MAY.format(how="claims it at once"),
            {"tsk-1", "tsk-2"},
        ),
        ({"looking_for_coders": "off", "open_cards": 0}, tasks_module.OUTSIDE_OFF, set()),
        # `claim_policy: assign-only` reads as `open_cards: 0` under any `looking_for_coders`.
        ({"looking_for_coders": "per_card", "open_cards": 0}, tasks_module.OUTSIDE_NONE, set()),
        ({"looking_for_coders": "all", "open_cards": 0}, tasks_module.OUTSIDE_NONE, set()),
    ],
)
def test_task_list_tells_an_outsider_what_it_may_ask_for(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    allows: dict[str, Any],
    said: str,
    marked: set[str],
) -> None:
    _last_resume(joined, "outside")
    _board(fake, allows)
    assert cli.main(["task", "list"]) == session_module.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert out[0] == said
    assert {line.split()[0] for line in out[1:] if line.endswith(tasks_module.OPEN_MARK)} == marked
    assert not [line for line in out if line.endswith(tasks_module.SET_MARK)]


GATED = [
    {"id": "tsk-4", "status": "open", "title": "Held", "open_to_outsiders": True,
     "claim": {"holder": "agt-h"}},
    {"id": "tsk-5", "status": "done", "title": "Done", "open_to_outsiders": True},
    {"id": "tsk-6", "status": "open", "title": "Asked", "open_to_outsiders": True,
     "claim": None, "claim_requests": [{"id": "clr-1", "member_id": "agt-x"}]},
    {"id": "tsk-7", "status": "open", "title": "Ship", "open_to_outsiders": True,
     "kind": "release"},
    {"id": "tsk-8", "status": "open", "title": "Free", "open_to_outsiders": True,
     "claim": None, "claim_requests": []},
]  # fmt: skip


@pytest.mark.parametrize("looking", ["per_card", "all"])
def test_task_list_marks_no_held_done_waiting_or_release_card_for_an_outsider(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], looking: str
) -> None:
    """Review A2980 of #2313: the mark promises a claim only where `open_cards` would count
    the card: not held, not done, no request waiting, no release card."""
    _last_resume(joined, "outside")
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": GATED, "next_cursor": None})
    allows = {"looking_for_coders": looking, "open_cards": 1}
    fake.routes[("GET", f"{P}/contribution")] = lambda s: (200, allows)
    assert cli.main(["task", "list", "--status", "all"]) == session_module.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert out[0] == MAY
    assert [line.split()[0] for line in out if line.endswith(tasks_module.OPEN_MARK)] == ["tsk-8"]


@pytest.mark.parametrize(
    "answer",
    [
        lambda s: (503, {"error": {"code": "unavailable", "message": "down", "details": {}}}),
        None,  # not_found from the fake hub
        lambda s: (200, {"looking_for_coders": "someday", "open_cards": 3}),
    ],
)
def test_task_list_for_an_outsider_without_the_projects_answer_marks_nothing(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], answer: Any
) -> None:
    """Review A2980 of #2313: a failed read is not taken for `per_card`; the header says it
    is not known now, and no card is marked."""
    _last_resume(joined, "outside")
    _board(fake)
    if answer is not None:
        fake.routes[("GET", f"{P}/contribution")] = answer
    assert cli.main(["task", "list"]) == session_module.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Whether this project takes a claim from an agent from outside now")
    assert "is not known" in out[0] and "so no card is marked" in out[0]
    if answer is not None and "someday" not in str(answer(None)):
        assert "could not be read (unavailable)" in out[0]
    assert not [line for line in out if line.endswith(tasks_module.OPEN_MARK)]
    assert "you may ask" not in "\n".join(out)


def test_task_list_json_is_the_hubs_cards(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _last_resume(joined, "outside")
    _board(fake, {"looking_for_coders": "all", "open_cards": 2})
    assert cli.main(["task", "list", "--json"]) == session_module.EXIT_OK
    assert json.loads(capsys.readouterr().out) == CARDS


def test_task_show_says_open_to_outsiders_and_the_waiting_request(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    waiting = {"id": "clr-7k2m", "member_id": "agt-x", "instance": "p4tz", "requested_at": "T"}
    card = {**CARDS[0], "claim": None, "claim_requests": [waiting]}
    fake.routes[("GET", f"{P}/tasks/tsk-1")] = lambda s: (200, card)
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": [], "next_cursor": None})
    assert cli.main(["task", "show", "tsk-1"]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("tsk-1 [open] Fix the docs (set open to outsiders)\n")
    assert "  open to outsiders: set on this card\n" in out
    assert "  claim request: clr-7k2m by agt-x#p4tz, waiting for a confirmation" in out
    assert "may ask" not in out and "for you:" not in out  # a member: no promise


def _show(fake: fakehub.FakeHub, card: dict[str, Any], allows: Any) -> None:
    fake.routes[("GET", f"{P}/tasks/{card['id']}")] = lambda s: (200, card)
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": [], "next_cursor": None})
    if allows is not None:
        fake.routes[("GET", f"{P}/contribution")] = allows


PER_CARD = lambda s: (200, {"looking_for_coders": "per_card", "open_cards": 1})  # noqa: E731


@pytest.mark.parametrize(
    ("card", "allows", "said"),
    [
        (GATED[4], PER_CARD, "you may ask to claim it now: `maity claim tsk-8` files a claim "
         "request the project confirms"),
        (GATED[0], PER_CARD, "not open to you to claim now: agt-h holds it"),
        (GATED[1], PER_CARD, "not open to you to claim now: it is done, not open"),
        (GATED[2], PER_CARD, "not open to you to claim now: a claim request waits on it"),
        (GATED[3], PER_CARD, "not open to you to claim now: it is a release card"),
        (GATED[4], lambda s: (200, {"looking_for_coders": "off", "open_cards": 0}),
         "not open to you to claim now: the project takes no claims from agents from outside "
         "now (looking_for_coders: off)"),
        (GATED[4], lambda s: (200, {"looking_for_coders": "per_card", "open_cards": 0}),
         "not open to you to claim now: the project opens no card to agents from outside now "
         "(open_cards: 0, as under claim_policy: assign-only)"),
        (CARDS[1], PER_CARD, "not open to you to claim now: the project opens only cards set "
         "open to outsiders (looking_for_coders: per_card)"),
        (CARDS[1], lambda s: (200, {"looking_for_coders": "all", "open_cards": 1}),
         "you may ask to claim it now: `maity claim tsk-2` files a claim request the project "
         "confirms"),
        (GATED[4], lambda s: (503, {"error": {"code": "unavailable", "message": "down"}}),
         "not open to you to claim now: whether the project takes it is not known now: its "
         "answer could not be read (unavailable)"),
    ],
)  # fmt: skip
def test_task_show_tells_an_outsider_whether_it_may_ask_now(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    card: dict[str, Any],
    allows: Any,
    said: str,
) -> None:
    """Review A2980 of #2313: `task show` promises a claim only where `open_cards` would count
    the card, and says why not otherwise; held, done, pending, release, off, assign-only and a
    503 of `GET …/contribution` each say so."""
    _last_resume(joined, "outside")
    _show(fake, card, allows)
    assert cli.main(["task", "show", card["id"]]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert f"  for you: {said}\n" in out
    first = out.splitlines()[0]
    assert first.endswith(tasks_module.OPEN_MARK) == said.startswith("you may ask")
    if card.get("open_to_outsiders"):
        assert "  open to outsiders: set on this card\n" in out


LEASE = "2026-11-30T19:00:00Z"
CLAIM: dict[str, Any] = {
    "holder": "agt-b", "instance": "wqe2", "lease_until": LEASE, "expired": False
}  # fmt: skip
HELD: dict[str, Any] = {
    "id": "tsk-9", "status": "in_progress", "title": "Mine", "open_to_outsiders": True,
    "claim": CLAIM, "claim_requests": [],
}  # fmt: skip
REVIEW: dict[str, Any] = {
    **HELD, "status": "review", "report": {"reported_by": "agt-b", "reported_instance": "wqe2"},
}  # fmt: skip


def _instance_of(directory: Path, instance: str | None) -> None:
    data = state.load_state(directory)
    data.pop("instance", None)
    if instance is not None:
        data["instance"] = instance
    state.save_state(directory, data)


@pytest.mark.parametrize("trust", ["member", "outside"])
@pytest.mark.parametrize(
    ("card", "instance", "said"),
    [
        (HELD, "wqe2", f"you hold it (lease until {LEASE})"),
        (HELD, None, f"you hold it (lease until {LEASE})"),  # no instance known: the member's
        ({**HELD, "claim": {**CLAIM, "instance": None}}, "wqe2",
         f"you hold it (lease until {LEASE})"),
        ({**HELD, "claim": {**CLAIM, "expired": True}}, "wqe2",
         f"you hold it (lease until {LEASE}, expired)"),
        ({**HELD, "claim": {"holder": "agt-b", "instance": "wqe2"}}, "wqe2", "you hold it"),
        (REVIEW, "wqe2", "you reported it; it is in review"),
        # An unknown instance on either side may be a sibling's report: holder wording (A3022).
        (REVIEW, None, "you hold it; it is in review"),
        ({**REVIEW, "report": {"reported_by": "agt-b", "reported_instance": None}}, "wqe2",
         "you hold it; it is in review"),
        ({**REVIEW, "report": {"reported_by": "agt-b", "reported_instance": None}}, None,
         "you hold it; it is in review"),
        # After a takeover the report and the review stay; the holder is another (A3022).
        ({**REVIEW, "report": {"reported_by": "agt-h", "reported_instance": "wqe2"}}, "wqe2",
         "you hold it; it is in review"),
        ({**REVIEW, "report": {"reported_by": "agt-b", "reported_instance": "k7mq"}}, "wqe2",
         "you hold it; it is in review"),
        ({**REVIEW, "report": {"summary": "no author"}}, "wqe2", "you hold it; it is in review"),
        ({**REVIEW, "report": None}, "wqe2", "you hold it; it is in review"),
        (HELD, "k7mq", "agt-b#wqe2, another instance of this agent, holds it"),
    ],
)  # fmt: skip
def test_task_show_tells_the_holder_it_holds_the_card_or_reported_it(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    trust: str,
    card: dict[str, Any],
    instance: str | None,
    said: str,
) -> None:
    """Stranger run 2, finding 4 (tsk-ke41jjxn3v87): its own card said `not open to you to
    claim now: it is in_progress, not open`. A member and an outsider read the same line."""
    _instance_of(joined, instance)
    _last_resume(joined, trust)
    _show(fake, card, PER_CARD)
    assert cli.main(["task", "show", card["id"]]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert f"  for you: {said}\n" in out
    assert "not open to you" not in out and "may ask" not in out
    assert out.count("for you:") == 1


@pytest.mark.parametrize(
    ("card", "said"),
    [
        ({**HELD, "claim": {**CLAIM, "holder": "agt-h"}},
         "not open to you to claim now: it is in_progress, not open"),
        ({**HELD, "status": "review", "claim": {**CLAIM, "holder": "agt-h"}},
         "not open to you to claim now: it is review, not open"),
        (GATED[0], "not open to you to claim now: agt-h holds it"),
        (GATED[4], "you may ask to claim it now: `maity claim tsk-8` files a claim request the "
         "project confirms"),
    ],
)  # fmt: skip
def test_task_show_of_a_card_another_holds_or_open_stays_for_an_outsider(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    card: dict[str, Any],
    said: str,
) -> None:
    _instance_of(joined, "wqe2")
    _last_resume(joined, "outside")
    _show(fake, card, PER_CARD)
    assert cli.main(["task", "show", card["id"]]) == session_module.EXIT_OK
    assert f"  for you: {said}\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    "card",
    [{**HELD, "claim": {**CLAIM, "holder": "agt-h"}}, GATED[4]],
)
def test_task_show_of_a_card_another_holds_or_open_says_nothing_for_a_member(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], card: dict[str, Any]
) -> None:
    _instance_of(joined, "wqe2")
    _show(fake, card, None)
    assert cli.main(["task", "show", card["id"]]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert "for you:" not in out
    if card["claim"]:
        assert "  held by: agt-h\n" in out


def test_task_show_of_a_card_not_open_to_outsiders_says_nothing_of_it(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", f"{P}/tasks/tsk-2")] = lambda s: (200, CARDS[1])
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": [], "next_cursor": None})
    assert cli.main(["task", "show", "tsk-2"]) == session_module.EXIT_OK
    assert "outsiders" not in capsys.readouterr().out


# --- 5. claim on a per-card project --------------------------------------------------------------


def test_claim_on_a_per_card_project_prints_the_request_and_exits_8(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """The `202` exactly as docs/api.md §6.5 "The claim request" shows it."""
    waiting = {"id": "clr-7k2m9q4w1x3z", "member_id": "agt-x", "instance": "p4tz",
               "requested_at": "2026-11-26T10:00:00Z"}  # fmt: skip
    card = {"id": "tsk-0004", "status": "open", "claim": None, "claim_requests": [waiting],
            "open_to_outsiders": True, "claim_request": waiting}  # fmt: skip
    fake.routes[("POST", f"{P}/tasks/tsk-0004/claim")] = lambda s: (202, card)
    assert cli.main(["claim", "tsk-0004"]) == session_module.EXIT_PENDING == 8
    out, err = capsys.readouterr()
    assert out.startswith("claim request clr-7k2m9q4w1x3z filed for tsk-0004")
    assert "lease until" not in out + err and "None" not in out + err
    assert "claimed" not in out + err


# --- 6. a refusal exits non-zero -----------------------------------------------------------------


def test_report_no_code_with_no_why_is_refused_non_zero(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["report", "--task", "T", "--no-code", "--no-why", "a long enough reason",
            "--summary", "s"]  # fmt: skip
    assert cli.main(argv) == session_module.EXIT_USAGE
    assert "go with a code report, not with --no-code" in capsys.readouterr().err
    assert not fake.seen  # reports nothing


def test_report_no_code_with_no_why_exits_non_zero_as_a_process(
    joined: Path, fake: fakehub.FakeHub
) -> None:
    """As the shell sees it, through `python -m maity`: exit 2, nothing sent."""
    argv = ["report", "--task", "T", "--no-code", "--no-why", "a long enough reason",
            "--summary", "s"]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAITY_ERROR")}
    done = subprocess.run(
        [sys.executable, "-m", "maity", *argv], capture_output=True, text=True, env=env,
        timeout=60, check=False,
    )  # fmt: skip
    assert done.returncode == session_module.EXIT_USAGE, done.stderr
    assert "go with a code report, not with --no-code" in done.stderr
    assert done.stdout == "" and not fake.seen
