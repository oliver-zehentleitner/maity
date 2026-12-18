"""A runner view reads the viewer's projects of the runner once (`runners._project_names`):
its `projects` and a viewer's part of `capabilities` take the same list, so the two agree, and a
viewer who is not the runner's owner costs 2 statements a runner fewer than before: 7 on
`GET /runners` on SQLite and MariaDB, not 9 (hub/context/placements.md). PostgreSQL adds one
statement a runner to every count here, the view's `listening.is_listening`: there the app shares
the long-poll registry through the database (`listening.start`), so a runner with no wait open in
this process is looked up in `long_poll`. The lists still grow with their rows
(`tests/list_rows.py` GROWING): these pins measure the cost of one more row, the slope from 1 to
3 runners, which leaves out the fixed part (`BEGIN` on SQLite only)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update

from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import counts_for
from tests.test_list_rows_runners import _runners
from tests.test_placements import REPOSITORY
from tests.test_runner_stream import CAPABILITIES, attach, hello

P = "/projects/maintainer/maity"
# What one more runner costs a viewer who is not its owner on `GET /runners`, off PostgreSQL:
# its visibility (attachments, then `administers` and `owner_is_member` for the one project),
# the latest credential, the viewer's projects of the runner and their names (once), and their
# repositories. 9 before the projects were read once.
PER_RUNNER = 7
# On a project's runner list, off PostgreSQL: the attachment's runner, project name and owner's
# membership, the runner view as above without the visibility, and the active placements.
# 10 before.
PER_ATTACHMENT = 8
# The owner's own runner, off PostgreSQL: the latest credential, and the projects and their
# names for `projects`; `capabilities` is read whole. As before.
PER_OWN_RUNNER = 3


def _listening_reads(engine: Engine) -> int:
    """The view's `listening.is_listening` reads `long_poll` once a runner on PostgreSQL alone,
    where the app shares the registry through the database (`listening.start`); elsewhere it
    asks this process's memory."""
    return 1 if engine.dialect.name == "postgresql" else 0


class Seen:
    def __init__(self, owner: flow.Human, colleague: flow.Human, grow: Callable[[int], None]):
        self.owner = owner
        self.colleague = colleague
        self.grow = grow


@pytest.fixture
def seen(make_client: ClientFactory, migrated: Engine) -> Seen:
    """An owner's project with a repository, an admin of it who is not the runners' owner,
    and `grow(n)`: n more runners of the owner, attached there and said hello. One runner is
    there already, so the first call of `counts_for` lists a row."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    colleague = flow.human(make_client, migrated, "colleague")
    factory.membership(migrated, project_id, role="admin", human_id=colleague.id)
    pair = _runners(make_client, owner)
    client: TestClient = make_client()

    def grow(n: int) -> None:
        for runner in pair(n):
            assert attach(owner, runner).status_code == 201
            assert hello(client, runner).status_code == 200

    grow(1)
    return Seen(owner, colleague, grow)


def _per_row(engine: Engine, call: Callable[[], Any], grow: Callable[[int], None]) -> int:
    """The statements one more runner costs `call`: counted with 1 runner and with 3 (the
    fixture's one, then two more), halved."""
    one, three = counts_for(engine, call, grow, sizes=(1, 3), have=1)
    assert (three - one) % 2 == 0, (one, three)
    return (three - one) // 2


def test_a_viewer_who_is_not_the_owner_reads_the_runner_s_projects_once(
    seen: Seen, migrated: Engine
) -> None:
    def read() -> Any:
        return seen.colleague.get("/runners")

    target = PER_RUNNER + _listening_reads(migrated)
    assert _per_row(migrated, read, seen.grow) == target


def test_a_project_s_runners_read_each_runner_s_projects_once(seen: Seen, migrated: Engine) -> None:
    def read() -> Any:
        return seen.colleague.get(f"{P}/runners")

    target = PER_ATTACHMENT + _listening_reads(migrated)
    assert _per_row(migrated, read, seen.grow) == target


def test_the_owner_s_runners_cost_as_before(seen: Seen, migrated: Engine) -> None:
    """The owner reads `capabilities` whole: only `projects` reads the projects, as before."""

    def read() -> Any:
        return seen.owner.get("/runners")

    target = PER_OWN_RUNNER + _listening_reads(migrated)
    assert _per_row(migrated, read, seen.grow) == target


def test_projects_and_the_capabilities_projects_agree_for_a_viewer(
    seen: Seen, migrated: Engine
) -> None:
    flow.project(seen.owner, "secret")
    advertised = {**CAPABILITIES, "projects": ["maintainer/maity", "maintainer/secret"]}
    with migrated.begin() as conn:
        conn.execute(update(t.runner).values(capabilities=advertised))
    for runner in (seen.colleague.get("/runners").json()["items"][0],
                   seen.colleague.get(f"{P}/runners").json()["items"][0]["runner"]):  # fmt: skip
        assert runner["projects"] == ["maintainer/maity"]
        assert runner["capabilities"]["projects"] == runner["projects"]
    [own] = seen.owner.get("/runners").json()["items"]
    assert own["projects"] == ["maintainer/maity"]
    assert own["capabilities"]["projects"] == advertised["projects"]
