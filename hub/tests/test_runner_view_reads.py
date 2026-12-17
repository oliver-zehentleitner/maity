"""A runner view reads the viewer's projects of the runner once (`runners._project_names`):
its `projects` and a viewer's part of `capabilities` take the same read, so the two agree and a
viewer who is not the runner's owner costs 7 statements a runner on `GET /runners`, not 9
(hub/context/placements.md). The lists still grow with their rows (`tests/list_rows.py`
GROWING): these pins measure the cost of one more row, the same on every database."""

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
# What one more runner costs a viewer who is not its owner: on `GET /runners` its visibility
# (attachments, then `administers` and `owner_is_member` for the one project), the latest
# credential, the viewer's projects of the runner and their names (once), and their
# repositories.
PER_RUNNER = 7
# On a project's runner list: the attachment's runner, project name and owner's membership,
# the runner view as above without the visibility, and the active placements.
PER_ATTACHMENT = 8


class Seen:
    def __init__(self, owner: flow.Human, colleague: flow.Human, grow: Callable[[int], None]):
        self.owner = owner
        self.colleague = colleague
        self.grow = grow


@pytest.fixture
def seen(make_client: ClientFactory, migrated: Engine) -> Seen:
    """An owner's project with a repository, an admin of it who is not the runners' owner,
    and `grow(n)`: n more runners of the owner, attached there and said hello."""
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

    return Seen(owner, colleague, grow)


def _per_row(engine: Engine, call: Callable[[], Any], grow: Callable[[int], None]) -> int:
    one, three = counts_for(engine, call, grow, sizes=(1, 3))
    assert (three - one) % 2 == 0, (one, three)
    return (three - one) // 2


def test_a_viewer_who_is_not_the_owner_reads_the_runner_s_projects_once(
    seen: Seen, migrated: Engine
) -> None:
    def read() -> Any:
        return seen.colleague.get("/runners")

    seen.grow(1)  # the first call of `counts_for` needs a row to show
    assert _per_row(migrated, read, seen.grow) == PER_RUNNER


def test_a_project_s_runners_read_each_runner_s_projects_once(seen: Seen, migrated: Engine) -> None:
    def read() -> Any:
        return seen.colleague.get(f"{P}/runners")

    seen.grow(1)
    assert _per_row(migrated, read, seen.grow) == PER_ATTACHMENT


def test_the_owner_s_runners_cost_as_before(seen: Seen, migrated: Engine) -> None:
    """The owner reads `capabilities` whole: only `projects` reads the projects, as before."""

    def read() -> Any:
        return seen.owner.get("/runners")

    seen.grow(1)
    assert _per_row(migrated, read, seen.grow) == 3


def test_projects_and_the_capabilities_projects_agree_for_a_viewer(
    seen: Seen, migrated: Engine
) -> None:
    seen.grow(1)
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
