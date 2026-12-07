"""A Codex placement's app-server daemon, stopped before each start (card tsk-n6sajs3gyh8h):
the runner's half. The updater loop is ended on the agents' side by `maity.runner.codexd`
(`end_updater`, `maity runner codexd end-updater` where the runner is not that user); the
module docstring there says why and how.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from maity.runner.codexd import CHECK_TIMEOUT as CHECK_TIMEOUT
from maity.runner.codexd import DEADLINE as DEADLINE
from maity.runner.codexd import QUIET as QUIET
from maity.runner.codexd import STOP as STOP
from maity.runner.codexd import STOP_TIMEOUT as STOP_TIMEOUT
from maity.runner.codexd import UPDATER_ARGV as UPDATER_ARGV
from maity.runner.codexd import UPDATER_DIR as UPDATER_DIR
from maity.runner.codexd import UPDATER_PID as UPDATER_PID
from maity.runner.codexd import UPDATER_TOKENS as UPDATER_TOKENS
from maity.runner.codexd import UPDATER_WAIT as UPDATER_WAIT
from maity.runner.codexd import _as_given as _as_given
from maity.runner.codexd import below as below
from maity.runner.codexd import end_updater as end_updater

from .asuser import AsUser


def _end_updater(as_user: AsUser, root: Path, home: Path, timeout: float) -> str:
    """`end_updater` for `home` as the agents' user, waiting at most what `timeout` leaves
    after the checks: in this process where that is the runner's own user, else through the
    runner's module on their side, with its PATH (`module_env`). An answer that is no token,
    or no answer, is `unreadable`."""
    wait = max(min(UPDATER_WAIT, timeout - 1.0), 0.0)
    if as_user.direct:
        return end_updater(root, home, wait)
    argv = [*as_user.runner_module("codexd"), "end-updater", str(root), str(home), f"{wait:g}"]
    done = as_user.run(argv, env=as_user.module_env(), timeout=timeout)
    token = done.stdout.strip()
    return token if done.returncode == 0 and token in UPDATER_TOKENS else "unreadable"


def stop_argv(binary: str, home: Path, agents_home: Path, agent_path: str) -> list[str]:
    """The stop command with an environment of only HOME, PATH and CODEX_HOME: never the
    runner's own TMPDIR or CODEX_HOME, which the direct layout would otherwise pass on."""
    return ["env", "-i", f"HOME={agents_home}", f"PATH={agent_path}", f"CODEX_HOME={home}",
            binary, *STOP]  # fmt: skip


# What the codex-home is, said by one token on stdout. $1 is the root, the rest the home's
# components below it. The root first, then each component walked from it, each told a link
# before it is entered. A missing root is `absent`: nothing below it, so no daemon's home.
_WHAT = (
    'step() { if [ -L "$1" ]; then echo link; exit 0; fi; '
    'if [ ! -d "$1" ]; then if [ -e "$1" ]; then echo other; else echo absent; fi; exit 0; fi; }; '
    'p=$1; shift; step "$p"; '
    'for c; do p=$p/$c; step "$p"; done; echo dir'
)
KINDS = ("dir", "absent", "link", "other")


def check_home(as_user: AsUser, root: Path, parts: Sequence[str], timeout: float) -> str:
    """What the codex-home `root/parts…` is, as the agents' user: `dir`, `absent` (the root or
    something on the way missing), `link` (a link at the root, the home or any directory
    between them) or `other` (something on the way that is neither a link nor a directory).
    One `sh` within `timeout` on every layout, the runner's own included. The answer is the
    token the script prints, never its exit code alone, so a sudo or ssh that fails is never
    read as an absent home: a non-zero exit, no token or another one is an OSError.
    subprocess.TimeoutExpired when it does not answer in time."""
    done = as_user.run(["sh", "-c", _WHAT, "sh", str(root), *parts], timeout=timeout)
    kind = done.stdout.strip()
    if done.returncode != 0 or kind not in KINDS:
        raise OSError(f"exit {done.returncode}, no answer" if not kind else
                      f"exit {done.returncode}, an unknown answer")  # fmt: skip
    return kind


def stop_codex_daemon(
    as_user: AsUser,
    binary: str,
    home: Path | str,
    root: Path | str,
    agents_home: Path,
    agent_path: str,
    log: Callable[[str], None],
    then: str = "the start goes on",
) -> None:
    """Stop the Codex app-server daemon that holds `home`, before a start, within DEADLINE.
    `then` ends a log line that says something was not stopped (`the close goes on` when the
    placement is closed).
    `root` is the directory the runner makes and checks itself that the home lies below. A
    home that is not there yet has no daemon to stop. A home not below an absolute `root`, or
    one that is a link, has a link on the way from `root` (`root` itself included), or is no
    directory, is not stopped; the launch
    refuses such a home later. Nor is a home that cannot be checked, or whose check used the
    whole deadline. A stop that exits non-zero, does not answer in time or cannot run is
    logged. A stop that fails or is skipped leaves the old daemon running, and the new session
    may still reach it. One log line for anything but a clean stop; nothing raises. The check
    and the stop are not atomic."""
    parts = below(_as_given(root), _as_given(home))
    if parts is None:
        log(f"the codex-home is not below its root; no Codex app-server daemon stopped, {then}")
        return
    root, home = Path(root), Path(home)
    began = time.monotonic()
    try:
        kind = check_home(as_user, root, parts, CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        log(f"the codex-home cannot be checked (timeout); no Codex app-server daemon stopped, "
            f"{then}")  # fmt: skip
        return
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"the codex-home cannot be checked ({type(exc).__name__}); "
            f"no Codex app-server daemon stopped, {then}")  # fmt: skip
        return
    if kind == "absent":
        log("no codex-home yet, so no Codex app-server daemon to stop")
        return
    if kind != "dir":
        log(f"the codex-home is a link (or not a directory); "
            f"no Codex app-server daemon stopped, {then}")  # fmt: skip
        return
    left = DEADLINE - (time.monotonic() - began)
    if left <= 0:
        log(f"the codex-home check used the whole deadline; "
            f"no Codex app-server daemon stopped, {then}")  # fmt: skip
        return
    # The updater loop first, waited for until it has exited: stopped after the daemon, or
    # still running at the stop, it could start a replacement between.
    try:
        ended = _end_updater(as_user, root, home, min(left, CHECK_TIMEOUT))
    except (OSError, subprocess.SubprocessError):  # a timeout included
        ended = "unreadable"
    if ended not in QUIET:
        log(f"the Codex updater loop was not ended ({ended}); the daemon stop goes on")
    left = DEADLINE - (time.monotonic() - began)
    if left <= 0:
        log(f"the updater step used the whole deadline; "
            f"no Codex app-server daemon stopped, {then}")  # fmt: skip
        return
    try:
        done = as_user.run(stop_argv(binary, home, agents_home, agent_path), timeout=left)
    except subprocess.TimeoutExpired:
        failed = f"did not answer within {left:.0f} s"
    except (OSError, subprocess.SubprocessError) as exc:
        failed = f"could not run ({type(exc).__name__})"
    else:
        if done.returncode == 0:
            return
        failed = f"exited {done.returncode}"
    log(f"`codex app-server daemon stop` {failed}; {then}")
