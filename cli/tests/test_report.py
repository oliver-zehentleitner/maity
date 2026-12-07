from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import fake_gh, git, posix

from maity import cli, gitfacts, proc
from maity import session as session_module

# Absolute: the fixtures' PATH holds git alone.
TOOLS = {"sh": shutil.which("sh") or "/bin/sh", "touch": shutil.which("touch") or "/usr/bin/touch"}


def pr_json(head: str, number: int = 12, state: str = "OPEN") -> str:
    return json.dumps(
        [{"number": number, "headRefOid": head, "state": state, "url": f"https://x/pull/{number}"}]
    )


def test_matching_state_has_no_mismatches(clone: Path) -> None:
    facts = gitfacts.collect(clone)
    assert facts.branch == "work"
    assert facts.remote_head == facts.head
    assert facts.pr is None
    assert facts.pr_unknown_reason == "gh is not installed"
    assert gitfacts.mismatches(facts) == []


def test_the_current_branch_is_the_branch_head_is_on_and_none_when_detached(clone: Path) -> None:
    """`gitfacts.current_branch`, which `maity gh` reads too (ghpr.current_branch): the
    branch by its own name also where a tag has the same name, and None on a detached HEAD."""
    assert gitfacts.current_branch(clone) == "work"
    git(clone, "tag", "work")
    assert gitfacts.current_branch(clone) == "work"  # `--short` would say `heads/work`
    git(clone, "switch", "--quiet", "--detach")
    assert gitfacts.current_branch(clone) is None


def test_unpushed_commit_is_refused(clone: Path) -> None:
    (clone / "a.txt").write_text("two\n")
    git(clone, "commit", "--quiet", "-am", "two")
    problems = gitfacts.mismatches(gitfacts.collect(clone))
    assert len(problems) == 1
    assert "push or pull" in problems[0]


def test_uncommitted_change_is_refused(clone: Path) -> None:
    (clone / "a.txt").write_text("dirty\n")
    assert any("uncommitted" in p for p in gitfacts.mismatches(gitfacts.collect(clone)))


def test_untracked_file_is_not_a_mismatch(clone: Path) -> None:
    (clone / "notes.txt").write_text("scratch\n")
    assert gitfacts.mismatches(gitfacts.collect(clone)) == []


def test_branch_without_upstream_is_refused_until_pushed(clone: Path) -> None:
    git(clone, "switch", "--quiet", "-c", "local-only")
    assert any("does not exist" in p for p in gitfacts.mismatches(gitfacts.collect(clone)))


def test_a_branch_pushed_without_an_upstream_reads_as_its_own_branch_on_origin(
    clone: Path,
) -> None:
    """Under the runner's sandbox `.git/config` cannot be written, so an agent pushes without
    `-u` and its branch never gets an upstream (the first runner test of 0.1.0a8): the report
    reads the branch of the same name on the remote a plain `git push` chooses."""
    git(clone, "switch", "--quiet", "-c", "local-only")
    (clone / "a.txt").write_text("two\n")
    git(clone, "commit", "--quiet", "-am", "two")
    git(clone, "push", "--quiet", "origin", "local-only")
    assert "branch.local-only." not in git(clone, "config", "--list")
    lock = clone / ".git" / "config.lock"
    lock.write_text("")  # what the sandbox leaves: nothing can write the configuration
    try:
        facts = gitfacts.collect(clone)
    finally:
        lock.unlink()
    assert (facts.remote, facts.remote_branch) == ("origin", "local-only")
    assert facts.remote_head == facts.head
    assert gitfacts.mismatches(facts) == []


def test_a_branch_without_an_upstream_uses_the_push_remote(clone: Path) -> None:
    origin = git(clone, "config", "--get", "remote.origin.url")
    git(clone, "remote", "add", "fork", origin)
    git(clone, "config", "remote.pushDefault", "fork")
    git(clone, "switch", "--quiet", "-c", "local-only")
    facts = gitfacts.collect(clone)
    assert (facts.remote, facts.remote_branch) == ("fork", "local-only")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("remote.origin.pushurl", "elsewhere"),
        ("remote.origin.push", "refs/heads/local-only:refs/heads/published"),
        ("url.elsewhere.pushInsteadOf", "https://"),
    ],
)
def test_a_push_that_may_go_elsewhere_is_not_read_without_an_upstream(
    clone: Path, key: str, value: str
) -> None:
    """The report reads the fetch URL and the branch's own name. A `pushurl`, a
    `pushInsteadOf` or a `push` refspec can send the push to another repository or name, so
    the pushed head would be checked against what was not pushed (review of #1663)."""
    git(clone, "switch", "--quiet", "-c", "local-only")
    git(clone, "push", "--quiet", "origin", "local-only")  # what the report would read
    git(clone, "config", key, value)
    facts = gitfacts.collect(clone)
    assert facts.remote is None
    assert any("no upstream" in p for p in gitfacts.mismatches(facts))


def test_a_branch_without_an_upstream_and_without_origin_has_no_upstream(clone: Path) -> None:
    git(clone, "remote", "rename", "origin", "elsewhere")
    git(clone, "switch", "--quiet", "-c", "local-only")
    facts = gitfacts.collect(clone)
    assert facts.remote is None
    assert any("no upstream" in p for p in gitfacts.mismatches(facts))


def test_branch_deleted_on_remote_is_refused(clone: Path) -> None:
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    assert any("does not exist" in p for p in gitfacts.mismatches(gitfacts.collect(clone)))


def test_a_remote_that_could_not_be_read_is_no_branch_to_push() -> None:
    """A failed `git ls-remote` says nothing about the branch (tsk-mfac5zscnkxs)."""
    facts = gitfacts.Facts(
        head="a" * 40, branch="work", remote="origin", remote_branch="work", remote_head=None,
        dirty=False, pr=None, remote_error="git ls-remote failed: proxy refused",
    )  # fmt: skip
    problems = gitfacts.mismatches(facts)
    assert problems == ["maity could not read origin/work (git ls-remote failed: proxy refused)"]
    assert not any("push it" in p for p in problems)


def test_a_refusal_of_maitys_git_at_the_lookup_is_raised_not_kept(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a lookup that ran and failed falls back to the probe; a refusal stays one."""
    real = proc.run

    def refusing(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if "ls-remote" in cmd:
            raise proc.ToolRefused("maity runs no git here: x")
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(proc, "run", refusing)
    with pytest.raises(gitfacts.FactsError, match="maity runs no git here") as raised:
        gitfacts.collect(clone)
    assert not isinstance(raised.value, gitfacts.RemoteUnread)


def test_a_timed_out_default_branch_read_leaves_the_branch_alone(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A branch that tracks origin/main, and no `refs/remotes/origin/HEAD` to say main is the
    default: `ls-remote --symref` is asked, and its timeout says nothing, so nothing changes
    and `collect` meets the unread remote with its fallback."""
    git(clone, "config", "branch.work.merge", "refs/heads/main")
    with contextlib.suppress(subprocess.CalledProcessError):
        git(clone, "update-ref", "-d", "refs/remotes/origin/HEAD")
    real = proc.run

    def timing_out(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if "--symref" in cmd:
            raise proc.ToolError("`git ls-remote --symref` did not answer within 30s")
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(proc, "run", timing_out)
    assert gitfacts.track_own_branch(clone) == gitfacts.Retrack()
    assert git(clone, "config", "--get", "branch.work.merge") == "refs/heads/main"


def test_a_refusal_at_the_default_branch_read_is_raised(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal of maity's git stays one at the default branch's read too."""
    git(clone, "config", "branch.work.merge", "refs/heads/main")
    with contextlib.suppress(subprocess.CalledProcessError):
        git(clone, "update-ref", "-d", "refs/remotes/origin/HEAD")
    real = proc.run

    def refusing(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if "--symref" in cmd:
            raise proc.ToolRefused("maity runs no git here: x")
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(proc, "run", refusing)
    with pytest.raises(gitfacts.FactsError, match="maity runs no git here") as raised:
        gitfacts.track_own_branch(clone)
    assert not isinstance(raised.value, gitfacts.RemoteUnread)


def test_a_branch_deleted_after_its_merge_reports_the_merged_head(
    clone: Path, bin_dir: Path
) -> None:
    head = git(clone, "rev-parse", "HEAD")
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    fake_gh(bin_dir, pr_json(head, state="MERGED"))
    facts = gitfacts.collect(clone)
    assert facts.branch_merged and facts.remote_head == head
    assert gitfacts.mismatches(facts) == []


@pytest.mark.parametrize(
    "state, other_head",
    [("OPEN", False), ("CLOSED", False), ("MERGED", True)],
)
def test_a_deleted_branch_without_a_matching_merge_is_refused(
    clone: Path, bin_dir: Path, state: str, other_head: bool
) -> None:
    head = git(clone, "rev-parse", "HEAD")
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    fake_gh(bin_dir, pr_json("0" * 40 if other_head else head, state=state))
    facts = gitfacts.collect(clone)
    assert not facts.branch_merged and facts.remote_head is None
    assert any("--no-code" in p for p in gitfacts.mismatches(facts))


def test_detached_head_is_refused(clone: Path) -> None:
    git(clone, "switch", "--quiet", "--detach")
    assert any("detached" in p for p in gitfacts.mismatches(gitfacts.collect(clone)))


def test_pr_head_matching_is_accepted(clone: Path, bin_dir: Path) -> None:
    fake_gh(bin_dir, pr_json(git(clone, "rev-parse", "HEAD")))
    facts = gitfacts.collect(clone)
    assert facts.pr is not None and facts.pr.number == 12
    assert gitfacts.mismatches(facts) == []


def test_pr_head_mismatch_is_refused(clone: Path, bin_dir: Path) -> None:
    fake_gh(bin_dir, pr_json("0" * 40))
    head = git(clone, "rev-parse", "HEAD")
    problems = gitfacts.mismatches(gitfacts.collect(clone))
    assert problems == [f"pull request #12 has head {'0' * 12}, local HEAD is at {head[:12]}"]


def test_another_fork_s_pull_request_of_the_same_branch_name_is_passed_over(
    clone: Path, bin_dir: Path
) -> None:
    """gh's `--head` matches the branch name alone: in the project's repository another fork's
    pull request from a `work` of its own comes back too, here first. The one whose head is
    the local HEAD is the report's (tsk-6yq56cm6k01j)."""
    head = git(clone, "rev-parse", "HEAD")
    rows = [
        {"number": 5, "headRefOid": "0" * 40, "state": "OPEN", "url": "https://x/pull/5"},
        {"number": 9, "headRefOid": head, "state": "OPEN", "url": "https://x/pull/9"},
    ]
    fake_gh(bin_dir, json.dumps(rows))
    facts = gitfacts.collect(clone)
    assert facts.pr is not None and facts.pr.number == 9
    assert gitfacts.mismatches(facts) == []


def test_no_pull_request_with_the_local_head_keeps_the_first_and_its_refusal(
    clone: Path, bin_dir: Path
) -> None:
    """None of them has the local HEAD: the first stands as before, and the report is refused
    over its other head rather than sent with a pull request that is not this work's."""
    rows = [
        {"number": 5, "headRefOid": "0" * 40, "state": "OPEN", "url": "https://x/pull/5"},
        {"number": 9, "headRefOid": "1" * 40, "state": "OPEN", "url": "https://x/pull/9"},
    ]
    fake_gh(bin_dir, json.dumps(rows))
    facts = gitfacts.collect(clone)
    assert facts.pr is not None and facts.pr.number == 5
    assert any("pull request #5 has head" in p for p in gitfacts.mismatches(facts))


def test_no_pr_for_branch(clone: Path, bin_dir: Path) -> None:
    fake_gh(bin_dir, "[]")
    facts = gitfacts.collect(clone)
    assert facts.pr is None and facts.pr_unknown_reason is None


def test_failing_gh_is_an_error_not_a_silent_none(clone: Path, bin_dir: Path) -> None:
    """The failure is kept, never read as "no pull request"; `report` raises it unless the
    card's linked pull request, read by the hub's probe, stands in (test_report_card.py)."""
    fake_gh(bin_dir, "", exit_code=1, stderr="authentication required")
    facts = gitfacts.collect(clone)
    assert facts.pr is None and facts.forge_error is not None
    assert "authentication required" in facts.forge_error


def test_report_command_refuses_with_exit_4(
    joined: Path, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_gh(bin_dir, pr_json("f" * 40, number=7))
    assert cli.main(["report", "--task", "T-1", "--summary", "s"]) == session_module.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "report refused" in err and "#7" in err


def test_remote_off_github_is_unknown_without_asking_gh(clone: Path, bin_dir: Path) -> None:
    fake_gh(bin_dir, "", exit_code=1, stderr="must not be called")
    gitlab = "git@gitlab.example:acme/widget.git"
    git(clone, "remote", "set-url", "origin", gitlab)
    git(clone, "config", "--add", f"url.{clone.parent / 'remote.git'}.insteadOf", gitlab)
    facts = gitfacts.collect(clone)
    assert facts.pr is None
    assert facts.pr_unknown_reason is not None and "gitlab.example" in facts.pr_unknown_reason
    assert gitfacts.mismatches(facts) == []


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://github.com/a/b", "github.com"),
        ("git@github.com:a/b.git", "github.com"),
        ("ssh://git@gitlab.example:2222/a/b", "gitlab.example"),
        ("/srv/git/b.git", None),
        ("C:\\Users\\a\\b.git", None if os.name == "nt" else "C"),
        ("C:/Users/a/b.git", None if os.name == "nt" else "C"),
        ("https:///a/b.git", None),
        ("host-alias:b.git", "host-alias"),
    ],
)
def test_remote_host(url: str, host: str | None) -> None:
    assert gitfacts.remote_host(url) == host


@posix
def test_a_failing_git_status_is_an_error_not_a_clean_tree(clone: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads an unreadable index")
    (clone / "a.txt").write_text("modified\n")
    index = clone / ".git" / "index"
    index.chmod(0)
    try:
        with pytest.raises(gitfacts.FactsError, match="git status failed"):
            gitfacts.collect(clone)
    finally:
        index.chmod(0o644)


def test_an_upstream_on_a_local_branch_is_no_upstream(clone: Path) -> None:
    git(clone, "branch", "--quiet", "base")
    git(clone, "switch", "--quiet", "-c", "feature", "--track", "base")
    facts = gitfacts.collect(clone)
    assert facts.remote is None and facts.upstream_set
    # A stacked branch is not read as its own branch on origin, and the advice is not a plain
    # push, which would leave it tracking the local branch (review of #1663).
    (problem,) = gitfacts.mismatches(facts)
    assert "not a branch on a remote" in problem and "git push" not in problem


def test_one_upstream_key_alone_is_an_upstream_and_no_fallback(clone: Path) -> None:
    git(clone, "switch", "--quiet", "-c", "local-only")
    git(clone, "push", "--quiet", "origin", "local-only")
    git(clone, "config", "branch.local-only.remote", "origin")  # no .merge
    facts = gitfacts.collect(clone)
    assert facts.remote_branch is None and facts.upstream_set
    assert any("not a branch on a remote" in p for p in gitfacts.mismatches(facts))


def test_the_branch_push_remote_wins_over_the_push_default(clone: Path) -> None:
    origin = git(clone, "config", "--get", "remote.origin.url")
    git(clone, "remote", "add", "fork", origin)
    git(clone, "remote", "add", "other", origin)
    git(clone, "config", "remote.pushDefault", "other")
    git(clone, "switch", "--quiet", "-c", "local-only")
    git(clone, "config", "branch.local-only.pushRemote", "fork")
    assert gitfacts.collect(clone).remote == "fork"


def test_a_push_remote_without_a_url_is_no_upstream(clone: Path) -> None:
    git(clone, "switch", "--quiet", "-c", "local-only")
    git(clone, "config", "branch.local-only.pushRemote", "nowhere")
    facts = gitfacts.collect(clone)
    assert facts.remote is None and not facts.upstream_set
    (problem,) = gitfacts.mismatches(facts)
    assert "push remote nowhere has no URL" in problem and "git push origin" not in problem


def test_a_derived_push_remote_git_would_read_as_an_option_is_refused(clone: Path) -> None:
    git(clone, "switch", "--quiet", "-c", "local-only")
    git(clone, "config", "branch.local-only.pushRemote", "-x")
    assert gitfacts.collect(clone).remote is None  # a dash is never asked about
    git(clone, "config", "branch.local-only.pushRemote", "origin")
    git(clone, "config", "--add", "remote.origin.url", "ext::sh -c touch% /tmp/x")
    with pytest.raises(gitfacts.FactsError, match="plain `git push` sends it"):
        gitfacts.collect(clone)


def test_detached_and_dirty_are_both_reported(clone: Path) -> None:
    git(clone, "switch", "--quiet", "--detach")
    (clone / "a.txt").write_text("dirty\n")
    problems = gitfacts.mismatches(gitfacts.collect(clone))
    assert any("uncommitted" in p for p in problems)
    assert any("detached" in p for p in problems)


def test_report_checks_the_join_before_asking_git_and_gh(
    clone: Path, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_gh(bin_dir, "", exit_code=1, stderr="must not be called")
    assert cli.main(["report", "--task", "T", "--summary", "s"]) == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert "maity join" in err and "must not be called" not in err


@posix
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("remote", "--upload-pack={touch} {marker}"),
        ("remote", "ext::{sh} -c {touch}% {marker}"),
        ("merge", "--upload-pack={touch} {marker}"),
        ("merge", "refs/tags/v1"),
    ],
)
def test_an_upstream_git_would_read_as_more_is_refused(clone: Path, key: str, value: str) -> None:
    marker = clone.parent / "ran"
    git(clone, "config", f"branch.work.{key}", value.format(marker=marker, **TOOLS))
    with pytest.raises(gitfacts.FactsError, match="upstream"):
        gitfacts.collect(clone)
    assert not marker.exists()


@posix
def test_a_remote_url_naming_a_helper_is_refused(clone: Path) -> None:
    marker = clone.parent / "ran"
    git(
        clone,
        "remote",
        "set-url",
        "origin",
        "ext::{sh} -c {touch}% {marker}".format(marker=marker, **TOOLS),
    )
    git(clone, "config", "protocol.ext.allow", "always")
    with pytest.raises(gitfacts.FactsError, match="upstream"):
        gitfacts.collect(clone)
    assert not marker.exists()


def test_an_upstream_pushed_to_a_url_still_reads(clone: Path) -> None:
    git(clone, "config", "branch.work.remote", str(clone.parent / "remote.git"))
    facts = gitfacts.collect(clone)
    assert facts.remote_head == facts.head


def test_pull_request_state_asks_gh_only_about_known_hosts(
    clone: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(bin_dir, '{"state": "OPEN"}')
    monkeypatch.delenv("GH_HOST", raising=False)
    assert gitfacts.pull_request_state(clone, "https://github.com/a/b/pull/1") == "open"
    assert gitfacts.pull_request_state(clone, "https://evil.example/a/b/pull/1") is None
    assert gitfacts.pull_request_state(clone, "http://github.com/a/b/pull/1") is None
    assert gitfacts.pull_request_state(clone, "--repo=x") is None
    monkeypatch.setenv("GH_HOST", "git.corp.example")
    assert gitfacts.pull_request_state(clone, "https://git.corp.example/a/b/pull/1") == "open"


@pytest.mark.parametrize("form", ["relative path", "host:path", "configured name"])
def test_every_upstream_git_push_u_stores_still_reads(clone: Path, form: str) -> None:
    remote = clone.parent / "remote.git"
    if form == "relative path":
        git(clone, "config", "branch.work.remote", "../remote.git")
    elif form == "host:path":
        git(clone, "config", f"url.{remote}.insteadOf", "forge-alias:widget.git")
        git(clone, "config", "branch.work.remote", "forge-alias:widget.git")
    else:
        git(clone, "remote", "add", "r\u00e9seau", str(remote))
        git(clone, "config", "branch.work.remote", "r\u00e9seau")
    facts = gitfacts.collect(clone)
    assert facts.remote_head == facts.head
    assert gitfacts.mismatches(facts) == []


def test_a_malformed_pull_request_url_is_not_asked_about(clone: Path, bin_dir: Path) -> None:
    fake_gh(bin_dir, '{"state": "OPEN"}')
    assert gitfacts.pull_request_state(clone, "https://[invalid/a/b/pull/1") is None


def test_an_empty_gh_host_names_no_host(
    clone: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(bin_dir, '{"state": "OPEN"}')
    monkeypatch.setenv("GH_HOST", "")
    assert gitfacts.gh_hosts() == {"github.com"}
    assert gitfacts.pull_request_state(clone, "https:///a/b/pull/1") is None
    git(clone, "remote", "set-url", "origin", str(clone.parent / "remote.git"))
    assert gitfacts.collect(clone).pr_unknown_reason is not None  # a path: gh is not asked


def test_a_windows_drive_path_upstream_passes_the_check(clone: Path) -> None:
    gitfacts._check_upstream(clone, "work", "C:\\Users\\a\\remote.git", "refs/heads/work")
    gitfacts._check_upstream(clone, "work", "C:/Users/a/remote.git", "refs/heads/work")


@posix
def test_every_configured_url_of_the_remote_is_checked(clone: Path) -> None:
    marker = clone.parent / "ran"
    helper = "ext::{sh} -c {touch}% {marker}".format(marker=marker, **TOOLS)
    git(clone, "config", "remote.origin.url", helper)
    git(clone, "config", "--add", "remote.origin.url", str(clone.parent / "remote.git"))
    with pytest.raises(gitfacts.FactsError, match="upstream"):
        gitfacts.collect(clone)
    assert not marker.exists()


@pytest.mark.parametrize(
    ("url", "named"), [("https:///a/b.git", "(no host)"), ("file:///srv/b.git", "(a local path)")]
)
def test_a_remote_url_without_a_host_is_named_so(
    clone: Path, bin_dir: Path, url: str, named: str
) -> None:
    fake_gh(bin_dir, "", exit_code=1, stderr="must not be called")  # found by proc.program
    git(clone, "remote", "set-url", "origin", url)
    reason = gitfacts._forge_unknown(clone, "origin")
    assert reason is not None and named in reason


# --- a branch cut from main tracks main (tsk-8qwmbw5xydpw) -----------------------------------


def _track_main(clone: Path, set_head: bool) -> None:
    """`work` as `git switch -c work origin/main` leaves it: its upstream is origin's main.
    With `set_head` the clone knows origin's default branch (`origin/HEAD`, as a clone of a
    repository with commits sets it); without, only the remote's HEAD says it."""
    git(clone, "push", "--quiet", "origin", "work:main")
    git(clone, "fetch", "--quiet", "origin")
    if set_head:
        git(clone, "remote", "set-head", "origin", "main")
    elif git(clone, "for-each-ref", "refs/remotes/origin/HEAD"):
        git(clone, "remote", "set-head", "origin", "--delete")  # a fetch of git 2.48+ sets it
    git(clone, "config", "branch.work.merge", "refs/heads/main")


@pytest.mark.parametrize("set_head", [True, False], ids=["origin-HEAD", "ls-remote"])
def test_a_branch_tracking_main_is_set_to_track_its_own_branch(clone: Path, set_head: bool) -> None:
    _track_main(clone, set_head)
    (clone / "a.txt").write_text("two\n")
    git(clone, "commit", "--quiet", "-am", "two")
    git(clone, "push", "--quiet", "origin", "work")  # pushed without -u: still tracks main
    assert git(clone, "config", "branch.work.merge") == "refs/heads/main"
    done = gitfacts.track_own_branch(clone)
    assert done.problem is None
    assert done.note == (
        "branch work tracked origin/main, the default branch; set branch.work.merge to "
        "refs/heads/work, its own branch on origin"
    )
    assert git(clone, "config", "branch.work.merge") == "refs/heads/work"
    assert git(clone, "config", "branch.work.remote") == "origin"
    facts = gitfacts.collect(clone)
    assert facts.remote_branch == "work" and facts.remote_head == facts.head
    assert gitfacts.mismatches(facts) == []


def test_a_branch_tracking_main_that_is_not_pushed_is_left_and_named(clone: Path) -> None:
    _track_main(clone, set_head=True)
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    done = gitfacts.track_own_branch(clone)
    assert done.note is None
    assert done.problem == (
        "branch work tracks origin/main, the default branch, and origin has no branch work; "
        "push it with `git push -u origin work`"
    )
    assert git(clone, "config", "branch.work.merge") == "refs/heads/main"


# --- an agent from outside: the fork route instead of "push it" (tsk-75y4f7hnsz13) -----------


def fork_route(remote: str, branch: str = "work") -> str:
    return (
        "an agent from outside the project usually cannot push to its repository: if "
        f"{remote} is the project's, push to your fork (`gh repo fork --remote --remote-name "
        f"fork`; `git push -u -- fork {branch}`), open the pull request against the project, "
        f"then run `maity report` again; if {remote} is your fork, push there "
        f"(`git push -u -- {remote} {branch}`)"
    )


def test_git_takes_the_push_the_fork_route_names(clone: Path) -> None:
    """The form the refusal prints, `--` before the remote, is one git accepts and sets the
    upstream with (A3000)."""
    git(clone, "switch", "--quiet", "-c", "named")
    git(clone, "push", "--quiet", "-u", "--", "origin", "named")
    assert git(clone, "config", "branch.named.remote") == "origin"
    assert git(clone, "config", "branch.named.merge") == "refs/heads/named"


@pytest.mark.parametrize(
    ("branch", "remote", "name", "target"),
    [
        ("work;$(id)", "origin", "'work;$(id)'", "origin"),  # shell metacharacters: quoted
        ("-work", "origin", "-work", "origin"),  # an option's look: `--` keeps it a branch
        ("work", "-fork", "work", "-fork"),  # and a remote, `--` before it
        ("work", "my fork", "work", "'my fork'"),
        ("work\nnext", "origin", "'work\\nnext'", "origin"),  # one line
    ],
)
def test_the_fork_route_quotes_what_it_hands_to_the_shell(
    branch: str, remote: str, name: str, target: str
) -> None:
    """A3001: the commands are for pasting, so the branch and the remote are quoted for the
    shell, the options end with `--`, and every value is printed cleaned on one line."""
    text = gitfacts.fork_route(branch, remote)
    assert f"`git push -u -- fork {name}`" in text
    assert f"`git push -u -- {target} {name}`" in text
    assert "\n" not in text


def test_the_fork_route_shows_a_remote_url_without_its_credentials() -> None:
    text = gitfacts.fork_route("work", "https://user:token@github.com/someone/widget")
    assert "token" not in text
    assert "if https://github.com/someone/widget is the project's" in text


@pytest.mark.parametrize(
    "answer",
    [
        '{"parent": {"name": "widget?x=1", "owner": {"login": "acme"}}}',  # a query
        '{"parent": {"name": "widget#top", "owner": {"login": "acme"}}}',  # a fragment
        '{"parent": {"name": "wid get", "owner": {"login": "acme"}}}',  # whitespace
        '{"parent": {"name": "widget\\u001b[2J", "owner": {"login": "acme"}}}',  # control
        '{"parent": {"name": "..", "owner": {"login": "acme"}}}',
        '{"parent": {"name": "widget", "owner": {"login": "acme/x"}}}',  # a further segment
        '{"parent": {"name": "", "owner": {"login": "acme"}}}',
        '{"parent": {"name": 7, "owner": {"login": "acme"}}}',
        '{"parent": "acme/widget"}',
        "[]",
    ],
)
def test_a_parent_that_is_no_repository_is_refused(clone: Path, bin_dir: Path, answer: str) -> None:
    """A3001: the parent gh names goes to gh as `--repo` and into messages only as an owner and
    a name of the characters a repository path has."""
    fake_gh(bin_dir, answer)
    with pytest.raises(gitfacts.FactsError, match="unexpected"):
        gitfacts._parent_repository(clone, "https://github.com/someone/widget")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ('{"parent": {"name": "widget", "owner": {"login": "acme"}}}', "github.com/acme/widget"),
        ('{"parent": null}', None),
    ],
)
def test_the_parent_of_a_fork_is_read_from_gh(
    clone: Path, bin_dir: Path, answer: str, expected: str | None
) -> None:
    fake_gh(bin_dir, answer)
    assert gitfacts._parent_repository(clone, "https://github.com/someone/widget") == expected


def _logging_gh(bin_dir: Path, stdout: str) -> Path:
    """A gh that answers every call with `stdout` and logs its arguments; returns the log."""
    if sys.platform == "win32":
        pytest.skip("Windows starts only an .exe by a bare name, and this gh is a shell script")
    assert "'" not in stdout
    log = bin_dir / "gh.log"
    script = bin_dir / "gh"
    script.write_text(f"#!/bin/sh\necho \"$*\" >> \"{log}\"\nprintf '%s\\n' '{stdout}'\n")
    script.chmod(0o755)
    return log


def test_with_two_urls_the_parent_is_asked_of_the_first_as_ls_remote_reads(
    clone: Path, bin_dir: Path
) -> None:
    """A3000: `ls-remote` reads a remote's first URL, so the branch head the report compares
    is that repository's; the parent is asked about the same one, never the last URL."""
    git(clone, "config", "--add", "remote.origin.url", "https://github.com/other/thing")
    log = _logging_gh(bin_dir, '{"parent": null}')
    assert gitfacts._parent_repository(clone, "origin") is None
    assert log.read_text().splitlines() == ["repo view github.com/acme/widget --json parent"]
    facts = gitfacts.collect(clone, None, outside=True)  # the whole report path, too
    assert facts.remote_head == facts.head
    assert "repo view github.com/acme/widget --json parent" in log.read_text().splitlines()
    assert all("other/thing" not in call for call in log.read_text().splitlines())


@pytest.mark.parametrize(
    ("second", "first_host", "askable"),
    [
        ("https://gitlab.com/other/thing", None, True),  # first on GitHub: gh is asked
        (None, "gitlab.com", False),  # first off GitHub, the last on it: gh is not asked
    ],
)
def test_with_two_urls_the_forge_is_told_from_the_first(
    clone: Path, bin_dir: Path, second: str | None, first_host: str | None, askable: bool
) -> None:
    """A3000: whether gh can be asked is read from the URL `ls-remote` reads, the first."""
    fake_gh(bin_dir, "[]")
    if second is not None:
        git(clone, "config", "--add", "remote.origin.url", second)
    else:
        github = git(clone, "config", "--get", "remote.origin.url")
        git(clone, "config", "remote.origin.url", "https://gitlab.com/other/thing")
        git(clone, "config", "--add", "remote.origin.url", github)
    unknown = gitfacts._forge_unknown(clone, "origin")
    assert (unknown is None) is askable
    if first_host is not None:
        assert unknown is not None and first_host in unknown


def test_a_remote_off_the_gh_hosts_is_not_asked_for_a_parent(clone: Path, bin_dir: Path) -> None:
    fake_gh(bin_dir, "", exit_code=1, stderr="must not be called")
    assert gitfacts._parent_repository(clone, "/srv/git/widget.git") is None  # a local path
    assert gitfacts._parent_repository(clone, "https://gitlab.com/someone/widget") is None


def test_an_outsider_s_branch_missing_on_the_remote_names_the_fork_route(clone: Path) -> None:
    """An outsider's resume names no repository (§2.3): whether origin is the project or its
    fork, maity cannot tell, so the refusal says what to do in both cases."""
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    facts = gitfacts.collect(clone, None, outside=True)
    assert gitfacts.mismatches(facts, outside=True) == [
        f"branch work does not exist on origin; {fork_route('origin')}. If it was deleted after "
        "its pull request was merged, report from the merged head; a result that is not code "
        "is reported with --no-code"
    ]
    # A member keeps the text it had.
    (member,) = gitfacts.mismatches(facts)
    assert member.startswith("branch work does not exist on origin; push it.")


def test_an_outsider_s_branch_tracking_main_names_the_fork_route(clone: Path) -> None:
    _track_main(clone, set_head=True)
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    done = gitfacts.track_own_branch(clone, outside=True)
    assert done.problem == (
        "branch work tracks origin/main, the default branch, and origin has no branch work; "
        f"{fork_route('origin')}"
    )
    member = gitfacts.track_own_branch(clone)
    assert member.problem is not None and member.problem.endswith(
        "push it with `git push -u origin work`"
    )
    assert git(clone, "config", "branch.work.merge") == "refs/heads/main"


def test_an_upstream_other_than_the_default_branch_is_left_as_it_is(clone: Path) -> None:
    """A stacked branch that tracks the branch below it, say: not main, not touched."""
    _track_main(clone, set_head=True)
    git(clone, "push", "--quiet", "origin", "work:base")
    git(clone, "config", "branch.work.merge", "refs/heads/base")
    assert gitfacts.track_own_branch(clone) == gitfacts.Retrack()
    assert git(clone, "config", "branch.work.merge") == "refs/heads/base"


def test_the_default_branch_itself_and_its_own_upstream_are_left(clone: Path) -> None:
    _track_main(clone, set_head=True)
    git(clone, "switch", "--quiet", "-c", "main", "--track", "origin/main")
    assert gitfacts.track_own_branch(clone) == gitfacts.Retrack()
    assert git(clone, "config", "branch.main.merge") == "refs/heads/main"
    git(clone, "switch", "--quiet", "work")
    git(clone, "config", "branch.work.merge", "refs/heads/work")
    assert gitfacts.track_own_branch(clone) == gitfacts.Retrack()


def test_a_tag_named_like_the_branch_does_not_change_whose_key_is_set(clone: Path) -> None:
    """`symbolic-ref --short` gives `heads/work` next to a tag `work`; the key is still work's."""
    _track_main(clone, set_head=True)
    git(clone, "tag", "work")
    git(clone, "update-ref", "refs/heads/heads/work", "HEAD")  # `git branch` refuses the name
    git(clone, "config", "branch.heads/work.remote", "origin")
    git(clone, "config", "branch.heads/work.merge", "refs/heads/main")
    git(clone, "push", "--quiet", "origin", "refs/heads/heads/work:refs/heads/heads/work")
    assert git(clone, "symbolic-ref", "--quiet", "--short", "HEAD") == "heads/work"
    done = gitfacts.track_own_branch(clone)
    assert done.problem is None and done.note is not None and "branch.work.merge" in done.note
    assert git(clone, "config", "branch.work.merge") == "refs/heads/work"
    assert git(clone, "config", "branch.heads/work.merge") == "refs/heads/main"
    assert gitfacts.collect(clone).branch == "work"


def test_a_remote_branch_whose_name_only_ends_in_the_branch_is_not_the_branch(
    clone: Path,
) -> None:
    """`ls-remote` takes `refs/heads/work` as a suffix and also lists
    `refs/heads/x/refs/heads/work`; that branch is not work, for the retrack or the facts."""
    _track_main(clone, set_head=True)
    git(clone, "push", "--quiet", "origin", "work:refs/heads/x/refs/heads/work")
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    assert git(clone, "ls-remote", "--heads", "--", "origin", "refs/heads/work")  # the suffix
    done = gitfacts.track_own_branch(clone)
    assert done.note is None and done.problem is not None and "has no branch work" in done.problem
    assert git(clone, "config", "branch.work.merge") == "refs/heads/main"
    git(clone, "config", "branch.work.merge", "refs/heads/work")
    facts = gitfacts.collect(clone)
    assert facts.remote_branch == "work" and facts.remote_head is None
    assert any("does not exist" in p for p in gitfacts.mismatches(facts))


def _recording(
    calls: list[tuple[str, ...]], real: Callable[..., str | None]
) -> Callable[..., str | None]:
    """`real` (gitfacts' `_git` or `_git_required`), noting each call's arguments in `calls`."""

    def record(cwd: Path, *args: str) -> str | None:
        calls.append(args)
        return real(cwd, *args)

    return record


@posix
@pytest.mark.parametrize("set_head", [True, False], ids=["origin-HEAD", "ls-remote"])
def test_the_upstream_is_checked_before_the_retrack_asks_the_remote(
    clone: Path, monkeypatch: pytest.MonkeyPatch, set_head: bool
) -> None:
    """A second URL naming a helper: `ls-remote` would use the first, valid one and the retrack
    would go through; the check refuses before any question to the remote, nothing is set.
    Every git call is recorded: a refusal raised only after an `ls-remote` (the default branch's
    without origin/HEAD, the own branch's with it) fails here, not only one that never comes."""
    _track_main(clone, set_head=set_head)
    marker = clone.parent / "ran"
    helper = "ext::{sh} -c {touch}% {marker}".format(marker=marker, **TOOLS)
    git(clone, "config", "--add", "remote.origin.url", helper)
    before = git(clone, "config", "--list", "--local")
    calls: list[tuple[str, ...]] = []
    for name in ("_git", "_git_required"):
        monkeypatch.setattr(gitfacts, name, _recording(calls, getattr(gitfacts, name)))
    with pytest.raises(gitfacts.FactsError, match="upstream"):
        gitfacts.track_own_branch(clone)
    assert ("config", "--get-all", "remote.origin.url") in calls  # the recorder saw the check
    assert not [c for c in calls if c[0] in ("ls-remote", "fetch", "remote")], calls
    assert git(clone, "config", "--list", "--local") == before
    assert git(clone, "config", "branch.work.merge") == "refs/heads/main"
    assert not marker.exists()
