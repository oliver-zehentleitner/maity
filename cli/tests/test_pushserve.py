"""A Codex placement's push requests on the runner's side (maity.runner.pushserve), the records
and mark its start writes (adapters.push_requests_records), and the supervisor's tick that
serves them (`Supervisor._serve_pushes`) without waiting for a push.

The push itself is a stand-in here (`pusher`), except in the test of `run_push`'s own argument
list and environment. One test runs the whole round: the session's `maity git push` under a
Codex layout against `pushserve.serve` in a thread, with a stand-in push.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from maity_runner import adapters, config, supervisor, tmux
from maity_runner.asuser import AsUser
from test_adapters import PLACEMENT, context

from maity import cli, clonecheck, ghpr, gitpush
from maity.runner import pushserve
from maity.session import EXIT_REFUSED

pytestmark = pytest.mark.skipif(
    not pushserve.supported(), reason="push requests are served on POSIX systems only"
)

BRANCH = "agent-c/the-change"
ID = "0123456789abcdef"
OTHER = "fedcba9876543210"
PID = "plc-0007"


def git(*args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True, env=env)  # fmt: skip


def layout(tmp_path: Path) -> tuple[Path, pushserve.Channel]:
    """A clone with `.git/maity` as a Codex start leaves it, and the channel the runner hands
    over for it. Returns `.git/maity` and the channel."""
    clone = tmp_path / "ws" / "maity" / "agent-c"
    (clone / ".git" / "maity").mkdir(parents=True)
    found = os.lstat(clone / ".git")
    records = tmp_path / "st" / "agents" / PID / "git"
    records.mkdir(parents=True)
    channel = pushserve.Channel(str(clone), found.st_dev, found.st_ino, PID, str(records), "")
    return clone / ".git" / "maity", channel


def put(folder: Path, request_id: str, branch: str = BRANCH, data: bytes | None = None,
        mtime: float | None = None) -> Path:  # fmt: skip
    path = folder / gitpush.request_name(request_id)
    path.write_bytes(gitpush.request_bytes(request_id, branch) if data is None else data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class Pusher:
    """The push's stand-in: what it was given, and the answer it gives."""

    def __init__(self, code: int = 0, output: str = "pushed\n") -> None:
        self.code, self.output = code, output
        self.given: list[tuple[pushserve.Channel, str]] = []

    def __call__(self, channel: pushserve.Channel, branch: str) -> tuple[int, str]:
        self.given.append((channel, branch))
        return self.code, self.output


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def answered(folder: Path, request_id: str) -> tuple[str, int, str]:
    return gitpush.answer_fields((folder / gitpush.answer_name(request_id)).read_bytes())


# --- serve --------------------------------------------------------------------------------------


def test_no_request_is_nothing_to_do(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    pusher = Pusher()
    assert pushserve.serve(channel, pusher) == {
        "served": None, "malformed": False, "unanswered": False, "skipped": None,
    }  # fmt: skip
    assert pusher.given == [] and names(folder) == []


def test_a_request_is_taken_pushed_and_answered_in_its_own_slot(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    put(folder, ID)
    pusher = Pusher(0, f"pushed {BRANCH} to gitlab.example/g/name\n")
    done = pushserve.serve(channel, pusher)
    assert done["served"] == 0 and done["malformed"] is False and done["skipped"] is None
    assert pusher.given == [(channel, BRANCH)]
    assert answered(folder, ID) == (ID, 0, f"pushed {BRANCH} to gitlab.example/g/name\n")
    # The request is gone, and none of the runner's own names is left beside the answer.
    assert names(folder) == [gitpush.answer_name(ID)]


def test_one_request_per_call_the_oldest_first(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    now = time.time()
    put(folder, ID, "newer", mtime=now)
    put(folder, OTHER, "older", mtime=now - 60)
    pusher = Pusher()
    assert pushserve.serve(channel, pusher)["served"] == 0
    assert [branch for _, branch in pusher.given] == ["older"]
    assert gitpush.request_name(ID) in names(folder)
    assert pushserve.serve(channel, pusher)["served"] == 0
    assert [branch for _, branch in pusher.given] == ["older", "newer"]
    assert names(folder) == sorted([gitpush.answer_name(ID), gitpush.answer_name(OTHER)])


def test_the_exit_code_and_output_of_the_push_are_the_answers(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    put(folder, ID)
    pusher = Pusher(EXIT_REFUSED, "refused: 'main' is the repository's default branch\n")
    assert pushserve.serve(channel, pusher)["served"] == EXIT_REFUSED
    assert answered(folder, ID)[1:] == (EXIT_REFUSED, pusher.output)


@pytest.mark.parametrize(
    "data",
    [
        gitpush.request_bytes(OTHER, BRANCH),  # another id than the file's name
        b"v1 " + ID.encode() + b" main:main\n",  # a refspec
        b"v1 " + ID.encode() + b" +x\n",
        b"v1 " + ID.encode() + b" refs/tags/v1\n",
        b"v2 " + ID.encode() + b" x\n",
        b"v1 " + ID.encode() + b" a b\n",
        b"v1 " + ID.encode() + b" " + b"x" * gitpush.REQUEST_MAX + b"\n",  # too large
        b"",
    ],
    ids=["other-id", "refspec", "forced", "tag", "later-form", "space-in-branch", "too-long",
         "empty"],
)  # fmt: skip
def test_a_request_not_of_maitys_form_is_answered_with_a_refusal_and_never_pushed(
    tmp_path: Path, data: bytes
) -> None:
    folder, channel = layout(tmp_path)
    put(folder, ID, data=data)
    pusher = Pusher()
    done = pushserve.serve(channel, pusher)
    assert done["malformed"] is True and done["served"] is None and pusher.given == []
    request_id, code, text = answered(folder, ID)
    assert (request_id, code) == (ID, EXIT_REFUSED) and "nothing was pushed" in text
    assert names(folder) == [gitpush.answer_name(ID)]


def test_a_request_that_is_a_link_is_not_followed(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    outside = tmp_path / "outside"
    outside.write_bytes(gitpush.request_bytes(ID, BRANCH))
    (folder / gitpush.request_name(ID)).symlink_to(outside)
    pusher = Pusher()
    assert pushserve.serve(channel, pusher)["malformed"] is True
    assert pusher.given == [] and outside.read_bytes() == gitpush.request_bytes(ID, BRANCH)
    assert names(folder) == [gitpush.answer_name(ID)]


def test_a_request_taken_back_meanwhile_is_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The listing named a request its call then took back (one unlink of its own name): the
    rename finds nothing, and the next request is served."""
    folder, channel = layout(tmp_path)
    put(folder, OTHER)
    listed = pushserve._requests

    def with_one_gone(fd: int) -> list[str]:
        return [gitpush.request_name(ID), *listed(fd)]

    monkeypatch.setattr(pushserve, "_requests", with_one_gone)
    pusher = Pusher()
    assert pushserve.serve(channel, pusher)["served"] == 0
    assert names(folder) == [gitpush.answer_name(OTHER)]
    assert not (folder / gitpush.answer_name(ID)).exists()


def test_an_answer_slot_taken_by_a_directory_is_said(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    put(folder, ID)
    (folder / gitpush.answer_name(ID) / "x").mkdir(parents=True)
    done = pushserve.serve(channel, Pusher())
    assert done["served"] == 0 and done["unanswered"] is True
    assert names(folder) == [gitpush.answer_name(ID)]  # the planted directory, nothing else


def test_a_replaced_git_is_not_looked_into(tmp_path: Path) -> None:
    """`.git` renamed and another put in its place: not the directory the start recorded."""
    folder, channel = layout(tmp_path)
    put(folder, ID)
    clone = Path(channel.clone)
    (clone / ".git").rename(clone / "old-git")
    (clone / ".git" / "maity").mkdir(parents=True)
    put(clone / ".git" / "maity", ID)
    pusher = Pusher()
    assert pushserve.serve(channel, pusher)["skipped"] == "replaced"
    assert pusher.given == [] and gitpush.request_name(ID) in names(clone / ".git" / "maity")


@pytest.mark.parametrize("where", [".git/maity", ".git", "."])
def test_a_link_on_the_way_is_not_followed(tmp_path: Path, where: str) -> None:
    folder, channel = layout(tmp_path)
    clone = Path(channel.clone)
    real = tmp_path / "elsewhere"
    shutil.move(str(clone / where), real)
    (clone / where).symlink_to(real)
    put(real if where == ".git/maity" else folder, ID)
    pusher = Pusher()
    done = pushserve.serve(channel, pusher)
    assert done["skipped"] in ("link_on_the_way", "replaced") and pusher.given == []


def test_a_missing_clone_and_a_bad_channel_are_skipped(tmp_path: Path) -> None:
    _, channel = layout(tmp_path)
    shutil.rmtree(channel.clone)
    assert pushserve.serve(channel, Pusher())["skipped"] == "missing"
    for wrong in ({"clone": "relative"}, {"records": "relative"}, {"placement": "nobody"},
                  {"inode": 0}):  # fmt: skip
        done = pushserve.serve(dataclasses.replace(channel, **wrong), Pusher())
        assert done["skipped"] == "bad_channel"


# --- clear --------------------------------------------------------------------------------------


def test_clear_removes_requests_answers_the_runners_names_and_the_mark_only(
    tmp_path: Path,
) -> None:
    folder, channel = layout(tmp_path)
    put(folder, ID)
    (folder / gitpush.answer_name(OTHER)).write_bytes(gitpush.answer_bytes(OTHER, 0, ""))
    (folder / f"{pushserve.TAKEN}{ID}-{OTHER}").write_text("")
    (folder / f"{pushserve.WRITING}{ID}-{OTHER}").write_text("")
    (folder / gitpush.PUSH_REQUESTS).write_text("v1\n")
    kept = [clonecheck.GIT_PATH.name, gitpush.PUSH, "placement", f".{gitpush.request_name(ID)}"]
    for name in kept:
        (folder / name).write_text("x")
    (folder / gitpush.request_name(OTHER)).mkdir()  # a directory under such a name stays
    assert pushserve.clear(channel) == {"removed": 5, "skipped": None}
    assert names(folder) == sorted([*kept, gitpush.request_name(OTHER)])


# --- start: the channel cleared, then the mark --------------------------------------------------


def test_start_clears_the_channel_then_writes_the_mark_last(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    put(folder, ID)
    (folder / gitpush.answer_name(OTHER)).write_text("old")
    (folder / f"{pushserve.MARKING}{OTHER}").write_text("")  # a start killed mid-write
    (folder / gitpush.PUSH_REQUESTS).write_text("")
    assert pushserve.start(channel) == {"removed": 4, "skipped": None}
    assert names(folder) == [gitpush.PUSH_REQUESTS]
    assert (folder / gitpush.PUSH_REQUESTS).read_text() == f"{gitpush.REQUEST_FORM}\n"


@pytest.mark.parametrize("where", [".git/maity", ".git", ".", "mark"],
                         ids=["maity-link", "git-link", "clone-link", "mark-link"])  # fmt: skip
def test_start_writes_no_mark_through_a_link(tmp_path: Path, where: str) -> None:
    """A link anywhere on the way, or as the mark itself: the mark lands nowhere but in the
    `.git/maity` the start opened, and never where a link points."""
    folder, channel = layout(tmp_path)
    clone = Path(channel.clone)
    real = tmp_path / "elsewhere"
    if where == "mark":
        real.mkdir()
        (folder / gitpush.PUSH_REQUESTS).symlink_to(real / "mark")
        assert pushserve.start(channel)["skipped"] is None  # the link is replaced, not followed
        assert not (real / "mark").exists() and not (folder / gitpush.PUSH_REQUESTS).is_symlink()
        return
    shutil.move(str(clone / where), real)
    (clone / where).symlink_to(real)
    assert pushserve.start(channel)["skipped"] in ("link_on_the_way", "replaced")
    marks = [p for p in tmp_path.rglob(gitpush.PUSH_REQUESTS)]
    assert marks == []


def test_start_writes_no_mark_into_a_swapped_git(tmp_path: Path) -> None:
    """`.git` renamed and another put in its place after the session's start: no mark in
    either."""
    _, channel = layout(tmp_path)
    clone = Path(channel.clone)
    (clone / ".git").rename(clone / "old-git")
    (clone / ".git" / "maity").mkdir(parents=True)
    assert pushserve.start(channel)["skipped"] == "replaced"
    assert list(tmp_path.rglob(gitpush.PUSH_REQUESTS)) == []


def test_start_says_a_mark_it_cannot_write(tmp_path: Path) -> None:
    folder, channel = layout(tmp_path)
    (folder / gitpush.PUSH_REQUESTS).mkdir()  # a directory under the mark's name stays
    assert pushserve.start(channel)["skipped"] == "unopenable"
    assert names(folder) == [gitpush.PUSH_REQUESTS]  # and no temporary name of the runner's


# --- the op through sudo: its command line -----------------------------------------------------


def test_main_serves_and_prints_one_json_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, channel = layout(tmp_path)
    words = ["--clone", channel.clone, "--device", str(channel.device), "--inode",
             str(channel.inode), "--placement", PID, "--records", channel.records]  # fmt: skip
    assert pushserve.main(["serve", *words]) == 0
    assert json.loads(capsys.readouterr().out)["served"] is None
    (folder / gitpush.PUSH_REQUESTS).write_text("v1\n")
    assert pushserve.main(["clear", *words, "--path", "/usr/bin"]) == 0
    assert json.loads(capsys.readouterr().out) == {"removed": 1, "skipped": None}
    wrongs = [
        [], ["push", *words], ["serve", *words[:-2]], ["serve", *words, "--x", "y"],
        ["serve", *words[:3], "many", *words[4:]], ["serve", *words, "--path"],
    ]  # fmt: skip
    for wrong in wrongs:
        assert pushserve.main(wrong) == 2


def test_the_runner_runs_the_op_as_the_agents_user_through_sudo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, channel = layout(tmp_path)
    ran: list[dict[str, Any]] = []

    def run(self: AsUser, argv: list[str], **given: Any) -> subprocess.CompletedProcess[str]:
        ran.append({"argv": list(self.argv(argv)), **given})
        return subprocess.CompletedProcess(argv, 0, '{"served": 0}\n', "")

    monkeypatch.setattr(AsUser, "run", run)
    channel = dataclasses.replace(channel, path="/usr/bin:/bin")
    assert AsUser("agents").push_requests("serve", channel) == {"served": 0}
    (call,) = ran
    assert call["argv"][:5] == ["sudo", "-n", "-u", "agents", "--"]
    assert call["argv"][5:9] == [sys.executable, "-I", "-m", "maity.runner.pushserve"]
    assert call["argv"][9:] == [
        "serve", "--clone", channel.clone, "--device", str(channel.device), "--inode",
        str(channel.inode), "--placement", PID, "--records", channel.records,
        "--path", "/usr/bin:/bin",
    ]  # fmt: skip
    assert call["timeout"] == pushserve.OP_TIMEOUT > gitpush.WAIT
    with pytest.raises(ValueError):
        AsUser("agents").push_requests("push", channel)


# --- the push's own run ------------------------------------------------------------------------


def test_the_push_runs_maity_git_push_with_the_runners_records_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`maity git push origin <branch>` by this interpreter, in the clone, with an environment
    of its own: the runner's directory for the agent as maity's private one (where the trusted
    `push` and `push_ssh` records lie), never `clone`, and nothing of the runner's own."""
    _, channel = layout(tmp_path)
    seen: dict[str, Any] = {}

    class Child:
        pid, returncode = 4242, 0

        def __init__(self, argv: list[str], **given: Any) -> None:
            seen.update(given, argv=argv)

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            seen["timeout"] = timeout
            return b"pushed\n", b""

    monkeypatch.setattr(subprocess, "Popen", Child)
    monkeypatch.setenv("SSH_AUTH_SOCK", "/runner/own/agent")
    assert pushserve.run_push(channel, BRANCH) == (0, "pushed\n")
    assert seen["argv"] == [sys.executable, "-I", "-m", "maity", "git", "push", "origin", BRANCH]
    assert seen["cwd"] == channel.clone and seen["start_new_session"] is True
    assert seen["stderr"] == subprocess.STDOUT and seen["timeout"] == pushserve.RUN_TIMEOUT
    env = seen["env"]
    assert set(env) == {"PATH", "HOME", "LANG", clonecheck.PLACEMENT_ENV, "GIT_COMMON_DIR",
                        clonecheck.GIT_DEVICE_ENV, clonecheck.GIT_INODE_ENV,
                        clonecheck.GIT_PRIVATE_ENV}  # fmt: skip
    assert env[clonecheck.GIT_PRIVATE_ENV] == channel.records != clonecheck.IN_CLONE
    assert env["GIT_COMMON_DIR"] == os.path.join(channel.clone, ".git")
    assert env[clonecheck.GIT_DEVICE_ENV] == str(channel.device)
    assert env[clonecheck.GIT_INODE_ENV] == str(channel.inode)
    assert env[clonecheck.PLACEMENT_ENV] == PID


def test_a_push_that_does_not_end_in_time_is_ended_and_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, channel = layout(tmp_path)
    killed: list[tuple[int, int]] = []

    class Child:
        pid, returncode = 4242, -9

        def __init__(self, argv: list[str], **given: Any) -> None:
            self.calls = 0

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("maity", timeout or 0)
            return b"", b""

    monkeypatch.setattr(subprocess, "Popen", Child)
    monkeypatch.setattr(os, "killpg", lambda pid, sig: killed.append((pid, sig)))
    code, text = pushserve.run_push(channel, BRANCH)
    assert code == 1 and "did not finish" in text and killed and killed[0][0] == 4242


# --- the whole round ---------------------------------------------------------------------------


def test_the_sessions_maity_git_push_is_served_by_the_runners_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The cli under a Codex layout (`MAITY_GIT_PRIVATE=clone`, the mark in `.git/maity`)
    against `pushserve.serve` as the tick calls it, in a thread, with a stand-in push: the
    branch reaches the push, and its code and text reach the session."""
    folder, channel = layout(tmp_path)
    clone = Path(channel.clone)
    git("init", "-q", "-b", BRANCH, str(clone))
    git("-C", str(clone), "commit", "-q", "--allow-empty", "-m", "work")
    real = shutil.which("git")
    assert real is not None
    (folder / clonecheck.GIT_PATH.name).write_text(f"{real}\n")
    (folder / gitpush.PUSH_REQUESTS).write_text(f"{gitpush.REQUEST_FORM}\n")
    monkeypatch.setenv(clonecheck.PLACEMENT_ENV, PID)
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(channel.inode))
    monkeypatch.setenv(clonecheck.GIT_DEVICE_ENV, str(channel.device))
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, clonecheck.IN_CLONE)
    monkeypatch.setattr(gitpush, "WAIT", 10.0)
    monkeypatch.setattr(gitpush, "POLL", 0.01)
    monkeypatch.chdir(clone)
    said = f"pushed {BRANCH} to gitlab.example/g/name\n"
    pusher = Pusher(0, said)
    served: list[dict[str, Any]] = []

    def tick() -> None:
        deadline = time.monotonic() + 10
        while not served and time.monotonic() < deadline:
            done = pushserve.serve(channel, pusher)
            if done["served"] is not None or done["skipped"] is not None:
                served.append(done)
            time.sleep(0.01)

    thread = threading.Thread(target=tick, daemon=True)
    thread.start()
    assert cli.main(["git", "push", "origin", BRANCH]) == 0
    thread.join(10)
    out, err = capsys.readouterr()
    assert served == [{"served": 0, "malformed": False, "unanswered": False, "skipped": None}]
    assert pusher.given == [(channel, BRANCH)]
    assert out == said and "the runner's answer: exit code 0" in err
    left = [n for n in names(folder) if gitpush.REQUEST in n or gitpush.ANSWER in n]
    assert left == [] and not any(n.startswith(".push-") for n in names(folder))


# --- the start's records and mark ---------------------------------------------------------------

GITLAB = "gitlab.example.org"
REPOSITORY = f"{GITLAB}/g/name"


def codex(tmp_path: Path, **overrides: Any) -> adapters.Context:
    placed = {**PLACEMENT, "workspace": {"repository": f"https://{REPOSITORY}.git"}}
    given: dict[str, Any] = {"binary": "/usr/bin/codex", "sandbox": True, "forge": ghpr.GITLAB,
                             "placement": placed}  # fmt: skip
    given.update(overrides)
    return context(tmp_path, "codex", **given)


def test_a_codex_start_with_a_key_writes_the_runners_records_outside_and_the_mark_last(
    tmp_path: Path,
) -> None:
    ctx = codex(tmp_path, push_key=True)
    inside = ctx.clone / ".git" / "maity"
    inside.mkdir(parents=True)
    put(inside, ID)  # a former session's request: no one waits for it any more
    (inside / gitpush.answer_name(OTHER)).write_text("old")
    launch = adapters.launch(ctx)
    outside = ctx.agent_dir / "git"
    assert outside.is_dir() and not (outside.stat().st_mode & 0o077)
    assert (outside / gitpush.PUSH).read_text().startswith(f"{ghpr.GITLAB}\n{REPOSITORY}\n")
    assert (outside / clonecheck.GIT_PATH.name).read_text().strip().endswith("git")
    assert (outside / clonecheck.SCRATCH_RECORD).read_text() == ""
    # The session's own copies never name the repository, and the mark says it is served.
    assert (inside / gitpush.PUSH).read_text() == ""
    assert (inside / gitpush.PUSH_REQUESTS).read_text() == f"{gitpush.REQUEST_FORM}\n"
    assert not (inside / gitpush.request_name(ID)).exists()
    assert not (inside / gitpush.answer_name(OTHER)).exists()
    assert launch.env[clonecheck.GIT_PRIVATE_ENV] == clonecheck.IN_CLONE
    prompt = launch.argv[-1]
    assert adapters.CODEX_PUSH_PROMPT in prompt and "maity git push origin <branch>" in prompt
    assert f"waits up to {int(gitpush.WAIT)} s" in prompt and "is denied" not in prompt


def test_a_codex_start_with_a_key_fails_rather_than_mark_through_a_link(tmp_path: Path) -> None:
    """`.git/maity` a link at the start: the mark is written through the checked descriptor
    only, so it goes nowhere and the start fails (its key is then withdrawn by the caller)."""
    ctx = codex(tmp_path, push_key=True)
    real = tmp_path / "elsewhere"
    real.mkdir()
    (ctx.clone / ".git").mkdir(parents=True, exist_ok=True)
    (ctx.clone / ".git" / "maity").symlink_to(real)
    with pytest.raises(OSError, match="link_on_the_way"):
        adapters.launch(ctx)
    assert not (real / gitpush.PUSH_REQUESTS).exists()


@pytest.mark.parametrize(
    "overrides",
    [{}, {"forge": ghpr.GITHUB}, {"forge": ghpr.GITHUB, "push_key": True}],
    ids=["gitlab-no-key", "github-no-key", "github-key"],
)
def test_a_codex_start_without_a_key_has_no_mark_and_no_repository_outside(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    """No key (or GitHub, where Codex keeps its own `git push` until a later part): the mark is
    empty, so the session's `maity git push` refuses as before, a former start's push record
    outside is emptied, and the prompt is the one of before."""
    ctx = codex(tmp_path, **overrides)
    (ctx.agent_dir / "git").mkdir()
    (ctx.agent_dir / "git" / gitpush.PUSH).write_text(f"{ghpr.GITLAB}\n{REPOSITORY}\n/bin\n")
    inside = ctx.clone / ".git" / "maity"
    inside.mkdir(parents=True)
    (inside / gitpush.PUSH_REQUESTS).write_text("v1\n")  # a former start's mark
    put(inside, ID)
    launch = adapters.launch(ctx)
    assert not (inside / gitpush.PUSH_REQUESTS).exists()
    assert not (inside / gitpush.request_name(ID)).exists()
    assert (inside / gitpush.PUSH).read_text() == ""
    assert (ctx.agent_dir / "git" / gitpush.PUSH).read_text() == ""
    assert adapters.pushes_through_maity(ctx) is False
    assert launch.argv[-1] == adapters.START_PROMPT + adapters.GIT_PROMPT


def test_codex_on_github_keeps_its_push_record_and_forge_login_as_before(
    tmp_path: Path,
) -> None:
    placed = {**PLACEMENT, "workspace": {"repository": "https://github.com/o/n.git"}}
    assert adapters.pushed_repository("codex", placed) == ""
    assert adapters.pushed_repository("codex", placed, ghpr.GITHUB) == ""
    assert adapters.pushed_repository("codex", placed, ghpr.GITLAB) == "github.com/o/n"
    assert adapters.pushed_repository("opencode", placed, ghpr.GITLAB) == ""


# --- the tick ----------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def no_push_worker_left(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every push worker a test starts (`maity-push-<pid>`) is done when the test ends: joined
    here, before the test's patches are undone, so none runs on into a later test."""
    yield
    workers = [t for t in threading.enumerate() if t.name.startswith("maity-push-")]
    for worker in workers:
        worker.join(5)
    assert [t.name for t in workers if t.is_alive()] == []


def stand_in(tmp_path: Path) -> tuple[Any, list[str], pushserve.Channel]:
    """A supervisor reduced to what `_serve_pushes` uses, with one Codex placement whose start
    offered a key and whose agent is settled."""
    _, channel = layout(tmp_path)
    logged: list[str] = []
    target = types.SimpleNamespace(as_user=AsUser(), name="local", remote=False)
    rec = supervisor.Record(push_channel={"target": "local", **dataclasses.asdict(channel)})
    sup: Any = types.SimpleNamespace(
        lock=threading.RLock(), records={PID: rec}, targets={"local": target},
        push_held={(PID, "local"): 3}, push_ending=set(), push_serving={}, push_said={},
        push_locks={}, push_pending={}, tasks={}, log=logged.append, saved=[],
        note=lambda pid, text, log=True: logged.append(f"{pid}: {text}"),
    )  # fmt: skip
    sup.save = lambda: sup.saved.append(json.loads(json.dumps(dataclasses.asdict(rec))))
    for name in ("_serve_pushes", "_serve_push", "_push_say", "_close_channels", "_push_lock",
                 "_push_retire", "_push_hold_start", "_push_open", "_forget_record",
                 "_wait"):  # fmt: skip
        setattr(sup, name, functools.partial(getattr(supervisor.Supervisor, name), sup))
    sup._channel = supervisor.Supervisor._channel
    return sup, logged, channel


def live(dead: bool = False) -> dict[str, dict[str, tmux.Session]]:
    one = tmux.Session("maity_maity_agent-c", dead, 1 if dead else None, 4000, PID, 1)
    return {"local": {one.name: one}}


def test_the_tick_hands_a_push_to_a_worker_and_never_waits_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A push takes up to pushserve.OP_TIMEOUT: the tick starts one worker for the placement
    and goes on, and while that worker is at work it starts no second one."""
    sup, logged, channel = stand_in(tmp_path)
    release, began = threading.Event(), threading.Event()
    calls: list[tuple[str, pushserve.Channel]] = []

    def slow(self: AsUser, op: str, given: pushserve.Channel) -> dict[str, Any]:
        calls.append((op, given))
        began.set()
        release.wait(10)
        return {"served": 0, "malformed": False, "unanswered": False, "skipped": None}

    monkeypatch.setattr(AsUser, "push_requests", slow)
    started = time.monotonic()
    sup._serve_pushes(live())
    assert began.wait(5)
    sup._serve_pushes(live())  # the next tick: its worker is still at work
    assert time.monotonic() - started < 2
    assert calls == [("serve", channel)]
    release.set()
    sup.push_serving[PID].join(5)
    assert logged == [f"{PID}: push request served on local: exit 0"]
    sup._serve_pushes(live())  # done: the next tick looks again
    sup.push_serving[PID].join(5)
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("held", "ending", "snapshots"),
    [
        (None, False, "live"),  # its start is under way
        ("absent", False, "live"),  # no agent held for it
        (3, True, "live"),  # its agent is being ended
        (3, False, "unread"),  # its target's sessions were not read
        (3, False, "dead"),  # its session is gone, its agent still to be ended
    ],
    ids=["starting", "no-agent", "ending", "unread", "gone"],
)
def test_the_tick_serves_only_a_live_session_with_a_settled_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: Any, ending: bool, snapshots: str
) -> None:
    sup, _, _ = stand_in(tmp_path)
    if held == "absent":
        sup.push_held.clear()
    else:
        sup.push_held[(PID, "local")] = held
    if ending:
        sup.push_ending.add((PID, "local"))
    calls: list[str] = []

    def push_requests(self: AsUser, op: str, given: pushserve.Channel) -> dict[str, Any]:
        calls.append(op)
        return {}

    monkeypatch.setattr(AsUser, "push_requests", push_requests)
    given = {"live": live(), "dead": live(dead=True), "unread": {}}[snapshots]
    sup._serve_pushes(given)
    assert sup.push_serving == {} and calls == []
    assert sup.records[PID].push_channel is not None


def test_a_gone_session_whose_agent_ended_has_its_channel_cleared_and_forgotten(
    tmp_path: Path,
) -> None:
    sup, logged, channel = stand_in(tmp_path)
    folder = Path(channel.clone) / ".git" / "maity"
    put(folder, ID)
    (folder / gitpush.PUSH_REQUESTS).write_text("v1\n")
    sup.push_held.clear()  # `_end_push_agents` ended its agent earlier in the tick
    sup._serve_pushes(live(dead=True))
    sup.push_serving[PID].join(5)
    assert sup.records[PID].push_channel is None and sup.push_pending == {}
    assert names(folder) == [] and logged == []


PID2 = "plc-0008"


def test_a_slow_clear_holds_up_neither_the_tick_nor_another_placement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The clear of a gone session runs on the placement's worker, off the tick: while it hangs
    (up to its op's time limit through sudo), the tick goes on, another placement is served,
    and no second clear of the same placement starts."""
    sup, _, channel = stand_in(tmp_path)
    sup.push_held.clear()  # PID: its session gone, its agent ended
    other = dataclasses.replace(channel, placement=PID2)
    sup.records[PID2] = supervisor.Record(
        push_channel={"target": "local", **dataclasses.asdict(other)}
    )
    sup.push_held[(PID2, "local")] = 3
    gone = tmux.Session("maity_maity_agent-c", True, 1, 4000, PID, 1)
    running = tmux.Session("maity_maity_agent-d", False, None, 4001, PID2, 1)
    snapshots = {"local": {gone.name: gone, running.name: running}}
    release, served = threading.Event(), threading.Event()
    calls: list[tuple[str, str]] = []

    def ops(self: AsUser, op: str, given: pushserve.Channel) -> dict[str, Any]:
        calls.append((op, given.placement))
        if op == "clear":
            release.wait(10)
        else:
            served.set()
        return {"skipped": None}

    monkeypatch.setattr(AsUser, "push_requests", ops)
    started = time.monotonic()
    sup._serve_pushes(snapshots)
    assert served.wait(5)
    sup._serve_pushes(snapshots)  # the next tick, the clear still hanging
    assert time.monotonic() - started < 2
    assert calls.count(("clear", PID)) == 1 and ("serve", PID2) in calls
    release.set()
    sup.push_serving[PID].join(5)
    # The second tick started a fresh serve worker for PID2 (its first was done): joined too.
    sup.push_serving[PID2].join(5)
    assert not sup.push_serving[PID2].is_alive()
    assert sup.records[PID].push_channel is None and sup.push_pending == {}


@pytest.mark.parametrize("what", ["new-channel", "new-pending"])
def test_a_clear_touches_only_the_channels_it_was_handed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    """While a clear runs, the Record may get a newer channel, or another channel may be
    handed over: the first is never touched, the second waits for the next tick's clear."""
    sup, _, channel = stand_in(tmp_path)
    sup.push_held.clear()
    newer = {"target": "local", **dataclasses.asdict(channel)}
    calls: list[str] = []

    def ops(self: AsUser, op: str, given: pushserve.Channel) -> dict[str, Any]:
        calls.append(op)
        if len(calls) == 1:
            if what == "new-channel":
                sup.records[PID].push_channel = newer
            else:
                sup.push_pending[PID].append(newer)
        return {"skipped": None}

    monkeypatch.setattr(AsUser, "push_requests", ops)
    sup._serve_pushes(live(dead=True))
    sup.push_serving[PID].join(5)
    assert calls == ["clear"]
    if what == "new-channel":
        assert sup.records[PID].push_channel is newer and sup.push_pending == {}
    else:
        assert sup.push_pending == {PID: [newer]}
        sup._serve_pushes({})
        sup.push_serving[PID].join(5)
        assert calls == ["clear", "clear"] and sup.push_pending == {}


def test_a_new_start_waits_for_the_former_sessions_worker_and_its_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Codex session ends while its worker still pushes (up to its op's time limit), and a
    new start is decided at once: its former channel is handed over to be cleared, not
    dropped, and the start is put off until the worker is done and the clear has run, so it
    never touches `agents/<pid>/git` or `.git/maity` beside them."""
    sup, _, channel = stand_in(tmp_path)
    folder = Path(channel.clone) / ".git" / "maity"
    (folder / gitpush.PUSH_REQUESTS).write_text("v1\n")
    put(folder, ID)
    release = threading.Event()
    calls: list[str] = []

    def ops(self: AsUser, op: str, given: pushserve.Channel) -> dict[str, Any]:
        calls.append(op)
        if op == "serve":
            release.wait(10)
            return {"served": 0}
        return pushserve.run_op(op, given)

    monkeypatch.setattr(AsUser, "push_requests", ops)
    rec = sup.records[PID]
    sup._serve_pushes(live())  # the worker serves, and hangs on
    sup.push_held.clear()  # the session is gone and its agent ended
    assert sup._push_hold_start(PID, rec, "maity_maity_agent-c") == 0
    assert rec.push_channel is None and len(sup.push_pending[PID]) == 1
    sup._serve_pushes(live(dead=True))  # the worker still runs: no clear beside it
    assert calls == ["serve"] and sup._push_hold_start(PID, rec, "maity_maity_agent-c") == 0
    release.set()
    sup.push_serving[PID].join(5)
    sup._serve_pushes(live(dead=True))  # now the clear
    sup.push_serving[PID].join(5)
    assert calls == ["serve", "clear"] and names(folder) == [] and sup.push_pending == {}
    assert sup._push_hold_start(PID, rec, "maity_maity_agent-c") is None


def test_a_closed_placements_channel_is_cleared_all_the_same(tmp_path: Path) -> None:
    """A placement closed on the hub: its Record goes, its channel is handed over first, and
    cleared by a worker, whether or not its target's sessions were read."""
    sup, logged, channel = stand_in(tmp_path)
    folder = Path(channel.clone) / ".git" / "maity"
    (folder / gitpush.PUSH_REQUESTS).write_text("v1\n")
    put(folder, ID)
    sup.push_said[PID] = "push requests not looked at: replaced"
    sup._forget_record(PID)
    assert sup.records == {} and sup.push_said == {} and len(sup.push_pending[PID]) == 1
    sup._serve_pushes({})
    sup.push_serving[PID].join(5)
    assert names(folder) == [] and sup.push_pending == {} and logged == []


def test_a_keyed_start_saves_its_channel_before_the_session_begins(tmp_path: Path) -> None:
    """A runner restarted right after a Codex start goes on serving that session: the channel
    is on the disk before the session begins (`_push_open`)."""
    sup, _, channel = stand_in(tmp_path)
    rec = sup.records[PID]
    rec.push_channel = None
    sup._push_open(rec, sup.targets["local"], channel)
    assert sup.saved and supervisor.Supervisor._channel(sup.saved[-1]["push_channel"]) == (
        "local", channel,
    )  # fmt: skip


def test_failures_are_said_once_per_change_and_never_with_the_agents_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, logged, _ = stand_in(tmp_path)
    answers: list[Any] = [
        {"skipped": "replaced"}, {"skipped": "replaced"}, {"skipped": "../../etc"},
        OSError("no answer"), {"served": None}, {"served": 300, "malformed": True},
    ]  # fmt: skip

    def serve(self: AsUser, op: str, given: pushserve.Channel) -> dict[str, Any]:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)

    monkeypatch.setattr(AsUser, "push_requests", serve)
    for _ in range(6):
        sup._serve_pushes(live())
        sup.push_serving[PID].join(5)
    notes: list[tuple[str, str, bool]] = []
    sup.note = lambda pid, text, log=True: notes.append((pid, text, log))
    answers.extend([OSError("/home/agents/secret path"), OSError("/home/agents/secret path")])
    for _ in range(2):
        sup._serve_pushes(live())
        sup.push_serving[PID].join(5)
    assert logged == [
        f"{PID}: push requests not looked at: replaced",
        f"{PID}: push requests not looked at: unexpected",
        f"{PID}: push requests not looked at: <error>",  # the note: fixed words only
        f"{PID}: push requests not looked at: no answer",  # the service log: the cause
        f"{PID}: a push request not of maity's form was answered with a refusal",
        f"{PID}: push requests not looked at: /home/agents/secret path",
    ]
    # A finding takes the notes: an exception's text never reaches one.
    assert notes == [(PID, "push requests not looked at: <error>", False)]


def test_a_channel_not_of_the_starts_form_is_dropped(tmp_path: Path) -> None:
    sup, _, _ = stand_in(tmp_path)
    good = dict(sup.records[PID].push_channel)
    for wrong in ({"device": "1"}, {"target": "elsewhere"}, {"placement": "x"}, {"inode": True},
                  {"clone": "relative"}, {"path": None}):  # fmt: skip
        sup.records[PID].push_channel = {**good, **wrong}
        sup._serve_pushes(live())
        assert sup.records[PID].push_channel is None and sup.push_serving == {}


def test_the_channel_survives_a_saved_record(tmp_path: Path) -> None:
    """A runner restarted beside a live Codex session goes on serving it: the channel is in
    the saved Record, which `load` takes back field by field."""
    sup, _, channel = stand_in(tmp_path)
    saved = json.loads(json.dumps(dataclasses.asdict(sup.records[PID])))
    again = supervisor.Record(**saved)
    assert supervisor.Supervisor._channel(again.push_channel) == ("local", channel)


def test_a_config_entry_for_codex_on_gitlab_with_a_key_is_offered_one(tmp_path: Path) -> None:
    """The plan's last step: no new configuration key. Codex is no longer kept out by its own
    line, so the existing `push_key` grant reaches it (pushkey.excluded is None)."""
    from maity_runner import pushkey

    ctx = codex(tmp_path, grant=config.RepositoryGrant(push_key=Path("/etc/runner/key")))
    short = dataclasses.replace(ctx, agent_dir=Path("/srv/st/agents/plc-0003"))
    assert pushkey.harness_excluded("codex") is None
    assert pushkey.excluded(short) is None
