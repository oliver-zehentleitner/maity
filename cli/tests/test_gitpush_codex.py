"""`maity git push` under Codex: the push handed to the runner through a push request.

Codex's maity runs inside its sandbox, with its records in the clone's `.git/maity`. Where the
runner marks that it serves push requests (`push_requests`), `maity git push` makes its local
checks, writes one request and prints the runner's answer; without the mark it refuses as it
always did. The runner's side is a thread here that does what the runner is to do with the
files: read the request, remove it, write the answer by a rename.
"""

from __future__ import annotations

import inspect
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from maity_runner import adapters, supervisor

from maity import cli, clonecheck, gitpush
from maity import session as session_module

BRANCH = "agent-c/the-change"
ID = "0123456789abcdef"
pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="placements, and so Codex's push request, are POSIX only"
)


def git(*args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True, env=env)  # fmt: skip


@pytest.fixture
def codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A runner's clone as a Codex session sees it: the records in `.git/maity`, the runner's
    mark that it serves push requests among them. Returns `.git/maity`."""
    clone = tmp_path / "ws" / "maity" / "agent-c"
    clone.mkdir(parents=True)
    git("init", "-q", "-b", BRANCH, str(clone))
    git("-C", str(clone), "commit", "-q", "--allow-empty", "-m", "work")
    git("-C", str(clone), "remote", "add", "origin", "https://gitlab.example/g/name.git")
    records = clone / ".git" / "maity"
    records.mkdir()
    real = shutil.which("git")
    assert real is not None
    (records / clonecheck.GIT_PATH.name).write_text(f"{real}\n")
    (records / gitpush.PUSH_REQUESTS).write_text(f"{gitpush.REQUEST_FORM}\n")
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0007")
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(os.lstat(clone / ".git").st_ino))
    monkeypatch.setenv(clonecheck.GIT_DEVICE_ENV, str(os.lstat(clone / ".git").st_dev))
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, clonecheck.IN_CLONE)
    monkeypatch.setattr(gitpush, "WAIT", 5.0)
    monkeypatch.setattr(gitpush, "POLL", 0.01)
    monkeypatch.chdir(clone)
    return records


def answer_file(records: Path, request_id: str, data: bytes) -> None:
    """An answer put into the slot of `request_id` as the runner puts it: written beside, then
    renamed."""
    beside = records / ".runner-answer"
    beside.write_bytes(data)
    os.rename(beside, records / gitpush.answer_name(request_id))


def slots(records: Path) -> list[str]:
    return sorted(p.name for p in records.iterdir() if p.name.startswith(gitpush.ANSWER))


def requests(records: Path) -> dict[str, bytes]:
    """The requests waiting in `.git/maity`, by name."""
    return {p.name: p.read_bytes() for p in records.iterdir()
            if gitpush.REQUEST_SLOT.fullmatch(p.name)}  # fmt: skip


def take(records: Path, name: str) -> bytes:
    """A request taken as the runner takes it: renamed to a name of its own, then read."""
    taken = records / ".runner-taken"
    os.rename(records / name, taken)
    data = taken.read_bytes()
    taken.unlink()
    return data


@pytest.fixture
def runner(codex: Path) -> Iterator[Callable[..., dict[str, Any]]]:
    """Starts the runner's side: it waits for one request, takes it, and answers with
    `answers(request_id)`, each in turn once the one before was taken. Returns what it saw."""
    threads: list[threading.Thread] = []

    def start(answers: Callable[[str], list[bytes]]) -> dict[str, Any]:
        seen: dict[str, Any] = {}

        def serve() -> None:
            deadline = time.monotonic() + 5
            while not requests(codex) and time.monotonic() < deadline:
                time.sleep(0.01)
            (name,) = requests(codex)
            seen["id"], seen["branch"] = gitpush.request_fields(take(codex, name))
            assert name == gitpush.request_name(seen["id"])
            slot = codex / gitpush.answer_name(seen["id"])
            for answer in answers(seen["id"]):
                answer_file(codex, seen["id"], answer)
                while slot.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        threads.append(thread)
        return seen

    yield start
    for thread in threads:
        thread.join(5)


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    code: int | str | None
    try:
        code = cli.main(argv)
    except SystemExit as exc:
        code = exc.code
    assert code in (session_module.EXIT_USAGE, session_module.EXIT_REFUSED), code
    return capsys.readouterr().err


@pytest.mark.parametrize("words", [[], ["origin"], [BRANCH], ["origin", BRANCH]])
def test_the_push_goes_to_the_runner_and_its_answer_is_printed(
    codex: Path,
    runner: Callable[..., dict[str, Any]],
    words: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    said = f"pushed {BRANCH} to gitlab.example/g/name\n"
    seen = runner(lambda rid: [gitpush.answer_bytes(rid, 0, said)])
    assert cli.main(["git", "push", *words]) == 0
    out, err = capsys.readouterr()
    assert seen["branch"] == BRANCH
    assert out == said
    assert f"push request for {BRANCH} handed to the runner" in err
    # The code is said to be the runner's word, not a proof of the push (review of #2848).
    assert "the runner's answer: exit code 0; it came through .git/maity" in err
    assert not requests(codex) and slots(codex) == []
    assert sorted(p.name for p in codex.iterdir() if p.name.startswith(".")) == []


def test_the_runners_exit_code_and_cleaned_text_are_the_calls_own(
    codex: Path, runner: Callable[..., dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    said = "remote: \x1b[2J! [rejected] from https://user:tok@gitlab.example/g/name\n"
    runner(lambda rid: [gitpush.answer_bytes(rid, 1, said)])
    assert cli.main(["git", "push"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "[rejected]" in err and "\x1b" not in err and "user:tok@" not in err


@pytest.mark.parametrize("mark", [None, ""])
def test_without_the_runners_mark_codex_is_refused_as_before(
    codex: Path, mark: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    """No runner serves push requests yet: the record is missing (every runner on main) or
    empty, and `maity git push` refuses as it did before the request existed."""
    if mark is None:
        (codex / gitpush.PUSH_REQUESTS).unlink()
    else:
        (codex / gitpush.PUSH_REQUESTS).write_text(mark)
    assert gitpush.NOT_HERE in refused(["git", "push"], capsys)
    assert not requests(codex)


@pytest.mark.parametrize(
    ("mark", "said"),
    [("v2\n", "has the form v2, which this maity does not know"),
     ("v1", "is not one it writes"), ("yes\n", "is not one it writes"),
     ("v1\nv1\n", "is not one it writes")],
    ids=["later-form", "no-newline", "other-word", "two-lines"],
)  # fmt: skip
def test_a_mark_of_another_form_is_refused(
    codex: Path, mark: str, said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    (codex / gitpush.PUSH_REQUESTS).write_text(mark)
    assert said in refused(["git", "push"], capsys)
    assert not requests(codex)


@pytest.mark.parametrize(
    "argv",
    [["git", "push", "upstream", BRANCH], ["git", "push", "https://u:p@x.invalid/o/n.git"],
     ["git", "push", "origin", f"{BRANCH}:main"], ["git", "push", f"+{BRANCH}"],
     ["git", "push", "refs/tags/v1"], ["git", "push", "no-such-branch"],
     ["git", "push", "--force-with-lease", "0" * 40], ["git", "push", "--tags"]],
    ids=["other-remote", "url", "refspec", "forced", "tag", "no-such-branch", "lease", "tags"],
)  # fmt: skip
def test_the_local_checks_come_before_any_request(
    codex: Path, argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert "handed to the runner" not in refused(argv, capsys)
    assert not requests(codex)


def test_one_request_at_a_time(codex: Path, capsys: pytest.CaptureFixture[str]) -> None:
    waiting = gitpush.request_bytes(ID, "other")
    (codex / gitpush.request_name(ID)).write_bytes(waiting)
    assert "a push request is waiting already" in refused(["git", "push"], capsys)
    assert requests(codex) == {gitpush.request_name(ID): waiting}


def test_no_answer_in_time_takes_the_request_back(
    codex: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gitpush, "WAIT", 0.2)
    assert "gave no answer to the push request" in refused(["git", "push"], capsys)
    assert not requests(codex)


def test_two_calls_that_look_at_once_never_overwrite_each_others_request(
    codex: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review of #2848: a second call that places its request after this call looked and
    before it put its own in place keeps it; both wait, each under its own name, and this
    call's wait that ends unanswered takes back its own request only."""
    monkeypatch.setattr(gitpush, "WAIT", 0.2)
    other = gitpush.request_bytes(ID, "other")
    waiting = gitpush._requests_waiting

    def racing_look(folder: int) -> bool:
        seen = waiting(folder)
        (codex / gitpush.request_name(ID)).write_bytes(other)  # the other call, just in between
        return seen

    monkeypatch.setattr(gitpush, "_requests_waiting", racing_look)
    assert "gave no answer to the push request" in refused(["git", "push"], capsys)
    assert requests(codex) == {gitpush.request_name(ID): other}
    assert sorted(p.name for p in codex.iterdir() if p.name.startswith(".")) == []


def test_a_timed_out_call_never_takes_back_another_calls_request(
    codex: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review round 2 of #2848, the three calls: the runner takes A's request, B places its
    own, C places its own as well (it looked while B's was not there yet), and only then A's
    wait ends unanswered. A takes back nothing of B's or C's: both wait for the runner."""
    b, c = "00000000000000bb", "00000000000000cc"
    late: dict[str, str] = {}

    def a_waits(folder: int, request_id: str) -> tuple[int, str]:
        late["a"] = request_id
        gitpush.request_fields(take(codex, gitpush.request_name(request_id)))  # the runner: A
        gitpush._put_request(folder, b, "b")  # B, once A's request is gone
        (codex / gitpush.request_name(c)).write_bytes(gitpush.request_bytes(c, "c"))  # C
        raise gitpush.Refused("the runner gave no answer to the push request within 0 s")

    monkeypatch.setattr(gitpush, "_await_answer", a_waits)
    assert "gave no answer to the push request" in refused(["git", "push"], capsys)
    assert late["a"] not in (b, c)
    assert requests(codex) == {gitpush.request_name(b): gitpush.request_bytes(b, "b"),
                               gitpush.request_name(c): gitpush.request_bytes(c, "c")}  # fmt: skip
    for rid, branch in ((b, "b"), (c, "c")):  # the runner serves them one after another
        assert gitpush.request_fields(take(codex, gitpush.request_name(rid))) == (rid, branch)


def test_a_call_leaves_another_requests_answer_alone(
    codex: Path, runner: Callable[..., dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    """Review of #2848: an answer the runner wrote for another call, still unread, survives a
    later call, which reads only its own slot."""
    theirs = gitpush.answer_bytes(ID, 0, "theirs\n")
    answer_file(codex, ID, theirs)
    runner(lambda rid: [gitpush.answer_bytes(rid, 3, "this one\n")])
    assert cli.main(["git", "push"]) == 3
    out, err = capsys.readouterr()
    assert "theirs" not in out + err and "this one" in err
    assert (codex / gitpush.answer_name(ID)).read_bytes() == theirs


def test_an_answer_with_another_id_in_the_slot_is_dropped(
    codex: Path, runner: Callable[..., dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    runner(lambda rid: [gitpush.answer_bytes(ID, 0, "not ours\n"),
                        gitpush.answer_bytes(rid, 3, "this one\n")])  # fmt: skip
    assert cli.main(["git", "push"]) == 3
    out, err = capsys.readouterr()
    assert "not ours" not in out + err and "this one" in err


def test_answers_with_other_ids_do_not_hold_the_wait_past_its_end(
    codex: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review of #2848: the deadline is checked on every look, also when each look finds an
    answer with another id."""
    monkeypatch.setattr(gitpush, "WAIT", 0.2)
    end = time.monotonic() + 3

    def always_foreign(folder: int, slot: str, own: str) -> tuple[str, int, str]:
        if time.monotonic() > end:
            raise AssertionError("still waiting long past the wait's end")
        return "fedcba9876543210", 0, ""

    monkeypatch.setattr(gitpush, "_take_answer", always_foreign)
    assert "gave no answer to the push request within" in refused(["git", "push"], capsys)


def test_a_slot_long_unread_is_removed_and_a_fresh_one_kept(
    codex: Path, runner: Callable[..., dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    """A call killed after the runner took its request leaves its answer: the next request
    removes it once it is older than STALE_FACTOR waits."""
    old, fresh = "00000000000000aa", "00000000000000bb"
    for rid in (old, fresh):
        answer_file(codex, rid, gitpush.answer_bytes(rid, 0, ""))
    long_ago = time.time() - gitpush.STALE_FACTOR * gitpush.WAIT - 60
    os.utime(codex / gitpush.answer_name(old), (long_ago, long_ago))
    runner(lambda rid: [gitpush.answer_bytes(rid, 0, "")])
    assert cli.main(["git", "push"]) == 0
    assert slots(codex) == [gitpush.answer_name(fresh)]


@pytest.mark.parametrize(
    "data",
    [b"garbage\n", b"v1 0123456789abcdef 01\n", b"v1 x 0\n"],
    ids=["garbage", "leading-zero-code", "bad-id"],
)
def test_an_answer_not_of_its_form_is_refused(
    codex: Path,
    runner: Callable[..., dict[str, Any]],
    data: bytes,
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner(lambda rid: [data])
    assert "answer to the push request is not one it writes" in refused(["git", "push"], capsys)


def test_a_request_is_one_line_of_its_form() -> None:
    data = gitpush.request_bytes(ID, BRANCH)
    assert data == f"v1 {ID} {BRANCH}\n".encode()
    assert gitpush.request_fields(data) == (ID, BRANCH)
    assert gitpush.request_fields(f"v1 {ID} café\n".encode()) == (ID, "café")


@pytest.mark.parametrize(
    "data",
    [b"", f"v1 {ID} {BRANCH}".encode(), f"v1 {ID} {BRANCH}\r\n".encode(),
     f"v1 {ID} {BRANCH}\nv1 {ID} x\n".encode(), f"v2 {ID} {BRANCH}\n".encode(),
     f"v1  {ID} {BRANCH}\n".encode(), f"v1 {ID.upper()} {BRANCH}\n".encode(),
     f"v1 {ID[:-1]} {BRANCH}\n".encode(), f"v1 {ID} a b\n".encode(),
     f"v1 {ID} refs/heads/x\n".encode(), f"v1 {ID} +x\n".encode(), f"v1 {ID} a:b\n".encode(),
     f"v1 {ID} HEAD\n".encode(), f"v1 {ID} -x\n".encode(), f"v1 {ID} \xff\n".encode("latin-1"),
     f"v1 {ID} a{chr(0x200B)}b\n".encode(), f"v1 {ID} {'b' * 1100}\n".encode()],
    ids=["empty", "no-newline", "crlf", "two-lines", "later-form", "two-spaces", "upper-id",
         "short-id", "space-in-branch", "full-ref", "forced", "refspec", "head", "dash",
         "not-utf8", "format-char", "too-long"],
)  # fmt: skip
def test_a_request_of_any_other_shape_is_refused(data: bytes) -> None:
    with pytest.raises(gitpush.Refused, match="not one maity writes"):
        gitpush.request_fields(data)


def test_an_answer_keeps_its_code_and_the_end_of_a_long_output() -> None:
    assert gitpush.answer_fields(gitpush.answer_bytes(ID, 0, "")) == (ID, 0, "")
    assert gitpush.answer_fields(gitpush.answer_bytes(ID, 255, "a\nb\n")) == (ID, 255, "a\nb\n")
    long = "é" * gitpush.ANSWER_MAX + "the end\n"
    data = gitpush.answer_bytes(ID, 1, long)
    assert len(data) <= gitpush.ANSWER_MAX
    _, code, text = gitpush.answer_fields(data)
    assert code == 1 and text.startswith("[the start of the output is cut]\n")
    assert text.endswith("the end\n") and "�" not in text
    for wrong in ((ID, -1), (ID, 256), ("x", 0)):
        with pytest.raises(ValueError):
            gitpush.answer_bytes(wrong[0], int(wrong[1]), "")


@pytest.mark.parametrize(
    "data",
    [b"", f"v1 {ID} 0".encode(), f"v1 {ID} 256\n".encode(), f"v1 {ID} -1\n".encode(),
     f"v2 {ID} 0\n".encode(), f"v1 {ID} 0 x\n".encode(), f"v1 {ID}\n".encode(),
     b"v1 " + ID.encode() + b" 0\n" + b"x" * gitpush.ANSWER_MAX],
    ids=["empty", "no-newline", "code-256", "code-negative", "later-form", "extra-field",
         "no-code", "too-long"],
)  # fmt: skip
def test_an_answer_of_any_other_shape_is_refused(data: bytes) -> None:
    with pytest.raises(gitpush.Refused, match="not one it writes"):
        gitpush.answer_fields(data)


def test_the_wait_is_the_push_and_one_tick_under_codexs_terminal_timeout() -> None:
    """The lead's cap (tsk-jwjs3hsnjjsp): gitpush.TIMEOUT and one supervisor tick, below the
    `background_terminal_max_timeout` the runner writes into Codex's configuration."""
    assert gitpush.RUNNER_TICK == supervisor.TICK
    assert gitpush.WAIT == gitpush.TIMEOUT + supervisor.TICK
    found = re.search(r"background_terminal_max_timeout = (\d+)", inspect.getsource(adapters))
    assert found is not None
    assert gitpush.WAIT * 1000 < int(found.group(1))
