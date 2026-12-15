"""`maity git push`: a placed agent's branch to its project's repository, nothing else.

Like `maity gh` (ghpr), this runs outside the harness's sandbox like every `maity` call and
takes one fixed shape: a branch of the clone to the same name on the repository the runner
recorded at the placement's start, never one the command line, the clone's configuration or
the environment names. git is maity's own under the runner (`clonecheck.placement_git`): its
pinned program, configuration and environment, https only, no redirect, no hook. The login
is gh's (`gh auth git-credential`), the gh the runner's PATH holds (`ghpr.find_gh`): gh's
login only, no other credential helper.
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from pathlib import Path

from maity import clonecheck, ghpr, gitfacts, proc, repourl, textsafe
from maity.redact import without_userinfo

# What the runner writes for a Claude Code placement with a repository: the repository
# (`host/<path>`, `plain_repository`) and the runner's PATH, where gh is looked up at each
# call, one per line (adapters.push_record). Empty or missing: no push through maity here. A
# record of the runner's, in its directory for the agent (`clonecheck.runner_record`), never in
# the clone.
PUSH = "push"
RECORD_MAX = ghpr.RECORD_MAX
REMOTE = "origin"  # the one remote name taken; it stands for the recorded repository
TIMEOUT = 600.0  # seconds for the push itself; a large first push takes a while
ALLOWED = (
    "maity git push [origin] [<branch>] [--force-with-lease <sha>]: the branch (the current"
    " one if left out) to the same name on this clone's repository, as the runner recorded it;"
    " never a URL, another remote, `src:dst`, `+`, a delete, a tag or the default branch; the"
    " only force is --force-with-lease with the full sha of the remote head you read"
)


class Refused(Exception):
    """The call is not one `maity git push` makes; the text says what it takes."""


def parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    """The `git` command's own parser, strict: no abbreviations and only these options, so
    `--force`, `--tags`, `--delete`, `--mirror`, `--repo` or `-o` is refused by argparse
    before anything runs."""
    git: argparse.ArgumentParser = sub.add_parser(
        "git",
        help="push this clone's branch to its repository (a runner placement)",
        description="git through the runner, pinned to this clone's repository. " + ALLOWED,
        allow_abbrev=False,
    )
    git_sub = git.add_subparsers(dest="git_command", required=True)
    push = git_sub.add_parser(
        "push",
        help="push a branch to the same name on this clone's repository",
        description=ALLOWED,
        allow_abbrev=False,
    )
    push.add_argument(
        "words",
        nargs="*",
        metavar="word",
        help="[origin] [<branch>]: origin alone or none, then the branch (the current one if"
        " left out)",
    )
    push.add_argument(
        "--force-with-lease",
        dest="lease",
        metavar="sha",
        help="replace the remote branch only while its head is this full sha (40 or 64"
        " lowercase hex characters), the one you read",
    )
    return git


def granted(root: Path, dot_git: int | None = None) -> tuple[str, str]:
    """The repository and gh the runner recorded for the clone at `root`; Refused when the
    runner wrote no push record for this placement or one it does not write. Never read from
    the clone (Codex, whose records lie there): its maity runs inside its own sandbox, and
    only from this placement's own directory of the runner's (`ghpr.placement_layout`)."""
    where = clonecheck.runner_dir(root)
    if where is None:
        raise Refused(
            "maity git push runs only where the runner keeps its records outside the clone"
            " (not under Codex); push with git itself there"
        )
    try:
        ghpr.placement_layout(where)
    except ghpr.Refused as exc:
        raise Refused(str(exc)) from None
    try:
        lines = clonecheck.runner_record(root, dot_git, PUSH, RECORD_MAX)
        text = lines.decode("utf-8").splitlines()
    except FileNotFoundError:
        text = []
    except (OSError, UnicodeDecodeError):
        raise Refused(f"the runner's record {PUSH} is not readable") from None
    if not text:
        raise Refused(
            "the runner recorded no repository to push to for this placement (a Claude Code"
            " placement with a repository gets one at its start)"
        )
    # Two lines are GitHub's; three with the first `gitlab` are GitLab's, from the runner's own
    # `[forges]` list (`ghpr.record_kind`). The login is gh's, so GitLab's is refused here.
    try:
        text = ghpr.github_only(text, "maity git push", PUSH)
    except ghpr.Refused as exc:
        raise Refused(str(exc)) from None
    if len(text) != 2 or not plain_repository(text[0]):
        raise Refused(f"the runner's record {PUSH} is not one it writes")
    try:
        return text[0], ghpr.find_gh(text[1], root, dot_git)
    except ghpr.Refused as exc:
        raise Refused(str(exc)) from None


def plain_repository(value: str) -> bool:
    """Whether `value` is a repository the push record holds, for its writer
    (`adapters.push_record`) and its reader alike: `host/<path>` (`ghpr.REPOSITORY`, no port)
    that is also a repository entry (`repourl.problem`: a host name, a path of as many
    segments as the hub stores on that host, `owner/name` on github.com and bitbucket.org and
    2 to 22 elsewhere, none of them `.`, `..` or `-`)."""
    return bool(ghpr.REPOSITORY.fullmatch(value)) and repourl.problem(value) is None


def branch_of(words: list[str], root: Path) -> str:
    """The branch the words name: none or `origin` alone, the current branch; `<branch>` or
    `origin <branch>`, that one. Any other remote, a URL, a path or a refspec is refused."""
    if len(words) > 2 or (len(words) == 2 and words[0] != REMOTE):
        shown = " ".join(_shown(w) for w in words)
        raise Refused(f"{shown!r}: pushes go to origin only, this clone's repository. {ALLOWED}")
    named: str | None = words[-1] if len(words) == 2 else None
    if len(words) == 1 and words[0] != REMOTE:
        named = words[0]
    if named is None:
        try:
            named = ghpr.current_branch(root)
        except ghpr.Refused as exc:
            raise Refused(str(exc)) from None
    check_branch(named)
    return named


def check_branch(name: str) -> None:
    """Refused unless `name` is a plain branch name git takes (`ghpr.head_branch`: no `:`,
    `*`, `..`, `@{`, leading `-`, or `HEAD`), and neither starts with `+` (a forced refspec)
    nor names a full ref (`refs/...`, a tag's too)."""
    if not ghpr.head_branch(name) or name.startswith(("+", "refs/")):
        raise Refused(
            f"{_shown(name)!r}: not a branch name (a URL, a remote, `src:dst`, `+`, a delete, a"
            f" tag or a pattern). {ALLOWED}"
        )


def _shown(word: str) -> str:
    """A word as a refusal prints it: on one line, without a URL's credentials."""
    return textsafe.inline(without_userinfo(word))


def check_lease(lease: str | None) -> None:
    """`--force-with-lease`: a full commit id only (`ghpr.HEAD_OID`), never a ref or empty."""
    if lease is not None and not ghpr.HEAD_OID.fullmatch(lease):
        raise Refused(
            f"--force-with-lease {_shown(lease)!r}: the remote head's full sha, 40 or"
            " 64 lowercase hex characters"
        )


def url_of(repository: str) -> str:
    """The https URL of a recorded `host/<path>` (`plain_repository`, every segment of the
    path kept): no user, no port, no other transport."""
    host, _, path = repository.partition("/")
    return f"https://{host}/{path}.git"


def helper(gh: str) -> list[str]:
    """git's options for the network: the helper list emptied, then gh's login as the only
    credential helper, and no redirect to another place."""
    return [
        "-c", "credential.helper=",
        "-c", f"credential.helper=!{shlex.quote(gh)} auth git-credential",
        "-c", "http.followRedirects=false",
    ]  # fmt: skip


def _git(root: Path, args: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    """maity's pinned git under the placement (`proc.run`), https only."""
    try:
        return proc.run([*proc.GIT, *args], root, timeout, "https", raw=True)
    except proc.ToolError as exc:
        raise Refused(str(exc)) from None


def check_origin(root: Path, repository: str) -> None:
    """Refused unless every URL of the clone's origin names the recorded repository (host
    lowercased, a trailing `.git` dropped, owner and name compared without ASCII case):
    `origin` then means that repository, and a clone pointed elsewhere is said so, not pushed
    past. The key read from the URL must first be the record's own ASCII grammar
    (`ghpr.REPOSITORY`): Unicode case folding would take the Kelvin sign U+212A for `k` or
    the long s U+017F for `s`, so a non-ASCII origin is never compared, only refused (review
    of #2598)."""
    done = _git(root, ["config", "-z", "--get-all", f"remote.{REMOTE}.url"], proc.TIMEOUT)
    urls = done.stdout.split(b"\0")[:-1] if done.returncode == 0 else []
    if not urls:
        raise Refused(f"this clone has no remote {REMOTE}; its repository is {repository}")
    for raw in urls:
        url = raw.decode("utf-8", errors="surrogateescape")
        key = repourl.remote_key(url)
        if (
            key is None
            or not key.isascii()
            or not ghpr.REPOSITORY.fullmatch(key)
            or key.lower() != repository.lower()
        ):
            shown = _shown(url)
            raise Refused(
                f"this clone's {REMOTE} ({shown}) is not its repository {repository};"
                " maity git push pushes only there"
            )


def has_branch(root: Path, branch: str) -> None:
    """Refused unless the clone has the local branch, as a commit."""
    done = _git(root, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"],
                proc.TIMEOUT)  # fmt: skip
    if done.returncode != 0:
        raise Refused(f"this clone has no branch {textsafe.inline(branch)!r}")


def default_branch(root: Path, gh: str, url: str) -> str:
    """The repository's default branch as it answers now (`ls-remote --symref`, through the
    same helper as the push). Refused when it cannot be read, fail closed: nothing is pushed
    then. Read means exactly one symref line for HEAD, to `refs/heads/<name>` with a branch
    name git takes (`ghpr.head_branch`); none, an empty or malformed name or two such lines
    is no answer. So is an answer that is not UTF-8: decoded with replacement, an undecodable
    name would turn into U+FFFD, which `head_branch` takes as printable, and the comparison
    with the pushed branch would be against a name the remote never gave (review of #2598)."""
    done = _git(root, [*helper(gh), "ls-remote", "--symref", "--", url, "HEAD"], proc.TIMEOUT)
    if done.returncode == 0:
        try:
            answer = done.stdout.decode("utf-8")
        except UnicodeDecodeError:
            raise Refused(
                "the repository's default branch could not be read, so nothing is pushed: git"
                " ls-remote answered in bytes that are not UTF-8"
            ) from None
        symrefs: list[str] = []
        for line in answer.splitlines():
            ref, _, name = line.partition("\t")
            if name == "HEAD" and ref.startswith("ref: "):
                symrefs.append(ref)
        if len(symrefs) == 1 and symrefs[0].startswith("ref: refs/heads/"):
            found = symrefs[0].removeprefix("ref: refs/heads/")
            if ghpr.head_branch(found):
                return found
        raise Refused(
            "the repository's default branch could not be read, so nothing is pushed: git"
            " ls-remote named no single branch for HEAD"
        )
    raise Refused(
        "the repository's default branch could not be read, so nothing is pushed: "
        + gitfacts._failure("git ls-remote", done.stderr.decode("utf-8", "replace"),
                            done.returncode)  # fmt: skip
    )


def command(gh: str, url: str, branch: str, lease: str | None) -> list[str]:
    """git's arguments for the push: `refs/heads/<branch>` to the same name, never a tag."""
    ref = f"refs/heads/{branch}"
    forced = [f"--force-with-lease={ref}:{lease}"] if lease is not None else []
    return [*helper(gh), "push", "--no-follow-tags", "--no-recurse-submodules", *forced,
            "--", url, f"{ref}:{ref}"]  # fmt: skip


def run(args: argparse.Namespace) -> int:
    """The call, under the runner's placement only: git's exit code. Every check, the
    default branch read from the repository included, comes before the push starts."""
    try:
        root = clonecheck.placement_root()
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    if root is None:
        raise Refused("maity git push runs only in a session a runner placed; " + ALLOWED)
    check_lease(args.lease)
    try:
        with clonecheck.opened_clone(root) as opened:
            repository, gh = granted(root, None if opened is None else opened.git)
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    branch = branch_of(args.words, root)
    check_origin(root, repository)
    has_branch(root, branch)
    url = url_of(repository)
    default = default_branch(root, gh, url)
    # Unicode case folding here only refuses more: every exact match folds equal too.
    if branch.casefold() == default.casefold():
        raise Refused(
            f"{textsafe.inline(branch)!r} is the repository's default branch: it changes"
            " through a pull request (maity gh), never through a push"
        )
    done = _git(root, command(gh, url, branch, args.lease), TIMEOUT)
    _show(done)
    if done.returncode == 0:
        sys.stdout.write(f"pushed {textsafe.inline(branch)} to {repository}\n")
        sys.stdout.flush()
    return done.returncode


def _show(done: subprocess.CompletedProcess[bytes]) -> None:
    """git's output, cleaned (`textsafe`: the remote's lines are someone else's text) and
    without a URL's userinfo; while a proxy with credentials is set, only the exit code and
    class (`gitfacts._failure`)."""
    stderr = done.stderr.decode("utf-8", "replace")
    if gitfacts._proxy_has_credentials():
        if done.returncode != 0:
            sys.stderr.write(gitfacts._failure("git push failed", stderr, done.returncode) + "\n")
        return
    stdout = done.stdout.decode("utf-8", "replace")
    for stream, data in ((sys.stdout, stdout), (sys.stderr, stderr)):
        if data:
            stream.write(textsafe.clean(without_userinfo(data)))
            stream.flush()
