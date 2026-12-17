"""The three readers of a human's outside chats (`outside_chat.unread_by_project`,
`owner_marks`, `entries`; docs/api.md §9.1, §9.3, §18.2) and the routes that serve them (the
bell, `GET /me/conversations`, a project's conversation list), pinned with full answers before
they moved onto one grouped read (tsk-cegwjfz94y97): several agents across projects, with and
without marks and messages, a deleted profile, an ended membership, the owner's own messages
(as no member and as a member then), a mark past every message, other events in the chat."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, outside_chat
from maity_hub import tables as t
from maity_hub.views import ts
from tests import factory, flow
from tests.conftest import ClientFactory

BASE = clock.now().replace(microsecond=0) - timedelta(hours=2)


@dataclass
class World:
    engine: Engine
    human: flow.Human
    projects: dict[str, str] = field(default_factory=dict)  # slug: id
    agents: dict[str, Any] = field(default_factory=dict)  # handle: factory.Agent
    seqs: dict[str, int] = field(default_factory=dict)  # name: seq
    ats: dict[str, Any] = field(default_factory=dict)  # name: at
    minute: list[int] = field(default_factory=lambda: [0])

    def project(self, slug: str) -> str:
        self.projects[slug] = factory.project(self.engine, slug)
        return self.projects[slug]

    def agent(
        self, slug: str, handle: str, owner: str | None = None, trust: str = "outside"
    ) -> Any:
        made = factory.agent(
            self.engine, self.projects[slug], owner or self.human.id, trust=trust, role="coder"
        )
        with self.engine.begin() as conn:
            conn.execute(
                update(t.agent_profile)
                .where(t.agent_profile.c.id == made.agent_id)
                .values(handle=handle)
            )
        self.agents[handle] = made
        return made

    def say(
        self,
        name: str,
        slug: str,
        chat: str,
        *,
        by: int | None = None,
        human: str | None = None,
        kind: str = "message",
        redacted: bool = False,
    ) -> int:
        """An event in `chat` of `slug`: by the membership `by`, or by `human` with none."""
        self.minute[0] += 1
        at = BASE + timedelta(minutes=self.minute[0])
        conversation = self.agents[chat].agent_id if chat in self.agents else chat
        with self.engine.begin() as conn:
            key = conn.execute(
                insert(t.event).values(
                    project_id=self.projects[slug],
                    kind=kind,
                    at=at,
                    actor_membership=by,
                    actor_human_id=human,
                    audience=[f"member:{conversation}", f"member:{self.human.id}"],
                    conversation_id=conversation,
                    payload={"type": "chat", "body": f"body {name}"},
                    redacted=redacted,
                )
            ).inserted_primary_key
        assert key is not None
        self.seqs[name], self.ats[name] = int(key[0]), at
        return int(key[0])

    def mark(self, handle: str, seq: int) -> None:
        made = self.agents[handle]
        with self.engine.begin() as conn:
            conn.execute(
                insert(t.conversation_read).values(
                    reader=made.membership_id, conversation_id=made.agent_id, last_seq=seq
                )
            )

    def joined(self, handle: str) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(
                select(t.membership.c.joined_at).where(
                    t.membership.c.id == self.agents[handle].membership_id
                )
            ).scalar_one()


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine) -> World:
    """`one`: cat (marked between messages, the owner writes as no member), ant (nothing),
    bee (deleted profile, no mark, an event of another kind last), kit (marked on its own
    message, written last of all); dog (trust member) and eel
    (another owner's) are no outside chats of the human. `two`: fox (mark past every message),
    gnu (membership ended), hen (the owner wrote as a member then, a message of hen's elsewhere).
    `three`: the human is a member; ibis is marked there. `four`: jay, no messages."""
    human = flow.human(make_client, migrated, "oc-owner")
    other = factory.human(migrated, "oc-other")
    w = World(migrated, human)
    for slug in ("oc-one", "oc-two", "oc-three", "oc-four"):
        w.project(slug)
    cat, ant, bee = (w.agent("oc-one", h) for h in ("oc-cat", "oc-ant", "oc-bee"))
    kit = w.agent("oc-one", "oc-kit")
    dog = w.agent("oc-one", "oc-dog", trust="member")
    eel = w.agent("oc-one", "oc-eel", owner=other)
    fox, gnu, hen = (w.agent("oc-two", h) for h in ("oc-fox", "oc-gnu", "oc-hen"))
    ibis = w.agent("oc-three", "oc-ibis")
    w.agent("oc-four", "oc-jay")
    member_then = factory.membership(migrated, w.projects["oc-two"], "member", human_id=human.id)
    member = factory.membership(migrated, w.projects["oc-three"], "member", human_id=human.id)
    with migrated.begin() as conn:
        conn.execute(  # before the messages, whose bell items it reads (§18.1)
            update(t.membership)
            .where(t.membership.c.id == member)
            .values(joined_at=BASE - timedelta(hours=1))
        )
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == bee.agent_id)
            .values(deleted_at=clock.now(), live=None)
        )
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id.in_([gnu.membership_id, member_then]))
            .values(active=None, removed_at=clock.now())
        )
    w.say("cat1", "oc-one", "oc-cat", by=cat.membership_id)
    w.say("cat2", "oc-one", "oc-cat", human=human.id)
    w.mark("oc-cat", w.seqs["cat2"])
    w.say("cat3", "oc-one", "oc-cat", by=cat.membership_id)
    w.say("cat4", "oc-one", "oc-cat", by=cat.membership_id, redacted=True)
    w.say("cat5", "oc-one", "oc-cat", human=human.id)
    w.say("bee1", "oc-one", "oc-bee", by=bee.membership_id)
    w.say("bee2", "oc-one", "oc-bee", by=bee.membership_id)
    w.say("bee3", "oc-one", "oc-bee", by=bee.membership_id, kind="task_updated")
    w.say("dog1", "oc-one", "oc-dog", by=dog.membership_id)
    w.say("eel1", "oc-one", "oc-eel", by=eel.membership_id)
    w.say("fox1", "oc-two", "oc-fox", by=fox.membership_id)
    w.say("fox2", "oc-two", "oc-fox", by=fox.membership_id)
    w.mark("oc-fox", w.seqs["fox2"] + 1000)
    w.say("gnu1", "oc-two", "oc-gnu", by=gnu.membership_id)
    w.say("hen1", "oc-two", "oc-hen", by=hen.membership_id)
    w.say("hen2", "oc-two", "oc-hen", by=member_then)
    w.say("hen3", "oc-two", "cnv-elsewhere000", by=hen.membership_id)
    w.say("ibis1", "oc-three", "oc-ibis", by=ibis.membership_id)
    w.mark("oc-ibis", w.seqs["ibis1"])
    w.say("ibis2", "oc-three", "oc-ibis", by=ibis.membership_id)
    w.say("kit1", "oc-one", "oc-kit", by=kit.membership_id)
    w.mark("oc-kit", w.seqs["kit1"])  # on the agent's own message: it is read
    w.say("kit2", "oc-one", "oc-kit", by=kit.membership_id)
    with migrated.begin() as conn:  # the member's bell items, as `events` lists them
        for name in ("ibis1", "ibis2"):
            conn.execute(
                insert(t.notification_recipient).values(
                    human_id=human.id,
                    seq=w.seqs[name],
                    project_id=w.projects["oc-three"],
                    at=w.ats[name],
                    chat=True,
                    mention=False,
                )
            )
    return w


def _order(w: World, pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """As the readers list the chats: by project id, then the agent's handle."""
    return sorted(pairs, key=lambda p: (w.projects[p[0]], p[1]))


def test_owner_marks_names_every_outside_chat_member_or_not(world: World) -> None:
    w = world
    marks = {
        ("oc-one", "oc-cat"): w.seqs["cat2"],
        ("oc-one", "oc-ant"): 0,
        ("oc-one", "oc-bee"): 0,
        ("oc-one", "oc-kit"): w.seqs["kit1"],
        ("oc-two", "oc-fox"): w.seqs["fox2"] + 1000,
        ("oc-two", "oc-hen"): 0,
        ("oc-three", "oc-ibis"): w.seqs["ibis1"],
        ("oc-four", "oc-jay"): 0,
    }

    def expected(slugs: set[str] | None) -> list[tuple[tuple[str, str], int]]:
        return [
            ((w.projects[s], w.agents[h].agent_id), marks[s, h])
            for s, h in _order(w, list(marks))
            if slugs is None or s in slugs
        ]

    with w.engine.connect() as conn:
        assert list(outside_chat.owner_marks(conn, w.human.id).items()) == expected(None)
        two_three = [w.projects["oc-two"], w.projects["oc-three"]]
        assert list(outside_chat.owner_marks(conn, w.human.id, two_three).items()) == expected(
            {"oc-two", "oc-three"}
        )
        assert outside_chat.owner_marks(conn, w.human.id, []) == {}
        assert outside_chat.owner_marks(conn, "hmn-nobody000000") == {}


def test_unread_by_project_counts_the_agents_messages_past_the_mark(world: World) -> None:
    """cat 2 (cat3, cat4 redacted; not the owner's cat5), bee 2 (not the other kind), kit 1
    (kit2, not kit1 on the mark), fox 0, hen 1 (not the owner's as a member, not hen's
    elsewhere), jay 0 but listed; no `three`."""
    w = world
    totals = {"oc-one": 5, "oc-two": 1, "oc-four": 0}
    expected = [(w.projects[s], totals[s]) for s in sorted(totals, key=lambda s: w.projects[s])]
    with w.engine.connect() as conn:
        assert list(outside_chat.unread_by_project(conn, w.human.id).items()) == expected
        assert outside_chat.unread_by_project(conn, "hmn-nobody000000") == {}


def _participants(w: World, handle: str) -> list[dict[str, Any]]:
    owner = {
        "member_id": w.human.id,
        "kind": "human",
        "handle": "oc-owner",
        "meat_proxy": False,
        "meat_proxy_lead": False,
        "meat_proxy_hands": False,
        "meat_proxy_chat": None,
    }
    made = w.agents[handle]
    # A deleted profile (bee) shows as it did: its handle and name are kept (`people`).
    agent = {
        "member_id": made.agent_id,
        "kind": "agent",
        "handle": handle,
        "name": f"oc-owner/{handle}",
    }
    return [owner, agent]


def _preview(w: World, name: str, sender: str) -> dict[str, Any]:
    redacted = name == "cat4"
    return {
        "seq": w.seqs[name],
        "from": sender,
        "body": None if redacted else f"body {name}",
        "sent_at": ts(w.ats[name]),
        "redacted": redacted,
    }


def _entries(w: World) -> dict[tuple[str, str], dict[str, Any]]:
    lasts = {
        "oc-cat": ("cat5", w.human.id, 2),
        "oc-ant": (None, None, 0),
        "oc-bee": ("bee2", w.agents["oc-bee"].agent_id, 2),
        "oc-kit": ("kit2", w.agents["oc-kit"].agent_id, 1),
        "oc-fox": ("fox2", w.agents["oc-fox"].agent_id, 0),
        "oc-hen": ("hen2", w.human.id, 1),
        "oc-jay": (None, None, 0),
    }
    slugs = {"oc-cat": "oc-one", "oc-ant": "oc-one", "oc-bee": "oc-one", "oc-fox": "oc-two"}
    slugs |= {"oc-kit": "oc-one", "oc-hen": "oc-two", "oc-jay": "oc-four"}
    found = {}
    for handle, (name, sender, unread) in lasts.items():
        agent_id = w.agents[handle].agent_id
        found[slugs[handle], handle] = {
            "id": agent_id,
            "kind": "direct",
            "agent_id": agent_id,
            "title": None,
            "participants": _participants(w, handle),
            "access": "party",
            "closed_at": None,
            "last_message_at": ts(w.ats[name]) if name else None,
            "unread": unread,
            "mentions_unread": 0,
            "last_message": _preview(w, name, sender) if name else None,
            "_activity": w.ats[name] if name else w.joined(handle),
            "_project": w.projects[slugs[handle]],
        }
    return found


def _same_moments(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """SQLite gives the stored moments back without a zone: compared as UTC."""
    for entry in found:
        moment = entry["_activity"]
        if moment.tzinfo is None:
            entry["_activity"] = moment.replace(tzinfo=BASE.tzinfo)
    return found


def test_entries_are_the_outside_chats_with_their_last_message_and_unread(
    world: World,
) -> None:
    w = world
    every = _entries(w)
    with w.engine.connect() as conn:
        found = _same_moments(outside_chat.entries(conn, w.human.id))
        assert found == [every[k] for k in _order(w, list(every))]
        two = _same_moments(outside_chat.entries(conn, w.human.id, [w.projects["oc-two"]]))
        assert two == [every[k] for k in _order(w, [("oc-two", "oc-fox"), ("oc-two", "oc-hen")])]
        assert outside_chat.entries(conn, w.human.id, [w.projects["oc-three"]]) == []
        assert outside_chat.entries(conn, "hmn-nobody000000") == []


def test_the_bell_and_the_lists_serve_the_same_numbers(world: World) -> None:
    """The routes over the three readers: the bell's counts (`unread_by_project`, and the
    marks of `three`, where the human is a member), `GET /me/conversations` (`entries` and the
    member's list), a project's list as the owner outside (`entries`) and as a member."""
    w = world
    bell = w.human.get("/me/notifications")
    assert bell.status_code == 200, bell.text
    answer = bell.json()
    assert answer["counts"] == {"inbox": 0, "chat": 7, "mention": 0, "security": 0, "total": 7}
    # The member's project first, then the outside ones in project id order; `four`, whose
    # count is 0, is not shown.
    outside = {
        "oc-one": {"member": False, "inbox": 0, "chat": 5, "total": 5},
        "oc-two": {"member": False, "inbox": 0, "chat": 1, "total": 1},
    }
    by_project = answer["by_project"]
    assert list(by_project) == ["maintainer/oc-three"] + [
        f"maintainer/{s}" for s in sorted(outside, key=lambda s: w.projects[s])
    ]
    assert {k: by_project[f"maintainer/{k}"] for k in outside} == outside
    three = by_project["maintainer/oc-three"]
    assert (three["member"], three["chat"], three["total"]) == (True, 1, 1)
    # Where the human is a member, an item of ibis' chat is read up to the mark on ibis'
    # membership (`owner_marks`, `items._chat_marks`).
    chats = [i for i in answer["items"] if i["kind"] == "chat"]
    ibis = w.agents["oc-ibis"].agent_id
    assert [(i["seq"], i["target"]["id"], i["read"]) for i in chats] == [
        (w.seqs["ibis2"], ibis, False),
        (w.seqs["ibis1"], ibis, True),
    ]
    mine = w.human.get("/me/conversations")
    assert mine.status_code == 200, mine.text
    every = _entries(w)
    listed = [
        (i["project"]["slug"], i["id"], i["unread"], i["last_message_at"], i["last_message"])
        for i in mine.json()["items"]
    ]
    every["oc-three", "oc-ibis"] = {
        "id": ibis,
        "unread": 1,
        "last_message_at": ts(w.ats["ibis2"]),
        "last_message": _preview(w, "ibis2", ibis),
    }
    # The band with unread first, then the rest (§9.3), each by newest activity: the last
    # message, else the join (jay joined after ant, both after every message).
    newest = ["oc-kit", "oc-ibis", "oc-hen", "oc-bee", "oc-cat", "oc-jay", "oc-ant", "oc-fox"]
    slug = {h: s for s, h in every}
    assert listed == [
        (
            slug[h],
            every[slug[h], h]["id"],
            every[slug[h], h]["unread"],
            every[slug[h], h]["last_message_at"],
            every[slug[h], h]["last_message"],
        )
        for h in newest
    ]
    assert mine.json()["totals"] == {"unread": 7, "mentions_unread": 0}
    one = w.human.get("/projects/maintainer/oc-one/conversations")
    assert one.status_code == 200, one.text
    assert [(i["id"], i["unread"], i["last_message"]) for i in one.json()["items"]] == [
        (every[k]["id"], every[k]["unread"], every[k]["last_message"])
        for k in (
            ("oc-one", "oc-kit"),
            ("oc-one", "oc-bee"),
            ("oc-one", "oc-cat"),
            ("oc-one", "oc-ant"),
        )
    ]
    three = w.human.get("/projects/maintainer/oc-three/conversations")
    assert three.status_code == 200, three.text
    assert [(i["id"], i["unread"]) for i in three.json()["items"]] == [(ibis, 1)]
