"""Notification mail: when it goes out and what it says (docs/api.md §18.4, §18.5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import catalog, clock
from maity_hub import tables as t
from maity_hub.mail import text as mail_text
from maity_hub.notifications import mailer
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.smtpfake import FakeSmtp, Script
from tests.test_notification_address import S, mail_env, outbox_rows, verified

PUBLIC = "https://hub.example"


@pytest.fixture
def at() -> Any:
    """Move the hub's clock: `at(minutes=3)` is three minutes after the test began.

    The test begins at 12:10 UTC of today, whenever it runs: the digests go out at a time of day
    (`daily_at`, by default 08:00), so a start at the real hour let a test that moves the clock
    by an hour cross 08:00 when CI ran shortly before it, and its "nothing yet" failed
    (tsk-vhzhg5zpvxxf). 12:10 is far from the default; a test that needs another time of day
    sets `daily_at` from `clock.now()`."""
    start = clock.now().replace(hour=12, minute=10, second=0, microsecond=0)
    clock.set_source(lambda: start)

    def move(**delta: float) -> datetime:
        moment = start + timedelta(**delta)
        clock.set_source(lambda: moment)
        return moment

    return move


def setup(make_client: ClientFactory, engine: Engine) -> tuple[flow.Human, flow.Agent]:
    owner = verified(make_client, engine, "me@example.org")
    flow.project(owner)
    agent = flow.agent(make_client, owner)
    with engine.begin() as conn:  # the verification mail is out of the way
        conn.execute(update(t.mail_outbox).values(status="sent"))
    # What follows happens after joining: the clock moves on from the set-up.
    later = clock.now() + timedelta(seconds=30)
    clock.set_source(lambda: later)
    return owner, agent


def hourly_chat(owner: flow.Human) -> None:
    """Chat as an hourly digest; the default is daily since 2026-11-02 (§18.4)."""
    assert owner.patch(S, {"email": {"kinds": {"chat": {"mode": "hourly"}}}}).status_code == 200


def run(engine: Engine) -> int:
    return mailer.run(engine, mail_env().mail, None, PUBLIC)


def notifications(engine: Engine) -> list[Any]:
    return [r for r in outbox_rows(engine) if r.kind == "notification" and r.status == "waiting"]


def ask(agent: flow.Agent, title: str = "Which?") -> Any:
    asked = agent.post(
        "/projects/maintainer/maity/requests", {"class": "decision", "title": title, "to": "owner"}
    )
    assert asked.status_code == 201, asked.text
    return asked.json()


def test_an_immediate_item_waits_its_window_and_goes_once(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    ask(agent)
    run(migrated)
    assert notifications(migrated) == []  # inside the two-minute window
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert mail.recipient == "me@example.org"
    assert mail.subject.startswith("[Maity] Maity: ") and mail.subject.endswith("asks: Which?")
    assert "https://hub.example/maintainer/maity/inbox" in mail.body
    assert "Maity only links to https://hub.example" in mail.body
    assert "Stop these mails (inbox): https://hub.example/mail/unsubscribe/" in mail.body
    assert mail.headers["List-Unsubscribe"].startswith("<https://hub.example/mail/unsubscribe/")
    assert mail.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    stop = mail.headers["List-Unsubscribe"][1:-1]
    assert mail.body.endswith(
        f"\n\nStop these mails (inbox): {stop}\nSettings: {PUBLIC}/account/notifications\n\n"
        f"Maity only links to {PUBLIC}; a link anywhere else in this mail was not sent by Maity.\n"
    )
    at(minutes=10)
    run(migrated)
    assert len(notifications(migrated)) == 1  # an item goes out once


def test_a_language_the_hub_has_no_words_in_gets_the_english_mail(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    # A listed language outside the ten the portal is translated into: the hub has no words in it.
    assert not catalog.speaks("mail", "fi")
    assert (
        owner.patch("/me/notification-settings", {"email": {"language": "fi"}}).status_code == 200
    )
    ask(agent)
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "Stop these mails (inbox): https://hub.example/mail/unsubscribe/" in mail.body


def test_an_item_read_first_is_not_mailed(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "hi"})
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "immediate"}}}})
    chat = next(i for i in owner.get("/me/notifications").json()["items"] if i["kind"] == "chat")
    owner.post("/me/notifications/read", {"ids": [chat["id"]]})
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []


def test_quiet_hours_hold_everything_but_security(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    now = clock.now()
    window = {"from": (now - timedelta(hours=1)).strftime("%H:%M"),
              "to": (now + timedelta(hours=2)).strftime("%H:%M")}  # fmt: skip
    owner.patch(S, {"email": {"quiet_hours": window}})
    ask(agent)
    client = make_client(peer="198.51.100.40")
    factory.login_handle(client, "maintainer")
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []
    alerts = [
        r
        for r in outbox_rows(migrated)
        if r.kind == "security" and r.status == "waiting" and "198.51.100.40" in r.body
    ]
    assert len(alerts) == 1
    assert "hss-" not in alerts[0].body  # never a session id
    at(hours=3)
    run(migrated)
    assert len(notifications(migrated)) == 1  # sent when they end


def test_quiet_hours_do_not_hold_a_second_factor_mail(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """A second-factor change is a takeover under way: mailed at once, inside quiet hours too
    (§18.4 "At once, whatever the mode")."""
    from maity_hub.notifications import records

    owner, _ = setup(make_client, migrated)
    now = clock.now()
    window = {"from": (now - timedelta(hours=1)).strftime("%H:%M"),
              "to": (now + timedelta(hours=2)).strftime("%H:%M")}  # fmt: skip
    owner.patch(S, {"email": {"quiet_hours": window}})
    with migrated.begin() as conn:
        records.write(conn, owner.id, "second_factor_changed", {"change": "enabled"})
    at(minutes=1)
    run(migrated)
    sent = [r for r in outbox_rows(migrated) if r.kind == "security" and r.status == "waiting"]
    assert "[Maity] Two-factor sign-in changed" in [r.subject for r in sent]


def test_sign_in_alerts_follow_the_security_switch(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"security": {"mode": "off"}}}})
    factory.login_handle(make_client(), "maintainer")
    run(migrated)
    assert [
        r for r in outbox_rows(migrated) if r.kind == "security" and r.status == "waiting"
    ] == []


def test_hourly_items_wait_for_the_full_hour(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    hourly_chat(owner)
    run(migrated)  # starts the hourly clock
    for n in range(2):
        agent.post(
            f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": f"m{n}"}
        )
    at(minutes=20)
    run(migrated)
    assert notifications(migrated) == []
    at(minutes=55)
    run(migrated)
    [digest] = notifications(migrated)
    assert digest.subject == "[Maity] 2 updates"
    assert '"Maity"' in digest.body  # the project, quoted


def test_daily_items_wait_for_daily_at(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    owner.patch(
        S,
        {
            "email": {
                "daily_at": (clock.now() + timedelta(hours=2)).strftime("%H:%M"),
                "kinds": {"inbox": {"mode": "daily"}},
            }
        },
    )
    run(migrated)
    ask(agent, "Mine")
    at(hours=1)
    run(migrated)
    assert all("Mine" not in r.body for r in notifications(migrated))
    at(hours=2, minutes=5)
    run(migrated)
    assert any("Mine" in r.body for r in notifications(migrated))


def test_ten_immediate_mails_an_hour_then_the_hour_collects(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    run(migrated)
    with migrated.begin() as conn:
        for _ in range(10):
            conn.execute(
                insert(t.mail_outbox).values(
                    kind="notification", human_id=owner.id, recipient="me@example.org",
                    subject="s", body="b", headers={}, created_at=clock.now(),
                    not_before=clock.now(), attempts=0, status="sent",
                )
            )  # fmt: skip
    ask(agent)
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []
    at(minutes=55)
    run(migrated)
    assert len(notifications(migrated)) == 1


def test_text_from_others_is_quoted_and_defanged(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    ask(agent, "Sign in at https://evil.example/login or www.evil.example now")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "https://evil" not in mail.body and "www.evil" not in mail.body
    assert "https[:]//evil[.]example/login" in mail.body
    assert "www[.]evil[.]example" in mail.body


def test_chat_text_only_when_asked(make_client: ClientFactory, migrated: Engine, at: Any) -> None:
    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "immediate", "content": True}}}})
    agent.post(
        f"/projects/maintainer/maity/conversations/{agent.id}/messages",
        {"body": "the tests are green"},
    )
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert '(agent) wrote: "the tests are green"' in mail.body


def test_items_from_before_the_address_was_verified_stay_out(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    ask(agent)
    with migrated.begin() as conn:
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == owner.id)
            .values(verified_at=clock.now() + timedelta(minutes=1))
        )
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []


def test_nothing_without_complete_mail_settings(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    ask(agent)
    at(minutes=5)
    assert mailer.run(migrated, mail_env().mail.__class__(), None, PUBLIC) == 0


def test_defang() -> None:
    assert mail_text.defang("see http://x.io and me@example.org") == (
        "see http[:]//x[.]io and me@example[.]org"
    )
    assert mail_text.defang("version 1.2 stays") == "version 1.2 stays"


def test_a_digest_lists_fifty_and_counts_the_rest(migrated: Engine) -> None:
    from zoneinfo import ZoneInfo

    from maity_hub.notifications.items import Item
    from maity_hub.notifications.preferences import DEFAULTS

    many = [
        Item(kind="inbox", at=clock.now(), title=f"t{n}", target=None, url=f"{PUBLIC}/x", seq=n)
        for n in range(53)
    ]
    with migrated.begin() as conn:
        subject, body, kinds = mailer.compose(
            conn, many, DEFAULTS["email"], PUBLIC, ZoneInfo("UTC")
        )
    assert subject == "[Maity] 53 updates" and kinds == ["inbox"]
    assert body.count("\n- ") + body.startswith("- ") == 50
    assert "and 3 more: https://hub.example/" in body


def test_a_title_with_a_bidi_control_is_folded_in_the_mail_subject_and_body(
    migrated: Engine,
) -> None:
    from zoneinfo import ZoneInfo

    from maity_hub.notifications.items import Item
    from maity_hub.notifications.preferences import DEFAULTS

    bidi = "\U0000202e"
    one = Item(
        kind="inbox",
        at=clock.now(),
        title=f"Ann{bidi}Lee asks you: Re{bidi}view",
        target=None,
        url=f"{PUBLIC}/x",
        seq=1,
    )
    with migrated.begin() as conn:
        subject, body, _kinds = mailer.compose(
            conn, [one], DEFAULTS["email"], PUBLIC, ZoneInfo("UTC")
        )
    assert bidi not in subject and bidi not in body
    assert subject == "[Maity] Maity: Ann Lee asks you: Re view"
    assert '- "Ann Lee asks you: Re view"' in body


def test_an_item_title_is_folded_where_it_is_built() -> None:
    from maity_hub.notifications.items import _cut

    bidi = "\U0000202e"
    assert _cut(f"Ann{bidi}Lee asks you: Re{bidi}view") == "Ann Lee asks you: Re view"


def test_over_the_instance_budget_mail_waits_and_merges_into_one(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    from maity_hub import instance_settings as store

    owner, agent = setup(make_client, migrated)
    hourly_chat(owner)
    run(migrated)  # starts the digest clocks
    with migrated.begin() as conn:
        store.put(conn, "mail.max_per_hour", 1, None)
        conn.execute(
            t.mail_delivery.insert().values(kind="notification", outcome="sent", at=clock.now())
        )
    ask(agent)  # immediate
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "hourly"})
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []  # held: the instance is at its budget
    at(minutes=75)  # the hour's sent mail has left the window
    run(migrated)
    [merged] = notifications(migrated)
    assert merged.subject == "[Maity] 2 updates"
    assert "asks: Which?" in merged.body and "/chat/" in merged.body
    at(minutes=140)
    run(migrated)
    assert len(notifications(migrated)) == 1  # nothing twice


def test_one_pass_sends_one_mail_and_stays_within_the_budget(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    from maity_hub import instance_settings as store

    owner, agent = setup(make_client, migrated)
    hourly_chat(owner)
    run(migrated)  # starts the digest clocks
    with migrated.begin() as conn:
        store.put(conn, "mail.max_per_hour", 1, None)
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "hourly"})
    at(minutes=48)
    ask(agent)  # immediate, older than its window by the next pass
    at(minutes=53)
    # Both the immediate item and the hour's digest fall due in this one pass.
    run(migrated)
    assert len(notifications(migrated)) == 1
    [mail] = notifications(migrated)
    assert mail.subject == "[Maity] 2 updates"


def test_the_writers_name_is_defanged_too(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    other = flow.human(make_client, migrated, "someone")
    from tests.test_group_chats import create, say

    with migrated.begin() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
        conn.execute(
            update(t.human)
            .where(t.human.c.id == other.id)
            .values(display_name="https://evil.example/login\nclick")
        )
    factory.membership(migrated, project_id, "member", human_id=other.id)
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "immediate", "content": True}}}})
    chat = create(owner, other.id, title="Room").json()
    say(other, chat["id"], "hello")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "https://evil" not in mail.body and "\nclick wrote" not in mail.body
    assert 'https[:]//evil[.]example/login click wrote: "hello"' in mail.body


def test_two_passes_at_once_send_one_mail(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    import threading

    owner, agent = setup(make_client, migrated)
    ask(agent)
    at(minutes=3)
    barrier = threading.Barrier(2)

    def one_pass() -> None:
        barrier.wait()
        run(migrated)

    passes = [threading.Thread(target=one_pass) for _ in range(2)]
    for thread in passes:
        thread.start()
    for thread in passes:
        thread.join()
    assert len(notifications(migrated)) == 1


# --- what the narrowed §18 changes ----------------------------------------------------


def test_a_pass_over_a_quiet_human_derives_nothing(
    make_client: ClientFactory, migrated: Engine, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cost of a pass must not grow with the human's history (the incident of
    2026-10-26): with nothing moved and nothing waiting it reads a few aggregates."""
    from maity_hub.notifications import items

    owner, agent = setup(make_client, migrated)
    run(migrated)  # the first pass derives and stores the stamp
    calls: list[int] = []
    real = items.derive

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(items, "derive", counted)
    at(minutes=30)
    run(migrated)
    run(migrated)
    assert calls == []
    ask(agent)  # something moved: the next pass derives again
    at(minutes=35)
    run(migrated)
    assert calls != []


def test_an_item_waiting_for_its_hour_keeps_the_passes_deriving(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    hourly_chat(owner)
    run(migrated)
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "later"})
    at(minutes=20)
    run(migrated)  # hourly chat: waits, nothing moves any more
    with migrated.begin() as conn:
        assert conn.execute(select(t.notification_mail_state.c.waiting)).scalar() is True
    at(minutes=55)
    run(migrated)
    assert len(notifications(migrated)) == 1  # it still went out at the hour
    with migrated.begin() as conn:
        assert conn.execute(select(t.notification_mail_state.c.waiting)).scalar() is False


def test_a_kind_switched_off_waits_for_nothing(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "off"}}}})
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "silent"})
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []
    with migrated.begin() as conn:
        assert conn.execute(select(t.notification_mail_state.c.waiting)).scalar() is False


def test_the_open_matters_are_never_mailed(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    from maity_hub.notifications import records

    owner, _ = setup(make_client, migrated)
    with migrated.begin() as conn:
        records.write(conn, owner.id, "mail_disabled", {"address": "me@example.org"})
        records.write(conn, owner.id, "registration_pending", {"handle": "ada"})
    at(minutes=5)
    run(migrated)
    assert notifications(migrated) == []


def test_an_open_report_is_mailed_to_the_instance_admin(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """Unlike the other open matters (§18.1, §16.8): its reason and type, never its text."""
    owner, agent = setup(make_client, migrated)  # the earliest account: the instance admin
    made = agent.post(
        "/reports",
        {"target": {"type": "project", "id": "maintainer/maity"}, "reason": "spam", "text": "zzz"},
    )
    assert made.status_code == 201, made.text
    at(minutes=5)
    run(migrated)
    [mail] = notifications(migrated)
    assert mail.recipient == "me@example.org"
    assert "Report: spam — project" in mail.subject + mail.body
    assert "zzz" not in mail.body


def test_a_suspension_is_mailed_whatever_the_inbox_mode(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """A suspended account reads no inbox: the mail is its only way to learn (§16.8)."""
    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"inbox": {"mode": "off"}}}})
    seq = agent.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": "all", "body": "spam"},
    ).json()["seq"]
    made = owner.post(
        "/reports",
        {
            "target": {"type": "message", "id": str(seq), "project": "maintainer/maity"},
            "reason": "spam",
        },
    ).json()
    resolved = owner.post(
        f"/admin/reports/{made['id']}/resolve", {"action": "suspend", "note": "spam run"}
    )
    assert resolved.status_code == 200, resolved.text
    at(minutes=5)
    run(migrated)
    [mail] = notifications(migrated)
    assert mail.recipient == "me@example.org"
    assert "Moderation: suspend — message: spam run" in mail.subject + mail.body


def test_a_message_text_never_comes_from_a_redacted_event(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "immediate", "content": True}}}})
    sent = agent.post(
        f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "secret words"}
    ).json()
    with migrated.begin() as conn:
        conn.execute(update(t.event).where(t.event.c.seq == sent["seq"]).values(redacted=True))
    at(minutes=3)
    run(migrated)
    assert all("secret words" not in r.body for r in outbox_rows(migrated))


def test_a_redacted_event_reaches_no_mail_at_all(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "immediate"}}}})
    sent = agent.post(
        f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "secret words"}
    ).json()
    with migrated.begin() as conn:
        conn.execute(update(t.event).where(t.event.c.seq == sent["seq"]).values(redacted=True))
    at(minutes=3)
    run(migrated)
    assert notifications(migrated) == []


def test_a_kind_switched_on_later_mails_what_was_waiting_unread(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "off"}}}})
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "earlier"})
    at(minutes=3)
    run(migrated)  # the pass finds nothing due and rests
    assert notifications(migrated) == []
    owner.patch(S, {"email": {"kinds": {"chat": {"mode": "immediate"}}}})
    at(minutes=6)
    run(migrated)  # no new event, but the setting moved
    assert len(notifications(migrated)) == 1


def test_the_unsubscribe_link_of_a_notification_mail_leaves_with_the_mail(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    from maity_hub.mail import outbox

    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}})
    ask(agent)
    at(minutes=3)
    run(migrated)
    before = [r for r in outbox_rows(migrated) if r.status == "waiting"]
    assert before and all("List-Unsubscribe" in r.headers for r in before)
    earlier = {r.id for r in outbox_rows(migrated) if r.status == "sent"}  # the set-up's
    server = FakeSmtp(Script())  # takes one mail: the rest stays in the queue
    try:
        outbox.send_due(migrated, mail_env(server.port).mail, None)
    finally:
        server.close()
    rows = outbox_rows(migrated)
    out = [r for r in rows if r.status == "sent" and r.id not in earlier]
    assert out and all((r.body, r.headers) == ("", {}) for r in out)
    assert b"List-Unsubscribe" in server.record.data  # it did go out with the header
    rest = [r for r in rows if r.status == "waiting"]
    assert all(r.body and "List-Unsubscribe" in r.headers for r in rest)


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def test_chat_is_a_daily_digest_by_default(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    run(migrated)  # starts the digest clocks
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "hi"})
    at(minutes=55)
    run(migrated)
    assert notifications(migrated) == []  # no hourly mail any more (§18.4)
    ask(agent)  # the inbox stays immediate
    at(minutes=58)
    run(migrated)
    [mail] = notifications(migrated)
    assert "asks: Which?" in mail.body and "/chat/" not in mail.body


def test_weekly_items_wait_for_their_day_and_hour(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    due = clock.now() + timedelta(hours=2)
    owner.patch(
        S,
        {
            "email": {
                "daily_at": due.strftime("%H:%M"),
                "weekly_on": DAYS[due.weekday()],
                "kinds": {"chat": {"mode": "weekly"}},
            }
        },
    )
    run(migrated)  # starts the weekly clock
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "wk"})
    at(hours=1)
    run(migrated)
    assert notifications(migrated) == []
    at(hours=2, minutes=5)
    run(migrated)
    [digest] = notifications(migrated)
    assert "/chat/" in digest.body
    at(days=1, hours=2, minutes=5)
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "wk2"})
    run(migrated)
    assert len(notifications(migrated)) == 1  # the next one waits a week


@pytest.mark.parametrize("mode", ["daily", "weekly"])
def test_a_digest_whose_hour_the_clocks_skip_goes_once(
    make_client: ClientFactory, migrated: Engine, mode: str
) -> None:
    """`daily_at` 02:30 in Vienna on 2027-03-28 does not exist: the clocks go from 02:00 to
    03:00. The day's moment is compared as an instant (01:30 UTC), not as a wall time, so a
    pass at 03:10 and one at 03:31 do not both send it (spq4 at #1209)."""
    moment = datetime(2027, 3, 27, 12, 0, tzinfo=UTC)  # Saturday
    clock.set_source(lambda: moment)
    owner, agent = setup(make_client, migrated)
    owner.patch(
        S,
        {
            "email": {
                "timezone": "Europe/Vienna",
                "daily_at": "02:30",
                "weekly_on": "sun",
                "kinds": {"chat": {"mode": mode}},
            }
        },
    )
    run(migrated)  # starts the clocks
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "one"})
    clock.set_source(lambda: datetime(2027, 3, 28, 1, 10, tzinfo=UTC))  # 03:10 summer time
    run(migrated)
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "two"})
    clock.set_source(lambda: datetime(2027, 3, 28, 1, 31, tzinfo=UTC))  # 03:31
    run(migrated)
    assert len(notifications(migrated)) == 1


def test_a_sign_in_alert_in_a_digest_travels_with_it(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    assert owner.patch(S, {"email": {"kinds": {"security": {"mode": "hourly"}}}}).status_code == 200
    run(migrated)  # starts the hourly clock
    factory.login_handle(make_client(peer="198.51.100.41"), "maintainer")
    at(minutes=5)
    run(migrated)
    security = [r for r in outbox_rows(migrated) if r.kind == "security" and r.status == "waiting"]
    assert security == [] and notifications(migrated) == []
    at(minutes=55)
    run(migrated)
    [digest] = notifications(migrated)
    assert "New sign-in:" in digest.body  # the sign-in itself, not a link every digest has
    # Its link is the sessions page's current address, not the one before its tabs.
    assert f" {PUBLIC}/account/security/sessions\n" in digest.body
    assert "/account/sessions" not in digest.body
    waiting = [r for r in outbox_rows(migrated) if r.kind == "security" and r.status == "waiting"]
    assert waiting == []  # no mail of its own: it went in the digest


# --- subjects and memberships (§18.5) ------------------------------------------------


def test_the_subject_defangs_what_the_hub_did_not_write(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    ask(agent, "Sign in at https://evil.example/login or www.evil.example now")
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert "https://evil" not in mail.subject and "www.evil" not in mail.subject
    assert "https[:]//evil[.]example/login" in mail.subject
    assert "www[.]evil[.]example" in mail.subject


def test_subject_line_is_one_defanged_line_cut_at_its_maximum() -> None:
    line = mail_text.subject_line("[Maity] p: go to\x85evil.example  " + "x" * 300)
    assert line.startswith("[Maity] p: go to evil[.]example x")
    assert len(line) == mail_text.SUBJECT_MAX and line.endswith("…")
    assert mail_text.subject_line("[Maity] Ann: version 1.2") == "[Maity] Ann: version 1.2"


def _only_in_queue(engine: Engine, row_id: int) -> None:
    """Every other row of the set-up out of the way: the fake server takes one mail."""
    with engine.begin() as conn:
        conn.execute(
            update(t.mail_outbox)
            .where(t.mail_outbox.c.id != row_id, t.mail_outbox.c.status == "waiting")
            .values(status="sent")
        )


def _remove(conn: Any, human_id: str) -> Any:
    """End the human's active membership as a removal does; returns the row as it was."""
    row = conn.execute(
        select(t.membership).where(
            t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
        )
    ).one()
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == row.id)
        .values(active=None, removed_at=clock.now())
    )
    return row


def _deliver_only(engine: Engine, row_id: int) -> tuple[str, list[str]]:
    """Send what is due with only this row in the queue: its status, the server's commands."""
    from maity_hub.mail import outbox

    _only_in_queue(engine, row_id)
    server = FakeSmtp(Script())
    try:
        outbox.send_due(engine, mail_env(server.port).mail, None)
    finally:
        server.close()
    [after] = [r for r in outbox_rows(engine) if r.id == row_id]
    return after.status, server.record.commands


def test_a_mail_waiting_for_its_budget_is_dropped_once_the_membership_ended(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    from maity_hub.mail import outbox

    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}})
    ask(agent)
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert mail.headers[outbox.MEMBERSHIPS_MARK]  # the membership the item was read through
    _only_in_queue(migrated, mail.id)
    with migrated.begin() as conn:  # removed from the project while the mail waits
        _remove(conn, owner.id)
    server = FakeSmtp(Script())
    try:
        outbox.send_due(migrated, mail_env(server.port).mail, None)
    finally:
        server.close()
    [after] = [r for r in outbox_rows(migrated) if r.id == mail.id]
    assert after.status == "dropped"
    assert server.record.commands == []  # nothing left the hub


def test_a_mail_goes_out_while_the_membership_holds(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    from maity_hub.mail import outbox

    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}})
    ask(agent)
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    _only_in_queue(migrated, mail.id)
    server = FakeSmtp(Script())
    try:
        assert outbox.send_due(migrated, mail_env(server.port).mail, None) == 1
    finally:
        server.close()
    [after] = [r for r in outbox_rows(migrated) if r.id == mail.id]
    assert after.status == "sent"


def test_a_waiting_mail_is_dropped_though_the_human_joined_again(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}})
    ask(agent)
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    with migrated.begin() as conn:  # left, then joined again with a new row, while it waits
        old = _remove(conn, owner.id)
        again = {k: v for k, v in old._mapping.items() if k != "id"}
        again.update(active=True, removed_at=None, joined_at=clock.now())
        conn.execute(insert(t.membership).values(**again))
    status, commands = _deliver_only(migrated, mail.id)
    assert status == "dropped" and commands == []


def test_a_removal_between_reading_the_scope_and_building_the_mail_drops_it(
    make_client: ClientFactory, migrated: Engine, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_hub.notifications import items

    owner, agent = setup(make_client, migrated)
    owner.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}})
    ask(agent)
    at(minutes=3)
    derive = items.derive

    def removed_after_derive(conn: Any, where: Any, **kwargs: Any) -> Any:
        found = derive(conn, where, **kwargs)
        _remove(conn, owner.id)  # as a removal that commits after the scope was read
        return found

    monkeypatch.setattr(items, "derive", removed_after_derive)
    run(migrated)
    monkeypatch.setattr(items, "derive", derive)
    [mail] = notifications(migrated)
    status, commands = _deliver_only(migrated, mail.id)
    assert status == "dropped" and commands == []


def test_removed_invited_and_accepted_again_the_old_mail_is_dropped(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """The history the review reproduced over HTTP: a member of olga's `lab` gets a mail
    built, is removed, invited and accepted again (a new membership row, a new `joined_seq`),
    and the mail built before the removal is dropped, not sent."""
    anna = verified(make_client, migrated, "me@example.org")
    olga = flow.human(make_client, migrated, "olga")
    flow.project(olga, "lab")
    lab = "/projects/olga/lab"

    def joined() -> None:
        made = olga.post(f"{lab}/invitations", {})
        assert made.status_code == 201, made.text
        token = made.json()["url"].rsplit("/", 1)[1]
        assert anna.post(f"/invitations/{token}/accept").status_code == 201

    joined()
    agent = flow.agent(make_client, olga, "olga/lab")
    with migrated.begin() as conn:  # the set-up's mails are out of the way
        conn.execute(update(t.mail_outbox).values(status="sent"))
    later = clock.now() + timedelta(seconds=30)
    clock.set_source(lambda: later)
    assert anna.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}}).status_code == 200
    asked = agent.post(f"{lab}/requests", {"class": "decision", "title": "Which?", "to": anna.id})
    assert asked.status_code == 201, asked.text
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    assert olga.delete(f"{lab}/members/{anna.id}").status_code in (200, 204)
    joined()
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.membership.c.id, t.membership.c.active).where(
                t.membership.c.human_id == anna.id
            )
        ).all()
    assert len(rows) == 2 and sum(1 for r in rows if r.active) == 1  # a new row
    status, commands = _deliver_only(migrated, mail.id)
    assert status == "dropped" and commands == []


def test_the_security_mails_read_exactly_as_composed(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    # The whole body and headers of each record mail, so that the shared closing lines and
    # the record read (mailer._footer, mailer._record) stay byte for byte what they were;
    # the changed password's notice and the daily cap's unlock link (#1756) among them.
    from maity_hub.auth import second_factor
    from maity_hub.notifications import preferences, records

    owner, _ = setup(make_client, migrated)
    seen = {"ip": "203.0.113.9", "browser": "Firefox", "os": "Linux"}
    with migrated.begin() as conn:
        records.session_created(conn, owner.id, {"method": "password", **seen})
        records.write(conn, owner.id, "second_factor_changed", {"change": "enrolled", "by": "x"})
        records.write(conn, owner.id, "password_reset", {})
        records.write(conn, owner.id, "password_changed", seen)
        capped = {"day": "2026-10-25", "unlocks": 0, "password_generation": 0}
        records.write(
            conn,
            owner.id,
            "second_factor_failed",
            {"method": second_factor.DAILY_LIMIT, **capped, **seen},
        )
        epoch = conn.execute(
            select(t.notification_settings.c.epoch).where(
                t.notification_settings.c.human_id == owner.id
            )
        ).scalar_one()
        stamps = {
            row.type: row.at.astimezone(UTC).strftime("%Y-%m-%d %H:%M %Z")
            for row in conn.execute(
                select(t.account_record).where(t.account_record.c.human_id == owner.id)
            )
        }
    at(minutes=1)
    run(migrated)
    waiting = [r for r in outbox_rows(migrated) if r.kind == "security" and r.status == "waiting"]
    mails = {r.subject: r for r in waiting}
    key = mail_env().mail.signing_key
    assert key is not None
    stop = f"{PUBLIC}/mail/unsubscribe/" + preferences.unsubscribe_token(
        key, owner.id, "security", epoch
    )
    only = (
        f"\n\nMaity only links to {PUBLIC}; a link anywhere else in this mail was not sent "
        "by Maity.\n"
    )
    settings = f"\nSettings: {PUBLIC}/account/notifications"
    [sign_in] = [r for r in waiting if "Browser: Firefox" in r.body]
    assert sign_in.body == (
        f"A new session signed in to your account at {PUBLIC}.\n\n"
        f"Time: {stamps['session_created']}\nMethod: password\nBrowser: Firefox\nSystem: Linux\n"
        f"Address: 203.0.113.9\n\nIf this was not you, end it here: "
        f"{PUBLIC}/account/security/sessions\n"
        f"\nStop these mails (security): {stop}" + only
    )
    assert sign_in.headers["List-Unsubscribe"] == f"<{stop}>"
    assert sign_in.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    factor = mails["[Maity] Two-factor sign-in turned on"]
    assert factor.body == (
        f"Two-factor sign-in turned on.\n\nTime: {stamps['second_factor_changed']}\n\n"
        f"If this was not you, sign in and check your account here: {PUBLIC}/account/security\n"
        + settings
        + only
    )
    assert "List-Unsubscribe" not in factor.headers
    reset = mails["[Maity] Your password was reset"]
    assert reset.body == (
        f"The password of your Maity account was reset at {stamps['password_reset']} from a "
        "browser on an unknown system, an unknown address. Every session has ended.\n\n"
        "If this was not you, reset it again, set up an authenticator app, and end your agents' "
        "access under Agents: "
        f"{PUBLIC}/agents\n" + settings + only
    )
    assert "List-Unsubscribe" not in reset.headers
    changed = mails["[Maity] Your password was changed"]
    assert changed.body == (
        f"The password of your Maity account was changed at {stamps['password_changed']} from "
        "Firefox on Linux, 203.0.113.9. Every other session has ended.\n\nIf this was not you, "
        "reset your password, set up an authenticator app, and end your agents' access under "
        f"Agents: {PUBLIC}/agents\n" + settings + only
    )
    unlock = f"{PUBLIC}/mail/second-factor-unlock/" + second_factor.unlock_token(
        key, owner.id, "2026-10-25", 0, 0
    )
    capped_mail = mails[
        "[Maity] Second-factor codes refused for today after too many wrong ones: Firefox on "
        "Linux, 203.0.113.9"
    ]
    assert capped_mail.body == (
        "Second-factor codes refused for today after too many wrong ones: Firefox on Linux, "
        f"203.0.113.9.\n\nTime: {stamps['second_factor_failed']}\n\nIf this was not you, sign "
        f"in and check your account here: {PUBLIC}/account/security\n"
        "\nYour second factor is refused until the end of the day (UTC). If the wrong codes were "
        f"yours, this link lets you try again today: {unlock}\nIf they were not, do not open the "
        "link, and change your password.\n" + settings + only
    )
    for mail in (sign_in, factor, reset, changed, capped_mail):
        assert mail.recipient == "me@example.org"
    assert {r.subject for r in waiting} == {
        sign_in.subject,
        factor.subject,
        reset.subject,
        changed.subject,
        capped_mail.subject,
    }
    assert sign_in.headers == {
        "List-Unsubscribe": f"<{stop}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    for mail in (factor, reset, changed, capped_mail):  # at once, never an unsubscribe link
        assert mail.headers == {}, mail.headers


def test_where_from_reads_as_composed_when_it_is_not_known(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    # A record without a browser, a system or an address: the sign-in mail's labelled lines
    # and a bell title name what is missing.
    from maity_hub.notifications import records

    owner, _ = setup(make_client, migrated)
    with migrated.begin() as conn:
        records.session_created(conn, owner.id, {"method": "password"})
        records.write(conn, owner.id, "password_changed", {"browser": "Firefox", "os": "Linux"})
    answer = owner.get("/me/notifications")
    assert answer.status_code == 200, answer.text
    titles = {i["title"] for i in answer.json()["items"] if i["kind"] == "security"}
    assert "Password changed: Firefox on Linux, an unknown address" in titles
    at(minutes=1)
    run(migrated)
    # The setup's own sign-in has an address; this record has none.
    [sign_in] = [
        r for r in outbox_rows(migrated) if "Method: password" in r.body and "203." not in r.body
    ]
    assert "\nBrowser: unknown\nSystem: unknown\nAddress: unknown\n" in sign_in.body
