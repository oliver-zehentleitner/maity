"""docs/api.md §9.8, the room: opening an agent chat with its nine steps, who is admitted
and who waits, the view and the list per reader, and what closes a chat: an owner, an answer,
an entry, an account's end, and every path on which an agent's last membership ends."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select, update

from maity_hub import account_deletion, agent_chats, chat_gate, clock, events, idempotency
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.config import Settings
from maity_hub.routes import agent_chats as agent_chat_routes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import listening
from tests.test_chat_access import allow, deny, profile
from tests.test_chat_access_history import items as history
from tests.test_chat_access_incoming import judged
from tests.test_chat_request import answer, requests, the_request

VIEW = {
    "id",
    "kind",
    "created_by",
    "created_at",
    "participants",
    "observers",
    "foreign",
    "closed_at",
    "closed_reason",
    "access",
}
PARTICIPANT = {
    "member_id",
    "kind",
    "handle",
    "name",
    "owner_id",
    "joined_at",
    "waiting",
    "incoming",
    "outgoing",
    "screening",
}


@pytest.fixture(params=[False, True], ids=["switch-off", "switch-on"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """Every case with the agent firewall's switch off, as installed, and on: an agent chat
    exists only through the entries, so the request and the admission are the same in both."""
    return replace(settings, agent_firewall=bool(request.param))


@pytest.fixture
def anna(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "anna")


@pytest.fixture
def ben(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "ben")


class Bot:
    """An agent profile with one active membership, and a client that calls as it."""

    def __init__(
        self,
        make_client: ClientFactory,
        engine: Engine,
        owner: flow.Human,
        project: str,
        role: str = "member",
        trust: str | None = None,
    ):
        made = factory.agent(engine, project, owner.id, role, trust=trust)
        self.id = made.agent_id
        self.name = f"{owner.handle}/{made.agent_id}"  # its handle is its id (`factory.agent`)
        self.project = project
        self.client = make_client()
        self.headers = {"Authorization": f"Bearer {made.value}"}

    def get(self, path: str) -> Any:
        return self.client.get(f"/api/v1{path}", headers=self.headers)

    def send(self, method: str, path: str, body: Any = None) -> Any:
        headers = {**self.headers, "Idempotency-Key": f"key-{self.id}-{method}-{path}"[:64]}
        return self.client.request(method, f"/api/v1{path}", json=body, headers=headers)


@pytest.fixture
def web(anna: flow.Human) -> str:
    return str(flow.project(anna, "web")["id"])


@pytest.fixture
def api(ben: flow.Human, migrated: Engine) -> str:
    return factory.project(migrated, "api", owner_id=ben.id)


@pytest.fixture
def mine(make_client: ClientFactory, migrated: Engine, anna: flow.Human, web: str) -> Bot:
    return Bot(make_client, migrated, anna, web)


@pytest.fixture
def theirs(make_client: ClientFactory, migrated: Engine, ben: flow.Human, api: str) -> Bot:
    """Ben's agent, in another project than Anna's: the two are a foreign pair."""
    return Bot(make_client, migrated, ben, api)


@pytest.fixture
def mate(make_client: ClientFactory, migrated: Engine, ben: flow.Human, web: str) -> Bot:
    """Ben's agent in Anna's project: with `mine` a team pair."""
    return Bot(make_client, migrated, ben, web)


def opening(who: flow.Human, agent: Bot, other: Bot | str, **body: Any) -> Any:
    name = other if isinstance(other, str) else other.name
    return who.post("/me/agent-chats", {"agent": agent.id, "with": name, **body})


def opened(who: flow.Human, agent: Bot, other: Bot, **body: Any) -> dict[str, Any]:
    got = opening(who, agent, other, **body)
    assert got.status_code == 201, got.text
    view: dict[str, Any] = got.json()
    return view


def shown(who: Any, chat_id: str) -> dict[str, Any]:
    got = who.get(f"/me/agent-chats/{chat_id}")
    assert got.status_code == 200, got.text
    view: dict[str, Any] = got.json()
    return view


def items(who: Any, query: str = "") -> list[dict[str, Any]]:
    got = who.get(f"/me/agent-chats{query}")
    assert got.status_code == 200, got.text
    found: list[dict[str, Any]] = got.json()["items"]
    return found


def error(response: Any, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    found: dict[str, Any] = response.json()["error"]
    return found


def count(engine: Engine, table: Any, *where: Any) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(table).where(*where)).scalar_one())


def stored(engine: Engine, chat_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.agent_chat).where(t.agent_chat.c.id == chat_id)).one()


# Opening ---------------------------------------------------------------------------------------


def test_an_opening_admits_the_openers_agent_and_asks_the_other_owner(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine, settings: Settings
) -> None:
    view = opened(anna, mine, theirs)
    assert set(view) == VIEW
    assert view["id"].startswith("ach-") and view["kind"] == "agents"
    assert view["created_by"] == anna.id and view["access"] == "observer"
    assert view["foreign"] is True and view["closed_at"] is None and view["closed_reason"] is None
    first, second = view["participants"]  # the opener's agent first
    assert set(first) == PARTICIPANT and set(second) == PARTICIPANT
    assert (first["member_id"], first["owner_id"], first["name"]) == (mine.id, anna.id, mine.name)
    assert (second["member_id"], second["owner_id"], second["name"]) == (
        theirs.id,
        ben.id,
        theirs.name,
    )
    assert first["waiting"] is False and first["joined_at"] is not None
    assert second["waiting"] is True and second["joined_at"] is None
    # The opening is the opener's yes: an entry for the pair, `manual` for a foreign pair; the
    # other side has none yet. `outgoing` is read on one's own side only.
    assert (first["incoming"], second["incoming"]) == ("manual", "none")
    assert (first["outgoing"], second["outgoing"]) == ("direct", None)
    assert first["screening"] is None and second["screening"] is None
    assert view["observers"] == [
        {"member_id": anna.id, "kind": "human", "handle": "anna"},
        {"member_id": ben.id, "kind": "human", "handle": "ben"},
    ]
    [entry] = anna.get("/me/chat-access").json()["allow"]
    assert entry["agents"] == [mine.id] and entry["their_agents"] == [theirs.id]
    assert entry["owner_id"] == ben.id and entry["their_human"] is False
    assert entry["incoming"] == "manual" and entry["until"] is None
    [item] = anna.get("/me/chat-access/history").json()["items"]
    assert item["cause"] == "agent_chat" and item["by"] == anna.id
    assert item["conversation"] == {"id": view["id"], "project": None}
    # The other owner is asked, whether the agent firewall is switched on or off.
    assert chat_gate.ON is settings.agent_firewall
    request = the_request(migrated, ben.id)
    # Filed with the switch off it says so: it is about the agent chats alone (`OFF`).
    filed = {} if settings.agent_firewall else {"off": "filed"}
    assert request.proposal == {"kind": "chat_access", "side": anna.id, "held": [], **filed}
    assert view["id"] in request.summary and requests(migrated, anna.id) == []
    theirs_view = shown(ben, view["id"])
    assert theirs_view["access"] == "observer"
    assert [p["outgoing"] for p in theirs_view["participants"]] == [None, "direct"]


def test_a_waiting_agent_learns_nothing_of_the_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot
) -> None:
    view = opened(anna, mine, theirs)
    missing = theirs.get("/me/agent-chats/ach-nosuchchat00")
    waiting = theirs.get(f"/me/agent-chats/{view['id']}")
    assert waiting.status_code == missing.status_code == 404
    assert waiting.json()["error"]["code"] == missing.json()["error"]["code"] == "not_found"
    assert waiting.json()["error"]["message"] == missing.json()["error"]["message"]
    assert items(theirs) == []
    # The opener's agent is admitted and reads it as a participant.
    assert shown(mine, view["id"])["access"] == "participant"
    [item] = items(mine)
    assert item["id"] == view["id"] and item["unread"] == 0
    assert "observers" not in item and "held" not in item and "review" not in item
    # Once its owner has said yes the other agent reads it too.
    assert allow(ben, agents=[theirs.id], owner_id=anna.id).status_code == 201
    assert shown(theirs, view["id"])["access"] == "participant"
    assert [i["id"] for i in items(theirs)] == [view["id"]]


def test_only_an_owner_opens_and_closes(
    anna: flow.Human, mine: Bot, theirs: Bot, make_client: ClientFactory, migrated: Engine
) -> None:
    refused = mine.send("POST", "/me/agent-chats", {"agent": mine.id, "with": theirs.name})
    assert error(refused, 403)["details"]["reason"] == "humans_only"
    assert count(migrated, t.agent_chat) == 0
    view = opened(anna, mine, theirs)
    for chat_id in (view["id"], "ach-nosuchchat00"):  # whatever it names
        closing = mine.send("DELETE", f"/me/agent-chats/{chat_id}")
        assert error(closing, 403)["details"]["reason"] == "humans_only"
    assert stored(migrated, view["id"]).is_open is True
    stranger = flow.human(make_client, migrated, "carl")
    assert error(stranger.delete(f"/me/agent-chats/{view['id']}"), 404)["code"] == "not_found"
    assert error(stranger.get(f"/me/agent-chats/{view['id']}"), 404)["code"] == "not_found"
    assert items(stranger) == []
    assert stored(migrated, view["id"]).is_open is True


def test_no_route_takes_a_call_for_another_agent(
    anna: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """`Maity-For` (§2.3) is refused on each route before the caller's kind or the chat is
    looked at: an agent that may not open or close gets this answer, not `humans_only`."""
    view = opened(anna, mine, theirs)
    calls = [
        ("POST", "/me/agent-chats", {"agent": mine.id, "with": theirs.name}),
        ("GET", "/me/agent-chats", None),
        ("GET", f"/me/agent-chats/{view['id']}", None),
        ("DELETE", f"/me/agent-chats/{view['id']}", None),
        ("DELETE", "/me/agent-chats/ach-nosuchchat00", None),
    ]
    for method, path, body in calls:
        got = mine.client.request(
            method,
            f"/api/v1{path}",
            json=body,
            headers={**mine.headers, "Maity-For": theirs.id, "Idempotency-Key": f"for-{method}"},
        )
        assert error(got, 400)["details"]["fields"] == {"Maity-For": "route"}, (method, path)
    assert stored(migrated, view["id"]).is_open is True


def test_a_team_pair_opens_direct_and_a_foreign_pair_never_does(
    anna: flow.Human, mine: Bot, theirs: Bot, mate: Bot
) -> None:
    team = opened(anna, mine, mate)
    assert team["foreign"] is False and team["participants"][0]["incoming"] == "direct"
    refused = error(opening(anna, mine, theirs, incoming="direct"), 400)
    assert refused["details"]["fields"] == {"incoming": "needs_decision_model"}
    screened = error(opening(anna, mine, theirs, incoming="screened"), 400)
    assert screened["details"]["fields"] == {"incoming": "needs_decision_model"}
    assert [i["id"] for i in items(anna)] == [team["id"]]  # neither refusal opened a chat
    timed = opened(anna, mine, theirs, incoming="manual", duration="day")
    assert timed["participants"][0]["incoming"] == "manual"
    entries = anna.get("/me/chat-access").json()["allow"]
    assert sorted((e["incoming"], e["duration"]) for e in entries) == [
        ("direct", None),
        ("manual", "day"),
    ]


def test_the_shape_of_the_body(anna: flow.Human, mine: Bot, theirs: Bot, migrated: Engine) -> None:
    def refused(body: dict[str, Any]) -> dict[str, str]:
        found: dict[str, str] = error(anna.post("/me/agent-chats", body), 400)["details"]["fields"]
        return found

    good = {"agent": mine.id, "with": theirs.name}
    for name in ("ben", "ben/", "/x", "Ben/x", "ben/x/y", "@ben/x", "ben/x\n", 7, None):
        assert refused({**good, "with": name}) == {"with": "format"}
    for agent in ("", 7, None, [mine.id], "agt-" + "x" * 60):  # no id, or longer than one
        assert refused({**good, "agent": agent}) == {"agent": "format"}
    assert refused({"agent": mine.id}) == {"with": "missing"}
    assert refused({"with": theirs.name}) == {"agent": "missing"}
    assert refused({**good, "incoming": "open"}) == {"incoming": "format"}
    assert refused({**good, "duration": "month"}) == {"duration": "format"}
    assert refused({**good, "chat_mode": "direct"}) == {"chat_mode": "extra_forbidden"}
    assert count(migrated, t.agent_chat) == 0 and count(migrated, t.chat_access) == 0


def bound(engine: Engine, call: Any) -> tuple[Any, list[Any]]:
    """What `call` answers, and every value its statements bind."""
    values: list[Any] = []

    def heard(_conn: Any, _cursor: Any, _statement: str, parameters: Any, *_: Any) -> None:
        rows = parameters if isinstance(parameters, list) else [parameters]
        for row in rows:
            values.extend(row.values() if isinstance(row, dict) else row or ())

    with listening(engine, heard):
        answer = call()
    return answer, values


# A NUL and a lone surrogate, as a JSON body carries them. No database stores either as text
# (PostgreSQL refuses a NUL, no driver encodes a lone surrogate), so a value with one must be
# refused before a statement binds it; SQLite alone would take the NUL and find nothing.
UNBINDABLE = {"nul": "\\u0000", "lone-surrogate": "\\ud800"}


@pytest.mark.parametrize("bad", UNBINDABLE.values(), ids=list(UNBINDABLE))
@pytest.mark.parametrize("field", ["agent", "with", "incoming", "duration", "a key"])
def test_a_text_no_database_takes_is_refused_in_each_field_of_the_body(
    anna: flow.Human, mine: Bot, theirs: Bot, migrated: Engine, field: str, bad: str
) -> None:
    body = {"agent": mine.id, "with": theirs.name, "incoming": "manual", "duration": "day"}
    if field == "a key":
        text = json.dumps({**body, "more?": 1}).replace("?", bad)
    else:
        text = json.dumps({**body, field: body[field] + "?"}).replace("?", bad)
    assert bad in text
    refused, values = bound(migrated, lambda: anna.raw("POST", "/me/agent-chats", text.encode()))
    fields = error(refused, 400)["details"]["fields"]
    if field == "a key":
        assert list(fields.values()) == ["extra_forbidden"]
    else:
        assert fields == {field: "format"}
    decoded = json.loads(f'"{bad}"')
    assert not [v for v in values if isinstance(v, str) and decoded in v]
    assert count(migrated, t.agent_chat) == 0 and count(migrated, t.chat_access) == 0


def test_a_chat_id_with_a_nul_names_no_chat_and_reaches_no_statement(
    anna: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """`%00` in the path is a NUL in the id. It is answered as any id that names no chat, by
    each route that takes one and for each kind of caller, and no statement binds it."""
    view = opened(anna, mine, theirs)
    path = f"/me/agent-chats/{view['id']}%00"
    calls = [
        lambda: anna.get(path),
        lambda: mine.get(path),
        lambda: anna.delete(path),
    ]
    for call in calls:
        answer, values = bound(migrated, call)
        assert error(answer, 404)["code"] == "not_found"
        assert not [v for v in values if isinstance(v, str) and "\x00" in v]
    assert stored(migrated, view["id"]).is_open is True


def test_a_body_the_parser_gives_up_on_for_its_depth_is_invalid(
    anna: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The parser's RecursionError is answered as a body that is no JSON. Whether a given
    depth raises it is the interpreter's matter (Python 3.12 and 3.13 do at 20,000 arrays,
    3.14 parses them), so the parser is made to raise here and the branch holds on each."""

    def too_deep(raw: bytes) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(agent_chat_routes, "json", SimpleNamespace(loads=too_deep))
    refused = anna.raw("POST", "/me/agent-chats", b"{}")
    assert error(refused, 400)["details"]["fields"] == {"body": "json_invalid"}
    assert count(migrated, t.agent_chat) == 0 and count(migrated, t.chat_access) == 0


def test_a_deeply_nested_body_is_refused_and_writes_nothing(
    anna: flow.Human, migrated: Engine
) -> None:
    """The real body, with the interpreter's own parser: refused with 400 either as no JSON
    (the parser gave up) or as no object (it parsed the arrays), never a 500, nothing stored."""
    deep = b"[" * 20_000 + b"]" * 20_000  # under the body's 64 KiB
    refused = anna.raw("POST", "/me/agent-chats", deep)
    assert error(refused, 400)["details"]["fields"] in (
        {"body": "json_invalid"},
        {"body": "format"},
    )
    assert count(migrated, t.agent_chat) == 0 and count(migrated, t.chat_access) == 0


def test_the_callers_own_side_is_checked_before_the_other_agent_is_looked_up(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nobody = "nobody/nothing"

    def fields(response: Any) -> dict[str, str]:
        found: dict[str, str] = error(response, 400)["details"]["fields"]
        return found

    # Not the caller's profile, or no profile: `not_found`.
    for agent in (theirs.id, "agt-nosuchagent0"):
        got = anna.post("/me/agent-chats", {"agent": agent, "with": theirs.name})
        assert error(got, 404)["code"] == "not_found"
    idle = profile(migrated, anna.id, "idle")
    got = anna.post("/me/agent-chats", {"agent": idle, "with": nobody})
    assert fields(got) == {"agent": "no_membership"}
    with migrated.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == idle)
            .values(deleted_at=clock.now(), live=None)
        )
    got = anna.post("/me/agent-chats", {"agent": idle, "with": nobody})
    assert fields(got) == {"agent": "deleted"}
    # Two agents of one owner, whether the second exists or not.
    for name in (f"anna/{mine.id}", "anna/nothing"):
        assert fields(opening(anna, mine, name)) == {"with": "same_owner"}
    assert fields(opening(anna, mine, nobody, incoming="screened")) == {
        "incoming": "needs_decision_model"
    }


def test_at_the_limit_the_pairs_open_chat_is_answered_and_a_new_pair_is_refused(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
    api: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Step 8 stands behind steps 5 to 7 (the lead's ruling of 2026-12-29)."""
    second = Bot(make_client, migrated, ben, api)
    blocked = Bot(make_client, migrated, ben, api)
    carl = flow.human(make_client, migrated, "carl")
    unwanted = Bot(make_client, migrated, carl, factory.project(migrated, "ops", owner_id=carl.id))
    assert deny(ben, agents=[blocked.id], owner_id=anna.id).status_code == 201
    assert deny(anna, agents=[mine.id], owner_id=carl.id).status_code == 201
    monkeypatch.setattr(agent_chats, "OPEN_PER_OWNER", 1)
    chat = opened(anna, mine, theirs)
    # The pair's open chat, as below the limit: `200` with it, or the refusal of a mode sent.
    again = opening(anna, mine, theirs)
    assert again.status_code == 200 and again.json()["id"] == chat["id"]
    sent = error(opening(anna, mine, theirs, incoming="manual"), 400)["details"]
    assert sent == {"fields": {"incoming": "chat_exists"}, "conversation_id": chat["id"]}
    # A new pair: the limit, and nothing is written.
    full = error(opening(anna, mine, second), 409)
    assert full["code"] == "conversation_quota"
    assert full["details"] == {"max": 1, "scope": "owner"}
    assert count(migrated, t.agent_chat) == 1
    # Steps 5 and 6 answer a caller at the limit as they answer any other.
    for name in ("nobody/nothing", blocked.name):
        assert error(opening(anna, mine, name), 404)["code"] == "not_found"
    assert error(opening(anna, mine, unwanted), 403)["details"] == {"reason": "chat_denied"}
    # A chat the other owner opened counts for that owner, not for this one.
    monkeypatch.setattr(agent_chats, "OPEN_PER_OWNER", 2)
    extra = Bot(make_client, migrated, anna, mine.project)
    opened(ben, second, extra)
    opened(anna, mine, second)
    assert error(opening(anna, extra, theirs), 409)["code"] == "conversation_quota"


def test_every_name_that_does_not_resolve_and_a_deny_answer_alike(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    def answer_of(name: str) -> tuple[int, str, str, Any]:
        got = opening(anna, mine, name)
        body = got.json()["error"]
        return got.status_code, body["code"], body["message"], body.get("details")

    unknown = answer_of("nobody/nothing")
    assert unknown[:2] == (404, "not_found")
    idle = profile(migrated, ben.id, "idle")  # a profile without a membership
    gone = profile(migrated, ben.id, "gone")
    with migrated.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == gone)
            .values(deleted_at=clock.now(), live=None)
        )
    assert answer_of("ben/nothing") == unknown
    assert answer_of("ben/idle") == unknown
    assert answer_of("ben/gone") == unknown
    assert answer_of(f"ben/{idle}") == unknown  # an id is no handle
    # The other owner's account: suspended, not yet active, address unconfirmed.
    states: list[Any] = [
        update(t.human).where(t.human.c.id == ben.id).values(suspended_at=clock.now()),
        update(t.human).where(t.human.c.id == ben.id).values(account_status="pending"),
        insert(t.unconfirmed_account).values(
            human_id=ben.id,
            created_at=clock.now(),
            deadline=clock.now() + timedelta(days=1),
            updated_at=clock.now(),
        ),
    ]
    back = [
        update(t.human).where(t.human.c.id == ben.id).values(suspended_at=None),
        update(t.human).where(t.human.c.id == ben.id).values(account_status="active"),
        t.unconfirmed_account.delete(),
    ]
    for change, undo in zip(states, back, strict=True):
        with migrated.begin() as conn:
            conn.execute(change)
        assert answer_of(theirs.name) == unknown, change
        with migrated.begin() as conn:
            conn.execute(undo)
    # A deny entry of the other owner that covers the pair: the same answer, nothing written.
    with migrated.begin() as conn:
        chat_gate_entry = {
            "id": "cha-deny",
            "human_id": ben.id,
            "kind": "deny",
            "agents_all": True,
            "owner_id": anna.id,
            "by": ben.id,
            "since": clock.now(),
        }
        conn.execute(insert(t.chat_access).values(chat_gate_entry))
    assert answer_of(theirs.name) == unknown
    assert count(migrated, t.agent_chat) == 0
    assert count(migrated, t.chat_access, t.chat_access.c.human_id == anna.id) == 0
    assert requests(migrated, ben.id, None) == []
    # The caller's own deny entry is told, but only after the other side's: with both, the
    # answer stays the one of a name that is not there.
    assert deny(anna, agents=[mine.id], owner_id=ben.id).status_code == 201
    assert answer_of(theirs.name) == unknown
    with migrated.begin() as conn:
        conn.execute(t.chat_access.delete().where(t.chat_access.c.id == "cha-deny"))
    own = error(opening(anna, mine, theirs), 403)
    assert own["code"] == "forbidden" and own["details"]["reason"] == "chat_denied"
    assert count(migrated, t.agent_chat) == 0


def test_a_pair_has_one_open_chat_whichever_owner_opens(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    entries = count(migrated, t.chat_access)
    again = opening(anna, mine, theirs)
    assert again.status_code == 200 and again.json()["id"] == view["id"]
    # The other owner names the pair the other way round: the same chat, and nothing written,
    # no entry of theirs and no admission either.
    turned = opening(ben, theirs, mine)
    assert turned.status_code == 200 and turned.json()["id"] == view["id"]
    assert turned.json()["participants"][1]["waiting"] is True
    assert turned.json()["participants"][0]["member_id"] == mine.id
    assert count(migrated, t.agent_chat) == 1 and count(migrated, t.chat_access) == entries
    for field, value in (("incoming", "manual"), ("duration", "day"), ("duration", None)):
        refused = error(opening(anna, mine, theirs, **{field: value}), 400)
        assert refused["details"] == {
            "fields": {field: "chat_exists"},
            "conversation_id": view["id"],
        }
    # The database keeps it: a second open row for the pair is refused, in either order.
    low, high = sorted([mine.id, theirs.id])
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError), migrated.begin() as conn:
        conn.execute(
            insert(t.agent_chat).values(
                id="ach-second",
                created_by=ben.id,
                created_at=clock.now(),
                low_agent_id=low,
                high_agent_id=high,
                is_open=True,
                next_seq=1,
            )
        )


def test_an_opening_that_loses_the_race_answers_with_the_chat_that_won(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two openings of one pair at once: the second finds no open chat when it looks, and
    its insert is refused by the database. It answers as an opening that found the chat."""
    view = opened(ben, theirs, mine)
    real, calls = agent_chats._open_of, []

    def blind_once(conn: Any, first: str, second: str) -> Any:
        calls.append(1)
        return None if len(calls) == 1 else real(conn, first, second)

    monkeypatch.setattr(agent_chats, "_open_of", blind_once)
    lost = opening(anna, mine, theirs)
    assert lost.status_code == 200 and lost.json()["id"] == view["id"]
    assert len(calls) == 2 and count(migrated, t.agent_chat) == 1
    assert count(migrated, t.chat_access, t.chat_access.c.human_id == anna.id) == 0
    calls.clear()
    sent = error(opening(anna, mine, theirs, incoming="manual"), 400)
    assert sent["details"] == {"fields": {"incoming": "chat_exists"}, "conversation_id": view["id"]}


def test_an_entry_that_covers_the_pair_already_is_the_yes(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    mine_entry = allow(anna, agents=[mine.id], owner_id=ben.id, incoming="manual").json()["id"]
    assert allow(ben, agents="all", owner_id=anna.id).status_code == 201
    for field, value in (("incoming", "manual"), ("duration", "week")):
        refused = error(opening(anna, mine, theirs, **{field: value}), 400)
        assert refused["details"] == {"fields": {field: "entry_exists"}, "entry_ids": [mine_entry]}
    assert count(migrated, t.agent_chat) == 0
    view = opened(anna, mine, theirs)
    # No entry written, and the other agent admitted at once, with no request.
    assert count(migrated, t.chat_access) == 2
    assert [p["waiting"] for p in view["participants"]] == [False, False]
    assert [p["incoming"] for p in view["participants"]] == ["manual", "manual"]
    assert requests(migrated, ben.id, None) == []
    assert shown(theirs, view["id"])["access"] == "participant"


def test_the_calls_are_counted_before_the_body_and_a_repeat_counts_none(
    anna: flow.Human, mine: Bot, theirs: Bot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_chats.OPENINGS, "limit", 3)
    key = {"X-CSRF-Token": anna.csrf, "Idempotency-Key": "agent-chat-opening-0001"}
    body = {"agent": mine.id, "with": theirs.name}
    first = anna.client.post("/api/v1/me/agent-chats", json=body, headers=key)
    assert first.status_code == 201
    for _ in range(5):  # the stored answer, counted never
        again = anna.client.post("/api/v1/me/agent-chats", json=body, headers=key)
        assert again.status_code == 201 and again.json()["id"] == first.json()["id"]
    # Whatever the outcome: a body that does not validate, a name that is not there.
    assert anna.post("/me/agent-chats", {"with": 7}).status_code == 400
    assert opening(anna, mine, "nobody/nothing").status_code == 404
    for body_ in ({"with": 7}, {"agent": mine.id, "with": "nobody/nothing"}, body):
        limited = anna.post("/me/agent-chats", body_)
        assert limited.status_code == 429 and limited.headers["retry-after"]


def test_a_repeat_of_an_opening_passes_the_chats_read_and_shows_the_chat_as_it_is_now(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§1.5: a repeat with the stored key is answered only to a caller who reads the chat now,
    as its GET decides, and with the chat as it is now, never with the view of the opening:
    closed since, it reads closed; gone, the repeat is `not_found` and opens nothing."""
    key = {"X-CSRF-Token": anna.csrf, "Idempotency-Key": "agent-chat-opening-0002"}
    body = {"agent": mine.id, "with": theirs.name}

    def send() -> Any:
        return anna.client.post("/api/v1/me/agent-chats", json=body, headers=key)

    first = send()
    assert first.status_code == 201 and first.json()["closed_at"] is None
    chat_id = first.json()["id"]
    may_see = idempotency.LOADERS["agent_chat"].may_see

    def human(human_id: str) -> Caller:
        return Caller(kind="human", via="cookie", human_id=human_id)

    def agent(agent_id: str) -> Caller:
        return Caller(kind="agent", via="bearer", agent_id=agent_id)

    with migrated.connect() as conn:
        assert may_see(conn, chat_id, human(anna.id)) and may_see(conn, chat_id, human(ben.id))
        assert may_see(conn, chat_id, agent(mine.id))
        assert not may_see(conn, chat_id, agent(theirs.id))  # it waits: it reads nothing
        assert not may_see(conn, chat_id, human(mine.id))  # an agent's id is no human's
        assert not may_see(conn, chat_id, human("hum-somebodyelse"))
        assert not may_see(conn, chat_id, agent("agt-somebodyelse"))
        assert not may_see(conn, chat_id, Caller(kind="runner", via="signed"))
        assert not may_see(conn, "ach-nosuchchat000", human(anna.id))
    assert ben.delete(f"/me/agent-chats/{chat_id}").status_code == 200
    again = send()
    assert again.status_code == 201 and again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == chat_id and again.json()["closed_at"] is not None
    assert again.json()["closed_reason"] == stored(migrated, chat_id).closed_reason
    with migrated.begin() as conn:  # the chat is gone, as after both accounts' deletion
        conn.execute(t.agent_chat_participant.delete())
        conn.execute(t.agent_chat.delete())
    assert error(send(), 404)["code"] == "not_found"
    assert count(migrated, t.agent_chat) == 0


# The other owner's answer ----------------------------------------------------------------------


def test_an_account_with_an_unconfirmed_address_writes_nothing_and_finds_no_chat(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§9.8, "Opening", step 1 and §2.11.4: every write is `forbidden` with
    `address_unconfirmed`, the agents' included, and is not a counted call; reads pass."""
    no_chat = "/me/agent-chats/ach-nosuchchat000"
    with migrated.begin() as conn:
        conn.execute(
            insert(t.unconfirmed_account).values(
                human_id=anna.id,
                created_at=clock.now(),
                deadline=clock.now() + timedelta(days=1),
                updated_at=clock.now(),
                provider="github",
                address="anna@example.org",
                address_normalized="anna@example.org",
            )
        )
    monkeypatch.setattr(agent_chats.OPENINGS, "limit", 1)
    for refused in (
        opening(anna, mine, theirs),
        opening(anna, mine, "nobody/nothing"),
        anna.delete(no_chat),
        mine.send("POST", "/me/agent-chats", {"agent": mine.id, "with": theirs.name}),
        mine.send("DELETE", no_chat),
    ):
        found = error(refused, 403)
        assert found["code"] == "forbidden"
        assert found["details"]["reason"] == "address_unconfirmed"
    assert count(migrated, t.agent_chat) == 0 and count(migrated, t.chat_access) == 0
    # The reads wait for nothing and find no chat; nor does another owner find its agent.
    assert items(anna) == [] and items(mine) == []
    assert anna.get(no_chat).status_code == 404 and mine.get(no_chat).status_code == 404
    assert error(opening(ben, theirs, mine), 404)["code"] == "not_found"
    # None of the refused calls was counted: the one call the limit allows is still there.
    with migrated.begin() as conn:
        conn.execute(t.unconfirmed_account.delete())
    assert opening(anna, mine, theirs).status_code == 201
    assert error(opening(anna, mine, theirs), 429)["code"] == "rate_limited"


def test_no_message_exists_or_is_posted_whatever_the_owners_answer(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """Until the messages are built (§9.8, "Not built yet"): an allow answer on a foreign pair
    admits the agent and delivers nothing, since no route takes a message
    (`test_contract_routes.NOT_ROUTED` lists the five) and nothing writes one."""
    view = opened(anna, mine, theirs)
    assert answer(ben, the_request(migrated, ben.id).id, reply_id="allow_day").status_code == 200
    path = f"/me/agent-chats/{view['id']}/messages"
    for agent in (mine, theirs):
        assert agent.send("POST", path, {"body": "hello"}).status_code in (404, 405)
        assert agent.get(path).status_code in (404, 405)
    assert count(migrated, t.agent_chat_message) == 0 and count(migrated, t.agent_chat_read) == 0
    assert stored(migrated, view["id"]).last_message_at is None


def test_the_other_owner_allows_and_the_agent_is_admitted(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    request = the_request(migrated, ben.id)
    shown_request = ben.get(f"/requests/{request.id}").json()
    assert shown_request["chat_access_request"]["agents"] == [
        {"id": theirs.id, "handle": theirs.id, "waiting": True, "held": False}
    ]
    assert answer(ben, request.id, reply_id="allow_day").status_code == 200
    after = shown(ben, view["id"])
    assert [p["waiting"] for p in after["participants"]] == [False, False]
    assert after["participants"][1]["joined_at"] is not None
    assert after["participants"][1]["incoming"] == "manual"  # a foreign pair is never direct
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert entry["agents"] == [theirs.id] and entry["their_agents"] == [mine.id]
    assert requests(migrated, ben.id) == []
    assert shown(theirs, view["id"])["access"] == "participant"
    # The entry ends: the agent stays admitted, the chat stays open.
    assert ben.delete(f"/me/chat-access/allow/{entry['id']}").status_code == 204
    kept = shown(ben, view["id"])
    assert kept["closed_at"] is None and kept["participants"][1]["waiting"] is False
    assert kept["participants"][1]["incoming"] == "none"


def test_an_allow_entry_written_in_the_lists_admits_and_withdraws_the_request(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    request = the_request(migrated, ben.id)
    assert allow(ben, agents=[theirs.id], owner_id=anna.id).status_code == 201
    assert shown(ben, view["id"])["participants"][1]["waiting"] is False
    [closed] = requests(migrated, ben.id, "withdrawn")
    assert closed.id == request.id


def gate(engine: Engine, owner: flow.Human, agent: Bot, other: Bot, project: str | None) -> Any:
    """What the gate says of `owner`'s `agent` meeting `other` in a chat or a work message of
    `project`, or with None in an agent chat: the sides it waits for (`chat_gate.judge`, the
    one judgement of the group chats and of the free work messages)."""
    with engine.connect() as conn:
        owner_of_other = conn.execute(
            select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == other.id)
        ).scalar_one()
    party = chat_gate.Party(other.id, "agent", owner_of_other)
    return judged(engine, owner.id, agent.id, party, project).waiting_for


def written(who: flow.Human) -> list[dict[str, Any]]:
    """The entries the history says were created, newest first."""
    return [i["entry"] for i in history(who) if i.get("change") == "created"]


@pytest.mark.parametrize(
    ("reply", "duration"), [("allow_always", None), ("allow_day", "day"), ("allow_hour", "hour")]
)
@pytest.mark.parametrize("reach", [None, {"their_agents": "all", "their_human": True}])
def test_an_allow_reply_about_a_foreign_pairs_agent_chat_alone_writes_manual(
    reply: str,
    duration: str | None,
    reach: dict[str, Any] | None,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    api: str,
    web: str,
    migrated: Engine,
) -> None:
    """§9.8, "The answer": the yes to an agent chat with an agent outside the team is a yes to
    that chat. Its entry admits there and counts as no entry in a project (§9.6, "In a project
    nothing changes"), with a time or without one, whatever reach the answer names."""
    view = opened(anna, mine, theirs)
    body = {} if reach is None else {"chat_access": reach}
    assert answer(ben, the_request(migrated, ben.id).id, reply_id=reply, **body).status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["incoming"], entry["duration"]) == ("manual", duration)
    assert entry["incoming_effective"] == {"team": "manual", "foreign": "manual"}
    assert entry["agents"] == [theirs.id]
    [made] = written(ben)
    assert made["id"] == entry["id"] and made["incoming"] == "manual"
    # Admitted in the agent chat, as before.
    after = shown(theirs, view["id"])
    assert after["access"] == "participant"
    assert [p["waiting"] for p in after["participants"]] == [False, False]
    assert gate(migrated, ben, theirs, mine, None) == []
    # And in no project: not in a group chat, not for a work message, of either one's project.
    for project in (api, web):
        assert gate(migrated, ben, theirs, mine, project) == [anna.id]


def test_an_allow_reply_about_a_team_pairs_agent_chat_writes_direct(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, web: str, migrated: Engine
) -> None:
    view = opened(anna, mine, mate)
    assert view["foreign"] is False
    assert answer(ben, the_request(migrated, ben.id).id, reply_id="allow_day").status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["incoming"], entry["duration"]) == ("direct", "day")
    assert written(ben)[0]["incoming"] == "direct"
    assert shown(mate, view["id"])["participants"][1]["incoming"] == "direct"
    assert gate(migrated, ben, mate, mine, None) == []
    assert gate(migrated, ben, mate, mine, web) == []  # as an entry admits in a project


def test_an_allow_reply_about_a_team_and_a_foreign_agent_chat_writes_one_manual_entry(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    web: str,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """A reply writes one entry per ticked agent (§9.6), so an agent asked about for two agent
    chats, one with a team agent and one with a foreign one, gets one entry for both, and the
    strictest mode: it admits in both chats and nobody in a project."""
    far = Bot(make_client, migrated, anna, str(flow.project(anna, "far")["id"]))
    team, foreign = opened(anna, mine, mate), opened(anna, far, mate)
    assert (team["foreign"], foreign["foreign"]) == (False, True)
    assert answer(ben, the_request(migrated, ben.id).id, reply_id="allow_always").status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert entry["incoming"] == "manual"
    assert sorted(entry["their_agents"]) == sorted([mine.id, far.id])
    for chat in (team, foreign):
        seen = shown(mate, chat["id"])["participants"][1]
        assert (seen["waiting"], seen["incoming"]) == (False, "manual")
    assert gate(migrated, ben, mate, mine, web) == [anna.id]


@pytest.mark.parametrize("held", [True, False], ids=["a-message-held", "none-held"])
def test_an_allow_reply_is_direct_for_an_agent_with_a_held_work_message_beside_its_agent_chat(
    held: bool,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    web: str,
    settings: Settings,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§9.6, "The request": an allow reply to a request in which "a work message is held, is
    taken as it is today". An agent of a foreign pair with a work message held for it on the
    request, beside its agent chat, gets `direct`; the same agent with none held, `manual`.
    A work message is held only with the switch on."""
    if not settings.agent_firewall:
        pytest.skip("with the switch off no work message is held")
    outside = Bot(make_client, migrated, ben, web, trust="outside")  # foreign with `mine`
    if held:
        sent = mine.send(  # a member's text: an owner's own is a lead's and is not gated
            "POST",
            "/projects/anna/web/events",
            {"kind": "message", "type": "notice", "to": outside.id, "body": "hi"},
        )
        assert sent.status_code == 201, sent.text
        assert sent.json()["payload"]["held"] == [outside.id]
    view = opened(anna, mine, outside)
    assert view["foreign"] is True
    request = the_request(migrated, ben.id)
    assert [h["agents"] for h in request.proposal["held"]] == ([[outside.id]] if held else [])
    assert answer(ben, request.id, reply_id="allow_always").status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert entry["agents"] == [outside.id]
    assert entry["incoming"] == ("direct" if held else "manual")
    assert gate(migrated, ben, outside, mine, web) == ([] if held else [anna.id])
    seen = shown(outside, view["id"])["participants"][1]
    assert (seen["waiting"], seen["incoming"]) == (False, "manual")  # never direct for the pair


def test_an_allow_reply_is_manual_only_for_the_agent_asked_about_for_agent_chats_alone(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    web: str,
    settings: Settings,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§9.6, "The request": "An allow reply to a request in which an agent waits in a project's
    chat, or a work message is held, is taken as it is today and admits there as today, an
    outsider's agent included". So the entry for an agent that also waits in a project's chat
    stays `direct`, and the one for an agent of the same request that is asked about for an
    agent chat alone is `manual`. An agent waits in a project's chat only with the switch on."""
    if not settings.agent_firewall:
        pytest.skip("with the switch off no agent waits in a project's chat")
    outside = Bot(make_client, migrated, ben, web, trust="outside")  # foreign with `mine`
    made = anna.post(
        "/projects/anna/web/conversations",
        {"title": "Release", "participants": [mine.id, outside.id]},
    )
    assert made.status_code == 201, made.text
    assert gate(migrated, ben, outside, mine, web) == [anna.id]
    both = opened(anna, mine, outside)
    alone = opened(anna, mine, theirs)
    assert both["foreign"] is True and alone["foreign"] is True
    assert answer(ben, the_request(migrated, ben.id).id, reply_id="allow_always").status_code == 200
    modes = {e["agents"][0]: e["incoming"] for e in ben.get("/me/chat-access").json()["allow"]}
    assert modes == {outside.id: "direct", theirs.id: "manual"}
    assert gate(migrated, ben, outside, mine, web) == []  # admitted there, as today
    assert gate(migrated, ben, theirs, mine, web) == [anna.id]
    for chat, agent in ((both, outside), (alone, theirs)):
        seen = shown(agent, chat["id"])
        assert seen["participants"][1]["waiting"] is False
        assert seen["participants"][1]["incoming"] == "manual"  # never direct for a foreign pair


@pytest.mark.parametrize("reply", ["no", "block"])
def test_a_no_closes_the_chat_and_a_new_opening_asks_again(
    reply: str, anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    request = the_request(migrated, ben.id)
    assert answer(ben, request.id, reply_id=reply).status_code == 200
    after = shown(anna, view["id"])
    assert after["closed_reason"] == "declined" and after["closed_at"] is not None
    assert stored(migrated, view["id"]).closed_by == ben.id
    assert requests(migrated, ben.id) == []
    assert theirs.get(f"/me/agent-chats/{view['id']}").status_code == 404
    again = opening(anna, mine, theirs)
    if reply == "block":  # the deny entry covers the pair: a name that is not there
        assert again.status_code == 404
        assert len(ben.get("/me/chat-access").json()["deny"]) == 1
        return
    # A closed chat is never opened again: a new opening is a new chat, and asks again.
    assert again.status_code == 201 and again.json()["id"] != view["id"]
    assert shown(anna, view["id"])["closed_reason"] == "declined"
    assert the_request(migrated, ben.id).id != request.id
    assert count(migrated, t.chat_access, t.chat_access.c.human_id == anna.id) == 1


@pytest.mark.parametrize("who", ["opener", "other"])
def test_a_deny_entry_that_comes_to_cover_the_pair_closes_the_chat(
    who: str,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    view = opened(anna, mine, theirs)
    other = opened(anna, mine, Bot(make_client, migrated, ben, theirs.project))
    owner, agent, side = (anna, mine, ben) if who == "opener" else (ben, theirs, anna)
    assert deny(owner, agents=[agent.id], owner_id=side.id).status_code == 201
    for chat in (view, other) if who == "opener" else (view,):
        closed = shown(side, chat["id"])
        assert closed["closed_reason"] == "declined", who
    if who == "other":  # the deny names one of Ben's two agents: the other's chat stays
        assert shown(anna, other["id"])["closed_at"] is None
        assert len(requests(migrated, ben.id)) == 1
    else:
        assert requests(migrated, ben.id) == []  # nothing waits any more


# Closing ---------------------------------------------------------------------------------------


def test_either_owner_closes_and_a_closed_chat_stays_as_it_is(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    assert len(requests(migrated, ben.id)) == 1
    closed = ben.delete(f"/me/agent-chats/{view['id']}")
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert set(body) == VIEW and body["closed_reason"] == "closed_by_owner"
    assert body["closed_at"] is not None and body["access"] == "observer"
    row = stored(migrated, view["id"])
    assert row.is_open is None and row.closed_by == ben.id
    # The request no longer counts a closed chat: nothing else waits, so it is withdrawn.
    assert requests(migrated, ben.id) == [] and len(requests(migrated, ben.id, "withdrawn")) == 1
    for owner in (anna, ben):  # a second closing answers with the chat as it is
        again = owner.delete(f"/me/agent-chats/{view['id']}")
        assert again.status_code == 200 and again.json()["closed_at"] == body["closed_at"]
        assert again.json()["closed_reason"] == "closed_by_owner"
    assert tuple(stored(migrated, view["id"])) == tuple(row)
    # Nothing that closes a chat writes over the reason of one that has closed.
    assert deny(ben, agents=[theirs.id], owner_id=anna.id).status_code == 201
    assert stored(migrated, view["id"]).closed_reason == "closed_by_owner"
    # Both owners keep reading it, closed, in their lists; the agent admitted keeps its view.
    for owner in (anna, ben):
        [item] = items(owner)
        assert item["closed_reason"] == "closed_by_owner" and item["held"] == item["review"] == 0
    assert shown(mine, view["id"])["closed_at"] == body["closed_at"]


def test_a_closing_closes_only_an_open_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    with migrated.begin() as conn:
        assert agent_chats._close(conn, view["id"], "declined", ben.id) is True
        first = conn.execute(select(t.agent_chat).where(t.agent_chat.c.id == view["id"])).one()
        assert agent_chats._close(conn, view["id"], "closed_by_owner", anna.id) is False
        second = conn.execute(select(t.agent_chat).where(t.agent_chat.c.id == view["id"])).one()
    assert tuple(first) == tuple(second) and first.closed_reason == "declined"


def test_the_last_membership_ending_closes_the_chat_and_another_one_keeps_it(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    api: str,
    migrated: Engine,
) -> None:
    view = opened(anna, mine, mate)
    factory.membership(migrated, api, "member", agent_id=mate.id)  # a second membership
    removed = anna.delete(f"/projects/anna/web/members/{mate.id}")
    assert removed.status_code in (200, 204), removed.text
    assert shown(anna, view["id"])["closed_at"] is None  # one membership is left
    assert shown(anna, view["id"])["foreign"] is True  # judged now: no project in common
    removed = anna.delete(f"/projects/anna/web/members/{mine.id}")
    assert removed.status_code in (200, 204), removed.text
    closed = shown(ben, view["id"])
    assert closed["closed_reason"] == "membership_removed"
    assert stored(migrated, view["id"]).closed_by is None
    assert requests(migrated, ben.id) == []


def active(engine: Engine, agent: Bot) -> int:
    """The agent's active memberships."""
    m = t.membership.c
    return count(engine, t.membership, m.agent_id == agent.id, m.active.is_(True))


def closed_by_the_membership(engine: Engine, reader: Any, chat_id: str, agent: Bot) -> None:
    assert active(engine, agent) == 0
    assert shown(reader, chat_id)["closed_reason"] == "membership_removed"
    assert stored(engine, chat_id).closed_by is None


def test_the_agents_owner_outside_the_project_removes_it_and_the_chat_closes(
    anna: flow.Human, ben: flow.Human, mine: Bot, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.2, "An outsider removes their own agent": the same end of a membership."""
    guest = Bot(make_client, migrated, ben, mine.project, trust="outside")
    view = opened(anna, mine, guest)
    removed = ben.delete(f"/projects/anna/web/members/{guest.id}")
    assert removed.status_code == 200, removed.text
    closed_by_the_membership(migrated, anna, view["id"], guest)


def test_an_admin_agents_removal_closes_the_chat_on_the_owners_go_and_not_before(
    anna: flow.Human, mine: Bot, theirs: Bot, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3: an admin agent's removal waits for the owner's go, and is the removal then."""
    view = opened(anna, mine, theirs)
    admin = Bot(make_client, migrated, anna, mine.project, "admin")
    waiting = admin.send("DELETE", f"/projects/anna/web/members/{mine.id}")
    assert waiting.status_code == 202, waiting.text
    assert shown(anna, view["id"])["closed_at"] is None and active(migrated, mine) == 1
    go = anna.post(f"/projects/anna/web/requests/{waiting.json()['id']}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    closed_by_the_membership(migrated, anna, view["id"], mine)


def test_removing_an_outsider_with_their_agents_closes_the_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.1, "The outsiders of a project": every agent of the person goes as a removal."""
    guest = Bot(make_client, migrated, ben, mine.project, trust="outside")
    view = opened(anna, mine, guest)
    done = anna.delete("/projects/anna/web/outsiders/ben")
    assert done.status_code == 204, done.text
    closed_by_the_membership(migrated, anna, view["id"], guest)


def test_what_ends_no_membership_leaves_the_chat_open(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    """A change of role, an isolation (§9.8, "Closing": the chat stays while every active
    membership is isolated) and the project's archiving end no membership."""
    view = opened(anna, mine, mate)

    def unchanged() -> None:
        assert active(migrated, mine) == 1 and active(migrated, mate) == 1
        assert stored(migrated, view["id"]).is_open is True

    changed = anna.patch(f"/projects/anna/web/members/{mine.id}", {"role": "reviewer"})
    assert changed.status_code == 200, changed.text
    unchanged()
    isolated = anna.post(f"/projects/anna/web/members/{mate.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    unchanged()
    archived = anna.patch("/projects/anna/web", {"state": "archived", "reason": "done"})
    assert archived.status_code == 200, archived.text
    unchanged()
    assert shown(ben, view["id"])["closed_at"] is None


def test_a_human_leaving_keeps_their_agents_membership_and_its_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, web: str, migrated: Engine
) -> None:
    """§6.2: the human's membership ends, the agent's does not (it stays, or is isolated)."""
    factory.membership(migrated, web, "member", human_id=ben.id)
    view = opened(anna, mine, mate)
    left = ben.delete(f"/projects/anna/web/members/{ben.id}")
    assert left.status_code == 200, left.text
    m = t.membership.c
    assert count(migrated, t.membership, m.human_id == ben.id, m.active.is_(True)) == 0
    assert active(migrated, mate) == 1
    assert stored(migrated, view["id"]).is_open is True


def test_a_deleted_profile_closes_its_chats_and_is_shown_as_deleted(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    deleted = ben.delete(f"/agents/{theirs.id}?cascade=true")
    assert deleted.status_code == 200, deleted.text
    closed = shown(anna, view["id"])
    assert closed["closed_reason"] == "membership_removed"
    gone = closed["participants"][1]
    assert gone["member_id"] == theirs.id and gone["owner_id"] == ben.id
    assert gone["handle"] is None and gone["name"] is None and gone["deleted"] is True
    assert "deleted" not in closed["participants"][0]
    assert requests(migrated, ben.id) == []


def test_a_deleted_account_closes_its_chats_with_that_reason_and_the_second_removes_them(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, mate: Bot, migrated: Engine
) -> None:
    view, team = opened(anna, mine, theirs), opened(ben, mate, mine)
    hub = anna.client.app.state.settings  # type: ignore[attr-defined]
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, hub, ben.id)
    for chat in (view, team):
        closed = shown(anna, chat["id"])
        # With that reason alone, although the account's profiles were deleted with it.
        assert closed["closed_reason"] == "account_deleted", chat["id"]
        theirs_part = next(p for p in closed["participants"] if p["owner_id"] == ben.id)
        assert theirs_part["handle"] is None and theirs_part["deleted"] is True
        deleted = next(o for o in closed["observers"] if o["member_id"] == ben.id)
        assert deleted == {"member_id": ben.id, "kind": "human", "handle": None, "deleted": True}
    # The other agent keeps reading the chat it was admitted to, and still finds nothing of the
    # one it only waited in; the request that asked for it counts a closed chat no more.
    assert shown(mine, view["id"])["closed_reason"] == "account_deleted"
    assert mine.get(f"/me/agent-chats/{team['id']}").status_code == 404
    assert requests(migrated, anna.id) == []
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, hub, anna.id)
    for table in (t.agent_chat, t.agent_chat_participant, t.agent_chat_message, t.agent_chat_read):
        assert count(migrated, table) == 0, table.name


# The list --------------------------------------------------------------------------------------


def test_the_list_is_by_newest_activity_and_pages(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    mate: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    third = Bot(make_client, migrated, ben, theirs.project)
    chats = [opened(anna, mine, other)["id"] for other in (theirs, mate, third)]
    now = clock.now()
    with migrated.begin() as conn:  # the first opened has the newest message
        for chat_id, minutes in zip(chats, (0, 3, 2), strict=True):
            conn.execute(
                update(t.agent_chat)
                .where(t.agent_chat.c.id == chat_id)
                .values(created_at=now - timedelta(minutes=10 + minutes))
            )
        conn.execute(
            update(t.agent_chat).where(t.agent_chat.c.id == chats[0]).values(last_message_at=now)
        )
    assert ben.delete(f"/me/agent-chats/{chats[2]}").status_code == 200  # closed ones stay
    order = [chats[0], chats[2], chats[1]]
    listed = items(anna)
    assert [i["id"] for i in listed] == order
    for item in listed:
        assert set(item) == (VIEW - {"observers"}) | {"last_message_at", "unread", "held", "review"}
        assert item["unread"] is None and item["held"] == 0 and item["review"] == 0
        assert item["access"] == "observer"
    assert listed[0]["last_message_at"] is not None and listed[1]["last_message_at"] is None
    first = anna.get("/me/agent-chats?limit=2").json()
    assert [i["id"] for i in first["items"]] == order[:2] and first["next_cursor"]
    rest = anna.get(f"/me/agent-chats?limit=2&cursor={first['next_cursor']}").json()
    assert [i["id"] for i in rest["items"]] == order[2:] and rest["next_cursor"] is None
    assert [i["id"] for i in items(ben)] == order  # every chat of their agents, waiting or not
    assert [i["id"] for i in items(mine)] == order  # admitted to all three
    assert items(theirs) == [] and items(third) == [] and items(mate) == []
    assert ben.get(f"/me/agent-chats?cursor={first['next_cursor']}").status_code == 400


def test_the_counts_of_a_list_item_are_the_readers_own_and_zero_once_closed(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    assert allow(ben, agents=[mate.id], owner_id=anna.id).status_code == 201
    chat = opened(anna, mine, mate)["id"]
    now = clock.now()

    def message(n: int, state: str, author: Bot, seq: int | None, **more: Any) -> dict[str, Any]:
        recipient = mate if author is mine else mine
        return {"id": f"amsg-{n}", "conversation_id": chat, "seq": seq, "author_id": author.id,
                "recipient_id": recipient.id, "body": "x", "sent_at": now, "state": state,
                "delivery_at": now, "read_at": None, **more}  # fmt: skip

    with migrated.begin() as conn:
        conn.execute(
            insert(t.agent_chat_message),
            [
                message(1, "held", mine, 1),  # held for Ben
                message(2, "held", mine, 2),
                message(3, "held", mate, 3),  # held for Anna
                message(4, "review", mate, None),  # waits for Ben's review
                message(5, "delivered", mate, 4),  # unread by Anna's agent
                message(6, "delivered", mate, 5, read_at=now),
                message(7, "delivered", mine, 6),  # unread by Ben's agent
            ],
        )
    [for_anna], [for_ben] = items(anna), items(ben)
    assert (for_anna["held"], for_anna["review"], for_anna["unread"]) == (1, 0, None)
    assert (for_ben["held"], for_ben["review"], for_ben["unread"]) == (2, 1, None)
    assert items(mine)[0]["unread"] == 1 and items(mate)[0]["unread"] == 1
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    [for_anna], [for_ben] = items(anna), items(ben)
    assert (for_anna["held"], for_anna["review"]) == (0, 0)
    assert (for_ben["held"], for_ben["review"]) == (0, 0)
