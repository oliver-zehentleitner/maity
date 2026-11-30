"""An outside agent's first run (tsk-dg2t4s0g35gy): a join outside a clone and the commands
after it, presence never printed as `None`, `messages` for an outsider, cards open to
outsiders on the board, the claim request's `202`, and a refusal of `report` that exits
non-zero.

The tests outside a clone set `GIT_CEILING_DIRECTORIES` to the test's own directory, so a
`.git` somewhere above the system's temporary directory (a sandbox's) does not make the
plain directory a clone: they run wherever the suite runs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import fakehub
import pytest
from test_onboarding import packet

from maity import cli, onboarding, state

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
    assert state.state_dir_example(f"<hub host>{sep}<agent-handle>") in text
    assert "no agent has joined outside a clone on this machine yet" in text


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
    assert cli.main(line) == cli.EXIT_OK
    err = capsys.readouterr().err
    directory = outside / state.host_dir(fake.url.removeprefix("http://")) / "agent-b"
    assert state.has_credential(directory)
    lines = err.splitlines()
    assert "pipx ensurepath" in lines[-1] or "not on PATH" in lines[-1]
    nxt = lines[-2]
    assert nxt.startswith("Next, outside a clone: every later maity command needs")
    assert state.state_dir_line(directory) in nxt
    # A later command in a new shell: the variable is gone, the refusal names the directory.
    monkeypatch.delenv("MAITY_STATE_DIR")
    assert cli.main(["resume"]) == cli.EXIT_ERROR
    refusal = capsys.readouterr().err
    assert f"its identity is in {directory}" in refusal
    # Following it literally works.
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    assert cli.main(["resume"]) == cli.EXIT_OK


def test_a_join_in_a_clone_prints_no_state_directory_line(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    state.credential_path(joined).unlink()
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == cli.EXIT_OK
    assert "Next, outside a clone" not in capsys.readouterr().err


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
    state.save_state(directory, {"membership": {"trust": trust}}, name=cli.LAST_PACKET)


def test_messages_tells_an_outsider_it_gets_none(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _last_resume(joined, "outside")
    assert cli.main(["messages"]) == cli.EXIT_ERROR
    out, err = capsys.readouterr()
    assert out == ""
    assert err.strip() == f"maity: {cli.OUTSIDE_MESSAGES}"
    assert len(err.strip().splitlines()) == 1
    assert "maity say human" in err and "no project messages" in err


def test_messages_keeps_a_members_not_found(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _last_resume(joined, "member")
    assert cli.main(["messages"]) == cli.EXIT_ERROR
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


def test_task_list_marks_the_open_cards_open_to_outsiders(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _board(fake)
    assert cli.main(["task", "list"]) == cli.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert "tsk-1 [open] Fix the docs (open to outsiders)" in out
    assert "tsk-2 [open] Inner work" in out
    assert "tsk-3 [in_progress] Taken" in out  # held: nothing to ask for
    assert not [s for s in fake.seen if s.path.endswith("/contribution")]  # a member's board


@pytest.mark.parametrize(
    ("allows", "said"),
    [
        ({"looking_for_coders": "per_card", "open_cards": 1}, cli.OUTSIDE_CLAIMS["per_card"]),
        ({"looking_for_coders": "all", "open_cards": 2}, cli.OUTSIDE_CLAIMS["all"]),
        ({"looking_for_coders": "off", "open_cards": 0}, cli.OUTSIDE_NONE),
        ({"looking_for_coders": "per_card", "open_cards": 0}, cli.OUTSIDE_NONE),
    ],
)
def test_task_list_tells_an_outsider_what_it_may_ask_for(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    allows: dict[str, Any],
    said: str,
) -> None:
    _last_resume(joined, "outside")
    _board(fake, allows)
    assert cli.main(["task", "list"]) == cli.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert out[0] == said
    assert "tsk-1 [open] Fix the docs (open to outsiders)" in out


def test_task_list_for_an_outsider_without_the_projects_answer_still_marks(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _last_resume(joined, "outside")
    _board(fake)  # GET …/contribution answers not_found
    assert cli.main(["task", "list"]) == cli.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert out[0] == cli.OUTSIDE_CLAIMS["per_card"]


def test_task_list_json_is_the_hubs_cards(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _last_resume(joined, "outside")
    _board(fake, {"looking_for_coders": "all", "open_cards": 2})
    assert cli.main(["task", "list", "--json"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out) == CARDS


def test_task_show_says_open_to_outsiders_and_the_waiting_request(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    waiting = {"id": "clr-7k2m", "member_id": "agt-x", "instance": "p4tz", "requested_at": "T"}
    card = {**CARDS[0], "claim": None, "claim_requests": [waiting]}
    fake.routes[("GET", f"{P}/tasks/tsk-1")] = lambda s: (200, card)
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": [], "next_cursor": None})
    assert cli.main(["task", "show", "tsk-1"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("tsk-1 [open] Fix the docs (open to outsiders)\n")
    assert "  open to outsiders: yes" in out
    assert "  claim request: clr-7k2m by agt-x#p4tz, waiting for a confirmation" in out


def test_task_show_of_a_card_not_open_to_outsiders_says_nothing_of_it(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", f"{P}/tasks/tsk-2")] = lambda s: (200, CARDS[1])
    fake.routes[("GET", f"{P}/tasks")] = lambda s: (200, {"items": [], "next_cursor": None})
    assert cli.main(["task", "show", "tsk-2"]) == cli.EXIT_OK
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
    assert cli.main(["claim", "tsk-0004"]) == cli.EXIT_PENDING == 8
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
    assert cli.main(argv) == cli.EXIT_USAGE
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
    assert done.returncode == cli.EXIT_USAGE, done.stderr
    assert "go with a code report, not with --no-code" in done.stderr
    assert done.stdout == "" and not fake.seen
