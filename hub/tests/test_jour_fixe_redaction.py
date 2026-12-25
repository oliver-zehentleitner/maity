"""docs/api.md §20.8: redaction in a round, and every copy it reaches."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, update

from maity_hub import clock, listening
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_jour_fixe_exchange import Round, kinds, rounds_path
from tests.test_jour_fixe_triage import TO_OWNER, decided, report


@pytest.fixture(autouse=True)
def _no_listeners() -> Iterator[None]:
    yield
    listening.reset()


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


@pytest.fixture
def round_(make_client: ClientFactory, migrated: Engine, now: list[datetime]) -> Round:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    found = Round(owner, make_client, migrated, now)
    assert found.statement().status_code == 201
    found.tick()
    return found


def redact(who: Any, round_: Round, target: str, reason: str = "a secret") -> Any:
    return who.post(rounds_path(round_.id, "/redact"), {"target": target, "reason": reason})


def answers_of(who: Any, round_: Round) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = who.get(rounds_path(round_.id, "/answers")).json()["items"]
    return found


def test_the_moderator_redacts_an_answer_and_its_readers_hear_of_it(round_: Round) -> None:
    named = next(a for a in answers_of(round_.lead, round_) if not a["anonymous"])
    done = redact(round_.lead, round_, f"answer:{named['id']}")
    assert done.status_code == 200, done.text
    by_lead = next(a for a in answers_of(round_.lead, round_) if a["id"] == named["id"])
    assert by_lead["went_badly"] is None and by_lead["redaction"]["by"] == round_.lead.id
    by_owner = next(a for a in answers_of(round_.owner, round_) if a["id"] == named["id"])
    assert by_owner["redaction"]["reason"] == "a secret"  # a human owner reads it
    [notice] = [e for e in kinds(round_.engine, "event_redacted") if e.payload.get("round_id")]
    assert notice.payload == {
        "round_id": round_.id,
        "target": f"answer:{named['id']}",
        "reason": "a secret",
    }
    assert {f"member:{round_.lead.id}", f"member:{round_.owner.id}"} <= set(notice.audience)
    assert f"member:{round_.member.id}" in notice.audience  # the named author
    again = redact(round_.lead, round_, f"answer:{named['id']}")
    assert (
        again.status_code == 200
        and len([e for e in kinds(round_.engine, "event_redacted") if e.payload.get("round_id")])
        == 1
    )


def _end_right(round_: Round) -> None:
    ended = round_.owner.delete(
        f"/projects/maintainer/maity/jour-fixe/series/{round_.series}/moderators/{round_.lead.id}"
    )
    assert ended.status_code == 200, ended.text


def _delete_series(round_: Round) -> None:
    owner = round_.owner
    gone = owner.client.request(
        "DELETE",
        f"/api/v1/projects/maintainer/maity/jour-fixe/series/{round_.series}",
        json={"reason": "t"},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert gone.status_code == 200, gone.text


@pytest.mark.parametrize(
    ("change", "hears"), [(None, True), (_end_right, False), (_delete_series, True)]
)
def test_an_answers_redaction_goes_to_the_moderator_while_it_holds_the_right(
    round_: Round, change: Any, hears: bool
) -> None:
    """§20.8 with §20.2: the round's moderator is among an answer's readers while it holds
    the series' right; a round whose series was deleted keeps its moderator to its end."""
    named = next(a for a in answers_of(round_.owner, round_) if not a["anonymous"])
    if change is not None:
        change(round_)
    done = redact(round_.owner, round_, f"answer:{named['id']}")
    assert done.status_code == 200, done.text
    [notice] = [e for e in kinds(round_.engine, "event_redacted") if e.payload.get("round_id")]
    assert f"member:{round_.owner.id}" in notice.audience
    assert f"member:{round_.member.id}" in notice.audience  # the named author
    assert (f"member:{round_.lead.id}" in notice.audience) is hears


def test_who_may_redact_what(round_: Round) -> None:
    anonymous = next(a for a in answers_of(round_.owner, round_) if a["anonymous"])
    hidden = redact(round_.member, round_, f"answer:{anonymous['id']}")
    assert hidden.status_code == 404  # an agent that cannot read it: no such answer
    message = redact(round_.owner, round_, "post:p1")
    assert message.json()["error"]["details"]["fields"] == {"target": "redact_the_message"}
    assert redact(round_.owner, round_, "summary").status_code == 404  # no report yet
    owner_after = redact(round_.owner, round_, f"answer:{anonymous['id']}")
    assert owner_after.status_code == 200, owner_after.text  # after the window
    report(round_)
    agent = redact(round_.lead, round_, "summary")
    assert agent.json()["error"]["details"]["reason"] == "humans_only"


@pytest.mark.parametrize("anonymous", [False, True])
def test_a_proxy_cannot_redact_an_answer(
    round_: Round, make_client: ClientFactory, anonymous: bool
) -> None:
    # A human passes the humans-only gate; admin trust must still exclude the proxy role.
    proxy = flow.human(make_client, round_.engine, "the-proxy")
    with round_.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(round_.engine, project_id, role="proxy", human_id=proxy.id)
    answer = next(a for a in answers_of(round_.owner, round_) if a["anonymous"] == anonymous)
    before = len(kinds(round_.engine, "event_redacted"))
    response = redact(proxy, round_, f"answer:{answer['id']}")
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "not_found"
    assert next(a for a in answers_of(round_.owner, round_) if a["id"] == answer["id"]) == answer
    assert len(kinds(round_.engine, "event_redacted")) == before


def test_a_redacted_proposal_reaches_its_request_its_card_and_the_report_event(
    round_: Round,
) -> None:
    filed = report(round_, proposals=[decided(round_.owner), TO_OWNER]).json()
    [task_id], [request_id] = filed["tasks"], filed["requests"]
    for target in ("proposal:r1", "proposal:r2", "summary", "finding:f1"):
        done = redact(round_.owner, round_, target)
        assert done.status_code == 200, done.text
    shown = done.json()["report"]
    assert shown["summary"] is None and shown["summary_redaction"]["reason"] == "a secret"
    assert shown["findings"][0]["text"] is None
    assert all(p["title"] is None and p["redaction"] for p in shown["proposals"])
    by_agent = round_.lead.get(rounds_path(round_.id)).json()["report"]
    assert by_agent["summary_redaction"]["reason"] is None  # §8.5: not for an agent
    assert by_agent["proposals"][0]["redaction"]["reason"] is None
    card = round_.owner.get(f"/projects/maintainer/maity/tasks/{task_id}").json()
    assert card["title"] == "[redacted jour fixe proposal]"
    assert card["body"].startswith("[redacted]") and "Fewer surprises" not in card["body"]
    asked = round_.owner.get(f"/projects/maintainer/maity/requests/{request_id}").json()
    assert asked["title"] == "[redacted jour fixe proposal]" and asked["summary"] is None
    with round_.engine.connect() as conn:
        rows = conn.execute(select(t.event)).all()
        entries = conn.execute(
            select(t.card_history).where(t.card_history.c.card_id == task_id)
        ).all()
    # The moderator's own proposal lives nowhere else: no event carries its text now.
    text = " ".join(str(r.payload) for r in rows)
    assert "Pin the runner image" not in text and "Fewer surprises" not in text
    created = next(r for r in rows if r.kind == "request_created" and r.subject_id == request_id)
    assert created.redacted and created.payload["reason"] == "a secret"
    [reported] = [r for r in rows if r.kind == "jour_fixe_reported"]
    assert reported.redacted
    task_created = next(r for r in rows if r.kind == "task_created" and r.subject_id == task_id)
    assert task_created.payload["title"]["redacted"] is True
    assert all(e.redacted for e in entries if e.field == "created")


MOVED = {"title": "Rotate the deploy key", "reason": "the old one is two years old"}
REJECTED = {"title": "Retire the staging cluster", "reason": "it costs nine hundred a month"}
EVENTS_PATH = "/projects/maintainer/maity/events?after=0&limit=200"


def _request_events(who: Any, request_ids: set[str]) -> dict[str, dict[str, dict[str, Any]]]:
    """The events about `request_ids` that `who` reads on `GET /events`, by request and kind."""
    listed = who.get(EVENTS_PATH)
    assert listed.status_code == 200, listed.text
    found: dict[str, dict[str, dict[str, Any]]] = {}
    for e in listed.json()["items"]:
        subject = e["subject"] or {}
        if subject.get("type") == "request" and subject.get("id") in request_ids:
            assert e["kind"] not in found.get(subject["id"], {}), e  # one of each kind here
            found.setdefault(subject["id"], {})[e["kind"]] = e
    return found


def test_a_redacted_proposal_tombstones_every_event_of_its_request(
    round_: Round, make_client: ClientFactory
) -> None:
    """§20.8: every event whose subject is the proposal's decision request gets the tombstone:
    its created event, its forward, its claim, its answer and its withdrawal, each announced
    once to the event's own audience, as the owner, the admin who claimed the request and the
    moderator who asked read them."""
    with round_.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    ada = flow.human(make_client, round_.engine, "ada")  # a human admin: she claims it
    factory.membership(round_.engine, project_id, "admin", human_id=ada.id)
    owner, claimer, asker = round_.owner, ada, round_.lead  # the moderator files the requests
    first = {**TO_OWNER, **MOVED, "statement_proposal_id": None}
    second = {**TO_OWNER, **REJECTED, "statement_proposal_id": None}
    filed = report(round_, proposals=[first, second])
    assert filed.status_code == 200, filed.text
    moved, answered = filed.json()["requests"]
    path = "/projects/maintainer/maity/requests"
    opened = owner.post(f"{path}/{moved}/forward", {"to": "trust:admin"})
    assert opened.status_code == 200, opened.text
    claimed = claimer.post(f"{path}/{moved}/claim", {})
    assert claimed.status_code == 200, claimed.text
    withdrawn = asker.post(f"{path}/{moved}/withdraw", {"reason": "not this quarter"})
    assert withdrawn.status_code == 200, withdrawn.text
    rejected = owner.post(f"{path}/{answered}/answer", {"reply_id": "reject"})
    assert rejected.status_code == 200, rejected.text
    ids = {moved, answered}
    expected = {
        moved: {"request_created", "request_forwarded", "request_claimed", "request_withdrawn"},
        answered: {"request_created", "request_answered"},
    }
    readers: list[tuple[str, Any, str | None]] = [
        ("owner", owner, "a secret"),
        ("claimer", claimer, "a secret"),  # a human admin reads the reason (§8.5)
        ("asker", asker, None),  # an agent does not
    ]
    for name, who, _ in readers:  # each event carries the request as `GET` shows it
        before = _request_events(who, ids)
        assert {k: set(v) for k, v in before.items()} == expected, name
        held = str(before[moved]["request_forwarded"]["payload"])
        assert MOVED["title"] in held and MOVED["reason"] in held
    for target in ("proposal:r1", "proposal:r2"):
        done = redact(owner, round_, target)
        assert done.status_code == 200, done.text
    for name, who, reason in readers:
        listed = who.get(EVENTS_PATH)
        assert listed.status_code == 200, listed.text
        for text in (*MOVED.values(), *REJECTED.values()):
            assert text not in listed.text, (name, text)
        after = _request_events(who, ids)
        assert {k: set(v) for k, v in after.items()} == expected, name
        for request_id, by_kind in after.items():
            for kind, e in by_kind.items():
                assert e["redacted"] is True, (name, request_id, kind)
                assert set(e["payload"]) == {"redacted", "at", "by", "reason"}, (name, kind)
                assert e["payload"]["redacted"] is True and e["payload"]["by"] == owner.id
                assert e["payload"]["reason"] == reason, (name, kind)
    for request_id in ids:
        asked = owner.get(f"{path}/{request_id}").json()
        assert asked["title"] == "[redacted jour fixe proposal]" and asked["summary"] is None
    with round_.engine.connect() as conn:
        rows = conn.execute(select(t.event).order_by(t.event.c.seq)).all()
    stored = [r for r in rows if r.subject_type == "request" and r.subject_id in ids]
    assert {(r.subject_id, r.kind) for r in stored} == {
        (request_id, kind) for request_id, kinds_ in expected.items() for kind in kinds_
    }
    text = " ".join(str(r.payload) for r in rows)
    assert not any(value in text for value in (*MOVED.values(), *REJECTED.values()))
    notices = [r for r in rows if r.kind == "event_redacted" and r.subject_type == "event"]
    for r in stored:  # §8.5's tombstone, whatever the kind
        assert r.redacted and r.payload == {
            "redacted": True,
            "at": r.payload["at"],
            "by": owner.id,
            "reason": "a secret",
        }
        [notice] = [n for n in notices if n.subject_id == str(r.seq)]  # announced once
        assert notice.payload == {"seq": r.seq, "reason": "a secret"}
        assert notice.audience == r.audience  # to the event's own audience


def test_a_redacted_proposal_leaves_the_ticker_decision_on_its_request(round_: Round) -> None:
    """§17.2, §17.5, §20.8: the ticker's `decision` item about the request names the request
    id alone in its text, and its title is added per reader from the request as it is now.
    The redaction leaves the item as it is, and its detail shows the placeholder."""
    enabled = round_.owner.patch(
        "/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}}
    )
    assert enabled.status_code == 200, enabled.text
    proposal = {**TO_OWNER, **MOVED, "statement_proposal_id": None}
    [request_id] = report(round_, proposals=[proposal]).json()["requests"]
    rejected = round_.owner.post(
        f"/projects/maintainer/maity/requests/{request_id}/answer", {"reply_id": "reject"}
    )
    assert rejected.status_code == 200, rejected.text

    def decision() -> Any:
        [item] = [r for r in kinds(round_.engine, "ticker") if r.subject_id == request_id]
        return item

    before = decision()
    assert before.payload["type"] == "decision"
    assert before.payload["text"] == f"Decided: {request_id}"
    assert redact(round_.owner, round_, "proposal:r1").status_code == 200
    after = decision()
    assert not after.redacted and after.payload == before.payload
    assert not [n for n in kinds(round_.engine, "event_redacted") if n.subject_id == str(after.seq)]
    listed = round_.owner.get("/projects/maintainer/maity/ticker")
    assert listed.status_code == 200, listed.text
    [item] = [i for i in listed.json()["items"] if i["type"] == "decision"]
    assert item["detail"]["request_title"] == "[redacted jour fixe proposal]"
    assert not any(text in listed.text for text in MOVED.values())


def created_and_answered(
    conn: Any, _project_id: str, request_id: str, mark: dict[str, Any], actor: Any
) -> None:
    """The request's part of a proposal's redaction as a hub before revision
    20261205184453 did it: the request's title and summary, its created and answered events."""
    from maity_hub.jourfixe import redaction

    conn.execute(
        update(t.request)
        .where(t.request.c.id == request_id)
        .values(title=redaction.REDACTED_TITLE, summary=None)
    )
    for event in redaction._events_of(
        conn, ("request", request_id), ("request_created", "request_answered")
    ):
        redaction._tombstone_event(conn, event.seq, mark, actor)


@pytest.mark.parametrize("path", ["repeat", "pass"])
def test_a_redaction_that_left_request_events_is_completed(
    round_: Round, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """§20.8: a proposal redacted by a hub of the release before, after the upgrade's pass
    ran, has its request's forward and claim as written. Repeating the redaction, or the
    hourly pass, gives each the tombstone of the stored redaction and one notice; the answer
    written after the redaction, which shows the placeholder, stays as it is; a further
    repeat and a further pass write nothing."""
    from maity_hub.jourfixe import redaction

    with round_.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    ada = flow.human(make_client, round_.engine, "ada")
    factory.membership(round_.engine, project_id, "admin", human_id=ada.id)
    filed = report(round_, proposals=[{**TO_OWNER, **MOVED, "statement_proposal_id": None}])
    [request_id] = filed.json()["requests"]
    path_ = f"/projects/maintainer/maity/requests/{request_id}"
    assert round_.owner.post(f"{path_}/forward", {"to": "trust:admin"}).status_code == 200
    assert ada.post(f"{path_}/claim", {}).status_code == 200
    assert redaction.complete_all(round_.engine) == 0  # nothing is redacted yet
    monkeypatch.setattr(redaction, "_redact_request", created_and_answered)
    assert redact(round_.owner, round_, "proposal:r1").status_code == 200
    monkeypatch.undo()
    answered = ada.post(f"{path_}/answer", {"reply_id": "reject"})  # after the redaction
    assert answered.status_code == 200, answered.text

    def stored() -> dict[str, Any]:
        with round_.engine.connect() as conn:
            rows = conn.execute(
                select(t.event)
                .where(t.event.c.subject_type == "request", t.event.c.subject_id == request_id)
                .order_by(t.event.c.seq)
            ).all()
        return {r.kind: r for r in rows}

    def notices() -> list[Any]:
        return [n for n in kinds(round_.engine, "event_redacted") if n.subject_type == "event"]

    before, announced = stored(), notices()
    assert {k: r.redacted for k, r in before.items()} == {
        "request_created": True,
        "request_forwarded": False,
        "request_claimed": False,
        "request_answered": False,
    }
    assert MOVED["title"] in str(before["request_forwarded"].payload)
    assert before["request_answered"].payload["title"] == "[redacted jour fixe proposal]"
    mark = round_.get()["report"]["proposals"][0]["redaction"]

    def again(replaced: int) -> None:
        """The pass, which says how many events it replaced, or the redaction once more."""
        if path == "pass":
            assert redaction.complete_all(round_.engine) == replaced
            return
        done = redact(round_.owner, round_, "proposal:r1", reason="another reason")
        assert done.status_code == 200, done.text
        assert done.json()["report"]["proposals"][0]["redaction"] == mark  # as it was stored

    again(2)
    after = stored()
    tombstone = {"redacted": True, "at": mark["at"], "by": round_.owner.id, "reason": "a secret"}
    for kind in ("request_forwarded", "request_claimed"):
        assert after[kind].redacted and after[kind].payload == tombstone, kind
    assert tuple(after["request_created"]) == tuple(before["request_created"])
    assert tuple(after["request_answered"]) == tuple(before["request_answered"])
    new = notices()[len(announced) :]
    assert [(n.subject_id, n.payload, n.audience) for n in new] == [
        (str(after[kind].seq), {"seq": after[kind].seq, "reason": "a secret"}, after[kind].audience)
        for kind in ("request_forwarded", "request_claimed")
    ]
    with round_.engine.connect() as conn:
        owner = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == round_.owner.id)
        ).scalar_one()
    assert {n.actor_membership for n in new} == {owner}  # by the proposal's redactor
    count = len(kinds(round_.engine, "event_redacted"))
    again(0)
    assert redaction.complete_all(round_.engine) == 0
    assert redact(round_.owner, round_, "proposal:r1").status_code == 200
    assert len(kinds(round_.engine, "event_redacted")) == count
    assert {k: tuple(r) for k, r in stored().items()} == {k: tuple(r) for k, r in after.items()}


KEPT = {"title": "Archive the old board", "reason": "nobody opened it since spring"}
SETTLED = {"title": "Raise the review quorum", "reason": "two reviews miss less than one"}
PLACEHOLDER = "[redacted jour fixe proposal]"
REQUESTS_PATH = "/projects/maintainer/maity/requests"
# The requests of the four proposals below, by name. `moved` and `rejected` come from the
# proposals a redaction takes; `kept` and `settled` from those it leaves, and each goes through
# the same steps as the one beside it.
TAKEN = {"moved": MOVED, "rejected": REJECTED}
LEFT = {"kept": KEPT, "settled": SETTLED}


def _four_requests(round_: Round, make_client: ClientFactory) -> tuple[Any, dict[str, str]]:
    """Four decision requests of one report, by name, and the human admin who claims them:
    `moved` and `rejected` from the proposals r1 and r3, which `_take` redacts; `kept` and
    `settled` from r2 and r4, which nothing redacts."""
    with round_.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    ada = flow.human(make_client, round_.engine, "ada")
    factory.membership(round_.engine, project_id, "admin", human_id=ada.id)
    proposals = [
        {**TO_OWNER, **text, "statement_proposal_id": None}
        for text in (MOVED, KEPT, REJECTED, SETTLED)
    ]
    filed = report(round_, proposals=proposals)
    assert filed.status_code == 200, filed.text
    names = ("moved", "kept", "rejected", "settled")
    return ada, dict(zip(names, filed.json()["requests"], strict=True))


def _forward(holder: Any, request_id: str, to: str) -> None:
    done = holder.post(f"{REQUESTS_PATH}/{request_id}/forward", {"to": to})
    assert done.status_code == 200, done.text


def _open_and_claim(holder: Any, claimer: Any, request_id: str) -> None:
    """The request's holder opens it to the admins, and one of them claims it."""
    _forward(holder, request_id, "trust:admin")
    claimed = claimer.post(f"{REQUESTS_PATH}/{request_id}/claim", {})
    assert claimed.status_code == 200, claimed.text


def _take(round_: Round) -> int:
    """Redact the proposals r1 and r3; returns the highest `seq` written before: an event of
    their requests up to it was written before the redaction, one past it after."""
    with round_.engine.connect() as conn:
        line: int = conn.execute(select(func.max(t.event.c.seq))).scalar_one()
    for target in ("proposal:r1", "proposal:r3"):
        done = redact(round_.owner, round_, target)
        assert done.status_code == 200, done.text
    return line


def _open_claim_and_withdraw(owner: Any, claimer: Any, request_id: str) -> None:
    _open_and_claim(owner, claimer, request_id)
    withdrawn = owner.post(f"{REQUESTS_PATH}/{request_id}/withdraw", {"reason": "not this quarter"})
    assert withdrawn.status_code == 200, withdrawn.text


def _reject(owner: Any, request_id: str) -> None:
    rejected = owner.post(f"{REQUESTS_PATH}/{request_id}/answer", {"reply_id": "reject"})
    assert rejected.status_code == 200, rejected.text


# The events of an opened request and of an answered one, in the order of the steps the tests
# below take; the first `BEFORE` of a redacted proposal's request are written before the
# redaction.
OPENED = [
    "request_created",
    "request_forwarded",  # the owner opens it to the admins
    "request_claimed",
    "request_forwarded",  # after the redaction: the admin hands it back to the owner
    "request_forwarded",  # the owner opens it again
    "request_claimed",
    "request_withdrawn",
]
ANSWERED = ["request_created", "request_answered"]
EVERY_EVENT = {"moved": OPENED, "kept": OPENED, "rejected": ANSWERED, "settled": ANSWERED}
BEFORE = {"moved": 3, "rejected": 1}


def _about(items: list[dict[str, Any]], ids: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
    """Of `items`, the events about each request `ids` names, in the order of the log."""
    found: dict[str, list[dict[str, Any]]] = {name: [] for name in ids}
    names = {request_id: name for name, request_id in ids.items()}
    for e in sorted(items, key=lambda e: int(e["seq"])):
        subject = e["subject"] or {}
        if subject.get("type") == "request" and subject.get("id") in names:
            found[names[subject["id"]]].append(e)
    return found


def _as_left(e: dict[str, Any], text: dict[str, str]) -> bool:
    """The event carries its request as filed: no tombstone, the proposal's title, and the
    proposal's reason in the summary."""
    payload = e["payload"]
    return (
        e["redacted"] is False
        and payload["title"] == text["title"]
        and text["reason"] in payload["summary"]
    )


def _as_taken(e: dict[str, Any], later: bool) -> bool:
    """An event of a redacted proposal's request: §8.5's tombstone when it was written before
    the redaction; written `later`, the request with the placeholder title and no summary."""
    payload = e["payload"]
    if later:
        return (
            e["redacted"] is False
            and payload["title"] == PLACEHOLDER
            and payload["summary"] is None
        )
    return e["redacted"] is True and set(payload) == {"redacted", "at", "by", "reason"}


def _shown_as_they_are(
    found: dict[str, list[dict[str, Any]]], line: int, expected: dict[str, list[str]], by: Any
) -> None:
    """One check for every reader of events: each request has the `expected` events; those of
    a redacted proposal's request show nothing of the proposal, up to the redaction's `line`
    as tombstones and past it with the placeholder; those of the request beside it, read by
    the same call, carry its title and reason."""
    assert {name: [e["kind"] for e in events] for name, events in found.items()} == expected, by
    for name, text in LEFT.items():
        for e in found[name]:
            assert _as_left(e, text), (by, name, e["kind"], e["seq"])
    for name in TAKEN:
        for e in found[name]:
            assert _as_taken(e, later=e["seq"] > line), (by, name, e["kind"], e["seq"])


def _only_what_was_left(body: str, by: Any, left: tuple[dict[str, str], ...]) -> None:
    """A whole answer holds no title or reason of a redacted proposal, and holds those of the
    proposals `left` that it shows."""
    for text in TAKEN.values():
        assert text["title"] not in body and text["reason"] not in body, by
    for text in left:
        assert text["title"] in body and text["reason"] in body, by


def test_a_request_event_written_after_its_proposals_redaction_shows_the_placeholder(
    round_: Round, make_client: ClientFactory
) -> None:
    """§20.8: a redacted proposal's request is forwarded, claimed, withdrawn and answered
    after the redaction as any open request is. Each of these later events carries the request
    as it is now, the placeholder title and no summary, to the owner, the admin who claims
    and the moderator who asked, and so does its stored row; none is replaced or announced.
    The requests of two proposals nobody redacted go through the same steps in the same
    report and keep their title and reason in every event."""
    ada, ids = _four_requests(round_, make_client)
    owner, asker = round_.owner, round_.lead
    for name in ("moved", "kept"):
        _open_and_claim(owner, ada, ids[name])
    line = _take(round_)
    for name in ("moved", "kept"):
        _forward(ada, ids[name], owner.id)
        _open_claim_and_withdraw(owner, ada, ids[name])
    for name in ("rejected", "settled"):
        _reject(owner, ids[name])
    for by, who in (("owner", owner), ("claimer", ada), ("asker", asker)):
        listed = who.get(EVENTS_PATH)  # GET …/events
        assert listed.status_code == 200, listed.text
        _shown_as_they_are(_about(listed.json()["items"], ids), line, EVERY_EVENT, by)
        _only_what_was_left(listed.text, by, (KEPT, SETTLED))
    for name, request_id in ids.items():
        asked = owner.get(f"{REQUESTS_PATH}/{request_id}").json()
        if name in TAKEN:
            assert asked["title"] == PLACEHOLDER and asked["summary"] is None, name
        else:
            assert asked["title"] == LEFT[name]["title"], name
            assert LEFT[name]["reason"] in asked["summary"], name
    with round_.engine.connect() as conn:
        rows = conn.execute(select(t.event).order_by(t.event.c.seq)).all()
    stored = [
        {
            "seq": r.seq,
            "kind": r.kind,
            "redacted": bool(r.redacted),
            "payload": r.payload,
            "subject": {"type": r.subject_type, "id": r.subject_id},
        }
        for r in rows
    ]
    _shown_as_they_are(_about(stored, ids), line, EVERY_EVENT, "stored")
    _only_what_was_left(" ".join(str(r.payload) for r in rows), "stored", (KEPT, SETTLED))
    announced = {r.subject_id for r in rows if r.kind == "event_redacted"}
    for name, events in _about(stored, ids).items():
        replaced = events[: BEFORE.get(name, 0)]  # of a redacted proposal's request, and earlier
        assert [e for e in events if str(e["seq"]) in announced] == replaced, name


def _bell_items(who: Any, ids: dict[str, str]) -> dict[str, dict[str, Any]]:
    """The bell's items about the requests `ids` names, by name (`GET /me/notifications`)."""
    bell = who.get("/me/notifications")
    assert bell.status_code == 200, bell.text
    _only_what_was_left(bell.text, "bell", ())
    names = {request_id: name for name, request_id in ids.items()}
    found: dict[str, dict[str, Any]] = {}
    for item in bell.json()["items"]:
        if item["target"]["type"] == "request" and item["target"]["id"] in names:
            name = names[item["target"]["id"]]
            assert name not in found, item  # one item per request
            found[name] = item
    return found


def test_every_reader_of_a_redacted_proposals_request_shows_nothing_of_the_proposal(
    round_: Round, make_client: ClientFactory
) -> None:
    """§20.8 through the readers beside the event list, each for a redacted proposal's request
    and, in the same call, for the request of a proposal nobody redacted, which shows its
    title and reason there:

    - one event by its `seq` (`GET …/events/{seq}`, §8.9): the tombstone of an event written
      before the redaction, the placeholder title and no summary in one written after;
    - the wait (`GET …/events?after=…&wait=…`, §8.3): the same, for the events that wake;
    - the resume packet's `requests` (`POST /me/resume`, §5.2): the request as it is now;
    - the bell (`GET /me/notifications`, §18.1): the item of a tombstoned event has no title,
      the item of a later event names the placeholder."""
    ada, ids = _four_requests(round_, make_client)
    owner, asker = round_.owner, round_.lead
    for name in ("moved", "kept"):
        _open_and_claim(owner, ada, ids[name])
    line = _take(round_)

    # The bell, while each item's event is one written before the redaction: the admin holds
    # the two she claimed, the owner the two nobody forwarded.
    for who, taken, left in ((ada, "moved", "kept"), (owner, "rejected", "settled")):
        items = _bell_items(who, ids)
        assert set(items) == {taken, left}, who
        assert items[taken]["redacted"] is True and items[taken]["title"] is None
        assert items[left]["redacted"] is False and LEFT[left]["title"] in items[left]["title"]

    for name in ("moved", "kept"):
        _forward(ada, ids[name], owner.id)
    # The bell again: the owner's item for each is now the forward written after the redaction.
    items = _bell_items(owner, ids)
    assert set(items) == set(ids)
    assert items["moved"]["redacted"] is False and items["moved"]["title"].endswith(PLACEHOLDER)
    assert items["kept"]["redacted"] is False and KEPT["title"] in items["kept"]["title"]
    assert items["rejected"]["redacted"] is True and items["rejected"]["title"] is None
    assert SETTLED["title"] in items["settled"]["title"]

    def resumed(block: str, names: tuple[str, ...]) -> None:
        """The moderator's packet lists `names` under `requests.<block>`, each as it is now."""
        packet = asker.resume()
        assert packet.status_code == 200, packet.text
        views = {r["id"]: r for r in packet.json()["requests"][block]}
        assert set(views) == {ids[name] for name in names}, block
        for name in names:
            view = views[ids[name]]
            if name in TAKEN:
                assert view["title"] == PLACEHOLDER and view["summary"] is None, (block, name)
            else:
                assert view["title"] == LEFT[name]["title"], (block, name)
                assert LEFT[name]["reason"] in view["summary"], (block, name)
        _only_what_was_left(packet.text, block, tuple(LEFT[n] for n in names if n in LEFT))

    resumed("mine_open", ("moved", "kept", "rejected", "settled"))
    for name in ("moved", "kept"):
        _open_claim_and_withdraw(owner, ada, ids[name])
    for name in ("rejected", "settled"):
        _reject(owner, ids[name])
    resumed("answered_since_cursor", ("rejected", "settled"))
    for who in (owner, ada):
        _bell_items(who, ids)  # nothing of the proposals once the requests are closed

    readers = (("owner", owner), ("claimer", ada), ("asker", asker))
    for by, who in readers:  # one event by its seq, for every event of the four requests
        listed = _about(who.get(EVENTS_PATH).json()["items"], ids)
        assert {name: len(events) for name, events in listed.items()} == {
            name: len(kinds_) for name, kinds_ in EVERY_EVENT.items()
        }, by
        for name, events in listed.items():
            for e in events:
                one = who.get(f"/projects/maintainer/maity/events/{e['seq']}")
                assert one.status_code == 200, one.text
                expected = {**dict.fromkeys(ids, []), name: [e["kind"]]}
                _shown_as_they_are(_about([one.json()], ids), line, expected, (by, e["seq"]))
                _only_what_was_left(one.text, (by, e["seq"]), (LEFT[name],) if name in LEFT else ())

    # The wait answers at once with the events that wake its reader: the owner by each
    # request filed to them and by the admin's forward to them, the moderator by the owner's
    # withdrawal and answer; a claim and an opening to the admins wake nobody (§7).
    woken = {
        "owner": {
            "moved": ["request_created", "request_forwarded"],
            "kept": ["request_created", "request_forwarded"],
            "rejected": ["request_created"],
            "settled": ["request_created"],
        },
        "asker": {
            "moved": ["request_withdrawn"],
            "kept": ["request_withdrawn"],
            "rejected": ["request_answered"],
            "settled": ["request_answered"],
        },
    }
    for by, who in (readers[0], readers[2]):
        waited = who.get("/projects/maintainer/maity/events?after=0&limit=200&wait=1")
        assert waited.status_code == 200, waited.text
        _shown_as_they_are(_about(waited.json()["items"], ids), line, woken[by], by)
        _only_what_was_left(waited.text, by, (KEPT, SETTLED))


def test_moderation_removes_a_statement_under_the_project_lock_taken_first(
    round_: Round, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§16.8, §20.8: moderation's removal of a statement takes the project's lock before it
    writes the message's event row, as a chat's own redaction does, so the cascade through
    the round, its requests and its cards never holds that row while it waits for the
    project. Read from the order of the statements and the lock calls."""
    from types import SimpleNamespace

    from maity_hub import events, moderation
    from tests.statements import listening

    seq = round_.get()["statement"]["message_seq"]
    with round_.engine.connect() as conn:
        project_id = conn.execute(select(t.event.c.project_id).where(t.event.c.seq == seq)).scalar()
    seen: list[str] = []
    for module in (events, moderation):
        real = module.lock_project

        def locking(conn: Any, project: str, real: Any = real) -> Any:
            seen.append(f"LOCK project {project}")
            return real(conn, project)

        monkeypatch.setattr(module, "lock_project", locking)
    removed = SimpleNamespace(
        id="rpt-moderated",
        target_type="message",
        target_id=str(seq),
        project_id=project_id,
        reason="spam",
    )
    heard = listening(round_.engine, lambda _c, _cur, statement, *_: seen.append(statement), False)
    with heard, events.transaction(round_.engine) as conn:
        moderation._remove(conn, removed, "a secret", None, None)  # type: ignore[arg-type]
    first_lock = seen.index(f"LOCK project {project_id}")
    event_write = next(
        i for i, s in enumerate(seen) if s.lstrip().upper().startswith("UPDATE EVENT ")
    )
    assert first_lock < event_write, seen[: event_write + 1]
    with round_.engine.connect() as conn:
        assert conn.execute(select(t.event.c.redacted).where(t.event.c.seq == seq)).scalar()


def test_a_redacted_statement_reaches_the_report_the_hub_built(round_: Round) -> None:
    round_.tick(timedelta(hours=13))  # no report in time: the hub builds one
    built = round_.get()["report"]
    [request_id] = [p["request_id"] for p in built["proposals"]]
    seq = round_.get()["statement"]["message_seq"]
    done = round_.owner.post(
        f"/projects/maintainer/maity/events/{seq}/redact", {"reason": "a secret"}
    )
    assert done.status_code == 200, done.text
    after = round_.get()["report"]
    assert after["findings"][0]["text"] is None and after["findings"][0]["redaction"]
    assert after["proposals"][0]["title"] is None
    asked = round_.owner.get(f"/projects/maintainer/maity/requests/{request_id}").json()
    assert asked["title"] == "[redacted jour fixe proposal]"


def test_a_proposal_drawn_from_a_statement_redacted_before_the_report_is_refused(
    round_: Round,
) -> None:
    seq = round_.get()["statement"]["message_seq"]
    done = round_.owner.post(
        f"/projects/maintainer/maity/events/{seq}/redact", {"reason": "a secret"}
    )
    assert done.status_code == 200, done.text
    refused = report(round_, proposals=[TO_OWNER])
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {
        "proposals": "redacted_statement_proposal"
    }
    with round_.engine.connect() as conn:
        assert (
            conn.execute(select(t.request).where(t.request.c.jour_fixe.isnot(None))).first() is None
        )
    assert round_.get()["status"] == "reporting"  # nothing was filed, the report is still due
    own = {**TO_OWNER, "statement_proposal_id": None}
    assert report(round_, proposals=[own]).status_code == 200  # the moderator's own text stands


def test_a_multiline_reason_is_found_in_every_history_entry(round_: Round) -> None:
    reason = "SECRET-LINE-ONE\nSECRET-LINE-TWO \\ and a backslash"
    proposal = {**decided(round_.owner), "reason": reason}
    [task_id] = report(round_, proposals=[proposal]).json()["tasks"]
    path = f"/projects/maintainer/maity/tasks/{task_id}"
    edited = round_.owner.patch(path, {"title": "Pinned by hand", "body": "rewritten"})
    assert edited.status_code == 200, edited.text
    assert redact(round_.owner, round_, "proposal:r1").status_code == 200
    with round_.engine.connect() as conn:
        entries = conn.execute(
            select(t.card_history).where(t.card_history.c.card_id == task_id)
        ).all()
    holding = [e for e in entries if e.field in ("created", "body")]
    assert holding and all(e.redacted for e in holding)
    assert "SECRET-LINE" not in " ".join(str((e.before, e.after)) for e in entries)
    card = round_.owner.get(path).json()
    assert card["title"] == "Pinned by hand"  # edited by a person: left as it is


def test_adopting_a_proposal_redacted_before_opens_a_placeholder_card(round_: Round) -> None:
    [request_id] = report(round_, proposals=[TO_OWNER]).json()["requests"]
    assert redact(round_.owner, round_, "proposal:r1").status_code == 200
    adopted = round_.owner.post(
        f"/projects/maintainer/maity/requests/{request_id}/answer", {"reply_id": "adopt"}
    )
    assert adopted.status_code == 200, adopted.text
    with round_.engine.connect() as conn:
        [card] = conn.execute(select(t.card).where(t.card.c.jour_fixe.isnot(None))).all()
    assert card.title == "[redacted jour fixe proposal]"
    assert card.body.startswith("[redacted]") and "minutes per run" not in card.body


def test_a_body_a_person_extended_is_left_and_every_rewritten_event_is_announced(
    round_: Round,
) -> None:
    [task_id] = report(round_, proposals=[decided(round_.owner)]).json()["tasks"]
    path = f"/projects/maintainer/maity/tasks/{task_id}"
    hub_body = round_.owner.get(path).json()["body"]
    extended = hub_body + "\nHuman clarification"
    assert round_.owner.patch(path, {"body": extended}).status_code == 200
    assert round_.owner.post(f"{path}/notes", {"body": "a note"}).status_code == 201
    assert redact(round_.owner, round_, "proposal:r1").status_code == 200
    card = round_.owner.get(path).json()
    assert card["body"] == extended  # a person's edit is left as it is
    assert card["title"] == "[redacted jour fixe proposal]"  # the title is still the hub's
    with round_.engine.connect() as conn:
        rows = conn.execute(select(t.event).order_by(t.event.c.seq)).all()
    notices = [r.payload.get("seq") for r in rows if r.kind == "event_redacted"]
    for kind in ("note_added", "task_created", "task_updated"):
        rewritten = [
            r.seq
            for r in rows
            if r.kind == kind and r.subject_id == task_id
            # A tombstone in its values (§8.5): not the placeholder title the redaction's own
            # `task_updated` carries as the card's new title.
            and "'redacted': True" in str(r.payload) and not r.redacted
        ]
        assert all(seq in notices for seq in rewritten), (kind, rewritten, notices)
        assert len(set(notices)) == len(notices)  # each event announced once
    [note] = [r for r in rows if r.kind == "note_added"]
    assert note.payload["task"]["title"]["redacted"] is True and note.seq in notices


def _title_copies(who: Any) -> list[dict[str, Any]]:
    """The redacted `task.title` copies in the events `who` reads on `GET /events`."""
    listed = who.get("/projects/maintainer/maity/events?after=0&limit=200")
    assert listed.status_code == 200, listed.text
    titles = [(e["payload"] or {}).get("task", {}).get("title") for e in listed.json()["items"]]
    return [v for v in titles if isinstance(v, dict) and v.get("redacted") is True]


def test_a_redacted_title_copied_into_events_shows_its_reason_per_reader(
    round_: Round, make_client: ClientFactory
) -> None:
    """§20.8, §8.5: the `task.title` a redaction rewrites in `note_added`, `note_edited` and
    `mentioned` shows its reason as the card's history does: to the human owners and admins
    and the redactor, `null` to agents and every other reader."""
    with round_.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    ada = flow.human(make_client, round_.engine, "ada")  # a human admin: she redacts
    factory.membership(round_.engine, project_id, "admin", human_id=ada.id)
    bo = flow.human(make_client, round_.engine, "bo")  # a plain member, mentioned on the card
    factory.membership(round_.engine, project_id, "member", human_id=bo.id)
    [task_id] = report(round_, proposals=[decided(round_.owner)]).json()["tasks"]
    path = f"/projects/maintainer/maity/tasks/{task_id}"
    body = round_.owner.get(path).json()["body"] + "\n@bo"
    assert round_.owner.patch(path, {"body": body}).status_code == 200
    note = round_.owner.post(f"{path}/notes", {"body": "a note"})
    assert note.status_code == 201, note.text
    edited = round_.owner.patch(
        f"{path}/notes/{note.json()['id']}", {"body": "an edited note", "base_version": 1}
    )
    assert edited.status_code == 200, edited.text
    assert redact(ada, round_, "proposal:r1").status_code == 200
    with round_.engine.connect() as conn:
        rewritten = {
            r.kind
            for r in conn.execute(select(t.event)).all()
            if isinstance((r.payload or {}).get("task"), dict)
            and isinstance(r.payload["task"].get("title"), dict)
        }
    assert rewritten == {"mentioned", "note_added", "note_edited"}
    readers: list[tuple[Any, str | None]] = [
        (round_.owner, "a secret"),
        (ada, "a secret"),  # an admin, and the redactor
        (round_.lead, None),  # an agent with admin trust
        (round_.member, None),
        (bo, None),
    ]
    for who, seen in readers:
        marks = _title_copies(who)
        assert {m["reason"] for m in marks} <= {seen}, who
        assert all(m["by"] == ada.id and m["at"] for m in marks), who
    for who in (round_.owner, ada, bo):  # each reads at least one copy
        assert _title_copies(who), who
    assert any(_title_copies(who) for who in (round_.lead, round_.member))  # an agent reads one
    for who in (round_.lead, round_.member, bo):
        listed = who.get("/projects/maintainer/maity/events?after=0&limit=200").text
        assert "a secret" not in listed


def test_a_mention_of_a_redacted_title_reaches_a_plain_member_without_the_reason(
    round_: Round, make_client: ClientFactory
) -> None:
    """§20.8: `mentioned` keeps a copy of the card's title; once redacted, the mentioned
    member reads its tombstone without the reason, in the event and in the bell."""
    with round_.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    bo = flow.human(make_client, round_.engine, "bo")
    factory.membership(round_.engine, project_id, "member", human_id=bo.id)
    [task_id] = report(round_, proposals=[decided(round_.owner)]).json()["tasks"]
    path = f"/projects/maintainer/maity/tasks/{task_id}"
    body = round_.owner.get(path).json()["body"] + "\n@bo"
    assert round_.owner.patch(path, {"body": body}).status_code == 200
    assert redact(round_.owner, round_, "proposal:r1").status_code == 200
    listed = bo.get("/projects/maintainer/maity/events?after=0&limit=200")
    [mentioned] = [e for e in listed.json()["items"] if e["kind"] == "mentioned"]
    title = mentioned["payload"]["task"]["title"]
    assert title["redacted"] is True and title["by"] == round_.owner.id
    assert title["reason"] is None and "a secret" not in listed.text
    owners = round_.owner.get("/projects/maintainer/maity/events?after=0&limit=200").json()
    copies = [e["payload"]["task"]["title"] for e in owners["items"] if e["kind"] == "mentioned"]
    assert all(c["reason"] == "a secret" for c in copies)  # empty when not in its audience
    bell = bo.get("/me/notifications")
    assert bell.status_code == 200, bell.text
    assert "mention" in [i["kind"] for i in bell.json()["items"]]
    assert "a secret" not in bell.text and "'redacted'" not in bell.text
