"""`maity gh`: a placed agent's pull requests on its own clone's repository, nothing else.

One test per way around the pin that the review of #1663 named or the design ruled out:
bundled flags, another repository by option, URL or environment, a body file outside the
clone (a link, `..`, `.git`, the login file), gh's other file options, and a forged record
(cli/context/runner.md 9f43804d).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from maity_runner import supervisor
from maity_runner.asuser import AsUser

from maity import cli, clonecheck, ghpr, hub, inclone, repourl, state
from maity import session as session_module
from maity.commands import report

REPOSITORY = "github.com/oliver-zehentleitner/maity"
# Where a record in the clone would lie (Codex's IN_CLONE): a file the agent can write, which
# maity never reads for pull requests.
CLONE_RECORD = Path(".git", "maity", ghpr.PULL_REQUESTS)
BRANCH = "agent-g/the-change"
# What gh must not see from maity's environment: another repository, host, configuration or
# login, or a program to start (ghpr.ENV_PASSED is what it does see).
DROPPED = (
    "GH_REPO", "GH_HOST", "GH_CONFIG_DIR", "XDG_CONFIG_HOME", "GH_TOKEN", "GITHUB_TOKEN",
    "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_PAGER", "PAGER", "GH_BROWSER",
    "BROWSER", "GH_EDITOR", "EDITOR", "VISUAL", "GH_FORCE_TTY", "GH_DEBUG",
)  # fmt: skip
# The tests that start gh: a Python script with a shebang stands in for it, which Windows
# does not run (a real gh there is an .exe). Every refusal comes before gh starts and runs
# everywhere.
runs_gh = pytest.mark.skipif(
    os.name == "nt",
    reason="the stand-in for gh is a shebang script, which Windows cannot start;"
    " a real gh there is an .exe",
)
# The tests that read a body file: maity walks to it through descriptors (`dir_fd`,
# O_NOFOLLOW), which Windows lacks, so there it refuses `--body-file` (tested below).
walks = pytest.mark.skipif(
    not inclone.WALKS,
    reason="no dir_fd or O_NOFOLLOW here, so maity refuses every --body-file",
)


@pytest.fixture
def placed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A runner's clone with a pull-request record and a gh that writes down how it ran."""
    clone = tmp_path / "ws" / "maity" / "agent-3"
    clone.mkdir(parents=True)
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", "-b", BRANCH, str(clone)], check=True)
    (clone / ".git" / "maity").mkdir()
    log = tmp_path / "gh.json"
    # On Windows a program on a search path is found by a PATHEXT suffix, never as a bare `gh`
    # (proc.program, as Windows itself): the stand-in is `gh.exe` there. Tests that run it skip
    # Windows (runs_gh); the others only need `maity gh` to find it on the recorded PATH.
    gh = tmp_path / "bin" / ("gh.exe" if os.name == "nt" else "gh")
    gh.parent.mkdir()
    gh.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"json.dump({{'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd(),"
        f" 'env': {{k: os.environ.get(k) for k in {[*DROPPED, 'PATH', 'GH_PROMPT_DISABLED']!r}}}}},"
        f" open({str(log)!r}, 'w'))\n"
    )
    gh.chmod(0o755)
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    # As the runner starts a session (#1683): the .git it recorded, git's own directory.
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(os.lstat(clone / ".git").st_ino))
    monkeypatch.setenv(clonecheck.GIT_DEVICE_ENV, str(os.lstat(clone / ".git").st_dev))
    private = tmp_path / "agent" / "git"
    private.mkdir(parents=True)
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(private))
    # The runner's records, in its directory for the agent, never in the clone.
    (private / clonecheck.GIT_PATH.name).write_text(git + "\n")
    # The runner's PATH, where `maity gh` looks gh up at each call (point 15).
    (private / ghpr.PULL_REQUESTS).write_text(f"{REPOSITORY}\n{gh.parent}\n")
    monkeypatch.chdir(clone)
    return {"clone": clone, "log": log, "gh": str(gh), "record": private / ghpr.PULL_REQUESTS}


def ran(placed: dict[str, Any]) -> dict[str, Any] | None:
    log: Path = placed["log"]
    return json.loads(log.read_text()) if log.exists() else None


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    code: int | str | None
    try:
        code = cli.main(argv)
    except SystemExit as exc:  # argparse's own refusal of an option or command it lacks
        code = exc.code
    assert code in (session_module.EXIT_USAGE, session_module.EXIT_REFUSED), code
    return capsys.readouterr().err


@runs_gh
def test_create_runs_gh_on_the_recorded_repository_with_the_body_on_stdin(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in DROPPED:
        monkeypatch.setenv(name, "set-by-the-session")
    (placed["clone"] / "body.md").write_text("Card tsk-x\n")
    assert cli.main(["gh", "pr", "create", "--title", "-R x", "--body-file", "body.md",
                     "--base", "main", "--draft"]) == 0  # fmt: skip
    call = ran(placed)
    assert call is not None
    assert call["argv"] == ["pr", "create", f"--repo={REPOSITORY}", "--title=-R x",
                            "--body-file=-", "--base=main", f"--head={BRANCH}",
                            "--draft"]  # fmt: skip
    assert call["stdin"] == "Card tsk-x\n"
    # gh runs in an empty directory of its own: it reads nothing from the clone's .git.
    assert Path(call["cwd"]).resolve() != placed["clone"].resolve()
    assert placed["clone"].resolve() not in Path(call["cwd"]).resolve().parents
    assert call["env"]["GH_PROMPT_DISABLED"] == "1"
    assert call["env"]["PATH"].split(os.pathsep)[0] == str(Path(placed["gh"]).parent)
    assert {name: call["env"][name] for name in DROPPED} == {name: None for name in DROPPED}


def test_gh_gets_no_all_proxy(tmp_path: Path) -> None:
    """gh's proxy names are ENV_PASSED's; git's wider list (clonecheck.ENV_PROXY) is not
    merged in."""
    environ = {
        "ALL_PROXY": "http://proxy.invalid:3128",
        "all_proxy": "http://proxy.invalid:3128",
        "HTTPS_PROXY": "http://proxy.invalid:3128",
    }
    env = ghpr.gh_env(environ, str(tmp_path / "bin" / "gh"))
    assert "ALL_PROXY" not in env and "all_proxy" not in env
    assert env["HTTPS_PROXY"] == "http://proxy.invalid:3128"


@runs_gh
def test_view_takes_a_number_or_branch_after_the_options_end(placed: dict[str, Any]) -> None:
    assert cli.main(["gh", "pr", "view", "1663", "--json", "state,headRefOid", "--comments"]) == 0
    call = ran(placed)
    assert call is not None
    assert call["argv"] == ["pr", "view", f"--repo={REPOSITORY}", "--json=state,headRefOid",
                            "--comments", "--", "1663"]  # fmt: skip


@pytest.mark.parametrize(
    "argv",
    [
        ["gh", "pr", "create", "-dR", "other/repo", "--title", "t", "--body", "b"],  # bundle
        ["gh", "pr", "create", "--repo", "other/repo", "--title", "t", "--body", "b"],
        ["gh", "pr", "create", "-R", "other/repo", "--title", "t", "--body", "b"],
        ["gh", "pr", "view", "--hostname", "evil.example"],
        ["gh", "pr", "create", "-T", "x", "--title", "t", "--body", "b"],  # a template file
        ["gh", "pr", "create", "--template", "x", "--title", "t", "--body", "b"],
        ["gh", "pr", "create", "-F", "x", "--title", "t"],  # gh's short body file
        ["gh", "pr", "create", "--titl", "t", "--body", "b"],  # no abbreviations
        ["gh", "pr", "creat", "--title", "t", "--body", "b"],
        ["gh", "pr", "merge", "1"],
        ["gh", "api", "repos/other/repo"],
        ["gh", "pr", "create", "--title", "t"],  # a body is required
    ],
)
def test_options_it_does_not_know_are_refused_before_gh_runs(
    placed: dict[str, Any], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    refused(argv, capsys)
    assert ran(placed) is None


@pytest.mark.parametrize(
    "selector",
    ["https://github.com/other/repo/pull/1", "other/repo#1", "owner:branch", "-R", "a b"],
)
def test_a_url_or_another_repositorys_selector_is_refused(
    placed: dict[str, Any], selector: str, capsys: pytest.CaptureFixture[str]
) -> None:
    err = refused(["gh", "pr", "view", "--", selector], capsys)
    assert ran(placed) is None
    assert "maity gh pr view" in err or "invalid" in err  # what is allowed, or argparse's own


def test_a_refusal_names_what_is_allowed(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    err = refused(["gh", "pr", "view", "https://github.com/other/repo/pull/1"], capsys)
    assert "maity gh pr create --title" in err and "maity gh pr view" in err
    assert "maity gh pr list [--limit <n, at most 1000>] [--json]" in err
    with pytest.raises(SystemExit):
        cli.main(["gh", "--help"])
    shown = " ".join(capsys.readouterr().out.split())  # argparse wraps the description
    assert "maity gh pr list [--limit <n, at most 1000>] [--json]" in shown


@pytest.mark.parametrize("name", ["base", "head"])
def test_a_branch_option_that_is_not_a_branch_is_refused(
    placed: dict[str, Any], name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    refused(["gh", "pr", "create", "--title", "t", "--body", "b", f"--{name}", "other:x"], capsys)
    assert ran(placed) is None


def test_json_fields_are_names_and_commas_only(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    refused(["gh", "pr", "view", "--json", "state --jq .x"], capsys)
    assert ran(placed) is None


def login_file(tmp_path: Path) -> Path:
    hosts = tmp_path / "home" / ".config" / "gh" / "hosts.yml"
    hosts.parent.mkdir(parents=True)
    hosts.write_text("github.com:\n  oauth_token: dummysecret\n")
    return hosts


def test_a_body_file_outside_the_clone_is_refused(
    placed: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hosts = login_file(tmp_path)
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", str(hosts)], capsys)
    assert "not a file in this clone" in err and ran(placed) is None


@runs_gh
@walks
def test_a_body_file_in_the_recorded_scratch_is_sent_and_one_outside_both_names_both(
    placed: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    room = tmp_path / "ws" / "maity" / ".scratch" / "plc-0003"  # beside the clone (§15.5)
    room.mkdir(parents=True)
    private = Path(os.environ[clonecheck.GIT_PRIVATE_ENV])
    (private / clonecheck.SCRATCH_RECORD).write_text(f"{room}\n")
    (room / "body.md").write_text("Card tsk-x, from the scratch\n")
    create = ["gh", "pr", "create", "--title", "t", "--body-file"]
    assert cli.main([*create, str(room / "body.md")]) == 0
    call = ran(placed)
    assert call is not None and call["stdin"] == "Card tsk-x, from the scratch\n"
    placed["log"].unlink()
    err = refused([*create, str(login_file(tmp_path))], capsys)
    assert ran(placed) is None
    assert f"not a file in this clone ({placed['clone']})" in err
    assert f"or in the placement's scratch ({room})" in err
    assert f"this clone ({room})" not in err  # the scratch is never called the clone


@walks
def test_a_link_in_the_clone_to_a_file_outside_is_refused(
    placed: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (placed["clone"] / "body.md").symlink_to(login_file(tmp_path))
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"], capsys)
    assert "a link; name the file itself" in err and ran(placed) is None


def test_dot_dot_out_of_the_clone_is_refused(
    placed: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    login_file(tmp_path)
    up = "../../../home/.config/gh/hosts.yml"
    assert (placed["clone"] / up).exists()
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", up], capsys)
    assert "not a file in this clone" in err and ran(placed) is None


@walks
def test_a_file_under_the_clones_git_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (placed["clone"] / ".git" / "maity" / "credential").write_text("dummysecret\n")
    err = refused(["gh", "pr", "create", "--title", "t",
                   "--body-file", ".git/maity/credential"], capsys)  # fmt: skip
    assert "under the clone's .git" in err and ran(placed) is None


@walks
def test_a_body_over_the_limit_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (placed["clone"] / "body.md").write_bytes(b"x" * (ghpr.BODY_MAX + 1))
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"], capsys)
    assert "over" in err and ran(placed) is None


@runs_gh
@walks
def test_a_body_file_is_capped_at_65536_bytes_not_the_general_10_mib(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """`maity gh`'s body file has its own cap, the forge's limit for a pull request body, far
    below the 10 MiB of every other file maity reads for a placed agent (tsk-gd95ezf2w9ra):
    the docs name both."""
    assert ghpr.BODY_MAX == 65536
    (placed["clone"] / "body.md").write_bytes(b"x" * ghpr.BODY_MAX)
    assert cli.main(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"]) == 0
    call = ran(placed)
    assert call is not None and len(call["stdin"]) == ghpr.BODY_MAX
    (placed["clone"] / "body.md").write_bytes(b"x" * (ghpr.BODY_MAX + 1))
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"], capsys)
    assert "over" in err


def test_without_a_record_the_grant_is_named(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text("")
    err = refused(["gh", "pr", "view"], capsys)
    assert "pull_requests = true" in err and ran(placed) is None


@pytest.mark.parametrize(
    "record",
    [
        "github.com/o/n\n",  # no gh line
        "https://github.com/o/n\n{gh}\n",  # not the runner's form
        "github.com/o/n\n{gh}\nextra\n",
        "github.com/o/n\nrelative/gh\n",
    ],
)
def test_a_record_the_runner_does_not_write_is_refused(
    placed: dict[str, Any], record: str, capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text(record.format(gh=placed["gh"]))
    refused(["gh", "pr", "view"], capsys)
    assert ran(placed) is None


def test_a_subgroup_repository_is_refused_in_words_and_gh_never_runs(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The runner may now record a GitLab project in a subgroup (2 to 22 segments); gh takes
    `owner/name` only, so `maity gh` says so instead of passing a longer path or calling the
    record one it does not write (tsk-7rerkwkedrzp)."""
    placed["record"].write_text(f"gitlab.example/g/sub/n\n{Path(placed['gh']).parent}\n")
    err = refused(["gh", "pr", "view"], capsys)
    assert "owner/name only" in err and "gitlab.example/g/sub/n has 3 path segments" in err
    assert "not one it writes" not in err
    assert ran(placed) is None


def test_owner_name_splits_two_segments_and_refuses_more() -> None:
    assert ghpr.owner_name("github.com/o/n") == ("github.com", "o", "n")
    assert repourl.recorded("gitlab.example/g/sub/n")
    deep = "gitlab.example/" + "/".join(f"g{i}" for i in range(1, 22)) + "/n"  # 22
    assert repourl.recorded(deep)
    assert not repourl.recorded(deep.replace("/n", "/g22/n"))  # 23
    assert not repourl.recorded("github.com/o")
    for repository in ("gitlab.example/g/sub/n", deep):
        with pytest.raises(ghpr.Refused, match="owner/name only"):
            ghpr.owner_name(repository)


def refused_without_waiting(fifo: Path, argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """`refused(argv)` where `fifo` stands in for a runner record: the call must refuse and
    not wait on the FIFO. Should it wait (a record opened without O_NONBLOCK), the test opens
    the FIFO's other end after a while, which releases the call, and fails instead of
    hanging."""
    out: list[str] = []
    call = threading.Thread(target=lambda: out.append(refused(argv, capsys)), daemon=True)
    call.start()
    call.join(10)
    waited = call.is_alive()
    if waited:
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        call.join(10)
    assert not waited, f"{fifo.name}: the call waited on a FIFO"
    return out[0]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs here")
def test_a_fifo_as_the_pull_requests_record_is_refused_without_waiting(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Security A1806 of #2054: the runner's records are opened without blocking, so a FIFO
    planted in a record's place is refused by the regular-file check, never waited on."""
    record = placed["record"]
    record.unlink()
    os.mkfifo(record, 0o600)
    err = refused_without_waiting(record, ["gh", "pr", "view"], capsys)
    assert "not readable" in err and ran(placed) is None


def test_a_linked_record_is_refused(
    placed: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = tmp_path / "record"
    other.write_text(f"github.com/other/repo\n{placed['gh']}\n")
    record = placed["record"]
    record.unlink()
    record.symlink_to(other)
    err = refused(["gh", "pr", "view"], capsys)
    assert "not readable" in err and ran(placed) is None


def test_outside_a_runners_placement_it_refuses(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.delenv("MAITY_PLACEMENT")
    monkeypatch.delenv("GIT_COMMON_DIR")
    monkeypatch.chdir(tmp_path)
    err = refused(["gh", "pr", "view"], capsys)
    assert "a session a runner placed" in err and ran(placed) is None


@runs_gh
def test_gh_exit_code_is_maitys(placed: dict[str, Any]) -> None:
    gh = Path(placed["gh"])
    gh.write_text("#!/bin/sh\nexit 7\n")
    assert cli.main(["gh", "pr", "view"]) == 7


@runs_gh
def test_the_body_file_is_read_from_where_the_agent_is(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative path is the agent's, from its current directory in the clone."""
    sub = placed["clone"] / "docs"
    sub.mkdir()
    (sub / "body.md").write_text("from docs\n")
    monkeypatch.chdir(sub)
    assert cli.main(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"]) == 0
    call = ran(placed)
    assert call is not None and call["stdin"] == "from docs\n"


def test_no_dropped_variable_is_passed() -> None:
    assert not set(DROPPED) & set(ghpr.ENV_PASSED)
    assert "PATH" not in ghpr.ENV_PASSED  # gh's own directory and the system's, set by maity


@runs_gh
@pytest.mark.parametrize("argv", [[], ["1663"], [BRANCH], ["--comments"], ["1663", "--comments"]])
def test_view_never_runs_gh_without_json(placed: dict[str, Any], argv: list[str]) -> None:
    """gh's own text view asks for fields an older gh's query names and the forge refuses
    (`projectCards`, gh 2.46): maity always names the fields and prints them itself."""
    assert cli.main(["gh", "pr", "view", *argv]) == 0
    call = ran(placed)
    assert call is not None
    fields = [arg for arg in call["argv"] if arg.startswith("--json=")]
    expected = ",".join([*ghpr.VIEW_FIELDS, *(["comments"] if "--comments" in argv else [])])
    assert fields == [f"--json={expected}"]
    assert "--comments" not in call["argv"]  # comments come as a field
    assert "projectCards" not in expected


@runs_gh
def test_view_without_json_prints_the_pull_request_as_text(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    answer = {
        "number": 1709, "title": "e2e (close me)", "state": "OPEN", "isDraft": True,
        "url": "https://github.com/o/r/pull/1709", "headRefName": "e2e-1663",
        "baseRefName": "main", "author": {"login": "agent"}, "body": "Card tsk-x\n",
        "comments": [{"author": {"login": "reviewer"}, "createdAt": "2026-11-12T20:00:00Z",
                      "body": "looks fine"}],
    }  # fmt: skip
    Path(placed["gh"]).write_text(
        f"#!{sys.executable}\nimport sys\nsys.stdout.write({json.dumps(answer)!r})\n"
    )
    assert cli.main(["gh", "pr", "view", "1709", "--comments"]) == 0
    assert capsys.readouterr().out == (
        "#1709 e2e (close me)\n"
        "OPEN (draft)  e2e-1663 -> main  by agent\n"
        "https://github.com/o/r/pull/1709\n"
        "\n"
        "Card tsk-x\n"
        "\n"
        "--- reviewer, 2026-11-12T20:00:00Z\n"
        "looks fine\n"
    )


@runs_gh
def test_view_with_json_passes_gh_s_answer_through(
    placed: dict[str, Any], capfd: pytest.CaptureFixture[str]
) -> None:
    Path(placed["gh"]).write_text(f'#!{sys.executable}\nprint(\'{{"state":"OPEN"}}\')\n')
    assert cli.main(["gh", "pr", "view", "--json", "state"]) == 0
    assert capfd.readouterr().out == '{"state":"OPEN"}\n'


@runs_gh
def test_view_without_json_prints_what_is_not_gh_s_json_as_it_came(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    Path(placed["gh"]).write_text(f"#!{sys.executable}\nprint('not json')\n")
    assert cli.main(["gh", "pr", "view"]) == 0
    assert capsys.readouterr().out == "not json\n"


@runs_gh
def test_view_without_a_selector_names_the_current_branch(placed: dict[str, Any]) -> None:
    """gh does not read the branch from git: maity names it, read with its own pinned git."""
    assert cli.main(["gh", "pr", "view"]) == 0
    call = ran(placed)
    assert call is not None and call["argv"][-2:] == ["--", BRANCH]


# `pr list` (tsk-m7vpf3b3zfss): the open pull requests of the pinned repository, four fields.
SHA256 = "ab" * 32
LISTED = [
    {"number": 2359, "headRefOid": "a" * 40, "headRefName": "agent-g/one",
     "isCrossRepository": False},
    {"number": 2301, "headRefOid": SHA256, "headRefName": "fork-branch",
     "isCrossRepository": True},
]  # fmt: skip


def list_gh(placed: dict[str, Any], answer: Any, code: int = 0, err: str = "") -> None:
    """A gh that writes down its argv like the fixture's and answers `answer` (JSON unless a
    str is given), with `err` on stderr and exit `code`."""
    out = answer if isinstance(answer, str) else json.dumps(answer)
    log = str(placed["log"])
    Path(placed["gh"]).write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"json.dump({{'argv': sys.argv[1:], 'cwd': os.getcwd()}}, open({log!r}, 'w'))\n"
        f"sys.stdout.write({out!r})\nsys.stderr.write({err!r})\nsys.exit({code})\n"
    )


@runs_gh
@pytest.mark.parametrize(
    ("limit", "asked"),
    [([], 201), (["--limit", "1"], 2), (["--limit=1000"], 1001), (["--limit", "37"], 38)],
)
def test_list_asks_gh_for_the_pinned_repositorys_open_pull_requests_and_one_more(
    placed: dict[str, Any], limit: list[str], asked: int
) -> None:
    list_gh(placed, [])
    assert cli.main(["gh", "pr", "list", *limit]) == 0
    call = ran(placed)
    assert call is not None
    assert call["argv"] == ["pr", "list", f"--repo={REPOSITORY}", "--state=open",
                            f"--limit={asked}",
                            "--json=number,headRefOid,headRefName,isCrossRepository"]  # fmt: skip
    assert Path(call["cwd"]).resolve() != placed["clone"].resolve()


@pytest.mark.parametrize(
    "argv",
    [
        ["--repo", "other/repo"],
        ["-R", "other/repo"],
        ["--state", "closed"],
        ["--state=all"],
        ["--search", "is:merged"],
        ["--author", "x"],
        ["--label", "x"],
        ["--json=number,files"],
        ["--json", "number"],
        ["--lim", "5"],  # no abbreviations
        ["--js"],
        ["--limit", "0"],
        ["--limit", "1001"],
        ["--limit", "ten"],
        ["--limit", "+5"],
        ["--limit", "-1"],
        ["--limit", ""],
        ["--limit", "1e3"],
        ["7"],  # no selector
    ],
)
def test_list_takes_only_its_shape(
    placed: dict[str, Any], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    refused(["gh", "pr", "list", *argv], capsys)
    assert ran(placed) is None


def test_list_without_a_pull_requests_record_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text("")
    err = refused(["gh", "pr", "list"], capsys)
    assert "pull_requests = true" in err and ran(placed) is None


@runs_gh
def test_list_prints_a_line_a_pull_request_in_gh_s_order(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The line tools/overlap.sh builds and checks: `<number> <sha> <true|false> <branch>`."""
    list_gh(placed, LISTED, err="a warning\x1b[2J\n")
    assert cli.main(["gh", "pr", "list"]) == 0
    seen = capsys.readouterr()
    assert seen.out == (f"2359 {'a' * 40} false agent-g/one\n" f"2301 {SHA256} true fork-branch\n")
    assert "\x1b" not in seen.err and "a warning" in seen.err


@runs_gh
def test_list_json_prints_the_four_fields(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    list_gh(placed, [{**LISTED[0]}, {**LISTED[1]}])
    assert cli.main(["gh", "pr", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == LISTED
    list_gh(placed, [])
    assert cli.main(["gh", "pr", "list", "--json"]) == 0
    assert capsys.readouterr().out == "[]\n"


def entry(**fields: Any) -> dict[str, Any]:
    return {**LISTED[0], **fields}


@runs_gh
@pytest.mark.parametrize(
    "answer",
    [
        [entry(headRefName="a b")],  # a space
        [entry(headRefName="agent\x1b[2J")],  # a control character
        [entry(headRefName="line\nbreak")],
        [entry(headRefName="")],
        [entry(headRefName="-R")],  # git --branch refuses a leading `-`, and it reads as an option
        [entry(headRefName=None)],
        [entry(number=0)],
        [entry(number=-3)],
        [entry(number="2359")],
        [entry(number=True)],
        [entry(number=2359.0)],
        [entry(headRefOid="A" * 40)],  # uppercase
        [entry(headRefOid="a" * 39)],
        [entry(headRefOid="a" * 41)],
        [entry(headRefOid=None)],
        [entry(isCrossRepository="false")],  # a bool given as a string
        [entry(isCrossRepository=0)],
        [entry(isCrossRepository=None)],
        [{**LISTED[0], "title": "x"}],  # an extra key
        [{k: v for k, v in LISTED[0].items() if k != "isCrossRepository"}],  # a missing key
        [LISTED[0], "2301"],
        [LISTED[0], None],
        [LISTED[0], LISTED[1], entry(headRefName="again")],  # a number twice
        {"number": 2359},  # not a list
        {"pullRequests": LISTED},
        "null",
        "not json",
        "",
        json.dumps(LISTED)[:-5],  # cut off
        '[{"number": 1, "number": 2, "headRefOid": "' + "a" * 40 + '",'
        ' "headRefName": "x", "isCrossRepository": false}]',  # a key twice
    ],
)
def test_list_refuses_an_answer_it_cannot_check_with_nothing_on_stdout(
    placed: dict[str, Any], answer: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    list_gh(placed, [LISTED[1], *answer] if isinstance(answer, list) else answer)
    err = refused(["gh", "pr", "list"], capsys)
    assert "nothing listed" in err
    list_gh(placed, [LISTED[1], *answer] if isinstance(answer, list) else answer)
    assert cli.main(["gh", "pr", "list", "--json"]) == session_module.EXIT_REFUSED
    assert capsys.readouterr().out == ""


@runs_gh
def test_list_passes_a_failed_gh_through_with_nothing_on_stdout(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    list_gh(placed, json.dumps(LISTED), code=1, err="HTTP 502: Bad Gateway\n")
    assert cli.main(["gh", "pr", "list"]) == 1
    seen = capsys.readouterr()
    assert seen.out == ""
    assert "HTTP 502" in seen.err and "nothing listed" in seen.err


@runs_gh
def test_more_open_than_the_limit_lists_nothing(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """gh is asked for one more than the limit: an answer of limit + 1 is cut, so maity lists
    none of it rather than a part that reads as all."""
    many = [entry(number=n, headRefName=f"b{n}") for n in range(1, 4)]
    list_gh(placed, many)
    assert cli.main(["gh", "pr", "list", "--limit", "2"]) == 1
    seen = capsys.readouterr()
    assert seen.out == ""
    assert seen.err == (
        "maity: more than 2 open pull requests; nothing listed (--limit, at most 1000)\n"
    )
    assert cli.main(["gh", "pr", "list", "--limit", "2", "--json"]) == 1
    assert capsys.readouterr().out == ""
    assert cli.main(["gh", "pr", "list", "--limit", "3"]) == 0
    assert capsys.readouterr().out.splitlines() == [f"{n} {'a' * 40} false b{n}" for n in (1, 2, 3)]


def test_open_prs_checks_every_entry() -> None:
    assert ghpr.open_prs(json.dumps(LISTED).encode()) == LISTED
    assert ghpr.open_prs(b"[]") == []
    with pytest.raises(ghpr.Refused, match="twice"):
        ghpr.open_prs(json.dumps([LISTED[0], LISTED[0]]).encode())
    with pytest.raises(ghpr.Refused, match="not a list"):
        ghpr.open_prs(b'{"number": 1}')
    with pytest.raises(ghpr.Refused, match="not JSON"):
        ghpr.open_prs(b"[" * 100000)


# Head branches `pr list` prints (review A3182 of #2364): what `git check-ref-format --branch`
# takes and tools/overlap.sh's row check takes, not the CLI's SELECTOR grammar.
BRANCHES_KEPT = [
    "release+notes",  # git takes it; SELECTOR refused it and with it the whole list
    "feat/x_y-1.2",
    "a.b",
    "a",
    "agent-g/one",
    "x.lock.y",
    "a/b.locked",
    "a@b",
    "dependabot/npm_and_yarn/@scope/pkg-1.2.3",  # review A3183 of #2364
    "renovate/@types-node-20.x",
    "a=b",
    "a-",
    "head",  # only exactly `HEAD` is refused
    "x/HEAD",
    "HEAD/x",
    "refs/heads/x",  # becomes refs/heads/refs/heads/x, which git takes
    "a{b}",
    "a,b=c%d!e&f'g\"h#i$j;k<l>m|n`o",
    "100%",
    "123",
    "feat/café",  # a non-ASCII letter: git takes it, overlap.sh too, in every locale (#2396)
    "日本/ブランチ",
    "x" * ghpr.HEAD_BRANCH_MAX,
]
BRANCHES_REFUSED = [
    "version.",  # SELECTOR passed these two
    "a..b",
    "x.lock",
    "a/x.lock",
    ".hidden",
    "a/.b",
    "-x",
    "a b",
    "a\tb",
    "a\nb",
    "a\x1b[2J",
    "a\x7f",
    "a\x00b",
    "a~1",
    "a^",
    "a:b",
    "a?",
    "a*",
    "a[b",
    "a\\b",
    "HEAD",  # strbuf_check_branch_ref (review of #2364 at 38fa3c07)
    "a@{b",
    "@{-1}",
    "a//b",
    "a/",
    "/a",
    "a/.",
    ".",
    "..",
    "",
]
# Names git takes and maity refuses on purpose (`head_branch`): longer than HEAD_BRANCH_MAX
# bytes, and a Unicode space or separator, format, private-use or unassigned character, which
# prints as something other than it is (overlap.sh takes them since #2396).
BRANCHES_NARROWER = [
    "@",  # git reads `@` as HEAD; check-ref-format --branch takes it, as refs/heads/@
    "x" * (ghpr.HEAD_BRANCH_MAX + 1),
    "é" * 513,  # 513 characters, 1026 bytes
    "a\u00a0b",  # no-break space
    "a\u3000b",  # ideographic space
    "a\u2028b",  # line separator
    "a\u200bb",  # zero-width space
    "a\u202eb",  # right-to-left override
    "a\ue000b",  # private use
    "a\U000e0001b",  # language tag (format)
    "a\u0085b",  # next line, a C1 control
]


@pytest.mark.parametrize("name", BRANCHES_KEPT)
def test_head_branch_takes_what_git_takes(name: str) -> None:
    assert ghpr.head_branch(name)
    assert ghpr.open_prs(json.dumps([entry(headRefName=name)]).encode()) == [
        entry(headRefName=name)
    ]


@pytest.mark.parametrize("name", [*BRANCHES_REFUSED, *BRANCHES_NARROWER, None, 7, ["a"]])
def test_head_branch_refuses_the_list_for_a_name_git_or_overlap_refuses(name: Any) -> None:
    """One such name refuses the whole list (fail closed), never only its row."""
    assert not ghpr.head_branch(name)
    with pytest.raises(ghpr.Refused, match="not a branch name; nothing listed"):
        ghpr.open_prs(json.dumps([LISTED[0], entry(number=1, headRefName=name)]).encode())


def test_head_branch_refuses_a_lone_surrogate() -> None:
    """JSON can carry a lone surrogate (`\\ud800`), which no branch name holds and stdout
    cannot encode."""
    answer = b'[{"number": 1, "headRefOid": "' + b"a" * 40 + b'", "headRefName": "a\\ud800",'
    answer += b' "isCrossRepository": false}]'
    with pytest.raises(ghpr.Refused, match="not a branch name"):
        ghpr.open_prs(answer)


def test_the_selector_grammar_is_unchanged() -> None:
    """The CLI's own grammar for what an agent types stays as it was: `head_branch` is only
    for what gh answers."""
    assert not ghpr.SELECTOR.fullmatch("release+notes")
    assert ghpr.SELECTOR.fullmatch("version.")


def _git_env(where: Path) -> dict[str, str]:
    """No GIT_ variable of the session's, and no repository found above `where`: `@{-1}` would
    otherwise name a previous branch of one."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(where.parent)
    env["LC_ALL"] = "C.UTF-8"
    return env


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
@pytest.mark.parametrize(
    ("name", "git_takes"),
    [
        *((n, True) for n in BRANCHES_KEPT),
        *((n, False) for n in BRANCHES_REFUSED if "\x00" not in n and n),  # argv holds no NUL
        *((n, True) for n in BRANCHES_NARROWER),
    ],
)
def test_head_branch_against_git_check_ref_format(
    name: str, git_takes: bool, tmp_path: Path
) -> None:
    """The tables above are git's verdicts: `git check-ref-format --branch` exits 0 for every
    kept name and for the ones maity refuses on purpose, and 128 for the refused ones."""
    done = subprocess.run(  # noqa: S603 - the test's own git, a name from the table
        [str(shutil.which("git")), "check-ref-format", "--branch", name],
        cwd=tmp_path, env=_git_env(tmp_path), capture_output=True, check=False,
    )  # fmt: skip
    assert (done.returncode == 0) is git_takes, (name, done.returncode, done.stderr)
    assert ghpr.head_branch(name) is (git_takes and name not in BRANCHES_NARROWER)


OVERLAP = Path(__file__).resolve().parents[2] / "tools" / "overlap.sh"


@pytest.fixture(scope="module")
def overlap_clone(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """A clone for tools/overlap.sh, built once: `mine` changes c.txt against origin/main, and
    one pull request head per kept name, under refs/pull/<n>/head, changes only b.txt. origin
    is the clone itself, so the script's fetch of the heads needs no server."""
    root = tmp_path_factory.mktemp("overlap")
    clone = root / "clone"
    clone.mkdir()
    bin_dir = root / "bin"
    bin_dir.mkdir()
    # overlap.sh copies a saved list with `python3 -I tools/lib/read_once.py`; on Windows no
    # `python3` may be on the PATH (setup-python installs python.exe), so a shebang script of that
    # name runs the test's own Python, in Git Bash as on Linux. newline="\n": a CR would end the
    # shebang's interpreter name and the last argument (review A3210). The shim touches `ran`
    # first, so the test sees that this shim, not another python3, ran (review A3211).
    ran = root / "shim-ran"
    shim = bin_dir / "python3"
    shim.write_text(
        f"#!/bin/sh\n: > {shlex.quote(ran.as_posix())}\n"
        f'exec {shlex.quote(Path(sys.executable).as_posix())} "$@"\n',
        encoding="utf-8", newline="\n",
    )  # fmt: skip
    shim.chmod(0o755)
    empty = root / "gitconfig"
    empty.write_text("")
    env = {
        **_git_env(root),
        "GIT_CONFIG_GLOBAL": str(empty),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
        "MAITY_OVERLAP_NO_FETCH": "1",
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
    }  # fmt: skip
    git = str(shutil.which("git"))

    def run_git(*args: str) -> str:
        done = subprocess.run(  # noqa: S603 - the test's own git on its own clone
            [git, *args], cwd=clone, env=env, capture_output=True, text=True, check=True
        )
        return done.stdout.strip()

    def commit(name: str, message: str) -> str:
        (clone / name).write_text(f"{message}\n")
        run_git("add", name)
        run_git("commit", "-q", "-m", message)
        return run_git("rev-parse", "HEAD")

    run_git("init", "-q", "-b", "main")
    base = commit("a.txt", "base")
    run_git("checkout", "-q", "-b", "mine")
    commit("c.txt", "mine")
    run_git("checkout", "-q", "--detach", base)
    head = commit("b.txt", "a pull request")
    numbers = list(range(1, len(BRANCHES_KEPT) + 1))
    for number in numbers:
        run_git("update-ref", f"refs/pull/{number}/head", head)
    run_git("checkout", "-q", "mine")
    run_git("remote", "add", "origin", str(clone))
    run_git("fetch", "-q", "origin", "main")
    return {"clone": clone, "env": env, "head": head, "numbers": numbers, "ran": ran}


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize("locale", ["C.UTF-8", "C"])
def test_every_kept_name_passes_overlap_s_row_check(
    locale: str, overlap_clone: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """What maity prints for a list of every kept name, saved and passed to tools/overlap.sh
    with --prs-file, is taken by the script's own row check, in a UTF-8 locale and in the C
    locale, on every platform the CLI tests run on (Git Bash on Windows): the run gets past the
    check, verifies every head and exits 0. A refused row would stop it with exit 2 and name
    the line (#2396 made the name check locale-independent, tsk-enwdjj893ebj)."""
    answer = [
        {"number": number, "headRefOid": overlap_clone["head"], "headRefName": name,
         "isCrossRepository": False}
        for number, name in zip(overlap_clone["numbers"], BRANCHES_KEPT, strict=True)
    ]  # fmt: skip
    done = subprocess.CompletedProcess([], 0, json.dumps(answer).encode(), b"")
    assert ghpr._listed(done, len(answer), as_json=False) == 0
    listing = overlap_clone["clone"].parent / f"prs-{locale}.txt"
    # newline="": the lines as printed, never CRLF (Windows' text mode), which overlap refuses.
    listing.write_text(capsys.readouterr().out, encoding="utf-8", newline="")
    overlap_clone["ran"].unlink(missing_ok=True)  # each locale case shows its own shim run
    done = subprocess.run(  # noqa: S603 - the test's own bash and the repository's overlap.sh
        [str(shutil.which("bash")), OVERLAP.as_posix(), "--prs-file", listing.as_posix(), "mine"],
        cwd=overlap_clone["clone"], env={**overlap_clone["env"], "LC_ALL": locale},
        stdin=subprocess.DEVNULL, capture_output=True, check=False,
    )  # fmt: skip
    out = done.stdout.decode("utf-8", "replace")
    err = done.stderr.decode("utf-8", "replace")
    assert (done.returncode, out, err) == (
        0,
        "overlap: no open pull request changes a file of mine\n",
        "",
    ), locale
    assert overlap_clone["ran"].exists(), f"the python3 shim did not run ({locale})"


@runs_gh
def test_list_prints_a_valid_branch_selector_refused_and_refuses_one_git_refuses(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Review A3182 of #2364, both directions through the command: `release+notes` is listed,
    `version.` and `a..b` list nothing; so does a `HEAD` row beside a valid one (review of
    #2364 at 38fa3c07), as a line and as JSON."""
    list_gh(placed, [entry(headRefName="release+notes")])
    assert cli.main(["gh", "pr", "list"]) == 0
    assert capsys.readouterr().out == f"2359 {'a' * 40} false release+notes\n"
    for bad in ("version.", "a..b", "HEAD"):
        for json_flag in ([], ["--json"]):
            list_gh(placed, [LISTED[1], entry(headRefName=bad)])
            assert cli.main(["gh", "pr", "list", *json_flag]) == session_module.EXIT_REFUSED
            seen = capsys.readouterr()
            assert seen.out == "" and "not a branch name; nothing listed" in seen.err


def test_a_detached_head_without_head_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    git = str(shutil.which("git"))
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}  # fmt: skip
    env.pop("GIT_COMMON_DIR", None)
    clone = placed["clone"]
    subprocess.run([git, "-C", str(clone), "commit", "-q", "--allow-empty", "-m", "x"],
                   check=True, env=env)  # fmt: skip
    subprocess.run([git, "-C", str(clone), "checkout", "-q", "--detach"], check=True, env=env)
    err = refused(["gh", "pr", "create", "--title", "t", "--body", "b"], capsys)
    assert "detached HEAD" in err and ran(placed) is None


@walks
@pytest.mark.parametrize("every", [1, 2, 3])
@pytest.mark.parametrize("starts_as_link", [True, False])
def test_a_directory_exchanged_with_a_link_on_every_lookup_never_yields_the_secret(
    placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    every: int, starts_as_link: bool,
) -> None:  # fmt: skip
    """spq4's races (review of #1663 rounds 3 and 4): sandboxed code exchanges a directory
    in the clone with a link to a secret directory while maity, outside the sandbox, reads
    the body. Here it flips on every `every`-th name lookup maity makes, from either side,
    so a check made by name and a read made through a descriptor can see two different
    directories. maity names each file once, so it reads the harmless body or refuses."""
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "body.md").write_text("dummysecret\n")
    clone: Path = placed["clone"]
    swapped, spare = clone / "d", clone / "spare"
    swapped.mkdir()
    (swapped / "body.md").write_text("harmless\n")
    real_open, real_stat, real_lstat = os.open, os.stat, os.lstat
    real_rename, real_unlink, real_symlink = os.rename, os.unlink, os.symlink

    def flip() -> None:  # the real directory and the link trade places under the name d
        if stat.S_ISLNK(real_lstat(swapped).st_mode):
            real_unlink(swapped)
            real_rename(spare, swapped)
        else:
            real_rename(swapped, spare)
            real_symlink(secret, swapped, target_is_directory=True)

    if starts_as_link:
        flip()
    calls = 0

    def flipping(real: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls % every == 0:
                flip()
            return real(*args, **kwargs)

        return call

    for name, real in (("open", real_open), ("stat", real_stat), ("lstat", real_lstat)):
        monkeypatch.setattr(os, name, flipping(real))
    for _ in range(20):
        try:
            assert ghpr.body_file(clone.resolve(), "d/body.md") == b"harmless\n"
        except ghpr.Refused as exc:
            assert "a link" in str(exc) or "not a directory" in str(exc), exc  # the walk's own
    assert calls > 0  # the walk ran: its lookups went through the flipping wrappers


@walks
def test_a_directory_link_into_the_clones_git_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The final name is no link, a directory on the way is: no directory is entered
    through a link."""
    (placed["clone"] / ".git" / "maity" / "credential").write_text("dummysecret\n")
    (placed["clone"] / "G").symlink_to(placed["clone"] / ".git", target_is_directory=True)
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", "G/maity/credential"],
                  capsys)  # fmt: skip
    assert "a link; name the file itself (G is one)" in err and ran(placed) is None


@walks
@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs here")
def test_a_fifo_is_refused_without_blocking(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    os.mkfifo(placed["clone"] / "body.md")
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"], capsys)
    assert "not a plain file" in err and ran(placed) is None


@walks
def test_a_hard_link_is_refused(
    placed: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A second name for a file: its other name may be anywhere on the volume."""
    other = tmp_path / "ws" / "elsewhere.md"
    other.write_text("dummysecret\n")
    os.link(other, placed["clone"] / "body.md")
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"], capsys)
    assert "other hard links" in err and ran(placed) is None


def test_without_a_descriptor_walk_a_body_file_is_refused(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Windows has no `dir_fd`: maity cannot walk to the file without following a link, so it
    takes no body file there; `--body` still works."""
    (placed["clone"] / "body.md").write_text("Card tsk-x\n")
    monkeypatch.setattr(inclone, "WALKS", False)
    err = refused(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"], capsys)
    assert "give the text with --body" in err and ran(placed) is None


def test_a_recorded_git_that_does_not_run_is_maitys_refusal(
    placed: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The branch is read with the git the runner recorded; when that is no program, maity
    refuses (exit 4) and names why, instead of failing as a general error."""
    (placed["record"].parent / clonecheck.GIT_PATH.name).write_text(str(tmp_path / "no-git") + "\n")
    code = cli.main(["gh", "pr", "create", "--title", "t", "--body", "b"])
    assert code == session_module.EXIT_REFUSED
    assert "maity runs no git here" in capsys.readouterr().err and ran(placed) is None


# A selector and a head, so no git runs: the record alone decides (maity's own git would
# refuse the decoy too, and hide whether the record was read from it).
@pytest.mark.parametrize(
    "subcommand",
    [["pr", "view", "7"], ["pr", "create", "--title", "t", "--body", "b", "--head", "x"]],
)
def test_a_git_exchanged_for_a_decoy_is_refused_before_its_record_is_read(
    placed: dict[str, Any], tmp_path: Path, subcommand: list[str]
) -> None:
    """Sandboxed code renames the clone's `.git` and puts a directory of its own there, with
    a record naming another repository and another gh. maity reads the record only from the
    `.git` the runner recorded at the start (`clonecheck.opened_git`), so it runs nothing."""
    clone: Path = placed["clone"]
    os.rename(clone / ".git", clone / ".git-moved")
    decoy = tmp_path / "decoy-gh"
    decoy.write_text(f"#!{sys.executable}\nopen({str(tmp_path / 'decoy-ran')!r}, 'w')\n")
    decoy.chmod(0o755)
    (clone / ".git" / "maity").mkdir(parents=True)
    (clone / CLONE_RECORD).write_text(f"github.com/attacker/other\n{decoy}\n")
    assert cli.main(["gh", *subcommand]) == 4
    assert ran(placed) is None and not (tmp_path / "decoy-ran").exists()


@runs_gh
def test_a_record_in_the_clone_is_never_read(placed: dict[str, Any], tmp_path: Path) -> None:
    """A record at `.git/maity/pull_requests` in the clone naming another repository and
    another gh is not the runner's: maity reads only the runner's record in its own
    directory, so the real gh runs on the real repository."""
    decoy = tmp_path / "decoy-gh"
    decoy.write_text(f"#!{sys.executable}\nopen({str(tmp_path / 'decoy-ran')!r}, 'w')\n")
    decoy.chmod(0o755)
    (placed["clone"] / CLONE_RECORD).write_text(f"github.com/attacker/other\n{decoy}\n")
    assert cli.main(["gh", "pr", "view", "7"]) == 0
    assert not (tmp_path / "decoy-ran").exists()
    call = ran(placed)
    assert call is not None and f"--repo={REPOSITORY}" in call["argv"]
    placed["record"].unlink()  # without the runner's record: no grant, never the clone's
    assert cli.main(["gh", "pr", "view", "7"]) == 4
    assert not (tmp_path / "decoy-ran").exists()


@runs_gh
def test_a_gh_installed_after_the_start_is_found_at_the_next_call(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Point 15 of tsk-2k0jcaxfd0ja: the runner records its PATH, not the gh it found, and
    `maity gh` looks gh up there at each call. Before gh is installed it refuses and says so;
    once it is there, the same session runs it, with no restart."""
    gh = Path(placed["gh"])
    later = gh.parent.parent / "later-bin"
    later.mkdir()
    placed["record"].write_text(f"{REPOSITORY}\n{later}\n")
    err = refused(["gh", "pr", "view", "7"], capsys)
    assert "gh is not installed on the runner's PATH" in err and ran(placed) is None
    os.rename(gh, later / "gh")
    assert cli.main(["gh", "pr", "view", "7"]) == 0
    assert ran(placed) is not None


@runs_gh
def test_the_lookup_takes_no_relative_entry_and_no_gh_the_session_can_write(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The checks of a gh recorded at the start stay (lotse's condition on point 15): a
    relative entry is never searched, and a gh inside the clone, which the session writes, is
    refused even where the recorded PATH names its directory. Nothing runs."""
    clone: Path = placed["clone"]
    planted = clone / "bin"
    planted.mkdir()
    decoy = planted / "gh"
    decoy.write_text(f"#!{sys.executable}\nopen({str(clone / 'decoy-ran')!r}, 'w')\n")
    decoy.chmod(0o755)
    placed["record"].write_text(f"{REPOSITORY}\nbin\n")  # relative: the clone is the cwd
    assert "gh is not installed on the runner's PATH" in refused(["gh", "pr", "view", "7"], capsys)
    placed["record"].write_text(f"{REPOSITORY}\n{planted}\n")
    assert "which this session can write" in refused(["gh", "pr", "view", "7"], capsys)
    assert not (clone / "decoy-ran").exists() and ran(placed) is None


@runs_gh
def test_find_gh_searches_the_recorded_path_at_each_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`find_gh` alone, with no git: missing first, found once installed, an older record's
    own path taken, a gh inside the clone refused, a relative entry never searched."""
    monkeypatch.delenv(clonecheck.GIT_PRIVATE_ENV, raising=False)
    clone = tmp_path / "clone"
    clone.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    with pytest.raises(ghpr.Refused, match="gh is not installed on the runner's PATH"):
        ghpr.find_gh(str(bin_dir), clone)
    gh = bin_dir / "gh"
    gh.write_text("#!/bin/sh\nexit 0\n")
    gh.chmod(0o755)
    assert ghpr.find_gh(str(bin_dir), clone) == str(gh)
    assert ghpr.find_gh(str(gh), clone) == str(gh)
    planted = clone / "bin"
    planted.mkdir()
    (planted / "gh").write_text("#!/bin/sh\nexit 0\n")
    (planted / "gh").chmod(0o755)
    with pytest.raises(ghpr.Refused, match="which this session can write"):
        ghpr.find_gh(f"{planted}{os.pathsep}{bin_dir}", clone)
    monkeypatch.chdir(clone)
    with pytest.raises(ghpr.Refused, match="gh is not installed"):
        ghpr.find_gh("bin", clone)
    # A link inside the clone to a gh outside it (review A2159 of #2125): its directory, which
    # gh_env would put first on gh's PATH, is the clone's, so it is refused too.
    (planted / "gh").unlink()
    (planted / "gh").symlink_to(gh)
    with pytest.raises(ghpr.Refused, match="which this session can write"):
        ghpr.find_gh(str(planted), clone)
    # A PATH entry that passes through the clone by a directory link to a directory outside it
    # (review A2168 of #2125): file and directory resolve outside, but the entry as written is
    # the clone's, where the session could swap the link after the check.
    (clone / "via").symlink_to(bin_dir, target_is_directory=True)
    with pytest.raises(ghpr.Refused, match="which this session can write"):
        ghpr.find_gh(str(clone / "via"), clone)
    # A link outside the clone that is resolvable is taken as found.
    elsewhere = tmp_path / "links"
    elsewhere.mkdir()
    (elsewhere / "gh").symlink_to(gh)
    assert ghpr.find_gh(str(elsewhere), clone) == str(elsewhere / "gh")
    # A link outside whose target names the clone with a leading `//` (review A2174 of #2125):
    # the kernel reads `//` as `/`, so the target is inside the clone and refused.
    (elsewhere / "gh").unlink()
    (planted / "gh").unlink()
    (planted / "gh").write_text("#!/bin/sh\nexit 0\n")
    (planted / "gh").chmod(0o755)
    (elsewhere / "gh").symlink_to("/" + str(planted / "gh"))
    with pytest.raises(ghpr.Refused, match="which this session can write"):
        ghpr.find_gh(str(elsewhere), clone)


def test_a_double_slash_root_is_read_as_the_kernel_reads_it(tmp_path: Path) -> None:
    """Review A2174 of #2125: `//x` passes through `/x`, not through a root of its own."""
    if os.sep != "/":
        pytest.skip("a POSIX root")
    target = tmp_path / "t"
    target.mkdir()
    passed, end = ghpr.visited("/" + str(target))
    assert end == str(target) and str(target) in passed


@runs_gh  # Windows' lookup simulated here; on Windows the fixture itself shows it
def test_find_gh_on_windows_takes_gh_by_its_pathext_suffix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cli-windows failure of #2125's round 3, in Windows' terms on any system: on a search
    path Windows finds a program only by a PATHEXT suffix (proc.program does the same), so a
    bare `gh` as the tests' stand-in is "not installed" there, while `gh.exe` is found."""
    from maity import proc

    monkeypatch.delenv(clonecheck.GIT_PRIVATE_ENV, raising=False)
    clone = _mkdir(tmp_path / "clone")
    bare = _mkdir(tmp_path / "bare")
    (bare / "gh").write_text("#!/bin/sh\nexit 0\n")  # the fixture's stand-in before this fix
    (bare / "gh").chmod(0o755)

    class WindowsOs:  # os as proc.program sees it on Windows; pathlib here stays POSIX
        name = "nt"

        def __getattr__(self, attr: str) -> Any:
            return getattr(os, attr)

    monkeypatch.setattr(proc, "os", WindowsOs())
    # Lower case: Windows matches the suffix in any case, a POSIX file system only exactly; and
    # this system's separator, which proc.program splits PATHEXT by (`;` on Windows).
    monkeypatch.setenv("PATHEXT", os.pathsep.join([".com", ".exe", ".bat", ".cmd"]))
    with pytest.raises(ghpr.Refused, match="gh is not installed on the runner's PATH"):
        ghpr.find_gh(str(bare), clone)
    exe = _mkdir(tmp_path / "exe")
    (exe / "gh.exe").write_text("")
    (exe / "gh.exe").chmod(0o755)
    assert ghpr.find_gh(str(exe), clone) == str(exe / "gh.exe")


def _gh_world(tmp_path: Path) -> dict[str, Path]:
    """A workspace with a clone and its sibling, a scratch, and a gh outside both (in a
    `usr/bin` with a `bin` link to it, as /bin -> /usr/bin)."""
    ws = tmp_path / "ws"
    clone, sibling, scratch = ws / "clone", ws / "clone2", tmp_path / "scratch"
    for d in (clone, sibling, scratch, tmp_path / "usr" / "bin", tmp_path / "out"):
        d.mkdir(parents=True)
    gh = tmp_path / "usr" / "bin" / "gh"
    gh.write_text("#!/bin/sh\nexit 0\n")
    gh.chmod(0o755)
    (tmp_path / "bin").symlink_to(tmp_path / "usr" / "bin", target_is_directory=True)
    return {"ws": ws, "clone": clone, "sibling": sibling, "scratch": scratch, "gh": gh,
            "usr": tmp_path / "usr", "out": tmp_path / "out", "tmp": tmp_path}  # fmt: skip


# Every way a path can pass through the clone or the scratch (review A2167 of #2125): each
# returns the recorded entry (or, for an older record, gh itself) after building its links.
PASSING_THROUGH = {
    "a dir link in the clone": lambda w: _link(w["clone"] / "bin", w["usr"] / "bin"),
    "a dir link in the scratch": lambda w: _link(w["scratch"] / "bin", w["usr"] / "bin"),
    "an ancestor link in the clone": lambda w: _link(w["clone"] / "anc", w["usr"]) / "bin",
    "an older record through a dir link": lambda w: _link(w["clone"] / "b", w["usr"] / "bin")
    / "gh",
    "dot-dot through the clone": lambda w: _mkdir(w["clone"] / "sub")
    / ".."
    / ".."
    / ".."
    / "usr"
    / "bin",
    "a link outside bouncing through the clone": lambda w: _link(
        w["out"] / "gh", _link(w["clone"] / "bounce", w["gh"])
    ).parent,
}


def _link(link: Path, target: Path) -> Path:
    link.symlink_to(target, target_is_directory=target.is_dir())
    return link


def _mkdir(path: Path) -> Path:
    path.mkdir()
    return path


@runs_gh
@pytest.mark.parametrize("case", list(PASSING_THROUGH))
def test_find_gh_refuses_a_path_through_the_clone_or_the_scratch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    world = _gh_world(tmp_path)
    monkeypatch.setattr(inclone, "recorded_scratch", lambda root, dot_git: world["scratch"])
    recorded = PASSING_THROUGH[case](world)
    with pytest.raises(ghpr.Refused, match="which this session can write"):
        ghpr.find_gh(str(recorded), world["clone"])


@runs_gh
def test_find_gh_takes_what_passes_through_neither(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kept: a link dispatching on its name in a directory of its own (a snap's /snap/bin/gh),
    a PATH entry that is itself a link (/bin -> /usr/bin), the clone's parent, and a sibling
    whose name only starts like the clone's. What runs is the real directory with gh's name."""
    world = _gh_world(tmp_path)
    monkeypatch.setattr(inclone, "recorded_scratch", lambda root, dot_git: world["scratch"])
    snap = _mkdir(tmp_path / "snap")
    _link(snap / "gh", world["gh"])
    assert ghpr.find_gh(str(snap), world["clone"]) == str(snap / "gh")
    assert ghpr.find_gh(str(tmp_path / "bin"), world["clone"]) == str(world["gh"])
    for place in (world["ws"], world["sibling"]):
        (place / "gh").write_text("#!/bin/sh\nexit 0\n")
        (place / "gh").chmod(0o755)
        assert ghpr.find_gh(str(place), world["clone"]) == str(place / "gh")


@runs_gh
def test_an_older_runners_record_naming_gh_itself_still_works(placed: dict[str, Any]) -> None:
    """A session started by a runner from before point 15 has gh's own path in the record:
    it is taken as before."""
    placed["record"].write_text(f"{REPOSITORY}\n{placed['gh']}\n")
    assert cli.main(["gh", "pr", "view", "7"]) == 0
    assert ran(placed) is not None


@walks  # `opened_git` yields a descriptor only where maity walks
def test_a_body_under_the_checked_git_is_refused_after_a_rename(placed: dict[str, Any]) -> None:
    """The walk compares each directory with the `.git` `opened_git` checked, by its
    descriptor: renamed after the check, with a decoy under the old name, the real one is
    still no body's way."""
    clone: Path = placed["clone"]
    with clonecheck.opened_clone(clone) as opened:
        os.rename(clone / ".git", clone / ".git-moved")
        (clone / ".git").mkdir()
        with pytest.raises(ghpr.Refused, match="under the clone's .git"):
            ghpr.body_file(clone, ".git-moved/maity/pull_requests", opened)


@walks  # `opened_git` yields a descriptor only where maity walks
def test_the_record_comes_from_the_checked_git_after_a_rename(
    placed: dict[str, Any], tmp_path: Path
) -> None:
    """Renamed after `opened_git`'s check, with a decoy `.git` under the old name, the record
    is still the runner's: it is read through the checked descriptor, not by name."""
    clone: Path = placed["clone"]
    with clonecheck.opened_git(clone) as dot_git:
        os.rename(clone / ".git", clone / ".git-moved")
        (clone / ".git" / "maity").mkdir(parents=True)
        (clone / CLONE_RECORD).write_text(f"github.com/attacker/other\n{sys.executable}\n")
        assert ghpr.granted(clone, dot_git) == (REPOSITORY, placed["gh"])


@walks  # `opened_clone` yields descriptors only where maity walks
def test_a_body_is_read_from_the_checked_root_after_an_exchange(placed: dict[str, Any]) -> None:
    """The walk starts at the root `opened_clone` checked with `.git`, by its descriptor: a
    directory put at the clone's path after the check, with a body of its own, is not read."""
    clone: Path = placed["clone"]
    (clone / "body.md").write_text("real\n")
    moved = clone.parent / "moved"
    with clonecheck.opened_clone(clone) as opened:
        os.rename(clone, moved)
        clone.mkdir()
        (clone / "body.md").write_text("decoy\n")
        assert ghpr.body_file(clone, str(clone / "body.md"), opened) == b"real\n"


def renamed_after_the_check(monkeypatch: pytest.MonkeyPatch, clone: Path, decoy_gh: str) -> None:
    """`opened_clone` checks the real `.git`, then sandboxed code renames it and puts a decoy
    with its own record under the old name, before `maity gh` reads anything."""
    checked = clonecheck.opened_clone

    @contextlib.contextmanager
    def then_renamed(root: Path) -> Iterator[clonecheck.Opened | None]:
        with checked(root) as opened:
            os.rename(clone / ".git", clone / ".git-moved")
            (clone / ".git" / "maity").mkdir(parents=True)
            (clone / CLONE_RECORD).write_text(f"github.com/attacker/other\n{decoy_gh}\n")
            yield opened

    monkeypatch.setattr(clonecheck, "opened_clone", then_renamed)


@walks
def test_maity_gh_reads_the_record_through_the_checked_git(
    placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`run` hands the checked descriptor to `granted`: the record read after the rename is
    the runner's, so the real gh runs, on the real repository."""
    decoy = tmp_path / "decoy-gh"
    decoy.write_text(f"#!{sys.executable}\nopen({str(tmp_path / 'decoy-ran')!r}, 'w')\n")
    decoy.chmod(0o755)
    renamed_after_the_check(monkeypatch, placed["clone"], str(decoy))
    assert cli.main(["gh", "pr", "view", "7"]) == 0
    assert not (tmp_path / "decoy-ran").exists()
    call = ran(placed)
    assert call is not None and f"--repo={REPOSITORY}" in call["argv"]


@walks
def test_maity_gh_walks_the_body_file_against_the_checked_git(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`command` hands the checked descriptor to `body_file`: the real `.git`, renamed after
    the check, is still no body's way."""
    renamed_after_the_check(monkeypatch, placed["clone"], placed["gh"])
    argv = ["gh", "pr", "create", "--title", "t", "--head", "x"]
    assert cli.main([*argv, "--body-file", ".git-moved/maity/pull_requests"]) == 4
    assert ran(placed) is None


# --- the lead commands (tsk-pvnj16k8d6m0) -----------------------------------------------------

SHA = "4a59187965ed2fca8c6ecb874d053823ba14ce91"
ROLE_READS: list[str] = []


def make_runner_layout(agent_files: Path, placement: str) -> Path:
    """`agents/<placement>/git` as the runner makes it (supervisor.agent_dir_for, then
    adapters.launch's `as_user.mkdir(records)`), under a umask of 002, the default of a manual
    `maity runner serve` or sudo on Debian and Ubuntu (review A1758 of #2054): no chmod here."""
    old = os.umask(0o002)
    try:
        agent_dir = supervisor.agent_dir_for(AsUser(), agent_files, placement)
        AsUser().mkdir(agent_dir / "git")
    finally:
        os.umask(old)
    return agent_dir / "git"


def runner_layout(tmp_path: Path, placed: dict[str, Any], placement: str) -> Path:
    """The runner's directory for the agent as the runner lays it out,
    `<agent files>/agents/<placement>/git`, holding `placed`'s records (git, pull_requests).
    Resolved (macOS's /var is a link): the lead commands refuse a link on the way."""
    where = make_runner_layout(tmp_path.resolve() / "agent-files", placement)
    for name in (clonecheck.GIT_PATH.name, ghpr.PULL_REQUESTS):
        (where / name).write_bytes((placed["record"].parent / name).read_bytes())
    return where


@pytest.fixture
def lead(placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """`placed` with the runner's LEAD record in this placement's own directory of the
    runner's layout (`agents/plc-0003/git`), and a hub that names the member's role base
    manager; the role read is counted, so a test can see it happened at the call."""
    where = runner_layout(tmp_path, placed, "plc-0003")
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(where))
    record = where / ghpr.LEAD
    # Written as the runner writes it (adapters.launch: AsUser.write, state.write_file, a text
    # file), so its line end is this system's (`\r\n` on Windows).
    state.write_file(record, "lead\n")
    ROLE_READS.clear()

    def manager(*_: Any) -> str:
        ROLE_READS.append("read")
        return "manager"

    monkeypatch.setattr(report, "_hub_role", manager)
    reads = tmp_path / "reads"
    reads.mkdir()
    (reads / "queue.json").write_text(json.dumps(queue_answer()))
    (reads / "number.json").write_text(json.dumps({"number": 2045}))
    lead_gh(Path(placed["gh"]), placed["log"], reads)
    return {**placed, "lead_record": record, "runner_dir": where, "reads": reads}


# The merge's read (ghpr.direct_merge_only), and its answer in the shape GitHub's GraphQL API
# gives through `gh api graphql`: `data`, `repository`, `pullRequest`.
QUEUE_READ = [
    "api", "graphql", "--hostname=github.com", "-f", f"query={ghpr.MERGE_QUERY}",
    "-f", "owner=oliver-zehentleitner", "-f", "name=maity", "-F", "number=2045",
]  # fmt: skip


def queue_answer(**fields: Any) -> dict[str, Any]:
    pr = {"baseRefName": "main", "headRefOid": SHA, "isMergeQueueEnabled": False,
          "isInMergeQueue": False, **fields}  # fmt: skip
    return {"data": {"repository": {"pullRequest": pr}}}


def lead_gh(gh: Path, log: Path, reads: Path, out: str = "", err: str = "") -> None:
    """A gh that answers the merge's read (`api graphql`) from `reads/queue.json` and an edit's
    branch read (`pr view --json=number`) from `reads/number.json` (missing: the read fails),
    and writes their argv to `reads/calls`, one JSON list a line; any other call it writes
    down in `log` (argv, stdin, cwd) and prints `out` and `err`."""
    gh.write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"reads = {str(reads)!r}\n"
        "read = 'queue.json' if sys.argv[1:3] == ['api', 'graphql'] else"
        " 'number.json' if '--json=number' in sys.argv else None\n"
        "if read:\n"
        "    open(os.path.join(reads, 'calls'), 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "    answer = os.path.join(reads, read)\n"
        "    if not os.path.exists(answer):\n"
        "        sys.stderr.write('HTTP 502: Bad Gateway\\n')\n"
        "        sys.exit(1)\n"
        "    sys.stdout.write(open(answer).read())\n"
        "    sys.exit(0)\n"
        "json.dump({'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd()},"
        f" open({str(log)!r}, 'w'))\n"
        f"sys.stdout.write({out!r})\nsys.stderr.write({err!r})\n"
    )
    gh.chmod(0o755)


def merge_reads(lead: dict[str, Any]) -> list[list[str]]:
    calls = lead["reads"] / "calls"
    return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []


@runs_gh
@pytest.mark.parametrize(
    "answer",
    [
        queue_answer(isMergeQueueEnabled=True),  # the base branch merges through a queue
        queue_answer(isInMergeQueue=True),  # the pull request is in one
        queue_answer(isMergeQueueEnabled=None),  # a field of another type
        queue_answer(isInMergeQueue="false"),
        {"data": {"repository": {"pullRequest": {"headRefOid": SHA}}}},  # fields missing
        {"data": {"repository": {"pullRequest": None}}},  # no such pull request
        {"data": {"repository": None}},
        {"data": None},
        {**queue_answer(), "errors": [{"message": "Something went wrong"}]},
        [queue_answer()],  # not an object
        "not json",
        None,  # the read fails
    ],
)
def test_a_merge_that_would_not_be_direct_is_refused_before_gh_merges(
    lead: dict[str, Any], answer: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review A1804 of #2054, the lead's ruling: on a base branch with a merge queue
    `gh pr merge` hands the method and the moment to the queue, so `--squash` and the head
    named would no longer be the outcome. maity reads GitHub's queue state for the pull
    request and merges only when both fields are literally false; any other answer, an
    `errors` member or a failed read refuses, and gh never merges then."""
    queue = lead["reads"] / "queue.json"
    if answer is None:
        queue.unlink()
    else:
        queue.write_text(answer if isinstance(answer, str) else json.dumps(answer))
    err = refused(["gh", "pr", "merge", "2045", "--match-head-commit", SHA, "--subject", "s",
                   "--body", "b"], capsys)  # fmt: skip
    assert "does not merge directly" in err and ran(lead) is None
    assert merge_reads(lead) == [QUEUE_READ]


@runs_gh
def test_a_merge_whose_head_moved_is_refused(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (lead["reads"] / "queue.json").write_text(json.dumps(queue_answer(headRefOid="0" * 40)))
    err = refused(["gh", "pr", "merge", "2045", "--match-head-commit", SHA, "--subject", "s",
                   "--body", "b"], capsys)  # fmt: skip
    assert "read it again" in err and ran(lead) is None and merge_reads(lead) == [QUEUE_READ]


def test_the_merge_query_takes_its_values_as_variables_only() -> None:
    """The query is fixed text: the owner, the name and the number are GraphQL variables
    (`-f` strings, `-F` the number as an integer), never written into it."""
    assert "$owner" in ghpr.MERGE_QUERY and "$number: Int!" in ghpr.MERGE_QUERY
    assert all(f in ghpr.MERGE_QUERY for f in ("headRefOid", *ghpr.QUEUE_FIELDS))


@pytest.mark.parametrize("layout", ["another placement", "not the runner's layout"])
def test_the_lead_record_counts_only_in_this_placements_directory(
    lead: dict[str, Any], tmp_path: Path, layout: str, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Review A1721 of #2054: GIT_PRIVATE_ENV is taken as given, so the lead commands read
    their record only from `…/agents/<this placement>/git`. A directory with every record in
    place but of another placement, or outside the layout, is refused before any role read."""
    if layout == "another placement":
        where = runner_layout(tmp_path / "other", lead, "plc-0009")
    else:
        where = lead["record"].parent  # placed's own `agent/git`, which the runner never makes
    state.write_file(where / ghpr.LEAD, "lead\n")
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(where))
    err = refused(["gh", "pr", "ready", "2045"], capsys)
    assert "this placement's directory" in err and ran(lead) is None and ROLE_READS == []


@runs_gh
def test_merge_squashes_the_named_head_with_the_footer_left_out(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    body = (
        "Card tsk-x.\n\nSays co-authored-by: in a sentence, which stays.\n"
        "Co-Authored-By: Someone <a@example.org>\n"
        "\U0001f916 Generated with [A Tool](https://example.org/tool)\n"
        "Generated by [A Container](https://example.org/container)\n"  # the containers' form
    )
    (lead["clone"] / "body.md").write_text(body)
    argv = ["gh", "pr", "merge", "2045", "--match-head-commit", SHA, "--subject",
            "ci + context: #2025 follow-ups (tsk-x) (#2045)", "--body-file", "body.md"]  # fmt: skip
    assert cli.main(argv) == 0
    call = ran(lead)
    assert call is not None
    assert call["argv"] == ["pr", "merge", f"--repo={REPOSITORY}", "--squash",
                            f"--match-head-commit={SHA}",
                            "--subject=ci + context: #2025 follow-ups (tsk-x) (#2045)",
                            "--body-file=-", "--", "2045"]  # fmt: skip
    assert call["stdin"] == "Card tsk-x.\n\nSays co-authored-by: in a sentence, which stays.\n"
    assert "left out 3 footer line(s)" in capsys.readouterr().err
    assert ROLE_READS == ["read"]
    # GitHub's queue state was read first and said the merge is direct (review A1804).
    assert merge_reads(lead) == [QUEUE_READ]


@pytest.mark.parametrize(
    "argv",
    [
        # no --match-head-commit: argparse refuses before anything runs
        ["gh", "pr", "merge", "2045", "--subject", "s", "--body", "b"],
        # a short sha, a branch, a URL
        [
            "gh",
            "pr",
            "merge",
            "2045",
            "--match-head-commit",
            SHA[:8],
            "--subject",
            "s",
            "--body",
            "b",
        ],
        [
            "gh",
            "pr",
            "merge",
            "agent-x/branch",
            "--match-head-commit",
            SHA,
            "--subject",
            "s",
            "--body",
            "b",
        ],
        [
            "gh",
            "pr",
            "merge",
            "https://github.com/o/n/pull/1",
            "--match-head-commit",
            SHA,
            "--subject",
            "s",
            "--body",
            "b",
        ],
        # another method, an admin bypass, auto-merge, a branch deletion, another repository
        [
            "gh",
            "pr",
            "merge",
            "2045",
            "--match-head-commit",
            SHA,
            "--subject",
            "s",
            "--body",
            "b",
            "--merge",
        ],
        [
            "gh",
            "pr",
            "merge",
            "2045",
            "--match-head-commit",
            SHA,
            "--subject",
            "s",
            "--body",
            "b",
            "--admin",
        ],
        [
            "gh",
            "pr",
            "merge",
            "2045",
            "--match-head-commit",
            SHA,
            "--subject",
            "s",
            "--body",
            "b",
            "--auto",
        ],
        [
            "gh",
            "pr",
            "merge",
            "2045",
            "--match-head-commit",
            SHA,
            "--subject",
            "s",
            "--body",
            "b",
            "--delete-branch",
        ],
        [
            "gh",
            "pr",
            "merge",
            "2045",
            "--match-head-commit",
            SHA,
            "--subject",
            "s",
            "--body",
            "b",
            "-R",
            "other/repo",
        ],
        # a subject over two lines
        [
            "gh",
            "pr",
            "merge",
            "2045",
            "--match-head-commit",
            SHA,
            "--subject",
            "s\nCo-Authored-By: x",
            "--body",
            "b",
        ],
        # other gh commands and options
        ["gh", "pr", "close", "2045"],
        ["gh", "pr", "edit", "2045", "--body", "b", "--add-reviewer", "x"],
        ["gh", "pr", "edit", "2045", "--body", "b", "--base", "other"],
        ["gh", "pr", "ready", "2045", "--undo"],
        ["gh", "run", "rerun", "1"],
        ["gh", "run", "list"],
        ["gh", "run", "list", "--commit", "main"],
        ["gh", "run", "view", "x1"],
        ["gh", "run", "view", "1", "--job", "x"],
        ["gh", "run", "view", "1", "--log"],
        ["gh", "api", "repos/o/n"],
    ],
)
def test_a_lead_command_takes_only_its_shapes(
    lead: dict[str, Any], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    refused(argv, capsys)
    assert ran(lead) is None


def test_an_uppercase_sha_is_refused_with_the_form_it_takes(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Tester note on #2054: gh and git print a sha in lowercase; the refusal of any other
    form says which form is taken."""
    err = refused(["gh", "pr", "merge", "2045", "--match-head-commit", SHA.upper(),
                   "--subject", "s", "--body", "b"], capsys)  # fmt: skip
    assert "40 lowercase hex characters" in err and ran(lead) is None
    err = refused(["gh", "run", "list", "--commit", SHA.upper()], capsys)
    assert "40 lowercase hex characters" in err and ran(lead) is None


def edit_patch(number: str) -> list[str]:
    """The one REST call `pr edit` makes (tsk-bmknv06ps0c6), on the pinned repository."""
    return ["api", "--hostname=github.com", "--method=PATCH",
            f"repos/oliver-zehentleitner/maity/pulls/{number}", "--input=-"]  # fmt: skip


NUMBER_READ = ["pr", "view", f"--repo={REPOSITORY}", "--json=number", "--"]


@runs_gh
def test_edit_sets_the_title_and_the_body_and_ready_marks_it(lead: dict[str, Any]) -> None:
    """tsk-bmknv06ps0c6: the edit is one PATCH of the pull request through gh's REST call, not
    `gh pr edit` (older gh asks the forge for `projectCards` there, which the forge refuses);
    the title and the body go as a JSON object on stdin, nothing else in it."""
    assert cli.main(["gh", "pr", "edit", "2045", "--title", "t", "--body", "b\n"]) == 0
    call = ran(lead)
    assert call is not None
    assert call["argv"] == edit_patch("2045")
    assert json.loads(call["stdin"]) == {"title": "t", "body": "b\n"}
    assert merge_reads(lead) == []  # a number needs no read
    assert cli.main(["gh", "pr", "edit", "2045", "--body", "only the body"]) == 0
    call = ran(lead)
    assert call is not None and json.loads(call["stdin"]) == {"body": "only the body"}
    assert cli.main(["gh", "pr", "ready"]) == 0
    call = ran(lead)
    assert call is not None
    assert call["argv"] == ["pr", "ready", f"--repo={REPOSITORY}", "--", BRANCH]


@runs_gh
@pytest.mark.parametrize("named", [None, "feature/x"])
def test_edit_by_branch_reads_the_number_and_patches_the_pinned_repository(
    lead: dict[str, Any], named: str | None
) -> None:
    """A branch (named, or the current one) is turned into its pull request's number with
    `pr view --json=number` on the pinned repository; the PATCH takes the host, owner and name
    only from the pinned repository, never from the read's answer (the lead's point on the
    plan): an answer that also names another repository still edits this one's #77."""
    (lead["reads"] / "number.json").write_text(
        json.dumps({"number": 77, "url": "https://github.com/other/repo/pull/77"})
    )
    argv = ["gh", "pr", "edit", *([named] if named else []), "--body", "b"]
    assert cli.main(argv) == 0
    assert merge_reads(lead) == [[*NUMBER_READ, named or BRANCH]]
    call = ran(lead)
    assert call is not None and call["argv"] == edit_patch("77")


@pytest.mark.parametrize(
    "selector",
    ["other-owner:feature", "https://github.com/other/repo/pull/3", "other/repo#3", "-x"],
)
def test_edit_naming_another_repository_is_refused_before_gh_runs(
    lead: dict[str, Any], selector: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lead's point on the plan: a selector that names another repository (owner:branch,
    a URL, owner/repo#N) is refused before any read or PATCH."""
    refused(["gh", "pr", "edit", selector, "--body", "b"], capsys)
    assert ran(lead) is None and merge_reads(lead) == []


@runs_gh
@pytest.mark.parametrize(
    "answer",
    [
        {"number": "77"},
        {"number": 0},
        {"number": -5},
        {"number": True},
        {"number": 1.5},
        {},
        [77],
        "not json",
        None,
    ],
)
def test_edit_by_branch_refuses_when_the_number_cannot_be_read(
    lead: dict[str, Any], answer: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only a whole number a pull request can have is taken; any other answer, or a failed read,
    refuses, and nothing is patched."""
    number = lead["reads"] / "number.json"
    if answer is None:
        number.unlink()
    else:
        number.write_text(answer if isinstance(answer, str) else json.dumps(answer))
    err = refused(["gh", "pr", "edit", "feature/x", "--body", "b"], capsys)
    assert "no pull request of this repository has the head" in err and ran(lead) is None


@runs_gh
def test_edit_says_which_pull_request_changed_in_one_cleaned_line(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """gh prints the whole pull request after the PATCH; maity prints its number and address
    only, cleaned, with the footer lines left out of the body sent."""
    url = "https://github.com/oliver-zehentleitner/maity/pull/2045"
    out = json.dumps({"number": 2045, "html_url": url + "\x1b]0;x\x07", "body": "\x1b[2J long"})
    lead_gh(Path(lead["gh"]), lead["log"], lead["reads"], out=out)
    body = "Text.\nCo-Authored-By: Someone <a@example.org>\n"
    assert cli.main(["gh", "pr", "edit", "2045", "--body", body]) == 0
    seen = capsys.readouterr()
    assert seen.out.startswith(f"edited pull request #2045 {url}") and "\x1b" not in seen.out
    assert "long" not in seen.out and seen.out.count("\n") == 1
    call = ran(lead)
    assert call is not None and json.loads(call["stdin"]) == {"body": "Text.\n"}


@runs_gh
@pytest.mark.parametrize(
    "out",
    [
        json.dumps({"title": "secret title", "body": "the body\nsecond"}),  # no number
        json.dumps({"number": "2045", "body": "the body"}),  # a number of another type
        json.dumps({"number": 2046, "body": "the body"}),  # another pull request (A1851)
        json.dumps({"number": 0, "body": "the body"}),
        json.dumps({"number": -2045, "body": "the body"}),
        "not json, the body",
        "",  # gh printed nothing
    ],
)
def test_edit_never_echoes_an_answer_of_another_shape(
    lead: dict[str, Any], out: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review A1841 of #2081: when gh's answer is not the pull request, maity prints a fixed
    line that the edit was sent and may have taken effect, never the answer, which could hold
    the body and the title."""
    lead_gh(Path(lead["gh"]), lead["log"], lead["reads"], out=out)
    assert cli.main(["gh", "pr", "edit", "2045", "--body", "b"]) == 0
    seen = capsys.readouterr().out
    assert seen.startswith("sent the edit of pull request #2045;") and seen.count("\n") == 1
    assert "body" not in seen and "secret" not in seen


@runs_gh
def test_edit_keeps_an_address_with_a_line_break_on_its_line(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Review A1841 of #2081: the address is cleaned as a field inside a line, so a line break
    in it shows as `\\n` and the output stays one line."""
    out = json.dumps({"number": 2045, "html_url": "https://example.org/p\nforged line"})
    lead_gh(Path(lead["gh"]), lead["log"], lead["reads"], out=out)
    assert cli.main(["gh", "pr", "edit", "2045", "--body", "b"]) == 0
    seen = capsys.readouterr().out
    assert seen == "edited pull request #2045 https://example.org/p\\nforged line\n"


@runs_gh
def test_a_failed_edit_passes_gh_exit_code_through_with_both_streams_cleaned(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Review A1852 of #2081: a PATCH gh fails passes its exit code through, prints no
    "edited" line, and both of gh's streams go through `_clean`."""
    Path(lead["gh"]).write_text(
        f"#!{sys.executable}\nimport sys\n"
        'sys.stdout.write(\'{"message": "Validation Failed\\x1b[2J"}\\n\')\n'
        "sys.stderr.write('gh: Validation Failed (HTTP 422)\\x1b]0;x\\x07\\n')\n"
        "sys.exit(1)\n"
    )
    assert cli.main(["gh", "pr", "edit", "2045", "--body", "b"]) == 1
    seen = capsys.readouterr()
    assert "Validation Failed" in seen.out and "edited pull request" not in seen.out
    assert "HTTP 422" in seen.err and "\x1b" not in seen.out + seen.err


@runs_gh
def test_run_list_and_view_read_the_heads_runs_and_jobs(lead: dict[str, Any]) -> None:
    assert cli.main(["gh", "run", "list", "--commit", SHA]) == 0
    call = ran(lead)
    assert call is not None
    assert call["argv"] == ["run", "list", f"--repo={REPOSITORY}", f"--commit={SHA}",
                            f"--json={','.join(ghpr.RUN_FIELDS)}", "--limit=50"]  # fmt: skip
    assert cli.main(["gh", "run", "view", "44802593768"]) == 0
    call = ran(lead)
    assert call is not None
    assert call["argv"] == ["run", "view", f"--repo={REPOSITORY}",
                            f"--json={','.join(ghpr.RUN_VIEW_FIELDS)}", "--",
                            "44802593768"]  # fmt: skip
    assert "jobs" in ghpr.RUN_VIEW_FIELDS
    # Real ids: an 11-digit run and a 12-digit job (lotse#ajwe's run on #2054).
    argv = ["gh", "run", "view", "44802593768", "--job", "136531499858", "--log-failed"]
    assert cli.main(argv) == 0
    call = ran(lead)
    assert call is not None
    assert call["argv"] == ["run", "view", f"--repo={REPOSITORY}", "--job=136531499858",
                            "--log-failed", "--", "44802593768"]  # fmt: skip


def test_run_and_job_ids_take_up_to_nineteen_digits_and_pr_numbers_ten() -> None:
    """Run and job ids already pass 10 digits; 19 hold any positive 64-bit id; a pull
    request number keeps its cap."""
    assert ghpr.RUN_ID.fullmatch("44802593768") and ghpr.RUN_ID.fullmatch("136531499858")
    assert ghpr.RUN_ID.fullmatch("9" * 19) and not ghpr.RUN_ID.fullmatch("9" * 20)
    assert not ghpr.RUN_ID.fullmatch("0123") and not ghpr.RUN_ID.fullmatch("12a")
    assert ghpr.NUMBER.fullmatch("2054") and not ghpr.NUMBER.fullmatch("44802593768")


@runs_gh
def test_a_failed_log_is_cleaned_and_cut_to_its_last_lines(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    lines = ghpr.LOG_TAIL + 5
    Path(lead["gh"]).write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"sys.stdout.write(''.join(f'line {{n}}\\x1b[31m\\n' for n in range({lines})))\n"
    )
    assert cli.main(["gh", "run", "view", "4", "--log-failed"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"maity: cut to the last {ghpr.LOG_TAIL} of {lines} lines"
    assert len(out) == ghpr.LOG_TAIL + 1
    assert out[1].startswith("line 5") and out[-1].startswith(f"line {lines - 1}")
    assert "\x1b" not in "".join(out)


@pytest.mark.parametrize("role", ["coder", "reviewer", None])
def test_a_member_the_hub_does_not_name_a_manager_is_refused(
    lead: dict[str, Any], role: str | None, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.setattr(report, "_hub_role", lambda *_: role)
    err = refused(["gh", "pr", "ready", "2045"], capsys)
    assert "manager or built on it" in err and ran(lead) is None


def test_a_hub_that_does_not_answer_refuses(
    lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def down(*_: Any) -> str:
        raise ghpr.Refused("the hub did not say this member's role: unreachable")

    monkeypatch.setattr(report, "_hub_role", down)
    err = refused(["gh", "pr", "merge", "2045", "--match-head-commit", SHA, "--subject", "s",
                   "--body", "b"], capsys)  # fmt: skip
    assert "unreachable" in err and ran(lead) is None


# The other system's line end: what the runner never writes here.
FOREIGN_LEAD = b"lead\n" if os.linesep == "\r\n" else b"lead\r\n"


@pytest.mark.parametrize("content", [b"", b"yes\n", b"lead", b"lead\nlead\n", FOREIGN_LEAD])
def test_without_the_runners_lead_record_the_lead_commands_are_refused(
    lead: dict[str, Any], content: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    lead["lead_record"].write_bytes(content)
    refused(["gh", "pr", "ready", "2045"], capsys)
    assert ran(lead) is None and ROLE_READS == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs here")
def test_a_fifo_as_the_lead_record_is_refused_without_waiting(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Security A1806 of #2054: as the pull_requests record, the lead record is opened
    without blocking; a FIFO there refuses the lead command before any role read."""
    record = lead["lead_record"]
    record.unlink()
    os.mkfifo(record, 0o600)
    refused_without_waiting(record, ["gh", "pr", "ready", "2045"], capsys)
    assert ran(lead) is None and ROLE_READS == []


def test_the_lead_record_is_the_runners_text_write_on_this_system() -> None:
    """lotse#ajwe's run of #2054 on Windows: the runner writes its records as text, so the
    record ends in `\\r\\n` there; maity takes exactly that, not a `\\n` the runner never
    writes on Windows (FOREIGN_LEAD above)."""
    assert ghpr.LEAD_RECORD == ("lead" + os.linesep).encode("ascii")


def test_a_missing_lead_record_names_the_grant_and_reads_no_role(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    lead["lead_record"].unlink()
    err = refused(["gh", "run", "list", "--commit", SHA], capsys)
    assert "lead = true" in err and ran(lead) is None and ROLE_READS == []


@runs_gh
def test_create_and_view_need_no_lead_record_and_no_role(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_read(*_: Any) -> str:
        raise AssertionError("create and view read no role")

    monkeypatch.setattr(report, "_hub_role", no_read)
    assert cli.main(["gh", "pr", "view", "7"]) == 0
    # tsk-m7vpf3b3zfss: `pr list` reads no more than `pr view`, so it is not a lead command.
    assert ("pr", "list") not in ghpr.LEAD_COMMANDS
    Path(placed["gh"]).write_text(f"#!{sys.executable}\nprint('[]')\n")
    assert cli.main(["gh", "pr", "list"]) == 0


def test_the_role_is_never_read_for_an_agent_served_with_for() -> None:
    with pytest.raises(ghpr.Refused, match="--for"):
        report._hub_role(ROOT, OPENED, session_module.Options(for_target="agt-other"))


ROOT = Path("/ws/maity/agent-3")
OPENED = clonecheck.Opened(top=-1, git=-1)  # never opened: Session.through is replaced
PROJECT = "oliver-zehentleitner/maity"
MEMBERS = "/projects/oliver-zehentleitner/maity/members/"


class _Client:
    """A hub that answers for the credential that signed the call: `/me` and the member views
    by path from `answers`, an exception raised as given; every call is recorded."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str]] = []

    def call(self, method: str, path: str, **_: Any) -> Any:
        self.calls.append((method, path))
        answer = self.answers.get(path, hub.HubError("not found", "not_found", 404))
        if isinstance(answer, Exception):
            raise answer
        return answer


def _session(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any], local_member: str = "agt-manager"
) -> _Client:
    """The placement's session as Session.through would read it, its state naming
    `local_member` (a manager's id, say) while the hub authenticates the credential as
    whoever `/me` in `answers` describes. Session.through itself is tested below on real
    files; here it is replaced, and records the descriptor it was handed."""
    client = _Client(answers)

    class FakeSession:
        def __init__(self) -> None:
            self.client = client
            self.data = {"member_id": local_member, "full_name": PROJECT}

        def project_path(self, *parts: str) -> str:
            return "/projects/" + PROJECT + "/" + "/".join(parts)

    def through(root: Path, top: int, options: session_module.Options) -> FakeSession:
        client.calls.append(("through", f"{root}:{top}"))
        return FakeSession()

    monkeypatch.setattr(session_module.Session, "through", through)
    monkeypatch.delenv("MAITY_PLACEMENT", raising=False)
    monkeypatch.delenv("MAITY_STATE_DIR", raising=False)
    return client


THROUGH = ("through", f"{ROOT}:-1")  # the session read through the checked .git, first


def _me(member: str, role: str = "coder", isolated: Any = None) -> dict[str, Any]:
    return {"member": {"id": member},
            "projects": [{"full_name": PROJECT, "role": role}],
            "membership": {"isolated": isolated}}  # fmt: skip


def test_the_role_is_the_authenticated_callers_not_the_local_member_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A1720 of #2054: the local state may name a manager's id, but `/me` answers for
    the credential that signed the call; the member view read is that member's, never the
    local id's, and its role base decides."""
    client = _session(monkeypatch, {
        "/me": _me("agt-coder"),
        MEMBERS + "agt-coder": {"id": "agt-coder", "role": "coder", "role_base": "coder"},
        MEMBERS + "agt-manager": {"id": "agt-manager", "role": "manager", "role_base": "manager"},
    }, local_member="agt-manager")  # fmt: skip
    assert report._hub_role(ROOT, OPENED) == "coder"
    assert client.calls == [THROUGH, ("GET", "/me"), ("GET", MEMBERS + "agt-coder")]


@pytest.mark.parametrize(("role", "base", "allowed"), [
    ("manager", "manager", True),
    ("release-lead", "manager", True),   # a project role built on manager counts as manager
    ("lead-coder", "coder", False),      # one built on coder does not, whatever its name says
])  # fmt: skip
def test_the_role_base_decides_not_the_roles_name(
    monkeypatch: pytest.MonkeyPatch, role: str, base: str, allowed: bool
) -> None:
    """The lead's decision on #2054: a project role grants no more than its base
    (context/trust.md), so `role_base == manager` lets a lead command run."""
    _session(monkeypatch, {
        "/me": _me("agt-l", role=role),
        MEMBERS + "agt-l": {"id": "agt-l", "role": role, "role_base": base},
    })  # fmt: skip
    if allowed:
        ghpr.check_role(report._hub_role, ROOT, OPENED)
    else:
        with pytest.raises(ghpr.Refused, match="manager or built on it"):
            ghpr.check_role(report._hub_role, ROOT, OPENED)


def test_an_isolated_member_is_refused_though_me_answers_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`/me` answers an isolated agent (§6.2); the lead commands check its flag and refuse
    before any member read."""
    client = _session(monkeypatch, {
        "/me": _me("agt-l", role="manager", isolated={"by": "hum-x", "reason": "r"}),
        MEMBERS + "agt-l": {"id": "agt-l", "role": "manager", "role_base": "manager"},
    })  # fmt: skip
    with pytest.raises(ghpr.Refused, match="isolated"):
        report._hub_role(ROOT, OPENED)
    assert client.calls == [THROUGH, ("GET", "/me")]


def test_a_member_view_of_another_member_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    _session(monkeypatch, {
        "/me": _me("agt-l"),
        MEMBERS + "agt-l": {"id": "agt-other", "role": "manager", "role_base": "manager"},
    })  # fmt: skip
    with pytest.raises(ghpr.Refused, match="not the member"):
        report._hub_role(ROOT, OPENED)


@pytest.mark.parametrize(
    "me",
    [
        {"member": {"id": "agt-x"}, "projects": []},  # not a member of this project
        {"member": {"id": "agt-x"}, "projects": [{"full_name": "o/elsewhere", "role": "manager"}]},
        {"member": {"id": "agt-x"}},  # no list at all
        {"projects": [{"full_name": PROJECT, "role": "manager"}]},  # no member named
        "not json",
    ],
)
def test_a_me_that_does_not_list_this_project_refuses(
    monkeypatch: pytest.MonkeyPatch, me: Any
) -> None:
    _session(monkeypatch, {"/me": me})
    with pytest.raises(ghpr.Refused, match="no membership"):
        report._hub_role(ROOT, OPENED)


def test_a_hub_error_on_me_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    _session(monkeypatch, {"/me": hub.HubError("unreachable")})
    with pytest.raises(ghpr.Refused, match="did not say"):
        report._hub_role(ROOT, OPENED)


@pytest.mark.skipif(
    os.name == "nt" or os.open not in os.supports_dir_fd,
    reason="no descriptor walk here; the lead commands refuse on such a system",
)
def test_a_malformed_credential_is_a_refusal_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review A1758 of #2054 (P3): a credential that is not `mty1.<id>.<secret>` makes
    Session.through raise CredentialFormatError; the role read turns it into a refusal like
    the others (exit 4), before any call."""
    monkeypatch.delenv("MAITY_PLACEMENT", raising=False)
    monkeypatch.delenv("MAITY_STATE_DIR", raising=False)
    git = tmp_path / "clone" / ".git"
    folder = git / "maity"
    folder.mkdir(parents=True)
    folder.chmod(0o700)
    state.save_state(folder, {"hub": "https://hub.example", "full_name": PROJECT})
    state.write_credential(folder, state.Secret("not-a-credential"))
    top = os.open(git, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(ghpr.Refused, match="did not say"):
            report._hub_role(tmp_path / "clone", clonecheck.Opened(top=-1, git=top))
    finally:
        os.close(top)


def test_a_state_dir_named_by_maity_state_dir_is_refused_under_a_placement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A1721 of #2054: the runner never sets MAITY_STATE_DIR, so under a placement
    the lead commands refuse it before a session is built or the hub asked."""
    client = _session(monkeypatch, {"/me": _me("agt-l", role="manager")})
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    monkeypatch.setenv("MAITY_STATE_DIR", "/elsewhere/state")
    with pytest.raises(ghpr.Refused, match="MAITY_STATE_DIR"):
        report._hub_role(ROOT, OPENED)
    assert client.calls == []


def test_without_the_checked_git_no_session_is_built(monkeypatch: pytest.MonkeyPatch) -> None:
    """Where ghpr.run has no descriptor of the checked `.git` (Windows), the lead commands
    refuse before any state is read or the hub asked (review A1738 of #2054)."""
    client = _session(monkeypatch, {"/me": _me("agt-l", role="manager")})
    with pytest.raises(ghpr.Refused, match="checked .git"):
        report._hub_role(ROOT, None)
    assert client.calls == []


# --- the placement's state read through the checked .git (state.read_placed) ---------------

needs_dir_fd = pytest.mark.skipif(
    os.name == "nt" or os.open not in os.supports_dir_fd,
    reason="no descriptor walk here; the lead commands refuse on such a system",
)


def _placed_state(tmp_path: Path) -> tuple[Path, int]:
    """A clone's `.git` with `maity/state.json` and `maity/credential` as maity writes them
    (0700 directory, 0600 files), and an open descriptor of that `.git`."""
    git = tmp_path / "clone" / ".git"
    folder = git / "maity"
    folder.mkdir(parents=True)
    folder.chmod(0o700)
    state.save_state(folder, {"hub": "https://hub.example", "full_name": PROJECT})
    state.write_credential(folder, state.Secret("mty1.a.b"))
    return folder, os.open(git, os.O_RDONLY | os.O_DIRECTORY)


@needs_dir_fd
def test_the_placements_state_is_read_through_the_checked_git(tmp_path: Path) -> None:
    folder, top = _placed_state(tmp_path)
    try:
        data, credential = state.read_placed(top)
    finally:
        os.close(top)
    assert data["full_name"] == PROJECT and credential.reveal() == "mty1.a.b"


@needs_dir_fd
def test_a_git_swapped_after_the_check_is_never_read(tmp_path: Path) -> None:
    """kduz's probe on #2054 (A1739): `.git` replaced by a decoy after `opened_clone`
    opened it and before the state is read. The read goes through the descriptor of the
    `.git` that was checked, so the decoy's hub and credential are never seen (a path read,
    as on ea5ca498, would take the decoy's)."""
    folder, top = _placed_state(tmp_path)
    clone = tmp_path / "clone"
    try:
        os.rename(clone / ".git", clone / ".git-moved")
        decoy = clone / ".git" / "maity"
        decoy.mkdir(parents=True, mode=0o700)
        decoy.chmod(0o700)
        state.save_state(decoy, {"hub": "https://attacker.example", "full_name": "o/decoy"})
        state.write_credential(decoy, state.Secret("mty1.x.y"))
        data, credential = state.read_placed(top)
    finally:
        os.close(top)
    assert data == {"hub": "https://hub.example", "full_name": PROJECT}
    assert credential.reveal() == "mty1.a.b"


@needs_dir_fd
@pytest.mark.parametrize(
    "spoil",
    ["maity is a link", "state.json is a link", "credential is a link",
     "credential hard-linked", "credential readable by others", "maity readable by group",
     "credential a directory", "state.json too large", "state.json a FIFO",
     "credential a FIFO"],
)  # fmt: skip
def test_a_spoiled_placement_state_is_refused_before_any_client(tmp_path: Path, spoil: str) -> None:
    """Review A1738 of #2054: the read boundary itself. Each step is opened from the one
    before without following a link, and each must be maity's own private file or directory;
    anything else is refused, so nothing a sandboxed session planted signs a call."""
    folder, top = _placed_state(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    try:
        if spoil == "maity is a link":
            folder.rename(elsewhere / "maity")
            folder.symlink_to(elsewhere / "maity")
        elif spoil in ("state.json is a link", "credential is a link"):
            name = spoil.split(" ")[0]
            (folder / name).rename(elsewhere / name)
            (folder / name).symlink_to(elsewhere / name)
        elif spoil == "credential hard-linked":
            os.link(folder / "credential", elsewhere / "credential")
        elif spoil == "credential readable by others":
            (folder / "credential").chmod(0o644)
        elif spoil == "maity readable by group":
            folder.chmod(0o750)
        elif spoil == "credential a directory":
            (folder / "credential").unlink()
            (folder / "credential").mkdir(mode=0o700)
        elif spoil.endswith("a FIFO"):
            # No writer: without O_NONBLOCK the open would wait forever (review A1758).
            name = spoil.split(" ")[0]
            (folder / name).unlink()
            os.mkfifo(folder / name, 0o600)
        else:
            (folder / "state.json").write_bytes(b" " * (state.PLACED_STATE_MAX + 1))
            (folder / "state.json").chmod(0o600)
        with pytest.raises(state.StateError):
            state.read_placed(top)
    finally:
        os.close(top)


@needs_dir_fd
def test_the_session_through_the_checked_git_signs_with_that_credential(
    tmp_path: Path,
) -> None:
    """Session.through builds the client from the bytes read through the descriptor alone:
    a state.json elsewhere that MAITY_STATE_DIR or a path would name plays no part."""
    folder, top = _placed_state(tmp_path)
    try:
        session = session_module.Session.through(tmp_path / "clone", top, session_module.NO_OPTIONS)
    finally:
        os.close(top)
    assert session.data["full_name"] == PROJECT
    assert session.dir == tmp_path / "clone" / ".git" / "maity"
    base = urlsplit(session.client.base)
    assert (base.scheme, base.netloc) == ("https", "hub.example")


# --- the runner's directory for the agent (ghpr.owned_layout) --------------------------------


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes; the lead commands refuse on Windows")
@pytest.mark.parametrize(
    "spoil",
    ["a link on the way", "agents writable by group", "placement writable by others",
     "git of another kind"],
)  # fmt: skip
def test_the_runners_directory_must_be_real_and_closed_to_others(
    tmp_path: Path, spoil: str
) -> None:
    """The security leg's P3 on #2054, tightened by the lead: no link anywhere on the way to
    `agents/<placement>/git`, and none of the three writable by group or others."""
    base = tmp_path.resolve()
    where = base / "state" / "agents" / "plc-0003" / "git"
    where.mkdir(parents=True)
    for step in (where.parent.parent, where.parent, where):
        step.chmod(0o700)
    ghpr.owned_layout(where)  # as the runner makes it: passes
    if spoil == "a link on the way":
        (base / "link").symlink_to(base / "state")
        where = base / "link" / "agents" / "plc-0003" / "git"
    elif spoil == "agents writable by group":
        where.parent.parent.chmod(0o770)
    elif spoil == "placement writable by others":
        where.parent.chmod(0o703)
    else:
        where.rmdir()
        where.write_text("")
    with pytest.raises(ghpr.Refused):
        ghpr.owned_layout(where)


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes; the lead commands refuse on Windows")
def test_the_runner_makes_a_layout_the_lead_commands_take_under_a_loose_umask(
    tmp_path: Path,
) -> None:
    """Review A1758 of #2054: under a umask of 002 a mkdir with parents leaves `agents/` at
    0775, which owned_layout refuses; the runner makes and keeps it 0700 itself, and tightens
    one an older runner left at 0775."""
    base = tmp_path.resolve()
    where = make_runner_layout(base / "fresh", "plc-0003")
    assert stat.S_IMODE(os.stat(where.parent.parent).st_mode) == 0o700
    ghpr.owned_layout(where)
    older = base / "older" / "agents"
    older.mkdir(parents=True)
    older.chmod(0o775)  # what an older runner made under umask 002
    where = make_runner_layout(base / "older", "plc-0003")
    assert stat.S_IMODE(os.stat(older).st_mode) == 0o700
    ghpr.owned_layout(where)


class _ThroughRun(AsUser):
    """An AsUser that takes its non-direct path (the `run` calls of sudo and ssh), here
    running each argv locally as this user."""

    @property
    def direct(self) -> bool:
        return False

    def argv(self, argv: Any, env: Any = None) -> list[str]:
        return list(argv)


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes and links")
@pytest.mark.parametrize("as_user", [AsUser(), _ThroughRun()], ids=["direct", "through run"])
def test_the_runner_tightens_only_a_real_agents_directory(tmp_path: Path, as_user: AsUser) -> None:
    """Security leg on #2054: chmod follows a link, so `agents/` as a link is refused before
    the chmod and what it names keeps its mode; a real directory is made 0700."""
    real = tmp_path / "real"
    real.mkdir(mode=0o755)
    real.chmod(0o755)
    link = tmp_path / "agents"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(OSError, match="not a directory"):
        as_user.tighten(link)
    assert stat.S_IMODE(os.stat(real).st_mode) == 0o755
    as_user.tighten(real)
    assert stat.S_IMODE(os.stat(real).st_mode) == 0o700


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners; the lead commands refuse on Windows")
@pytest.mark.parametrize("step", ["agents", "placement", "git"])
def test_a_runner_directory_of_another_user_is_refused(
    tmp_path: Path, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review A1758 of #2054: in every layout the runner makes all three as the agents' user,
    this session's uid, so one owned by anybody else is refused (a test cannot chown, so the
    owner lstat reports is replaced for that one directory)."""
    where = make_runner_layout(tmp_path.resolve(), "plc-0003")
    foreign = {"agents": where.parent.parent, "placement": where.parent, "git": where}[step]
    real_lstat = os.lstat

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        info = real_lstat(path, *args, **kwargs)
        if Path(path) != foreign:
            return info
        fields = list(info)
        fields[stat.ST_UID] = os.getuid() + 1
        return os.stat_result(fields)

    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises(ghpr.Refused, match="not a directory of this user's"):
        ghpr.owned_layout(where)


@runs_gh
def test_every_answer_of_gh_is_cleaned_on_both_streams(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Review A1721 of #2054: a confirmation can echo a title someone else wrote; neither
    stream reaches the terminal with an escape a terminal acts on."""
    out, err = "merged #2045 (\x1b]0;title\x07)\n", "✓ Squashed \x1b[2J and merged\n"
    lead_gh(Path(lead["gh"]), lead["log"], lead["reads"], out=out, err=err)
    argv = ["gh", "pr", "merge", "2045", "--match-head-commit", SHA, "--subject", "s",
            "--body", "b"]  # fmt: skip
    assert cli.main(argv) == 0
    seen = capsys.readouterr()
    assert "\x1b" not in seen.out and "\x07" not in seen.out and "\x1b" not in seen.err
    assert "merged #2045" in seen.out and "\\x1b" in seen.out and "Squashed" in seen.err


def test_the_footer_filter_drops_whole_lines_only() -> None:
    text = (
        "Title line\n"
        "  co-authored-by: Lower Case <x@example.org>\r\n"
        "Thanks; Co-Authored-By: is named here in a sentence\n"
        "Generated with [Tool](https://example.org)\n"
        "Generated with care by hand\n"
        "\U0001f916 Generated by [A Container](https://example.org/c)\n"
        "Generated by the team, see [notes](https://example.org/n)\n"
    )
    kept, dropped = ghpr.strip_footer(text)
    assert dropped == 3
    assert kept == (
        "Title line\n"
        "Thanks; Co-Authored-By: is named here in a sentence\n"
        "Generated with care by hand\n"
        "Generated by the team, see [notes](https://example.org/n)\n"
    )
    assert ghpr.strip_footer("no footer") == ("no footer", 0)


def test_check_role_fails_closed() -> None:
    with pytest.raises(ghpr.Refused):
        ghpr.check_role(None, ROOT)
    with pytest.raises(ghpr.Refused, match="no role"):
        ghpr.check_role(lambda *_: None, ROOT)
    ghpr.check_role(lambda *_: "manager", ROOT)


# --- an agent's own `pr edit` (tsk-y2ydmwqnjrd0) ----------------------------------------------

PULL_READ = ["api", "--hostname=github.com", "repos/oliver-zehentleitner/maity/pulls/2045"]
PINNED = "oliver-zehentleitner/maity"


def pull(
    number: Any = 2045, ref: Any = BRANCH, head_repo: Any = PINNED, base_repo: Any = PINNED
) -> dict[str, Any]:
    """A pull request as GitHub's REST API gives it, the fields the own edit reads."""
    return {
        "number": number,
        "html_url": f"https://github.com/{PINNED}/pull/{number}",
        "head": {"ref": ref, "repo": None if head_repo is None else {"full_name": head_repo}},
        "base": {"ref": "main", "repo": {"full_name": base_repo}},
    }


def own_gh(gh: Path, log: Path, reads: Path) -> None:
    """A gh that answers the own edit's read of the pull request (`api … pulls/<n>` without a
    method) from `reads/pull.json` (missing: the read fails) and writes its argv to
    `reads/calls`; any other call it writes down in `log` and answers with the pull request."""
    gh.write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"reads = {str(reads)!r}\n"
        "answer = os.path.join(reads, 'pull.json')\n"
        "if sys.argv[1] == 'api' and not any(a.startswith('--method') for a in sys.argv):\n"
        "    open(os.path.join(reads, 'calls'), 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "    if not os.path.exists(answer):\n"
        "        sys.stderr.write('HTTP 404: Not Found\\n')\n"
        "        sys.exit(1)\n"
        "    sys.stdout.write(open(answer).read())\n"
        "    sys.exit(0)\n"
        "json.dump({'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd()},"
        f" open({str(log)!r}, 'w'))\n"
        "sys.stdout.write(json.dumps({'number': 2045, 'html_url': 'https://example.org/2045'}))\n"
    )
    gh.chmod(0o755)


@pytest.fixture
def own(placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """`placed` without the lead's grant, a gh that answers the read of #2045 as the agent's
    own pull request, and a body file; the hub is never asked for a role (no LEAD record)."""

    def no_read(*_: Any) -> str:
        raise AssertionError("no role is read without the runner's lead record")

    monkeypatch.setattr(report, "_hub_role", no_read)
    reads = tmp_path / "reads"
    reads.mkdir()
    (reads / "pull.json").write_text(json.dumps(pull()))
    own_gh(Path(placed["gh"]), placed["log"], reads)
    (placed["clone"] / "body.md").write_text("Card tsk-x, after the review round.\n")
    return {**placed, "reads": reads}


def own_reads(own: dict[str, Any]) -> list[list[str]]:
    calls = own["reads"] / "calls"
    return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []


OWN_EDIT = ["gh", "pr", "edit", "2045", "--body-file", "body.md"]


@runs_gh
@walks
def test_own_edit_sets_the_body_of_the_agents_own_pull_request(
    own: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The card: a placed agent without the lead's grant updates its own pull request's body.
    The pull request is read on the pinned repository first, then one PATCH with the body alone
    in its JSON, the lead's REST call."""
    assert cli.main(OWN_EDIT) == 0
    assert own_reads(own) == [PULL_READ]
    call = ran(own)
    assert call is not None
    assert call["argv"] == edit_patch("2045")
    assert json.loads(call["stdin"]) == {"body": "Card tsk-x, after the review round.\n"}
    assert "edited pull request #2045" in capsys.readouterr().out


@runs_gh
@walks
@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (pull(ref="agent-h/another-change"), "not your branch agent-g/the-change"),
        (pull(ref=None), "not your branch"),
        (pull(head_repo="someone/maity"), "a fork's pull request is not yours"),
        (pull(head_repo="someone/maity", ref=BRANCH), "head is on someone/maity"),
        (pull(head_repo=None), "a deleted fork"),
        (pull(base_repo="other-owner/other-repo"), "is other-owner/other-repo's, not"),
        (pull(base_repo=None), "another repository's, not"),
        (pull(number=77), "another pull request than #2045"),
        (pull(number="2045"), "could not be read"),
        ([pull()], "could not be read"),
        ("not json", "could not be read"),
        (None, "could not be read"),  # the read fails
    ],
)
def test_own_edit_refuses_a_pull_request_that_is_not_the_agents_own(
    own: dict[str, Any], answer: Any, says: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another branch's pull request, a fork's (also one whose fork is gone), one whose base is
    another repository, an answer for another number or of another shape and a failed read are
    all refused after the read, and nothing is patched."""
    if answer is None:
        (own["reads"] / "pull.json").unlink()
    else:
        (own["reads"] / "pull.json").write_text(
            answer if isinstance(answer, str) else json.dumps(answer)
        )
    err = refused(OWN_EDIT, capsys)
    assert says in err, err
    assert own_reads(own) == [PULL_READ] and ran(own) is None


@runs_gh
@walks
def test_own_edit_compares_owner_and_name_without_case(own: dict[str, Any]) -> None:
    """The forge's owner and repository names ignore case, as tools/pr.sh compares them."""
    answer = pull(head_repo="Oliver-Zehentleitner/Maity", base_repo="OLIVER-zehentleitner/maity")
    (own["reads"] / "pull.json").write_text(json.dumps(answer))
    assert cli.main(OWN_EDIT) == 0
    assert ran(own) is not None


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        ([*OWN_EDIT, "--title", "t"], "--title: your own pull request's edit sets the body only"),
        (["gh", "pr", "edit", "2045", "--body", "b"], "--body: your own pull request's edit"),
        (["gh", "pr", "edit", BRANCH, "--body-file", "body.md"], "names it by its number"),
        (["gh", "pr", "edit", "--body-file", "body.md"], "names it by its number"),
        (["gh", "pr", "edit", "0", "--body-file", "body.md"], "names it by its number"),
        # gh's other options: argparse refuses them, the lead's edit never took them either
        ([*OWN_EDIT, "--base", "other"], ""),
        ([*OWN_EDIT, "--add-label", "x"], ""),
        ([*OWN_EDIT, "--remove-label", "x"], ""),
        ([*OWN_EDIT, "--state", "closed"], ""),
        ([*OWN_EDIT, "--add-reviewer", "x"], ""),
        ([*OWN_EDIT, "--add-assignee", "x"], ""),
        ([*OWN_EDIT, "--milestone", "x"], ""),
        ([*OWN_EDIT, "-R", "other/repo"], ""),
        ([*OWN_EDIT, "--repo", "other/repo"], ""),
        (["gh", "pr", "edit", "2045"], ""),  # no body at all
    ],
)
def test_own_edit_takes_the_body_file_only(
    own: dict[str, Any], argv: list[str], says: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lead's condition (1): the body only, no title, base, labels or state; and the card's
    shape, the number and --body-file. Every other form is refused before gh runs at all."""
    err = refused(argv, capsys)
    assert says in err, err
    assert own_reads(own) == [] and ran(own) is None


def test_own_edit_refusal_says_why_the_lead_s_edit_does_not_apply(
    own: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    err = refused([*OWN_EDIT, "--title", "t"], capsys)
    assert "as a placed lead:" in err


# Lines tools/pr.sh refuses (tools/test_pr.py), which `pr create` and the own edit refuse too.
ATTRIBUTION_LINES = [
    "Co-Authored-By: Someone <x@example.com>",
    "  co-authored-by: someone",
    "Claude-Session: https://example.com/s",
    "\U0001f916 Generated with [A Tool](https://example.org/tool)",
    "---\n_Generated by [A Tool](https://example.org/code)_",
    "Generated by [A Container](https://example.org/container)",
    "\U0001f916 Co-Authored-By: Someone <x@example.com>",
    "- Co-Authored-By: Someone <x@example.com>",
    "> Claude-Session: https://example.com/s",
    "**Co-Authored-By**: Someone <x@example.com>",
    "[Co-Authored-By](https://example.com): Someone <x@example.com>",
    "[Claude-Session](https://example.com): session",
    "**[Co-Authored-By](https://example.com)**: Someone",
    "[Co-Authored-By](https://example.com/a(b)): Someone",
    "> **[Claude-Session](https://example.com/(a)(b))**: session",
    "[Co-Authored-By](<https://example.com/a(b>): someone",
    "[Co-Authored-By](\nhttps://example.com): someone",
    "[Co-Authored-By][ref]: someone\n\n[ref]: https://example.com",
    "[Co-Authored-By](https://example.com) is a git trailer, no colon after the link.",
    "<!-- Generated by a tool -->",
    "[Generated with](https://example.com) a tool",
    "GENERATED BY a script",
    "Summary\r\rCo-Authored-By: Someone\r",
    "Summary\r\n\r\nCo-Authored-By: Someone\r\n",
    "Summary\rClaude-Session: https://example.com/s",
]
ORDINARY_WORDS = (
    "The table was generated with the hub's script; co-authored by two humans.\n"
    "- A body with an attribution line (`Co-Authored-By:`, `Claude-Session:`, "
    '"Generated with", "Generated by") is refused.\n'
    "Generations by hand, co-authored-by-hand: neither starts a line with the list.\n"
    "Co-Authored-By without a colon is a phrase.\n"
    "See [Co-Authored-By](https://example.com): a trailer git knows.\n"
    "See [Co-Authored-By](https://example.com/a((b))): mid-line, nested.\n"
    "Generators and generated-code notes start no line with the list.\n"
    # Unicode case folding would take the long s for `s`; the label is ASCII, as tools/pr.sh's
    "Claude-Se\u017f\u017fion: not the label.\n"
)


@pytest.mark.parametrize("line", ATTRIBUTION_LINES)
def test_the_attribution_check_refuses_what_tools_pr_sh_refuses(line: str) -> None:
    with pytest.raises(ghpr.Refused, match="attribution line"):
        ghpr.check_attribution(f"## Summary\n\nText.\n\n{line}\n".encode())


def test_the_attribution_check_leaves_ordinary_words() -> None:
    ghpr.check_attribution(ORDINARY_WORDS.encode())
    ghpr.check_attribution(b"\xff\xfe not UTF-8, no attribution\n")


@walks
@pytest.mark.parametrize(
    "line",
    [
        "Co-Authored-By: Someone <x@example.com>",
        "> Claude-Session: https://example.com/s",
        "\U0001f916 Generated with [A Tool](https://example.org/t)",
    ],
)
@pytest.mark.parametrize("which", ["create", "edit"])
def test_create_and_own_edit_refuse_a_body_with_an_attribution_line(
    own: dict[str, Any], line: str, which: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The card: the attribution check that create applies runs on the edit's body too, before
    gh runs (no read of the pull request either)."""
    (own["clone"] / "body.md").write_text(f"Card tsk-x.\n\n{line}\n")
    argv = OWN_EDIT if which == "edit" else ["gh", "pr", "create", "--title", "t",
                                             "--body-file", "body.md"]  # fmt: skip
    err = refused(argv, capsys)
    assert "attribution line (line 3" in err
    assert own_reads(own) == [] and ran(own) is None


def test_create_refuses_an_attribution_line_given_with_body(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    err = refused(["gh", "pr", "create", "--title", "t", "--body", "x\nCo-Authored-By: y"], capsys)
    assert "attribution line (line 2" in err and ran(placed) is None


@runs_gh
@walks
def test_create_and_own_edit_send_ordinary_words(own: dict[str, Any]) -> None:
    (own["clone"] / "body.md").write_text(ORDINARY_WORDS)
    assert cli.main(OWN_EDIT) == 0
    call = ran(own)
    assert call is not None and json.loads(call["stdin"]) == {"body": ORDINARY_WORDS}
    assert cli.main(["gh", "pr", "create", "--title", "t", "--body-file", "body.md"]) == 0
    call = ran(own)
    assert call is not None and call["stdin"] == ORDINARY_WORDS


@walks
@pytest.mark.parametrize("which", ["create", "edit"])
def test_create_and_own_edit_share_the_body_file_checks(
    own: dict[str, Any], which: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lead's condition (2): every check `pr create` makes on a body runs on the own edit
    too (`checked_body`): a file outside the clone and the scratch, a link out of the clone, a
    file under the clone's .git, a hard link and a body over the forge's limit are refused by
    both, before gh runs."""
    head = ["gh", "pr", "edit", "2045"] if which == "edit" else ["gh", "pr", "create",
                                                                  "--title", "t"]  # fmt: skip
    clone: Path = own["clone"]
    hosts = login_file(tmp_path)
    (clone / "linked.md").symlink_to(hosts)
    (clone / ".git" / "maity" / "credential").write_text("dummysecret\n")
    os.link(clone / "body.md", clone / "hard.md")
    (clone / "big.md").write_bytes(b"x" * (ghpr.BODY_MAX + 1))
    for given, says in [
        (str(hosts), "not a file in this clone"),
        ("linked.md", "a link; name the file itself"),
        (".git/maity/credential", "under the clone's .git"),
        ("hard.md", "link"),
        ("big.md", "over"),
    ]:
        err = refused([*head, "--body-file", given], capsys)
        assert says in err, (given, err)
    assert own_reads(own) == [] and ran(own) is None


@walks
def test_own_edit_refuses_a_body_that_is_not_utf8(
    own: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (own["clone"] / "body.md").write_bytes(b"Card tsk-x \xff\n")
    err = refused(OWN_EDIT, capsys)
    assert "not UTF-8" in err and own_reads(own) == [] and ran(own) is None


@walks
def test_own_edit_on_a_detached_head_is_refused(
    own: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The own branch is the clone's current one; on no branch there is none to compare."""
    git = str(shutil.which("git"))
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}  # fmt: skip
    env.pop("GIT_COMMON_DIR", None)
    clone = own["clone"]
    subprocess.run([git, "-C", str(clone), "commit", "-q", "--allow-empty", "-m", "x"],
                   check=True, env=env)  # fmt: skip
    subprocess.run([git, "-C", str(clone), "checkout", "-q", "--detach"], check=True, env=env)
    err = refused(OWN_EDIT, capsys)
    assert "detached HEAD" in err and ran(own) is None


@runs_gh
@walks
@pytest.mark.parametrize("role", ["coder", "reviewer", None])
def test_with_the_lead_record_but_no_manager_role_the_edit_is_the_agents_own(
    lead: dict[str, Any], role: str | None, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """The runner writes the lead record per repository, so a coder beside the lead holds it
    too: without the role the edit is the agent's own, and another branch's pull request is
    refused, with the reason the lead's edit does not apply."""
    monkeypatch.setattr(report, "_hub_role", lambda *_: role)
    reads: Path = lead["reads"]
    own_gh(Path(lead["gh"]), lead["log"], reads)
    (lead["clone"] / "body.md").write_text("b\n")
    (reads / "pull.json").write_text(json.dumps(pull(ref="agent-h/another-change")))
    err = refused(OWN_EDIT, capsys)
    assert "edit only your own pull request" in err and "manager or built on it" in err
    assert ran(lead) is None
    (reads / "pull.json").write_text(json.dumps(pull()))
    assert cli.main(OWN_EDIT) == 0
    call = ran(lead)
    assert call is not None and json.loads(call["stdin"]) == {"body": "b\n"}


@runs_gh
@walks
def test_the_lead_s_edit_is_unchanged(lead: dict[str, Any]) -> None:
    """A placed lead (the record and the role manager) edits any pull request of the pinned
    repository as before: title and body, `--body` or `--body-file`, no read of the pull
    request's head, and the footer lines dropped, not refused."""
    (lead["clone"] / "body.md").write_text("Text.\nCo-Authored-By: Someone <a@example.org>\n")
    assert cli.main(["gh", "pr", "edit", "2045", "--title", "t", "--body-file", "body.md"]) == 0
    call = ran(lead)
    assert call is not None and call["argv"] == edit_patch("2045")
    assert json.loads(call["stdin"]) == {"title": "t", "body": "Text.\n"}
    assert merge_reads(lead) == [] and ROLE_READS == ["read"]


# The forge kind (tsk-hbe2rrx3h2ja, docs/design/gitlab-agent-side.md gap 3): a GitHub record is
# the two lines it always was; a GitLab one has a first line `gitlab`, three lines; anything else
# is "not one it writes", a first line `github` included. `gh_lead` stays `lead` on every forge.


def test_a_github_pull_requests_record_is_the_two_lines_it_always_was(
    placed: dict[str, Any],
) -> None:
    gh = Path(placed["gh"])
    assert placed["record"].read_text() == f"{REPOSITORY}\n{gh.parent}\n"
    repository, found = ghpr.granted(placed["clone"])
    # On Windows gh is found by its PATHEXT suffix as listed there (`gh.EXE`), so the name is
    # compared as the system compares file names.
    assert repository == REPOSITORY
    assert os.path.normcase(Path(found).name) == os.path.normcase(gh.name)


def test_a_pull_requests_record_of_kind_gitlab_is_refused_before_gh_runs(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text(f"gitlab\ngitlab.com/g/p\n{Path(placed['gh']).parent}\n")
    err = refused(["gh", "pr", "list"], capsys)
    assert "maity gh works on GitHub only" in err
    assert "(gitlab.com/g/p) as gitlab" in err and "maity has no gitlab commands yet" in err
    assert ran(placed) is None


def test_a_gitlab_record_with_an_empty_path_line_is_gitlab_s_too(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The PATH line may be empty in the GitLab form; it is still three lines."""
    placed["record"].write_text("gitlab\ngitlab.com/g/p\n\n")
    err = refused(["gh", "pr", "list"], capsys)
    assert "maity gh works on GitHub only" in err and ran(placed) is None


@pytest.mark.parametrize(
    "content",
    [
        f"github\n{REPOSITORY}\n/bin\n",  # `github` is never a first line
        "github\n",
        "gitlab\n",
        "gitlab\ngitlab.com/g/p\n",  # two lines: GitHub's form, and no repository first
        "gitlab\ngitlab.com/g/p\n/bin\nmore\n",
        "GitLab\ngitlab.com/g/p\n/bin\n",  # exactly `gitlab`
        " gitlab\ngitlab.com/g/p\n/bin\n",
        "bitbucket\nbitbucket.org/o/n\n/bin\n",
    ],
)
def test_any_other_record_is_not_one_the_runner_writes(
    placed: dict[str, Any], content: str, capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text(content)
    err = refused(["gh", "pr", "list"], capsys)
    assert f"the runner's record {ghpr.PULL_REQUESTS} is not one it writes" in err
    assert ran(placed) is None


def test_the_kind_is_gitlab_only_for_three_lines_with_the_first_exactly_gitlab() -> None:
    assert ghpr.record_kind([REPOSITORY, "/bin"]) == (ghpr.GITHUB, [REPOSITORY, "/bin"])
    assert ghpr.record_kind(["gitlab", "g.com/g/p", ""]) == (ghpr.GITLAB, ["g.com/g/p", ""])
    assert ghpr.record_kind(["github", REPOSITORY, "/bin"])[0] == ghpr.GITHUB  # then refused
    assert ghpr.record_kind(["gitlab", "x"]) == (ghpr.GITHUB, ["gitlab", "x"])
    assert ghpr.record_kind([]) == (ghpr.GITHUB, [])


# An older maity's `ghpr.REPOSITORY`, the pattern its reader checked the repository line with.
OLDER_REPOSITORY = re.compile(r"[a-z0-9.-]+(?:/[A-Za-z0-9_.-]+){2,22}")


def _older_maity_takes(record: str, lead: bytes | None = None) -> bool:
    """main's checks before the forge kind, verbatim (ghpr.granted and lead_granted at
    61163c42): exactly two lines, the first a repository; the lead record exactly LEAD_RECORD."""
    lines = record.splitlines()
    if len(lines) != 2 or not OLDER_REPOSITORY.fullmatch(lines[0]):
        return False
    return lead is None or lead == ("lead" + os.linesep).encode("ascii")


def test_an_older_maity_takes_the_new_runners_github_records_and_refuses_its_gitlab_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_runner import adapters, config

    # An absolute directory on every system: the runner records only PATH's absolute entries
    # (proc.search_path), and `/usr/bin` has no drive, so is none on Windows from Python 3.13.
    bin_dir = str(tmp_path / "bin")
    monkeypatch.setenv("PATH", bin_dir)
    harness = config.Harness("claude-code", ("interactive",), "interactive", ("opus",))
    lead = config.RepositoryGrant(pull_requests=True, lead=True)

    def records(repository: str, forge: str) -> tuple[str, str, str]:
        ctx = adapters.Context(
            placement={"id": "plc-0003", "workspace": {"repository": repository}},
            harness=harness, binary="/usr/bin/claude", clone=tmp_path / "c",
            agent_dir=tmp_path / "a", grant=lead, restart=config.Restart(), forge=forge,
        )  # fmt: skip
        return (adapters.pull_requests_record(ctx), adapters.push_record(ctx),
                adapters.lead_record(ctx))  # fmt: skip

    pulls, push, lead_text = records(f"https://{REPOSITORY}.git", ghpr.GITHUB)
    assert pulls == push == f"{REPOSITORY}\n{bin_dir}\n"  # byte for byte as before
    assert lead_text == "lead\n"
    assert _older_maity_takes(pulls) and _older_maity_takes(push)
    lead_bytes = lead_text.replace("\n", os.linesep).encode("ascii")  # the runner's text write
    assert _older_maity_takes(pulls, lead_bytes)
    pulls, push, lead_text = records("https://gitlab.com/g/p", ghpr.GITLAB)
    assert pulls == push == f"gitlab\ngitlab.com/g/p\n{bin_dir}\n"
    assert lead_text == "lead\n"
    assert not _older_maity_takes(pulls) and not _older_maity_takes(push)


# --- the merge queue: pr enqueue and pr dequeue (cli/context/runner.md bdc874e6) --------------

NODE_ID = "PR_kwDOAbCd1234"
SUBJECT = "ci: the merge queue (tsk-x)"
QUEUE_KINDS = {
    ghpr.QUEUE_STATE_QUERY: "state",
    ghpr.QUEUE_METHOD_QUERY: "method",
    ghpr.ENQUEUE_MUTATION: "enqueue",
    ghpr.DEQUEUE_MUTATION: "dequeue",
}
ENQUEUE = ["gh", "pr", "enqueue", "2045", "--match-head-commit", SHA, "--subject", SUBJECT]
ENTRY = {"position": 3, "state": "QUEUED"}
KEPT = "Card tsk-x.\n\nSays co-authored-by: in a sentence, which stays.\n"
AUTHOR = (
    "the squash's author (verify on first use): login maity-agents, name Maity Agents, "
    "email (not public), no-reply address 4242+maity-agents@users.noreply.github.com"
)
AFTER_PATCH = ["state", "method", "patch", "state"]


def enqueue_argv(
    *rest: str, number: str = "2045", head: str = SHA, subject: str = "s"
) -> list[str]:
    return ["gh", "pr", "enqueue", number, "--match-head-commit", head, "--subject", subject, *rest]


def state_answer(repo: dict[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    """`QUEUE_STATE_QUERY`'s answer in the shape GitHub's GraphQL API gives through `gh api
    graphql`: a pull request of a repository that allows squash merging only, its base with a
    queue, not in it, at SHA, written by a user account with a private email."""
    author = {"__typename": "User", "login": "maity-agents", "name": "Maity Agents", "email": "",
              "databaseId": 4242}  # fmt: skip
    pr = {"id": NODE_ID, "number": 2045, "title": "the old title", "baseRefName": "main",
          "headRefOid": SHA, "isMergeQueueEnabled": True, "isInMergeQueue": False,
          "author": author, **fields}  # fmt: skip
    repository = {"squashMergeAllowed": True, "mergeCommitAllowed": False,
                  "rebaseMergeAllowed": False, **(repo or {}), "pullRequest": pr}  # fmt: skip
    return {"data": {"repository": repository}}


def method_answer(method: Any = "SQUASH") -> dict[str, Any]:
    return {"data": {"repository": {"mergeQueue": {"configuration": {"mergeMethod": method}}}}}


def queue_gh(gh: Path, reads: Path) -> None:
    """A gh that names each call by its kind (the GraphQL document it sends, or the PATCH),
    writes kind, argv and stdin to `reads/calls` one JSON object a line, and answers from
    `reads/<kind>.<n>.json` for the n-th call of that kind, else `reads/<kind>.json`; with
    neither it fails as GitHub's API does when it is down."""
    gh.write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"reads = {str(reads)!r}\nkinds = {QUEUE_KINDS!r}\n"
        "argv = sys.argv[1:]\n"
        "stdin = sys.stdin.read()\n"
        "if argv[:2] == ['api', 'graphql']:\n"
        "    sent = next((a[len('query='):] for a in argv if a.startswith('query=')), '')\n"
        "    kind = kinds.get(sent, 'unknown')\n"
        "elif '--method=PATCH' in argv:\n"
        "    kind = 'patch'\n"
        "else:\n"
        "    kind = 'other'\n"
        "calls = os.path.join(reads, 'calls')\n"
        "open(calls, 'a').write(json.dumps({'kind': kind, 'argv': argv, 'stdin': stdin}) + '\\n')\n"
        "n = sum(json.loads(line)['kind'] == kind for line in open(calls))\n"
        "for name in (f'{kind}.{n}.json', f'{kind}.json'):\n"
        "    if os.path.exists(os.path.join(reads, name)):\n"
        "        sys.stdout.write(open(os.path.join(reads, name)).read())\n"
        "        sys.exit(0)\n"
        "sys.stderr.write('HTTP 502: Bad Gateway\\n')\n"
        "sys.exit(1)\n"
    )
    gh.chmod(0o755)


@pytest.fixture
def queued(lead: dict[str, Any]) -> dict[str, Any]:
    """`lead` with a gh for the merge queue: the state, the queue's method SQUASH, the PATCH's
    answer, the state again with the title set, and the enqueue's answer."""
    reads: Path = lead["reads"]
    for name, answer in (
        ("state", state_answer()),
        ("state.2", state_answer(title=SUBJECT)),
        ("method", method_answer()),
        ("patch", {"number": 2045, "html_url": "https://github.com/o/n/pull/2045"}),
        ("enqueue", {"data": {"enqueuePullRequest": {"mergeQueueEntry": ENTRY}}}),
        ("dequeue", {"data": {"dequeuePullRequest": {"mergeQueueEntry": {"state": "DEQUEUED"}}}}),
    ):
        (reads / f"{name}.json").write_text(json.dumps(answer))
    queue_gh(Path(lead["gh"]), reads)
    return lead


def queue_calls(queued: dict[str, Any]) -> list[dict[str, Any]]:
    calls = queued["reads"] / "calls"
    return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []


def kinds(queued: dict[str, Any]) -> list[str]:
    return [call["kind"] for call in queue_calls(queued)]


@runs_gh
@walks
def test_enqueue_sets_the_title_and_body_then_enqueues_the_approved_head(
    queued: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The order the lead relies on: the state read and the checks, the queue's method, the
    PATCH of the title and body (the footer left out, as the merge leaves it out), the state
    read again, the squash's author and subject printed, and only then the enqueue, which names
    the approved head as the expected one."""
    body = (
        KEPT + "Co-Authored-By: Someone <a@example.org>\n"
        "\U0001f916 Generated with [A Tool](https://example.org/tool)\n"
    )
    (queued["clone"] / "body.md").write_text(body)
    assert cli.main([*ENQUEUE, "--body-file", "body.md"]) == 0
    calls = queue_calls(queued)
    assert [c["kind"] for c in calls] == ["state", "method", "patch", "state", "enqueue"]
    assert calls[0]["argv"] == [
        "api", "graphql", "--hostname=github.com", "-f", f"query={ghpr.QUEUE_STATE_QUERY}",
        "-f", "owner=oliver-zehentleitner", "-f", "name=maity", "-F", "number=2045",
    ]  # fmt: skip
    assert calls[1]["argv"][-2:] == ["-f", "branch=main"]
    assert calls[2]["argv"] == edit_patch("2045")
    assert json.loads(calls[2]["stdin"]) == {"title": SUBJECT, "body": KEPT}
    assert calls[4]["argv"] == [
        "api", "graphql", "--hostname=github.com", "-f", f"query={ghpr.ENQUEUE_MUTATION}",
        "-f", f"id={NODE_ID}", "-f", f"head={SHA}",
    ]  # fmt: skip
    out, err = capsys.readouterr()
    assert "left out 2 footer line(s)" in err
    assert "the merge queue's configuration says SQUASH" in out
    assert AUTHOR in out
    assert f"the squash's subject (verify on first use): {SUBJECT} (#2045)" in out
    assert out.index("squash's author") < out.index("enqueued pull request #2045")
    done = f"enqueued pull request #2045 at {SHA} into the merge queue of main: position 3, QUEUED"
    assert done in out
    assert ROLE_READS == ["read"]


@runs_gh
@pytest.mark.parametrize(
    ("answers", "says", "calls"),
    [
        ({"state": state_answer(isMergeQueueEnabled=False)},
         "has no merge queue: merge it with maity gh pr merge", ["state"]),
        ({"state": state_answer(isInMergeQueue=True)}, "in the merge queue already", ["state"]),
        ({"state": state_answer(headRefOid="0" * 40)}, "(it moved): nothing queued", ["state"]),
        ({"method": method_answer("MERGE")}, "merges by MERGE, not by squash",
         ["state", "method"]),
        ({"method": method_answer("REBASE")}, "merges by REBASE, not by squash",
         ["state", "method"]),
        # GitHub does not say the method, and the repository allows another one
        ({"method": None, "state": state_answer({"mergeCommitAllowed": True})},
         "allows other merge methods than squash", ["state", "method"]),
        ({"method": {"errors": [{"message": "Field 'mergeQueue' doesn't exist"}]},
          "state": state_answer({"rebaseMergeAllowed": True})},
         "allows other merge methods than squash", ["state", "method"]),
        # the state cannot be read, or is not the shape it takes
        ({"state": None}, "could not be read: nothing queued", ["state"]),
        ({"state": {**state_answer(), "errors": [{"message": "x"}]}}, "could not be read",
         ["state"]),
        ({"state": state_answer(number=2046)}, "could not be read", ["state"]),
        ({"state": state_answer(number=True)}, "could not be read", ["state"]),
        ({"state": state_answer(isMergeQueueEnabled="true")}, "could not be read", ["state"]),
        ({"state": state_answer(id="")}, "could not be read", ["state"]),
        ({"state": state_answer({"squashMergeAllowed": None})}, "could not be read", ["state"]),
        ({"state": state_answer(author=None)}, "could not be read", ["state"]),
        ({"state": state_answer(author={"__typename": "User", "login": ""})},
         "the author of pull request 2045", ["state"]),
        ({"state": state_answer(author={"__typename": "User", "login": "x", "databaseId": "7"})},
         "the author of pull request 2045", ["state"]),
        # after the PATCH: the head moved, or the title is not the subject
        ({"state.2": state_answer(title=SUBJECT, headRefOid="0" * 40)}, "moved to " + "0" * 40,
         AFTER_PATCH),
        ({"state.2": state_answer()}, "is not as set", AFTER_PATCH),
        ({"state.2": state_answer(title=SUBJECT, isInMergeQueue=True)}, "is not as set",
         AFTER_PATCH),
    ],
)  # fmt: skip
def test_enqueue_refuses_and_never_enqueues(
    queued: dict[str, Any], answers: dict[str, Any], says: str, calls: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    for name, answer in answers.items():
        path = queued["reads"] / f"{name}.json"
        if answer is None:
            path.unlink()
        else:
            path.write_text(json.dumps(answer))
    err = refused([*ENQUEUE, "--body", "b"], capsys)
    assert says in err
    assert kinds(queued) == calls and "enqueue" not in kinds(queued)


@runs_gh
def test_without_the_queues_method_a_squash_only_repository_is_the_check(
    queued: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """GitHub may not give the queue's configuration (a field it does not have, or no right to
    read it): the repository allowing squash merging only is then the check, and the lead is
    told which check was used."""
    no_queue = {"data": {"repository": {"mergeQueue": None}}}
    (queued["reads"] / "method.json").write_text(json.dumps(no_queue))
    assert cli.main([*ENQUEUE, "--body", "b"]) == 0
    out = capsys.readouterr().out
    assert "did not say the merge queue's method; the repository allows squash merging only" in out
    assert kinds(queued) == ["state", "method", "patch", "state", "enqueue"]


@runs_gh
def test_a_bot_authors_squash_names_its_bot_address(
    queued: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    bot = {"__typename": "Bot", "login": "dependabot", "databaseId": 49699333}
    reads = queued["reads"]
    (reads / "state.json").write_text(json.dumps(state_answer(author=bot)))
    (reads / "state.2.json").write_text(json.dumps(state_answer(author=bot, title=SUBJECT)))
    assert cli.main([*ENQUEUE, "--body", "b"]) == 0
    out = capsys.readouterr().out
    assert (
        "login dependabot[bot], name (none), email (not public), no-reply address "
        "49699333+dependabot[bot]@users.noreply.github.com"
    ) in out


@runs_gh
def test_a_failed_patch_enqueues_nothing(
    queued: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (queued["reads"] / "patch.json").unlink()
    assert cli.main([*ENQUEUE, "--body", "b"]) == 1
    assert "were not set; nothing queued" in capsys.readouterr().err
    assert kinds(queued) == ["state", "method", "patch"]


@runs_gh
@pytest.mark.parametrize(
    "answer", [None, {"errors": [{"message": "Head sha didn't match expected head oid"}]},
               {"data": {"enqueuePullRequest": None}}],
)  # fmt: skip
def test_an_enqueue_github_does_not_confirm_says_so(
    queued: dict[str, Any], answer: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    path = queued["reads"] / "enqueue.json"
    if answer is None:
        path.unlink()
    else:
        path.write_text(json.dumps(answer))
    assert cli.main([*ENQUEUE, "--body", "b"]) == 1
    assert "did not confirm #2045 in the merge queue" in capsys.readouterr().err


@walks
@pytest.mark.parametrize(
    ("make", "says"),
    [
        (lambda clone: (clone / "body.md").write_bytes(b"\xff\xfe not text"), "not UTF-8"),
        (lambda clone: (clone / "body.md").write_bytes(b"x" * (ghpr.BODY_MAX + 1)), "body.md"),
        (lambda clone: (clone / "body.md").symlink_to(clone.parent / "outside.md"), "body.md"),
    ],
)
def test_enqueue_takes_the_body_through_the_merges_checks_before_gh_runs(
    queued: dict[str, Any], make: Any, says: str, capsys: pytest.CaptureFixture[str]
) -> None:
    (queued["clone"].parent / "outside.md").write_text("outside")
    make(queued["clone"])
    err = refused([*ENQUEUE, "--body-file", "body.md"], capsys)
    assert says in err and kinds(queued) == []


@pytest.mark.parametrize(
    "argv",
    [
        [*ENQUEUE, "--body", "b", "--auto"],
        [*ENQUEUE, "--body", "b", "--jump"],
        [*ENQUEUE, "--body", "b", "--squash"],
        [*ENQUEUE, "--body", "b", "-R", "other/repo"],
        ["gh", "pr", "enqueue", "2045", "--subject", "s", "--body", "b"],  # no head named
        ["gh", "pr", "enqueue", "2045", "--match-head-commit", SHA, "--body", "b"],  # no subject
        enqueue_argv(),  # no body
        enqueue_argv("--body", "b", head=SHA[:8]),
        enqueue_argv("--body", "b", head=SHA.upper()),
        enqueue_argv("--body", "b", number="agent-x/branch"),
        enqueue_argv("--body", "b", subject="s\nx"),
        enqueue_argv("--body", "b", subject=" "),
        ["gh", "pr", "dequeue", "agent-x/branch"],
        ["gh", "pr", "dequeue", "2045", "--all"],
    ],
)  # fmt: skip
def test_the_queue_commands_take_only_their_shapes(
    queued: dict[str, Any], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    refused(argv, capsys)
    assert kinds(queued) == []


@pytest.mark.parametrize("argv", [[*ENQUEUE, "--body", "b"], ["gh", "pr", "dequeue", "2045"]])
@pytest.mark.parametrize("role", ["coder", "reviewer", None])
def test_the_queue_commands_are_the_leads(
    queued: dict[str, Any], argv: list[str], role: str | None, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.setattr(report, "_hub_role", lambda *_: role)
    err = refused(argv, capsys)
    assert "manager or built on it" in err and kinds(queued) == []


@pytest.mark.parametrize("argv", [[*ENQUEUE, "--body", "b"], ["gh", "pr", "dequeue", "2045"]])
def test_without_the_runners_lead_record_the_queue_commands_are_refused(
    queued: dict[str, Any], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    queued["lead_record"].unlink()
    err = refused(argv, capsys)
    assert "grants no lead commands" in err and kinds(queued) == [] and ROLE_READS == []


@runs_gh
def test_a_merge_on_a_branch_with_a_queue_names_enqueue(
    lead: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (lead["reads"] / "queue.json").write_text(json.dumps(queue_answer(isMergeQueueEnabled=True)))
    err = refused(["gh", "pr", "merge", "2045", "--match-head-commit", SHA, "--subject", "s",
                   "--body", "b"], capsys)  # fmt: skip
    assert "does not merge directly" in err and "maity gh pr enqueue" in err
    assert ran(lead) is None


@runs_gh
def test_dequeue_takes_a_queued_pull_request_out(
    queued: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (queued["reads"] / "state.json").write_text(json.dumps(state_answer(isInMergeQueue=True)))
    assert cli.main(["gh", "pr", "dequeue", "2045"]) == 0
    calls = queue_calls(queued)
    assert [c["kind"] for c in calls] == ["state", "dequeue"]
    assert calls[1]["argv"][-2:] == ["-f", f"id={NODE_ID}"]
    assert "took pull request #2045 out of the merge queue" in capsys.readouterr().out
    assert ROLE_READS == ["read"]


@runs_gh
def test_dequeue_refuses_a_pull_request_not_in_a_queue(
    queued: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    err = refused(["gh", "pr", "dequeue", "2045"], capsys)
    assert "is not in a merge queue" in err and kinds(queued) == ["state"]


def test_the_queue_documents_take_their_values_as_variables_only() -> None:
    """The documents are fixed text: the owner, the name, the number, the base, the node id and
    the head are GraphQL variables, never written into them."""
    assert "$number: Int!" in ghpr.QUEUE_STATE_QUERY
    assert "$branch: String!" in ghpr.QUEUE_METHOD_QUERY
    assert "expectedHeadOid: $head" in ghpr.ENQUEUE_MUTATION
    assert "$id: ID!" in ghpr.DEQUEUE_MUTATION
    for document in QUEUE_KINDS:
        assert "{" + "}" not in document and "2045" not in document and "main" not in document
