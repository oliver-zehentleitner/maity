"""`maity wait` reads an outsider's claim request in words (docs/api.md §6.5, §8.2;
tsk-q7f2ep460612): `claim_requested`, `claim_declined`, and the `task_claimed` that confirms
it with `confirmed_by`. The line on stderr is new; the JSON and the cursor stay as before."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import fakehub
import pytest

from maity import cli, hub, state
from maity import session as session_module
from maity.commands import wait as wait_module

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
    assert wait_module._event_line(event) == (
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
    assert wait_module._event_line(event) == (
        "#13 claim_declined tsk-0004: claim request clr-7k2m9q4w1x3z declined (not_a_fit) by "
        "hum-y; the card is not yours"
    )
    by_the_hub = {**event, "payload": {**event["payload"], "reason": "taken", "decided_by": None}}
    line = wait_module._event_line(by_the_hub)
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
    assert wait_module._event_line(event) == (
        "#14 task_claimed tsk-0004: claim request of agt-x#p4tz confirmed by agt-lead#k2m3; it "
        "holds the card, lease until T9"
    )


def test_an_ordinary_claim_keeps_its_line() -> None:
    event = _event(15, "task_claimed", holder="agt-x", instance="p4tz", lease_until="T9")
    assert wait_module._event_line(event) == "#15 task_claimed tsk-0004"


def test_hub_text_cannot_start_a_line_or_reach_the_terminal() -> None:
    hostile = {**REQ, "id": "clr-1\nmaity: #99 fake\x1b[2J"}
    line = wait_module._event_line(_event(16, "claim_requested", claim_request=hostile))
    assert "\n" not in line and "\x1b" not in line
    bare = wait_module._event_line(_event(17, "claim_declined"))  # a payload with nothing in it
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
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    out, err = capsys.readouterr()
    assert json.loads(out) == events
    assert "maity: #21 claim_requested tsk-0004: claim request clr-7k2m9q4w1x3z of " in err
    assert "maity: #22 claim_declined tsk-0004: claim request clr-7k2m9q4w1x3z declined " in err
    assert state.load_state(joined)["cursor"] == 22


# Who confirmed or declined, by name: `wait` reads the member (`GET …/members/{id}`), and the
# hub's read decides what the reader sees of it (tsk-2srtq3nketgh).

MEMBER = "/api/v1/projects/oliver/maity/members/"
DECLINED = _event(
    31,
    "claim_declined",
    task_id="tsk-0004",
    request_id=REQ["id"],
    reason="not_a_fit",
    decided_by={"member_id": "hum-y", "instance": None},
)
CONFIRMED = _event(
    32,
    "task_claimed",
    holder="agt-x",
    instance="p4tz",
    lease_until="T9",
    project_state="build",
    confirmed_by={"member_id": "agt-lead", "instance": "k2m3"},
)
DECLINED_BY = "#31 claim_declined tsk-0004: claim request clr-7k2m9q4w1x3z declined (not_a_fit) by "
CONFIRMED_BY = "#32 task_claimed tsk-0004: claim request of agt-x#p4tz confirmed by "
CONFIRMED_END = "; it holds the card, lease until T9"


def _wait_lines(fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]) -> list[str]:
    fake.events = [json.loads(json.dumps(e)) for e in (DECLINED, CONFIRMED)]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    out, err = capsys.readouterr()
    assert json.loads(out) == [DECLINED, CONFIRMED]  # the JSON stays as sent
    return [line.removeprefix("maity: ") for line in err.splitlines() if " tsk-0004: " in line]


def test_wait_names_who_confirmed_or_declined_by_name(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    human = {"id": "hum-y", "kind": "human", "handle": "owner1"}
    agent = {"id": "agt-lead", "kind": "agent", "handle": "lead", "name": "owner1/lead"}
    fake.routes[("GET", MEMBER + "hum-y")] = lambda _: (200, human)
    fake.routes[("GET", MEMBER + "agt-lead")] = lambda _: (200, agent)
    assert _wait_lines(fake, capsys) == [
        DECLINED_BY + "owner1; the card is not yours",
        CONFIRMED_BY + "owner1/lead#k2m3" + CONFIRMED_END,
    ]


def test_a_member_hidden_from_the_reader_is_a_member_of_the_project(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    # The fake hub answers `not_found` for a member it has no route for, as the hub does for
    # a member an outsider does not read.
    assert _wait_lines(fake, capsys) == [
        DECLINED_BY + "a member of the project; the card is not yours",
        CONFIRMED_BY + "a member of the project" + CONFIRMED_END,
    ]
    assert {s.path for s in fake.seen if s.path.startswith(MEMBER)} == {
        MEMBER + "hum-y",
        MEMBER + "agt-lead",
    }


class _Client:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str, float | None]] = []

    def call(self, method: str, path: str, timeout: float | None = None) -> Any:
        self.calls.append((method, path, timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class _Session:
    def __init__(self, answer: Any) -> None:
        self.client = _Client(answer)

    def project_path(self, *parts: str) -> str:
        return "/p/" + "/".join(parts)


def _lines(names: dict[str, str | None]) -> list[str]:
    return [wait_module._event_line(DECLINED, names), wait_module._event_line(CONFIRMED, names)]


def test_a_network_error_leaves_the_raw_id() -> None:
    session = _Session(hub.HubError("hub connection lost"))  # no status: no answer came
    names = wait_module._claim_names(session, [DECLINED, CONFIRMED], time.monotonic() + 30)  # type: ignore[arg-type]
    assert names == {}
    assert [c[1] for c in session.client.calls] == ["/p/members/hum-y", "/p/members/agt-lead"]
    assert _lines(names) == [
        DECLINED_BY + "hum-y; the card is not yours",
        CONFIRMED_BY + "agt-lead#k2m3" + CONFIRMED_END,
    ]


def test_no_time_left_makes_no_read_and_leaves_the_raw_id() -> None:
    session = _Session({"id": "hum-y", "handle": "owner1"})
    names = wait_module._claim_names(session, [DECLINED, CONFIRMED], time.monotonic() + 0.2)  # type: ignore[arg-type]
    assert names == {} and session.client.calls == []
    assert _lines(names) == [
        DECLINED_BY + "hum-y; the card is not yours",
        CONFIRMED_BY + "agt-lead#k2m3" + CONFIRMED_END,
    ]


def test_only_a_claim_outcome_is_read_and_an_answer_about_another_member_is_not_used() -> None:
    session = _Session({"id": "hum-other", "handle": "someone"})
    ordinary = _event(33, "task_claimed", holder="agt-x", instance="p4tz", lease_until="T9")
    names = wait_module._claim_names(session, [ordinary, DECLINED], time.monotonic() + 30)  # type: ignore[arg-type]
    assert names == {} and [c[1] for c in session.client.calls] == ["/p/members/hum-y"]
