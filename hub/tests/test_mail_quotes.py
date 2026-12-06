"""A notification mail waiting in the outbox is rebuilt when what it quotes changed before it
leaves (docs/api.md §18.5, hub/context/notifications.md e16ac0fb).

Every test builds a real mail, changes what it quotes the way the hub does (a redaction, a
rewrite), delivers through the fake SMTP server and looks at what left the hub and what the
mailer builds next. Each is checked against its counter-case: a mail whose quotes did not change
goes out as before."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, event, select, update

from maity_hub import clock, events
from maity_hub import tables as t
from maity_hub.mail import outbox
from maity_hub.notifications import quotes
from tests import flow
from tests.conftest import ClientFactory
from tests.smtpfake import FakeSmtp, Script
from tests.test_notification_address import S, mail_env, outbox_rows
from tests.test_notification_mail import _only_in_queue, hourly_chat, notifications, run, setup
from tests.test_notification_mail import at as at  # noqa: F401  (the clock fixture)

P = "/projects/maintainer/maity"


def _chat(agent: flow.Agent, body: str) -> int:
    sent = agent.post(f"{P}/conversations/{agent.id}/messages", {"body": body})
    assert sent.status_code in (200, 201), sent.text
    return int(sent.json()["seq"])


def _redact(owner: flow.Human, seq: int) -> None:
    done = owner.post(f"{P}/events/{seq}/redact", {"reason": "taken back"})
    assert done.status_code == 200, done.text


def _deliver(engine: Engine, row_id: int, script: Script | None = None) -> tuple[Any, Any]:
    """Send what is due with only this row in the queue: the row after, and the server's record."""
    _only_in_queue(engine, row_id)
    server = FakeSmtp(script or Script())
    try:
        outbox.send_due(engine, mail_env(server.port).mail, None)
    finally:
        server.close()
    [after] = [r for r in outbox_rows(engine) if r.id == row_id]
    return after, server.record


def _content_on(owner: flow.Human, kind: str = "chat", mode: str = "immediate") -> None:
    assert (
        owner.patch(S, {"email": {"kinds": {kind: {"mode": mode, "content": True}}}}).status_code
        == 200
    )


def _sent_marks(engine: Engine, human_id: str) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                select(t.mail_item_sent.c.item).where(t.mail_item_sent.c.human_id == human_id)
            ).scalars()
        )


def _admitted(engine: Engine) -> int:
    with engine.connect() as conn:
        found = conn.execute(
            select(t.mail_budget.c.admitted).where(t.mail_budget.c.kind == "notification")
        ).scalar()
    return int(found or 0)


# --- an event's tombstone ------------------------------------------------------------------


def test_a_chat_mail_redacted_while_it_waits_is_not_sent_and_not_built_again(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    seq = _chat(agent, "the secret words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "the secret words" in mail.body
    assert mail.headers[quotes.QUOTES_MARK].startswith(f"e:{seq}=")
    assert mail.headers[quotes.ITEMS_MARK] == f"e:{seq}"
    admitted = _admitted(migrated)
    _redact(owner, seq)
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and (after.body, after.headers) == ("", {})
    assert record.commands == [] and b"secret" not in record.data  # nothing left the hub
    assert _admitted(migrated) == admitted  # it took no place in the budget
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []  # its only item is redacted: nothing to send


def test_a_mail_whose_quotes_did_not_change_goes_out_with_its_text(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "the tests are green")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    after, record = _deliver(migrated, mail.id)
    assert after.status == "sent"
    assert b"the tests are green" in record.data
    assert b"_quotes" not in record.data and b"_items" not in record.data  # marks, not headers


def test_a_mail_waiting_for_its_retry_is_checked_again_before_the_retry(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    seq = _chat(agent, "the secret words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    first, record = _deliver(migrated, mail.id, Script(rcpt_reply="451 4.3.0 try again later"))
    assert (first.status, first.attempts) == ("waiting", 1)  # a retry with backoff
    assert "RCPT" in record.commands
    _redact(owner, seq)
    at(minutes=30)  # past the backoff
    after, again = _deliver(migrated, mail.id)
    assert after.status == "dropped"
    assert again.commands == []  # the retry never reached the server


def _as_legacy(engine: Engine, mail: Any, **values: Any) -> None:
    """The row as the release before queued it: no `_quotes`, no `_items`."""
    legacy = {
        k: v for k, v in mail.headers.items() if k not in (quotes.QUOTES_MARK, quotes.ITEMS_MARK)
    }
    with engine.begin() as conn:
        conn.execute(
            update(t.mail_outbox)
            .where(t.mail_outbox.c.id == mail.id)
            .values(headers=legacy, **values)
        )


LEGACY_LOG = "queued notification mails built before the upgrade were not sent"


def test_a_mail_queued_before_the_marks_is_built_again_with_them_and_sent_once(
    make_client: ClientFactory, migrated: Engine, at: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Its items are found by its own sent marks and handed back; a security item the same
    pass mailed on its own stays marked, so no second security mail follows."""
    from maity_hub.notifications import records

    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    seq = _chat(agent, "the old words")
    with migrated.begin() as conn:
        record_n = records.write(conn, owner.id, "second_factor_changed", {"change": "enabled"})
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert {f"e:{seq}", f"r:{record_n}"} <= _sent_marks(migrated, owner.id)
    _as_legacy(migrated, mail)
    caplog.set_level(logging.INFO, logger="maity_hub.mail.outbox")
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    lines = [r.getMessage() for r in caplog.records if LEGACY_LOG in r.getMessage()]
    assert lines == [
        f"mail: 1 {LEGACY_LOG}: 1 handed back to be built again, "
        "0 dropped with items that could not be found"
    ]
    marks = _sent_marks(migrated, owner.id)
    assert f"e:{seq}" not in marks and f"r:{record_n}" in marks
    at(minutes=4)
    run(migrated)
    [rebuilt] = notifications(migrated)  # no second security mail
    assert rebuilt.headers[quotes.QUOTES_MARK].startswith(f"e:{seq}=")
    out, sent = _deliver(migrated, rebuilt.id)
    assert out.status == "sent" and b"the old words" in sent.data
    at(minutes=6)
    run(migrated)
    assert notifications(migrated) == []  # once
    assert [r for r in outbox_rows(migrated) if r.status == "waiting"] == []


def test_a_mail_queued_before_the_marks_whose_items_are_not_found_is_dropped(
    make_client: ClientFactory, migrated: Engine, at: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """No sent mark of its build left (pruned, or out of the window): dropped unsent, counted
    in the pass's one line, and its items stay marked as mailed."""
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "the old words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    _as_legacy(migrated, mail, created_at=mail.created_at - timedelta(hours=1))
    caplog.set_level(logging.INFO, logger="maity_hub.mail.outbox")
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    lines = [r.getMessage() for r in caplog.records if LEGACY_LOG in r.getMessage()]
    assert lines == [
        f"mail: 1 {LEGACY_LOG}: 0 handed back to be built again, "
        "1 dropped with items that could not be found"
    ]
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []


def test_a_security_mail_without_marks_is_sent(
    make_client: ClientFactory, migrated: Engine, at: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Only notification mail carries the marks; every other kind goes out as before."""
    from maity_hub.notifications import records

    owner, _ = setup(make_client, migrated)
    with migrated.begin() as conn:
        records.write(conn, owner.id, "second_factor_changed", {"change": "enabled"})
    at(minutes=1)
    run(migrated)
    [security] = [
        r
        for r in outbox_rows(migrated)
        if r.kind == "security" and r.status == "waiting" and "Two-factor" in r.subject
    ]
    assert quotes.QUOTES_MARK not in security.headers
    caplog.set_level(logging.INFO, logger="maity_hub.mail.outbox")
    after, record = _deliver(migrated, security.id)
    assert after.status == "sent" and b"Two-factor sign-in changed" in record.data
    assert not [r for r in caplog.records if LEGACY_LOG in r.getMessage()]


def test_the_record_types_mailed_on_their_own_are_the_mailers() -> None:
    from maity_hub.notifications import mailer

    assert set(quotes.MAILED_ON_THEIR_OWN) == {*mailer.AT_ONCE, mailer.SIGN_IN_ALERT}


# --- digests -------------------------------------------------------------------------------


def _hourly_digest(owner: flow.Human, agent: flow.Agent, engine: Engine, move: Any, n: int) -> Any:
    hourly_chat(owner)
    _content_on(owner, mode="hourly")
    run(engine)  # starts the hourly clock
    seqs = [_chat(agent, f"message number {i:02d}") for i in range(n)]
    move(minutes=55)  # past the full hour
    run(engine)
    [mail] = notifications(engine)
    return mail, seqs


def test_a_digest_with_one_of_thirty_redacted_is_rebuilt_without_it(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    mail, seqs = _hourly_digest(owner, agent, migrated, at, 30)
    assert all(f"message number {i:02d}" in mail.body for i in range(30))
    _redact(owner, seqs[7])
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    assert not {f"e:{s}" for s in seqs} & _sent_marks(migrated, owner.id)  # handed back
    at(minutes=56)
    run(migrated)
    [rebuilt] = notifications(migrated)
    assert rebuilt.id != mail.id
    assert "message number 07" not in rebuilt.body
    assert all(f"message number {i:02d}" in rebuilt.body for i in range(30) if i != 7)
    assert rebuilt.subject == "[Maity] 29 updates"
    marks = _sent_marks(migrated, owner.id)
    assert {f"e:{s}" for s in seqs if s != seqs[7]} <= marks and f"e:{seqs[7]}" not in marks
    # The rebuilt mail goes out, and nothing is built a third time.
    out, sent = _deliver(migrated, rebuilt.id)
    assert out.status == "sent" and b"message number 29" in sent.data
    at(minutes=58)
    run(migrated)
    assert notifications(migrated) == []


def test_a_mail_whose_every_item_was_redacted_sends_nothing(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    mail, seqs = _hourly_digest(owner, agent, migrated, at, 2)
    for seq in seqs:
        _redact(owner, seq)
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    at(minutes=56)
    run(migrated)
    assert notifications(migrated) == []


# --- rewrites that keep the event (`redacted` stays false) ----------------------------------


def _card_mentioning_owner(agent: flow.Agent, title: str) -> dict[str, Any]:
    made = agent.post(f"{P}/tasks", {"title": title, "body": "@maintainer please look"})
    assert made.status_code == 201, made.text
    card: dict[str, Any] = made.json()
    return card


def test_a_card_title_rewritten_in_a_mention_rebuilds_the_mail_with_the_placeholder(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """A jour fixe proposal's redaction rewrites `task.title` in the card's `mentioned` events
    in place; the event is not marked redacted."""
    from maity_hub.jourfixe import redaction

    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"mention": {"mode": "immediate"}}}})
    card = _card_mentioning_owner(agent, "Ship the private plan")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "Ship the private plan" in mail.subject + mail.body
    with events.transaction(migrated) as conn:
        row = conn.execute(select(t.card).where(t.card.c.id == card["id"])).one()
        mark = redaction.mark("taken back", owner.id)
        redaction._redact_card(conn, row, ("Ship the private plan", None, "", ""), mark, None)
        mentioned = conn.execute(select(t.event).where(t.event.c.kind == "mentioned")).one()
    assert mentioned.redacted is False  # a rewrite, not a tombstone
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    at(minutes=6)
    run(migrated)
    [rebuilt] = notifications(migrated)
    assert "Ship the private plan" not in rebuilt.subject + rebuilt.body
    assert redaction.REDACTED_TITLE in rebuilt.subject + rebuilt.body


def test_a_request_title_replaced_under_a_withdrawn_item_rebuilds_the_mail(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """A jour fixe proposal's redaction writes the placeholder into its decision request's row
    (`redaction._redact_request`); a `request_withdrawn` item quotes the title from that row.
    Here only that row write is made, the event left as it is, so the test holds the title path
    whichever of the request's events the redaction also tombstones."""
    from maity_hub.jourfixe import redaction

    owner, _ = setup(make_client, migrated)
    agent = flow.agent(make_client, owner, role="admin")  # one that may answer, so withdraw
    asked = owner.post(
        f"{P}/requests", {"class": "decision", "title": "Go private?", "to": agent.id}
    )
    assert asked.status_code == 201, asked.text
    request_id = asked.json()["id"]
    gone = agent.post(f"{P}/requests/{request_id}/withdraw", {"reason": "moot"})
    assert gone.status_code == 200, gone.text
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "withdrew: Go private?" in mail.subject
    with migrated.begin() as conn:  # the row write of `_redact_request`, the events untouched
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request_id)
            .values(title=redaction.REDACTED_TITLE, summary=None)
        )
        withdrawn = conn.execute(select(t.event).where(t.event.c.kind == "request_withdrawn")).one()
    assert withdrawn.redacted is False
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    at(minutes=6)
    run(migrated)
    [rebuilt] = notifications(migrated)
    assert "Go private?" not in rebuilt.subject + rebuilt.body
    assert redaction.REDACTED_TITLE in rebuilt.subject


# --- the note and history rewrites ---------------------------------------------------------


def test_a_note_redaction_changes_the_digest_of_the_events_it_rewrites(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """A note's redaction rewrites its `note_added` event in place. No notification item comes
    from a note event today, so no mail quotes one; the digest still sees the rewrite, and a
    waiting mail that quotes something else is not touched by it."""
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "unrelated words")
    card = owner.post(f"{P}/tasks", {"title": "Card"}).json()
    note = agent.post(f"{P}/tasks/{card['id']}/notes", {"body": "a private note"})
    assert note.status_code == 201, note.text
    with migrated.connect() as conn:
        added = conn.execute(select(t.event).where(t.event.c.kind == "note_added")).one()
        before = quotes.state(conn, [f"e:{added.seq}"])
        assert before
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    done = owner.post(
        f"{P}/tasks/{card['id']}/notes/{note.json()['id']}/redact",
        {"reason": "taken back", "base_version": 1},
    )
    assert done.status_code == 200, done.text
    with migrated.connect() as conn:
        assert (
            conn.execute(select(t.event.c.redacted).where(t.event.c.seq == added.seq)).scalar()
            is False
        )
        assert quotes.state(conn, [f"e:{added.seq}"]) != before
    after, record = _deliver(migrated, mail.id)
    assert after.status == "sent" and b"unrelated words" in record.data


def test_a_history_redaction_changes_the_digest_of_the_event_it_rewrites(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """A history entry's redaction rewrites the values in its write's `task_updated` event in
    place; the digest sees it, a waiting mail quoting something else goes out."""
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "unrelated words")
    card = owner.post(f"{P}/tasks", {"title": "Card"}).json()
    assert owner.patch(f"{P}/tasks/{card['id']}", {"title": "secret-ish"}).status_code == 200
    entries = owner.get(f"{P}/tasks/{card['id']}/history").json()["items"]
    entry = next(e for e in entries if e["field"] == "title")
    with migrated.connect() as conn:
        updated = conn.execute(
            select(t.event).where(t.event.c.kind == "task_updated").order_by(t.event.c.seq.desc())
        ).first()
        assert updated is not None
        before = quotes.state(conn, [f"e:{updated.seq}"])
        assert before
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    done = owner.post(
        f"{P}/tasks/{card['id']}/history/{entry['id']}/redact", {"reason": "taken back"}
    )
    assert done.status_code == 200, done.text
    with migrated.connect() as conn:
        assert quotes.state(conn, [f"e:{updated.seq}"]) != before
    after, record = _deliver(migrated, mail.id)
    assert after.status == "sent" and b"unrelated words" in record.data


# --- the lock order ------------------------------------------------------------------------


def test_a_give_back_takes_the_account_lock_before_the_claim_and_the_settings_after(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """The account lock first (a deletion takes it exclusively before it empties the outbox
    rows), then the claim of the row, then the human's settings row a mailer pass holds."""
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    seq = _chat(agent, "the secret words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    _redact(owner, seq)
    _only_in_queue(migrated, mail.id)
    seen: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(migrated, "before_cursor_execute", record)
    try:
        after, _ = _deliver(migrated, mail.id)
    finally:
        event.remove(migrated, "before_cursor_execute", record)
    assert after.status == "dropped"

    def first(test: Any) -> int:
        return next(i for i, s in enumerate(seen) if test(s))

    lock = first(lambda s: "FROM account_lock" in s)
    # The claim: the one UPDATE of the row that sets `not_before` (`outbox._claim`).
    claim = first(
        lambda s: s.startswith("UPDATE mail_outbox SET") and "not_before" in s.split("WHERE")[0]
    )
    unmark = first(lambda s: s.startswith("DELETE FROM mail_item_sent"))
    settings = max(
        i
        for i, s in enumerate(seen[:unmark])
        if s.startswith("SELECT notification_settings.human_id")
    )
    assert lock < claim < settings < unmark
    if migrated.dialect.name != "sqlite":  # SQLite locks the whole database instead
        assert "FOR SHARE" in seen[lock] or "LOCK IN SHARE MODE" in seen[lock]
        assert "FOR UPDATE" in seen[settings]


# --- after a give-back ---------------------------------------------------------------------


def _mail_state(engine: Engine, human_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.notification_mail_state).where(
                t.notification_mail_state.c.human_id == human_id
            )
        ).one()


def test_a_give_back_with_nothing_left_ends_the_hold_and_the_digest_keeps_its_hour(
    make_client: ClientFactory, migrated: Engine, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every item handed back is redacted: the next pass mails nothing, ends the hold and
    leaves the hourly clock as it was, so the pass after rests on the stamp and a new chat
    waits for the next full hour instead of going at once."""
    from maity_hub.notifications import items

    owner, agent = setup(make_client, migrated)
    mail, seqs = _hourly_digest(owner, agent, migrated, at, 1)  # at 13:05, the hour's digest
    hourly_at = _mail_state(migrated, owner.id).hourly_at
    _redact(owner, seqs[0])
    after, _ = _deliver(migrated, mail.id)
    assert after.status == "dropped"
    assert _mail_state(migrated, owner.id).held_since is not None  # handed back
    at(minutes=56)
    run(migrated)
    assert notifications(migrated) == []
    state = _mail_state(migrated, owner.id)
    assert state.held_since is None and state.hourly_at == hourly_at
    derived: list[int] = []
    real = items.derive

    def counted(*args: Any, **kwargs: Any) -> Any:
        derived.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(items, "derive", counted)
    at(minutes=57)
    run(migrated)
    assert derived == []  # nothing moved: the pass rests on the stamp
    _chat(agent, "a later message")
    at(minutes=60)  # 13:10: the hour has not ended
    run(migrated)
    assert notifications(migrated) == []
    at(minutes=115)  # 14:05: the next hour's digest
    run(migrated)
    [digest] = notifications(migrated)
    assert "a later message" in digest.body


# --- a personal request's record -----------------------------------------------------------


def test_a_personal_request_whose_title_changed_while_its_mail_waits_is_rebuilt(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """A hub notice to the agent's owner is a personal request: its item comes from an account
    record and quotes the request's title, which a jour fixe proposal's redaction replaces."""
    from maity_hub.jourfixe import redaction
    from maity_hub.routes.requests import file_hub_notice

    owner, agent = setup(make_client, migrated)
    with events.transaction(migrated) as conn:
        member = conn.execute(select(t.membership).where(t.membership.c.agent_id == agent.id)).one()
        request_id = file_hub_notice(
            conn, member.project_id, member.id, agent.id, "The private plan", None
        )
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "The private plan" in mail.subject
    assert " r:" in " " + mail.headers[quotes.QUOTES_MARK]  # the record's digest
    with migrated.begin() as conn:
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request_id)
            .values(title=redaction.REDACTED_TITLE)
        )
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    assert after.subject == ""  # the subject named the old title
    at(minutes=6)
    run(migrated)
    [rebuilt] = notifications(migrated)
    assert "The private plan" not in rebuilt.subject + rebuilt.body
    assert redaction.REDACTED_TITLE in rebuilt.subject


def test_a_digest_of_chats_and_a_personal_request_is_rebuilt_when_only_the_request_changed(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """One mail with event items and a record item: the record's title changes alone, the mail
    is rebuilt with the chats unchanged and the request's new title."""
    from maity_hub.jourfixe import redaction
    from maity_hub.routes.requests import file_hub_notice

    owner, agent = setup(make_client, migrated)
    assert (
        owner.patch(
            S,
            {
                "email": {
                    "kinds": {
                        "chat": {"mode": "hourly", "content": True},
                        "inbox": {"mode": "hourly"},
                    }
                }
            },
        ).status_code
        == 200
    )
    run(migrated)  # starts the hourly clock
    seqs = [_chat(agent, f"message number {i:02d}") for i in range(2)]
    with events.transaction(migrated) as conn:
        member = conn.execute(select(t.membership).where(t.membership.c.agent_id == agent.id)).one()
        request_id = file_hub_notice(
            conn, member.project_id, member.id, agent.id, "The private plan", None
        )
    at(minutes=55)
    run(migrated)
    [mail] = notifications(migrated)
    marked = mail.headers[quotes.QUOTES_MARK]
    assert all(f"e:{s}=" in marked for s in seqs) and " r:" in " " + marked
    assert "The private plan" in mail.body and "message number 01" in mail.body
    with migrated.begin() as conn:
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request_id)
            .values(title=redaction.REDACTED_TITLE)
        )
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    at(minutes=56)
    run(migrated)
    [rebuilt] = notifications(migrated)
    assert "The private plan" not in rebuilt.subject + rebuilt.body
    assert redaction.REDACTED_TITLE in rebuilt.body
    assert "message number 00" in rebuilt.body and "message number 01" in rebuilt.body


@pytest.mark.parametrize("value", ["garbage", "   ", None, [], {}, 0, False])
def test_a_mark_not_in_its_form_counts_as_changed(
    make_client: ClientFactory, migrated: Engine, at: Any, value: Any
) -> None:
    """A string not in the mark's form, and a mark of any other JSON type."""
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "the words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    broken = {**mail.headers, quotes.QUOTES_MARK: value}
    with migrated.begin() as conn:
        conn.execute(
            update(t.mail_outbox).where(t.mail_outbox.c.id == mail.id).values(headers=broken)
        )
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []


def test_a_row_whose_check_fails_inside_the_claim_is_marked_failed_and_stops_nothing(
    make_client: ClientFactory, migrated: Engine, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error that is not the database's inside the claim's transaction rolls the claim
    back; the row is still marked failed (one row never stops the outbox) and the next pass
    does not take it again."""
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "the words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)

    def broken(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("bad row data")

    monkeypatch.setattr(quotes, "changed", broken)
    after, record = _deliver(migrated, mail.id)
    assert after.status == "failed" and (after.body, after.headers) == ("", {})
    assert record.commands == []
    taken: list[int] = []
    real = outbox._claim

    def counted(conn: Any, row_id: int) -> Any:
        taken.append(row_id)
        return real(conn, row_id)

    monkeypatch.setattr(outbox, "_claim", counted)
    at(minutes=10)
    server = FakeSmtp(Script())
    try:
        outbox.send_due(migrated, mail_env(server.port).mail, None)
    finally:
        server.close()
    assert mail.id not in taken  # not due again


def test_a_failed_check_leaves_a_row_another_pass_claimed_meanwhile_alone(
    make_client: ClientFactory, migrated: Engine, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The claim's transaction rolled back, so the row is due again; another pass claims it
    before this one marks it failed. The failure is written only on the row as this pass read
    it, so the other pass's claim stands."""
    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "the words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    _only_in_queue(migrated, mail.id)

    def broken(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("bad row data")

    monkeypatch.setattr(quotes, "changed", broken)
    other: list[Any] = []
    real_failed = outbox._failed

    def claimed_first(engine: Engine, row: Any, *rest: Any) -> None:
        with engine.begin() as conn:  # another pass, between the rollback and the failure
            other.append(outbox._claim(conn, row.id))
        real_failed(engine, row, *rest)

    monkeypatch.setattr(outbox, "_failed", claimed_first)
    server = FakeSmtp(Script())
    try:
        outbox.send_due(migrated, mail_env(server.port).mail, None)
    finally:
        server.close()
    assert other and other[0] is not None
    [row] = [r for r in outbox_rows(migrated) if r.id == mail.id]
    assert row.status == "sending" and row.body  # the other pass's claim, untouched


# --- a claim that lapsed during the send ---------------------------------------------------


def test_a_late_settle_of_a_lapsed_claim_does_not_bring_a_dropped_mail_back(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """Process A claims and sends; its claim lapses; process B claims the row again, finds what
    it quotes redacted and drops it; then A's SMTP conversation ends with a transient failure.
    A's retry names its own claim and changes nothing: the row stays dropped and empty."""
    from maity_hub.mail import smtp

    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    seq = _chat(agent, "the secret words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    _only_in_queue(migrated, mail.id)
    with migrated.begin() as conn:
        claim_a = outbox._claim(conn, mail.id)
    assert claim_a is not None
    _redact(owner, seq)
    at(minutes=3 + 3)  # past CLAIM_FOR: the claim lapsed
    after_b, record = _deliver(migrated, mail.id)  # process B
    assert after_b.status == "dropped" and record.commands == []
    late = smtp.Outcome(ok=False, stage="rcpt_to", smtp_code=451, detail="later", at=clock.now())
    with migrated.begin() as conn:
        assert outbox._settle(conn, mail, late, claim_a) == 0
    [row] = [r for r in outbox_rows(migrated) if r.id == mail.id]
    assert (row.status, row.body, row.headers, row.subject) == ("dropped", "", {}, "")
    at(minutes=60)
    server = FakeSmtp(Script())
    try:
        outbox.send_due(migrated, mail_env(server.port).mail, None)
    finally:
        server.close()
    assert server.record.commands == []  # nothing goes out later either


RETRYING = "retrying"


def test_a_late_timeout_on_a_row_another_pass_dropped_does_not_log_a_retry(
    make_client: ClientFactory, migrated: Engine, at: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """As above, but A's conversation ends in a timeout, a stage whose retry is logged as a
    warning: A's retry changes no row, so no retry is announced, only that another pass has
    taken the row, without its recipient or subject."""
    from maity_hub.mail import smtp

    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    seq = _chat(agent, "the secret words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    _only_in_queue(migrated, mail.id)
    with migrated.begin() as conn:
        claim_a = outbox._claim(conn, mail.id)
    assert claim_a is not None
    _redact(owner, seq)
    at(minutes=3 + 3)  # past CLAIM_FOR: the claim lapsed
    after_b, _ = _deliver(migrated, mail.id)  # process B
    assert after_b.status == "dropped"
    late = smtp.Outcome(ok=False, stage="timeout", smtp_code=None, detail="late", at=clock.now())
    caplog.set_level(logging.INFO, logger="maity_hub.mail.outbox")
    caplog.clear()
    with migrated.begin() as conn:
        assert outbox._settle(conn, mail, late, claim_a) == 0
    messages = [r.getMessage() for r in caplog.records]
    assert not [m for m in messages if RETRYING in m]
    assert [m for m in messages if f"row {mail.id} (notification)" in m and "no retry" in m]
    assert mail.recipient not in caplog.text and mail.subject not in caplog.text
    [row] = [r for r in outbox_rows(migrated) if r.id == mail.id]
    assert (row.status, row.body, row.attempts) == ("dropped", "", mail.attempts)


def test_a_timeout_on_a_claim_still_held_logs_the_retry_and_schedules_it(
    make_client: ClientFactory, migrated: Engine, at: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """The counter-case: the claim still holds, so the retry is written and announced."""
    from maity_hub.mail import smtp

    owner, agent = setup(make_client, migrated)
    _content_on(owner)
    _chat(agent, "the words")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    _only_in_queue(migrated, mail.id)
    with migrated.begin() as conn:
        claim = outbox._claim(conn, mail.id)
    assert claim is not None
    failed = smtp.Outcome(ok=False, stage="timeout", smtp_code=None, detail="slow", at=clock.now())
    caplog.set_level(logging.INFO, logger="maity_hub.mail.outbox")
    caplog.clear()
    with migrated.begin() as conn:
        assert outbox._settle(conn, mail, failed, claim) == 0
    messages = [r.getMessage() for r in caplog.records]
    assert [m for m in messages if RETRYING in m]
    assert not [m for m in messages if "no retry" in m]
    [row] = [r for r in outbox_rows(migrated) if r.id == mail.id]
    assert (row.status, row.attempts) == ("waiting", mail.attempts + 1)
    assert row.not_before > clock.now()
