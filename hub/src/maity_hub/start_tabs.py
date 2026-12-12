"""A human's start tabs (docs/api.md §5.1 "Start tabs"): the projects a browser with no tabs
of its own opens, in order, named by the project's fixed id so that a rename or a transfer
keeps them. The open tabs themselves stay in each browser; the hub keeps only this list.

Also what the start tabs share with the stars (`stars`), the other list of tabs on the human's
row: who is a member now (`memberships`) and what a new membership does to both lists
(`membership_made`)."""

from __future__ import annotations

from collections.abc import Collection, Iterable

from sqlalchemy import Connection, select, update

from maity_hub import tables as t
from maity_hub.errors import invalid


def visible(stored: list[str] | None, current: Iterable[str]) -> list[str] | None:
    """The list as `GET /me` shows it: only current memberships, `null` stays `null`."""
    if stored is None:
        return None
    mine = set(current)
    return [project_id for project_id in stored if project_id in mine]


def memberships(conn: Connection, human_id: str, among: Collection[str] | None = None) -> set[str]:
    """The projects the human is a member of now, of `among` when given (nothing is read for
    an empty one): an active membership, as `access` reads it, so a removed member is no
    member. The one rule for the start tabs and the stars (`stars.checked`,
    `stars.visible_of`)."""
    m = t.membership.c
    current = select(m.project_id).where(m.human_id == human_id, m.active.is_(True))
    if among is not None:
        if not among:
            return set()
        current = current.where(m.project_id.in_(sorted(set(among))))
    return set(conn.execute(current).scalars())


def checked(conn: Connection, human_id: str, given: list[str] | None) -> list[str] | None:
    """`PATCH /me`'s `start_tabs`, always the whole list: current memberships, each once."""
    if given is None:
        return None
    if len(set(given)) != len(given):
        raise invalid({"start_tabs": "duplicate"}, "a project is in the list twice")
    if not set(given) <= memberships(conn, human_id):
        raise invalid({"start_tabs": "not_a_member"}, "a project you are not a member of")
    return list(given)


def membership_made(conn: Connection, human_id: str, project_id: str) -> None:
    """A membership of the human in the project was just made: called wherever one is, in its
    transaction, right after the row is written. The human's row is locked once and written
    at most once, for both lists of tabs it keeps:

    - `start_tabs` (§5.1 "Start tabs"): the project goes to the end of a list they set, its
      earlier place dropped, so a project joined later opens as the last tab. `null` stays
      `null`: it opens every membership already. A browser cannot tell a newly joined project
      from one the human took out of the list, so the hub does it here.
    - `starred` (§5.1 "Stars"): the project is dropped, a membership tab from then on.

    Nothing is written when no list is set and the project is no star. A caller that locks
    several humans takes this row up front in their order (`org_projects.lock_people`): the
    lock here is then one the transaction holds already."""
    row = conn.execute(
        select(t.human.c.start_tabs, t.human.c.starred)
        .where(t.human.c.id == human_id)
        .with_for_update()
    ).first()
    if row is None:
        return
    values: dict[str, list[str]] = {}
    if row.start_tabs is not None:
        kept = [entry for entry in row.start_tabs if entry != project_id]
        values["start_tabs"] = [*kept, project_id]
    if row.starred and project_id in row.starred:
        values["starred"] = [entry for entry in row.starred if entry != project_id]
    if values:
        conn.execute(update(t.human).where(t.human.c.id == human_id).values(**values))
