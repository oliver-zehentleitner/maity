"""A path with a segment that begins with `..` (`..`, `..x`, `...`, `a/..x`, `a/../b`) is
refused for a card's `area`, a member's `areas` and an expert's `expert_sources` alike, through
one check, `areas.area_ok` (the owner, tsk-12ar0qkfg95p; docs/api.md §6.2). Before that ruling
a card's `area` took `..x` where the other two refused it, and none refused `a/..x`.

The check is made when a path is written: a card whose stored `area` already has such a segment
is read, listed and edited in its other fields as before."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import tables as t
from maity_hub.areas import area_ok
from tests import flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
DOTTED = ["..x", "...", "..x/y", "a/..x", "a/b/..c/d"]


@pytest.mark.parametrize("path", ["hub/", "a/b.c", "a..b", "a/b..", ".", "./a", "/", "a.b/c"])
def test_a_path_without_a_segment_starting_with_two_dots_is_taken(path: str) -> None:
    assert area_ok(path)


@pytest.mark.parametrize(
    "path",
    ["..", "..x", "...", "a/..x", "a/../b", "../x", "a/..", "", "a b", "a:b", "a\\b", "x" * 256],
)
def test_a_path_with_a_segment_starting_with_two_dots_or_off_the_pattern_is_refused(
    path: str,
) -> None:
    assert not area_ok(path)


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
def test_a_members_area_with_a_segment_starting_with_two_dots_is_refused(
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
def test_an_experts_source_with_a_segment_starting_with_two_dots_is_refused(
    owner: flow.Human, make_client: ClientFactory, path: str
) -> None:
    expert = flow.agent(make_client, owner, role="expert", areas=["docs/"])
    refused = owner.patch(f"{PROJECT}/members/{expert.id}", {"expert_sources": [path]})
    assert refused.json()["error"]["message"] == "a source is a repository path"
    assert fields(refused) == {"expert_sources": "invalid_path"}


@pytest.mark.parametrize("path", DOTTED)
def test_a_cards_area_with_a_segment_starting_with_two_dots_is_refused(
    owner: flow.Human, path: str
) -> None:
    made = owner.post(f"{PROJECT}/tasks", {"title": "A card", "area": path})
    assert fields(made) == {"area": "invalid_path"}
    card = owner.post(f"{PROJECT}/tasks", {"title": "A card", "area": "a"})
    assert card.status_code == 201, card.text
    changed = owner.patch(f"{PROJECT}/tasks/{card.json()['id']}", {"area": path})
    assert fields(changed) == {"area": "invalid_path"}
    assert owner.get(f"{PROJECT}/tasks/{card.json()['id']}").json()["area"] == "a"


@pytest.mark.parametrize("path", ["a..b", "a/b..", "a/b.c"])
def test_two_dots_inside_or_at_the_end_of_a_segment_are_taken_on_every_side(
    owner: flow.Human, make_client: ClientFactory, path: str
) -> None:
    made = owner.post(f"{PROJECT}/tasks", {"title": "A card", "area": path})
    assert made.status_code == 201, made.text
    assert made.json()["area"] == path
    member = flow.agent(make_client, owner)
    patched = owner.patch(f"{PROJECT}/members/{member.id}", {"areas": [path]})
    assert patched.status_code == 200, patched.text
    expert = flow.agent(make_client, owner, role="expert", areas=["docs/"])
    sourced = owner.patch(f"{PROJECT}/members/{expert.id}", {"expert_sources": [path]})
    assert sourced.status_code == 200, sourced.text


@pytest.mark.parametrize("path", ["..", "../x", "a/.."])
def test_a_dot_dot_segment_is_refused_on_both_sides(
    owner: flow.Human, make_client: ClientFactory, path: str
) -> None:
    """The paths both sides refused before the ruling as well."""
    assert fields(owner.post(f"{PROJECT}/tasks", {"title": "A card", "area": path})) == {
        "area": "invalid_path"
    }
    member = flow.agent(make_client, owner)
    patched = owner.patch(f"{PROJECT}/members/{member.id}", {"areas": [path]})
    assert fields(patched) == {"areas": "invalid_path"}


def test_a_stored_area_with_such_a_segment_is_read_and_left_alone(
    owner: flow.Human, migrated: Engine
) -> None:
    """A card stored with `..x` before the ruling: it is read and listed with it, a PATCH that
    does not name `area` takes effect, and one that names it is checked as any write."""
    made = owner.post(f"{PROJECT}/tasks", {"title": "A card", "area": "a"})
    assert made.status_code == 201, made.text
    card_id = made.json()["id"]
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(area="..x/y"))
    read = owner.get(f"{PROJECT}/tasks/{card_id}")
    assert read.status_code == 200, read.text
    assert read.json()["area"] == "..x/y"
    listed = owner.get(f"{PROJECT}/tasks", params={"area": "..x/y"})
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [card_id]
    retitled = owner.patch(f"{PROJECT}/tasks/{card_id}", {"title": "Another title"})
    assert retitled.status_code == 200, retitled.text
    assert retitled.json()["title"] == "Another title"
    assert retitled.json()["area"] == "..x/y"
    written = owner.patch(f"{PROJECT}/tasks/{card_id}", {"body": "What it is about."})
    assert written.status_code == 200, written.text
    assert written.json()["area"] == "..x/y"
    assert fields(owner.patch(f"{PROJECT}/tasks/{card_id}", {"area": "..x/y"})) == {
        "area": "invalid_path"
    }
    moved = owner.patch(f"{PROJECT}/tasks/{card_id}", {"area": "a/b"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["area"] == "a/b"
