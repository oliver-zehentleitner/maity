"""docs/api.md §7, §8.2, §8.5, §20.8: a forward of a request to a member wakes that member,
and a redaction replaces the forward's payload with §8.5's tombstone, which the wake rule's
`request_forwarded` branch does not match. tsk-esbgktb5q6v2, step 1, a test only: the holder
(an admin agent) has not read past the forward, the forward is redacted (by the event's own
redaction, §8.5, and by its jour fixe proposal's redaction, §20.8), and the test shows what
the holder's wait and resume show. A second, unredacted forward to the same holder is the
control."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, func, select

from maity_hub import clock, listening
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_jour_fixe_exchange import Round, rounds_path
from tests.test_jour_fixe_triage import TO_OWNER, report
from tests.test_request_forwarding import forward
from tests.test_requests import asked

REQUESTS_PATH = "/projects/maintainer/maity/requests"
EVENTS_PATH = "/projects/maintainer/maity/events"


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
def reporting(make_client: ClientFactory, migrated: Engine, now: list[datetime]) -> Round:
    """A round whose exchange closed, so its moderator can file the report."""
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    round_ = Round(owner, make_client, migrated, now)
    assert round_.statement().status_code == 201
    round_.tick()
    return round_


def _head(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.max(t.event.c.seq))).scalar_one() or 0)


def _rows(engine: Engine, after: int) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.seq > after).order_by(t.event.c.seq))
        )


def _forward_seq(engine: Engine, request_id: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                select(t.event.c.seq).where(
                    t.event.c.kind == "request_forwarded",
                    t.event.c.subject_type == "request",
                    t.event.c.subject_id == request_id,
                )
            ).scalar_one()
        )


def _notice_seqs(engine: Engine, seq: int) -> set[int]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                select(t.event.c.seq).where(
                    t.event.c.kind == "event_redacted",
                    t.event.c.subject_type == "event",
                    t.event.c.subject_id == str(seq),
                )
            ).scalars()
        )


def _two_jour_fixe_requests(round_: Round) -> tuple[str, str]:
    proposals = [
        {**TO_OWNER, "title": title, "reason": reason, "statement_proposal_id": None}
        for title, reason in (
            ("Rotate the deploy key", "the old one is two years old"),
            ("Retire the staging cluster", "it costs nine hundred a month"),
        )
    ]
    filed = report(round_, proposals=proposals)
    assert filed.status_code == 200, filed.text
    first, second = filed.json()["requests"]
    return first, second


def _seen(items: list[dict[str, Any]]) -> list[tuple[int, str, bool]]:
    return [(int(e["seq"]), e["kind"], bool(e.get("redacted"))) for e in items]


@pytest.mark.parametrize("path", ["event", "jour_fixe_proposal"])
def test_a_redacted_forward_and_the_holders_wait_and_resume(
    path: str, reporting: Round, make_client: ClientFactory
) -> None:
    round_, engine = reporting, reporting.engine
    owner = round_.owner
    holder = flow.agent(make_client, owner, role="admin")  # an admin agent holds (§7, "Agents")
    if path == "jour_fixe_proposal":
        redacted_request, control_request = _two_jour_fixe_requests(round_)
    else:
        asker = flow.agent(make_client, owner)
        redacted_request = asked(asker)["id"]
        control_request = asked(asker)["id"]

    before = _head(engine)  # the holder has read nothing past here
    moved = forward(owner, {"id": redacted_request}, holder.id)
    assert moved.status_code == 200, moved.text
    assert moved.json()["holder"] == holder.id
    forward_seq = _forward_seq(engine, redacted_request)

    if path == "event":
        done = owner.post(f"{EVENTS_PATH}/{forward_seq}/redact", {"reason": "a secret"})
    else:
        done = owner.post(
            rounds_path(round_.id, "/redact"), {"target": "proposal:r1", "reason": "a secret"}
        )
    assert done.status_code == 200, done.text
    stored = {r.seq: r for r in _rows(engine, before)}
    assert stored[forward_seq].redacted, "the forward is the tombstone"
    notices = _notice_seqs(engine, forward_seq)
    assert len(notices) == 1

    # The holder's wait (§8.3): the events past `before` that wake it.
    waited = holder.get(f"{EVENTS_PATH}?after={before}&limit=200&wait=1")
    assert waited.status_code == 200, waited.text
    wait_seen = _seen(waited.json()["items"])
    # The holder's resume (§5.2) from the same place.
    packet = holder.resume(cursor=before)
    assert packet.status_code == 200, packet.text
    resume_seen = _seen(packet.json()["events"]["items"])
    to_answer = {r["id"] for r in packet.json()["requests"]["to_answer"]}
    inbox = {r["id"] for r in holder.get(f"{REQUESTS_PATH}?to=me").json()["items"]}

    # The control: a second, unredacted forward to the same holder.
    control = forward(owner, {"id": control_request}, holder.id)
    assert control.status_code == 200, control.text
    assert control.json()["holder"] == holder.id
    control_seq = _forward_seq(engine, control_request)
    waited_again = holder.get(f"{EVENTS_PATH}?after={before}&limit=200&wait=1")
    assert waited_again.status_code == 200, waited_again.text
    control_wait = _seen(waited_again.json()["items"])
    packet_again = holder.resume(cursor=before)
    control_resume = _seen(packet_again.json()["events"]["items"])
    control_to_answer = {r["id"] for r in packet_again.json()["requests"]["to_answer"]}
    control_inbox = {r["id"] for r in holder.get(f"{REQUESTS_PATH}?to=me").json()["items"]}

    shown_lines = [
        f"path={path}",
        f"before={before} forward={forward_seq} notices={sorted(notices)}",
        f"wait after the redaction: {wait_seen}",
        f"resume events after the redaction: {resume_seen}",
        f"redacted request in resume requests.to_answer: {redacted_request in to_answer}",
        f"redacted request in inbox GET requests?to=me: {redacted_request in inbox}",
        f"control forward={control_seq}",
        f"wait after the control: {control_wait}",
        f"resume events after the control: {control_resume}",
        f"control request in resume requests.to_answer: {control_request in control_to_answer}",
        f"control request in inbox GET requests?to=me: {control_request in control_inbox}",
    ]
    shown = "\n".join(shown_lines)
    print(shown)

    wait_seqs = {seq for seq, _, _ in wait_seen}
    wait_kinds = {seq: kind for seq, kind, _ in wait_seen}
    control_wait_kinds = {seq: kind for seq, kind, _ in control_wait}
    # The control wakes the holder: the unredacted forward itself is in its wait.
    assert control_wait_kinds.get(control_seq) == "request_forwarded", shown
    assert control_request in control_to_answer and control_request in control_inbox, shown
    # The tombstoned forward itself wakes nobody ...
    assert forward_seq not in wait_seqs, shown
    # ... but the holder is woken by the forward's `event_redacted` notice (case 2 of the card).
    assert notices <= wait_seqs and all(wait_kinds[n] == "event_redacted" for n in notices), shown
    # Its resume lists the tombstoned forward and the notice, and the request is in the
    # resume's `requests.to_answer` and in the inbox.
    resume_rows = {seq: (kind, redacted) for seq, kind, redacted in resume_seen}
    assert resume_rows.get(forward_seq) == ("request_forwarded", True), shown
    assert all(resume_rows.get(n, (None,))[0] == "event_redacted" for n in notices), shown
    assert redacted_request in to_answer and redacted_request in inbox, shown
