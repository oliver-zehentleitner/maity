"""Which head a merge command merges (docs/api.md §13, the seven cases; §6.1
`head_approvals`; §11.7): the decision in `maity.approvedhead`, and `maity gh pr merge` on it.

The decision is tested as a table, one row per answer of the hub; the command then with a
stand-in for gh that writes down how it ran, as test_ghpr.py does. With the rule off, the
merge tests of test_ghpr.py run unchanged on a project whose `head_approvals` is 0.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest
from test_ghpr import (  # noqa: F401 - `lead` and `placed` are fixtures
    HUB_READS,
    OPENED,
    PROJECT,
    QUEUE_READ,
    REPOSITORY,
    ROLE_READS,
    ROOT,
    RULE_OFF,
    SHA,
    hub_reads,
    lead,
    merge_reads,
    placed,
    queue_answer,
    ran,
    runs_gh,
)

from maity import approvedhead, cli, ghpr, hub, sign, state
from maity import session as session_module
from maity.approvedhead import ANSWERED, REFUSED, UNREACHED, UNREADABLE, Answer
from maity.commands import report

APPROVED = "d91e294c0f6a4b5e8c7d3a2b1f0e9d8c7b6a5f4e"  # the head the hub's reviews approved
OTHER = "0" * 40
CARD = "tsk-8q92j44e5chw"
READ = ("pulls", "2045", "approved-head")
MISSING = object()


def ok(body: Any) -> Answer:
    return Answer(ANSWERED, status=200, body=body)


def refusal(code: str, status: int = 403) -> Answer:
    return Answer(REFUSED, status=status, code=code)


def project(value: Any = MISSING, **policy: Any) -> dict[str, Any]:
    """A project read: `policy` with `head_approvals` at `value`, or without the key."""
    held = {"preset": "hierarchical", "own_approvals": 1, **policy}
    if value is not MISSING:
        held["head_approvals"] = value
    return {"full_name": PROJECT, "policy": held}


ON = project(2)
OLDER = project()


def answer(**fields: Any) -> dict[str, Any]:
    """§11.7's body with an approved head, the nine fields; `fields` change them."""
    return {
        "pr": 2045,
        "card": CARD,
        "report_head": APPROVED,
        "observed": {"state": "open", "head_sha": APPROVED},
        "needed": 2,
        "counted": 2,
        "approved_head": APPROVED,
        "approvals": [
            {"by": "agt-r1", "kind": "agent", "head": APPROVED, "seq": 231870},
            {"by": "agt-r2", "kind": "agent", "head": APPROVED, "seq": 231902},
        ],
        "reason": None,
        **fields,
    }


def none(reason: str, **fields: Any) -> dict[str, Any]:
    """§11.7's body without an approved head, as the hub fills it for `reason`."""
    by_reason: dict[str, dict[str, Any]] = {
        "off": {"needed": 0, "counted": 0, "approvals": []},
        "no_card": {"card": None, "report_head": None, "counted": 0, "approvals": []},
        "several_cards": {"card": None, "report_head": None, "counted": 0, "approvals": []},
        "not_observed": {"observed": None, "counted": 0},
        "not_approved": {"counted": 1, "approvals": answer()["approvals"][:1]},
    }
    return answer(approved_head=None, reason=reason, **{**by_reason[reason], **fields})


class Hub:
    """The two reads, each answered as given, and what was asked."""

    def __init__(self, first: Any, second: Any = None) -> None:
        self.first, self.second = first, second
        self.asked: list[tuple[str, ...]] = []

    def __call__(self, *parts: str) -> Answer:
        self.asked.append(parts)
        assert not parts or (parts[0], parts[2:]) == ("pulls", ("approved-head",)), parts
        given = self.second if parts else self.first
        assert given is not None, "no approved-head read is made here"
        return given if isinstance(given, Answer) else ok(given)


NO_HEAD = "#2045 has no approved head"
NO_HEAD_OF_CARD = f"#2045 ({CARD}) has no approved head"
GAVE_NONE = "the project asks for an approved head and the hub gave none for #2045"
UNCLEAR = "the hub's answer for the project does not say whether it asks for an approved head"
NAME_IT = "so name the head to merge with --match-head-commit <sha>"

# (what, the project read, the approved-head read or None when it must not be made, the head
# the caller named, then the outcome: the case, the head merged or None, the reason, the line)
ROWS: list[tuple[str, Any, Any, str | None, int, str | None, str | None, str | None]] = [
    # (1) an older hub: a `200` whose policy has no such key; the caller's head, required
    ("older hub", OLDER, None, SHA, 1, SHA, None, None),
    ("older hub, no head named", OLDER, None, None, 1, None, "head_required",
     f"#2045: this hub knows no approved head, {NAME_IT}"),
    # (2) a current hub, the rule off: the same, and no approved-head read
    ("off", project(0), None, SHA, 2, SHA, None, None),
    ("off, no head named", project(0), None, None, 2, None, "head_required",
     f"#2045: the project asks for no approved head, {NAME_IT}"),
    # (3) the rule on, a head approved: that head, whatever was named, or a refusal
    ("approved, none named", ON, answer(), None, 3, APPROVED, None, None),
    ("approved, the same named", ON, answer(), APPROVED, 3, APPROVED, None, None),
    ("approved, another named", ON, answer(), SHA, 3, None, "head_differs",
     f"#2045 ({CARD}): the head named, {SHA}, is not the approved head {APPROVED}"),
    ("approved, not the observed head", ON,
     answer(observed={"state": "open", "head_sha": OTHER}), None, 3, APPROVED, None, None),
    ("approved, more than needed", ON,
     answer(counted=3, approvals=[*answer()["approvals"],
                                  {"by": "hum-r3", "kind": "human", "head": APPROVED,
                                   "seq": 231950}]),
     None, 3, APPROVED, None, None),
    ("one approval needed", project(1),
     answer(needed=1, counted=1, approvals=answer()["approvals"][:1]), None, 3, APPROVED, None,
     None),
    # (4) the rule on, no approved head: the hub's reason in the contract's words
    ("no_card", ON, none("no_card"), SHA, 4, None, "no_card",
     f"{NO_HEAD} (no_card: no card's report names this pull request)"),
    ("several_cards", ON, none("several_cards"), SHA, 4, None, "several_cards",
     f"{NO_HEAD} (several_cards: more than one card's report names this pull request)"),
    ("not_observed", ON, none("not_observed"), SHA, 4, None, "not_observed",
     f"{NO_HEAD_OF_CARD} (not_observed: the hub holds no read of this pull request)"),
    ("not_observed, approvals listed", ON, none("not_observed", counted=0), None, 4, None,
     "not_observed",
     f"{NO_HEAD_OF_CARD} (not_observed: the hub holds no read of this pull request)"),
    ("not_approved", ON, none("not_approved"), APPROVED, 4, None, "not_approved",
     f"{NO_HEAD_OF_CARD} (not_approved: 1 of 2 approvals on {APPROVED})"),
    ("not_approved, none counted", ON, none("not_approved", counted=0, approvals=[]), None, 4,
     None, "not_approved", f"{NO_HEAD_OF_CARD} (not_approved: 0 of 2 approvals on {APPROVED})"),
    # (5) the rule on, the approved-head read refused, or a `200` that is no answer of §11.7
    ("read not_found", ON, refusal("not_found", 404), SHA, 5, None, "read_refused",
     f"{GAVE_NONE} (not_found)"),
    ("read forbidden", ON, refusal("forbidden"), SHA, 5, None, "read_refused",
     f"{GAVE_NONE} (forbidden)"),
    ("read invalid", ON, refusal("invalid", 400), SHA, 5, None, "read_refused",
     f"{GAVE_NONE} (invalid)"),
    ("read 500 without a code", ON, refusal("HTTP 500", 500), SHA, 5, None, "read_refused",
     f"{GAVE_NONE} (HTTP 500)"),
    ("read no JSON", ON, Answer(UNREADABLE), SHA, 5, None, "read_refused",
     f"{GAVE_NONE} (no JSON)"),
    ("read 204", ON, Answer(ANSWERED, status=204, body=None), SHA, 5, None, "read_refused",
     f"{GAVE_NONE} (HTTP 204)"),
    ("read 202 with the body", ON, Answer(ANSWERED, status=202, body=answer()), SHA, 5, None,
     "read_refused", f"{GAVE_NONE} (HTTP 202)"),
    ("read for another number", ON, answer(pr=2046), APPROVED, 5, None, "read_refused",
     f"{GAVE_NONE} (an answer for another pull request)"),
    ("read with the number as text", ON, answer(pr="2045"), APPROVED, 5, None, "read_refused",
     f"{GAVE_NONE} (an answer of another shape)"),
    ("read with the number true", ON, answer(pr=True), None, 5,
     None, "read_refused", f"{GAVE_NONE} (an answer of another shape)"),
    *(
        (f"read of another shape: {what}", ON, body, None, 5, None, "read_refused",
         f"{GAVE_NONE} (an answer of another shape)")
        for what, body in [
            ("a list", [answer()]),
            ("null", ok(None)),
            ("text", "d91e294c"),
            ("an empty object", {}),
            ("a head with nothing observed", answer(observed=None)),
            ("a head with an observation that names no head",
             answer(observed={"state": "open", "head_sha": None})),
            ("an observation without its head_sha key", answer(observed={"state": "open"})),
            ("an observation without its state key", answer(observed={"head_sha": APPROVED})),
            ("an observation that is a list", answer(observed=[APPROVED])),
            ("approvals that are no list", answer(approvals=None)),
            ("not_observed with an observation",
             none("not_observed", observed={"state": "open", "head_sha": APPROVED})),
            ("a short head", answer(approved_head=APPROVED[:12])),
            ("an uppercase head", answer(approved_head=APPROVED.upper())),
            ("a 64 hex head", answer(approved_head="ab" * 32)),
            ("a head with a line break", answer(approved_head=APPROVED + "\n")),
            ("a head that is a number", answer(approved_head=1)),
            ("a head that is true", answer(approved_head=True)),
            ("a head with a reason", answer(reason="not_approved")),
            ("a head with reason off", answer(reason="off", needed=0)),
            ("a head without a card", answer(card=None)),
            ("a head with a card of another shape", answer(card="tsk-x\nmerge")),
            ("fewer counted than needed", answer(counted=1)),
            ("needed 0 with a head", answer(needed=0, counted=0)),
            ("needed as text", answer(needed="2")),
            ("needed true", answer(needed=True, counted=True)),
            ("no head and no reason", answer(approved_head=None)),
            ("no head and an unknown reason", answer(approved_head=None, reason="later")),
            ("off while needed is above 0", none("off", needed=2)),
            ("off while needed is false", none("off", needed=False)),
            ("no_card with a card", none("no_card", card=CARD)),
            ("not_observed without a card", none("not_observed", card=None)),
            ("not_approved without a card", none("not_approved", card=None)),
            ("not_approved with nothing observed", none("not_approved", observed=None)),
            ("not_approved with a short observed head",
             none("not_approved", observed={"state": "open", "head_sha": "d91e294c"})),
            ("not_approved with counted as text", none("not_approved", counted="1")),
        ]
    ),
    # (6) the project read tells nothing: refused, and no approved-head read
    *(
        (f"project: {what}", read, None, SHA, 6, None, "project_unclear", f"{UNCLEAR} ({shown})")
        for what, read, shown in [
            ("forbidden", refusal("forbidden"), "forbidden"),
            ("not_found", refusal("not_found", 404), "not_found"),
            ("a 500 without a code", refusal("HTTP 500", 500), "HTTP 500"),
            ("a 503 maintenance", refusal("maintenance", 503), "maintenance"),
            ("no JSON", Answer(UNREADABLE), "no JSON"),
            ("a 204", Answer(ANSWERED, status=204, body=None), "HTTP 204"),
            ("a 203 with the rule off", Answer(ANSWERED, status=203, body=project(0)), "HTTP 203"),
            ("an empty body", ok(None), "the body is no JSON object"),
            ("a list", ok([project(0)]), "the body is no JSON object"),
            ("text", ok("off"), "the body is no JSON object"),
            ("no policy", ok({"full_name": PROJECT}), "no policy"),
            ("policy null", ok({"policy": None}), "policy is null"),
            ("policy a list", ok({"policy": [0]}), "policy is no JSON object"),
            ("policy a number", ok({"policy": 0}), "policy is no JSON object"),
            ("true", ok(project(True)), "head_approvals is no integer from 0 up"),
            ("false", ok(project(False)), "head_approvals is no integer from 0 up"),
            ("a negative number", ok(project(-1)), "head_approvals is no integer from 0 up"),
            ("a fraction", ok(project(0.5)), "head_approvals is no integer from 0 up"),
            ("zero as a fraction", ok(project(0.0)), "head_approvals is no integer from 0 up"),
            ("a string", ok(project("0")), "head_approvals is no integer from 0 up"),
            ("null", ok(project(None)), "head_approvals is no integer from 0 up"),
            ("the key a list", ok(project([0])), "head_approvals is no integer from 0 up"),
        ]
    ),
    # (7) the hub does not answer, either read
    ("project unreached", Answer(UNREACHED, detail="cannot reach https://hub.example: timed out"),
     None, SHA, 7, None, "hub_unreached",
     "the hub did not answer for the project: cannot reach https://hub.example: timed out"),
    ("read unreached", ON, Answer(UNREACHED, detail="cannot reach https://hub.example: reset"),
     APPROVED, 7, None, "hub_unreached",
     "the hub did not answer for the approved head of #2045: cannot reach https://hub.example:"
     " reset"),
    # the crossing: the policy went to 0 between the two reads, taken from the hub's `200` alone
    ("on, then off", ON, none("off"), SHA, 2, SHA, None, None),
    ("on, then off, no head named", ON, none("off"), None, 2, None, "head_required",
     f"#2045: the project asks for no approved head, {NAME_IT}"),
    # before any read: a head named that is no full commit id is nothing to pin a merge to
    ("a short head named", ON, None, SHA[:12], 0, None, "head_format",
     "#2045: the head named is no full commit id"),
    ("an uppercase head named", project(0), None, SHA.upper(), 0, None, "head_format",
     "#2045: the head named is no full commit id"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("first", "second", "given", "case", "head", "reason", "line"),
    [row[1:] for row in ROWS],
    ids=[row[0] for row in ROWS],
)
def test_the_decision_for_each_answer_of_the_hub(
    first: Any, second: Any, given: str | None, case: int, head: str | None,
    reason: str | None, line: str | None,
) -> None:  # fmt: skip
    """§13's seven cases, the crossing and every answer that fits none: the head merged is
    the caller's own in (1) and (2), the hub's approved head in (3), and none everywhere
    else, each refusal with its line."""
    asked = Hub(first, second)
    decision = approvedhead.decide(asked, 2045, given)
    assert (decision.case, decision.head, decision.reason) == (case, head, reason)
    assert decision.message == (None if line is None else f"not merged: {line}")
    assert decision.approved is (case == 3 and head is not None)
    # The approved-head read is made only under a key above 0, and the project always first.
    reads = [] if case == 0 else [()] if second is None else [(), READ]
    assert asked.asked == reads
    if head is None:
        with pytest.raises(approvedhead.NotMerged) as refused:
            decision.pinned()
        assert str(refused.value) == f"not merged: {line}"
    else:
        assert decision.pinned() == head


def test_a_decision_merges_a_full_commit_id_and_under_the_rule_only_the_hubs() -> None:
    """Over the whole table: a decision merges a full commit id or nothing; under a key above
    0 the head is the read's `approved_head` and never the one the caller named, unless the
    hub's own `200` said `off`; without the rule it is the caller's."""
    merging = 0
    for _, first, second, given, case, _head, _, _ in ROWS:
        decision = approvedhead.decide(Hub(first, second), 2045, given)
        if decision.head is None:
            continue
        merging += 1
        assert approvedhead.HEAD.fullmatch(decision.head)
        if case == 3:
            assert decision.head == second["approved_head"] and second["reason"] is None
            assert given in (None, decision.head)
        else:
            assert case in (1, 2) and decision.head == given and not decision.approved
    assert merging == 8


def test_the_reasons_are_the_hubs_four_in_its_order() -> None:
    """§11.7's reasons without `off`, which is no refusal; an equality, so that a fifth
    reason of the hub's is a change made here on purpose (until then it is case 5)."""
    assert approvedhead.REASONS == ("no_card", "several_cards", "not_observed", "not_approved")
    refused = {row[6] for row in ROWS if row[4] == 4}
    assert refused == set(approvedhead.REASONS)


# Every answer §11.7 gives, by its case: each is taken whole, and with any one key left out
# it is no answer of §11.7.
WHOLE = {
    "approved": answer(),
    "off": none("off"),
    "no_card": none("no_card"),
    "several_cards": none("several_cards"),
    "not_observed": none("not_observed"),
    "not_approved": none("not_approved"),
}


def without(body: dict[str, Any], key: str) -> dict[str, Any]:
    """`body` with `key` left out: not null, not there."""
    return {k: v for k, v in body.items() if k != key}


def test_the_answers_keys_are_the_nine_the_hub_sends() -> None:
    """An equality with §11.7's nine and with the stand-in every test here starts from, so
    that a key the hub adds or drops is a change made here on purpose; `observed`'s two."""
    assert approvedhead.ANSWER_KEYS == (
        "pr", "card", "report_head", "observed", "needed", "counted", "approved_head",
        "approvals", "reason",
    )  # fmt: skip
    assert approvedhead.OBSERVED_KEYS == ("state", "head_sha")
    for body in WHOLE.values():
        assert set(body) == set(approvedhead.ANSWER_KEYS)


@pytest.mark.parametrize("key", approvedhead.ANSWER_KEYS)
@pytest.mark.parametrize("which", list(WHOLE))
@pytest.mark.parametrize("given", [None, APPROVED], ids=["none named", "a head named"])
def test_an_answer_with_a_key_left_out_is_no_answer(
    which: str, key: str, given: str | None
) -> None:
    """The second review's finding on #2839 (seq 327217): a key the answer lacks is never
    read as `null`, `0` or an empty list. For every case of §11.7 and every one of its keys,
    the answer without that key merges nothing and is case 5: never a head, never `off`,
    never one of the hub's reasons. The whole answer, for comparison, is taken."""
    whole = approvedhead.decide(Hub(ON, WHOLE[which]), 2045, given)
    assert whole.case in (2, 3, 4) and whole.reason != "read_refused"
    decision = approvedhead.decide(Hub(ON, without(WHOLE[which], key)), 2045, given)
    assert (decision.case, decision.head, decision.reason) == (5, None, "read_refused")
    assert decision.message == f"not merged: {GAVE_NONE} (an answer of another shape)"


@pytest.mark.parametrize("key", approvedhead.OBSERVED_KEYS)
@pytest.mark.parametrize("which", ["approved", "not_approved", "off"])
def test_an_observation_with_a_key_left_out_is_no_answer(which: str, key: str) -> None:
    body = {**WHOLE[which], "observed": without(WHOLE[which]["observed"], key)}
    decision = approvedhead.decide(Hub(ON, body), 2045, APPROVED)
    assert (decision.case, decision.head, decision.reason) == (5, None, "read_refused")


@pytest.mark.parametrize("which", list(WHOLE))
def test_a_key_the_hub_adds_later_does_not_refuse_the_answer(which: str) -> None:
    """More keys than the nine are let through, in the answer, in `observed` and in an
    entry of `approvals`."""
    body = {**WHOLE[which], "merge_queue": None, "version": 2}
    if body["observed"] is not None:
        body["observed"] = {**body["observed"], "read_at": "2026-12-24T10:00:00Z"}
    body["approvals"] = [{**entry, "at": "2026-12-24T09:00:00Z"} for entry in body["approvals"]]
    assert approvedhead.decide(Hub(ON, body), 2045, APPROVED) == approvedhead.decide(
        Hub(ON, WHOLE[which]), 2045, APPROVED
    )


# --- the answer is taken whole: the invariants of §11.7, and every way to break one ---
#
# The closure review of #2839 (seq 327265): an answer is validated whole, not key by key.
# The tables below say, per place in the answer, what is never a value there (BAD), what may
# stand there without changing what the answer says (FREE), and per outcome the changes that
# leave every value well-formed and the answer at odds with itself (AT_ODDS). The tests are
# generated from them, so a place or an outcome added later cannot go untested silently.

GONE = "<the key left out>"  # a mutation's value: the key is removed, not set to null
INT_MAX = 2147483647
THIRD = "7" * 40
LATER = {"by": "hum-r3", "kind": "human", "head": APPROVED, "seq": 232000}
NOT_TEXT = [True, False, 0, 1, -1, 1.5, [], {}, ["x"], {"a": 1}]
NOT_WHOLE: list[Any] = [None, True, False, 1.5, "", "2", [], {}, [1], -1, 2**31]
NO_HEADS = [*NOT_TEXT, "", "x", APPROVED[:12], APPROVED[:39], APPROVED.upper(), "ab" * 32,
            APPROVED + "\n", " " + APPROVED, "g" * 40]  # fmt: skip

# What is never a value at a place, whatever the outcome. A place is a key of the answer,
# `observed.<key>` or `approvals.<n>.<key>`.
BAD: dict[str, list[Any]] = {
    "pr": [GONE, *NOT_WHOLE, 0, "2045", 2045.0, 2046, 1],
    "card": [GONE, *NOT_TEXT, "", "x", "tsk-", "TSK-8Q92", "agt-8q92j44e5chw", "tsk-x\n",
             "tsk-x y", "tsk-" + "x" * 65, "rel-", "ctr-", "REL-3F9K", "prj-3f9k2m7q1x8z",
             "req-3f9k2m7q1x8z", "hum-3f9k2m7q1x8z", "task-3f9k2m7q1x8z", "tsk-3f9k-2m7q",
             "tsk3f9k2m7q1x8z", " rel-3f9k2m7q1x8z"],
    "report_head": [GONE, *NOT_TEXT, "", "abcdef", "ABCDEF1", "g" * 40, "ab" * 33, APPROVED + "\n"],
    "observed": [GONE, *NOT_TEXT, "", "open", {"state": "open"}, {"head_sha": APPROVED}],
    "observed.state": [GONE, None, *NOT_TEXT, "", "draft", "OPEN", "open ", "opened", "locked"],
    "observed.head_sha": [GONE, None, *NO_HEADS],
    "needed": [GONE, *NOT_WHOLE],
    "counted": [GONE, *NOT_WHOLE],
    "approved_head": [GONE, *NO_HEADS],
    "approvals": [GONE, None, True, False, 0, 1, 1.5, "", "x", {}, {"a": 1}, [1], [None],
                  ["x"], [[]], [{}]],
    "reason": [GONE, *NOT_TEXT, "", "later", "OFF", "approved", "none", "null", "off "],
    "approvals.0.by": [GONE, None, *NOT_TEXT, "", "r1", "agt-", "tsk-r1", "hum-r1", "AGT-R1",
                       "agt-r1\n"],
    "approvals.0.kind": [GONE, None, *NOT_TEXT, "", "bot", "Agent", "human"],
    "approvals.0.head": [GONE, None, *NO_HEADS],
    "approvals.0.seq": [GONE, None, True, False, 1.5, "", "231870", [], {}, 0, -1, 2**63],
    "approvals.1.by": [GONE, None, *NOT_TEXT, "", "hum-r2", "agt-r1"],
    "approvals.1.kind": [GONE, None, *NOT_TEXT, "", "human"],
    "approvals.1.head": [GONE, None, *NO_HEADS],
    "approvals.1.seq": [GONE, None, True, 1.5, "231902", 0, 231870, 231869],
}  # fmt: skip

# What may stand at a place and leave the answer saying what it said: the decision is the
# same. The outcomes it holds for are named; elsewhere the value sets the answer at odds.
EVERY = ("approved", "off", "no_card", "several_cards", "not_observed", "not_approved")
WITH_CARD = ("approved", "off", "not_observed", "not_approved")
FREE: dict[str, list[tuple[Any, tuple[str, ...]]]] = {
    # a task's, a release's and a contract's card, as the hub makes them, and the bounds
    "card": [("tsk-another0card", WITH_CARD), ("tsk-a", WITH_CARD),
             ("rel-3f9k2m7q1x8z", WITH_CARD), ("ctr-3f9k2m7q1x8z", WITH_CARD),
             ("rel-" + "z" * 64, WITH_CARD), ("ctr-0", WITH_CARD)],
    "report_head": [(None, EVERY), (OTHER, WITH_CARD), ("abcdef1", WITH_CARD),
                    ("ab" * 32, WITH_CARD)],
    "observed": [(None, ("off", "no_card", "several_cards")),
                 ({"state": "closed", "head_sha": OTHER}, ("off", "no_card", "several_cards"))],
    "observed.state": [("open", EVERY), ("merged", EVERY), ("closed", EVERY)],
    # an approved head need not be the observed one; with the rule off nothing is counted
    "observed.head_sha": [(OTHER, ("approved", "off", "no_card", "several_cards"))],
    "needed": [(1, ("approved",)), (INT_MAX, ("not_observed", "not_approved")),
               (3, ("not_observed", "not_approved")), (7, ("no_card", "several_cards"))],
    "approvals": [([], ("not_observed",)), ([LATER], ("not_observed",))],
    "approvals.0.by": [("agt-another", ("approved", "not_observed", "not_approved"))],
    "approvals.0.seq": [(1, ("approved", "not_observed", "not_approved")),
                        (231871, ("approved", "not_observed", "not_approved"))],
    "approvals.1.seq": [(2**63 - 1, ("approved", "not_observed"))],
    "approvals.1.head": [(OTHER, ("not_observed",))],
}  # fmt: skip

# Per outcome, changes that keep every value well-formed and set the answer at odds with
# itself: a count the list does not carry, a head the approvals do not make, a reason that
# is not the first that holds. Each is no answer of §11.7.
ENTRIES = WHOLE["approved"]["approvals"]
ON_OTHER = [{**entry, "head": OTHER} for entry in ENTRIES]
LATER_ON_OTHER = [
    {"by": "hum-r3", "kind": "human", "head": OTHER, "seq": 232000},
    {"by": "hum-r4", "kind": "human", "head": OTHER, "seq": 232001},
]
OTHER_REASONS = {
    which: [{"reason": r} for r in (None, "off", *approvedhead.REASONS) if r != expected]
    for which, expected in [
        ("approved", None), ("off", "off"), ("not_observed", "not_observed"),
        ("not_approved", "not_approved"),
    ]
}  # fmt: skip
AT_ODDS: dict[str, list[dict[str, Any]]] = {
    "approved": [
        *OTHER_REASONS["approved"],
        {"counted": 0}, {"counted": 1}, {"counted": 3}, {"needed": 0}, {"needed": 3},
        {"needed": 0, "counted": 0}, {"needed": 0, "reason": "off"},
        {"approved_head": None}, {"approved_head": OTHER}, {"approved_head": THIRD},
        {"observed": None}, {"card": None}, {"card": None, "report_head": None},
        {"approvals": []}, {"approvals": ENTRIES[:1]}, {"approvals": ENTRIES[1:]},
        {"approvals": [ENTRIES[1], ENTRIES[0]]},  # the newest first
        {"approvals": [ENTRIES[0], ENTRIES[0]]},  # one member twice
        {"approvals": [ENTRIES[0], {**ENTRIES[1], "by": ENTRIES[0]["by"]}]},  # and again
        {"approvals": [{**ENTRIES[0], "seq": ENTRIES[1]["seq"]}, ENTRIES[1]]},  # one seq twice
        {"approvals": [{**ENTRIES[0], "seq": ENTRIES[1]["seq"] + 1}, ENTRIES[1]]},
        {"approvals": [ENTRIES[0], {**ENTRIES[1], "head": OTHER}]},  # one approval each
        {"approvals": ON_OTHER},  # the approvals are on another head than the one named
        {"approvals": ON_OTHER, "approved_head": OTHER, "counted": 1},
        {"approvals": [*ENTRIES, LATER]},  # three on the head, two counted
        # two heads have their approvals: the observed one is the approved head, and with
        # neither observed, the one approved last
        {"approvals": [*ENTRIES, *LATER_ON_OTHER],
         "observed": {"state": "open", "head_sha": OTHER}},
        {"approvals": [*ENTRIES, *LATER_ON_OTHER],
         "observed": {"state": "open", "head_sha": THIRD}},
    ],
    "off": [
        *OTHER_REASONS["off"],
        {"counted": 1}, {"counted": 2}, {"needed": 1}, {"needed": 2},
        {"approvals": ENTRIES}, {"approvals": ENTRIES[:1]}, {"approvals": [LATER]},
        {"approvals": ENTRIES, "counted": 2},
        {"approved_head": APPROVED}, {"approved_head": APPROVED, "reason": None},
        {"approved_head": APPROVED, "approvals": ENTRIES, "counted": 2},
        {"card": None},  # a reported head without a card
    ],
    "no_card": [
        {"reason": None}, {"reason": "off"}, {"reason": "not_observed"},
        {"reason": "not_approved"}, {"counted": 1}, {"needed": 0}, {"approvals": ENTRIES},
        {"approved_head": APPROVED}, {"card": CARD}, {"report_head": APPROVED},
        {"card": CARD, "report_head": APPROVED},
    ],
    "several_cards": [
        {"reason": None}, {"reason": "off"}, {"reason": "not_approved"}, {"counted": 2},
        {"needed": 0}, {"approvals": ENTRIES[:1]}, {"approved_head": APPROVED}, {"card": CARD},
    ],
    "not_observed": [
        *OTHER_REASONS["not_observed"],
        {"counted": 1}, {"counted": 2}, {"needed": 0}, {"approved_head": APPROVED},
        {"approved_head": APPROVED, "reason": None, "counted": 2},
        {"observed": {"state": "open", "head_sha": APPROVED}},
        {"observed": {"state": "open", "head_sha": OTHER}}, {"card": None},
    ],
    "not_approved": [
        *OTHER_REASONS["not_approved"],
        {"counted": 0}, {"counted": 2}, {"needed": 0}, {"needed": 1},
        {"approved_head": APPROVED}, {"approved_head": APPROVED, "reason": None},
        {"observed": None}, {"observed": {"state": "open", "head_sha": OTHER}},
        {"approvals": []}, {"approvals": ENTRIES}, {"approvals": ENTRIES, "counted": 2},
        {"approvals": ON_OTHER[:1]}, {"card": None},
    ],
}  # fmt: skip

# The few changes of one value that make another answer of §11.7, on purpose: which one.
BECOMES: list[tuple[str, dict[str, Any], str]] = [
    ("no_card", {"reason": "several_cards"}, "several_cards"),
    ("several_cards", {"reason": "no_card"}, "no_card"),
]


def changed(body: dict[str, Any], place: str, value: Any) -> dict[str, Any] | None:
    """`body` with `value` at `place` (GONE: the key left out), or None when the body has
    no such place (no observation, fewer approvals) or already holds that value there."""
    out: dict[str, Any] = json.loads(json.dumps(body))
    parts = place.split(".")
    holder: Any = out
    for part in parts[:-1]:
        holder = holder[part] if isinstance(holder, dict) else None
        if part == "approvals" and isinstance(holder, list):
            index = int(parts[1])
            if index >= len(holder):
                return None
            holder = holder[index]
            break
        if holder is None:
            return None
    key = parts[-1]
    if value is GONE:
        del holder[key]
    elif type(holder[key]) is type(value) and holder[key] == value:
        return None
    else:
        holder[key] = value
    return out


def broken() -> list[tuple[str, str, dict[str, Any]]]:
    """Every answer that is no answer of §11.7: (the outcome it was made from, what was
    changed, the body). From BAD at every place of every outcome, and from AT_ODDS."""
    found = []
    for which, whole in WHOLE.items():
        for place, values in BAD.items():
            for n, value in enumerate(values):
                body = changed(whole, place, value)
                if body is not None:
                    shown = value if value is GONE else json.dumps(value)
                    found.append((which, f"{place} = {shown} ({n})", body))
        for n, change in enumerate(AT_ODDS[which]):
            assert {**whole, **change} != whole, (which, change)
            found.append((which, f"at odds: {', '.join(change)} ({n})", {**whole, **change}))
    return found


BROKEN = broken()
MERGING = [row for row in BROKEN if row[0] in ("approved", "off")]


def test_every_place_of_the_answer_has_its_values_that_are_none() -> None:
    """BAD names every key of the answer, of `observed` and of an approval's entry, from the
    module's own lists, and AT_ODDS every outcome: a place or an outcome added to the module
    and not to the tables fails here."""
    entry_keys = {f"approvals.{n}.{key}" for n in (0, 1) for key in approvedhead.APPROVAL_KEYS}
    observed_keys = {f"observed.{key}" for key in approvedhead.OBSERVED_KEYS}
    assert set(BAD) == {*approvedhead.ANSWER_KEYS, *observed_keys, *entry_keys}
    assert set(AT_ODDS) == set(WHOLE) == set(EVERY)
    assert approvedhead.STATES == ("open", "merged", "closed")
    assert approvedhead.INT_MAX == INT_MAX
    # every outcome is broken at every place it has
    for which, whole in WHOLE.items():
        places = {row[1].split(" = ")[0] for row in BROKEN if row[0] == which and " = " in row[1]}
        expected = set(approvedhead.ANSWER_KEYS)
        if whole["observed"] is not None:
            expected |= {"observed.state", "observed.head_sha"}
        for n in range(min(2, len(whole["approvals"]))):
            expected |= {f"approvals.{n}.{key}" for key in approvedhead.APPROVAL_KEYS}
        assert places == expected, which


@pytest.mark.parametrize(
    "body", [row[2] for row in BROKEN], ids=[f"{row[0]}: {row[1]}" for row in BROKEN]
)
@pytest.mark.parametrize("given", [None, APPROVED], ids=["none named", "a head named"])
def test_an_answer_that_is_not_whole_names_no_head_and_is_never_off(
    body: dict[str, Any], given: str | None
) -> None:
    """Every key left out, every value of another type or out of its range, and every
    answer at odds with itself: case 5, with no head and no `off`, whichever head was named
    or none. The approved-head read's `needed` above 0 does not matter for it."""
    for first in (ON, project(1), project(2147483647)):
        decision = approvedhead.decide(Hub(first, body), 2045, given)
        assert (decision.case, decision.head, decision.reason) == (5, None, "read_refused")
        assert not decision.approved


FREED = [
    (which, place, value)
    for place, values in FREE.items()
    for value, outcomes in values
    for which in outcomes
    if changed(WHOLE[which], place, value) is not None
]


@pytest.mark.parametrize(
    ("which", "place", "value"), FREED, ids=[f"{w}: {p} = {json.dumps(v)}" for w, p, v in FREED]
)
def test_what_an_answer_may_also_say_changes_nothing(which: str, place: str, value: Any) -> None:
    """The other side of the table: values the hub's read gives that the decision does not
    turn on. The answer is taken, and says what it said: an approved head that is not the
    observed one, `off` with a card and an observation or with neither, another state,
    another card, a reported head in any form the hub stores."""
    body = changed(WHOLE[which], place, value)
    assert body is not None
    was = approvedhead.decide(Hub(ON, WHOLE[which]), 2045, APPROVED)
    now = approvedhead.decide(Hub(ON, body), 2045, APPROVED)
    assert (now.case, now.head, now.reason, now.approved) == (
        was.case, was.head, was.reason, was.approved,
    )  # fmt: skip
    assert now.reason != "read_refused"


def test_the_free_values_cover_every_valid_place_or_say_why_not() -> None:
    """Every place has free values here, or is named as having none: `pr` is the number
    asked, `counted`, `approved_head` and `reason` follow from the rest, an entry's `kind`
    goes with its `by` and its `head` with the count; the second entry's `by` is free as
    the first's is."""
    fixed = {"pr", "counted", "approved_head", "reason", "approvals.0.kind", "approvals.0.head",
             "approvals.1.by", "approvals.1.kind"}  # fmt: skip
    assert set(FREE) | fixed == set(BAD)


@pytest.mark.parametrize(("which", "change", "becomes"), BECOMES)
def test_the_changes_that_make_another_answer_of_the_read(
    which: str, change: dict[str, Any], becomes: str
) -> None:
    """Enumerated on purpose: without a card the hub's two reasons differ in nothing the
    answer carries, so one read as the other is that other answer. Both merge nothing."""
    decision = approvedhead.decide(Hub(ON, {**WHOLE[which], **change}), 2045, APPROVED)
    assert (decision.case, decision.head, decision.reason) == (4, None, becomes)


# The hub's own expected answers, copied from hub/tests/test_approved_head.py on main at
# 89836923 (`test_off_answers_off_with_the_other_fields_as_they_stand`,
# `test_a_number_no_card_names_answers_200_with_no_card`,
# `test_two_members_approving_the_observed_head_make_it_the_approved_head`,
# `test_without_a_stored_read_no_head_is_approved_whatever_the_approvals`), with that file's
# SHA and ids of the hub's form in place of the ones its fixtures make; and the shapes its
# `approved_head.answer` gives besides (hub/src/maity_hub/approved_head.py, l.128 to 164).
HUB_SHA = "4a59187965ed2fca8c6ecb874d053823ba14ce91"
HUB_CARD = "tsk-3f9k2m7q1x8z"
HUB_APPROVALS = [
    {"by": "agt-5h2k9d3m7q1x", "kind": "agent", "head": HUB_SHA, "seq": 41},
    {"by": "agt-8c4n6p2r5t9w", "kind": "agent", "head": HUB_SHA, "seq": 43},
]
HUB_SEEN = {"state": "open", "head_sha": HUB_SHA}


def hub_body(pr: int = 7, **fields: Any) -> dict[str, Any]:
    return {"pr": pr, "card": HUB_CARD, "report_head": HUB_SHA, "observed": HUB_SEEN,
            "needed": 2, "counted": 0, "approved_head": None, "approvals": [], "reason": None,
            **fields}  # fmt: skip


HUB_BODIES: list[tuple[str, dict[str, Any], int, str | None, str | None]] = [
    # (what, the body, the case, the head, the reason)
    ("off, the card and the read filled (the hub's test)",
     hub_body(needed=0, reason="off"), 2, HUB_SHA, None),
    ("off, a card and nothing observed", hub_body(needed=0, reason="off", observed=None),
     2, HUB_SHA, None),
    ("off, no card and an observation",
     hub_body(needed=0, reason="off", card=None, report_head=None), 2, HUB_SHA, None),
    ("off, neither",
     hub_body(needed=0, reason="off", card=None, report_head=None, observed=None),
     2, HUB_SHA, None),
    ("off, a card whose report has no head", hub_body(needed=0, reason="off", report_head=None),
     2, HUB_SHA, None),
    ("off, a merged pull request",
     hub_body(needed=0, reason="off", observed={"state": "merged", "head_sha": HUB_SHA}),
     2, HUB_SHA, None),
    ("no_card (the hub's test, number 8)",
     hub_body(8, card=None, report_head=None, reason="no_card"), 4, None, "no_card"),
    ("no_card, nothing observed",
     hub_body(card=None, report_head=None, observed=None, reason="no_card"), 4, None, "no_card"),
    ("several_cards", hub_body(card=None, report_head=None, reason="several_cards"),
     4, None, "several_cards"),
    ("not_observed, the approvals listed (the hub's test)",
     hub_body(observed=None, approvals=HUB_APPROVALS, reason="not_observed"),
     4, None, "not_observed"),
    ("not_approved, no reviews", hub_body(reason="not_approved"), 4, None, "not_approved"),
    ("not_approved, one short",
     hub_body(counted=1, approvals=HUB_APPROVALS[:1], reason="not_approved"),
     4, None, "not_approved"),
    ("not_approved, one on the old head and one on the new",
     hub_body(counted=1, approvals=[{**HUB_APPROVALS[0], "head": OTHER}, HUB_APPROVALS[1]],
              reason="not_approved"), 4, None, "not_approved"),
    ("a head, two members on the observed head (the hub's test)",
     hub_body(counted=2, approved_head=HUB_SHA, approvals=HUB_APPROVALS), 3, HUB_SHA, None),
    ("a head, the older one, the pull request moved on",
     hub_body(counted=2, approved_head=HUB_SHA, approvals=HUB_APPROVALS,
              observed={"state": "open", "head_sha": OTHER}), 3, HUB_SHA, None),
    ("a head, a human and an agent",
     hub_body(counted=2, approved_head=HUB_SHA,
              approvals=[HUB_APPROVALS[0], {"by": "hum-7d1f4g8j2k6m", "kind": "human",
                                            "head": HUB_SHA, "seq": 50}]), 3, HUB_SHA, None),
    ("a head, of two approved the observed one",
     hub_body(counted=2, approved_head=OTHER, observed={"state": "open", "head_sha": OTHER},
              approvals=[{"by": "agt-a1", "kind": "agent", "head": OTHER, "seq": 1},
                         {"by": "agt-a2", "kind": "agent", "head": OTHER, "seq": 2},
                         {"by": "agt-a3", "kind": "agent", "head": HUB_SHA, "seq": 3},
                         {"by": "agt-a4", "kind": "agent", "head": HUB_SHA, "seq": 4}]),
     3, OTHER, None),
    ("a head, of two approved and neither observed the one approved last",
     hub_body(counted=2, approved_head=HUB_SHA, observed={"state": "open", "head_sha": THIRD},
              approvals=[{"by": "agt-a1", "kind": "agent", "head": OTHER, "seq": 1},
                         {"by": "agt-a2", "kind": "agent", "head": HUB_SHA, "seq": 2},
                         {"by": "agt-a3", "kind": "agent", "head": OTHER, "seq": 3},
                         {"by": "agt-a4", "kind": "agent", "head": HUB_SHA, "seq": 4}]),
     3, HUB_SHA, None),
    ("a head on a merged pull request",
     hub_body(counted=2, approved_head=HUB_SHA, approvals=HUB_APPROVALS,
              observed={"state": "merged", "head_sha": HUB_SHA}), 3, HUB_SHA, None),
    ("a head, the largest number and count",
     hub_body(2147483647, needed=1, counted=1, approved_head=HUB_SHA,
              approvals=HUB_APPROVALS[:1]), 3, HUB_SHA, None),
]  # fmt: skip


@pytest.mark.parametrize(
    ("body", "case", "head", "reason"),
    [row[1:] for row in HUB_BODIES],
    ids=[row[0] for row in HUB_BODIES],
)
def test_every_answer_the_hub_gives_is_taken(
    body: dict[str, Any], case: int, head: str | None, reason: str | None
) -> None:
    """The lead's note on the round: the validation refuses nothing the hub's read can
    give. Each is taken for what it says; none is case 5. With `off`, the head merged is the
    one named, and a card or an observation in the answer changes nothing."""
    given = HUB_SHA if case == 2 else None
    decision = approvedhead.decide(Hub(ON, body), body["pr"], given)
    assert (decision.case, decision.head, decision.reason) == (case, head, reason)
    assert set(body) == set(approvedhead.ANSWER_KEYS)


# --- ids and listed values are the hub's definitions, not examples ---
#
# The first review's finding on #2839 (seq 327308): the card's pattern was written from one
# example (`tsk-…`), and every answer for a release's or a contract's card was refused.
# What the hub can put at each place, from its own definitions; the tests below take one
# accepted answer per alternative, and read the definitions from the hub's source.

HUB_SOURCE = Path(approvedhead.__file__).resolve().parents[3] / "hub" / "src" / "maity_hub"
# hub/src/maity_hub/ids.py: `PREFIXES` by entity, `CROCKFORD`, `RANDOM_LENGTH`. Kept in step
# with that file by `test_the_ids_and_values_are_the_hubs_definitions`, which reads it.
HUB_PREFIXES = {"task": "tsk", "release": "rel", "contract": "ctr", "agent": "agt",
                "human": "hum"}  # fmt: skip
HUB_CROCKFORD = "0123456789abcdefghjkmnpqrstvwxyz"
HUB_RANDOM_LENGTH = 12


def hub_id(entity: str, fill: str = "") -> str:
    """An id as the hub's `ids.new_id(entity)` makes one: the prefix and 12 characters of
    its alphabet (`fill` repeated, else a spread over the whole alphabet)."""
    tail = (fill * HUB_RANDOM_LENGTH or HUB_CROCKFORD[::3] + HUB_CROCKFORD)[:HUB_RANDOM_LENGTH]
    return f"{HUB_PREFIXES[entity]}-{tail}"


def test_the_ids_and_values_are_the_hubs_definitions() -> None:
    """Read from the hub's source as text, as tests/test_names.py reads the name rules (the
    hub is another package and is not imported): the card prefixes, the two member prefixes,
    the alphabet and length of an id, the hub's one pattern for a card id, the kinds, the
    states, a head, a number's bound. A prefix, a kind or a state the hub gains fails here,
    before an answer that carries it is refused. Keep HUB_PREFIXES in step with `ids.py`."""

    def source(name: str) -> str:
        return (HUB_SOURCE / name).read_text(encoding="utf-8")

    ids, forge, tasks = source("ids.py"), source("forge.py"), source("routes/tasks.py")
    for entity, prefix in HUB_PREFIXES.items():
        assert f'    "{entity}": "{prefix}",\n' in ids, entity
    assert f'CROCKFORD = "{HUB_CROCKFORD}"\n' in ids
    assert f"RANDOM_LENGTH = {HUB_RANDOM_LENGTH}\n" in ids
    # The kinds of a card, each with its own prefix: the hub makes no other card id.
    assert 'new_id({"release": "release", "contract": "contract"}.get(body.kind, "task"))' in tasks
    cards = tuple(HUB_PREFIXES[entity] for entity in ("task", "release", "contract"))
    assert approvedhead.CARD_PREFIXES == cards
    # The hub's one pattern for a card id, apart from what stands around it in a text.
    assert f"(?:{'|'.join(cards)})-[0-9a-z]{{1,64}}" in forge
    assert approvedhead.CARD.pattern == f"(?:{'|'.join(cards)})-[0-9a-z]{{1,64}}"
    assert set(approvedhead.KINDS) == {"agent", "human"}
    own = source("own_approvals.py")
    assert 'kind = "agent" if member.agent_id is not None else "human"' in own
    assert f"STATES = {approvedhead.STATES!r}".replace("'", '"') in source("approved_head.py")
    assert f'HEAD = re.compile(r"{approvedhead.HEAD.pattern}")' in source("reviews.py")
    assert "REVIEW_PR_MAX = 2_147_483_647" in own
    assert f'FULL_SHA = re.compile(r"{approvedhead.HEAD.pattern}")' in tasks  # a report's head
    # Every id the hub can make is one here: each prefix with each character of the alphabet.
    for letter in HUB_CROCKFORD:
        for entity in ("task", "release", "contract"):
            assert approvedhead.CARD.fullmatch(hub_id(entity, letter))
        for kind in approvedhead.KINDS:
            assert approvedhead.KINDS[kind].fullmatch(hub_id(kind, letter))


CARD_KINDS = ["task", "release", "contract"]


@pytest.mark.parametrize("entity", CARD_KINDS)
@pytest.mark.parametrize("which", WITH_CARD)
def test_a_release_s_and_a_contract_s_card_are_cards(entity: str, which: str) -> None:
    """Every answer that carries a card, for a card of each kind the hub has: taken for what
    it says, as for a task's card, and the card is the one named."""
    card = hub_id(entity)
    was = approvedhead.decide(Hub(ON, WHOLE[which]), 2045, APPROVED)
    now = approvedhead.decide(Hub(ON, {**WHOLE[which], "card": card}), 2045, APPROVED)
    assert (now.case, now.head, now.reason) == (was.case, was.head, was.reason)
    assert now.reason != "read_refused"
    if which in ("approved", "not_observed", "not_approved"):
        assert now.card == card
    if now.message is not None and which != "off":
        assert f"({card})" in now.message


@pytest.mark.parametrize("kind", ["agent", "human"])
@pytest.mark.parametrize("state", ["open", "merged", "closed"])
@pytest.mark.parametrize("entity", CARD_KINDS)
def test_one_answer_for_each_value_the_hub_can_put_there(
    entity: str, state: str, kind: str
) -> None:
    """Each card prefix, each state and each kind of member at least once in an answer that
    names a head, with ids in the hub's own form over its whole alphabet, the largest
    number, count and seq, and a reported head of 40 hex: taken, and the head is the one."""
    entries = [
        {"by": hub_id(kind, "0"), "kind": kind, "head": APPROVED, "seq": 1},
        {"by": hub_id(kind), "kind": kind, "head": APPROVED, "seq": 2**63 - 1},
    ]
    body = answer(pr=INT_MAX, card=hub_id(entity), observed={"state": state, "head_sha": APPROVED},
                  approvals=entries)  # fmt: skip
    decision = approvedhead.decide(Hub(project(INT_MAX), body), INT_MAX, None)
    assert (decision.case, decision.head, decision.card) == (3, APPROVED, hub_id(entity))
    for reason in ("off", *approvedhead.REASONS):  # and each reason, on a card of this kind
        card = None if reason in ("no_card", "several_cards") else hub_id(entity)
        said = none(reason, card=card)
        if reason == "not_approved":
            said["observed"] = {"state": state, "head_sha": APPROVED}
        got = approvedhead.decide(Hub(ON, said), 2045, APPROVED)
        assert (got.case, got.reason) == ((2, None) if reason == "off" else (4, reason))


@runs_gh
@pytest.mark.parametrize("entity", CARD_KINDS)
@pytest.mark.parametrize("which", ["approved", "off"])
def test_a_merge_for_a_card_of_each_kind_goes_through_the_command(
    lead: dict[str, Any], which: str, entity: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """The two answers a merge follows, for a task's, a release's and a contract's card: gh
    merges the approved head, and with `off` the head named."""
    hub_says(monkeypatch, ON, {**WHOLE[which], "card": hub_id(entity)})
    head = APPROVED if which == "approved" else SHA
    forge_head(lead, head)
    assert cli.main([*NAMED, head]) == 0
    call = ran(lead)
    assert call is not None and call["argv"] == merged_with(head)


def test_the_project_read_keeps_its_one_path_without_the_key() -> None:
    """§13, case (1), as ruled: in the project read alone a key left out says something, a
    hub that predates the rule, and only the key `head_approvals` of a `policy` object that
    is there. A `policy` left out is case 6, as a `policy` that is null."""
    assert approvedhead.decide(Hub(OLDER), 2045, SHA).case == 1
    assert approvedhead.decide(Hub({"full_name": PROJECT}), 2045, SHA).case == 6
    assert approvedhead.decide(Hub({"policy": None}), 2045, SHA).case == 6


@pytest.mark.parametrize("number", [0, -1, True, False, "2045", 2045.0, None])
def test_a_number_that_is_no_pull_requests_is_the_callers_mistake(number: Any) -> None:
    """The first review's note on #2839: the decision checks its own arguments. A number
    that is no integer from 1 up, a boolean among them, raises before any read; it is no
    case of §13, since a command checks what was typed before it calls."""
    asked = Hub(ON, answer(pr=number))
    with pytest.raises(ValueError, match="integer from 1 up"):
        approvedhead.decide(asked, number, APPROVED)
    assert asked.asked == []


@pytest.mark.parametrize("given", [1, True, b"d" * 40, ["d" * 40], "", APPROVED + "\n"])
def test_a_head_named_that_is_no_full_commit_id_refuses_before_any_read(given: Any) -> None:
    asked = Hub(project(0))
    decision = approvedhead.decide(asked, 2045, given)
    assert (decision.case, decision.head, decision.reason) == (0, None, "head_format")
    assert asked.asked == []


def test_the_pull_request_is_shown_as_the_forge_writes_it() -> None:
    """The decision knows no forge: a caller names how its forge writes the request."""
    decision = approvedhead.decide(Hub(ON, none("no_card")), 2045, None, shown="!2045")
    assert decision.message == (
        "not merged: !2045 has no approved head (no_card: no card's report names this pull"
        " request)"
    )


# --- the reads over a signing client (`approvedhead.reads`) ---


class Client:
    """A signing client's `call`: answers by path, raises what is an exception."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def call(self, method: str, path: str, **options: Any) -> Any:
        self.calls.append((method, path, options))
        found = self.answers[path]
        if isinstance(found, Exception):
            raise found
        return found


def path(*parts: str) -> str:
    return "/".join(["/projects/" + PROJECT, *parts])


def unreached() -> hub.HubError:
    return hub.unreached("https://hub.example", TimeoutError("timed out"))


def error(code: Any, status: int | None) -> hub.HubError:
    return hub.HubError(f"GET /api/v1/x: {code}: no", code=code, status=status)


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (error("not_found", 404), Answer(REFUSED, status=404, code="not_found")),
        (error("forbidden", 403), Answer(REFUSED, status=403, code="forbidden")),
        (error(None, 502), Answer(REFUSED, status=502, code="HTTP 502")),  # a proxy's page
        (error("Not Found\x1b[2J", 404), Answer(REFUSED, status=404, code="HTTP 404")),
        (error("x" * 80, 400), Answer(REFUSED, status=400, code="HTTP 400")),
        (error(None, 302), Answer(REFUSED, status=302, code="HTTP 302")),  # a redirect, refused
        # a `200` the client could not read as JSON, or one past its size limit
        (hub.HubError("GET /api/v1/x: the hub answered with invalid JSON"), Answer(UNREADABLE)),
        (hub.too_large("GET /api/v1/x"), Answer(UNREADABLE)),
    ],
)
def test_every_way_a_read_fails_becomes_an_answer(raised: hub.HubError, expected: Answer) -> None:
    read = approvedhead.reads(Client({path(): raised}).call, path)
    assert read() == expected


@pytest.mark.parametrize(
    "got", [ON, None, (200,), (200, ON, None), ("200", ON), (True, ON), [200, ON]]
)
def test_a_call_that_gives_no_status_and_body_is_no_answer_read(got: Any) -> None:
    """The client gives `(status, body)` with `with_status`; anything else is never taken
    for a body, so it can stand for no setting and no head."""
    read = approvedhead.reads(Client({path(): got}).call, path)
    assert read() == Answer(UNREADABLE)
    assert approvedhead.decide(read, 2045, SHA).case == 6


def test_a_read_that_met_no_answer_is_unreached_and_never_a_refusal() -> None:
    got = approvedhead.reads(Client({path(): unreached()}).call, path)()
    assert got.kind == UNREACHED and got.status is None and got.code is None
    assert got.detail == "cannot reach https://hub.example: timed out"


def test_the_reads_are_two_gets_taken_with_their_status() -> None:
    """The project, then the approved head of the number, below the project's own path; the
    status comes with each, so that only a `200` is taken."""
    client = Client({path(): (200, ON), path(*READ): (200, answer())})
    decision = approvedhead.decide(approvedhead.reads(client.call, path), 2045, None)
    assert decision.head == APPROVED and decision.approved
    assert client.calls == [
        ("GET", "/projects/" + PROJECT, {"with_status": True}),
        ("GET", "/projects/" + PROJECT + "/pulls/2045/approved-head", {"with_status": True}),
    ]


@pytest.mark.parametrize(
    ("first", "second", "case"),
    [
        (error("not_found", 404), None, 6),  # never an older hub: only a `200` without the key
        (error("forbidden", 403), None, 6),
        (hub.HubError("the hub answered with invalid JSON"), None, 6),
        (unreached(), None, 7),
        ((200, ON), error("not_found", 404), 5),  # a hub with the field and not yet the read
        ((200, ON), unreached(), 7),
        ((204, None), None, 6),
        ((200, ON), (204, None), 5),
    ],
)
def test_no_failed_read_merges(first: Any, second: Any, case: int) -> None:
    client = Client({path(): first, path(*READ): second})
    decision = approvedhead.decide(approvedhead.reads(client.call, path), 2045, SHA)
    assert decision.head is None and decision.case == case
    assert len(client.calls) == (1 if second is None else 2)


# --- `report._hub_reads`: the placement's own session ---


def _session(monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any]) -> Client:
    """The placement's session as Session.through would read it (test_ghpr.py's `_session`),
    its client answering by path."""
    client = Client(answers)

    class FakeSession:
        def __init__(self) -> None:
            self.client = client
            self.data = {"member_id": "agt-lead", "full_name": PROJECT}

        def project_path(self, *parts: str) -> str:
            return path(*parts)

    def through(root: Path, top: int, options: session_module.Options) -> FakeSession:
        client.calls.append(("through", f"{root}:{top}", {}))
        return FakeSession()

    monkeypatch.setattr(session_module.Session, "through", through)
    monkeypatch.delenv("MAITY_PLACEMENT", raising=False)
    monkeypatch.delenv("MAITY_STATE_DIR", raising=False)
    return client


def test_the_merges_reads_are_signed_by_the_placements_own_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As the role read: the session read through the checked `.git` before any call, then
    the two reads on its client, below the project its state names."""
    client = _session(monkeypatch, {path(): (200, ON), path(*READ): (200, answer())})
    read = report._hub_reads(ROOT, OPENED)
    assert client.calls == [("through", f"{ROOT}:-1", {})]  # no read before it is asked for
    assert approvedhead.decide(read, 2045, None).head == APPROVED
    assert [call[:2] for call in client.calls[1:]] == [
        ("GET", "/projects/" + PROJECT),
        ("GET", "/projects/" + PROJECT + "/pulls/2045/approved-head"),
    ]


def test_the_merges_reads_refuse_where_the_role_read_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never for an agent served with `--for`, never without the checked `.git`, never under
    a placement with MAITY_STATE_DIR set, never with a state that names no project, and a
    session that cannot be read is a refusal, not an error."""
    client = _session(monkeypatch, {})
    with pytest.raises(ghpr.Refused, match="--for"):
        report._hub_reads(ROOT, OPENED, session_module.Options(for_target="agt-other"))
    with pytest.raises(ghpr.Refused, match="checked .git"):
        report._hub_reads(ROOT, None)
    assert client.calls == []
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    monkeypatch.setenv("MAITY_STATE_DIR", "/elsewhere")
    with pytest.raises(ghpr.Refused, match="MAITY_STATE_DIR"):
        report._hub_reads(ROOT, OPENED)
    monkeypatch.delenv("MAITY_PLACEMENT")
    monkeypatch.delenv("MAITY_STATE_DIR")

    def no_state(*_: Any) -> Any:
        raise state.StateError("the placement's state names no hub; run `maity resume`")

    def no_credential(*_: Any) -> Any:
        raise sign.CredentialFormatError("not a credential")

    def no_hub_url(*_: Any) -> Any:  # what `hub.hub_base` raises for a stored URL it refuses
        raise hub.HubError("not a hub URL: ftp://hub.example")

    for through in (no_state, no_credential, no_hub_url):
        monkeypatch.setattr(session_module.Session, "through", through)
        with pytest.raises(ghpr.Refused, match="could not read the placement's session"):
            report._hub_reads(ROOT, OPENED)

    class NoProject:
        data = {"member_id": "agt-lead", "full_name": "maity"}  # a slug alone

    monkeypatch.setattr(session_module.Session, "through", lambda *_: NoProject())
    with pytest.raises(ghpr.Refused, match="names no project"):
        report._hub_reads(ROOT, OPENED)


# --- `maity gh pr merge` on the decision ---

MERGE = ["gh", "pr", "merge", "2045", "--subject", "s", "--body", "b"]
NAMED = [*MERGE, "--match-head-commit"]


def merged_with(head: str) -> list[str]:
    """gh's argument list of a merge pinned to `head`."""
    return ["pr", "merge", f"--repo={REPOSITORY}", "--squash", f"--match-head-commit={head}",
            "--subject=s", "--body-file=-", "--", "2045"]  # fmt: skip


def forge_head(lead: dict[str, Any], head: str) -> None:  # noqa: F811 - the fixture's value
    (lead["reads"] / "queue.json").write_text(json.dumps(queue_answer(headRefOid=head)))


def not_merged(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """The one line of a merge the hub's answers do not allow, with the exit code of the
    command's other refusals."""
    assert cli.main(argv) == session_module.EXIT_REFUSED
    seen = capsys.readouterr()
    assert seen.out == ""
    return seen.err


def hub_says(monkeypatch: pytest.MonkeyPatch, first: Any, second: Any = None) -> None:
    monkeypatch.setattr(report, "_hub_reads", hub_reads(first, second))


@runs_gh
@pytest.mark.parametrize(
    "first", [RULE_OFF, project(0), OLDER], ids=["off", "off, a full policy", "older hub"]
)
def test_with_the_rule_off_or_an_older_hub_the_merge_is_todays(
    lead: dict[str, Any], first: Any, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Cases (1) and (2): the lead's sha is the one gh guards, the argument list is the one
    of before the rule, the project is read once and no approved head is read (the stand-in
    fails the test if it were); without a sha nothing is merged and gh is asked nothing."""
    hub_says(monkeypatch, first)
    assert cli.main([*NAMED, SHA]) == 0
    call = ran(lead)
    assert call is not None and call["argv"] == merged_with(SHA) and call["stdin"] == "b"
    assert HUB_READS == [()] and merge_reads(lead) == [QUEUE_READ] and ROLE_READS == ["read"]
    lead["log"].unlink()
    capsys.readouterr()
    why = "this hub knows no" if first is OLDER else "the project asks for no"
    why += " approved head"
    assert not_merged(MERGE, capsys) == f"maity: not merged: #2045: {why}, {NAME_IT}\n"
    assert ran(lead) is None and merge_reads(lead) == [QUEUE_READ]  # no second read of GitHub


@runs_gh
@pytest.mark.parametrize("named", [None, APPROVED], ids=["none named", "the same named"])
def test_with_the_rule_on_the_merge_is_pinned_to_the_hubs_approved_head(
    lead: dict[str, Any], named: str | None, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Case (3): gh gets the approved head in `--match-head-commit`, where the lead's sha
    stood, and GitHub's own read is held to that head too."""
    hub_says(monkeypatch, ON, answer())
    forge_head(lead, APPROVED)
    assert cli.main(MERGE if named is None else [*NAMED, named]) == 0
    call = ran(lead)
    assert call is not None and call["argv"] == merged_with(APPROVED)
    assert HUB_READS == [(), READ] and merge_reads(lead) == [QUEUE_READ]


def test_a_head_named_that_is_not_the_approved_one_is_refused_naming_both(
    lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Case (3): the lead's own sha never replaces the hub's. GitHub's head is the lead's
    here, so a merge of it would have passed every forge check."""
    hub_says(monkeypatch, ON, answer())
    forge_head(lead, SHA)
    assert not_merged([*NAMED, SHA], capsys) == (
        f"maity: not merged: #2045 ({CARD}): the head named, {SHA}, is not the approved head"
        f" {APPROVED}\n"
    )
    assert ran(lead) is None and merge_reads(lead) == []  # gh was asked nothing


@runs_gh
def test_a_pull_request_that_moved_off_the_approved_head_is_not_merged(
    lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Case (3), the head guard: the hub approves one head and GitHub's is another now. The
    merge is held to the approved head, so it is refused; the newer head is never merged."""
    hub_says(monkeypatch, ON, answer())
    forge_head(lead, OTHER)
    assert cli.main(MERGE) == session_module.EXIT_REFUSED
    err = capsys.readouterr().err
    assert f"pull request 2045's head is not {APPROVED}" in err and "read it again" in err
    assert ran(lead) is None and merge_reads(lead) == [QUEUE_READ]


@pytest.mark.parametrize("key", approvedhead.ANSWER_KEYS)
@pytest.mark.parametrize("which", ["approved", "off"])
@pytest.mark.parametrize("named", [APPROVED, None], ids=["a head named", "none named"])
def test_an_answer_with_a_key_left_out_merges_nothing_through_the_command(
    lead: dict[str, Any], which: str, key: str, named: str | None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """The second review's finding on #2839, through the command: the two answers a merge
    can follow, an approved head and `off`, each without one of its keys (`reason` among
    them, whose absence once read as `null`). Exit 4 with case 5's line, and gh is started
    for nothing, though GitHub's head is the one named and every forge check would pass."""
    hub_says(monkeypatch, ON, without(WHOLE[which], key))
    forge_head(lead, APPROVED)
    argv = MERGE if named is None else [*NAMED, named]
    assert not_merged(argv, capsys) == (
        f"maity: not merged: {GAVE_NONE} (an answer of another shape)\n"
    )
    assert ran(lead) is None and merge_reads(lead) == [] and HUB_READS == [(), READ]


@pytest.mark.parametrize(
    "body", [row[2] for row in MERGING], ids=[f"{row[0]}: {row[1]}" for row in MERGING]
)
def test_an_answer_that_is_not_whole_merges_nothing_through_the_command(
    lead: dict[str, Any], body: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """The closure review of #2839, through the command: every broken form of the two
    answers a merge can follow, an approved head and `off`. Exit 4, and gh is started for
    nothing, though the head named is GitHub's and the one the answer was made around."""
    hub_says(monkeypatch, ON, body)
    forge_head(lead, APPROVED)
    assert cli.main([*NAMED, APPROVED]) == session_module.EXIT_REFUSED
    seen = capsys.readouterr()
    assert seen.out == "" and seen.err.startswith(f"maity: not merged: {GAVE_NONE} (an answer")
    assert ran(lead) is None and merge_reads(lead) == [] and HUB_READS == [(), READ]


@runs_gh
@pytest.mark.parametrize("which", ["with a card and an observation", "with neither"])
def test_off_from_the_hub_merges_the_head_named_with_or_without_a_card(
    lead: dict[str, Any], which: str, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The lead's note: the hub says `off` with the card and the observation as they stand,
    or with none; both are the crossing, and the head named is merged."""
    body = none("off")
    if which == "with neither":
        body = {**body, "card": None, "report_head": None, "observed": None}
    hub_says(monkeypatch, ON, body)
    assert cli.main([*NAMED, SHA]) == 0
    call = ran(lead)
    assert call is not None and call["argv"] == merged_with(SHA)


REFUSALS = [(row[0], row[1], row[2], row[7]) for row in ROWS if row[4] in (4, 5, 6, 7)]


@pytest.mark.parametrize(
    ("first", "second", "line"), [r[1:] for r in REFUSALS], ids=[r[0] for r in REFUSALS]
)
@pytest.mark.parametrize("argv", [MERGE, [*NAMED, APPROVED]], ids=["none named", "a head named"])
def test_every_other_answer_of_the_hub_merges_nothing(
    lead: dict[str, Any], argv: list[str], first: Any, second: Any, line: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Cases (4) to (7) through the command, each with its line and exit 4: gh is started for
    nothing, not even for its read of the pull request, and under (6) and a project the hub
    did not answer for, no approved head is read. GitHub's head is the one named, so nothing
    but the hub's answer stands between the call and a merge."""
    hub_says(monkeypatch, first, second)
    forge_head(lead, APPROVED)
    assert not_merged(argv, capsys) == f"maity: not merged: {line}\n"
    assert ran(lead) is None and merge_reads(lead) == []
    assert HUB_READS == ([()] if second is None else [(), READ])
    assert ROLE_READS == ["read"]


@runs_gh
def test_a_policy_set_to_0_between_the_two_reads_is_honoured_from_the_hubs_own_answer(
    lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """The crossing: a key above 0, then §11.7's `200` with `reason: off`. As case (2): the
    lead's sha is merged and stays required."""
    hub_says(monkeypatch, ON, none("off"))
    assert cli.main([*NAMED, SHA]) == 0
    call = ran(lead)
    assert call is not None and call["argv"] == merged_with(SHA)
    lead["log"].unlink()
    capsys.readouterr()
    assert "the project asks for no approved head" in not_merged(MERGE, capsys)
    assert ran(lead) is None


def test_the_hub_is_asked_for_the_head_only_after_the_grant_and_the_role(
    lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """A member who is no manager is refused as before, with no read of the project; so is
    a placement without the lead record."""
    hub_says(monkeypatch, ON, answer())
    monkeypatch.setattr(report, "_hub_role", lambda *_: "coder")
    assert cli.main(MERGE) == session_module.EXIT_REFUSED
    assert "manager or built on it" in capsys.readouterr().err and HUB_READS == []
    lead["lead_record"].unlink()
    assert cli.main(MERGE) == session_module.EXIT_REFUSED
    assert "grants no lead commands" in capsys.readouterr().err and HUB_READS == []
    assert ran(lead) is None and merge_reads(lead) == []


@pytest.mark.parametrize(
    ("argv", "words"),
    [
        (["gh", "pr", "merge", "x", "--subject", "s", "--body", "b"], "by its number"),
        ([*NAMED, APPROVED[:8]], "40 lowercase hex characters"),
        (["gh", "pr", "merge", "2045", "--subject", " ", "--body", "b"], "--subject"),
    ],
)
def test_the_commands_own_checks_come_before_any_read_of_the_hub(
    lead: dict[str, Any], argv: list[str], words: str, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    hub_says(monkeypatch, ON, answer())
    assert cli.main(argv) == session_module.EXIT_REFUSED
    assert words in capsys.readouterr().err
    assert HUB_READS == [] and ran(lead) is None and merge_reads(lead) == []


def test_a_merge_without_the_hubs_reads_is_refused() -> None:
    """Fail closed, as `check_role` without a role read: no reads, no merge."""
    args = argparse.Namespace(selector="2045", head_commit=SHA, subject="s", body="b",
                              body_file=None)  # fmt: skip
    with pytest.raises(ghpr.Refused, match="needs the project's policy from the hub"):
        ghpr.merge_command(args, ROOT, REPOSITORY, "/usr/bin/gh", None, None)


def test_a_session_that_cannot_be_read_merges_nothing(
    lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip

    def no_session(*_: Any) -> Any:
        raise ghpr.Refused("the merge could not read the placement's session: no hub")

    monkeypatch.setattr(report, "_hub_reads", no_session)
    forge_head(lead, SHA)
    assert cli.main([*NAMED, SHA]) == session_module.EXIT_REFUSED
    assert "could not read the placement's session" in capsys.readouterr().err
    assert ran(lead) is None and merge_reads(lead) == []


def test_the_help_and_the_allowed_shapes_say_when_the_head_is_required() -> None:
    assert "[--match-head-commit <sha>]" in ghpr.ALLOWED
    assert "policy.head_approvals above 0" in ghpr.ALLOWED
