"""docs/api.md §6.36, "The vendor" (tsk-p85rd2zkfc9a, part 2 of the review requirement): every
review result is stamped when it is written, `review_stamp` beside `review`, from the sending
session's model, else the model the reviewer declares in `review.model`, else the session's
harness; `review.model` is required where no session model is read while the project asks for
approvals, and refused from a human. The author kept with a card's report (§6.36, "What
counts") is written beside it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import rules
from maity_hub import tables as t
from maity_hub.routes.tasks import _report_author
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_bridge_calls import Calls, _pair
from tests.test_review_result import fields, post, review
from tests.test_tasks import _report, task

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


def _approvals(owner: flow.Human, n: int) -> None:
    done = owner.patch(PROJECT, {"policy": {"review_approvals": n}, "reason": "review rule"})
    assert done.status_code == 200, done.text


def _stamp(sent: Any) -> Any:
    assert sent.status_code == 201, sent.text
    return sent.json()["payload"]["review_stamp"]


def _reviewer(make_client: ClientFactory, owner: flow.Human, **session: Any) -> flow.Agent:
    agent = flow.agent(make_client, owner, role="reviewer")
    if session:
        resumed = agent.resume(**session)
        assert resumed.status_code == 200, resumed.text
    return agent


def _messages(owner: flow.Human) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = owner.get(f"{PROJECT}/messages").json()["items"]
    return found


def _count(engine: Engine) -> int:
    with engine.connect() as conn:
        return len(conn.execute(select(t.event.c.seq).where(t.event.c.kind == "message")).all())


# --- the stamp -------------------------------------------------------------------------------


def test_the_sessions_model_is_the_source(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = _reviewer(make_client, owner, model="gpt-5", harness="opencode")
    assert _stamp(post(agent, review())) == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "session",
        "from_harness": False,
    }


def test_a_declared_model_beside_the_sessions_is_stored_and_counts_for_nothing(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = _reviewer(make_client, owner, model="gpt-5")
    _approvals(owner, 2)
    sent = post(agent, review(model="gemini-3-pro"))
    assert _stamp(sent) == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "session",
        "from_harness": False,
    }
    assert sent.json()["payload"]["review"] == review(model="gemini-3-pro")


def test_without_a_model_the_harness_decides(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = _reviewer(make_client, owner, harness="Codex")
    assert _stamp(post(agent, review())) == {
        "vendor": "openai",
        "kind": "own",
        "model_source": None,
        "from_harness": True,
    }
    # a session model the list does not place: the harness too, the source still named
    other = _reviewer(make_client, owner, model="llama-3", harness="codex")
    assert _stamp(post(other, review())) == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "session",
        "from_harness": True,
    }


def test_review_model_is_required_without_a_session_model_while_approvals_are_asked(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = _reviewer(make_client, owner, harness="claude-code")
    # at 0 it may be left out: stamped from the harness, the result written
    assert _stamp(post(agent, review()))["vendor"] == "anthropic"
    _approvals(owner, 1)
    before = _count(migrated)
    refused = post(agent, review())
    assert fields(refused) == {"review.model": "required"}
    assert refused.json()["error"]["message"] == (
        "this session reports no model: name the model that reviewed in review.model"
    )
    assert _count(migrated) == before  # nothing of the refused result is stored
    sent = post(agent, review(model="gpt-5"))
    assert _stamp(sent) == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "declared",
        "from_harness": False,
    }
    assert sent.json()["payload"]["review"]["model"] == "gpt-5"
    # a declared model the list does not place: the session's harness decides
    assert _stamp(post(agent, review(model="llama-3"))) == {
        "vendor": "anthropic",
        "kind": "own",
        "model_source": "declared",
        "from_harness": True,
    }


def test_an_agent_with_a_session_model_needs_none(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = _reviewer(make_client, owner, model="claude-opus-5")
    _approvals(owner, 3)
    assert _stamp(post(agent, review()))["vendor"] == "anthropic"


def test_a_human_names_no_model_and_is_stamped_human(owner: flow.Human, migrated: Engine) -> None:
    before = _count(migrated)
    assert fields(post(owner, review(model="gpt-5"))) == {"review.model": "not_allowed"}
    assert _count(migrated) == before
    _approvals(owner, 1)
    assert _stamp(post(owner, review())) == {
        "vendor": "human",
        "kind": "human",
        "model_source": None,
        "from_harness": False,
    }


def test_a_bridge_names_the_model_and_its_own_session_is_never_read(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The bridge's session reports a model and a harness (the factory's); neither is read."""
    served, bridge, _ = _pair(migrated, owner)
    calls = Calls(make_client(), bridge)
    body = {"kind": "message", "type": "review_result", "to": "all", "body": "Approved."}

    def send(value: dict[str, Any]) -> Any:
        return calls.post(f"{PROJECT}/events", {**body, "review": value}, served.agent_id)

    assert _stamp(send(review())) == {
        "vendor": None,
        "kind": "own",
        "model_source": None,
        "from_harness": False,
    }
    assert _stamp(send(review(model="gpt-5"))) == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "declared",
        "from_harness": False,
    }
    # placed by the declared model alone: no harness to fall back on
    assert _stamp(send(review(model="llama-3")))["vendor"] is None
    _approvals(owner, 1)
    assert fields(send(review())) == {"review.model": "required"}
    # the bridge for itself is an agent with a session model: nothing required
    own = calls.post(f"{PROJECT}/events", {**body, "review": review()})
    assert _stamp(own) == {
        "vendor": "anthropic",
        "kind": "own",
        "model_source": "session",
        "from_harness": False,
    }


BLANK = "   "


def test_a_blank_declared_model_counts_as_none(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.36, "The vendor": a model that is blank counts as none, for `required` and for the
    stamp's source; `review` still carries it as given. An empty one is no text (`format`)."""
    agent = _reviewer(make_client, owner, harness="claude-code")
    sent = post(agent, review(model=BLANK))
    assert _stamp(sent) == {
        "vendor": "anthropic",
        "kind": "own",
        "model_source": None,
        "from_harness": True,
    }
    assert sent.json()["payload"]["review"]["model"] == BLANK
    assert fields(post(agent, review(model=""))) == {"review.model": "format"}
    _approvals(owner, 1)
    before = _count(migrated)
    assert fields(post(agent, review(model=BLANK))) == {"review.model": "required"}
    assert fields(post(agent, review(model=""))) == {"review.model": "format"}
    assert _count(migrated) == before
    # nonblank text around which blanks stand is a declaration, stored as given
    padded = post(agent, review(model=" gpt-5 "))
    assert _stamp(padded) == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "declared",
        "from_harness": False,
    }
    assert padded.json()["payload"]["review"]["model"] == " gpt-5 "


def test_a_blank_model_from_a_bridge_counts_as_none(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    served, bridge, _ = _pair(migrated, owner)
    calls = Calls(make_client(), bridge)
    body = {"kind": "message", "type": "review_result", "to": "all", "body": "Approved."}

    def send(value: dict[str, Any]) -> Any:
        return calls.post(f"{PROJECT}/events", {**body, "review": value}, served.agent_id)

    assert _stamp(send(review(model=BLANK))) == {
        "vendor": None,
        "kind": "own",
        "model_source": None,
        "from_harness": False,
    }
    _approvals(owner, 1)
    assert fields(send(review(model=BLANK))) == {"review.model": "required"}
    assert fields(send(review(model=""))) == {"review.model": "format"}


def test_an_outside_agent_is_stamped_outside(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3 "Own approvals": an agent whose owner holds no membership is an outside agent;
    its kind is stamped as it stood, for display only."""
    stranger = factory.human(migrated, "stranger")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    agent = factory.agent(migrated, project_id, stranger, "reviewer")
    calls = Calls(make_client(), agent)
    body = {"kind": "message", "type": "review_result", "to": "all", "body": "Approved."}
    sent = calls.post(f"{PROJECT}/events", {**body, "review": review()})
    assert _stamp(sent) == {
        "vendor": "anthropic",
        "kind": "outside",
        "model_source": "session",
        "from_harness": False,
    }


def test_a_later_resume_moves_no_stamp(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = _reviewer(make_client, owner, model="gpt-5")
    seq = post(agent, review()).json()["seq"]
    assert agent.resume(model="claude-opus-5").status_code == 200
    again = owner.get(f"{PROJECT}/events/{seq}").json()["payload"]["review_stamp"]
    assert again["vendor"] == "openai" and again["model_source"] == "session"
    # a second result of the same member is stamped afresh
    assert _stamp(post(agent, review()))["vendor"] == "anthropic"


def test_the_stamp_is_served_wherever_the_message_is(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = _reviewer(make_client, owner, model="gpt-5")
    sent = post(agent, review())
    stamp = _stamp(sent)
    seq = sent.json()["seq"]
    feed = owner.get(f"{PROJECT}/events").json()["items"]
    assert [e["payload"]["review_stamp"] for e in feed if e["seq"] == seq] == [stamp]
    assert owner.get(f"{PROJECT}/events/{seq}").json()["payload"]["review_stamp"] == stamp
    packet = agent.resume(model="gpt-5", cursor=0).json()
    assert [e["payload"]["review_stamp"] for e in packet["events"]["items"] if e["seq"] == seq] == [
        stamp
    ]
    assert post(owner, type="notice").status_code == 201
    notice, item = _messages(owner)
    assert item["review_stamp"] == stamp
    assert notice["type"] == "notice" and notice["review_stamp"] is None
    done = owner.post(f"{PROJECT}/events/{seq}/redact", {"reason": "typo"})
    assert done.status_code == 200, done.text
    tomb = [i for i in _messages(owner) if i["seq"] == seq]
    assert tomb[0]["redacted"] is True and tomb[0]["review_stamp"] is None


@pytest.mark.parametrize(
    ("model", "reason"),
    [
        (None, "format"),
        ("", "format"),
        (5, "format"),
        ("m" * 65, "too_long"),
        ("two\nlines", "format"),
    ],
)
def test_a_malformed_review_model_names_its_field(
    owner: flow.Human, make_client: ClientFactory, model: Any, reason: str
) -> None:
    agent = _reviewer(make_client, owner, model="gpt-5")
    assert fields(post(agent, review(model=model))) == {"review.model": reason}


def test_review_model_takes_64_characters(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = _reviewer(make_client, owner)
    sent = post(agent, review(model="ü" * 64))
    assert sent.status_code == 201, sent.text
    assert sent.json()["payload"]["review"]["model"] == "ü" * 64


# --- the rules text --------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["coder", "reviewer"])
def test_the_rules_name_review_model_while_approvals_are_asked(role: str) -> None:
    """§6.36, "The rules text", the lead's ruling 5 on part 2: the sentence comes with the
    refusal, among the policy's sentences, for every member, while `review_approvals` > 0."""
    project = factory.rules_project()
    project.review_approvals = 0
    assert rules.REVIEW_MODEL not in rules.generate(project, "member", role, "the owner")
    project.review_approvals = 2
    text = rules.generate(project, "member", role, "the owner")
    assert f"- {rules.REVIEW_MODEL}" in text
    assert text.index("## Policy") < text.index(rules.REVIEW_MODEL) < text.index("## Your role")
    for kept in ("no model", "bridge", "`review.model`", "refuses"):
        assert kept in rules.REVIEW_MODEL


def test_the_sentence_is_part_of_the_hubs_own_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """A change of it moves every project's rules version once (`sync_text`, §6.9)."""
    digest = rules.text_digest()
    monkeypatch.setattr(rules, "REVIEW_MODEL", rules.REVIEW_MODEL + " Changed.")
    assert rules.text_digest() != digest


# --- the author kept with the report ---------------------------------------------------------


def _author(engine: Engine, card_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.card.c.report_author).where(t.card.c.id == card_id)
        ).scalar_one()


def test_the_holding_agent_is_the_author_with_its_sessions_vendor(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    assert agent.resume(model="gpt-5", harness="claude-code").status_code == 200
    card = task(owner)
    assert agent.post(f"{PROJECT}/tasks/{card['id']}/claim", {}).status_code == 200
    reported = agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report())
    assert reported.status_code == 200, reported.text
    assert _author(migrated, card["id"]) == {
        "member_id": agent.id,
        "instance": agent.instance,
        "vendor": "openai",
    }
    # each report writes it anew, from the session then
    assert agent.resume(harness="codex").status_code == 200
    again = agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report(summary="Again."))
    assert again.status_code == 200, again.text
    assert _author(migrated, card["id"])["vendor"] == "openai"
    assert "report_author" not in owner.get(f"{PROJECT}/tasks/{card['id']}").json()


def test_a_human_holder_is_the_author_with_vendor_human(
    owner: flow.Human, migrated: Engine
) -> None:
    card = task(owner)
    assert owner.post(f"{PROJECT}/tasks/{card['id']}/claim", {}).status_code == 200
    reported = owner.post(f"{PROJECT}/tasks/{card['id']}/report", _report())
    assert reported.status_code == 200, reported.text
    assert _author(migrated, card["id"]) == {
        "member_id": owner.id,
        "instance": None,
        "vendor": "human",
    }


def test_a_bridged_report_keeps_no_vendor(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    served, bridge, _ = _pair(migrated, owner)
    calls = Calls(make_client(), bridge)
    card = task(owner)
    claimed = calls.post(f"{PROJECT}/tasks/{card['id']}/claim", {}, served.agent_id)
    assert claimed.status_code == 200, claimed.text
    reported = calls.post(f"{PROJECT}/tasks/{card['id']}/report", _report(), served.agent_id)
    assert reported.status_code == 200, reported.text
    assert _author(migrated, card["id"]) == {
        "member_id": served.agent_id,
        "instance": None,
        "vendor": None,
    }


def _mine(id_: int, kind: str, principal: str, **more: Any) -> Any:
    values = {"instance": None, "bridged": False, **more}
    return SimpleNamespace(id=id_, kind=kind, principal_id=principal, **values)


def _card(**more: Any) -> Any:
    values = {"claim_holder": None, "claim_instance": None, "claim_session_id": None}
    return SimpleNamespace(**{**values, **more})


def test_on_a_card_nobody_holds_the_filer_is_the_author(migrated: Engine) -> None:
    caller = SimpleNamespace(model="o3", harness=None)
    with migrated.connect() as conn:
        agent = _mine(7, "agent", "agt-filer", instance="inst")
        assert _report_author(conn, _card(), agent, caller) == {
            "member_id": "agt-filer",
            "instance": "inst",
            "vendor": "openai",
        }
        human = _mine(8, "human", "hum-filer")
        assert _report_author(conn, _card(), human, caller)["vendor"] == "human"
        bridged = _mine(9, "agent", "agt-served", bridged=True)
        assert _report_author(conn, _card(), bridged, caller)["vendor"] is None


def test_another_holder_is_the_author_read_from_its_claims_session(
    owner: flow.Human, migrated: Engine
) -> None:
    """A done card's refresh by its reporter while another instance holds it: the holder is the
    author, and its vendor is read from the session it holds the claim with."""
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    holder = factory.agent(migrated, project_id, owner.id, "coder", instance="hold")
    with migrated.connect() as conn:
        row = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == holder.agent_id)
        ).scalar_one()
        session = conn.execute(
            select(t.agent_session.c.id).where(
                t.agent_session.c.credential_id == holder.credential_id
            )
        ).scalar_one()
        caller = SimpleNamespace(model="gpt-5", harness=None)
        filer = _mine(row + 100, "agent", "agt-filer", instance="file")
        card = _card(claim_holder=row, claim_instance="hold", claim_session_id=session)
        # the factory's session reports a model of the `claude-` family
        assert _report_author(conn, card, filer, caller) == {
            "member_id": holder.agent_id,
            "instance": "hold",
            "vendor": "anthropic",
        }
        # a claim that names no instance has no session to read
        unnamed = _card(claim_holder=row, claim_session_id=session)
        assert _report_author(conn, unnamed, filer, caller)["vendor"] is None
