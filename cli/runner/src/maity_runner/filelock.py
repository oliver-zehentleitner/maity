"""One exclusive file lock across processes, for the tool lock (tools.locked) and the
service's lock on its state directory (serve.one_service).

`flock` on an open file of its own: two opens of the same path contend even in one process,
and closing the file (or the process ending) releases it. Each caller says in its own words
who holds it. The runner does not run on Windows (cli.main refuses it first), where nothing
is locked.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

if sys.platform != "win32":
    import fcntl


class Held(Exception):
    """Another open file holds the lock, and the caller did not wait."""


@contextmanager
def exclusive(path: Path, *, wait: bool) -> Iterator[None]:
    """`path` (made 0600 when missing) locked exclusively for the `with`: with `wait` until
    the holder lets go, without it Held at once. Any other OSError is the caller's."""
    if sys.platform == "win32":
        yield
        return
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Held(str(path)) from None
        yield
    finally:
        os.close(fd)  # closing it releases the lock
