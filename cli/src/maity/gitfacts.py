"""What `maity report` states about the code, read from git and gh instead of typed by the agent.

The agent never types a commit hash or a pull request number. `collect()` reads them,
`mismatches()` lists every way the local state disagrees with the remote one, and the report
is refused while that list is not empty.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from maity import clonecheck, proc, repourl, textsafe
from maity.redact import without_userinfo


class FactsError(Exception):
    """git or gh could not answer a question the report depends on."""


class RemoteUnread(FactsError):
    """`git ls-remote` ran and failed or did not answer: no network, a proxy it cannot reach."""


@dataclass(frozen=True)
class PullRequest:
    number: int
    head: str
    state: str
    url: str
    # Shown before a report is sent, and searched for the card id (`_belongs` in
    # commands/report.py); the body only where gh read it, the probe's answer has none.
    title: str = ""
    body: str = ""


@dataclass(frozen=True)
class Facts:
    head: str
    branch: str | None
    remote: str | None
    remote_branch: str | None
    remote_head: str | None
    dirty: bool
    pr: PullRequest | None
    pr_unknown_reason: str | None = None
    branch_merged: bool = False  # the branch is gone; its merged pull request has this head
    # gh is installed and was asked, but failed (no login, no network, its GraphQL refused):
    # an error, never "no pull request" (66da7721); `report` raises it unless the card's linked
    # pull request, read through the hub's probe, stands in (cli/context/report.md).
    forge_error: str | None = None
    # branch.<b>.remote or .merge is set (an upstream, maybe a local or incomplete one); else
    # the remote was the push target's (`_push_target`), or there was none.
    upstream_set: bool = False
    push_remote: str | None = None  # by name, for the advice when there is no upstream
    # `git ls-remote` failed (no network, a proxy it cannot reach); `report` raises it unless
    # the card's linked pull request with this head, read through the hub's probe, stands in.
    remote_error: str | None = None


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    try:
        return proc.run(cmd, cwd)
    except proc.ToolError as exc:
        raise FactsError(str(exc)) from exc


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return proc.git(cwd, *args)
    except proc.ToolError as exc:
        raise FactsError(str(exc)) from exc


def _git(cwd: Path, *args: str) -> str | None:
    """For lookups where a non-zero exit is an answer (no such ref, no such key): None."""
    result = _run_git(cwd, *args)
    return result.stdout.strip() if result.returncode == 0 else None


def _run_git_raw(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """`_run_git` with the output as the bytes git wrote: no newline translation (a CR or a
    CRLF in a value stays), no decoding yet."""
    try:
        return proc.git(cwd, *args, raw=True)
    except proc.ToolError as exc:
        raise FactsError(str(exc)) from exc


def _decode(data: bytes) -> str:
    """A value git printed, as text. Bytes that are not UTF-8 become lone surrogates, which
    `maity.repourl` refuses: such a value names no repository, and is not changed into another
    one (a replacement character would let two different values compare equal)."""
    return data.decode("utf-8", errors="surrogateescape")


def _git_value(cwd: Path, *args: str) -> str | None:
    """The one value a git command prints, as git holds it: only the single LF that ends the
    record is removed, never spaces, tabs, a CR or a newline that is part of the value. None
    when the command fails."""
    result = _run_git_raw(cwd, *args)
    if result.returncode != 0:
        return None
    out = result.stdout
    return _decode(out[:-1] if out.endswith(b"\n") else out)


# What a failed git or gh command is said to be while a proxy that carries credentials is set:
# the first class, in this order, with a phrase in its error output, matched without case;
# else "other". The name always comes from this table, never from the output. Under such a
# proxy, git and libcurl may repeat its credential in forms no scrub can follow, so the output
# itself is never shown, only its exit code and class.
FAILURE_CLASSES = (
    ("proxy", ("could not resolve proxy", "unsupported proxy syntax", "407", "proxy")),
    ("auth", ("authentication failed", "401", "403", "could not read username",
              "could not read password", "terminal prompts disabled", "permission denied")),
    ("not found", ("repository not found", "not found", "404",
                   "does not appear to be a git repository")),
    ("network", ("could not resolve host", "timed out", "connection refused",
                 "network is unreachable", "failed to connect")),
)  # fmt: skip
_WITHHELD = "output withheld, a proxy with credentials is set"


def _proxy_has_credentials() -> bool:
    """Whether a proxy variable git may keep (clonecheck.ENV_PROXY) carries credentials: a
    credential is a URL's userinfo, so a value without an `@` has none."""
    return any("@" in os.environ.get(name, "") for name in clonecheck.ENV_PROXY)


def _failure_class(stderr: str) -> str:
    """The first class of FAILURE_CLASSES with a phrase in `stderr`, else "other"."""
    text = stderr.lower()
    for name, phrases in FAILURE_CLASSES:
        if any(phrase in text for phrase in phrases):
            return name
    return "other"


def _failure(what: str, stderr: str, returncode: int) -> str:
    """The message for a git or gh command that failed, `what` saying so (`git ls-remote
    failed`). While a proxy that carries credentials is set: its exit code and class
    (FAILURE_CLASSES), never its own text. Else its last line without a credential: git and gh
    repeat the remote's URL as configured, a token in it included."""
    if _proxy_has_credentials():
        return f"{what} (exit {returncode}, {_failure_class(stderr)}): {_WITHHELD}"
    last = without_userinfo(stderr.strip().splitlines()[-1]) if stderr.strip() else "no output"
    return f"{what}: {last}"


def _git_required(cwd: Path, *args: str) -> str:
    """For questions that must be answered; a failure is an error, never an empty answer."""
    result = _run_git(cwd, *args)
    if result.returncode != 0:
        raise FactsError(_failure(f"git {args[0]} failed", result.stderr, result.returncode))
    return result.stdout.strip()


# `\Z`, not `$`: `$` also matches before a trailing newline.
_REPO_PATH = re.compile(r"\A[A-Za-z0-9_.][A-Za-z0-9_.-]*/[A-Za-z0-9_.][A-Za-z0-9_.-]*\Z")


def gh_repository(url: str | None) -> str | None:
    """The project's repository URL as gh's `--repo` takes it (`HOST/OWNER/REPO`), or None
    when it is not one repository on a host gh is asked about: then gh picks the repository
    from the clone's remotes, as before."""
    if not isinstance(url, str) or not url.strip():
        return None
    host, path = repository_key(url)
    if host not in gh_hosts() or not _REPO_PATH.match(path):
        return None
    if any(part in (".", "..") for part in path.split("/")):
        return None  # a path segment, never an owner or a repository
    return f"{host}/{path}"


# How many pull requests of one head branch name are read. gh's `--head` matches the branch
# name alone, not the fork it lives in, so in the project's repository another fork's pull
# request from a branch of the same name (`main`, `fix`) comes back too (tsk-6yq56cm6k01j).
PR_CANDIDATES = 30


def _pull_request(
    cwd: Path, branch: str, repository: str | None = None, head: str | None = None
) -> PullRequest | None:
    """The pull request of `branch`: of those gh lists by that head branch name, the one whose
    head is `head` (the local HEAD), else the first, as before (whose other head the report
    then refuses)."""
    # A fork's clone: its pull request is in the project's repository, which gh would not
    # pick from an `origin` that is the fork (tsk-k0x4jn4y4ykg).
    where = ["--repo", repository] if repository else []
    result = _run(
        [
            "gh",
            "pr",
            "list",
            *where,
            "--head",
            branch,
            "--state",
            "all",
            "--limit",
            str(PR_CANDIDATES),
            "--json",
            "number,headRefOid,state,url,title,body",
        ],
        cwd,
    )
    if result.returncode != 0:
        raise FactsError(
            _failure("gh could not list pull requests", result.stderr, result.returncode)
        )
    try:
        rows = json.loads(result.stdout or "[]")
        if not rows:
            return None
        # A row that is no object is passed over here and fails below as gh's odd answer.
        mine = (r for r in rows if isinstance(r, dict) and r.get("headRefOid") == head)
        row = next(mine, rows[0]) if head is not None else rows[0]
        return PullRequest(
            number=int(row["number"]),
            head=str(row["headRefOid"]),
            state=str(row["state"]),
            url=str(row["url"]),
            title=str(row.get("title") or ""),
            body=str(row.get("body") or ""),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise FactsError(f"gh returned something unexpected: {exc}") from exc


def _remote_url(cwd: Path, remote: str) -> str:
    """The URL of `remote` that `git ls-remote` reads, so the forge and the parent are asked
    about the repository whose branch head the report compared: the first one configured,
    as written, before insteadOf (A3000). A branch pushed with `-u <url>` has the URL as its
    remote, which is then the remote itself. Every configured URL is checked before git is
    asked (`_check_upstream`)."""
    # NUL ends each value (`-z`): a value with a newline or spaces around it stays as written.
    result = _run_git_raw(cwd, "config", "-z", "--get-all", f"remote.{remote}.url")
    if result.returncode != 0 or b"\0" not in result.stdout:
        return remote
    return _decode(result.stdout.partition(b"\0")[0])


def _parent_repository(cwd: Path, remote: str) -> str | None:
    """The repository `remote`'s is a fork of, as gh's `--repo` takes it (`HOST/OWNER/REPO`),
    asked of gh (`repo view --json parent`); None when it is no fork or not one repository on a
    host gh is asked about. A gh that fails is a FactsError, never "no fork"
    (tsk-75y4f7hnsz13)."""
    repository = gh_repository(_remote_url(cwd, remote))
    if repository is None:
        return None
    result = _run(["gh", "repo", "view", repository, "--json", "parent"], cwd)
    if result.returncode != 0:
        raise FactsError(
            _failure("gh could not read the remote's repository", result.stderr, result.returncode)
        )
    try:
        parent = json.loads(result.stdout)["parent"]
        if parent is None:
            return None
        owner, name = parent["owner"]["login"], parent["name"]
    except (ValueError, KeyError, TypeError) as exc:
        raise FactsError(f"gh returned something unexpected: {exc}") from exc
    # Checked before it goes to gh as `--repo` or into a message (A3001): an owner and a name
    # of the characters `_REPO_PATH` allows, so no whitespace, control character, query,
    # fragment or further path segment, and neither `.` nor `..`.
    if not isinstance(owner, str) or not isinstance(name, str):
        raise FactsError("gh returned something unexpected: a parent that is no repository")
    path = f"{owner}/{name}"
    if not _REPO_PATH.match(path) or any(part in (".", "..") for part in (owner, name)):
        raise FactsError("gh returned something unexpected: a parent that is no repository")
    return f"{repository.split('/', 1)[0]}/{path}"


def gh_hosts() -> set[str]:
    """The forge hosts gh is asked about: github.com and GH_HOST (an empty one is unset)."""
    return {"github.com", (os.environ.get("GH_HOST") or "github.com").lower()}


def pull_request_state(cwd: Path, url: str) -> str | None:
    """`open`, `closed` or `merged` as the forge has it now; None when it can't be asked,
    a URL on a host gh does not know included (gh is never sent elsewhere)."""
    try:
        parts = urllib.parse.urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.hostname.lower() not in gh_hosts()
        ):
            return None
        result = _run(["gh", "pr", "view", url, "--json", "state"], cwd)
        if result.returncode != 0:
            return None
        state = json.loads(result.stdout)["state"]
    except (FactsError, ValueError, KeyError, TypeError):
        return None
    return state.lower() if isinstance(state, str) else None


def remote_host(url: str) -> str | None:
    """The host of a Git remote URL (https, ssh, or scp-like `git@host:path`), lowercased; None
    for a path, a URL without a host or a malformed or ambiguous remote (`maity.repourl.host`,
    which also has the Windows drive-path rule)."""
    return repourl.host(url)


def _forge_unknown(cwd: Path, remote: str | None) -> str | None:
    """Why gh cannot say anything about this branch, or None when it can be asked."""
    if proc.program("gh") is None:
        return "gh is not installed"
    if remote is None:
        return None
    url = _remote_url(cwd, remote)
    host = remote_host(url)
    if not host or host.lower() not in gh_hosts():
        bare = "://" in url and not url.lower().startswith("file:")
        where = host or ("no host" if bare else "a local path")
        return f"the remote {without_userinfo(remote)} is not on a GitHub host gh knows ({where})"
    return None


def position(cwd: Path) -> tuple[str, str | None]:
    """The head commit and the branch (None when detached).

    Every failure is an error, an unborn HEAD included: a checkpoint is stored as signed, which
    says its refs came from git, so it never goes out without them.
    """
    _git_required(cwd, "rev-parse", "--git-dir")  # outside a clone, dubious ownership: an error
    head = _git(cwd, "rev-parse", "--verify", "--quiet", "HEAD")
    if head is None:
        raise FactsError("this clone has no commit yet; commit before writing a checkpoint")
    return head, _git(cwd, "symbolic-ref", "--quiet", "--short", "HEAD")


_HEAD_REF = re.compile(r"^refs/heads/[^\s~^:?*\[\\]+$")


def _check_upstream(
    cwd: Path, branch: str, remote: str, merge_ref: str, derived: bool = False
) -> None:
    """Refuse an upstream maity would not hand to git as it stands: a remote, its configured
    URL or the merge ref that reads as an option or names a remote helper
    (`<transport>::<address>`), or a merge ref outside refs/heads/. Any other remote
    `git push -u` stores passes: a configured name in any script, a URL, a path, `host:path`;
    which transports git may then use is proc.TRANSPORTS."""
    # Every URL configured, not only the last: `ls-remote` takes the first.
    urls = (
        None if remote.startswith("-") else _git(cwd, "config", "--get-all", f"remote.{remote}.url")
    )
    values = [remote, merge_ref] + (urls.splitlines() if urls else [])
    if any(v.startswith("-") or "::" in v for v in values) or not _HEAD_REF.match(merge_ref):
        raise FactsError(_unreadable(branch, derived))


def _unreadable(branch: str, derived: bool = False) -> str:
    if derived:  # no upstream: the remote came from pushRemote, pushDefault or origin
        return (
            f"branch {branch} has no upstream, and the remote a plain `git push` sends it to "
            f"(branch.{branch}.pushRemote, remote.pushDefault or origin) is not one maity "
            "asks git about"
        )
    return (
        f"branch {branch}'s upstream (branch.{branch}.remote / .merge) is not a remote and a "
        f"branch maity asks git about; set it with `git push -u origin {branch}`"
    )


def _default_branch(cwd: Path, remote: str) -> str | None:
    """The remote's default branch: what `refs/remotes/<remote>/HEAD` points at (set by the
    clone), else what the remote's HEAD names (`ls-remote --symref`); None when neither says.
    An `ls-remote` that failed or timed out says nothing either, so the branch is left alone
    and `collect` meets the unread remote with its fallback; a refusal of maity's git is a
    FactsError as anywhere else."""
    local = _git(cwd, "symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD")
    prefix = f"refs/remotes/{remote}/"
    if local and local.startswith(prefix):
        return local.removeprefix(prefix)
    try:
        result = proc.git(cwd, "ls-remote", "--symref", "--", remote, "HEAD")
    except proc.ToolRefused as exc:  # a ToolError too, so caught first
        raise FactsError(str(exc)) from exc
    except proc.ToolError:
        return None
    if result.returncode != 0:
        return None
    for line in result.stdout.strip().splitlines():
        ref, _, name = line.partition("\t")
        if name == "HEAD" and ref.startswith("ref: refs/heads/"):
            return ref.removeprefix("ref: refs/heads/")
    return None


def current_branch(cwd: Path) -> str | None:
    """The branch HEAD is on, None when detached. Read as the full ref and cut, not with
    `--short`: that gives `heads/<b>` when a tag `<b>` exists too, and `branch.<b>.*` would then
    name another branch's configuration."""
    ref = _git(cwd, "symbolic-ref", "--quiet", "HEAD")
    if not ref or not ref.startswith("refs/heads/"):
        return None
    return ref.removeprefix("refs/heads/")


def _remote_head(cwd: Path, remote: str, ref: str) -> str | None:
    """The commit the remote's `ref` points at, None when it has no such ref. `ls-remote` takes
    the pattern as a suffix (`refs/heads/<b>` also lists `refs/heads/x/refs/heads/<b>`), so only
    a line naming exactly `ref` counts. A refusal of maity's git is a FactsError as anywhere
    else; a lookup that ran and failed or timed out is RemoteUnread, with git's failure as
    `_failure` says it."""
    try:
        result = proc.git(cwd, "ls-remote", "--heads", "--", remote, ref)
    except proc.ToolRefused as exc:  # a ToolError too, so caught first
        raise FactsError(str(exc)) from exc
    except proc.ToolError as exc:
        # maity's own text (proc._start: not installed, or no answer in time, naming the first
        # three words of the command, never the remote), with nothing of git's output in it.
        raise RemoteUnread(str(exc)) from exc
    if result.returncode != 0:
        raise RemoteUnread(_failure("git ls-remote failed", result.stderr, result.returncode))
    for line in result.stdout.strip().splitlines():
        sha, _, name = line.partition("\t")
        if name == ref:
            return sha
    return None


@dataclass(frozen=True)
class Retrack:
    """What `track_own_branch` did: `note` when it set the upstream, `problem` when the branch
    tracks the default branch and the remote has no branch of its name (nothing changed)."""

    note: str | None = None
    problem: str | None = None


def _display(value: str) -> str:
    """A branch, remote or URL as a refusal prints it: without a URL's credentials, cleaned and
    on one line (`textsafe.inline`)."""
    return textsafe.inline(without_userinfo(value))


def _argument(value: str) -> str:
    """A branch or remote as a shell argument in a command the refusal names, for pasting:
    quoted (`shlex.quote`), then shown as any value is."""
    return _display(shlex.quote(value))


def fork_route(branch: str, remote: str) -> str:
    """What an agent from outside the project does with a branch `remote` does not have. Its
    resume names no repository (§2.3), so maity cannot tell whether `remote` is the project's
    repository, which it usually cannot push to, or its fork: both are said
    (tsk-75y4f7hnsz13, cli/context/report.md). The commands end their options with `--` before
    the remote, so a remote or branch named like an option stays one (A3001, A3000)."""
    name, target = _argument(branch), _argument(remote)
    return (
        f"an agent from outside the project usually cannot push to its repository: if "
        f"{_display(remote)} is the project's, push to your fork (`gh repo fork --remote "
        f"--remote-name fork`; `git push -u -- fork {name}`), open the pull request against "
        f"the project, then run `maity report` again; if {_display(remote)} is your fork, push "
        f"there (`git push -u -- {target} {name}`)"
    )


def track_own_branch(cwd: Path, outside: bool = False) -> Retrack:
    """A branch whose upstream is the remote's default branch, as `git switch -c <b>
    origin/main` sets it, is set to track its own branch of the same name on that remote:
    `branch.<b>.merge` becomes `refs/heads/<b>`, the remote stays. Only when the remote has that
    branch; else nothing changes and the problem names `git push -u`, or for an agent from
    `outside` the fork route. Any other upstream, the default branch itself and a detached HEAD
    are left as they are (cli/context/report.md)."""
    branch = current_branch(cwd)
    if not branch:
        return Retrack()
    remote = _git(cwd, "config", "--get", f"branch.{branch}.remote")
    merge_ref = _git(cwd, "config", "--get", f"branch.{branch}.merge")
    if not remote or remote == "." or not merge_ref:
        return Retrack()
    _check_upstream(cwd, branch, remote, merge_ref)  # what git is asked about, checked first
    tracked = merge_ref.removeprefix("refs/heads/")
    if tracked == branch or tracked != _default_branch(cwd, remote):
        return Retrack()
    own = f"refs/heads/{branch}"
    shown = without_userinfo(remote)
    try:
        own_head = _remote_head(cwd, remote, own)
    except RemoteUnread:
        return Retrack()  # unread, so nothing changes; `collect` meets the failure and says so
    if own_head is None:
        if outside:
            where, name = _display(remote), _display(branch)
            return Retrack(
                problem=f"branch {name} tracks {where}/{_display(tracked)}, the default branch, "
                f"and {where} has no branch {name}; {fork_route(branch, remote)}"
            )
        return Retrack(
            problem=f"branch {branch} tracks {shown}/{tracked}, the default branch, and "
            f"{shown} has no branch {branch}; push it with `git push -u {shown} {branch}`"
        )
    _git_required(cwd, "config", f"branch.{branch}.merge", own)
    return Retrack(
        note=f"branch {branch} tracked {shown}/{tracked}, the default branch; set "
        f"branch.{branch}.merge to {own}, its own branch on {shown}"
    )


def _push_remote(cwd: Path, branch: str) -> str:
    """The remote a plain `git push` of `branch` goes to, by name: `branch.<b>.pushRemote`,
    else `remote.pushDefault`, else `origin`."""
    return (
        _git(cwd, "config", "--get", f"branch.{branch}.pushRemote")
        or _git(cwd, "config", "--get", "remote.pushDefault")
        or "origin"
    )


def _push_target(cwd: Path, branch: str) -> tuple[str | None, str | None]:
    """For a branch without an upstream: the branch of its own name on the remote a plain
    `git push` would choose (`branch.<b>.pushRemote`, `remote.pushDefault`, else `origin`),
    when that remote is configured. A clone whose `.git/config` cannot be written, as under
    the runner's sandbox, pushes without `-u` and so never has an upstream
    (cli/context/report.md). None when the push could go elsewhere than what is read: the
    remote has a `pushurl` or a `pushInsteadOf` applies (the report reads the fetch URL), or it
    has `push` refspecs (the branch may land under another name)."""
    remote = _push_remote(cwd, branch)
    if remote.startswith("-") or not _git(cwd, "config", "--get", f"remote.{remote}.url"):
        return None, None
    for key in ("pushurl", "push"):
        if _git(cwd, "config", "--get-all", f"remote.{remote}.{key}") is not None:
            return None, None
    if _git(cwd, "config", "--get-regexp", r"^url\..*\.pushinsteadof$") is not None:
        return None, None  # pushes may be rewritten to another URL than the one read
    return remote, f"refs/heads/{branch}"


def collect(cwd: Path, repository: str | None = None, outside: bool = False) -> Facts:
    """`repository`: the project's repository URL as the hub names it; gh looks for the pull
    request there (`gh_repository`). Without one, for an agent from `outside`, in the parent
    of the remote's repository when it is a fork (`_parent_repository`); else in the
    repository gh picks for the clone."""
    head = _git(cwd, "rev-parse", "--verify", "HEAD")
    if head is None:
        raise FactsError(f"{cwd} is not a Git clone with at least one commit")
    branch = current_branch(cwd)
    # proc.GIT's diff.ignoreSubmodules keeps git out of submodules; a staged gitlink still shows.
    dirty = bool(_git_required(cwd, "status", "--porcelain", "--untracked-files=no"))

    remote = remote_branch = remote_head = remote_error = None
    upstream = False
    if branch:
        remote = _git(cwd, "config", "--get", f"branch.{branch}.remote")
        merge_ref = _git(cwd, "config", "--get", f"branch.{branch}.merge")
        # Either key set is an upstream of its own, complete or not: no fallback then.
        upstream = remote is not None or merge_ref is not None
        if not upstream:
            remote, merge_ref = _push_target(cwd, branch)
        if remote == ".":  # tracks a local branch: ls-remote would answer from this clone
            remote = None
        if remote and merge_ref:
            _check_upstream(cwd, branch, remote, merge_ref, derived=not upstream)
            remote_branch = merge_ref.removeprefix("refs/heads/")
            try:
                remote_head = _remote_head(cwd, remote, merge_ref)
            except RemoteUnread as exc:
                remote_error = str(exc)  # unknown, never "no such branch"

    unknown = _forge_unknown(cwd, remote)
    pr = forge_error = None
    if unknown is None and branch:
        try:
            where = gh_repository(repository)
            if where is None and outside and remote:
                # An outsider's resume names no repository (§2.3): in a clone of its fork
                # alone, gh would ask the fork; the fork's parent is the project's repository.
                where = _parent_repository(cwd, remote)
            pr = _pull_request(cwd, remote_branch or branch, where, head)
        except FactsError as exc:
            forge_error = str(exc)
    # Merged and deleted: the forge still has this head, as the merged pull request's. It
    # stands in for the branch, and the hub's probe compares only the pull request then.
    merged = (
        remote_branch is not None
        and remote_head is None
        and remote_error is None
        and pr is not None
        and pr.state.upper() == "MERGED"
        and pr.head == head
    )
    if merged:
        remote_head = head
    return Facts(
        head=head,
        branch=branch,
        # A branch pushed with `-u` to a URL has that URL as its remote, a token in it included;
        # the facts go into messages and to the hub, so they keep it without.
        remote=without_userinfo(remote) if remote else remote,
        remote_branch=remote_branch,
        remote_head=remote_head,
        dirty=dirty,
        pr=pr,
        pr_unknown_reason=unknown,
        branch_merged=merged,
        forge_error=forge_error,
        upstream_set=upstream,
        push_remote=_push_remote(cwd, branch) if branch and not upstream else None,
        remote_error=remote_error,
    )


def mismatches(facts: Facts, outside: bool = False) -> list[str]:
    """Every reason the facts cannot be reported as they are; empty when they agree. An agent
    from `outside` whose branch is missing on the remote is told the fork route instead of
    "push it" (`fork_route`)."""
    problems: list[str] = []
    if facts.dirty:
        problems.append("tracked files have uncommitted changes; commit or stash them")
    if facts.branch is None:
        problems.append("HEAD is detached; check out the branch the work is on")
        return problems
    if facts.remote is None or facts.remote_branch is None:
        if facts.upstream_set:
            problems.append(
                f"branch {facts.branch}'s upstream is not a branch on a remote (a local branch, "
                f"or branch.{facts.branch}.remote / .merge incomplete); set it to the branch on "
                f"the remote it is pushed to (`git branch --set-upstream-to <remote>/"
                f"{facts.branch}`)"
            )
        else:
            target = without_userinfo(facts.push_remote or "origin")
            problems.append(
                f"branch {facts.branch} has no upstream, and maity cannot tell where a plain "
                f"`git push` sends it: its push remote {target} has no URL, or a pushurl, push "
                "refspec or pushInsteadOf of its own; give it an upstream on the remote it is "
                f"pushed to (`git branch --set-upstream-to <remote>/{facts.branch}`)"
            )
    elif facts.remote_error is not None:
        problems.append(
            f"maity could not read {facts.remote}/{facts.remote_branch} ({facts.remote_error})"
        )
    elif facts.remote_head is None and outside:
        problems.append(
            f"branch {_display(facts.remote_branch)} does not exist on {_display(facts.remote)}; "
            f"{fork_route(facts.branch, facts.remote)}. If it was deleted after its pull request "
            "was merged, report from the merged head; a result that is not code is reported "
            "with --no-code"
        )
    elif facts.remote_head is None:
        problems.append(
            f"branch {facts.remote_branch} does not exist on {facts.remote}; push it. If it was "
            "deleted after its pull request was merged, report from the merged head (gh finds "
            "the merged pull request by the branch name); a result that is not code is "
            "reported with --no-code"
        )
    elif facts.remote_head != facts.head:
        problems.append(
            f"{facts.remote}/{facts.remote_branch} is at {facts.remote_head[:12]}, "
            f"local HEAD is at {facts.head[:12]}; push or pull until they agree"
        )
    if facts.pr is not None and facts.pr.head != facts.head:
        problems.append(
            f"pull request #{facts.pr.number} has head {facts.pr.head[:12]}, "
            f"local HEAD is at {facts.head[:12]}"
        )
    return problems


def repository_key(value: str) -> tuple[str, str]:
    """`(host[:port], path)` of a Git remote, read by its transport as git reads it
    (`maity.repourl.remote`): the user dropped, the port kept, so a fork and an upstream, and
    the same path on another port, are different repositories; in the scp form the digits
    after the colon are path, not a port. A value naming no repository (a local path, a bare
    `host/path`, a malformed or ambiguous remote, whitespace around it included) gives
    `("", value)` with the raw value, equal to no other value."""
    repo = repourl.remote(value)
    if repo is None:
        return "", value
    where, _, path = repourl.key(repo).partition("/")
    return where, path


def repository_mismatch(cwd: Path, expected: str) -> str | None:
    """The remote that disagrees, or None. Prefer upstream so a fork's origin is fine.

    This is a local advisory check: never contact a remote or block a successful join.
    Do not return the configured URL: it can contain embedded credentials.
    """
    try:
        for name in ("upstream", "origin"):
            actual = _git_value(cwd, "remote", "get-url", name)
            if actual is not None:  # an empty or whitespace-only remote names no repository
                return name if repository_key(actual) != repository_key(expected) else None
    except (FactsError, ValueError):
        pass
    return None
