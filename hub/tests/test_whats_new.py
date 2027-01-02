"""What's new for agents in the resume packet (docs/api.md §5.2, `whats_new`; §1.7;
`context/instances.md` 16f710e1): the mark per instance, where a new instance starts, the
bounds, a mark the list lacks, who gets it and what moves nothing."""

from __future__ import annotations

from importlib.resources import files
from typing import Any

import pytest
from sqlalchemy import Engine, event, select, update

from maity_hub import clock, whats_new
from maity_hub import tables as t
from maity_hub.whats_new import Release
from tests import factory, flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"


def release(version: str, *notes: str) -> Release:
    return Release(version, "2026-12-30", f"https://example.test/CHANGELOG.md#{version}", notes)


BASE = [release("0.1.6", "Six."), release("0.1.5", "Five.")]


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[Release]:
    """The hub's release list for the test, newest first; a test changes it in place, as an
    update of the hub would."""
    current = list(BASE)
    monkeypatch.setattr(whats_new, "releases", lambda: tuple(current))
    return current


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def packet(agent: flow.Agent) -> dict[str, Any]:
    answer = agent.resume()
    assert answer.status_code == 200, answer.text
    found: dict[str, Any] = answer.json()
    return found


def mark(engine: Engine, agent: flow.Agent) -> str | None:
    with engine.connect() as conn:
        value: str | None = conn.execute(
            select(t.credential.c.told_release).where(t.credential.c.id == agent.credential_id)
        ).scalar_one()
    return value


def set_mark(engine: Engine, agent: flow.Agent, value: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agent.credential_id)
            .values(told_release=value)
        )


def second(make_client: ClientFactory, owner: flow.Human, first: flow.Agent) -> flow.Agent:
    """Another live instance of `first`'s agent, the rulebook raised to make room."""
    count = len(owner.get(f"{PROJECT}/members/{first.id}").json()["instances"])
    raised = owner.patch(f"{PROJECT}/members/{first.id}", {"team": {"max_instances": count + 1}})
    assert raised.status_code == 200, raised.text
    return flow.agent(make_client, owner, agent={"id": first.id}, new_instance=True)


def update_to(listed: list[Release], *newer: Release) -> None:
    listed[:0] = list(newer)


# --- where an instance starts ---------------------------------------------------------------


def test_a_first_instance_of_a_profile_is_told_nothing_and_starts_at_the_newest_release(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    assert mark(migrated, agent) is None
    assert "whats_new" not in packet(agent)
    assert mark(migrated, agent) == "0.1.6"
    assert "whats_new" not in packet(agent)  # nothing new since


def test_an_update_is_told_once_and_the_mark_moves_to_the_newest_release(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    packet(agent)
    update_to(listed, release("0.1.7", "Seven a.", "Seven b."))
    told = packet(agent)
    assert told["whats_new"] == {
        "notice": whats_new.NOTICE,
        "since": "0.1.6",
        "to": "0.1.7",
        "releases": [
            {
                "version": "0.1.7",
                "date": "2026-12-30",
                "notes": ["Seven a.", "Seven b."],
                "changes": "https://example.test/CHANGELOG.md#0.1.7",
            }
        ],
        "total": 2,
        "truncated": False,
    }
    assert list(told).index("whats_new") < list(told).index("me")  # at the top, in no project
    assert mark(migrated, agent) == "0.1.7"
    assert "whats_new" not in packet(agent)


def test_several_releases_come_in_one_packet_newest_first_and_one_without_a_note_is_left_out(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    packet(agent)
    update_to(listed, release("0.1.9", "Nine."), release("0.1.8"), release("0.1.7", "Seven."))
    told = packet(agent)["whats_new"]
    assert (told["since"], told["to"], told["total"]) == ("0.1.6", "0.1.9", 2)
    assert [r["version"] for r in told["releases"]] == ["0.1.9", "0.1.7"]
    assert mark(migrated, agent) == "0.1.9"


def test_a_release_without_a_note_moves_the_mark_and_tells_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    packet(agent)
    update_to(listed, release("0.1.7"))
    assert "whats_new" not in packet(agent)
    assert mark(migrated, agent) == "0.1.7"


def test_a_new_instance_inherits_the_newest_mark_of_its_agents_instances(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    first = flow.agent(make_client, owner)
    packet(first)  # marked at 0.1.6
    update_to(listed, release("0.1.7", "Seven."))
    other = second(make_client, owner, first)
    told = packet(other)["whats_new"]
    assert (told["since"], told["to"]) == ("0.1.6", "0.1.7")
    assert mark(migrated, other) == "0.1.7"
    assert mark(migrated, first) == "0.1.6"  # the marks stay apart after the start


def test_a_replacing_instance_inherits_the_mark_of_the_one_it_replaces(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    first = flow.agent(make_client, owner)
    packet(first)
    update_to(listed, release("0.1.7", "Seven."))
    after = flow.agent(make_client, owner, agent={"id": first.id}, replaces=first.instance)
    told = packet(after)["whats_new"]
    assert (told["since"], [r["version"] for r in told["releases"]]) == ("0.1.6", ["0.1.7"])


def test_a_new_instance_starts_at_the_newer_of_two_marks(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    first = flow.agent(make_client, owner)
    other = second(make_client, owner, first)
    packet(first)
    packet(other)
    update_to(listed, release("0.1.7", "Seven."))
    packet(first)  # 0.1.7; `other` stays at 0.1.6
    update_to(listed, release("0.1.8", "Eight."))
    third = second(make_client, owner, first)
    told = packet(third)["whats_new"]
    assert (told["since"], [r["version"] for r in told["releases"]]) == ("0.1.7", ["0.1.8"])


def test_a_revoked_instances_mark_counts_for_a_new_one(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    first = flow.agent(make_client, owner)
    packet(first)
    with migrated.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == first.credential_id)
            .values(revoked_at=clock.now())
        )
    update_to(listed, release("0.1.7", "Seven."))
    other = second(make_client, owner, first)
    assert packet(other)["whats_new"]["since"] == "0.1.6"


def test_two_instances_are_each_told_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    first = flow.agent(make_client, owner)
    other = second(make_client, owner, first)
    packet(first)
    packet(other)
    update_to(listed, release("0.1.7", "Seven."))
    for agent in (first, other):
        assert packet(agent)["whats_new"]["to"] == "0.1.7"
    for agent in (first, other):
        assert "whats_new" not in packet(agent)


# --- the bounds -----------------------------------------------------------------------------


def test_the_cut_at_5_releases() -> None:
    after = tuple(release(f"0.2.{n}", f"Note {n}.") for n in range(7, 0, -1))
    told = whats_new.shown(after, "0.2.0", "0.2.7")
    assert told is not None
    assert [r["version"] for r in told["releases"]] == ["0.2.7", "0.2.6", "0.2.5", "0.2.4", "0.2.3"]
    assert (told["total"], told["truncated"]) == (7, True)


def test_the_cut_at_4_kib_takes_whole_notes_up_to_the_first_that_does_not_fit() -> None:
    long = "x" * 1000
    after = (
        release("0.2.2", long, long, long),
        release("0.2.1", long, long, "short"),  # the second does not fit; `short` is not taken
    )
    told = whats_new.shown(after, "0.2.0", "0.2.2")
    assert told is not None
    assert [len(r["notes"]) for r in told["releases"]] == [3, 1]
    assert sum(len(n) for r in told["releases"] for n in r["notes"]) == 4000
    assert (told["total"], told["truncated"]) == (6, True)
    exactly = whats_new.shown((release("0.2.1", "y" * 4096),), "0.2.0", "0.2.1")
    assert exactly is not None and exactly["truncated"] is False


def test_a_release_none_of_whose_notes_fits_is_left_out() -> None:
    after = (release("0.2.2", "x" * 4000), release("0.2.1", "y" * 200))
    told = whats_new.shown(after, "0.2.0", "0.2.2")
    assert told is not None
    assert [r["version"] for r in told["releases"]] == ["0.2.2"]
    assert (told["total"], told["truncated"]) == (2, True)


def test_a_cut_packet_moves_the_mark_all_the_same(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    packet(agent)
    update_to(listed, *(release(f"0.2.{n}", f"Note {n}.") for n in range(6, 0, -1)))
    assert packet(agent)["whats_new"]["truncated"] is True
    assert mark(migrated, agent) == "0.2.6"
    assert "whats_new" not in packet(agent)


# --- a mark the list lacks ------------------------------------------------------------------


def test_a_mark_the_list_lacks_tells_nothing_and_stays(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    set_mark(migrated, agent, "0.1.9")  # a newer deployment's
    assert "whats_new" not in packet(agent)
    assert mark(migrated, agent) == "0.1.9"


def test_an_instance_without_a_mark_whose_profile_is_ahead_gets_none(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    first = flow.agent(make_client, owner)
    packet(first)
    other = second(make_client, owner, first)
    set_mark(migrated, first, "0.1.9")
    assert "whats_new" not in packet(other)
    assert mark(migrated, other) is None
    update_to(listed, release("0.1.9", "Nine."))  # a hub whose list has every mark
    assert "whats_new" not in packet(other)  # starts at 0.1.9, told nothing
    assert mark(migrated, other) == "0.1.9"


# --- what moves nothing ---------------------------------------------------------------------


def test_a_refused_resume_moves_nothing_and_carries_none(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    packet(agent)
    update_to(listed, release("0.1.7", "Seven."))
    other = flow.project(owner, "other")
    factory.attach(migrated, agent, other["id"])  # two attachments: refused (§5.2)
    refused = agent.resume()
    assert refused.status_code == 409, refused.text
    assert mark(migrated, agent) == "0.1.6"


def test_the_small_packet_of_an_isolated_membership_moves_nothing_and_carries_none(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    packet(agent)
    update_to(listed, release("0.1.7", "Seven."))

    def isolate(since: Any) -> None:
        with migrated.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == agent.id)
                .values(isolated_since=since, isolated_reason="a test", isolated_by=owner.id)
            )

    isolate(clock.now())
    small = packet(agent)
    assert "whats_new" not in small and "session" not in small
    assert mark(migrated, agent) == "0.1.6"
    isolate(None)
    assert packet(agent)["whats_new"]["to"] == "0.1.7"  # the next full packet carries it


def test_a_resume_at_the_newest_release_writes_no_mark(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    """An own mark already at `to` has nowhere to move, so the resume issues no UPDATE of it;
    an instance without an own mark that inherits `to` still has it written."""
    first = flow.agent(make_client, owner)
    packet(first)  # marked at 0.1.6, the newest
    other = second(make_client, owner, first)
    assert mark(migrated, other) is None

    def mark_writes(agent: flow.Agent) -> list[str]:
        statements: list[str] = []

        def seen(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
            if statement.lstrip().upper().startswith("UPDATE") and "told_release" in statement:
                statements.append(statement)

        with migrated.begin() as conn:
            event.listen(conn, "before_cursor_execute", seen)
            assert whats_new.block(conn, agent.credential_id, agent.id) is None
        return statements

    assert mark_writes(first) == []
    assert mark(migrated, first) == "0.1.6"
    assert len(mark_writes(other)) == 1  # inherits 0.1.6 and stores it
    assert mark(migrated, other) == "0.1.6"
    assert mark_writes(other) == []


# --- who gets it ----------------------------------------------------------------------------


def test_an_agent_with_trust_outside_gets_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    agent = flow.agent(make_client, owner)
    packet(agent)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent.id).values(trust="outside")
        )
    update_to(listed, release("0.1.7", "Seven."))
    told = packet(agent)
    assert told["membership"]["trust"] == "outside"
    assert told["whats_new"]["to"] == "0.1.7"


# --- two resumes at once --------------------------------------------------------------------


def test_two_resumes_at_once_leave_the_mark_at_to(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, listed: list[Release]
) -> None:
    """Two resumes of one instance built from the same stored mark both carry the notes; the
    write is judged by the mark as stored at the write, so the second leaves the first's `to`.
    Between two hubs on different releases the newer `to` stays, whichever writes last."""
    agent = flow.agent(make_client, owner)
    packet(agent)
    older = tuple(listed)
    newer = (release("0.1.7", "Seven."), *older)
    with migrated.begin() as conn:
        whats_new._store(conn, agent.credential_id, newer)
        whats_new._store(conn, agent.credential_id, newer)
    assert mark(migrated, agent) == "0.1.7"
    with migrated.begin() as conn:  # the older replica writes after the newer one
        whats_new._store(conn, agent.credential_id, older)
    assert mark(migrated, agent) == "0.1.7"
    set_mark(migrated, agent, "0.1.5")
    with migrated.begin() as conn:  # the older replica first, then the newer one
        whats_new._store(conn, agent.credential_id, older)
        assert mark_in(conn, agent) == "0.1.6"
        whats_new._store(conn, agent.credential_id, newer)
    assert mark(migrated, agent) == "0.1.7"


def mark_in(conn: Any, agent: flow.Agent) -> str | None:
    value: str | None = conn.execute(
        select(t.credential.c.told_release).where(t.credential.c.id == agent.credential_id)
    ).scalar_one()
    return value


# --- the shipped list -----------------------------------------------------------------------


@pytest.mark.wheel
def test_the_release_list_is_in_the_package_and_loads() -> None:
    """Whatever this runs from, a checkout or the installed wheel (CI's hub-wheel job), the list
    ships inside the package and loads, each release once."""
    assert (files("maity_hub") / "agent_notes.json").is_file()
    whats_new.shipped.cache_clear()
    shipped = whats_new.shipped()
    assert shipped and all(isinstance(r.notes, tuple) for r in shipped)
    assert len({r.version for r in shipped}) == len(shipped)
