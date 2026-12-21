"""Pins for the jour fixe rules that were written more than once across `jourfixe/`
(tsk-m8g17gh00mzh): the `jour_fixe_state` details per site, who reads a round, the owner-agent
test, the keepers, the open consent request, the request summary against the card body, and
a post's shape (docs/api.md §20.1-§20.9)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, insert, or_, select, update

from maity_hub import clock, listening
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.errors import ApiError
from maity_hub.jourfixe import choices, circle, series, triage
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_jour_fixe import BASE, ensure_series
from tests.test_jour_fixe_circle import Circle
from tests.test_jour_fixe_exchange import Round, rounds_path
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
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def round_(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> Round:
    return Round(owner, make_client, migrated, now)


@pytest.fixture
def owners_circle(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> Circle:
    return Circle(owner, make_client, migrated, now)


def _row(conn: Any, principal: str) -> Any:
    m = t.membership.c
    return conn.execute(
        select(t.membership).where(or_(m.agent_id == principal, m.human_id == principal))
    ).one()


def _mine(conn: Any, principal: str, bridged: bool = False) -> Membership:
    row = _row(conn, principal)
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    kind = "agent" if row.agent_id else "human"
    return Membership(project=project, row=row, kind=kind, bridged=bridged)


def _round_row(conn: Any, round_id: str) -> Any:
    return conn.execute(select(t.jour_fixe_round).where(t.jour_fixe_round.c.id == round_id)).one()


def _series_row(conn: Any, series_id: str) -> Any:
    return conn.execute(
        select(t.jour_fixe_series).where(t.jour_fixe_series.c.id == series_id)
    ).one()


def _details(response: Any) -> dict[str, Any]:
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "jour_fixe_state", error
    found: dict[str, Any] = error["details"]
    return found


# --- item 2: the `jour_fixe_state` 409, its details per site ----------------------------------


def test_the_answer_window_refusal_names_the_status_only(round_: Round) -> None:
    """`answers.submit` and `answers.withdraw` name `status` and no `step` (the docs row names
    `details.step` too: an open point, not changed here)."""
    status = round_.get()["status"]
    late = round_.member.post(rounds_path(round_.id, "/answers"), {"went_badly": "again"})
    assert _details(late) == {"status": status}
    gone = round_.member.delete(rounds_path(round_.id, "/answers/mine"))
    assert _details(gone) == {"status": status}


def test_the_exchange_refusals_name_the_status_and_the_step(round_: Round) -> None:
    assert round_.statement().status_code == 201
    status = round_.get()["status"]
    assert _details(round_.statement()) == {"status": status, "step": "statement"}
    assert round_.post(round_.lead, "response").status_code == 201
    assert _details(round_.post(round_.lead, "response")) == {
        "status": status,
        "step": "response",
    }
    early = round_.post(round_.member, "reply", in_reply_to=["p1"])
    assert _details(early) == {"status": status, "step": "response"}
    reason = {"reason": "one more"}
    assert round_.lead.post(rounds_path(round_.id, "/steps"), reason).status_code == 201
    pending = round_.lead.post(rounds_path(round_.id, "/steps"), reason)
    assert _details(pending) == {"status": status, "step": "response"}


def test_an_early_report_names_no_step(round_: Round) -> None:
    status = round_.get()["status"]
    assert _details(report(round_)) == {"status": status, "step": None}


def test_a_series_whose_owner_left_starts_no_round(owners_circle: Circle) -> None:
    with owners_circle.engine.begin() as conn:
        conn.execute(
            update(t.jour_fixe_round)
            .where(t.jour_fixe_round.c.id == owners_circle.id)
            .values(status="reported")
        )
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == owners_circle.friend.id)
            .values(active=None, removed_at=clock.now())
        )
    started = owners_circle.lead.post(
        f"{BASE}/jour-fixe/series/{owners_circle.series}/rounds", {"reason": "again"}
    )
    assert _details(started) == {"reason": "circle_owner_gone"}


# --- item 3: who reads a round, and the owner-agent test ---------------------------------------


def _moderate(engine: Engine, round_id: str, series_id: str, agent_id: str) -> None:
    """Make another human's agent the round's moderator, holding the series' right."""
    with engine.begin() as conn:
        member = _row(conn, agent_id)
        conn.execute(
            insert(t.jour_fixe_moderator).values(
                series_id=series_id,
                membership_id=member.id,
                state="active",
                granted_by=agent_id,
                granted_at=clock.now(),
                owner_consent=True,
                keeper_consent=True,
            )
        )
        conn.execute(
            update(t.jour_fixe_round)
            .where(t.jour_fixe_round.c.id == round_id)
            .values(moderator={"member_id": agent_id})
        )


def _reads(engine: Engine, round_id: str, principal: str, bridged: bool = False) -> bool:
    with engine.connect() as conn:
        round_row = _round_row(conn, round_id)
        by_caller = circle.reads(conn, round_row, _mine(conn, principal, bridged))
        by_row = circle.reads_member(conn, round_row, _row(conn, principal))
    assert by_caller == by_row, principal
    return by_caller


def test_reads_and_reads_member_agree_on_an_owners_round(
    owners_circle: Circle, make_client: ClientFactory
) -> None:
    c = owners_circle
    other = flow.agent(make_client, c.owner)  # another human's agent in the project
    assert _reads(c.engine, c.id, c.friend.id)
    assert _reads(c.engine, c.id, c.lead.id)
    assert _reads(c.engine, c.id, c.worker.id)
    assert _reads(c.engine, c.id, c.worker.id, bridged=True)
    assert not _reads(c.engine, c.id, c.owner.id)
    assert not _reads(c.engine, c.id, other.id)
    _moderate(c.engine, c.id, c.series, other.id)
    assert _reads(c.engine, c.id, other.id)  # the moderator, while it holds the right
    with c.engine.begin() as conn:
        conn.execute(
            update(t.jour_fixe_moderator)
            .where(t.jour_fixe_moderator.c.membership_id == _row(conn, other.id).id)
            .values(state="ended")
        )
    assert not _reads(c.engine, c.id, other.id)  # the right ended
    assert _reads(c.engine, c.id, c.worker.id)  # the owner's agents still read


def test_every_member_reads_a_round_of_another_series(round_: Round) -> None:
    for who in (round_.owner, round_.lead, round_.member):
        assert _reads(round_.engine, round_.id, who.id)


def test_the_owner_agent_test_for_one_member(
    owners_circle: Circle, make_client: ClientFactory
) -> None:
    """`series.sight`, `choices.target`, `choices.reads_rounds` and `triage.may_decide` ask
    whether one member is the owner's agent."""
    c = owners_circle
    other = flow.agent(make_client, c.owner)
    with c.engine.begin() as conn:  # an admin agent too, so only its owner tells it apart
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == other.id).values(trust="admin")
        )
    with c.engine.connect() as conn:
        series_row = _series_row(conn, c.series)
        round_row = _round_row(conn, c.id)
        assert series.sight(conn, series_row, _mine(conn, c.worker.id)) == "full"
        assert series.sight(conn, series_row, _mine(conn, other.id)) != "full"
        friend = _mine(conn, c.friend.id)
        assert choices.target(conn, friend, c.worker.id).agent_id == c.worker.id
        for mine, member in ((friend, other.id), (_mine(conn, c.owner.id), c.worker.id)):
            with pytest.raises(ApiError) as refused:
                choices.target(conn, mine, member)
            assert refused.value.details == {"reason": "not_own"}
        assert choices.reads_rounds(conn, series_row, _row(conn, c.worker.id))
        assert not choices.reads_rounds(conn, series_row, _row(conn, other.id))
        assert triage.may_decide(conn, round_row, _mine(conn, c.lead.id))
        assert not triage.may_decide(conn, round_row, _mine(conn, c.worker.id))  # no admin
        assert not triage.may_decide(conn, round_row, _mine(conn, other.id))  # not the owner's


# --- item 4: the keepers ----------------------------------------------------------------------


def test_the_keepers_of_an_owners_series(owners_circle: Circle) -> None:
    c = owners_circle
    with c.engine.connect() as conn:
        series_row = _series_row(conn, c.series)
        assert series.keeper_tokens(conn, series_row) == [f"member:{c.friend.id}"]
        assert [r.human_id for r in choices.recipients(conn, series_row)] == [c.friend.id]
        assert [r.human_id for r in series.keepers(conn, series_row)] == [c.friend.id]
        assert f"member:{c.owner.id}" in series.seen_by(conn, series_row)  # an admin
    with c.engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == c.friend.id)
            .values(active=None, removed_at=clock.now())
        )
    with c.engine.connect() as conn:
        series_row = _series_row(conn, c.series)
        # As today: the tokens still name the owner who left, the keeper rows do not.
        assert series.keeper_tokens(conn, series_row) == [f"member:{c.friend.id}"]
        assert choices.recipients(conn, series_row) == []
        assert series.keepers(conn, series_row) == []


def test_the_keepers_of_another_series_are_the_humans_with_project_admin(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    admin = flow.human(make_client, migrated, "second")
    factory.membership(migrated, project_id, "admin", human_id=admin.id)
    member = flow.human(make_client, migrated, "plain")
    factory.membership(migrated, project_id, "member", human_id=member.id)
    flow.agent(make_client, owner, role="admin")  # an agent is never a keeper
    sid = ensure_series(owner)
    with migrated.connect() as conn:
        series_row = _series_row(conn, sid)
        tokens = series.keeper_tokens(conn, series_row)
        keepers = [r.human_id for r in choices.recipients(conn, series_row)]
        rows = [r.human_id for r in series.keepers(conn, series_row)]
    assert sorted(tokens) == sorted([f"member:{owner.id}", f"member:{admin.id}"])
    assert sorted(keepers) == sorted(rows) == sorted([owner.id, admin.id])


# --- item 6: is a consent request still open ---------------------------------------------------


def _grant(who: flow.Human, sid: str, member_id: str, key: str | None = None) -> Any:
    headers = {"X-CSRF-Token": who.csrf, **({"Idempotency-Key": key} if key else {})}
    return who.client.post(
        f"/api/v1{BASE}/jour-fixe/series/{sid}/moderators",
        json={"member_id": member_id, "reason": "t"},
        headers=headers,
    )


def _status(engine: Engine, request_id: str) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                select(t.request.c.status).where(t.request.c.id == request_id)
            ).scalar_one()
        )


def _friend(make_client: ClientFactory, engine: Engine) -> flow.Human:
    with engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    friend = flow.human(make_client, engine, "friend")
    factory.membership(engine, project_id, "member", human_id=friend.id)
    return friend


def test_a_replayed_grant_names_only_its_requests_still_open(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    agent = flow.agent(make_client, friend)
    sid = ensure_series(owner)
    first = _grant(owner, sid, agent.id, key="jf-rules-open-key-1")
    assert first.status_code == 202, first.text
    [asked] = first.json()["requests"]
    assert _grant(friend, sid, agent.id).status_code == 201  # the missing side: withdrawn
    assert _status(migrated, asked) == "withdrawn"
    replayed = _grant(owner, sid, agent.id, key="jf-rules-open-key-1")
    assert replayed.status_code == 202, replayed.text
    assert replayed.json()["requests"] == []


def test_a_no_withdraws_the_grants_other_request_still_open(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    agent = flow.agent(make_client, friend)
    sid = ensure_series(owner)
    [owner_side] = _grant(owner, sid, agent.id).json()["requests"]
    with migrated.begin() as conn:  # the keeper's consent gone, as an upgrade can leave it
        conn.execute(update(t.jour_fixe_moderator).values(keeper_consent=False))
    both = _grant(friend, sid, agent.id)
    assert both.status_code == 202, both.text
    [keeper_side] = [r for r in both.json()["requests"] if r != owner_side]
    assert both.json()["requests"] == [owner_side, keeper_side]
    no = owner.post(f"{BASE}/requests/{keeper_side}/answer", {"reply_id": "no"})
    assert no.status_code == 200, no.text
    assert _status(migrated, owner_side) == "withdrawn"
    with migrated.connect() as conn:
        assert conn.execute(select(t.jour_fixe_moderator)).all() == []


# --- item 7: the request summary is the card body ---------------------------------------------


@pytest.fixture
def reporting(round_: Round) -> Round:
    assert round_.statement().status_code == 201
    round_.tick()
    assert round_.get()["status"] == "reporting"
    return round_


def test_the_request_summary_and_the_card_body_are_one_text(reporting: Round) -> None:
    bare = {**TO_OWNER, "title": "Bare", "reason": None, "statement_proposal_id": None}
    done = report(reporting, proposals=[decided(reporting.owner), TO_OWNER, bare])
    assert done.status_code == 200, done.text
    body = done.json()
    with reporting.engine.connect() as conn:
        round_row = _round_row(conn, reporting.id)
        proposals = {p["title"]: p for p in round_row.report["proposals"]}
        summaries = {
            r.title: r.summary
            for r in conn.execute(select(t.request).where(t.request.c.id.in_(body["requests"])))
        }
        [card] = conn.execute(select(t.card).where(t.card.c.id.in_(body["tasks"]))).all()
    line = f"From the jour fixe of {triage._day(round_row).isoformat()} (round {reporting.id})."
    assert summaries["Cache the venv"] == f"minutes per run\n\n{line}"
    assert summaries["Bare"] == line
    for title, summary in summaries.items():
        assert summary == triage.card_body(round_row, proposals[title])
    assert card.body == triage.card_body(round_row, proposals[card.title])


# --- item 8: a post's shape -------------------------------------------------------------------

POST_KEYS = {
    "id",
    "step",
    "topic_id",
    "by",
    "to",
    "in_reply_to",
    "body",
    "message_seq",
    "redaction",
}


def test_a_post_shows_these_fields(round_: Round) -> None:
    assert round_.statement().status_code == 201
    made = round_.post(round_.lead, "response", to=[round_.member.id])
    assert made.status_code == 201, made.text
    assert set(made.json()) == POST_KEYS
    [shown] = round_.get()["posts"]
    assert set(shown) == POST_KEYS and shown["step"] == "response"


def test_a_post_stored_with_kind_reads_as_one_without(round_: Round) -> None:
    """Posts stored before `kind` was dropped still carry it; no view shows it."""
    assert round_.statement().status_code == 201
    assert round_.post(round_.lead, "response").status_code == 201
    with round_.engine.begin() as conn:
        [stored] = _round_row(conn, round_.id).posts
        assert "kind" not in stored
        conn.execute(
            update(t.jour_fixe_round)
            .where(t.jour_fixe_round.c.id == round_.id)
            .values(posts=[{**stored, "kind": stored["step"]}])
        )
    [shown] = round_.get()["posts"]
    assert set(shown) == POST_KEYS
