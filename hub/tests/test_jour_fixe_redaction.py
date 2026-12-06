"""docs/api.md §20.8: redaction in a round, and every copy it reaches."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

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
            if r.kind == kind
            and r.subject_id == task_id
            and "redacted" in str(r.payload)
            and not r.redacted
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
