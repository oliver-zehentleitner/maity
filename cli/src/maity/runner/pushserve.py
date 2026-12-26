"""Serving a Codex placement's push requests, on the agents' side, outside any sandbox.

Codex's `maity` runs inside its sandbox, which has no network and no way to the push key's
ssh agent. Its `maity git push` writes a push request into the clone's `.git/maity` and waits
for the answer (`maity.gitpush`, "The push request of a Codex placement" in docs/runners.md).
The runner's supervisor calls `serve` once per tick for each live Codex placement it offered a
push key, in a thread of its own, as the agents' user (directly in the `single` layout, through
`sudo` as `python -I -m maity.runner.pushserve serve …` in the `agent_user` layout). One call
serves at most one request, the oldest:

1. the clone opened without following a link, its `.git` opened from that descriptor without
   following one and taken only as the directory whose device and inode the runner recorded at
   the session's start, and `.git/maity` opened from that one the same way;
2. the oldest `push-request-<id>` (by its last change, then its name) taken by a rename to a
   name of the runner's own (`.push-taken-<id>-<random>`) and only then read, as a regular
   file of at most `gitpush.REQUEST_MAX` bytes, and removed; a request its call took back
   meanwhile is simply gone, and the next one is looked at;
3. read with the request's one reading rule (`gitpush.request_fields`); the id in the line must
   be the id in the file's name;
4. `maity git push origin <branch>` run outside the sandbox, by this interpreter, in the clone,
   with an environment of its own: the placement, the clone's `.git` with its device and inode,
   and the runner's directory for the agent (`agents/<placement>/git`) as maity's private
   directory, where the runner wrote the trusted `push`, `push_ssh`, `git` and `scratch`
   records. So `gitpush.run` makes every check it makes for Claude Code (one repository, a
   branch to the same name, no default branch, no tag, no refspec) and pushes over the same
   fixed ssh argument list through the placement's ssh agent. Nothing of the request but the
   branch's name reaches it, and that only after `check_branch`;
5. the answer (`gitpush.answer_bytes`: the run's exit code and output) written to a new file
   beside its slot and renamed into `push-answer-<id>`.

A request not of maity's form under a well-formed name is answered with a refusal, so its call
does not wait in vain. Every name in `.git/maity` is opened, renamed or removed through the
directory's descriptor, never followed. `clear` empties the channel: every request, answer and
name of the runner's there, and the runner's mark (`gitpush.PUSH_REQUESTS`), at every Codex
start that offers no key and once the session is gone. `start`, at a start that offers one,
empties it the same way and then writes the mark last, through the same checked descriptor
(a temporary name of the runner's renamed onto the mark), never by a path.

What comes back to the runner is one JSON object with fixed words and numbers only, never a
branch or a path from the agents' side: `{"served": <exit code> | null, "malformed": bool,
"unanswered": bool, "skipped": <code> | null}`.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from maity import clonecheck, fdwalk, gitpush
from maity.session import EXIT_ERROR, EXIT_REFUSED

# The runner's own name for a request it took (step 2), and for an answer it is writing (step
# 5): a dot first and a random part, so no name the session's maity writes or reads is one.
TAKEN = ".push-taken-"
WRITING = ".push-answer-"
# The runner's own name for the mark it is writing (`start`), renamed onto `push_requests`.
MARKING = ".push-mark-"
_OWN = re.compile(r"\.push-(?:(?:taken|answer)-[0-9a-f]{16}-[0-9a-f]{16}|mark-[0-9a-f]{16})")
# How long the push's own run may take: the agent's whole wait (`gitpush.WAIT`), after which
# nobody waits for the answer any more. The run is then ended, its whole process group.
RUN_TIMEOUT = gitpush.WAIT
# Why nothing was looked at, fixed codes the runner logs as they are.
SKIPPED = ("unsupported", "missing", "link_on_the_way", "replaced", "unopenable", "bad_channel")
# The ops the supervisor runs, and the time it gives one through sudo: the run's own and a
# minute for the rest (taking the request, writing the answer, the interpreter's start).
OPS = ("serve", "clear", "start")
OP_TIMEOUT = RUN_TIMEOUT + 60.0
# `clear` and `start` run no push: a minute is theirs.
SHORT_TIMEOUT = 60.0


class Skipped(Exception):
    """The way to the clone's `.git/maity` cannot be taken safely; its one argument is a code
    from SKIPPED."""


@dataclass(frozen=True)
class Channel:
    """What the runner hands over for one placement: the clone (an absolute path of the
    runner's), the device and inode of its `.git` as the session's start found them, the
    placement's id, the runner's directory for the agent (`agents/<placement>/git`) and the
    agents' PATH."""

    clone: str
    device: int
    inode: int
    placement: str
    records: str
    path: str = ""

    def problem(self) -> str | None:
        """Why this is no channel the runner hands over, or None."""
        if not os.path.isabs(self.clone) or not os.path.isabs(self.records):
            return "bad_channel"
        if clonecheck.PLACEMENT_ID.fullmatch(self.placement) is None:
            return "bad_channel"
        if self.device < 0 or self.inode <= 0:
            return "bad_channel"
        return None


# The push's run: the channel and the request's branch in, the exit code and output out.
Pusher = Callable[[Channel, str], tuple[int, str]]


def supported() -> bool:
    """Whether this system opens, renames, links and removes names relative to a directory's
    descriptor without following a link (fdwalk), which every step here needs."""
    return sys.platform != "win32" and fdwalk.supported([os.rename, os.unlink])


def _open_maity(channel: Channel) -> int:
    """The descriptor of the clone's `.git/maity` (step 1); Skipped when the way there cannot
    be taken safely."""
    try:
        top = os.open(channel.clone, fdwalk.DIRECTORY | fdwalk.NOFOLLOW)
    except FileNotFoundError:
        raise Skipped("missing") from None
    except OSError as exc:
        link = exc.errno in (errno.ELOOP, errno.EMLINK, errno.ENOTDIR)
        raise Skipped("link_on_the_way" if link else "unopenable") from None
    try:
        git = _step(top, ".git")
        try:
            found = os.fstat(git)
            if (found.st_dev, found.st_ino) != (channel.device, channel.inode):
                raise Skipped("replaced")
            return _step(git, "maity")
        finally:
            fdwalk.release(git)
    finally:
        fdwalk.release(top)


def _step(fd: int, name: str) -> int:
    """`name` opened in `fd` as a directory, never through a link; Skipped otherwise."""
    try:
        return fdwalk.open_at(fd, name)
    except fdwalk.StepError as exc:
        codes = {"link": "link_on_the_way", "missing": "missing", "not_dir": "link_on_the_way"}
        raise Skipped(codes.get(exc.kind, "unopenable")) from None


def _requests(folder: int) -> list[str]:
    """The waiting requests' names, the oldest first (last change, then name)."""
    found: list[tuple[int, str]] = []
    with os.scandir(folder) as entries:
        names = [entry.name for entry in entries if gitpush.REQUEST_SLOT.fullmatch(entry.name)]
    for name in names:
        try:
            found.append((os.stat(name, dir_fd=folder, follow_symlinks=False).st_mtime_ns, name))
        except FileNotFoundError:
            continue  # taken back meanwhile
    return [name for _, name in sorted(found)]


_GONE = object()


def _take(folder: int, name: str) -> bytes | None | object:
    """The request `name` taken (step 2): its bytes, None when it is no regular file of at most
    REQUEST_MAX bytes, _GONE when its call took it back first."""
    own = f"{TAKEN}{name.removeprefix(gitpush.REQUEST + '-')}-{secrets.token_hex(8)}"
    try:
        os.rename(name, own, src_dir_fd=folder, dst_dir_fd=folder)
    except FileNotFoundError:
        return _GONE
    try:
        return fdwalk.read_regular(folder, own, gitpush.REQUEST_MAX)
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(own, dir_fd=folder)


def _answer(folder: int, request_id: str, code: int, output: str) -> None:
    """The answer to `request_id` written beside its slot and renamed into it (step 5). OSError
    when it cannot be: a directory planted in the slot, a full disk."""
    data = gitpush.answer_bytes(request_id, code, output)
    own = f"{WRITING}{request_id}-{secrets.token_hex(8)}"
    handle = os.open(own, os.O_WRONLY | os.O_CREAT | os.O_EXCL | fdwalk.NOFOLLOW, 0o600,
                     dir_fd=folder)  # fmt: skip
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        os.rename(own, gitpush.answer_name(request_id), src_dir_fd=folder, dst_dir_fd=folder)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(own, dir_fd=folder)
        raise


def run_push(channel: Channel, branch: str) -> tuple[int, str]:
    """`maity git push origin <branch>` outside the sandbox (step 4): this interpreter's maity,
    in the clone, with only the environment below, its own process group, at most RUN_TIMEOUT
    seconds. Its exit code and what it printed, both streams in the order they came."""
    try:
        import pwd

        home = pwd.getpwuid(os.geteuid()).pw_dir
    except (ImportError, KeyError):
        home = "/"
    env = {
        "PATH": channel.path or os.defpath,
        "HOME": home,
        "LANG": "C.UTF-8",
        clonecheck.PLACEMENT_ENV: channel.placement,
        "GIT_COMMON_DIR": os.path.join(channel.clone, ".git"),
        clonecheck.GIT_DEVICE_ENV: str(channel.device),
        clonecheck.GIT_INODE_ENV: str(channel.inode),
        clonecheck.GIT_PRIVATE_ENV: channel.records,
    }
    # maity's own command, by the names its parser takes: maity's git then runs only through
    # proc.GIT, the one guarded git call site (tests/test_confinement.py).
    argv = [sys.executable, "-I", "-m", "maity", gitpush.COMMAND, gitpush.COMMAND_PUSH,
            gitpush.REMOTE, branch]  # fmt: skip
    try:
        child = subprocess.Popen(  # noqa: S603 - a fixed argv; the branch passed check_branch
            argv, cwd=channel.clone, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        )  # fmt: skip
    except OSError as exc:
        return EXIT_ERROR, f"the runner could not start maity git push ({exc.strerror})\n"
    try:
        output, _ = child.communicate(timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(child.pid, signal.SIGKILL)
        child.communicate()
        return EXIT_ERROR, (
            f"the runner ended maity git push after {int(RUN_TIMEOUT)} s: it did not finish\n"
        )
    code = child.returncode if 0 <= child.returncode <= 255 else EXIT_ERROR
    return code, output.decode("utf-8", "replace")


def serve(channel: Channel, pusher: Pusher = run_push) -> dict[str, Any]:
    """At most one request served, the oldest (module docstring, steps 1 to 5)."""
    answer: dict[str, Any] = {
        "served": None, "malformed": False, "unanswered": False, "skipped": None,
    }  # fmt: skip
    wrong = channel.problem() or (None if supported() else "unsupported")
    if wrong is not None:
        answer["skipped"] = wrong
        return answer
    try:
        folder = _open_maity(channel)
    except Skipped as exc:
        answer["skipped"] = str(exc)
        return answer
    try:
        _serve_one(folder, channel, pusher, answer)
    except OSError:
        answer["skipped"] = "unopenable"
    finally:
        fdwalk.release(folder)
    return answer


def _serve_one(folder: int, channel: Channel, pusher: Pusher, answer: dict[str, Any]) -> None:
    """Steps 2 to 5 for the oldest request still there, into `answer`. An answer that cannot
    be written is said (`unanswered`); its call's wait ends without one."""
    for name in _requests(folder):
        request_id = name.removeprefix(gitpush.REQUEST + "-")
        data = _take(folder, name)
        if data is _GONE:
            continue
        try:
            if not isinstance(data, bytes):
                raise gitpush.Refused("no plain file")
            said, branch = gitpush.request_fields(data)
            if said != request_id:
                raise gitpush.Refused("another id")
        except gitpush.Refused:
            answer["malformed"] = True
            code, output = EXIT_REFUSED, (
                "refused: the push request is not one maity writes (one line"
                f" `{gitpush.REQUEST_FORM} <id> <branch>` whose id is the file's), so nothing"
                " was pushed\n"
            )
        else:
            code, output = pusher(channel, branch)
            answer["served"] = code
        try:
            _answer(folder, request_id, code, output)
        except OSError:
            answer["unanswered"] = True
        return


def clear(channel: Channel) -> dict[str, Any]:
    """The channel emptied: every request, answer and name of the runner's in `.git/maity`
    removed, and the runner's mark, each unlinked by its name through the directory's
    descriptor (a directory planted under such a name stays). How many names went."""
    return _in_maity(channel, mark=False)


def start(channel: Channel) -> dict[str, Any]:
    """A start that offered the placement a key: the channel emptied as `clear` does, then the
    mark `push_requests` (`v1`) written last, through the same descriptor of the `.git/maity`
    whose `.git` is the one the start recorded: a temporary name of the runner's, never
    following a link, renamed onto the mark. `skipped` when either cannot be done."""
    return _in_maity(channel, mark=True)


def _in_maity(channel: Channel, mark: bool) -> dict[str, Any]:
    answer: dict[str, Any] = {"removed": 0, "skipped": None}
    wrong = channel.problem() or (None if supported() else "unsupported")
    if wrong is not None:
        answer["skipped"] = wrong
        return answer
    try:
        folder = _open_maity(channel)
    except Skipped as exc:
        answer["skipped"] = str(exc)
        return answer
    try:
        answer["removed"] = _clear_in(folder)
        if mark:
            _mark(folder)
    except OSError:
        answer["skipped"] = "unopenable"
    finally:
        fdwalk.release(folder)
    return answer


def _clear_in(folder: int) -> int:
    """`clear`'s removals in the open `.git/maity`; how many names went. OSError when the
    directory cannot be listed."""
    removed = 0
    with os.scandir(folder) as entries:
        names = [entry.name for entry in entries]
    for name in names:
        if not (
            name == gitpush.PUSH_REQUESTS
            or gitpush.REQUEST_SLOT.fullmatch(name)
            or gitpush.ANSWER_SLOT.fullmatch(name)
            or _OWN.fullmatch(name)
        ):
            continue
        try:
            if stat.S_ISDIR(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode):
                continue
            os.unlink(name, dir_fd=folder)
            removed += 1
        except OSError:
            continue
    return removed


def _mark(folder: int) -> None:
    """The mark written beside its name and renamed onto it, in the open `.git/maity`. OSError
    when it cannot be (a directory planted under the mark's name, a full disk)."""
    own = f"{MARKING}{secrets.token_hex(8)}"
    handle = os.open(own, os.O_WRONLY | os.O_CREAT | os.O_EXCL | fdwalk.NOFOLLOW, 0o600,
                     dir_fd=folder)  # fmt: skip
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(f"{gitpush.REQUEST_FORM}\n".encode())
        os.rename(own, gitpush.PUSH_REQUESTS, src_dir_fd=folder, dst_dir_fd=folder)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(own, dir_fd=folder)
        raise


def run_op(op: str, channel: Channel) -> dict[str, Any]:
    """One of OPS on `channel`, in this process."""
    if op == "serve":
        return serve(channel)
    if op == "start":
        return start(channel)
    if op == "clear":
        return clear(channel)
    raise ValueError(f"no push request op {op!r}")


def main(argv: Sequence[str] | None = None) -> int:
    """`serve|clear|start --clone C --device D --inode I --placement P --records R
    [--path PATH]`: one JSON line on stdout. 2 for words it does not take."""
    args = list(sys.argv[1:] if argv is None else argv)
    usage = (
        "usage: pushserve serve|clear|start --clone DIR --device N --inode N --placement ID"
        " --records DIR [--path PATH]"
    )
    if not args or args[0] not in OPS or len(args) % 2 != 1:
        print(usage, file=sys.stderr)
        return 2
    given = dict(zip(args[1::2], args[2::2], strict=True))
    needed = {"--clone", "--device", "--inode", "--placement", "--records"}
    if not needed <= set(given) or not set(given) <= needed | {"--path"}:
        print(usage, file=sys.stderr)
        return 2
    try:
        channel = Channel(
            given["--clone"], int(given["--device"]), int(given["--inode"]),
            given["--placement"], given["--records"], given.get("--path", ""),
        )  # fmt: skip
    except ValueError:
        print(usage, file=sys.stderr)
        return 2
    done = run_op(args[0], channel)
    print(json.dumps(done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
