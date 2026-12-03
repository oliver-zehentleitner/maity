"""Copy the file its one argument names to standard output, opening it once and never blocking.

tools/overlap.sh copies a saved list of open pull requests through this into a private snapshot.
The path is opened once, without blocking (a pipe without a writer, or a terminal, would block a
plain open forever), the file that open gave is checked to be a regular file, and the bytes are
copied from that same open file. A path replaced after the open changes nothing; a pipe in its
place before the open is refused at once. Bash has no non-blocking open, so this is Python
(context/process.md, the entry on the overlap check).

Exit status: 0 copied; 3 not opened; 4 not a regular file; 5 a read error; 6 a write error; 7
usage. None is 1 or 2, which Python itself uses for an uncaught error or a script it cannot open.
"""

from __future__ import annotations

import os
import stat
import sys

NOT_OPENED = 3
NOT_REGULAR = 4
READ_ERROR = 5
WRITE_ERROR = 6
USAGE = 7

# Each flag where the platform has it: Windows has no O_NONBLOCK, O_NOCTTY or O_CLOEXEC (and no
# pipe to block on at a path), POSIX has no O_BINARY.
NONBLOCK = getattr(os, "O_NONBLOCK", 0)
FLAGS = (
    os.O_RDONLY
    | NONBLOCK
    | getattr(os, "O_NOCTTY", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_BINARY", 0)
)


def write_all(fd: int, data: bytes) -> None:
    while data:
        data = data[os.write(fd, data) :]


def copy(path: str, out: int) -> int:
    try:
        fd = os.open(path, FLAGS)
    except OSError:
        return NOT_OPENED
    try:
        try:
            mode = os.fstat(fd).st_mode
        except OSError:
            return NOT_OPENED
        if not stat.S_ISREG(mode):
            return NOT_REGULAR
        if NONBLOCK:
            # A regular file reads the same either way; the flag only had to keep the open from
            # blocking, so the reads below are plain blocking reads.
            import fcntl

            try:
                fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) & ~NONBLOCK)
            except OSError:
                return NOT_OPENED
        while True:
            try:
                chunk = os.read(fd, 1 << 16)
            except OSError:
                return READ_ERROR
            if not chunk:
                return 0
            try:
                write_all(out, chunk)
            except OSError:
                return WRITE_ERROR
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: read_once.py <file>", file=sys.stderr)
        return USAGE
    return copy(argv[1], sys.stdout.fileno())


if __name__ == "__main__":
    sys.exit(main(sys.argv))
