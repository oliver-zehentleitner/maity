"""The request events of a redacted jour fixe proposal that were not all replaced
(docs/api.md §20.8): the hourly pass, and that it does what revision
20261205184453_request_tombstone does."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, text

import maity_hub
from maity_hub import clock, worker_runs
from maity_hub import tables as t
from maity_hub.jourfixe import redaction, worker
from tests import factory

PLACEHOLDER = "[redacted jour fixe proposal]"
TEXT = "Rotate the deploy key"


def _revision() -> ModuleType:
    name = "20261205184453_request_tombstone"
    path = Path(maity_hub.__file__).parent / "migrations" / "versions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Earlier:
    """A project whose round has one proposal redacted with only its request's created event
    replaced: the forward, the claim and the withdrawal as written, the ticker's decision
    item, an answer written after the redaction, and a second proposal that is not redacted;
    and a third, redacted, whose request is personal, with an event before and one after the
    notice of its created tombstone."""

    def __init__(self, engine: Engine, slug: str) -> None:
        self.engine = engine
        self.project = factory.project(engine, slug)
        self.redactor = factory.human(engine, f"{slug}-redactor")
        self.member = factory.membership(engine, self.project, "admin", human_id=self.redactor)
        self.mark = {"at": "2026-11-20T10:00:00Z", "by": self.redactor, "reason": "a secret"}
        self.request, self.open = f"req-{slug}", f"req-{slug}-open"
        self.personal = f"req-{slug}-personal"
        now = clock.now()

        def proposal(n: int, request_id: str, mark: dict[str, Any] | None) -> dict[str, Any]:
            return {"id": f"r{n}", "request_id": request_id, "redaction": mark}

        report = {
            "proposals": [
                proposal(1, self.request, self.mark),
                proposal(2, self.open, None),
                proposal(3, self.personal, self.mark),
            ]
        }
        with engine.begin() as conn:
            conn.execute(
                insert(t.jour_fixe_round).values(
                    id=f"jfx-{slug}", project_id=self.project, status="reported",
                    trigger="manual", scheduled_for=now, steps=[], invited=[], absent=[],
                    answers_received=0, posts=[], report=report, created_at=now,
                )
            )  # fmt: skip
        self.created = self.add("request_created", {"redacted": True, **self.mark}, redacted=True)
        for kind in ("request_forwarded", "request_claimed", "request_withdrawn"):
            self.add(kind, {"id": self.request, "title": TEXT, "summary": "two years old"})
        self.add("ticker", {"type": "decision", "text": f"Decided: {self.request}"})
        self.add(
            "event_redacted", {"seq": self.created, "reason": "a secret"},
            subject=("event", str(self.created)),
        )  # fmt: skip
        self.add("request_answered", {"id": self.request, "title": PLACEHOLDER, "summary": None})
        self.add(
            "request_forwarded", {"id": self.open, "title": TEXT}, subject=("request", self.open)
        )
        # A personal request's events show its id and status: one before the notice of its
        # created tombstone, one after it.
        about = ("request", self.personal)
        shown = {"id": self.personal, "personal": True, "status": "withdrawn"}
        tombstone = {"redacted": True, **self.mark}
        created = self.add("request_created", tombstone, redacted=True, subject=about)
        self.add("request_withdrawn", shown, subject=about)
        notice = {"seq": created, "reason": "a secret"}
        self.add("event_redacted", notice, subject=("event", str(created)))
        self.add("request_withdrawn", shown, subject=about)

    def add(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        redacted: bool = False,
        subject: tuple[str, str] | None = None,
    ) -> int:
        subject = subject or ("request", self.request)
        with self.engine.begin() as conn:
            key = conn.execute(
                insert(t.event).values(
                    project_id=self.project, kind=kind, at=clock.now(), subject_type=subject[0],
                    subject_id=subject[1], audience=["trust:admin"], payload=payload,
                    redacted=redacted,
                )
            ).inserted_primary_key  # fmt: skip
        assert key is not None
        return int(key[0])

    def events(self) -> list[Any]:
        with self.engine.connect() as conn:
            return list(
                conn.execute(
                    select(t.event)
                    .where(t.event.c.project_id == self.project)
                    .order_by(t.event.c.seq)
                )
            )

    def outcome(self) -> list[tuple[Any, ...]]:
        """What the project's events are, apart from what names this project or a moment."""
        seqs = {r.seq: n for n, r in enumerate(self.events())}

        def neutral(value: Any) -> Any:
            text = str(value).replace(self.request, "req").replace(self.open, "req-open")
            return text.replace(self.redactor, "hum")

        return [
            (
                r.kind,
                r.subject_type,
                seqs[int(r.subject_id)] if r.subject_type == "event" else neutral(r.subject_id),
                r.redacted,
                neutral({**r.payload, "seq": seqs.get(r.payload.get("seq"))}),
                r.audience,
                r.actor_membership == self.member,
            )
            for r in self.events()
        ]


def test_the_pass_completes_a_request_and_a_second_pass_writes_nothing(migrated: Engine) -> None:
    """The events written before the redaction get the tombstone of the stored redaction and
    one notice each, by the redactor's membership; the created tombstone, the ticker's
    decision item, the answer written after the redaction and the request of a proposal that
    is not redacted stay as they are; a second pass writes nothing."""
    earlier = Earlier(migrated, "once")
    before = earlier.events()
    assert redaction.complete_all(migrated) == 4
    after = earlier.events()
    was = {r.seq: r.redacted for r in before}
    replaced = [r for r in after[: len(before)] if r.redacted and not was[r.seq]]
    assert [(r.kind, r.subject_id) for r in replaced] == [
        ("request_forwarded", earlier.request),
        ("request_claimed", earlier.request),
        ("request_withdrawn", earlier.request),
        ("request_withdrawn", earlier.personal),  # the one before its created notice
    ]
    assert all(r.payload == {"redacted": True, **earlier.mark} for r in replaced)
    kept = {r.seq for r in replaced}
    assert [tuple(r) for r in after[: len(before)] if r.seq not in kept] == [
        tuple(r) for r in before if r.seq not in kept
    ]
    notices = after[len(before) :]
    assert [(n.kind, n.subject_id, n.payload) for n in notices] == [
        ("event_redacted", str(r.seq), {"seq": r.seq, "reason": "a secret"}) for r in replaced
    ]
    assert all(n.audience == ["trust:admin"] for n in notices)
    assert {n.actor_membership for n in notices} == {earlier.member}
    assert TEXT not in str([r.payload for r in after if r.subject_id == earlier.request])
    assert redaction.complete_all(migrated) == 0
    assert [tuple(r) for r in earlier.events()] == [tuple(r) for r in after]


def test_an_event_whose_place_is_unknown_is_left_as_it_is(migrated: Engine) -> None:
    """An event that shows only the request's id and status is judged by the notice of the
    created tombstone. Written after that notice it stays; and while the created event has
    no such notice, or is no tombstone, it stays too, wherever it is."""
    shown = {"personal": True, "status": "withdrawn"}
    placed = Earlier(migrated, "placed")
    late = placed.add("request_withdrawn", {"id": placed.request, **shown})  # after the notice
    assert redaction.complete_all(migrated) == 4
    assert not {r.seq: r for r in placed.events()}[late].redacted
    for slug, created_redacted in (("unannounced", True), ("live", False)):
        project = factory.project(migrated, slug)
        request_id, now = f"req-{slug}", clock.now()
        mark = {"at": "2026-11-20T10:00:00Z", "by": "hum-gone", "reason": "a secret"}
        proposal = {"request_id": request_id, "redaction": mark}
        with migrated.begin() as conn:
            conn.execute(
                insert(t.jour_fixe_round).values(
                    id=f"jfx-{slug}", project_id=project, status="reported", trigger="manual",
                    scheduled_for=now, steps=[], invited=[], absent=[], answers_received=0,
                    posts=[], created_at=now, report={"proposals": [{**proposal, "id": "r1"}]},
                )
            )  # fmt: skip
            created = {"redacted": True, **mark} if created_redacted else {"id": request_id}
            for kind, payload, redacted in (
                ("request_created", created, created_redacted),
                ("request_withdrawn", {"id": request_id, **shown}, False),
            ):
                conn.execute(
                    insert(t.event).values(
                        project_id=project, kind=kind, at=now, subject_type="request",
                        subject_id=request_id, audience=[], payload=payload, redacted=redacted,
                    )
                )  # fmt: skip
    assert redaction.complete_all(migrated) == 0
    with migrated.connect() as conn:
        left = conn.execute(
            select(t.event.c.redacted).where(t.event.c.kind == "request_withdrawn")
        ).scalars()
        # The three above and `placed`'s one after its notice stay; `placed`'s two before go.
        assert sorted(left) == [False, False, False, False, True, True]


def test_the_pass_and_the_revision_do_the_same(migrated: Engine) -> None:
    """Revision 20261205184453_request_tombstone keeps its own copy of the rule. Over the
    same rows, an ordinary request's and a personal request's, the pass and the revision
    replace the same events with the same tombstone and announce them alike, and each finds
    nothing left to do after the other."""
    revision = _revision()
    by_pass = Earlier(migrated, "pass")
    assert redaction.complete_all(migrated) == 4
    by_revision = Earlier(migrated, "revision")
    with migrated.begin() as conn:
        assert revision.repair(conn) == 4  # nothing in the project the pass completed
    assert by_pass.outcome() == by_revision.outcome()
    assert [row[3] for row in by_pass.outcome()].count(True) == 6  # two there, four replaced
    assert len(by_pass.outcome()) == 16
    assert redaction.complete_all(migrated) == 0  # nor does the pass after the revision
    with migrated.begin() as conn:
        assert revision.repair(conn) == 0


def test_one_pod_runs_the_pass_per_interval(migrated: Engine) -> None:
    """The pass has a claim of its own (`jour-fixe-redactions`): on PostgreSQL a second pod
    inside the interval is refused; every other database runs one hub and claims nothing."""
    Earlier(migrated, "claimed")
    assert worker.complete_redactions(migrated, 3600.0, pod="a") == 4
    second = worker.complete_redactions(migrated, 3600.0, pod="b")
    if migrated.dialect.name != "postgresql":
        assert second == 0
        return
    assert second is None
    with migrated.connect() as conn:
        row = conn.execute(
            select(t.worker_run).where(t.worker_run.c.name == "jour-fixe-redactions")
        ).one()
    assert row.pod == "a"
    with migrated.connect() as conn:
        names = set(conn.execute(select(t.worker_run.c.name)).scalars())
    assert "jour-fixe" not in names  # the schedule's claim is another


def test_a_failure_in_one_project_does_not_stop_the_pass(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = Earlier(migrated, "one"), Earlier(migrated, "two")
    failing = min(first.project, second.project)
    real = redaction.complete_request

    def fails_once(conn: Any, project_id: str, request_id: str, mark: dict[str, Any]) -> int:
        if project_id == failing:
            raise RuntimeError("this project fails")
        return real(conn, project_id, request_id, mark)

    monkeypatch.setattr(redaction, "complete_request", fails_once)
    assert redaction.complete_all(migrated) == 4  # the other project's
    monkeypatch.undo()
    assert redaction.complete_all(migrated) == 4  # and the failed one at the next pass


def test_a_project_that_fails_at_its_second_request_counts_nothing(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project's requests are completed in one transaction. When the second fails, what
    the first wrote is undone with it: the events are as they were, the pass counts none of
    them, and the next pass completes both."""
    earlier = Earlier(migrated, "half")
    before = [tuple(r) for r in earlier.events()]
    real, asked = redaction.complete_request, []

    def fails_second(conn: Any, project_id: str, request_id: str, mark: dict[str, Any]) -> int:
        asked.append(request_id)
        if len(asked) == 2:
            raise RuntimeError("the second request fails")
        return real(conn, project_id, request_id, mark)

    monkeypatch.setattr(redaction, "complete_request", fails_second)
    assert redaction.complete_all(migrated) == 0
    assert asked == [earlier.request, earlier.personal]
    assert [tuple(r) for r in earlier.events()] == before
    monkeypatch.undo()
    assert redaction.complete_all(migrated) == 4


class Asked:
    """A claim as the pass asks it: lost from its `lost`-th asking on."""

    def __init__(self, lost: int) -> None:
        self.lost, self.times = lost, 0

    def is_set(self) -> bool:
        self.times += 1
        return self.times >= self.lost


def test_the_pass_asks_its_claim_before_each_project_and_ends_where_it_is_lost(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pass asks the worker's claim before each project, which is what renews the claim's
    lease. Lost before the second project, the pass ends there with the first one's count,
    and the next pass does the rest. The worker hands the pass its claim."""
    projects = sorted([Earlier(migrated, "kept"), Earlier(migrated, "left")], key=_project)
    claim = Asked(lost=2)
    assert redaction.complete_all(migrated, claim) == 4
    assert claim.times == 2
    assert [
        any(r.redacted and r.kind == "request_forwarded" for r in p.events()) for p in projects
    ] == [
        True,
        False,
    ]
    never = Asked(lost=99)
    assert redaction.complete_all(migrated, never) == 4 and never.times == 2
    handed: list[Any] = []
    monkeypatch.setattr(redaction, "complete_all", lambda _engine, stop=None: handed.append(stop))
    worker.complete_redactions(migrated, 0.0)
    assert [type(stop) for stop in handed] == [worker_runs.Claim]


def _project(earlier: Earlier) -> str:
    return earlier.project


def test_a_pass_longer_than_its_interval_and_its_lease_keeps_the_claim(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On PostgreSQL: while the first project is completed, the interval and the lease run
    out by the database's clock. The pass asks its claim before the second project, which
    renews the lease, so another pod that asks for the pass then is refused."""
    if migrated.dialect.name != "postgresql":
        pytest.skip("only PostgreSQL claims")
    monkeypatch.setattr(worker_runs, "RENEW_EVERY", 0.0)
    projects = sorted([Earlier(migrated, "long"), Earlier(migrated, "later")], key=_project)
    real, taken = redaction.complete_request, []
    name = "jour-fixe-redactions"

    def slow(conn: Any, project_id: str, request_id: str, mark: dict[str, Any]) -> int:
        if project_id == projects[1].project:
            taken.append(worker_runs._take(migrated, name, 3600.0, "b"))  # another pod asks
        else:  # an hour and the lease go by
            with migrated.begin() as other:
                other.execute(
                    text(
                        "UPDATE worker_run"
                        " SET started_at = started_at - make_interval(secs => 3601),"
                        " lease_until = lease_until - make_interval(secs => :lease)"
                        " WHERE name = :n"
                    ),
                    {"lease": worker_runs.LEASE.total_seconds() + 1, "n": name},
                )
        return real(conn, project_id, request_id, mark)

    monkeypatch.setattr(redaction, "complete_request", slow)
    assert worker.complete_redactions(migrated, 3600.0, pod="a") == 8
    assert taken and not any(taken)


def test_the_first_pass_comes_a_few_minutes_after_the_start_then_hourly(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker asks for the pass once its first delay is over, without waiting an
    interval. A refused claim is asked again at the next tick; once the pass ran, not again
    before the interval is over."""
    import threading

    ran: list[float] = []
    twice = threading.Event()
    monkeypatch.setattr(worker, "sweep", lambda _engine: None)

    def passed(_engine: Engine, interval: float, stop: Any = None) -> int | None:
        ran.append(interval)
        if len(ran) > 2:
            twice.set()
        return None if len(ran) == 1 else 0  # refused the first time, then it runs

    monkeypatch.setattr(worker, "complete_redactions", passed)
    assert (worker.REDACTIONS_FIRST, worker.REDACTIONS_INTERVAL) == (300.0, 3600.0)
    clock_worker = worker.Worker(migrated, interval=0.01)
    clock_worker.redactions_first = 0.05
    clock_worker.start()
    try:
        assert not twice.wait(1.0)  # many ticks later: the refusal, the pass, and no third
    finally:
        clock_worker.stop()
    assert ran == [3600.0, 3600.0]
