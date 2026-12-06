"""What one IN list carries at most, for every read that names many ids or paths at once.

A leaf module: it imports nothing of the hub, so any module can use it without an import
cycle (the export, the abuse reports and the public pages each kept a copy of the bound
before, because `export` imports `reports`, which imports `moderation`, which imports
`public_projects`).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence

# Far below every engine's limit on bound parameters (SQLite's is usually 32766, PostgreSQL's
# 65535), and above the ids of a normal list, so a list still asks each question in one
# statement. Read at each call, so a test may lower it.
CHUNK = 500


def chunks[T](values: Iterable[T], size: int | None = None) -> Iterator[list[T]]:
    """`values` without repeats, sorted, in lists of at most `size` (`CHUNK` without it)."""
    yield from slices(sorted(set(values), key=str), CHUNK if size is None else size)


def slices[T](items: Sequence[T], size: int) -> Iterator[list[T]]:
    """`items` as they are, in their order and with any repeats, in lists of at most `size`:
    for a caller whose order counts or whose items are no set's members. The callers pass their
    own size, because what one statement or request may carry differs per caller."""
    if size < 1:
        raise ValueError("size must be at least 1")
    for start in range(0, len(items), size):
        yield list(items[start : start + size])
