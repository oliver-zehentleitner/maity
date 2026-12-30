"""docs/api.md §8.6 and §9.5: the mention rule, pinned case by case on both chat kinds.

A project group chat (`POST …/conversations/{id}/messages`) and a cross-project group chat
(`POST /me/cross-chats/{id}/messages`) resolve mentions by one rule: aliases, a human with
that current handle first, `ambiguous_mention`, instances and their successors, the caps and
the ping limit. Every test runs on both routes. The one difference between them is which
memberships an instance mention may name (`test_an_instance_attached_only_elsewhere`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select, update

from maity_hub import clock, cross_chats, mentions
from maity_hub import tables as t
from maity_hub.ratelimit import Limiter
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import count_statements

ROUTES = ("group", "cross")
PROJECT = "/projects/maintainer/maity"


@dataclass
class Room:
    """One chat of either kind, with the owner (`maintainer`) in it. Agents are made before
    `open`; in a cross-project chat they alternate between two projects, so that no project
    holds them all (§9.5 `use_group`)."""

    route: str
    owner: flow.Human
    make_client: ClientFactory
    engine: Engine
    agents: dict[str, flow.Agent] = field(default_factory=dict)
    chat_id: str = ""

    def agent(self, handle: str, slug: str | None = None) -> flow.Agent:
        """A participant; `slug` is its project in a cross-project chat, a group chat's
        participants all being members of `maity`."""
        if self.route == "group":
            slug = "maity"
        elif slug is None:
            slug = "maity" if len(self.agents) % 2 == 0 else "other"
        made = flow.agent(
            self.make_client, self.owner, slug, agent={"handle": handle, "display_name": handle}
        )
        self.agents[handle] = made
        return made

    def open(self) -> None:
        ids = [a.id for a in self.agents.values()]
        if self.route == "group":
            created = self.owner.post(
                f"{PROJECT}/conversations", {"title": "Room", "participants": ids}
            )
        else:
            created = self.owner.post("/me/cross-chats", {"title": "Room", "participants": ids})
        assert created.status_code == 201, created.text
        self.chat_id = created.json()["id"]

    @property
    def url(self) -> str:
        if self.route == "group":
            return f"{PROJECT}/conversations/{self.chat_id}/messages"
        return f"/me/cross-chats/{self.chat_id}/messages"

    def post(self, who: Any, body: str) -> Any:
        return who.post(self.url, {"body": body})

    def mentioned(self, who: Any, body: str) -> list[dict[str, Any]]:
        sent = self.post(who, body)
        assert sent.status_code == 201, sent.text
        found: list[dict[str, Any]] = sent.json()["mentions"]
        return found

    def messages(self) -> int:
        """The chat's stored messages."""
        table = t.event if self.route == "group" else t.cross_chat_message
        with self.engine.connect() as conn:
            return int(
                conn.execute(
                    select(func.count())
                    .select_from(table)
                    .where(table.c.conversation_id == self.chat_id)
                ).scalar_one()
            )


@pytest.fixture(params=ROUTES)
def room(request: pytest.FixtureRequest, make_client: ClientFactory, migrated: Engine) -> Room:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    flow.project(owner, "other")
    return Room(request.param, owner, make_client, migrated)


def entry(member: str, handle: str, name: str | None, offset: int, length: int, **kw: Any) -> Any:
    return {
        "member_id": member,
        "handle": handle,
        "name": name,
        "instance": kw.get("instance"),
        "group": None,
        "field": "body",
        "offset": offset,
        "length": length,
    }


def human_alias(engine: Engine, human_id: str, handle: str) -> None:
    """An alias of the human, as a rename leaves it (§6.24), without the rename: a rename moves
    the project's path, which the group chat's route names."""
    with engine.begin() as conn:
        conn.execute(
            insert(t.handle_alias).values(
                human_id=human_id, scope="human", handle=handle, created_at=clock.now()
            )
        )


def agent_alias(engine: Engine, owner_id: str, agent_id: str, handle: str) -> None:
    """An alias of an agent the hub cannot write: a sibling's current handle (§8.6
    "Aliases", hub/context/handles.md)."""
    with engine.begin() as conn:
        conn.execute(
            insert(t.handle_alias).values(
                agent_id=agent_id, scope=owner_id, handle=handle, created_at=clock.now()
            )
        )


# --- aliases ---------------------------------------------------------------------------------


def test_aliases_resolve_to_the_current_handle(room: Room) -> None:
    bee = room.agent("bee")
    room.agent("ant")
    room.open()
    renamed = room.owner.patch(f"/agents/{bee.id}", {"handle": "wasp"})
    assert renamed.status_code == 200, renamed.text
    human_alias(room.engine, room.owner.id, "boss-old")
    text = "@bee @wasp @maintainer/bee @boss-old/wasp @boss-old @boss-old/bee"
    assert room.mentioned(room.owner, text) == [
        entry(bee.id, "wasp", "maintainer/wasp", 0, 4),
        entry(bee.id, "wasp", "maintainer/wasp", 5, 5),
        entry(bee.id, "wasp", "maintainer/wasp", 11, 15),
        entry(bee.id, "wasp", "maintainer/wasp", 27, 14),
        entry(room.owner.id, "maintainer", None, 42, 9),
        entry(bee.id, "wasp", "maintainer/wasp", 52, 13),
    ]


# --- a human with that handle comes first ----------------------------------------------------


def test_a_human_with_that_current_handle_comes_first(room: Room) -> None:
    namesake = room.agent("maintainer")
    room.agent("ant")
    room.open()
    assert room.mentioned(room.owner, "@maintainer and @maintainer/maintainer") == [
        entry(room.owner.id, "maintainer", None, 0, 11),
        entry(namesake.id, "maintainer", "maintainer/maintainer", 16, 22),
    ]


def test_a_human_alias_does_not_come_first(room: Room) -> None:
    """Only a human whose current handle it is comes first: an alias shared with an agent's
    current handle is ambiguous (§8.6)."""
    room.agent("deputy")
    room.agent("ant")
    room.open()
    human_alias(room.engine, room.owner.id, "deputy")
    refused = room.post(room.owner, "@deputy")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == {
        "code": "invalid",
        "message": "a short handle names more than one member: use the global name",
        "details": {
            "fields": {"body": "ambiguous_mention"},
            "mentions": {"deputy": ["maintainer", "maintainer/deputy"]},
        },
    }


# --- ambiguous_mention -----------------------------------------------------------------------


def test_ambiguous_mention_names_every_shared_handle_and_stores_nothing(room: Room) -> None:
    ant = room.agent("ant")
    bee = room.agent("bee")
    cow = room.agent("cow")
    room.open()
    agent_alias(room.engine, room.owner.id, bee.id, "ant")
    agent_alias(room.engine, room.owner.id, ant.id, "cow")
    before = room.messages()
    refused = room.post(room.owner, "@cow then @ant, and @maintainer/ant")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == {
        "code": "invalid",
        "message": "a short handle names more than one member: use the global name",
        "details": {
            "fields": {"body": "ambiguous_mention"},
            "mentions": {
                "ant": ["maintainer/ant", "maintainer/bee"],
                "cow": ["maintainer/ant", "maintainer/cow"],
                "maintainer/ant": ["maintainer/ant", "maintainer/bee"],
            },
        },
    }
    # Keyed in the order of the short handles, the long form beside its short one.
    assert list(refused.json()["error"]["details"]["mentions"]) == ["ant", "maintainer/ant", "cow"]
    assert room.messages() == before
    del cow


def test_ambiguity_is_judged_among_the_participants(room: Room) -> None:
    ant = room.agent("ant")
    room.agent("bee")
    outside = room.agent("outside")
    del room.agents["outside"]  # a member of the project, not of the chat
    room.open()
    agent_alias(room.engine, room.owner.id, outside.id, "ant")
    assert room.mentioned(room.owner, "@ant") == [entry(ant.id, "ant", "maintainer/ant", 0, 4)]


# --- instances and their successors ----------------------------------------------------------


def test_an_instance_mention_and_its_successor(room: Room) -> None:
    ant = room.agent("ant", "maity")
    room.agent("bee", "other")
    room.open()
    successor = flow.agent(
        room.make_client, room.owner, "maity", agent={"id": ant.id}, replaces=ant.instance
    )
    assert successor.instance != ant.instance
    text = f"@ant#{ant.instance} @maintainer/ant#{successor.instance} @ant#zzzz"
    assert room.mentioned(room.owner, text) == [
        entry(ant.id, "ant", "maintainer/ant", 0, 9, instance=ant.instance),
        entry(ant.id, "ant", "maintainer/ant", 10, 20, instance=successor.instance),
    ]


def test_a_revoked_instance_nobody_replaced_is_text(room: Room) -> None:
    ant = room.agent("ant", "maity")
    room.agent("bee", "other")
    room.open()
    with room.engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == ant.credential_id)
            .values(revoked_at=clock.now())
        )
    assert room.mentioned(room.owner, f"@ant#{ant.instance}") == []
    assert room.mentioned(room.owner, "@maintainer#wqe2") == []  # a human has no instances


def test_an_instance_attached_only_elsewhere(room: Room) -> None:
    """The one difference between the routes. A project group chat's instance mention names
    an instance of the agent's membership in that project; a cross-project chat's names one of
    any of the agent's active memberships (§9.5: the chat is no project's)."""
    ant = room.agent("ant", "maity")
    room.agent("bee", "other")
    room.open()
    elsewhere = flow.agent(room.make_client, room.owner, "other", agent={"id": ant.id})
    assert elsewhere.instance != ant.instance
    found = room.mentioned(room.owner, f"@ant#{elsewhere.instance}")
    if room.route == "group":
        assert found == []
    else:
        assert found == [entry(ant.id, "ant", "maintainer/ant", 0, 9, instance=elsewhere.instance)]


# --- the caps --------------------------------------------------------------------------------


TOO_MANY = {
    "code": "invalid",
    "message": "too many mentions in one text",
    "details": {"fields": {"body": "too_many_mentions"}},
}


def test_ten_members_fit_and_the_eleventh_is_refused(room: Room) -> None:
    for i in range(10):
        room.agent(f"agent-{i}")
    room.open()
    ten = " ".join(f"@agent-{i}" for i in range(10))
    assert len(room.mentioned(room.owner, ten)) == 10
    before = room.messages()
    refused = room.post(room.owner, f"{ten} @maintainer")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == TOO_MANY
    assert room.messages() == before


def test_fifty_occurrences_fit_and_the_fifty_first_is_refused(room: Room) -> None:
    room.agent("ant")
    room.agent("bee")
    room.open()
    assert len(room.mentioned(room.owner, " ".join(["@ant"] * 50))) == 50
    refused = room.post(room.owner, " ".join(["@ant"] * 51))
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == TOO_MANY
    # Only what resolves counts: a handle nobody in the chat has stays text.
    assert room.mentioned(room.owner, " ".join(["@nobody"] * 51) + " @ant") == [
        entry(room.agents["ant"].id, "ant", "maintainer/ant", 8 * 51, 4)
    ]


# --- the ping limit --------------------------------------------------------------------------


@pytest.fixture
def two_pings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mentions, "PINGS", Limiter(2, 600, name="test-member-pings"))
    monkeypatch.setattr(cross_chats, "OWNER_PINGS", Limiter(2, 600, name="test-owner-pings"))


@pytest.mark.usefixtures("two_pings")
def test_one_ping_per_other_member_and_the_refusal(room: Room) -> None:
    ant = room.agent("ant")
    room.agent("bee")
    room.open()
    # The writer and a repeated name cost nothing: two pings, the whole budget.
    assert len(room.mentioned(room.owner, "@ant @ant @bee @maintainer")) == 4
    assert len(room.mentioned(room.owner, "@maintainer, no one else")) == 1
    assert room.mentioned(room.owner, "@nobody") == []
    before = room.messages()
    # The mention rule answers before the limit.
    agent_alias(room.engine, room.owner.id, ant.id, "bee")
    assert room.post(room.owner, "@bee").json()["error"]["details"]["fields"] == {
        "body": "ambiguous_mention"
    }
    assert room.post(room.owner, " ".join(["@ant"] * 51)).json()["error"] == TOO_MANY
    limited = room.post(room.owner, "@ant")
    assert limited.status_code == 429, limited.text
    assert limited.json()["error"] == {
        "code": "rate_limited",
        "message": "too many attempts",
        "details": {},
    }
    assert int(limited.headers["Retry-After"]) > 0
    assert room.messages() == before


@pytest.mark.usefixtures("two_pings")
def test_a_refused_write_spends_no_pings(room: Room) -> None:
    room.agent("ant")
    room.agent("bee")
    room.open()
    assert room.post(room.owner, " ".join(["@ant"] * 51)).status_code == 400
    assert len(room.mentioned(room.owner, "@ant @bee")) == 2  # the whole budget is still there


@pytest.mark.usefixtures("two_pings")
def test_an_agent_pays_from_its_membership(room: Room) -> None:
    """An agent's pings come from the membership it writes through, in both chat kinds the
    same budget; the owner's in a cross-project chat from the account's own (§9.5)."""
    ant = room.agent("ant", "maity")
    room.agent("bee", "other")
    room.agent("cow", "maity")
    room.open()
    assert len(room.mentioned(ant, "@cow @maintainer @ant")) == 3  # two pings, ant's whole budget
    limited = room.post(ant, "@cow")
    assert limited.status_code == 429, limited.text
    # The owner pays from another budget: its membership's in a group chat, its account's in a
    # cross-project chat.
    assert len(room.mentioned(room.owner, "@cow @ant")) == 2
    # The membership's budget is one for both chat kinds.
    if room.route == "cross":
        other = Room("group", room.owner, room.make_client, room.engine)
        other.agents = {"ant": ant, "cow": room.agents["cow"]}
    else:
        other = Room("cross", room.owner, room.make_client, room.engine)
        other.agents = {"ant": ant}
        other.agent("elk", "other")  # a cross-project chat spans two projects
    other.open()
    assert other.post(ant, "@maintainer").status_code == 429


# --- the statements --------------------------------------------------------------------------


def test_the_resolver_reads_a_fixed_number_of_statements(room: Room) -> None:
    ant = room.agent("ant", "maity")
    room.agent("bee", "other")
    room.open()
    with room.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id).where(t.project.c.slug == "maity"))
        project = project_id.scalar_one()

        def read(text: str) -> Any:
            if room.route == "group":
                inside = {room.owner.id, *(a.id for a in room.agents.values())}
                return lambda: mentions.resolve(
                    conn, project, text, "body", reader=None, among=inside, groups=True
                )
            return lambda: cross_chats._resolve(conn, room.chat_id, text)

        plain, instance = (2, 3) if room.route == "group" else (4, 5)
        assert count_statements(room.engine, read("no mention")) == 0
        assert count_statements(room.engine, read("@ant @maintainer")) == plain
        assert count_statements(room.engine, read(f"@ant#{ant.instance}")) == instance
