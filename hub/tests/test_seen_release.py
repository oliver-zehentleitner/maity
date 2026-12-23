"""docs/api.md §5.1 "Seen release", §5.3, §2.9: the newest release a human has seen in the
dashboard's "What's new", kept on the account so another device marks only what came after.
The hub keeps the version and judges nothing."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine

from tests import flow
from tests.conftest import ClientFactory


def _seen(human: flow.Human) -> Any:
    return human.get("/me").json()["member"]["seen_release"]


def _fields(response: Any) -> Any:
    assert response.status_code == 400, response.text
    return response.json()["error"]["details"]["fields"]


def test_null_until_marked_then_replaced_and_null_clears(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    assert _seen(owner) is None
    done = owner.patch("/me", {"seen_release": "0.1.3"})
    assert done.status_code == 200, done.text
    assert done.json()["member"]["seen_release"] == "0.1.3"  # the answer is `/me` as it is now
    assert _seen(owner) == "0.1.3"
    me = owner.get("/bootstrap").json()["me"]  # a part: its status and the route's body (§5.4)
    assert (me["status"], me["body"]["member"]["seen_release"]) == (200, "0.1.3")
    # The hub does not order versions: the dashboard does; an older one is stored as given.
    for version in ("0.1.0a13", "1.2.0rc1", "1.0.0-beta.2", "0.1.4+local.1", "0.1.2"):
        assert owner.patch("/me", {"seen_release": version}).status_code == 200, version
        assert _seen(owner) == version
    assert owner.patch("/me", {"seen_release": None}).status_code == 200
    assert _seen(owner) is None


def test_it_lives_apart_from_the_first_steps(make_client: ClientFactory, migrated: Engine) -> None:
    owner = flow.human(make_client, migrated)
    assert owner.patch("/me", {"seen_release": "0.1.3", "first_steps": {}}).status_code == 200
    assert owner.patch("/me", {"first_steps": None}).status_code == 200  # show them again
    assert _seen(owner) == "0.1.3"
    refused = owner.patch("/me", {"first_steps": {"seen_release": "0.1.3"}})
    assert _fields(refused) == {"first_steps.seen_release": "extra_forbidden"}


def test_what_is_refused_names_the_field_and_changes_nothing(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    assert owner.patch("/me", {"seen_release": "0.1.3"}).status_code == 200
    cases = [
        (13, "string_type"),
        (["0.1.3"], "string_type"),
        (True, "string_type"),
        ("", "format"),
        ("latest", "format"),
        ("v0.1.3", "format"),
        ("0.1", "format"),
        ("0.1.3 ", "format"),
        ("0.1.3\n", "format"),
        ("٠.١.٣", "format"),  # digits of another script are no version
        ("0.1.3-" + "a" * 59, "too_long"),  # 65 characters
    ]
    for given, code in cases:
        assert _fields(owner.patch("/me", {"seen_release": given})) == {"seen_release": code}, given
    assert _seen(owner) == "0.1.3"  # nothing refused was stored
    assert owner.patch("/me", {"seen_release": "0.1.3-" + "a" * 58}).status_code == 200  # 64
    assert owner.patch("/me", {"seen_release": "0.1.3"}).status_code == 200
    bad_with_good = owner.patch("/me", {"seen_release": "nope", "interface_language": "de"})
    assert _fields(bad_with_good) == {"seen_release": "format"}
    me = owner.get("/me").json()["member"]
    assert (me["seen_release"], me["interface_language"]) == ("0.1.3", None)
    # A valid version beside a field the hub refuses is not stored either (review of #2825).
    good_with_bad = owner.patch(
        "/me", {"seen_release": "0.2.0", "experiment_notice_understood": False}
    )
    assert _fields(good_with_bad) == {"experiment_notice_understood": "must_be_true"}
    assert _seen(owner) == "0.1.3"


def test_only_a_human_has_it(make_client: ClientFactory, migrated: Engine) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    agent = flow.agent(make_client, owner)
    refused = agent.patch("/me", {"seen_release": "0.1.3"})
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "humans_only"
    assert "seen_release" not in agent.get("/me").json()["member"]
    assert _seen(owner) is None


def test_the_export_holds_it_as_the_read_shows_it(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    assert owner.patch("/me", {"seen_release": "0.1.3"}).status_code == 200
    exported = owner.get("/me/export")  # one export per account in 10 minutes (§2.9)
    assert exported.status_code == 200, exported.text
    assert exported.json()["account"]["seen_release"] == "0.1.3" == _seen(owner)
