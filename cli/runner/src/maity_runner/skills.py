"""The Keep the Why skill the runner gives its placements (docs/api.md §15.5, docs/runners.md).

The hub names the skill per placement as `keep_the_why: {source, commit}`: the release tree the
resume packet names, and the git commit of it. The runner fetches exactly that commit with its
own git, outside any sandbox, and keeps the skill's files in `skills_dir/keep-the-why/<key>/`
(`key`: the commit and a hash of the source), laid out as a Claude Code plugin
(`plugin/.claude-plugin/plugin.json`, `plugin/skills/keep-the-why/`), so a session loads it
with `--plugin-dir` and nothing goes into the harness's own settings or skills (where the
agents cannot read this directory, deliver puts the same files below their home, which no
harness loads on its own, tsk-7casfxb7cn49). Git checks every object against
the commit id, so a moved tag changes nothing here. Only regular files are taken, bounded in
number and size, written 0644 in 0755 directories, and a `manifest.json` with each file's
SHA-256 written last marks a copy as complete. A copy is checked against its manifest every
time it is handed out. Nothing in the copy is ever run.

Why the runner and not the session: a placed session cannot write the harness's skills directory
and has no network for an installer (cli/context/runner.md, tsk-172s8y208whg).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
from collections.abc import Collection, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from maity import proc, state
from maity.runner import skillop

from .asuser import AsUser

if sys.platform != "win32":
    import fcntl

# The skill's names and bounds, one set for the runner's copy and the agents' (skillop).
NAME, MANIFEST, PLUGIN = skillop.NAME, skillop.MANIFEST, skillop.PLUGIN
MAX_FILES, MAX_BYTES, MANIFEST_MAX = skillop.MAX_FILES, skillop.MAX_BYTES, skillop.MANIFEST_MAX
KEY, COMMIT = skillop.KEY, skillop.COMMIT
key = skillop.copy_key  # the cached copy's directory name
FETCH_TIMEOUT = 120.0
_BLOB_MODES = ("100644", "100755")  # links (120000) and submodules (160000) are refused
# Only https: the source is the hub's, the transport the runner's choice.
_TRANSPORTS = "https"


class Unavailable(Exception):
    """The skill could not be fetched or checked; the message is for the runner's log."""


def plugin_root(skills_dir: Path, source: str, commit: str) -> Path:
    """What `--plugin-dir` names for this source at this commit."""
    return skills_dir / NAME / key(source, commit) / PLUGIN


def skill_in(plugin: Path) -> Path:
    """The skill itself (`SKILL.md` and its references) in the plugin root `plugin`, as
    `MAITY_KTW_SKILL_DIR` names it (adapters.skill_env)."""
    return plugin / "skills" / NAME


def skill_dir(skills_dir: Path, source: str, commit: str) -> Path:
    """`skill_in` the runner's copy of this source at this commit."""
    return skill_in(plugin_root(skills_dir, source, commit))


def named(placement: Mapping[str, Any]) -> tuple[str, str] | None:
    """The placement's `(source, commit)`, or None when it names no skill (a project without
    Keep the Why, or a hub from before the field). A malformed value is Unavailable."""
    given = placement.get("keep_the_why")
    if given is None:
        return None
    if not isinstance(given, dict):
        raise Unavailable("keep_the_why is not an object")
    source, commit = given.get("source"), given.get("commit")
    if not isinstance(source, str) or not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise Unavailable("keep_the_why does not name an https source and a 40-hex commit")
    return source, commit


def split_source(source: str) -> tuple[str, str]:
    """`(repository URL, path in the tree)` of a `<repository>/tree/<ref>/<path>` source, the
    form the hub derives its Git fallback from (ktw_skill.skill); the ref is not used, the
    commit is. GitLab's `/-/tree/` works too."""
    try:  # a bad authority (`https://[::1/…`) raises ValueError: unavailable, not a crash
        parts = urlsplit(source)
        hostname = parts.hostname
    except ValueError as exc:
        raise Unavailable(f"the skill's source is not a URL: {exc}") from None
    if parts.scheme != "https" or not hostname or parts.query or parts.fragment:
        raise Unavailable("the skill's source is not a plain https URL")
    if "@" in parts.netloc:  # no login in it, empty or not (the review of #2056)
        raise Unavailable("the skill's source names a login; the runner fetches without one")
    repository, _, tree = source.partition("/tree/")
    _ref, _, path = tree.partition("/")
    repository = repository.removesuffix("/-")
    inner = PurePosixPath(path.strip("/"))
    if not tree or not path.strip("/") or any(p in ("", ".", "..") for p in inner.parts):
        raise Unavailable("the skill's source names no path in a tree")
    return repository, str(inner)


ANCHORS = "skills.json"  # in the runner's state directory: {key: the manifest's SHA-256}
# The records, and every install or swap of a copy with its record: start tasks run in threads,
# so two starts of one commit never swap the same copy at once. Reentrant: an install records.
_anchors_lock = threading.RLock()


def ensure(
    skills_dir: Path,
    state_dir: Path,
    source: str,
    commit: str,
    in_use: Collection[str] | None = None,
) -> Path:
    """The plugin root for `source` at `commit`, fetched now when no checked copy is there.

    A copy is handed out only when its manifest's SHA-256 is the one the runner recorded in its
    own state directory (ANCHORS) when it fetched it: the skills directory is beside the state
    directory, and a manifest rewritten there together with the files it names would pass
    `verify` alone (the review of #2056). A recorded copy is never replaced: it is handed out as
    it is, or refused. Without a record (a state directory made anew, the skills directory kept,
    or a `skills.json` that cannot be read), the commit is fetched again: a copy whose manifest
    is the fresh one stays, any other (an older runner's plugin.json, a copy that no longer
    checks out) is replaced by the fresh fetch (`_swap`, tsk-xn6m7cx4ft16), unless a running
    session may be reading it. Sessions read the copy by its path for as long as they run
    (`--plugin-dir`, MAITY_KTW_SKILL_DIR), so a swap under one would give it old and new files
    mixed. `in_use` names those copies (key), as the supervisor's records of its sessions do;
    None when the caller cannot tell, and then no copy is replaced. Unavailable when it cannot
    be fetched or put in place, a copy is not the fresh one and is not replaced, a recorded copy
    does not match its manifest, or the manifest is not the recorded one.

    Everything in `skills_dir/keep-the-why` is reached through that directory opened without
    following a link (`_holder`): a link or anything but a directory there is Unavailable, and
    nothing is written, renamed or removed through it. A copy that is there, even an empty
    directory, is never renamed over: it is kept, refused, or swapped aside first; the look and
    the rename hold `_locked`, also against another runner process sharing the directory."""
    if not COMMIT.fullmatch(commit):
        raise Unavailable("the skill's commit is not a 40-hex commit id")
    name = key(source, commit)
    final = skills_dir / NAME / name
    recorded = _anchors(state_dir).get(name)
    with _holder(skills_dir) as parent:
        if recorded is not None and _exists(parent, name):  # a recorded copy: no fetch at all
            return _kept(parent, name, final, source, commit, recorded)
        repository, path = split_source(source)
        # Fetched and staged in a private directory of its own; only the checked files go into
        # the skills directory, written through `parent`.
        with tempfile.TemporaryDirectory(prefix="maity-skill-") as work:
            staged = Path(work) / "copy"
            _fetch(Path(work) / "git", repository, commit, path, staged)
            _write_plugin(staged, source, commit)
            _write_manifest(staged, source, commit)
            fresh = _sha256(staged / MANIFEST)
            wanted = {p.relative_to(staged).parts: p.read_bytes() for p in _files(staged)}
        with _locked(parent):
            recorded = _anchors(state_dir).get(name)  # read again: another start's?
            if not _exists(parent, name):
                _put(parent, name, final, wanted, replace=False)
            elif recorded is not None:
                return _kept(parent, name, final, source, commit, recorded)
            elif _digest_at(parent, name, final, source, commit) != fresh:
                if in_use is None or name in in_use:
                    raise Unavailable(
                        f"the skill's copy at {final} is not what commit {commit} holds, and is "
                        "not replaced: a running session may be reading it"
                    )
                _put(parent, name, final, wanted, replace=True)
            if _verify_at(parent, name, final, source, commit) != fresh:
                raise Unavailable(f"the skill's copy at {final} is not what commit {commit} holds")
            _record(state_dir, name, fresh)
    return final / PLUGIN


# What `_holder` needs: every call on the skills directory goes through its descriptor, as
# skillop's on the agents' side do (skillop.supported). Where the platform has no such calls
# (Windows), no copy is kept, written or read.
_AT = skillop.supported() and os.mkdir in os.supports_dir_fd and os.stat in os.supports_dir_fd


@contextlib.contextmanager
def _holder(skills_dir: Path) -> Iterator[int]:
    """`skills_dir/keep-the-why`, made when missing, open without following a link, as
    `remove_unused` opens it: Unavailable for a link or anything but a directory there, so no
    write, rename or removal ever goes elsewhere through it (the review of #2669). The
    directories above it may be links (a linked home), as the supervisor resolves them."""
    parent = skills_dir / NAME
    try:
        if _AT:
            skills_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
            with contextlib.suppress(FileExistsError):  # a link there is not followed: it exists
                os.mkdir(parent, 0o755)
    except OSError as exc:
        raise Unavailable(f"{parent} is not a plain directory the runner can use: {exc}") from None
    with _opened(parent) as fd:
        yield fd


@contextlib.contextmanager
def _opened(parent: Path, missing: bool = False) -> Iterator[int]:
    """The directory `parent` (`skills_dir/keep-the-why`) open without following a link, for
    every read of a copy in it as for `ensure` (tsk-6y750whjf96m): Unavailable for a link or
    anything but a directory there; with `missing`, FileNotFoundError when there is none."""
    if not _AT:
        raise Unavailable("the runner keeps the skill's copies only where it can open "
                          "their directory without following a link")  # fmt: skip
    try:
        fd = os.open(parent, skillop.FOLDER | skillop.NOFOLLOW)
    except FileNotFoundError:
        if missing:
            raise
        raise Unavailable(f"{parent} is not a plain directory the runner can use: none") from None
    except OSError as exc:
        raise Unavailable(f"{parent} is not a plain directory the runner can use: {exc}") from None
    try:
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def _locked(parent: int) -> Iterator[None]:
    """`_anchors_lock` for the start threads of this runner, and an exclusive `flock` on the
    open skills directory for another runner process sharing it (another configuration of the
    same user): the look at a copy's name and the rename onto it are one step for both. A
    filesystem without `flock` goes on without it; a rename still never lands on a copy that
    holds files (ENOTEMPTY or EEXIST)."""
    with _anchors_lock:
        held = False
        if sys.platform != "win32":  # _AT: no copy is written there
            with contextlib.suppress(OSError):
                fcntl.flock(parent, fcntl.LOCK_EX)
                held = True
        try:
            yield
        finally:
            if held and sys.platform != "win32":
                with contextlib.suppress(OSError):
                    fcntl.flock(parent, fcntl.LOCK_UN)


def _exists(parent: int, name: str) -> bool:
    """Anything at `name` in `parent`, an empty directory or a link included."""
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise Unavailable(f"the skill's copy {name} cannot be looked at: {exc}") from None
    return True


def _verify_at(parent: int, name: str, final: Path, source: str, commit: str) -> str:
    """`verify` on the copy `name` in the open `parent`; the manifest's SHA-256."""
    fd = _copy_at(parent, name, final)
    try:
        return _checked(fd, final, source, commit)
    finally:
        os.close(fd)


def _copy_at(parent: int, name: str, final: Path) -> int:
    """The copy `name` in the open `parent`, opened without following a link."""
    try:
        return os.open(name, skillop.FOLDER | skillop.NOFOLLOW, dir_fd=parent)
    except OSError:
        raise Unavailable(f"{final} in the skill's copy is not a plain directory") from None


def _checked(fd: int, final: Path, source: str, commit: str) -> str:
    """skillop.verify on the open copy `fd`, within the fetch's bounds; Unavailable for a
    mismatch."""
    try:
        return skillop.verify(fd, final, source, commit, MAX_FILES, MAX_BYTES, MANIFEST_MAX)
    except skillop.Mismatch as exc:
        raise Unavailable(str(exc)) from None


def _digest_at(parent: int, name: str, final: Path, source: str, commit: str) -> str | None:
    try:
        return _verify_at(parent, name, final, source, commit)
    except Unavailable:
        return None


def _kept(parent: int, name: str, final: Path, source: str, commit: str, recorded: str) -> Path:
    """A recorded copy, handed out as it is or refused; never fetched for or replaced."""
    if _verify_at(parent, name, final, source, commit) == recorded:
        return final / PLUGIN
    raise Unavailable(f"the skill's copy at {final} is not the one the runner fetched")


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _put(
    parent: int, name: str, final: Path, wanted: dict[tuple[str, ...], bytes], replace: bool
) -> None:
    """`wanted` written into a fresh `.fetch-` directory in `parent` (0644 files in 0755
    directories, checked to hold exactly that), then renamed to `name`: onto nothing, or with
    `replace` by `_swap`. The staging directory goes on any failure; one a killed process left
    is a `.fetch-` leftover for `gc --skills`."""
    stage = f".fetch-{secrets.token_hex(8)}"
    try:
        os.mkdir(stage, 0o700, dir_fd=parent)
        try:
            fd = os.open(stage, skillop.FOLDER | skillop.NOFOLLOW, dir_fd=parent)
            try:
                for parts, data in wanted.items():
                    skillop._write_into(fd, parts, data)
                skillop._open_up(fd)
                skillop._verify_staged(fd, wanted)
            finally:
                os.close(fd)
            if replace:
                _swap(parent, stage, name, final)
            else:
                os.rename(stage, name, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            with contextlib.suppress(OSError):
                skillop._remove_tree(parent, stage)  # gone already once it is in place
    except (OSError, skillop.Mismatch) as exc:
        raise Unavailable(f"cannot put the skill at {final}: {exc}") from None


def _swap(parent: int, stage: str, name: str, final: Path) -> None:
    """`name` replaced by `stage`, both in the open `parent`: the old copy renamed aside (to
    `<stage>-aside`), then the new one into its place, then the old one removed. A session
    reading the old copy keeps the files it has open (POSIX). A rename that fails (on Windows a
    directory with a file open in it cannot be renamed) leaves the old copy, or puts it back,
    and answers Unavailable, as before the swap. A process that dies between the two renames
    leaves no copy at `name` and the old one in a `.fetch-` leftover: the next start fetches as
    for a first copy, and `gc --skills` removes the leftover."""
    aside = f"{stage}-aside"
    try:
        os.rename(name, aside, src_dir_fd=parent, dst_dir_fd=parent)
    except OSError as exc:
        raise Unavailable(f"cannot set the skill's old copy at {final} aside: {exc}") from None
    try:
        os.rename(stage, name, src_dir_fd=parent, dst_dir_fd=parent)
    except BaseException as exc:
        with contextlib.suppress(OSError):
            os.rename(aside, name, src_dir_fd=parent, dst_dir_fd=parent)  # the old copy back
        if not isinstance(exc, OSError):
            raise
        raise Unavailable(f"cannot put the skill's new copy at {final}: {exc}") from None
    with contextlib.suppress(OSError):  # best effort: a leftover is gc's
        skillop._remove_tree(parent, aside)


def _anchors(state_dir: Path) -> dict[str, str]:
    try:
        found = state.load_state(state_dir, name=ANCHORS)
    except (OSError, ValueError, state.StateError):
        return {}
    return {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, str)}


def _record(state_dir: Path, name: str, digest: str) -> None:
    """Unavailable when the record cannot be written: the copy is then not handed out, rather
    than a StateError escaping the start (the review of #2056)."""
    with _anchors_lock:
        found = _anchors(state_dir)
        found[name] = digest
        try:
            state.save_state(state_dir, found, name=ANCHORS)
        except (OSError, state.StateError) as exc:
            raise Unavailable(f"cannot record the skill's copy in {state_dir}: {exc}") from None


def verify(copy: Path, source: str, commit: str) -> str:
    """The copy of `source` at `commit`, as its manifest says, and every file the manifest
    names, with its hash, and nothing else: the copy, its plugin
    root and every directory below are real directories, the manifest and every file regular
    files, none a link, within the same bounds as at the fetch (the review of #2056). A file is
    opened without following a link and without waiting on a FIFO, and its type is checked on
    the open descriptor before anything is read. One check for the runner's copy and the one on
    the agents' side (skillop.verify); the manifest's SHA-256. The directory holding the copy
    (`skills_dir/keep-the-why`) is opened as `ensure` opens it, so a link or no directory there
    is Unavailable, never read (tsk-6y750whjf96m)."""
    with _opened(copy.parent) as parent:
        return _verify_at(parent, copy.name, copy, source, commit)


def payload(copy: Path) -> str:
    """skillop.payload of the runner's copy at `copy`, reached as `verify` reaches it: what
    `deliver` sends to the agents' side."""
    with _opened(copy.parent) as parent:
        return skillop.payload(copy, copy.name, parent)


def recorded_payload(copy: Path, state_dir: Path, source: str, commit: str) -> str:
    """`payload` of the runner's copy at `copy`, handed out as `ensure` hands out a recorded
    copy (`_kept`): only when its manifest's SHA-256 is the one the runner recorded, checked
    in the opened directory the document is then read from, and the document's own manifest
    held against that record too (skillop.document_digest), as `deliver` holds the copy the
    agents' side put. What a Codex launch sends to the agents' side (adapters.codex_skill).
    Unavailable otherwise, and without a record."""
    recorded = _recorded(state_dir, copy.name)
    with _opened(copy.parent) as parent:
        _kept(parent, copy.name, copy, source, commit, recorded)
        document = skillop.payload(copy, copy.name, parent)
    try:
        sent = skillop.document_digest(json.loads(document))
    except skillop.Mismatch as exc:
        raise Unavailable(str(exc)) from None
    if sent != recorded:
        raise Unavailable(f"the skill's copy at {copy} is not the one the runner fetched")
    return document


def _recorded(state_dir: Path, name: str) -> str:
    """The manifest's SHA-256 the runner recorded for its copy `name` (ANCHORS); Unavailable
    without one."""
    recorded = _anchors(state_dir).get(name)
    if recorded is None:  # ensure records every copy it hands out
        raise Unavailable(f"the runner holds no record of the skill's copy {name}")
    return recorded


def deliver(
    as_user: AsUser,
    home: Path,
    skills_dir: Path,
    state_dir: Path,
    source: str,
    commit: str,
    in_use: Collection[str] | None = None,
) -> Path:
    """The plugin root of `source` at `commit` on the agents' side, below their `home`
    (skillop.AGENT_SKILLS), for a target whose agents cannot read the runner's own copy: the
    agent_user layout and an ssh host (tsk-7casfxb7cn49). The runner fetches and checks its own
    copy first (`ensure`); the agents' copy is handed out only when its manifest's SHA-256 is
    the one the runner recorded for it. A missing or different one is put again from the
    runner's copy, once. Unavailable for anything that keeps it from being had, so a start
    goes on without the skill and is never counted as a crash (the review of #2089): a failed
    op (OSError, scratchop.Unsupported for an ssh host's `maity` without the skill ops,
    skillop.OnTheWay for a link below the agents' home, a timeout), an answer that cannot be
    decoded (ValueError), and a cached file that turned unreadable since the check
    (skillop.Mismatch while packaging). `in_use` as for `ensure`, for the runner's own copy."""
    root = ensure(skills_dir, state_dir, source, commit, in_use)
    name = key(source, commit)
    recorded = _recorded(state_dir, name)
    try:
        return _deliver(as_user, home, root, name, source, commit, recorded)
    except (OSError, ValueError, subprocess.SubprocessError, skillop.Mismatch) as exc:
        raise Unavailable(f"the skill's copy could not be put below {home}: {exc}") from None


def _deliver(
    as_user: AsUser, home: Path, root: Path, name: str, source: str, commit: str, recorded: str
) -> Path:
    copy = skillop.agent_copy(home, name)
    found = as_user.skill_check(home, name, source, commit)
    if found.get("result") == "ok" and found.get("digest") == recorded:
        return copy / PLUGIN
    put = as_user.skill_put(home, payload(root.parent))
    if put.get("digest") != recorded:
        raise Unavailable(f"the skill's copy put at {copy} is not the one the runner fetched")
    again = as_user.skill_check(home, name, source, commit)
    if again.get("result") != "ok" or again.get("digest") != recorded:
        why = again.get("why") or again.get("result")
        raise Unavailable(f"the skill's copy at {copy} does not hold after it was put: {why}")
    return copy / PLUGIN


def copies(skills_dir: Path, state_dir: Path) -> list[tuple[str, str, str, str]]:
    """The copies in the runner's skills directory, for `maity-runner check`: (key, source,
    commit, state), the state `ok` (whole, and the manifest the runner recorded), `unrecorded`
    (no record: the next start fetches the commit again, and replaces the copy when the fresh
    manifest differs) or `changed` with why
    (not handed out until fetched again). Nothing is fetched; the agents'-side copies are
    checked at every start against the same records. `skills_dir/keep-the-why` is read as
    `ensure` opens it: none there is no copy, and a link or anything but a directory there is
    Unavailable (tsk-6y750whjf96m)."""
    found: list[tuple[str, str, str, str]] = []
    try:
        with _opened(skills_dir / NAME, missing=True) as parent:
            names = sorted(e for e in os.listdir(parent) if KEY.fullmatch(e))
            anchors = _anchors(state_dir)
            for name in names:
                found.append(_listed(parent, skills_dir / NAME / name, anchors))
    except FileNotFoundError:
        pass
    except OSError as exc:  # the directory cannot be listed
        raise Unavailable(f"{skills_dir / NAME} cannot be listed: {exc}") from None
    return found


def _listed(parent: int, copy: Path, anchors: Mapping[str, str]) -> tuple[str, str, str, str]:
    """`copies` for the copy `copy`, in the open `parent`."""
    name = copy.name
    try:
        fd = _copy_at(parent, name, copy)
    except Unavailable as exc:
        return (name, "", "", f"changed: {exc}")
    try:
        try:
            raw = skillop._read_at(fd, MANIFEST, MANIFEST_MAX, copy / MANIFEST, MAX_BYTES)
            manifest = json.loads(raw.decode("utf-8"))
            source, commit = str(manifest.get("source", "")), str(manifest.get("commit", ""))
        except (skillop.Mismatch, ValueError, AttributeError):
            return (name, "", "", "changed: no manifest the runner wrote")
        try:
            digest = _checked(fd, copy, source, commit)
        except Unavailable as exc:
            return (name, source, commit, f"changed: {exc}")
    finally:
        os.close(fd)
    recorded = anchors.get(name)
    if key(source, commit) != name:
        state_text = "changed: its manifest names another source or commit than its name"
    elif recorded is None:
        state_text = "unrecorded"
    elif recorded != digest:
        state_text = "changed: its manifest is not the one the runner recorded"
    else:
        state_text = "ok"
    return (name, source, commit, state_text)


def _read(path: Path, limit: int) -> bytes:
    """skillop.read_path: a regular file's bytes, at most `limit` of them, refused rather than
    waited on or followed; Unavailable otherwise."""
    try:
        return skillop.read_path(path, limit)
    except skillop.Mismatch as exc:
        raise Unavailable(str(exc)) from None


def _sha256(path: Path) -> str:
    return hashlib.sha256(_read(path, MAX_BYTES + MANIFEST_MAX)).hexdigest()


# What the runner's own environment may give each of its network calls (git here and for a
# clone's lock, the venv and pip runs in venvs.py): the basics, and the standard proxy and
# trust-root variables an operator sets for the runner's network (the review of #2056).
NETWORK_ENV = (
    "PATH", "HOME", "LANG",
    "https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY",
    "no_proxy", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
)  # fmt: skip
# git also gets its own two trust-root variables; of git's variables only these, and no git
# configuration: the rest could change the transport or run something.
_GIT_ENV = (*NETWORK_ENV, "GIT_SSL_CAINFO", "GIT_SSL_CAPATH")


def network_env(names: tuple[str, ...] = NETWORK_ENV) -> dict[str, str]:
    """The variables of the runner's own environment that `names` keeps."""
    return {k: v for k, v in os.environ.items() if k in names}


def failure(program: str, done: subprocess.CompletedProcess[bytes]) -> str:
    """The line a call that exited non-zero leaves: its code and the last line it wrote to
    stderr, at most 200 characters."""
    said = done.stderr.decode("utf-8", "replace").strip().splitlines()
    return f"{program} exited {done.returncode}: {(said or [''])[-1][:200]}"


def git(git_dir: Path, *args: str, binary: bool = False) -> Any:
    """git on the runner's own bare repository for this fetch: no prompt, no system or user
    configuration, no hooks, https only; the runner's proxy and trust roots as its environment
    names them (NETWORK_ENV and git's own two)."""
    program = proc.program("git")
    if program is None:
        raise Unavailable("git is not installed for the runner")
    env = {
        **network_env(_GIT_ENV),
        **proc.NO_PROMPT,
        "GIT_ALLOW_PROTOCOL": proc.allowed(_TRANSPORTS),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_DIR": str(git_dir),
    }
    command = [program, "-c", f"core.hooksPath={os.devnull}", *args]
    try:
        done = subprocess.run(
            command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=FETCH_TIMEOUT, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unavailable(f"git {args[0]} failed: {exc}") from None
    if done.returncode != 0:
        raise Unavailable(failure(f"git {args[0]}", done))
    return done.stdout if binary else done.stdout.decode("utf-8", "replace")


def bare_fetch(git_dir: Path, repository: str, ref: str) -> None:
    """`ref` of `repository` (a commit, a branch or HEAD), one commit deep and without tags, into
    the runner's own bare repository `git_dir`, made there if it is not yet."""
    git(git_dir, "init", "--quiet", "--bare", str(git_dir))
    git(git_dir, "fetch", "--quiet", "--depth", "1", "--no-tags", "--", repository, ref)


def _fetch(git_dir: Path, repository: str, commit: str, path: str, into: Path) -> None:
    """The files under `path` at `commit`, as git has them, into `into/plugin/skills/<NAME>`."""
    bare_fetch(git_dir, repository, commit)
    if git(git_dir, "rev-parse", "--verify", f"{commit}^{{commit}}").strip() != commit:
        raise Unavailable(f"the fetch did not bring commit {commit}")
    listed = git(git_dir, "ls-tree", "-r", "-l", "-z", commit, "--", f"{path}/")
    entries = [e for e in listed.split("\0") if e]
    if not entries:
        raise Unavailable(f"commit {commit} has no {path}/")
    if len(entries) > MAX_FILES:
        raise Unavailable(f"the skill has more than {MAX_FILES} files")
    target = skill_in(into / PLUGIN)
    total = 0
    for entry in entries:
        meta, _, name = entry.partition("\t")
        mode, kind, blob, size = meta.split()
        relative = PurePosixPath(name).relative_to(path)
        if mode not in _BLOB_MODES or kind != "blob":
            raise Unavailable(f"the skill holds {name} as {mode} {kind}, not a plain file")
        if any(part in ("", ".", "..") or part.startswith(".git") for part in relative.parts):
            raise Unavailable(f"the skill holds a path the runner does not write: {name}")
        total += int(size)
        if total > MAX_BYTES:
            raise Unavailable(f"the skill is larger than {MAX_BYTES} bytes")
        data = git(git_dir, "cat-file", "blob", blob, binary=True)
        out = target / relative.as_posix()
        out.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        _write(out, data)
    if not (target / "SKILL.md").is_file():
        raise Unavailable(f"commit {commit} has no {path}/SKILL.md")


def _write(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
    os.chmod(path, 0o644)  # whatever the umask


def _write_plugin(into: Path, source: str, commit: str) -> None:
    """The plugin's manifest, so Claude Code takes the directory with `--plugin-dir`."""
    meta = into / PLUGIN / ".claude-plugin"
    meta.mkdir(parents=True, exist_ok=True, mode=0o755)
    plugin = {
        "name": NAME,
        "version": commit[:12],
        "description": f"Keep the Why, delivered by maity-runner from {source} at {commit}",
    }
    _write(meta / "plugin.json", (json.dumps(plugin, indent=2) + "\n").encode("utf-8"))
    for directory in [into / PLUGIN, *(p for p in (into / PLUGIN).rglob("*") if p.is_dir())]:
        os.chmod(directory, 0o755)  # noqa: S103 - read by the session, written by nobody but us


def _write_manifest(into: Path, source: str, commit: str) -> None:
    files = {
        p.relative_to(into).as_posix(): _sha256(p)
        for p in sorted((into / PLUGIN).rglob("*"))
        if p.is_file()
    }
    manifest = {"source": source, "commit": commit, "files": files}
    _write(into / MANIFEST, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))


def forget(state_dir: Path, names: set[str]) -> None:
    """The records (ANCHORS) of removed copies dropped: a copy fetched again later is recorded
    anew, and the file does not grow with every pin the hub ever named."""
    if not names:
        return
    with _anchors_lock:
        found = _anchors(state_dir)
        kept = {k: v for k, v in found.items() if k not in names}
        if kept != found:
            state.save_state(state_dir, kept, name=ANCHORS)


def remove_unused(
    skills_dir: Path, keep: set[str], failed: list[str] | None = None, state_dir: Path | None = None
) -> list[str]:
    """The cached copies (`key`) and `.fetch-` leftovers not in `keep`, removed; returns them.
    For `gc`. The directory holding them is opened without following a link (OSError for a
    link there), and each entry is removed as skillop removes the agents' copies: a link or
    file unlinked, never entered, a directory with the owner's access restored on every level
    (the review of #2093). An entry that cannot be removed goes into `failed`, and the others
    are still removed. The listing and the removal hold `_locked`, as a start's look and rename
    do, so a copy a start is swapping is not removed under it; with `state_dir`, the records of
    exactly the ones that went are forgotten (`forget`) before the lock is let go, so a start
    that puts and records one of them again right after keeps its record (tsk-6y750whjf96m)."""
    removed: list[str] = []
    try:
        with _opened(skills_dir / NAME, missing=True) as parent, _locked(parent):
            try:
                for name in sorted(os.listdir(parent)):
                    if name in keep or not (KEY.fullmatch(name) or name.startswith(".fetch-")):
                        continue
                    try:
                        skillop._remove_tree(parent, name)
                    except OSError as exc:
                        if failed is not None:
                            failed.append(f"{name} ({exc})")
                        continue
                    removed.append(name)
            finally:
                if state_dir is not None:  # under the same lock: a start records only after
                    forget(state_dir, set(removed))
    except FileNotFoundError:
        pass
    except Unavailable as exc:  # a link or no directory there: an OSError for `gc`, as before
        raise OSError(str(exc)) from None
    return removed
