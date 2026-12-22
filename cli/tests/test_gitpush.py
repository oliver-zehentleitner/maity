"""`maity git push`: a placed agent's branch to its project's repository, nothing else.

One test per way around the pin: another remote, a URL (with credentials, ssh, file, a
helper, another host, another case), a refspec (`src:dst`, `+`, a delete, a tag, a pattern),
the default branch, a force other than a lease on a full sha, and a record that is not the
runner's. The pinned git is a stand-in that writes down how the network commands ran and
hands every other command to the real git.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from maity_runner import adapters, config

from maity import cli, clonecheck, ghpr, gitpush
from maity import session as session_module

REPOSITORY = "github.com/oliver-zehentleitner/maity"
URL = f"https://{REPOSITORY}.git"
BRANCH = "agent-g/the-change"
SHA = "0123456789abcdef0123456789abcdef01234567"
KELVIN, LONG_S = chr(0x212A), chr(0x17F)  # casefold to ASCII `k` and `s`
# What the push must not get from the session: another login, helper, configuration or program.
DROPPED = (
    "GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR", "GH_HOST", "GIT_ASKPASS", "GIT_SSH_COMMAND",
    "GIT_SSH", "GIT_CONFIG_PARAMETERS", "GIT_PROXY_COMMAND", "GIT_EXEC_PATH",
)  # fmt: skip
SEEN = (*DROPPED, "GIT_ALLOW_PROTOCOL", "GIT_TERMINAL_PROMPT", "GIT_CONFIG_NOSYSTEM", "GIT_DIR")
runs_git = pytest.mark.skipif(
    os.name == "nt", reason="the stand-in for git is a shebang script; placements are POSIX only"
)
pytestmark = runs_git


def git(*args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True)  # fmt: skip


@pytest.fixture
def placed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A runner's clone with a push record, a git that writes down its network commands and
    answers them, and a gh that is never started by the stand-in."""
    clone = tmp_path / "ws" / "maity" / "agent-3"
    clone.mkdir(parents=True)
    real = shutil.which("git")
    assert real is not None
    git("init", "-q", "-b", BRANCH, str(clone))
    git("-C", str(clone), "commit", "-q", "--allow-empty", "-m", "work")
    git("-C", str(clone), "branch", "main")
    git("-C", str(clone), "remote", "add", "origin", URL)
    (clone / ".git" / "maity").mkdir()
    log, default, said = tmp_path / "git.log", tmp_path / "default", tmp_path / "said"
    answer, code = tmp_path / "answer", tmp_path / "code"
    default.write_text("main")
    stand_in = tmp_path / "pinned" / "git"
    stand_in.parent.mkdir()
    stand_in.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args, i = sys.argv[1:], 0\n"
        "while i < len(args) and args[i].startswith('-'):\n"
        "    i += 2 if args[i] == '-c' else 1\n"
        "sub = args[i] if i < len(args) else None\n"
        "if sub not in ('push', 'ls-remote'):\n"
        f"    os.execv({real!r}, [{real!r}, *args])\n"
        f"seen = {{k: os.environ.get(k) for k in {list(SEEN)!r}}}\n"
        f"open({str(log)!r}, 'a').write(json.dumps({{'argv': args, 'env': seen}}) + '\\n')\n"
        "if sub == 'ls-remote':\n"
        f"    if os.path.exists({str(answer)!r}):\n"
        f"        sys.stdout.buffer.write(open({str(answer)!r}, 'rb').read()); sys.exit(0)\n"
        f"    name = open({str(default)!r}).read()\n"
        "    if not name:\n"
        "        sys.stderr.write('fatal: repository not found\\n'); sys.exit(128)\n"
        "    print('ref: refs/heads/' + name + '\\tHEAD'); sys.exit(0)\n"
        f"sys.stderr.write(open({str(said)!r}).read() if os.path.exists({str(said)!r}) else '')\n"
        f"sys.exit(int(open({str(code)!r}).read()) if os.path.exists({str(code)!r}) else 0)\n"
    )
    stand_in.chmod(0o755)
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text("#!/bin/sh\nexit 1\n")
    gh.chmod(0o755)
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(os.lstat(clone / ".git").st_ino))
    monkeypatch.setenv(clonecheck.GIT_DEVICE_ENV, str(os.lstat(clone / ".git").st_dev))
    # The runner's layout, `…/agents/<placement>/git`, resolved and 0700 (ghpr.placement_layout).
    private = tmp_path.resolve() / "st" / "agents" / "plc-0003" / "git"
    private.parent.parent.parent.mkdir()
    for step in (private.parent.parent, private.parent, private):
        step.mkdir(mode=0o700)
        step.chmod(0o700)
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(private))
    (private / clonecheck.GIT_PATH.name).write_text(f"{stand_in}\n")
    (private / gitpush.PUSH).write_text(f"{REPOSITORY}\n{gh.parent}\n")
    monkeypatch.chdir(clone)
    return {"clone": clone, "log": log, "gh": str(gh), "default": default, "said": said,
            "answer": answer, "code": code, "record": private / gitpush.PUSH,
            "private": private}  # fmt: skip


def calls(placed: dict[str, Any], sub: str) -> list[dict[str, Any]]:
    log: Path = placed["log"]
    lines = log.read_text().splitlines() if log.exists() else []
    return [c for c in map(json.loads, lines) if sub in c["argv"]]


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    code: int | str | None
    try:
        code = cli.main(argv)
    except SystemExit as exc:  # argparse's own refusal of an option it lacks
        code = exc.code
    assert code in (session_module.EXIT_USAGE, session_module.EXIT_REFUSED), code
    return capsys.readouterr().err


@pytest.mark.parametrize("words", [[], ["origin"], [BRANCH], ["origin", BRANCH]])
def test_a_push_goes_to_the_recorded_repository_with_gh_as_the_only_helper(
    placed: dict[str, Any],
    words: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in DROPPED:
        monkeypatch.setenv(name, "set-by-the-session")
    monkeypatch.setenv("GIT_DIR", str(placed["clone"] / ".git"))
    assert cli.main(["git", "push", *words]) == 0
    (push,) = calls(placed, "push")
    helper = ["-c", "credential.helper=", "-c",
              f"credential.helper=!{shlex.quote(placed['gh'])} auth git-credential",
              "-c", "http.followRedirects=false"]  # fmt: skip
    ref = f"refs/heads/{BRANCH}"
    at = push["argv"].index("push")
    pushed = ["push", "--no-follow-tags", "--no-recurse-submodules", "--", URL, f"{ref}:{ref}"]
    assert push["argv"][at - 6 :] == [*helper, *pushed]
    assert push["env"]["GIT_ALLOW_PROTOCOL"] == "https"
    assert push["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert push["env"]["GIT_DIR"] != str(placed["clone"] / ".git")  # maity's own repository
    # None of the session's; GIT_ASKPASS is maity's empty one (proc.NO_PROMPT).
    dropped = {name: None for name in DROPPED} | {"GIT_ASKPASS": ""}
    assert {name: push["env"][name] for name in DROPPED} == dropped
    (asked,) = calls(placed, "ls-remote")  # the default branch, read through the same helper
    assert asked["argv"][-5:] == ["ls-remote", "--symref", "--", URL, "HEAD"]
    assert f"pushed {BRANCH} to {REPOSITORY}" in capsys.readouterr().out


def test_the_help_names_the_one_shape(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["git", "push", "--help"])
    assert exc.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "maity git push [origin] [<branch>] [--force-with-lease <sha>]" in out
    assert "never a URL, another remote" in out and "the default branch" in out


def test_a_lease_on_a_full_sha_is_the_only_force(placed: dict[str, Any]) -> None:
    assert cli.main(["git", "push", "--force-with-lease", SHA]) == 0
    (push,) = calls(placed, "push")
    assert f"--force-with-lease=refs/heads/{BRANCH}:{SHA}" in push["argv"]


@pytest.mark.parametrize(
    "words",
    [
        ["upstream", BRANCH],  # another remote
        [URL, BRANCH],
        [URL],
        ["https://user:tok@github.com/oliver-zehentleitner/maity.git"],
        ["ssh://git@github.com/oliver-zehentleitner/maity.git"],
        ["git@github.com:oliver-zehentleitner/maity.git"],
        ["file:///srv/other"],
        ["ext::sh -c touch% /srv/x"],
        ["/srv/other"],
        ["../other"],
        ["https://GitHub.com/Oliver-Zehentleitner/Maity.git"],
        ["https://evil.example/oliver-zehentleitner/maity.git"],
        ["origin", URL],
        [f"{BRANCH}:main"],  # src:dst
        ["origin", f"HEAD:{BRANCH}"],
        [f"+{BRANCH}"],  # a forced refspec
        [":main"],  # a delete
        ["refs/tags/v1"],  # a tag
        ["refs/heads/main"],
        ["HEAD"],
        ["feat/*"],
        ["a..b"],
        ["x@{1}"],
        ["--", "-x"],
        ["origin", BRANCH, "main"],
    ],
)
def test_anything_but_origin_and_a_branch_is_refused_before_git_runs(
    placed: dict[str, Any], words: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    err = refused(["git", "push", *words], capsys)
    assert calls(placed, "push") == [] and calls(placed, "ls-remote") == []
    assert "maity git push [origin] [<branch>]" in err
    assert "user:tok@" not in err  # a credential typed in a URL is not echoed


@pytest.mark.parametrize(
    "options",
    [
        ["--force"], ["-f"], ["--force-with-lease"], ["--force-with-lease", "main"],
        ["--force-with-lease", SHA[:12]], ["--force-with-lease", SHA.upper()],
        [f"--force-with-lease=refs/heads/{BRANCH}:{SHA}"], ["--tags"], ["--follow-tags"],
        ["--delete", BRANCH], ["--mirror"], ["--all"], ["--repo", URL], ["-o", "x"],
        ["--push-option", "x"], ["--receive-pack", "sh"], ["--exec", "sh"], ["--no-verify"],
        ["--forc", "x"],
    ],
)  # fmt: skip
def test_other_options_and_forces_are_refused(
    placed: dict[str, Any], options: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    refused(["git", "push", *options], capsys)
    assert calls(placed, "push") == []


@pytest.mark.parametrize(("default", "branch"), [("main", "main"), ("Main", "main")])
def test_the_default_branch_is_refused_for_a_lead_too(
    placed: dict[str, Any], default: str, branch: str, capsys: pytest.CaptureFixture[str]
) -> None:
    placed["default"].write_text(default)
    (placed["private"] / ghpr.LEAD).write_text("lead\n")  # a lead pushes no default branch either
    err = refused(["git", "push", "origin", branch], capsys)
    assert "default branch" in err
    assert calls(placed, "push") == [] and len(calls(placed, "ls-remote")) == 1


def test_an_unread_default_branch_pushes_nothing(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["default"].write_text("")
    assert "default branch could not be read" in refused(["git", "push"], capsys)
    assert calls(placed, "push") == []


@pytest.mark.parametrize(
    "answer",
    [
        b"ref: refs/heads/\tHEAD\n",  # an empty name
        b"ref: refs/heads/a..b\tHEAD\n",  # a name git does not take
        b"ref: refs/heads/ main\tHEAD\n",
        b"ref: refs/heads/main\r\tHEAD\n",  # a stray carriage return
        b"ref: refs/tags/v1\tHEAD\n",  # no branch
        b"ref: main\tHEAD\n",
        f"{SHA}\tHEAD\n".encode(),  # no symref line
        b"",
        b"ref: refs/heads/main\tHEAD\nref: refs/heads/other\tHEAD\n",  # two answers
    ],
)
def test_a_default_branch_answer_that_names_no_single_branch_pushes_nothing(
    placed: dict[str, Any], answer: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """ls-remote exits 0 but names no default branch: fail closed, as when it cannot run."""
    placed["answer"].write_bytes(answer)
    assert "default branch could not be read" in refused(["git", "push"], capsys)
    assert calls(placed, "push") == [] and len(calls(placed, "ls-remote")) == 1


@pytest.mark.parametrize(
    "answer",
    [
        b"ref: refs/heads/ma\xffin\tHEAD\n",  # not UTF-8: no U+FFFD stands in for it
        b"ref: refs/heads/main\tHEAD\n\xc3\tHEAD\n",  # a stray byte elsewhere in the answer
    ],
)
def test_a_default_branch_answer_that_is_not_utf8_pushes_nothing(
    placed: dict[str, Any], answer: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    """Decoded with replacement, `ma\\ufffdin` would pass as a printable branch name the
    remote never gave, and the push would go ahead (review of #2598): fail closed."""
    placed["answer"].write_bytes(answer)
    err = refused(["git", "push"], capsys)
    assert "default branch could not be read" in err and "not UTF-8" in err
    assert calls(placed, "push") == [] and len(calls(placed, "ls-remote")) == 1


def test_a_default_branch_answer_with_crlf_line_ends_is_read(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["answer"].write_bytes(f"ref: refs/heads/main\tHEAD\r\n{SHA}\tHEAD\r\n".encode())
    assert "default branch" in refused(["git", "push", "main"], capsys)
    assert calls(placed, "push") == []
    assert cli.main(["git", "push"]) == 0
    assert len(calls(placed, "push")) == 1


@pytest.mark.parametrize(
    "origin",
    [
        "https://GitHub.com/Oliver-Zehentleitner/Maity.git",
        "git@github.com:oliver-zehentleitner/maity",
        "https://github.com/oliver-zehentleitner/maity/",
    ],
)
def test_an_origin_of_the_same_repository_in_another_spelling_pushes_to_the_record(
    placed: dict[str, Any], origin: str
) -> None:
    git("-C", str(placed["clone"]), "remote", "set-url", "origin", origin)
    assert cli.main(["git", "push"]) == 0
    (push,) = calls(placed, "push")
    assert URL in push["argv"] and origin not in push["argv"]


@pytest.mark.parametrize(
    "origin",
    [
        "https://github.com/oliver-zehentleitner/other.git",
        "https://gitlab.com/oliver-zehentleitner/maity",
        "https://user:tok@github.com/someone/maity.git",
        "file:///srv/other",
        "/srv/other",
    ],
)
def test_an_origin_of_another_repository_is_refused(
    placed: dict[str, Any], origin: str, capsys: pytest.CaptureFixture[str]
) -> None:
    git("-C", str(placed["clone"]), "remote", "set-url", "origin", origin)
    err = refused(["git", "push"], capsys)
    assert "is not its repository" in err and "tok" not in err
    assert calls(placed, "push") == [] and calls(placed, "ls-remote") == []


@pytest.mark.parametrize(
    "origin",
    [
        f"https://github.com/oliver-zehentleitner/{KELVIN}it{LONG_S}.git",
        f"https://github.com/oliver-zehentleitner/kit{LONG_S}",
        f"git@github.com:oliver-zehentleitner/{KELVIN}its",
    ],
)
def test_an_origin_that_folds_to_the_record_only_outside_ascii_is_refused(
    placed: dict[str, Any], origin: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The Kelvin sign U+212A casefolds to `k` and the long s U+017F to `s`: another
    repository, never taken for the recorded `kits` (review of #2598)."""
    gh = Path(placed["gh"]).parent
    placed["record"].write_text(f"github.com/oliver-zehentleitner/kits\n{gh}\n")
    assert origin.split("/")[-1].removesuffix(".git").casefold() == "kits"
    git("-C", str(placed["clone"]), "remote", "set-url", "origin", origin)
    assert "is not its repository" in refused(["git", "push"], capsys)
    assert calls(placed, "push") == [] and calls(placed, "ls-remote") == []


def test_a_clone_without_origin_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    git("-C", str(placed["clone"]), "remote", "remove", "origin")
    assert "no remote origin" in refused(["git", "push"], capsys)
    assert calls(placed, "push") == []


def test_a_missing_local_branch_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert "no branch 'nope'" in refused(["git", "push", "nope"], capsys)
    assert calls(placed, "push") == []


@pytest.mark.parametrize(
    "content",
    [None, "", "github.com/o/n\n", f"{REPOSITORY}\n/bin\nextra\n", "github.com:2222/o/n\n/bin\n",
     "https://github.com/o/n\n/bin\n",
     # A short id: pytest puts the id into PYTEST_CURRENT_TEST, and Windows refuses
     # an environment value this long.
     pytest.param("x" * (gitpush.RECORD_MAX + 1), id="over-the-limit"),
     "github.com/./n\n/bin\n",
     "github.com/o/..\n/bin\n", "../o/n\n/bin\n", "-github.com/o/n\n/bin\n"],
)  # fmt: skip
def test_a_record_the_runner_does_not_write_is_refused(
    placed: dict[str, Any], content: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    record: Path = placed["record"]
    if content is None:
        record.unlink()
    else:
        record.write_text(content)
    err = refused(["git", "push"], capsys)
    assert "record" in err
    assert calls(placed, "push") == []


def test_a_record_in_the_clone_is_never_read(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The clone is the agent's to write: a decoy there counts for nothing, and under Codex
    (records in the clone) maity git push does not run at all."""
    placed["record"].unlink()
    (placed["clone"] / ".git" / "maity" / gitpush.PUSH).write_text(f"{REPOSITORY}\n/bin\n")
    assert "recorded no repository" in refused(["git", "push"], capsys)
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, clonecheck.IN_CLONE)
    assert "not under Codex" in refused(["git", "push"], capsys)
    assert calls(placed, "push") == []


def test_a_record_outside_this_placements_own_directory_is_refused(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only `…/agents/<this placement>/git`, the runner's layout (ghpr.placement_layout)."""
    private: Path = placed["private"]
    other = private.parent.parent / "plc-0004" / "git"
    other.mkdir(parents=True, mode=0o700)
    for record in private.iterdir():
        (other / record.name).write_bytes(record.read_bytes())
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(other))
    assert "not this placement's directory" in refused(["git", "push"], capsys)
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(private))
    private.chmod(0o770)
    assert "writable by group or others" in refused(["git", "push"], capsys)
    private.chmod(0o700)
    assert calls(placed, "push") == []


def test_a_replaced_git_directory_or_no_placement_is_refused(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    inode = os.lstat(placed["clone"] / ".git").st_ino
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(inode + 1))
    assert "renamed or replaced" in refused(["git", "push"], capsys)
    monkeypatch.delenv("MAITY_PLACEMENT")
    monkeypatch.delenv("GIT_COMMON_DIR")
    assert "runs only in a session a runner placed" in refused(["git", "push"], capsys)
    assert calls(placed, "push") == []


def test_the_remote_text_is_cleaned(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["said"].write_text("remote: \x1b[2Jhi from https://user:tok@example.invalid/x\n")
    assert cli.main(["git", "push"]) == 0
    err = capsys.readouterr().err
    assert "\x1b" not in err and "user:tok@" not in err and "hi from" in err


def test_a_failed_push_keeps_its_code_and_says_no_pushed(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["said"].write_text("! [rejected] (non-fast-forward)\n")
    placed["code"].write_text("1")
    assert cli.main(["git", "push"]) == 1
    out, err = capsys.readouterr()
    assert "pushed" not in out and "[rejected]" in err


@pytest.mark.parametrize("code", [0, 1])
def test_a_proxy_with_credentials_keeps_the_remote_text_back(
    placed: dict[str, Any],
    code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """While a proxy variable carries credentials only git's exit code and class are said."""
    monkeypatch.setenv("HTTPS_PROXY", "http://u:secret@proxy.invalid:3128")
    placed["said"].write_text("remote: the remote's own words\n")
    placed["code"].write_text(str(code))
    assert cli.main(["git", "push"]) == code
    out, err = capsys.readouterr()
    assert "own words" not in out + err and "secret" not in out + err
    if code:
        assert "git push failed (exit 1" in err and "pushed" not in out
    else:
        assert err == "" and f"pushed {BRANCH} to {REPOSITORY}" in out


def context(tmp_path: Path, harness_id: str, repository: str | None) -> adapters.Context:
    harness = config.Harness(harness_id, ("interactive", "supervised"), "interactive", ("opus",))
    agent_dir = tmp_path / "st" / "agents" / "plc-0003"
    agent_dir.mkdir(parents=True, mode=0o700)
    workspace = {"workspace": {"repository": repository}} if repository else {}
    return adapters.Context(
        placement={"id": "plc-0003", "mode": "interactive", "model": "opus", **workspace},
        harness=harness, binary="/usr/bin/claude", clone=tmp_path / "ws" / "agent-3",
        agent_dir=agent_dir, grant=config.RepositoryGrant(), restart=config.Restart(),
        version="2.1.325",
    )  # fmt: skip


def test_the_runner_records_the_repository_and_its_path_for_claude_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every Claude Code placement with a repository, pull requests granted or not; the
    record lies in the runner's directory for the agent, not in the clone."""
    monkeypatch.setenv("PATH", os.pathsep.join(["/opt/gh/bin", "relative/bin", "/usr/bin"]))
    ctx = context(tmp_path, "claude-code", "https://GitHub.com/oliver-zehentleitner/maity.git")
    (ctx.clone / ".git").mkdir(parents=True)
    adapters.launch(ctx)
    record = (ctx.agent_dir / "git" / gitpush.PUSH).read_text()
    assert record == f"{REPOSITORY}\n/opt/gh/bin{os.pathsep}/usr/bin\n"
    assert not (ctx.clone / ".git" / "maity" / gitpush.PUSH).exists()


def test_a_gitlab_subgroup_project_is_recorded_and_pushed_to_by_its_whole_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2 to 22 segments off github.com and bitbucket.org, as the hub stores a repository: the
    record holds the whole path and the push goes to its https URL (tsk-7rerkwkedrzp)."""
    monkeypatch.setenv("PATH", "/usr/bin")
    ctx = context(tmp_path, "claude-code", "https://gitlab.example/g/sub/name.git")
    assert adapters.push_record(ctx) == "gitlab.example/g/sub/name\n/usr/bin\n"
    assert gitpush.url_of("gitlab.example/g/sub/name") == "https://gitlab.example/g/sub/name.git"
    assert gitpush.url_of(REPOSITORY) == f"https://{REPOSITORY}.git"
    deep = "gitlab.example/" + "/".join(f"g{i}" for i in range(1, 22)) + "/n"  # 22 segments
    assert gitpush.plain_repository(deep)
    assert gitpush.url_of(deep) == f"https://{deep}.git"


@pytest.mark.parametrize(
    "repository",
    ["github.com/o/sub/n", "bitbucket.org/o/sub/n", "gitlab.example/g",
     "gitlab.example/" + "/".join(f"g{i}" for i in range(1, 23)) + "/n",  # 23 segments
     "gitlab.example/g/-/n", "gitlab.example/g//n", "gitlab.example:2222/g/sub/n",
     "gitlab.example/g/./n"],
)  # fmt: skip
def test_a_path_the_hub_does_not_store_is_no_push_record(repository: str) -> None:
    assert not gitpush.plain_repository(repository)


@pytest.mark.parametrize(
    ("harness_id", "repository"),
    [("codex", REPOSITORY), ("opencode", REPOSITORY), ("antigravity", REPOSITORY),
     ("claude-code", None), ("claude-code", "github.com:2222/o/n"), ("claude-code", "/srv/o/n"),
     ("claude-code", "github.com/./n"), ("claude-code", "github.com/o/.."),
     ("claude-code", "../o/n"), ("claude-code", "-github.com/o/n")],
)  # fmt: skip
def test_no_push_record_without_claude_code_or_a_plain_repository(
    tmp_path: Path, harness_id: str, repository: str | None
) -> None:
    assert adapters.push_record(context(tmp_path, harness_id, repository)) == ""


def test_a_former_push_record_is_cleared_at_the_next_start(tmp_path: Path) -> None:
    ctx = context(tmp_path, "claude-code", None)
    (ctx.clone / ".git").mkdir(parents=True)
    (ctx.agent_dir / "git").mkdir()
    (ctx.agent_dir / "git" / gitpush.PUSH).write_text("github.com/o/other\n/bin\n")
    adapters.launch(ctx)
    assert (ctx.agent_dir / "git" / gitpush.PUSH).read_text() == ""


# The forge kind (tsk-hbe2rrx3h2ja): a GitHub push record is the two lines it always was; a
# GitLab one has a first line `gitlab`; anything else is not one the runner writes.


def test_a_github_push_record_is_the_two_lines_it_always_was(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert placed["record"].read_text() == f"{REPOSITORY}\n{Path(placed['gh']).parent}\n"
    assert cli.main(["git", "push"]) == 0
    (push,) = calls(placed, "push")
    assert URL in push["argv"]
    assert f"pushed {BRANCH} to {REPOSITORY}" in capsys.readouterr().out


def test_a_push_record_of_kind_gitlab_is_refused_before_git_runs(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """gh's login is GitHub's; a repository the runner lists as GitLab's, with no `push_ssh`
    record beside it (test_gitpush_ssh.py has the push with one), is refused in words, not
    tried with gh's credential helper."""
    placed["record"].write_text(f"gitlab\ngitlab.com/g/p\n{Path(placed['gh']).parent}\n")
    err = refused(["git", "push"], capsys)
    assert "the runner offers no push key for this clone's repository" in err
    assert "(gitlab.com/g/p, which it records as gitlab)" in err and "push_ssh" in err
    assert calls(placed, "push") == [] and calls(placed, "ls-remote") == []


@pytest.mark.parametrize(
    "content",
    [
        f"github\n{REPOSITORY}\n/bin\n",  # `github` is never a first line
        "github\n",
        "gitlab\n",
        "gitlab\ngitlab.com/g/p\n",
        "bitbucket\ngithub.com/o/n\n/bin\n",
    ],
)
def test_any_other_push_record_is_not_one_the_runner_writes(
    placed: dict[str, Any], content: str, capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text(content)
    err = refused(["git", "push"], capsys)
    assert f"the runner's record {gitpush.PUSH} is not one it writes" in err
    assert calls(placed, "push") == []


def test_the_runner_records_a_gitlab_repository_with_the_gitlab_line(tmp_path: Path) -> None:
    ctx = context(tmp_path, "claude-code", "https://gitlab.com/g/p")
    # Without `[forges]`' word in the context (Context.forge), GitHub's two-line form.
    assert adapters.push_record(ctx).splitlines()[0] == "gitlab.com/g/p"
    ctx = dataclasses.replace(ctx, forge=ghpr.GITLAB)
    assert adapters.push_record(ctx).splitlines()[:2] == ["gitlab", "gitlab.com/g/p"]
