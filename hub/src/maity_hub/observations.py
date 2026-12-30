"""The forge probe's stored reads (docs/api.md §11): one `forge_observation` row per
(project, kind, ref), written by the probe (`probe.py`) and read by releases (`releases.py`)
and cards (`cards.py`). One reader, one upsert and one stamped shape for all of them."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, insert, select

from maity_hub import clock
from maity_hub import tables as t


def row(conn: Connection, project_id: str, kind: str, ref: str) -> Any:
    """The stored observation of one ref, or None."""
    o = t.forge_observation.c
    return conn.execute(
        select(t.forge_observation).where(o.project_id == project_id, o.kind == kind, o.ref == ref)
    ).first()


def replace(
    conn: Connection,
    project_id: str,
    kind: str,
    ref: str,
    observed_at: datetime,
    data: dict[str, Any],
) -> None:
    """Store one read in place of the ref's row. Delete and insert is the upsert: the caller
    holds the project's lock, so it is the only writer of the project's rows."""
    o = t.forge_observation.c
    conn.execute(
        delete(t.forge_observation).where(o.project_id == project_id, o.kind == kind, o.ref == ref)
    )
    conn.execute(
        insert(t.forge_observation).values(
            project_id=project_id, kind=kind, ref=ref, observed_at=observed_at, data=data
        )
    )


def stamped(found: Any) -> dict[str, Any]:
    """A stored row's data as it is, with the time it was observed: the shape a release
    shows (`release.tag`, a pull request entry's observed half). It keeps every key the row
    holds; the probe's own `Observation.stamped` leaves out the hub's `_…` keys."""
    data: dict[str, Any] = dict(found.data)
    data["observed_at"] = clock.rfc3339(found.observed_at)
    return data
