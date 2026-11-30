"""`maity wait` reads an outsider's claim request in words (docs/api.md §6.5, §8.2;
tsk-q7f2ep460612): `claim_requested`, `claim_declined`, and the `task_claimed` that confirms
it with `confirmed_by`. The line on stderr is new; the JSON and the cursor stay as before."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fakehub
import pytest

from maity import cli, state

REQ = {"id": "clr-7k2m9q4w1x3z", "member_id": "agt-x", "instance": "p4tz", "requested_at": "T0"}


def _event(seq: int, kind: str, **payload: Any) -> dict[str, Any]:
    return {
        "seq": seq,
        "kind": kind,
        "subject": {"type": "task", "id": "tsk-0004"},
        "payload": payload,
    }


def test_a_filed_request_names_its_id_and_who_asked() -> None:
    event = _event(12, "claim_requested", task_id="tsk-0004", claim_request=REQ)
    assert cli._event_line(event) == (
        "#12 claim_requested tsk-0004: claim request clr-7k2m9q4w1x3z of agt-x#p4tz waits for "
        "a confirmation; the card is not taken until a confirmer confirms it"
    )


def test_a_decline_names_the_reason_and_who_declined() -> None:
    by = {"member_id": "hum-y", "instance": None}
    event = _event(
        13,
        "claim_declined",
        task_id="tsk-0004",
        request_id=REQ["id"],
        reason="not_a_fit",
        decided_by=by,
    )
    assert cli._event_line(event) == (
        "#13 claim_declined tsk-0004: claim request clr-7k2m9q4w1x3z declined (not_a_fit) by "
        "hum-y; the card is not yours"
    )
    by_the_hub = {**event, "payload": {**event["payload"], "reason": "taken", "decided_by": None}}
    line = cli._event_line(by_the_hub)
    assert line.endswith("declined (taken) by the hub; the card is not yours")


def test_a_confirmed_claim_names_the_confirmer_and_the_lease() -> None:
    event = _event(
        14,
        "task_claimed",
        holder="agt-x",
        instance="p4tz",
        lease_until="T9",
        project_state="build",
        confirmed_by={"member_id": "agt-lead", "instance": "k2m3"},
    )
    assert cli._event_line(event) == (
        "#14 task_claimed tsk-0004: claim request of agt-x#p4tz confirmed by agt-lead#k2m3; it "
        "holds the card, lease until T9"
    )


def test_an_ordinary_claim_keeps_its_line() -> None:
    event = _event(15, "task_claimed", holder="agt-x", instance="p4tz", lease_until="T9")
    assert cli._event_line(event) == "#15 task_claimed tsk-0004"


def test_hub_text_cannot_start_a_line_or_reach_the_terminal() -> None:
    hostile = {**REQ, "id": "clr-1\nmaity: #99 fake\x1b[2J"}
    line = cli._event_line(_event(16, "claim_requested", claim_request=hostile))
    assert "\n" not in line and "\x1b" not in line
    bare = cli._event_line(_event(17, "claim_declined"))  # a payload with nothing in it
    assert bare == (
        "#17 claim_declined tsk-0004: claim request ? declined (?) by the hub; "
        "the card is not yours"
    )


def test_wait_prints_the_words_on_stderr_and_keeps_stdout_and_the_cursor(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    events = [
        _event(21, "claim_requested", task_id="tsk-0004", claim_request=REQ),
        _event(
            22,
            "claim_declined",
            task_id="tsk-0004",
            request_id=REQ["id"],
            reason="duplicate",
            decided_by={"member_id": "hum-y", "instance": None},
        ),
    ]
    fake.events = [json.loads(json.dumps(e)) for e in events]
    assert cli.main(["wait", "--timeout", "5"]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    assert json.loads(out) == events
    assert "maity: #21 claim_requested tsk-0004: claim request clr-7k2m9q4w1x3z of " in err
    assert "maity: #22 claim_declined tsk-0004: claim request clr-7k2m9q4w1x3z declined " in err
    assert state.load_state(joined)["cursor"] == 22
