"""The shapes of the hub's answers that the dashboard's fixtures must follow.

The hub has no response models: its answers are dicts built by view functions. So the
fixtures are checked against shapes recorded here instead (web/tools/check.py compares
them): for each request of web/tools/shape-requests.json, the keys and the JSON type of
every value, never the values. A change to one of these answers fails this test until the
shapes are written again with one command, `make -C web shapes`, in the same pull request.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, insert, select

from maity_hub import chat_access_history
from maity_hub import tables as t
from maity_hub.access import membership
from maity_hub.auth.caller import Caller
from maity_hub.events import transaction
from maity_hub.ids import new_id
from maity_hub.routes.requests import file_personal
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_attachments import put
from tests.test_chat_access import profile
from tests.test_placements import REPOSITORY, Setup, allow_instances, placed, report
from tests.test_runner_stream import attach, hello
from tests.test_runners import paired

WEB_TOOLS = Path(__file__).resolve().parents[2] / "web" / "tools"
SHAPES = WEB_TOOLS / "hub-shapes.json"


ID = re.compile(r"\b[a-z]{3}-[0-9a-z]+\b")


def shape(
    value: Any,
    maps: frozenset[str] = frozenset(),
    at: str = "",
    forms: frozenset[str] = frozenset(),
) -> Any:
    """A value's form: "string", "number", "boolean", "null", {"object": {key: form}},
    {"array": form of every item merged, or null when empty}, or, at a path named in
    `maps` (keys that are data, as section numbers), {"map": form of every value merged}.
    At a path named in `forms` a string keeps its value with every id as `<id>`
    ({"form": "human:<id>"}): where the value's kind is the contract, as a request's `to`."""
    if isinstance(value, str) and at in forms:
        return {"form": ID.sub("<id>", value)}
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    merged: Any = None
    if isinstance(value, list):
        for item in value:
            merged = merge(merged, shape(item, maps, at + "[]", forms))
        return {"array": merged}
    if at in maps:
        for item in value.values():
            merged = merge(merged, shape(item, maps, at + "{}", forms))
        return {"map": merged}
    return {"object": {k: shape(v, maps, f"{at}.{k}", forms) for k, v in sorted(value.items())}}


def merge(a: Any, b: Any) -> Any:
    """Two forms of the same place as one: keys united, a null beside a type gives the type."""
    if a is None or (a == "null" and b is not None):
        return b
    if b is None or b == "null" or a == b:
        return a
    if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
        (kind,) = a.keys()
        if kind == "object":
            keys = a["object"].keys() | b["object"].keys()
            return {
                "object": {k: merge(a["object"].get(k), b["object"].get(k)) for k in sorted(keys)}
            }
        if kind != "any":
            return {kind: merge(a[kind], b[kind])}
    return {"any": sorted({json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True)})}


def test_web_check_computes_the_same_forms() -> None:
    """web/tools/check.py has its own copy of shape() and merge() (the web tools use the
    standard library only); the two must give the same form for the same value."""
    spec = importlib.util.spec_from_file_location("web_check", WEB_TOOLS / "check.py")
    assert spec and spec.loader
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    maps = frozenset({".m", ".m{}"})
    values: list[Any] = [
        None,
        True,
        3,
        2.5,
        "x",
        [],
        [1, None, 2],
        [1, "x"],
        [{"a": 1}, {"b": None}, {"a": None, "b": "y"}],
        {"m": {"1": [1], "2": [], "3": None}, "n": {"1": True}},
        {"m": {"1": None, "2": ["x"]}},
        {"m": {"a": {"x": 1}, "b": {"y": "z"}}},
        [[{"a": 1}], [], [{"a": "z"}]],
    ]
    for value in values:
        assert check.shape_of(value, maps) == shape(value, maps), value
    for a in values:
        for b in values:
            assert check.merge_shapes(shape(a, maps), shape(b, maps)) == merge(
                shape(a, maps), shape(b, maps)
            ), (a, b)
    forms = frozenset({".to", ".items[].to"})
    named: list[Any] = [
        {"to": "human:hum-k2x9q8w7v6u5"},
        {"to": "owner"},
        {"to": None, "by": "agt-a"},
        {"items": [{"to": "human:hum-anna"}, {"to": "agt-b"}, {"to": "role:reviewer"}]},
    ]
    for value in named:
        assert check.shape_of(value, maps, forms=forms) == shape(value, maps, forms=forms), value
    assert shape(named[0], maps, forms=forms) == {"object": {"to": {"form": "human:<id>"}}}


def _ok(answer: Any) -> Any:
    assert answer.status_code < 300, answer.text
    return answer.json()


def _personal_from_elsewhere(make_client: ClientFactory, engine: Any, owner: flow.Human) -> None:
    """The owner's agent in another human's project, where the owner is no member, asks
    the owner personally (§7): only that notification carries `project.member`."""
    friend = flow.human(make_client, engine, "friend")
    lab = flow.project(friend, "lab")
    lent = factory.agent(engine, lab["id"], owner.id).agent_id
    with transaction(engine) as conn:
        row = conn.execute(select(t.membership).where(t.membership.c.agent_id == lent)).one()
        caller = Caller(
            kind="agent",
            via="bearer",
            agent_id=lent,
            membership_id=row.id,
            project_id=row.project_id,
        )
        mine = membership(conn, caller, "friend/lab")
        file_personal(conn, mine, caller, lent, "consent", "May I?", "the text")


def _seed(make_client: ClientFactory, migrated: Any) -> tuple[flow.Human, dict[str, str]]:
    """A project with something in every list the recorded answers carry, so a list's
    items are compared too: an empty list says nothing about their form."""
    owner = flow.human(make_client, migrated)
    # The repository the test runner offers, so an agent can be placed on it.
    flow.project(owner, repository={"url": REPOSITORY})
    agent = flow.agent(make_client, owner, agent={"handle": "agent-a", "display_name": "Agent A"})
    other = flow.agent(make_client, owner)
    base = "/projects/maintainer/maity"
    # settings.ticker is only in the answer once set (§17.3), as in the fixture project.
    ticker = {
        "enabled": True,
        "contract_files": ["context/contract.md"],
        "contract_implementers": {"*": ["role:coder"]},
    }
    _ok(owner.patch(base, {"settings": {"ticker": ticker, "release_checklist": ["Tests"]}}))
    _ok(owner.post(f"{base}/conversations/{agent.id}/messages", {"body": "Hello @agent-a"}))
    # The files view (§8.7.1): the owner's file in a chat, readable, with its conversation_id,
    # and the owner's agent's pending upload, counted to the owner and shown reduced, with
    # expires_at; so the list and the usage's totals carry both forms of a row.
    sent = _ok(put(owner, "notes.txt", b"the notes"))
    files = {"body": "The notes.", "attachments": [sent["id"]]}
    _ok(owner.post(f"{base}/conversations/{agent.id}/messages", files))
    _ok(put(agent, "draft.txt", b"a draft"))
    group = _ok(
        owner.post(f"{base}/conversations", {"title": "Go", "participants": [agent.id, other.id]})
    )
    _ok(owner.post(f"{base}/conversations/{group['id']}/messages", {"body": "Go? @agent-a"}))
    first = _ok(owner.post(f"{base}/tasks", {"title": "A card", "body": "For @agent-a."}))
    note = _ok(owner.post(f"{base}/tasks/{first['id']}/notes", {"body": "A note for @agent-a."}))
    edit = {"body": "A note for @agent-a, edited.", "reason": "typo", "base_version": 1}
    _ok(owner.patch(f"{base}/tasks/{first['id']}/notes/{note['id']}", edit))
    _ok(
        owner.post(
            f"{base}/tasks/{first['id']}/links",
            {"kind": "issue", "forge_url": f"{REPOSITORY}/issues/1"},
        )
    )
    second = {"title": "Next", "depends_on": [first["id"]], "related": [first["id"]]}
    _ok(owner.post(f"{base}/tasks", second | {"ships_with": [first["id"]]}))
    options = [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]
    _ok(agent.post(f"{base}/requests", {"class": "decision", "title": "Ship?", "options": options}))
    _personal_from_elsewhere(make_client, migrated, owner)
    # A runner that has said hello, is attached and runs an agent, so its answers and the
    # DELETE's carry `capabilities`, `projects`, `on_runner_revoke` and `still_running`
    # items, not empty lists or nulls (§15.3).
    # `stop`, so the DELETE's `on_runner_revoke` names the placement it stopped.
    _ok(owner.patch(base, {"policy": {"on_runner_revoke": "stop"}, "reason": "the seed"}))
    runner = paired(make_client, owner)
    assert attach(owner, runner).status_code == 201
    runner_client = make_client()
    assert hello(runner_client, runner).status_code == 200
    on_runner = Setup(owner, runner, runner_client, other, migrated)
    allow_instances(migrated, other.id, 2)  # the joined clone and the placement's (§15.5)
    assert report(on_runner, placed(on_runner), 1).status_code == 200
    # `maintenance` in `GET /me` is an object only while a window is announced (§16.12).
    starts = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    window = {
        "from": starts.isoformat().replace("+00:00", "Z"),
        "until": (starts + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        "text": "Upgrade",
    }
    _ok(
        owner.client.put(
            "/api/v1/admin/maintenance", json=window, headers={"X-CSRF-Token": owner.csrf}
        )
    )
    project_id = _ok(owner.get(base))["id"]
    foreign = _foreign_agent(migrated, project_id, make_client)
    asked = _ok(owner.post(f"{base}/tasks", {"title": "Asked"}))
    _waiting_claim(migrated, project_id, asked["id"], foreign)
    _chat_access(migrated, owner, agent.id)
    _duties(owner, migrated, agent.id)
    ids = {
        "project": "maintainer/maity",
        "agent": agent.id,
        "group": group["id"],
        "task": first["id"],
        "runner": runner.id,
        "foreign_project": "maintainer/maity",
        "mine": other.id,
        "foreign": foreign,
        "human": owner.id,
    }
    return owner, ids


def _foreign_agent(engine: Any, project_id: str, make_client: ClientFactory) -> str:
    """An agent of another human in the owner's project: a change of its fields and a
    bridge to it wait for that human's consent (§6.2, §2.3), the hub answering 202."""
    friend = flow.human(make_client, engine, "neighbour")
    return factory.agent(engine, project_id, friend.id).agent_id


def _waiting_claim(engine: Any, project_id: str, card_id: str, agent_id: str) -> None:
    """A claim request of another human's agent waiting on `card_id`, which the owner
    confirms (§6.5), so the card's `claim_requests` and both lists of what waits for a
    confirmer carry an item (web/tools/fixture_answers.js seeds the fixture's alike)."""
    now = datetime.now(UTC).replace(microsecond=0)
    with transaction(engine) as conn:
        row = conn.execute(
            select(t.membership.c.id, t.agent_profile.c.owner_id)
            .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
            .where(t.membership.c.project_id == project_id, t.membership.c.agent_id == agent_id)
        ).one()
        conn.execute(
            insert(t.claim_request).values(
                id=new_id("claim_request"),
                project_id=project_id,
                task_id=card_id,
                member_id=row.id,
                instance="k2y8",
                owner_id=row.owner_id,
                status="pending",
                pending=True,
                requested_at=now - timedelta(minutes=5),
                lapses_at=now + timedelta(hours=1),
            )
        )


def _chat_access(engine: Any, owner: flow.Human, agent_id: str) -> None:
    """The owner's lists and history as the fixture hub seeds them (web/js/api.js, §9.6): an
    allow for a side, a deny of another owner's agent, and in the history an answer, the
    allow's item and a deny of a person removed again. The people are new ones, named in no
    project, so the other answers stay as they are."""
    side = factory.human(engine, "chatside")
    person = factory.human(engine, "chatperson")
    theirs = profile(engine, side, "chatside-a")
    blocked = _ok(owner.post("/me/chat-access/deny", {"agents": "all", "agent_id": theirs}))
    # The fixture's history has no item for its deny of an agent.
    with transaction(engine) as conn:
        h = t.chat_access_history.c
        conn.execute(delete(t.chat_access_history).where(h.entry_id == blocked["id"]))
    rules = {"allowed": "the shop's frontend", "denied": "nothing about releases"}
    body = {"agents": [agent_id], "owner_id": side, "their_agents": "all", "their_human": False}
    allowed = _ok(owner.post("/me/chat-access/allow", body | rules))
    gone = _ok(owner.post("/me/chat-access/deny", {"agents": "all", "human_id": person}))
    assert owner.delete(f"/me/chat-access/deny/{gone['id']}").status_code == 204
    with transaction(engine) as conn, chat_access_history.flushing(conn):
        chat_access_history.answered(
            conn,
            owner.id,
            request_id=new_id("request"),
            side=side,
            reply_id="allow_always",
            withdrawn=False,
            agents=[agent_id],
            body=rules,
            entries=[allowed["id"]],
        )


def _duties(owner: flow.Human, engine: Any, agent_id: str) -> None:
    """A duty of the owner's agent and one occurrence of it, opened by the worker once it is
    due, so GET .../duties and GET .../duty-occurrences (§21.5) carry an item to compare."""
    from maity_hub import clock
    from maity_hub.duties import worker

    base = "/projects/maintainer/maity"
    start = datetime.now(UTC).replace(second=0, microsecond=0)
    due = start + timedelta(hours=1)
    duty = {
        "owner": f"member:{agent_id}",
        "title": "Read the overnight CI failures",
        "body": "Open a card for each new failure.",
        "schedule": {
            "recurrence": {"freq": "daily"},
            "times": [due.strftime("%H:%M")],
            "timezone": "UTC",
        },
        "reason": "the seed",
    }
    _ok(owner.post(f"{base}/duties", duty))
    # The other schedule forms, so their keys are compared too.
    for title, schedule in (
        (
            "Weekly",
            {
                "recurrence": {"freq": "weekly", "weekdays": ["mon", "thu"]},
                "times": ["08:00"],
                "timezone": "UTC",
            },
        ),
        (
            "Monthly",
            {
                "recurrence": {"freq": "monthly", "month_day": 1},
                "times": ["08:00"],
                "timezone": "UTC",
            },
        ),
        ("Once", {"at": (start + timedelta(days=3)).isoformat().replace("+00:00", "Z")}),
    ):
        _ok(owner.post(f"{base}/duties", duty | {"title": title, "schedule": schedule}))
    clock.set_source(lambda: due + timedelta(minutes=1))
    try:
        worker.sweep(engine)
    finally:
        clock.reset()
    assert _ok(owner.get(f"{base}/duty-occurrences"))["items"], "the seed's occurrence opened"


def _filled(value: Any, ids: dict[str, str]) -> Any:
    """A body with its {placeholders} filled, as the path is."""
    if isinstance(value, str):
        return value.format(**ids)
    if isinstance(value, dict):
        return {k: _filled(v, ids) for k, v in value.items()}
    if isinstance(value, list):
        return [_filled(v, ids) for v in value]
    return value


def _send(owner: flow.Human, method: str, path: str, body: Any) -> Any:
    """One request of the list, a write with its `body` as it stands."""
    if method == "GET":
        return owner.get(path)
    if method == "DELETE":
        return owner.delete(path)
    if method == "POST":
        return owner.post(path, body)
    assert method == "PATCH", method
    return owner.patch(path, body)


def test_the_recorded_shapes_are_the_hubs(
    make_client: ClientFactory, migrated: Any, tmp_path: Path
) -> None:
    spec = json.loads((WEB_TOOLS / "shape-requests.json").read_text())
    blobs = tmp_path / "blobs"
    blobs.mkdir()

    def stored(**overrides: Any) -> Any:
        """A client of a hub with an attachment store, so the seed holds files (§8.7)."""
        return make_client(attachment_dir=blobs, **overrides)

    owner, ids = _seed(stored, migrated)
    maps = frozenset(spec["maps"])
    recorded = {}
    for request in spec["requests"]:
        # A 202 is the answer the request is listed for: a consent filed, not the change.
        assert request.get("status", 200) in (200, 201, 202), request
    methods = [request["method"] for request in spec["requests"]]
    first_write = next((i for i, m in enumerate(methods) if m != "GET"), len(methods))
    assert "GET" not in methods[first_write:], "a read after a write reads a changed seed"
    for request in spec["requests"]:
        path = request["path"].format(**ids)
        answer = _send(owner, request["method"], path, _filled(request.get("body"), ids))
        assert answer.status_code < 300, (path, answer.status_code, answer.text)
        if "status" in request:
            assert answer.status_code == request["status"], (path, answer.status_code, answer.text)
        forms = frozenset(request.get("forms", []))
        recorded[f'{request["method"]} {request["path"]}'] = shape(answer.json(), maps, "", forms)
    text = json.dumps(recorded, indent=1, sort_keys=True) + "\n"
    if os.environ.get("MAITY_WRITE_SHAPES"):
        SHAPES.write_text(text)
    stale = "the hub's answers changed shape: run `make -C web shapes`, commit hub-shapes.json"
    assert SHAPES.exists() and SHAPES.read_text() == text, stale
