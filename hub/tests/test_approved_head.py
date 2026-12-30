"""docs/api.md §2.3 "Approved head", §6.1 `head_approvals`, §11.7: the policy field, off by
default, and `GET …/pulls/{number}/approved-head`, which answers from the cards, the review
results and the hub's stored read of the pull request (tsk-mnkb8rrg6a6a, part 1). The refusal
of a move to `done` under the field is tested in `test_done_head_refusal.py`."""

from __future__ import annotations

import re
from typing import Any, cast

import pytest
from sqlalchemy import Connection, Engine, delete, func, insert, select, update

from maity_hub import approved_head, cards, clock
from maity_hub import tables as t
from maity_hub.approved_head import Approval
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_probe import SHA, _report

PROJECT = "/projects/maintainer/maity"
OLD = "a" * 40
NEW = "b" * 40
CITE = {"path": "docs/api.md", "line": 1, "quote": "x"}


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _policy(owner: flow.Human, **policy: Any) -> Any:
    return owner.patch(PROJECT, {"policy": policy, "reason": "approved heads"})


def _needs(owner: flow.Human, count: int) -> None:
    done = _policy(owner, head_approvals=count)
    assert done.status_code == 200, done.text


def _card(owner: flow.Human) -> str:
    card: str = owner.post(f"{PROJECT}/tasks", {"title": "A card"}).json()["id"]
    return card


def _reported(who: Any, card_id: str, **report: Any) -> None:
    assert who.post(f"{PROJECT}/tasks/{card_id}/claim", {}).status_code == 200
    stored = who.post(f"{PROJECT}/tasks/{card_id}/report", _report(**report))
    assert stored.status_code == 200, stored.text


def _review(
    who: Any, card_id: str | None, verdict: str = "approve", head: str = SHA, subject: str = "#7"
) -> int:
    body: dict[str, Any] = {
        "kind": "message",
        "type": "review_result",
        "to": "all",
        "body": "Reviewed.",
        "review": {"subject": subject, "head": head, "verdict": verdict, "cites": [CITE]},
    }
    if card_id is not None:
        body["task_id"] = card_id
    sent = who.post(f"{PROJECT}/events", body)
    assert sent.status_code == 201, sent.text
    return int(sent.json()["seq"])


def _observe(
    engine: Engine,
    state: str | None = "open",
    head: str | None = SHA,
    number: int = 7,
    names: tuple[str, ...] = (),
    found: bool = True,
) -> None:
    """The probe's stored read of pull request `number` (`forge_observation`), as the probe
    writes it: its state, its head and the cards its title or body names."""
    with engine.begin() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
        o = t.forge_observation.c
        conn.execute(
            delete(t.forge_observation).where(
                o.project_id == project_id, o.kind == "pr", o.ref == str(number)
            )
        )
        data: dict[str, Any] = {"number": number, "found": found}
        if found:
            data |= {"state": state, "head_sha": head, "card_ids": [c.lower() for c in names]}
        conn.execute(
            insert(t.forge_observation).values(
                project_id=project_id,
                kind="pr",
                ref=str(number),
                observed_at=clock.now(),
                data=data,
            )
        )


# What the cli's merge command holds every `200` of the read to (cli/src/maity/approvedhead.py,
# `_valid`; to become §11.7 text, req-eqtzb8wmk23v: not contract text yet). Written from the
# words of that request's paragraph, quoted below, and from nothing else: not from
# `approved_head.py`, whose answers it judges, and not from the cli (another package, not
# imported here). A hub change that leaves it fails here, in every test that reads the route
# and in the generated answers below, before a published cli refuses the answer.
NINE = (
    "pr", "card", "report_head", "observed", "needed", "counted", "approved_head", "approvals",
    "reason",
)  # fmt: skip
FOUR = ("by", "kind", "head", "seq")  # "each entry of `approvals` has `by`, `kind`, `head`, `seq`"
THREE = ("open", "merged", "closed")  # "one of exactly three states"
A_HEAD = re.compile(r"[0-9a-f]{40}")  # "a head (40 lowercase hex)"
A_REPORT_HEAD = re.compile(r"[0-9a-f]{7,64}")  # "7 to 64 lowercase hex characters"
# "`tsk-`, `rel-` or `ctr-` followed by lowercase letters and digits"
A_CARD = re.compile(r"(?:tsk|rel|ctr)-[0-9a-z]+")
# "`agt-` followed by lowercase letters and digits ... `hum-` likewise; there is no other kind"
A_MEMBER = {"agent": re.compile(r"agt-[0-9a-z]+"), "human": re.compile(r"hum-[0-9a-z]+")}


def _follows(body: dict[str, Any]) -> tuple[tuple[str | None, ...], str | None, int, bool]:
    """How `reason`, `approved_head` and `counted` follow from the answer's own `needed`,
    `card`, `observed` and `approvals`, "in this order": the reasons allowed, the
    `approved_head`, `counted`, and whether `approvals` is `[]`."""
    needed, card, observed, listed = (
        body[key] for key in ("needed", "card", "observed", "approvals")
    )
    if needed == 0:
        return ("off",), None, 0, True
    if card is None:
        return ("no_card", "several_cards"), None, 0, True
    if observed is None:
        return ("not_observed",), None, 0, False
    entries: dict[str, list[int]] = {}
    for entry in listed:
        entries.setdefault(entry["head"], []).append(entry["seq"])
    enough = [head for head, seqs in entries.items() if len(seqs) >= needed]
    current = observed["head_sha"]
    if not enough:
        return ("not_approved",), None, len(entries.get(current, [])), False
    # "`observed.head_sha` when that head has at least `needed` entries and otherwise the head
    # with at least `needed` entries whose last entry has the highest `seq`".
    head = current if current in enough else max(enough, key=lambda one: entries[one][-1])
    return (None,), head, len(entries[head]), False


def _holds(body: dict[str, Any], number: int) -> None:
    """Every line of what the cli holds an answer to, one assertion each, on one answer for
    `number`."""
    # All nine keys, and `observed`, where it is an object, has `state` and `head_sha`.
    assert all(key in body for key in NINE), sorted(body)
    observed = body["observed"]
    assert observed is None or (
        isinstance(observed, dict) and {"state", "head_sha"} <= set(observed)
    )
    # `pr` is the number asked for, an integer from 1 to 2147483647; `needed` and `counted`
    # are integers from 0 to 2147483647.
    assert type(body["pr"]) is int and body["pr"] == number and 1 <= number <= 2147483647
    for count in ("needed", "counted"):
        assert type(body[count]) is int and 0 <= body[count] <= 2147483647, (count, body[count])
    # `card` is `null` or a card's id; `report_head` is `null` or 7 to 64 lowercase hex
    # characters, and `null` whenever `card` is.
    card, report_head = body["card"], body["report_head"]
    assert card is None or (isinstance(card, str) and A_CARD.fullmatch(card)), card
    assert report_head is None or (
        card is not None and isinstance(report_head, str) and A_REPORT_HEAD.fullmatch(report_head)
    ), (card, report_head)
    # `observed` is `null` or names one of exactly three states with a head.
    assert observed is None or (
        observed["state"] in THREE
        and isinstance(observed["head_sha"], str)
        and A_HEAD.fullmatch(observed["head_sha"])
    ), observed
    # Each entry of `approvals` has the four keys; the list names each member at most once,
    # oldest first: `seq` is an integer from 1 up, each above the one before it; `kind` goes
    # with the id in `by`; each `head` is a head.
    listed = body["approvals"]
    assert isinstance(listed, list)
    assert all(isinstance(entry, dict) and all(key in entry for key in FOUR) for entry in listed)
    members = [entry["by"] for entry in listed]
    assert len(set(members)) == len(members), members
    seqs = [entry["seq"] for entry in listed]
    assert all(type(seq) is int and seq >= 1 for seq in seqs), seqs
    assert all(before < after for before, after in zip(seqs, seqs[1:], strict=False)), seqs
    for entry in listed:
        assert entry["kind"] in A_MEMBER and isinstance(entry["by"], str), entry
        assert A_MEMBER[entry["kind"]].fullmatch(entry["by"]), entry
        assert isinstance(entry["head"], str) and A_HEAD.fullmatch(entry["head"]), entry
    # `reason`, `approved_head` and `counted` follow from the answer's own values.
    reasons, head, counted, none_listed = _follows(body)
    assert body["reason"] in reasons, (body["reason"], reasons)
    assert (body["approved_head"], body["counted"]) == (head, counted), body
    assert not (none_listed and listed), body


def _read(who: Any, number: Any = 7) -> dict[str, Any]:
    answer = who.get(f"{PROJECT}/pulls/{number}/approved-head")
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    _holds(body, int(number))
    return body


def _set(engine: Engine, card_id: str, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(**values))


def _owned_by(engine: Engine, agent: Any, human: flow.Human) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == agent.id)
            .values(owner_id=human.id)
        )


class Team:
    """A project that asks for two approvals, a card its holder reported with pull request 7
    on `SHA`, and two reviewing agents."""

    def __init__(self, owner: flow.Human, make_client: ClientFactory, needed: int = 2) -> None:
        self.owner = owner
        _needs(owner, needed)
        self.holder = flow.agent(make_client, owner)
        self.first = flow.agent(make_client, owner, role="reviewer")
        self.second = flow.agent(make_client, owner, role="reviewer")
        self.card = _card(owner)
        _reported(self.holder, self.card)


@pytest.fixture
def team(owner: flow.Human, make_client: ClientFactory) -> Team:
    return Team(owner, make_client)


# --- policy.head_approvals (§6.1) -------------------------------------------------------------


def test_a_new_project_serves_the_key_at_0_and_a_human_admin_sets_it(owner: flow.Human) -> None:
    """Every preset fills 0, the key is always served, and a human with `project:admin` sets
    it with a reason; a later preset change keeps it."""
    assert owner.get(PROJECT).json()["policy"]["head_approvals"] == 0
    done = _policy(owner, head_approvals=2)
    assert done.status_code == 200, done.text
    assert done.json()["policy"]["head_approvals"] == 2
    assert _policy(owner, preset="solo").json()["policy"]["head_approvals"] == 2
    assert _policy(owner, head_approvals=0).json()["policy"]["head_approvals"] == 0


def test_the_field_needs_a_reason_and_null_is_no_value(owner: flow.Human) -> None:
    bare = owner.patch(PROJECT, {"policy": {"head_approvals": 2}})
    assert bare.status_code == 400, bare.text
    assert bare.json()["error"]["details"]["fields"] == {"reason": "required"}
    null = _policy(owner, head_approvals=None)
    assert null.status_code == 400, null.text
    assert null.json()["error"]["details"]["fields"] == {"head_approvals": "out_of_range"}
    assert owner.get(PROJECT).json()["policy"]["head_approvals"] == 0  # nothing took effect


def test_a_refused_value_takes_nothing_of_the_call_with_it(owner: flow.Human) -> None:
    refused = _policy(owner, head_approvals=-1, own_approvals=3)
    assert refused.status_code == 400, refused.text
    assert owner.get(PROJECT).json()["policy"]["own_approvals"] == 1


def test_no_agent_sets_the_field_and_no_human_without_project_admin(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    by_agent = admin.patch(PROJECT, {"policy": {"head_approvals": 1}, "reason": "mine"})
    assert by_agent.status_code == 403, by_agent.text
    assert by_agent.json()["error"]["details"]["reason"] == "humans_only"
    member = flow.human(make_client, migrated, "member")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "coder", trust="member", human_id=member.id)
    by_member = member.patch(PROJECT, {"policy": {"head_approvals": 1}, "reason": "mine"})
    assert by_member.status_code == 403, by_member.text
    assert by_member.json()["error"]["details"]["scope"] == "project:admin"
    assert owner.get(PROJECT).json()["policy"]["head_approvals"] == 0


# --- the reasons, in their order (§11.7) ------------------------------------------------------


def test_off_answers_off_with_the_other_fields_as_they_stand(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The default: `needed` 0, no approved head, `approvals` empty and `counted` 0 whatever
    the reviews say; the card, its reported head and the stored read are filled."""
    team = Team(owner, make_client, needed=0)
    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated)
    assert _read(team.first) == {
        "pr": 7,
        "card": team.card,
        "report_head": SHA,
        "observed": {"state": "open", "head_sha": SHA},
        "needed": 0,
        "counted": 0,
        "approved_head": None,
        "approvals": [],
        "reason": "off",
    }


def test_a_number_no_card_names_answers_200_with_no_card(team: Team, migrated: Engine) -> None:
    _observe(migrated, number=8)
    assert _read(team.owner, 8) == {
        "pr": 8,
        "card": None,
        "report_head": None,
        "observed": {"state": "open", "head_sha": SHA},
        "needed": 2,
        "counted": 0,
        "approved_head": None,
        "approvals": [],
        "reason": "no_card",
    }


def test_two_cards_naming_the_pull_request_are_several_cards(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    other = _card(team.owner)
    _reported(flow.agent(make_client, team.owner), other)
    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated)
    body = _read(team.owner)
    assert (body["reason"], body["card"], body["report_head"]) == ("several_cards", None, None)
    assert (body["approvals"], body["counted"], body["approved_head"]) == ([], 0, None)


def test_a_cancelled_card_is_left_out(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    other = _card(team.owner)
    _reported(flow.agent(make_client, team.owner), other)
    _set(migrated, other, status="cancelled")
    _observe(migrated)
    body = _read(team.owner)
    assert (body["card"], body["reason"]) == (team.card, "not_approved")


def test_a_report_whose_pull_request_was_not_found_names_none(team: Team, migrated: Engine) -> None:
    with migrated.connect() as conn:
        report = conn.execute(select(t.card.c.report).where(t.card.c.id == team.card)).scalar_one()
    _set(migrated, team.card, report={**report, "pr_status": "unknown"})
    assert _read(team.owner)["reason"] == "no_card"


def test_without_a_stored_read_no_head_is_approved_whatever_the_approvals(team: Team) -> None:
    """`not_observed`: the approvals are listed as they count, `approved_head` is `null` and
    `counted` is 0, since nothing is observed."""
    first = _review(team.first, team.card)
    second = _review(team.second, team.card)
    body = _read(team.owner)
    assert body["observed"] is None
    assert (body["reason"], body["approved_head"], body["counted"]) == ("not_observed", None, 0)
    assert body["approvals"] == [
        {"by": team.first.id, "kind": "agent", "head": SHA, "seq": first},
        {"by": team.second.id, "kind": "agent", "head": SHA, "seq": second},
    ]
    assert (body["card"], body["report_head"]) == (team.card, SHA)


def test_a_read_that_says_the_forge_does_not_have_it_is_no_read(
    team: Team, migrated: Engine
) -> None:
    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated, found=False)
    body = _read(team.owner)
    assert (body["observed"], body["reason"]) == (None, "not_observed")


@pytest.mark.parametrize(("state", "head"), [("draft", SHA), ("open", "d91e294c"), ("open", None)])
def test_a_read_without_a_state_or_a_full_head_is_no_read(
    team: Team, migrated: Engine, state: str, head: str | None
) -> None:
    """A head is 40 hex, never a prefix (§2.3); a stored read without one names no head."""
    _observe(migrated, state=state, head=head)
    assert _read(team.owner)["reason"] == "not_observed"


def test_no_reviews_is_not_approved_with_nothing_counted(team: Team, migrated: Engine) -> None:
    _observe(migrated)
    body = _read(team.owner)
    assert (body["reason"], body["counted"], body["approvals"]) == ("not_approved", 0, [])
    assert (body["needed"], body["approved_head"]) == (2, None)


# --- an approved head (§2.3) ------------------------------------------------------------------


def test_two_members_approving_the_observed_head_make_it_the_approved_head(
    team: Team, migrated: Engine
) -> None:
    first = _review(team.first, team.card)
    second = _review(team.second, team.card)
    _observe(migrated)
    assert _read(team.holder) == {
        "pr": 7,
        "card": team.card,
        "report_head": SHA,
        "observed": {"state": "open", "head_sha": SHA},
        "needed": 2,
        "counted": 2,
        "approved_head": SHA,
        "approvals": [
            {"by": team.first.id, "kind": "agent", "head": SHA, "seq": first},
            {"by": team.second.id, "kind": "agent", "head": SHA, "seq": second},
        ],
        "reason": None,
    }


def test_one_approval_short_is_not_approved_with_the_count_on_the_observed_head(
    team: Team, migrated: Engine
) -> None:
    _review(team.first, team.card)
    _observe(migrated)
    body = _read(team.owner)
    assert (body["reason"], body["counted"], body["approved_head"]) == ("not_approved", 1, None)


def test_one_member_approving_twice_counts_once(team: Team, migrated: Engine) -> None:
    _review(team.first, team.card)
    again = _review(team.first, team.card)
    _observe(migrated)
    body = _read(team.owner)
    assert (body["reason"], body["counted"]) == ("not_approved", 1)
    assert [a["seq"] for a in body["approvals"]] == [again]  # the latest result of each member


def test_approvals_on_an_older_head_do_not_approve_the_new_one(
    team: Team, migrated: Engine
) -> None:
    """A new head has no approvals until each reviewer posts a result on it: one approval on
    the old head and one on the new one approve neither."""
    _review(team.first, team.card, head=OLD)
    _review(team.second, team.card, head=NEW)
    _observe(migrated, head=NEW)
    body = _read(team.owner)
    assert (body["reason"], body["counted"], body["approved_head"]) == ("not_approved", 1, None)
    assert [a["head"] for a in body["approvals"]] == [OLD, NEW]


def test_the_older_head_stays_the_approved_one_when_the_pull_request_moved_on(
    team: Team, migrated: Engine
) -> None:
    """An approval counts for the head it names: with both on the old head, that head is the
    card's approved head, and the observed one is not it."""
    _review(team.first, team.card, head=OLD)
    _review(team.second, team.card, head=OLD)
    _observe(migrated, head=NEW)
    body = _read(team.owner)
    assert (body["approved_head"], body["counted"], body["reason"]) == (OLD, 2, None)
    assert body["observed"]["head_sha"] == NEW


@pytest.mark.parametrize("verdict", ["changes", "comment"])
def test_another_verdict_does_not_count_and_a_later_one_withdraws_an_approve(
    team: Team, migrated: Engine, verdict: str
) -> None:
    _review(team.first, team.card)
    _review(team.second, team.card, verdict=verdict)
    _observe(migrated)
    assert _read(team.owner)["counted"] == 1
    _review(team.second, team.card)
    assert _read(team.owner)["approved_head"] == SHA
    _review(team.first, team.card, verdict=verdict)
    body = _read(team.owner)
    assert (body["reason"], body["counted"]) == ("not_approved", 1)
    assert [a["by"] for a in body["approvals"]] == [team.second.id]


def test_a_later_approve_on_another_head_moves_the_approval_there(
    team: Team, migrated: Engine
) -> None:
    _review(team.first, team.card, head=OLD)
    _review(team.second, team.card, head=OLD)
    moved = _review(team.first, team.card, head=NEW)
    _observe(migrated, head=NEW)
    body = _read(team.owner)
    assert (body["reason"], body["counted"]) == ("not_approved", 1)
    assert {"by": team.first.id, "kind": "agent", "head": NEW, "seq": moved} in body["approvals"]


def test_of_several_approved_heads_the_observed_one_else_the_newest_approval(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(owner, make_client, needed=1)
    _review(team.first, team.card, head=OLD)
    _review(team.second, team.card, head=NEW)
    _observe(migrated, head=OLD)
    assert _read(owner)["approved_head"] == OLD  # the observed one, though NEW's is newer
    _observe(migrated, head=SHA)
    body = _read(owner)
    assert (body["approved_head"], body["counted"]) == (NEW, 1)  # the highest seq


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_a_merged_or_closed_pull_request_is_answered_as_it_stands(
    team: Team, migrated: Engine, state: str
) -> None:
    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated, state=state)
    body = _read(team.owner)
    assert body["observed"] == {"state": state, "head_sha": SHA}
    assert (body["approved_head"], body["reason"]) == (SHA, None)


# --- who counts (§2.3, "Who is left out") ----------------------------------------------------


def test_the_holder_and_the_reporter_approve_nothing_on_their_own_card(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A reviewing agent that holds the card and reported it: its `approve` on its own card
    is not listed, and the same agent's on another card is."""
    _needs(owner, 1)
    worker = flow.agent(make_client, owner, role="reviewer")
    other = flow.agent(make_client, owner, role="reviewer")
    card = _card(owner)
    _reported(worker, card)
    _review(worker, card)
    _observe(migrated)
    body = _read(owner)
    assert (body["reason"], body["approvals"]) == ("not_approved", [])
    _review(other, card)
    assert [a["by"] for a in _read(owner)["approvals"]] == [other.id]
    # The reporter who no longer holds the card is still left out.
    _set(migrated, card, claim_holder=None)
    assert [a["by"] for a in _read(owner)["approvals"]] == [other.id]


def test_on_own_work_the_same_owners_other_agents_and_the_owner_count(
    team: Team, migrated: Engine
) -> None:
    """Every agent here belongs to the one owner, the holder too: the other agents count, and
    so does that owner, as a human of the project."""
    _review(team.first, team.card)
    human = _review(team.owner, team.card)
    _observe(migrated)
    body = _read(team.owner)
    assert (body["approved_head"], body["counted"]) == (SHA, 2)
    assert body["approvals"][1] == {"by": team.owner.id, "kind": "human", "head": SHA, "seq": human}


def test_on_outsiders_work_the_outsiders_side_counts_nothing(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    """The holder's profile now belongs to a human who is no member: outsiders' work. Another
    agent of that human is an outside agent and counts nothing; the project's own count."""
    stranger = flow.human(make_client, migrated, "stranger")
    sibling = flow.agent(make_client, team.owner, role="reviewer")
    _owned_by(migrated, team.holder, stranger)
    _owned_by(migrated, sibling, stranger)
    _review(sibling, team.card)
    _review(team.first, team.card)
    _observe(migrated)
    body = _read(team.owner)
    assert [a["by"] for a in body["approvals"]] == [team.first.id]
    assert (body["reason"], body["counted"]) == ("not_approved", 1)


def test_on_outsiders_work_the_workers_owner_and_that_owners_agents_are_left_out_too(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    """The holder joined while its owner was no member (`joined_outside`), so the card is
    outsiders' work though that owner is a reviewing member now: the owner and the owner's
    other agent count nothing, as for own approvals. Without the mark the card is the
    project's own work, and both count."""
    member = flow.human(make_client, migrated, "member")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "reviewer", trust="member", human_id=member.id)
    _owned_by(migrated, team.holder, member)
    _owned_by(migrated, team.second, member)

    def mark(joined_outside: bool) -> None:
        with migrated.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == team.holder.id)
                .values(joined_outside=joined_outside)
            )

    mark(True)
    _review(team.second, team.card)
    _review(member, team.card)
    _review(team.first, team.card)
    _observe(migrated)
    body = _read(team.owner)
    assert ([a["by"] for a in body["approvals"]], body["reason"]) == (
        [team.first.id],
        "not_approved",
    )
    mark(False)
    body = _read(team.owner)
    assert [a["by"] for a in body["approvals"]] == [team.second.id, member.id, team.first.id]
    assert (body["approved_head"], body["counted"]) == (SHA, 3)


def test_own_agents_picks_whose_agents_count(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    """Under `own_agents: owners` the agent of a human member who is no owner counts nothing;
    under `members` it counts."""
    member = flow.human(make_client, migrated, "member")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "coder", trust="member", human_id=member.id)
    _owned_by(migrated, team.second, member)
    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated)
    assert _read(team.owner)["approved_head"] == SHA
    assert _policy(team.owner, own_agents="owners").status_code == 200
    body = _read(team.owner)
    assert (body["reason"], [a["by"] for a in body["approvals"]]) == (
        "not_approved",
        [team.first.id],
    )


def test_a_member_who_may_not_sign_approves_nothing(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    """Only a member whose trust and role give `tasks:review` or `tasks:test` approves."""
    coder = flow.agent(make_client, team.owner)
    _review(coder, team.card)
    _review(team.first, team.card)
    _observe(migrated)
    assert [a["by"] for a in _read(team.owner)["approvals"]] == [team.first.id]


def test_a_result_named_by_the_pull_request_alone_counts_only_by_the_forges_tie(
    team: Team, migrated: Engine
) -> None:
    """A subject of exactly `#7` without `task_id` counts while the stored read of pull
    request 7 names the card, and not without that."""
    _review(team.first, None)
    _review(team.second, None)
    _observe(migrated)
    assert _read(team.owner)["approvals"] == []
    _observe(migrated, names=(team.card,))
    body = _read(team.owner)
    assert (body["approved_head"], body["counted"]) == (SHA, 2)
    _observe(migrated, names=("tsk-another0card",))
    assert _read(team.owner)["approvals"] == []  # the forge shows it as another card's


# --- the request (§11.7) ---------------------------------------------------------------------


@pytest.mark.parametrize("number", ["0", "2147483648", "abc", "1.5", "-1", "007", "+7", "7 "])
def test_a_number_that_is_no_integer_in_range_is_invalid(owner: flow.Human, number: str) -> None:
    answer = owner.get(f"{PROJECT}/pulls/{number}/approved-head")
    assert answer.status_code == 400, answer.text
    error = answer.json()["error"]
    assert (error["code"], error["details"]["fields"]) == ("invalid", {"number": "out_of_range"})


def test_the_largest_number_is_answered(owner: flow.Human) -> None:
    assert _read(owner, 2147483647)["pr"] == 2147483647


def test_a_guest_reads_it_and_the_read_writes_nothing(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    """`project:read`, humans and agents alike; nothing is written and no event emitted."""
    guest = flow.agent(make_client, team.owner, role="guest")
    _review(team.first, team.card)
    _observe(migrated)

    def rows() -> tuple[int, int]:
        with migrated.connect() as conn:
            events = conn.execute(select(func.count()).select_from(t.event)).scalar_one()
            reads = conn.execute(select(func.count()).select_from(t.forge_observation))
            return int(events), int(reads.scalar_one())

    before = rows()
    assert _read(guest)["counted"] == 1
    assert _read(team.owner)["counted"] == 1
    assert rows() == before


def test_a_caller_from_outside_gets_not_found_whatever_the_number(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    """An agent with trust `outside`, a human who is no member and a member of another
    project: `not_found`, for a number in range and for one that is none, so the answer says
    nothing about the route."""
    outside = flow.agent(make_client, team.owner, role="reviewer")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == outside.id)
            .values(trust="outside")
        )
    stranger = flow.human(make_client, migrated, "stranger")
    flow.project(stranger, "other")
    elsewhere = flow.agent(make_client, stranger, "stranger/other")
    for caller in (outside, stranger, elsewhere):
        for number in ("7", "abc"):
            answer = caller.get(f"{PROJECT}/pulls/{number}/approved-head")
            assert answer.status_code == 404, (number, answer.text)
            assert answer.json()["error"]["code"] == "not_found"
    unknown = team.owner.get("/projects/maintainer/nothing/pulls/7/approved-head")
    assert unknown.status_code == 404, unknown.text


def test_an_outsider_of_a_public_project_gets_not_found(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner, public_page="on")
    reader = flow.human(make_client, migrated, "reader")
    answer = reader.get(f"{PROJECT}/pulls/7/approved-head")
    assert answer.status_code == 404, answer.text


# --- the answer, from what was read (`approved_head.answer`) ---------------------------------

SEEN = {"state": "open", "head_sha": SHA}
TWO = [Approval("agt-a", "agent", SHA, 5), Approval("hum-b", "human", SHA, 9)]


def test_the_reasons_come_in_the_contracts_order() -> None:
    """`off`, then `no_card`, then `several_cards`, then `not_observed`, then `not_approved`:
    the first that holds."""
    one, two = [("tsk-1", SHA)], [("tsk-1", SHA), ("tsk-2", OLD)]
    assert approved_head.answer(7, 0, [], None, [])["reason"] == "off"
    assert approved_head.answer(7, 0, two, None, [])["reason"] == "off"
    assert approved_head.answer(7, 2, [], None, [])["reason"] == "no_card"
    assert approved_head.answer(7, 2, two, None, TWO)["reason"] == "several_cards"
    assert approved_head.answer(7, 2, one, None, [])["reason"] == "not_observed"
    assert approved_head.answer(7, 2, one, SEEN, [])["reason"] == "not_approved"
    assert approved_head.answer(7, 2, one, SEEN, TWO)["reason"] is None


def test_a_stored_result_whose_head_is_no_full_commit_id_approves_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The API stores only 40 hex as a review's head; a row made by hand that names a prefix
    is listed nowhere, and no answer names it as the approved head."""
    team = Team(owner, make_client, needed=1)
    seq = _review(team.first, team.card)
    _observe(migrated)
    assert _read(owner)["approved_head"] == SHA
    with migrated.begin() as conn:
        payload = conn.execute(select(t.event.c.payload).where(t.event.c.seq == seq)).scalar_one()
        short = {**payload, "review": {**payload["review"], "head": SHA[:8]}}
        conn.execute(update(t.event).where(t.event.c.seq == seq).values(payload=short))
    body = _read(owner)
    assert (body["approved_head"], body["approvals"], body["reason"]) == (None, [], "not_approved")


def test_a_human_who_holds_the_card_or_filed_its_report_approves_nothing_on_it(
    team: Team, migrated: Engine
) -> None:
    """The owner signs as a human of the project. As the card's holder, and as the filer of
    its report without holding it, the owner's `approve` is not listed; as neither, it is."""
    human = _review(team.owner, team.card)
    _observe(migrated)
    listed = {"by": team.owner.id, "kind": "human", "head": SHA, "seq": human}
    assert _read(team.owner)["approvals"] == [listed]
    with migrated.connect() as conn:
        row = conn.execute(select(t.card).where(t.card.c.id == team.card)).one()
        mine = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == team.owner.id)
        ).scalar_one()
    _set(migrated, team.card, claim_holder=mine)  # the human holds it
    assert _read(team.owner)["approvals"] == []
    _set(  # the human filed its report and holds it no more
        migrated,
        team.card,
        claim_holder=None,
        report={**row.report, "reported_by": team.owner.id},
    )
    assert _read(team.owner)["approvals"] == []
    _set(migrated, team.card, claim_holder=row.claim_holder, report=row.report)
    assert _read(team.owner)["approvals"] == [listed]


def test_a_redacted_a_bridged_and_a_rejoined_reviewers_approve_is_not_listed(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    """Own approvals' reading, through the route: a redacted result, one sent through a
    bridge and one from a membership its author has since left and rejoined count nothing."""
    from tests.test_own_approvals_gate import _redact, _rejoined, _set_event

    third = flow.agent(make_client, team.owner, role="reviewer")
    redacted = _review(team.first, team.card)
    bridged = _review(team.second, team.card)
    _review(third, team.card)
    _observe(migrated)
    assert _read(team.owner)["counted"] == 3
    _redact(team.owner, redacted)
    assert [a["by"] for a in _read(team.owner)["approvals"]] == [team.second.id, third.id]
    bridge = {"member_id": "agt-bridge", "instance": "br01", "bridge_id": "brg-x"}
    _set_event(migrated, bridged, actor_bridge=bridge)
    assert [a["by"] for a in _read(team.owner)["approvals"]] == [third.id]
    _rejoined(migrated, third.id)
    body = _read(team.owner)
    assert (body["approvals"], body["approved_head"], body["reason"]) == ([], None, "not_approved")


def test_the_same_number_in_another_project_reads_nothing_of_this_one(
    team: Team, migrated: Engine
) -> None:
    """Pull request 7 with its card, approvals and stored read in one project; another project
    of the same owner, asking for two approvals too, answers 7 from its own rows: none."""
    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated)
    flow.project(team.owner, "other")
    other = "/projects/maintainer/other"
    done = team.owner.patch(other, {"policy": {"head_approvals": 2}, "reason": "the same rule"})
    assert done.status_code == 200, done.text
    answer = team.owner.get(f"{other}/pulls/7/approved-head")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "pr": 7,
        "card": None,
        "report_head": None,
        "observed": None,
        "needed": 2,
        "counted": 0,
        "approved_head": None,
        "approvals": [],
        "reason": "no_card",
    }
    assert _read(team.owner)["approved_head"] == SHA


def test_a_human_admin_who_is_no_owner_sets_the_field(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`project:admin` is what the field asks of a human (§6.1), not trust `owner`."""
    admin = flow.human(make_client, migrated, "admin")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "coder", trust="admin", human_id=admin.id)
    done = admin.patch(PROJECT, {"policy": {"head_approvals": 2}, "reason": "two reviewers"})
    assert done.status_code == 200, done.text
    assert owner.get(PROJECT).json()["policy"]["head_approvals"] == 2


def test_the_whole_read_runs_in_one_snapshot_on_one_connection(
    team: Team, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Everything the answer is computed from is read in the one transaction
    `db.read_snapshot` gives (REPEATABLE READ on a server engine, a read-only transaction on
    SQLite): every statement the route sends to the serving engine runs on that connection,
    both reads of the review results among them."""
    from contextlib import contextmanager

    from sqlalchemy import event

    from maity_hub import db

    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated)
    app: Any = team.owner.client.app  # the hub's FastAPI app behind the test client
    engine: Engine = app.state.engine
    used: list[Any] = []
    real = db.read_snapshot

    @contextmanager
    def watched(of: Engine) -> Any:
        with real(of) as conn:
            used.append(conn)
            yield conn

    sent: list[tuple[Any, str]] = []

    def note(conn: Any, _cursor: Any, statement: str, *_more: Any) -> None:
        sent.append((conn, statement))

    monkeypatch.setattr(db, "read_snapshot", watched)
    event.listen(engine, "before_cursor_execute", note)
    try:
        body = _read(team.owner)
    finally:
        event.remove(engine, "before_cursor_execute", note)
    assert body["approved_head"] == SHA
    assert len(used) == 1
    assert sent and all(conn is used[0] for conn, _ in sent)
    for read in ("review_signer", "forge_observation", "FROM membership", "FROM card"):
        assert any(read in statement for _, statement in sent), read
    assert len([s for _, s in sent if "review_signer" in s]) == 2  # both reads of the results


def test_on_sqlite_the_read_is_a_read_only_transaction_that_takes_no_write_lock(
    team: Team, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both properties of `db.read_transaction` hold for the route on SQLite
    (hub/context/persistence.md): its transaction begins with a plain `BEGIN`, never
    `BEGIN IMMEDIATE`, which would hold the database's one write lock while it reads, and it
    runs under `query_only`."""
    from contextlib import contextmanager

    from sqlalchemy import event

    from maity_hub import db

    if migrated.dialect.name != "sqlite":
        pytest.skip("SQLite only: the server engines take no lock for a read")
    _observe(migrated)
    app: Any = team.owner.client.app  # the hub's FastAPI app behind the test client
    engine: Engine = app.state.engine
    query_only: list[Any] = []
    real = db.read_snapshot

    @contextmanager
    def watched(of: Engine) -> Any:
        with real(of) as conn:
            query_only.append(conn.exec_driver_sql("PRAGMA query_only").scalar())
            yield conn

    sent: list[str] = []

    def note(_conn: Any, _cursor: Any, statement: str, *_more: Any) -> None:
        sent.append(statement)

    monkeypatch.setattr(db, "read_snapshot", watched)
    event.listen(engine, "before_cursor_execute", note)
    try:
        assert _read(team.owner)["reason"] == "not_approved"
    finally:
        event.remove(engine, "before_cursor_execute", note)
    assert [s for s in sent if s.startswith("BEGIN")] == ["BEGIN"]
    assert query_only == [1]


@pytest.mark.parametrize(
    ("dialect", "helper"),
    [("sqlite", "read_transaction"), ("postgresql", "snapshot"), ("mariadb", "snapshot")],
)
def test_a_read_snapshot_is_read_only_on_sqlite_and_repeatable_read_on_a_server_engine(
    monkeypatch: pytest.MonkeyPatch, dialect: str, helper: str
) -> None:
    """`db.read_snapshot` opens `db.read_transaction` on SQLite and `db.snapshot`, which is
    REPEATABLE READ there (`tests/test_export.py`), on every other engine: held here without a
    server, by the engine's dialect name alone."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    from maity_hub import db

    opened: list[str] = []

    def stand_in(name: str) -> Any:
        @contextmanager
        def helper_of(_engine: Any) -> Any:
            opened.append(name)
            yield name

        return helper_of

    monkeypatch.setattr(db, "read_transaction", stand_in("read_transaction"))
    monkeypatch.setattr(db, "snapshot", stand_in("snapshot"))
    engine: Any = SimpleNamespace(dialect=SimpleNamespace(name=dialect))
    with db.read_snapshot(engine):
        assert opened == [helper]
    assert opened == [helper]


def test_two_approvals_that_never_stood_together_approve_nothing(
    team: Team, migrated: Engine
) -> None:
    """The count reads the results tied by `task_id` and those named by the pull request alone
    in two statements. Between the two, on another connection and committed, the first
    reviewer's `approve` is withdrawn by its later `changes` and the second reviewer's
    `approve`, named by the pull request alone, appears: one approval before, one after, never
    two. With two asked for, the read answers no approved head. On a server engine a read at
    READ COMMITTED would see two moments here. On SQLite the other connection commits while
    the read is open, which a read holding the write lock would not let it do, and the read
    still answers from its one snapshot."""
    from sqlalchemy import event

    _observe(migrated, names=(team.card,))
    stands = _review(team.first, team.card)
    withdraws = _review(team.first, team.card, verdict="changes")
    arrives = _review(team.second, None)  # subject `#7`, no `task_id`
    later = t.event.c.seq.in_([withdraws, arrives])
    with migrated.begin() as conn:  # the two later results are not there yet
        conn.execute(update(t.event).where(later).values(review_signer=None))
    before = _read(team.owner)
    assert [a["seq"] for a in before["approvals"]] == [stands]
    app: Any = team.owner.client.app  # the hub's FastAPI app behind the test client
    engine: Engine = app.state.engine
    fired: list[str] = []

    def between(_conn: Any, _cursor: Any, statement: str, *_more: Any) -> None:
        # Right before the second read, the one that filters by the pull request's number.
        if fired or re.search(r"review_pr\W{0,2}\s*=", statement) is None:
            return
        fired.append(statement)
        with migrated.begin() as other:
            other.execute(update(t.event).where(later).values(review_signer=True))

    event.listen(engine, "before_cursor_execute", between)
    try:
        body = _read(team.owner)
    finally:
        event.remove(engine, "before_cursor_execute", between)
    assert len(fired) == 1
    assert (body["approved_head"], body["reason"]) == (None, "not_approved")
    assert [a["seq"] for a in body["approvals"]] == [stands]  # the moment the read began
    after = _read(team.owner)
    assert (after["approved_head"], [a["seq"] for a in after["approvals"]]) == (None, [arrives])


def test_a_head_is_compared_whole() -> None:
    """Two approvals on heads that share all but the last digit approve neither."""
    near = SHA[:-1] + "1"
    split = [Approval("agt-a", "agent", SHA, 5), Approval("agt-b", "agent", near, 9)]
    body = approved_head.answer(7, 2, [("tsk-1", SHA)], SEEN, split)
    assert (body["approved_head"], body["counted"], body["reason"]) == (None, 1, "not_approved")


# --- what the cli's merge command holds every answer to (`_holds`) ----------------------------

# A stored `report.head` that is not 7 to 64 lowercase hex: too short, too long, upper case,
# no hex, hex with a line end, and three values that are no string (the column is JSON).
ODD_HEADS = ["d91e29", "a" * 65, SHA.upper(), "g" * 40, SHA + "\n", "", 7, ["d91e294c"], {"a": 1}]


def _stored_head(engine: Engine, card_id: str, head: Any) -> None:
    """The card's stored report with another `head`, written past the API as a row from
    before a check or one made by hand would be."""
    with engine.connect() as conn:
        report = conn.execute(select(t.card.c.report).where(t.card.c.id == card_id)).scalar_one()
    _set(engine, card_id, report={**report, "head": head})


@pytest.mark.parametrize("odd", ODD_HEADS, ids=repr)
def test_a_stored_report_head_of_another_form_is_answered_as_null(
    team: Team, migrated: Engine, odd: Any
) -> None:
    """`report_head` is `null` or 7 to 64 lowercase hex: the read answers a stored head of
    another form as `null` and everything else as it did, the approved head included."""
    _review(team.first, team.card)
    _review(team.second, team.card)
    _observe(migrated)
    before = _read(team.owner)
    assert (before["report_head"], before["approved_head"]) == (SHA, SHA)
    _stored_head(migrated, team.card, odd)
    assert _read(team.owner) == {**before, "report_head": None}


@pytest.mark.parametrize("head", [SHA, SHA[:7], "0123456789abcdef" * 4])
def test_a_stored_report_head_of_7_to_64_hex_is_served_as_it_is(
    team: Team, migrated: Engine, head: str
) -> None:
    """A full commit id, the shortest and the longest form a stored head may have."""
    _observe(migrated)
    before = _read(team.owner)
    _stored_head(migrated, team.card, head)
    assert _read(team.owner) == {**before, "report_head": head}


def test_without_a_card_no_report_head_is_answered_whatever_the_cards_hold() -> None:
    """`report_head` is `null` whenever `card` is: with no card and with several, and with a
    card it is that card's head or, for another form, `null`."""
    two = [("tsk-1", SHA), ("rel-2", OLD)]
    for needed in (0, 2):
        assert approved_head.answer(7, needed, [], SEEN, TWO)["report_head"] is None
        assert approved_head.answer(7, needed, two, SEEN, TWO)["report_head"] is None
        assert approved_head.answer(7, needed, two[1:], SEEN, TWO)["report_head"] == OLD
        for odd in ODD_HEADS:
            body = approved_head.answer(7, needed, [("ctr-3", odd)], SEEN, TWO)
            assert (body["card"], body["report_head"]) == ("ctr-3", None)


def test_needed_is_the_policy_as_it_stands_at_the_read(team: Team) -> None:
    for count in (3, 1, 0):
        _needs(team.owner, count)
        assert team.owner.get(PROJECT).json()["policy"]["head_approvals"] == count
        assert _read(team.owner)["needed"] == count


def test_every_answer_holds_what_the_clis_merge_command_holds_it_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What the cli's merge command holds every answer to (cli/src/maity/approvedhead.py; to
    become §11.7 text, req-eqtzb8wmk23v), line by line (`_holds`), on every answer the hub
    builds from: `needed` 0 to 3; no card, one (with each prefix, its stored head good, short
    or of another form) and two; no stored read, one the forge does not have, each of
    the three states, a state that is none of them and a head that is no full commit id; and
    approvals on no head, on the observed head, on another, on two, enough on a head that is
    not the observed one, and two ties. The stored read goes through `approved_head.observed`
    and the rest through `approved_head.answer`, as the route builds its body."""
    cards_named: list[list[tuple[str, Any]]] = [
        [],
        [("tsk-1", SHA)],
        [("rel-1", SHA[:7])],
        [("ctr-1", SHA.upper())],
        [("tsk-1", 7)],
        [("tsk-1", SHA), ("tsk-2", OLD)],
    ]
    stored_reads: list[dict[str, Any]] = [
        {},
        {"number": 7, "found": False},
        *({"number": 7, "found": True, "state": state, "head_sha": SHA} for state in THREE),
        {"number": 7, "found": True, "state": "draft", "head_sha": SHA},
        {"number": 7, "found": True, "state": "open", "head_sha": SHA[:8]},
    ]
    a, b, c, d = "agt-a", "agt-b", "hum-c", "hum-d"
    histories = [
        [],
        [Approval(a, "agent", SHA, 3), Approval(b, "agent", SHA, 5), Approval(c, "human", SHA, 7)],
        [Approval(a, "agent", OLD, 3), Approval(c, "human", OLD, 5)],
        [Approval(a, "agent", SHA, 3), Approval(c, "human", OLD, 5)],
        [
            Approval(a, "agent", OLD, 3),
            Approval(b, "agent", OLD, 5),
            Approval(d, "human", SHA, 7),
            Approval(c, "human", OLD, 9),
        ],
        [  # a tie of two heads, neither observed: the later last entry is NEW's
            Approval(a, "agent", OLD, 3),
            Approval(c, "human", NEW, 5),
            Approval(b, "agent", OLD, 7),
            Approval(d, "human", NEW, 9),
        ],
        [  # a tie the other way: OLD has fewer entries and the later last one
            Approval(c, "human", NEW, 3),
            Approval(d, "human", NEW, 5),
            Approval(a, "agent", OLD, 9),
        ],
    ]
    reasons: set[str | None] = set()
    picked: set[str] = set()
    answers = 0
    for stored in stored_reads:
        monkeypatch.setattr(cards, "pr_observation", lambda *_, stored=stored: stored)
        seen = approved_head.observed(cast(Connection, None), "prj-1", 7)
        assert (seen is None) == (stored.get("state") not in THREE or stored["head_sha"] != SHA)
        for needed in (0, 1, 2, 3):
            for named in cards_named:
                for counting in histories:
                    body = approved_head.answer(7, needed, named, seen, counting)
                    _holds(body, 7)
                    assert set(body) == set(NINE)
                    if body["card"] is not None and seen is not None and needed:
                        assert body["approvals"] == [one.shown() for one in counting]
                    reasons.add(body["reason"])
                    if body["approved_head"] is not None:
                        picked.add(body["approved_head"])
                    answers += 1
    assert answers == 7 * 4 * 6 * 7
    assert reasons == {"off", "no_card", "several_cards", "not_observed", "not_approved", None}
    assert picked == {SHA, OLD, NEW}  # the observed head and, of the others, each tie's winner
