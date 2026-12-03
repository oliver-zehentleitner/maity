"""Which shard a test file runs in under `MAITY_TEST_SHARD=<k>/<n>` (conftest.py keeps the files
of shard k). Standard library only: tools/test_mariadb_pr_workflow.py runs this same function
over the tree to hold that every test file is in exactly one leg of the pull request's sharded
MariaDB run and that no leg is empty."""

from __future__ import annotations

import zlib


def shard_index(path: str, n: int) -> int:
    """The 0-based shard of the test file at `path` among `n`: its CRC-32 modulo n, the same on
    every run and machine. `path` is relative to hub/, as pytest's node id names it
    (`tests/test_app.py`)."""
    return zlib.crc32(path.encode()) % n
