"""What a serving process of the hub does at its start, so that a process it starts as the same
user, the image decoder (`avatar_decode`) above all, cannot read the hub's own state
(hub/context/images.md, "The hub's process is not dumpable").

`undumpable` marks the process not dumpable (Linux, `prctl(PR_SET_DUMPABLE, 0)`): its
`/proc/<pid>/` entries (`environ`, `mem`, `maps`, `fd`, ...) then belong to root, so a process of
the hub's user can neither read them nor attach to it, and no core dump is written. The flag is
per process and an `exec` sets it back, so every serving process sets it itself: `maity-hub
serve` (one process, or the supervisor of `MAITY_WORKERS`) and each worker, first thing in its
target (`cli._WorkerProcess.target`) and again in `serving.app` for a worker uvicorn starts
without the hub's supervisor.

`drop_secrets` removes the settings that hold secrets from `os.environ` once `Settings` holds
them, and returns them, so that no process the hub starts later inherits them: not the image
decoder, not the workers of `MAITY_WORKERS` and not the resource tracker CPython's `spawn` starts
beside them. The supervisor of several workers hands the secrets to each worker it starts on a
channel of the worker's own instead, once the worker tried to make itself not dumpable
(`cli._WorkerProcess`, `serving.hand_over`). The kernel's copy of the
environment the process started with (`/proc/<pid>/environ`) is not changed by it; that copy is
what `undumpable` closes.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import MutableMapping

log = logging.getLogger(__name__)

PR_SET_DUMPABLE = 4  # <linux/prctl.h>
PR_GET_DUMPABLE = 3


def _prctl(option: int, value: int) -> int:
    """`prctl(option, value, 0, 0, 0)` through the C library; Linux only, never called
    elsewhere. Raises OSError with the errno when the call fails."""
    import ctypes

    prctl = ctypes.CDLL(None, use_errno=True).prctl
    # int prctl(int option, unsigned long arg2, ..., unsigned long arg5)
    prctl.argtypes = (ctypes.c_int, *[ctypes.c_ulong] * 4)
    prctl.restype = ctypes.c_int
    result = int(prctl(option, value, 0, 0, 0))
    if result < 0:
        errno = ctypes.get_errno()
        raise OSError(errno, os.strerror(errno))
    return result


def undumpable() -> bool:
    """Mark this process not dumpable; True when it is. Off Linux nothing is loaded or called
    (False). A refusal (a seccomp profile that forbids `prctl`) is logged and the hub serves
    anyway, as it did before the flag."""
    if sys.platform != "linux":
        return False
    try:
        _prctl(PR_SET_DUMPABLE, 0)
    except (OSError, AttributeError) as error:
        log.warning("the hub's process could not be marked not dumpable: %s", error)
        return False
    return True


def dumpable() -> bool | None:
    """Whether this process is dumpable, None off Linux; for the tests."""
    if sys.platform != "linux":
        return None
    return _prctl(PR_GET_DUMPABLE, 0) != 0


def secret_names() -> tuple[str, ...]:
    """The settings that hold a secret: the overview's own list (`settings_overview`), which
    shows them only as set or not set."""
    from maity_hub.settings_overview import ENTRIES

    return tuple(entry.name for entry in ENTRIES if entry.secret)


def drop_secrets(environ: MutableMapping[str, str] | None = None) -> dict[str, str]:
    """Remove the secret settings from the environment (`os.environ` by default) and return
    them, name and value. Only after `Settings.from_env` read them: nothing in the process reads
    them from the environment again (`Settings.environment` keeps the overview's copy); the
    supervisor of several workers hands what it returns to each worker (`cli._WorkerProcess`)."""
    env = os.environ if environ is None else environ
    taken = {name: env.pop(name, None) for name in secret_names()}
    return {name: value for name, value in taken.items() if value is not None}
