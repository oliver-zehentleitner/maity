"""A path whose first segment begins with `..` but is not `..` itself (`..x`, `...`, `..x/y`):
today a member's `areas` and an expert's `expert_sources` refuse it, a card's `area` takes it.

The rule is pending an owner decision. These pins record today's behaviour as it is, not a
decision: whichever way the owner rules, one side of them changes with that ruling, and the
change shows here. docs/api.md says only that a path which is no repository path is
`invalid_path` (§6.2); its one explicit `..` rule ("no `..` segment") is for `contract.path`
(§6.8). Every other path is treated alike on both sides (`..`, `../x`, `a/../b` refused;
`.`, `./a` taken), as the tests of each field pin."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from tests import flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
DOTTED = ["..x", "...", "..x/y"]


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


def fields(response: Any) -> dict[str, str]:
    assert response.status_code == 400, response.text
    found: dict[str, str] = response.json()["error"]["details"]["fields"]
    return found


@pytest.mark.parametrize("path", DOTTED)
def test_a_members_area_starting_with_two_dots_is_refused(
    owner: flow.Human, make_client: ClientFactory, path: str
) -> None:
    joined = owner.post(
        f"{PROJECT}/joins", {"agent": {"handle": "aa", "display_name": "A"}, "areas": [path]}
    )
    assert fields(joined) == {"areas": "invalid_path"}
    member = flow.agent(make_client, owner)
    patched = owner.patch(f"{PROJECT}/members/{member.id}", {"areas": [path]})
    assert fields(patched) == {"areas": "invalid_path"}


@pytest.mark.parametrize("path", DOTTED)
def test_an_experts_source_starting_with_two_dots_is_refused(
    owner: flow.Human, make_client: ClientFactory, path: str
) -> None:
    expert = flow.agent(make_client, owner, role="expert", areas=["docs/"])
    refused = owner.patch(f"{PROJECT}/members/{expert.id}", {"expert_sources": [path]})
    assert refused.json()["error"]["message"] == "a source is a repository path"
    assert fields(refused) == {"expert_sources": "invalid_path"}


@pytest.mark.parametrize("path", DOTTED)
def test_a_cards_area_starting_with_two_dots_is_taken(owner: flow.Human, path: str) -> None:
    made = owner.post(f"{PROJECT}/tasks", {"title": "A card", "area": path})
    assert made.status_code == 201, made.text
    assert made.json()["area"] == path
    changed = owner.patch(f"{PROJECT}/tasks/{made.json()['id']}", {"area": f"{path}/z"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["area"] == f"{path}/z"


@pytest.mark.parametrize("path", ["..", "../x", "a/.."])
def test_a_dot_dot_segment_is_refused_on_both_sides(
    owner: flow.Human, make_client: ClientFactory, path: str
) -> None:
    """The paths both sides agree on, beside the ones they do not."""
    assert fields(owner.post(f"{PROJECT}/tasks", {"title": "A card", "area": path})) == {
        "area": "invalid_path"
    }
    member = flow.agent(make_client, owner)
    patched = owner.patch(f"{PROJECT}/members/{member.id}", {"areas": [path]})
    assert fields(patched) == {"areas": "invalid_path"}
