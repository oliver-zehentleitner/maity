"""The small card helpers the card writes share: the audience of a card event (§8.2), the
report as the agent sent it (§6.6) and the `already_claimed` answer (§6.5). Each test pins
what the helper returns, so that a change in how it is built changes nothing it gives."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import clock, merged, probe
from maity_hub import tables as t
from maity_hub.routes.tasks import _already_claimed, audience
from tests import factory

# --- audience (§8.2) ------------------------------------------------------------------------


def _people(engine: Engine, count: int) -> tuple[str, list[tuple[int, str]]]:
    """A project and `count` human members of it, each as (membership id, member id)."""
    project_id = factory.project(engine)
    people = []
    for _ in range(count):
        human_id = factory.human(engine)
        people.append(
            (factory.membership(engine, project_id, "member", human_id=human_id), human_id)
        )
    return project_id, people


def _card(project_id: str, **values: Any) -> SimpleNamespace:
    row: dict[str, Any] = {
        "project_id": project_id,
        "created_by": None,
        "assigned_to": None,
        "assigned_instance": None,
        "area": None,
        "claim_holder": None,
        "claim_instance": None,
        "contract": None,
    }
    return SimpleNamespace(**{**row, **values})


def _audience(engine: Engine, card: Any, *extra: Any) -> list[str]:
    with engine.connect() as conn:
        return audience(conn, card, *extra)


def test_the_audience_follows_creator_assignee_area_owner_holder_then_the_extras(
    migrated: Engine,
) -> None:
    project_id, people = _people(migrated, 6)
    (creator, c), (assignee, a), (owner, o), (holder, h), (extra, e), (other, x) = people
    with migrated.begin() as conn:  # the narrowest area: this member owns `/hub`
        conn.execute(update(t.membership).where(t.membership.c.id == owner).values(areas=["/hub"]))
    card = _card(
        project_id,
        created_by=creator,
        assigned_to=assignee,
        area="/hub/routes",
        claim_holder=holder,
    )
    assert _audience(migrated, card, extra, (other, "zz99")) == [
        f"member:{c}",
        f"member:{a}",
        f"member:{o}",
        f"member:{h}",
        f"member:{e}",
        f"instance:{x}#zz99",
    ]


def test_the_audience_names_the_bound_instances_and_keeps_each_token_once(
    migrated: Engine,
) -> None:
    project_id, people = _people(migrated, 3)
    (creator, c), (worker, w), (extra, e) = people
    card = _card(
        project_id,
        created_by=worker,  # the same member as the holder, once as a member, once bound
        assigned_to=worker,
        assigned_instance="ab12",
        claim_holder=worker,
        claim_instance="ab12",
    )
    assert _audience(migrated, card, creator, worker, (worker, "cd34"), extra, creator) == [
        f"member:{w}",
        f"instance:{w}#ab12",
        f"member:{c}",
        f"instance:{w}#cd34",
        f"member:{e}",
    ]


def test_the_audience_skips_no_one_and_none_parties_and_ends_with_the_watchers(
    migrated: Engine,
) -> None:
    project_id, people = _people(migrated, 2)
    (creator, c), (holder, h) = people
    card = _card(
        project_id,
        created_by=creator,
        claim_holder=holder,
        claim_instance="ab12",
        contract={"watchers": ["hum-outside", c, h, "hum-outside"]},
    )
    # A watcher is a member token: the creator's is there already, the holder's is bound.
    assert _audience(migrated, card, None, (None, "zz99"), (None, None)) == [
        f"member:{c}",
        f"instance:{h}#ab12",
        "member:hum-outside",
        f"member:{h}",
    ]


def test_an_empty_card_has_an_empty_audience(migrated: Engine) -> None:
    project_id = factory.project(migrated)
    assert _audience(migrated, _card(project_id)) == []
    assert _audience(migrated, _card(project_id, contract={"watchers": []})) == []


@pytest.mark.parametrize("where", ["created_by", "assigned_to", "claim_holder", "extra"])
def test_a_party_whose_membership_row_is_missing_is_a_lookup_error(
    migrated: Engine, where: str
) -> None:
    project_id, [(creator, _)] = _people(migrated, 1)
    missing = 10**9
    values: dict[str, Any] = {"created_by": creator}
    if where != "extra":
        values[where] = missing
    card = _card(project_id, **values)
    with pytest.raises(LookupError) as raised:
        _audience(migrated, card, *([missing] if where == "extra" else []))
    assert str(raised.value) == f"membership rows [{missing}] do not exist"


def test_of_two_missing_parties_the_error_names_the_first_in_party_order(
    migrated: Engine,
) -> None:
    """The error names the first missing party as the parties come (creator, assignee, area
    owner, holder, extras), not every missing one, and not the lowest id."""
    project_id = factory.project(migrated)
    later, earlier = 10**9 + 3, 10**9 + 2
    card = _card(project_id, created_by=later, claim_holder=earlier)
    with pytest.raises(LookupError) as raised:
        _audience(migrated, card)
    assert str(raised.value) == f"membership rows [{later}] do not exist"
    with pytest.raises(LookupError) as raised:
        _audience(migrated, _card(project_id), later, earlier)
    assert str(raised.value) == f"membership rows [{later}] do not exist"


def test_a_missing_party_after_a_present_one_is_the_one_named(migrated: Engine) -> None:
    project_id, [(creator, _), (holder, _)] = _people(migrated, 2)
    missing = 10**9 + 5
    card = _card(project_id, created_by=creator, assigned_to=missing, claim_holder=holder)
    with pytest.raises(LookupError) as raised:
        _audience(migrated, card)
    assert str(raised.value) == f"membership rows [{missing}] do not exist"
    with pytest.raises(LookupError) as raised:
        _audience(migrated, _card(project_id, created_by=creator), holder, missing, 10**9 + 1)
    assert str(raised.value) == f"membership rows [{missing}] do not exist"


# --- the report as the agent sent it (§6.6) -------------------------------------------------

REPORT: dict[str, Any] = {
    "head": "a" * 40,
    "branch": "agent-x/y",
    "pr": {"number": 7, "head": "a" * 40},
    "code": True,
}


def _same(first: dict[str, Any], second: dict[str, Any]) -> tuple[bool, bool]:
    """Whether the probe reads two reports as one (it compares the dicts), and whether the
    merge reads them as one (it compares their digests)."""
    return (
        probe._core(first) == probe._core(second),
        merged.report_key(first) == merged.report_key(second),
    )


def test_what_the_probe_adds_is_not_part_of_the_report() -> None:
    observed = {**REPORT, "observed": {"pr_state": "merged"}, "mismatch": False}
    assert _same(REPORT, observed) == (True, True)
    assert probe._core(observed) == REPORT
    assert _same(REPORT, {**REPORT, "mismatch": None}) == (True, True)


def test_a_field_the_agent_sent_is_part_of_the_report() -> None:
    assert _same(REPORT, {**REPORT, "summary": "x"}) == (False, False)
    assert _same(REPORT, {**REPORT, "head": "b" * 40}) == (False, False)


def test_the_order_of_the_keys_is_not_part_of_the_report() -> None:
    reordered = dict(reversed(list(REPORT.items())))
    assert _same(REPORT, reordered) == (True, True)


@pytest.mark.parametrize(
    ("first", "second"),
    [(1, 1.0), (True, 1), (False, 0)],
    ids=["int-float", "true-one", "false-zero"],
)
def test_equal_values_of_another_type_are_one_report_to_the_probe_and_two_to_the_merge(
    first: Any, second: Any
) -> None:
    """The probe compares the dicts, where Python's equality holds; the merge compares their
    JSON digests, where `1`, `1.0` and `true` are written differently."""
    assert _same({**REPORT, "number": first}, {**REPORT, "number": second}) == (True, False)


def test_the_report_key_is_the_digest_of_the_sorted_report() -> None:
    import hashlib
    import json

    expected = hashlib.sha256(json.dumps(REPORT, sort_keys=True, default=str).encode()).hexdigest()
    assert merged.report_key({**REPORT, "observed": None, "mismatch": True}) == expected


# --- already_claimed (§6.5) -----------------------------------------------------------------

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("lease", "expired"),
    [
        (NOW - timedelta(seconds=1), True),
        (NOW, True),  # a lease ends at its moment
        (NOW + timedelta(microseconds=1), False),
        (NOW + timedelta(hours=2), False),
    ],
    ids=["before", "at", "just-after", "running"],
)
def test_already_claimed_says_whether_the_lease_has_ended(
    migrated: Engine, lease: datetime, expired: bool
) -> None:
    project_id, [(holder, h)] = _people(migrated, 1)
    clock.set_source(lambda: NOW)
    card = _card(
        project_id, id="tsk-x", claim_holder=holder, claim_instance="ab12", lease_until=lease
    )
    with migrated.connect() as conn:
        error = _already_claimed(conn, card)
    assert (error.status, error.code) == (409, "already_claimed")
    assert error.details == {
        "holder": h,
        "instance": "ab12",
        "lease_until": clock.rfc3339(lease),
        "expired": expired,
    }


def test_already_claimed_on_a_card_nobody_holds_is_the_transition_error(migrated: Engine) -> None:
    project_id = factory.project(migrated)
    card = _card(project_id, id="tsk-x", status="review", lease_until=None)
    with migrated.connect() as conn:
        error = _already_claimed(conn, card)
    assert (error.status, error.code) == (409, "invalid_transition")
