"""What a serving process of the hub does at its start, so that a process it starts as the same
user, the image decoder (`avatar_decode`) above all, cannot read the hub's own state
(hub/context/images.md, "The hub's process is not dumpable").

`undumpable` marks the process not dumpable (Linux, `prctl(PR_SET_DUMPABLE, 0)`): its
`/proc/<pid>/` entries (`environ`, `mem`, `maps`, `fd`, ...) then belong to root, so a process of
the hub's user can neither read them nor attach to it, and no core dump is written. The flag is
per process and an `exec` sets it back, so every serving process sets it itself: `maity-hub
serve` (one process, or the supervisor of `MAITY_WORKERS`) and each worker (`serving.app`).

`drop_secrets` removes the settings that hold secrets from `os.environ` once `Settings` holds
them, so that no process the hub starts later inherits them. The kernel's copy of the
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

    libc = ctypes.CDLL(None, use_errno=True)
    result = int(libc.prctl(option, value, 0, 0, 0))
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


def drop_secrets(environ: MutableMapping[str, str] | None = None) -> tuple[str, ...]:
    """Remove the secret settings from the environment (`os.environ` by default) and return
    the names removed. Only after `Settings.from_env` read them: nothing in the process reads
    them from the environment again (`Settings.environment` keeps the overview's copy)."""
    env = os.environ if environ is None else environ
    return tuple(name for name in secret_names() if env.pop(name, None) is not None)
