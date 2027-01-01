"""docs/api.md §2.9: `GET /me/export`, a human's own data as one JSON document."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, events, handles
from maity_hub import tables as t
from maity_hub.notifications.address import row_of
from maity_hub.routes import me
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_join_pickup import setup as setup  # noqa: F401  (a runner and a placement)

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


@pytest.fixture
def colleague(owner: flow.Human, make_client: ClientFactory, migrated: Engine) -> flow.Human:
    colleague = flow.human(make_client, migrated, "colleague")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "member", human_id=colleague.id)
    return colleague


def export(who: flow.Human) -> Any:
    me.EXPORTS.reset()  # each test reads several exports; the limit has its own test
    response = who.get("/me/export")
    assert response.status_code == 200, response.text
    return response


def created(response: Any) -> dict[str, Any]:
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def say(who: Any, body: str, **extra: Any) -> dict[str, Any]:
    message = {"kind": "message", "type": "notice", "to": "all", "body": body, **extra}
    return created(who.post(f"{PROJECT}/events", message))


def card(who: Any, title: str, body: str | None = None) -> dict[str, Any]:
    return created(who.post(f"{PROJECT}/tasks", {"title": title, "body": body}))


def note(who: Any, card_id: str, body: str) -> dict[str, Any]:
    return created(who.post(f"{PROJECT}/tasks/{card_id}/notes", {"body": body}))


def test_one_document_to_save(owner: flow.Human) -> None:
    owner.patch("/me/notification-settings", {"not_listening": {"mode": "bell", "minutes": 25}})
    owner.patch("/projects/maintainer/maity/me/settings", {"not_listening": {"minutes": 15}})
    response = export(owner)
    today = clock.now().date().isoformat()
    assert response.headers["content-disposition"] == (
        f'attachment; filename="maity-export-maintainer-{today}.json"'
    )
    body = response.json()
    assert body["format"] == 1
    assert body["exported_at"]
    assert set(body) == {
        "format",
        "exported_at",
        "account",
        "sessions",
        "identities",
        "second_factor",
        "forge_links",
        "forge_credentials",  # §11.8: every field but the token
        "decision_model",  # §11.9: null, or every field but the key and the endpoint
        "organisations",
        "abuse_reports",
        "campaign_origin",
        "conversation_meat_proxy",
        "organisation_invitations",
        "runners",
        "agent_profiles",
        "memberships",
        "messages",
        "chat_messages",
        "chat_verdicts",
        "requests_asked",
        "answers_given",
        "cards_created",
        "card_reports",
        "card_approvals",
        "card_notes",
        "jour_fixe_answers",
        "pinned_conversations",
        "contacts",
        "contact_of",
        "chat_access",
        "chat_access_history",
        "restricted_texts",
        "cross_chats",
        "preferences_versions",
        "briefing_versions",  # §6.28: the account's own briefing texts, every version
        "account_records",
        "invitations",
        "join_links",
        "memory_entries",
    }
    assert body["decision_model"] is None  # none stored
    account = body["account"]
    assert (account["handle"], account["id"]) == ("maintainer", owner.id)
    assert {"display_name", "avatar_url", "addresses", "terms", "preferences"} <= set(account)
    assert set(account["notification_settings"]) == {"browser", "email", "not_listening"}
    assert account["notification_settings"]["not_listening"] == {"mode": "bell", "minutes": 25}
    assert [m["project"] for m in body["memberships"]] == ["maintainer/maity"]
    membership = body["memberships"][0]
    assert (membership["trust"], membership["left_at"]) == ("owner", None)
    assert membership["own_settings"] == {"not_listening": {"minutes": 15}}
    [session] = body["sessions"]
    assert session["method"] and session["created_at"] and session["last_seen_at"]
    assert set(session["device"]) == {"browser", "os"}


def test_the_record_of_once_is_left_out_of_the_inviters_export(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9, §3.4: the record that the account invited a person by handle once names the
    invitee, as `invitations` names none, so it is left out; the invitation is there."""
    anna = flow.human(make_client, migrated, "anna")
    made = created(owner.post(f"{PROJECT}/invitations", {"handle": "anna"}))
    with migrated.connect() as conn:
        assert conn.execute(select(t.invitation_once)).all() != []
    response = export(owner)
    [item] = response.json()["invitations"]
    assert item["id"] == made["id"] and "exempt" not in item
    assert anna.id not in str(item) and "anna" not in str(item)
    assert not [key for key in response.json() if "once" in key]


def test_an_agent_is_refused(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    refused = agent.get("/me/export")
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "humans_only"


def test_once_in_ten_minutes(owner: flow.Human) -> None:
    export(owner)
    again = owner.get("/me/export")
    assert again.status_code == 429
    assert again.json()["error"]["code"] == "rate_limited"
    assert 0 < int(again.headers["Retry-After"]) <= 600


def test_no_secret_in_it(owner: flow.Human, make_client: ClientFactory, migrated: Engine) -> None:
    agent = flow.agent(make_client, owner)
    body = export(owner).text
    with migrated.connect() as conn:
        human = conn.execute(select(t.human).where(t.human.c.id == owner.id)).one()
        sessions = conn.execute(
            select(t.human_session).where(t.human_session.c.human_id == owner.id)
        ).all()
        verifiers = conn.execute(select(t.credential.c.verifier)).scalars().all()
        joins = conn.execute(select(t.join_link.c.token_hash, t.join_link.c.code_hash)).all()
    secrets = [human.password_hash, agent.credential, owner.csrf, *verifiers]
    secrets += [s.id_hash for s in sessions] + [s.csrf_token for s in sessions]
    secrets += [value for row in joins for value in row]
    cookies = [c.value for c in owner.client.cookies.jar]
    for secret in secrets + cookies:
        assert secret and secret not in body
    assert "password_hash" not in body and "verifier" not in body
    # The agent profile is there, with its membership, without its credential.
    [profile] = export(owner).json()["agent_profiles"]
    assert profile["id"] == agent.id
    assert [m["project"] for m in profile["memberships"]] == ["maintainer/maity"]


def test_a_gitlab_project_token_the_owner_set_stays_out(
    owner: flow.Human, migrated: Engine
) -> None:
    """A GitLab project's token is a credential (§17.4.1, §2.9): neither the token, its sealed
    bytes nor its row reach the export of the human who set it."""
    now = clock.now()
    with migrated.begin() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
        conn.execute(
            insert(t.forge_project_token).values(
                project_id=project_id,
                url="https://gitlab.example/acme/widget",
                token_sealed=b"sealed-project-token-bytes",
                set_by=owner.id,
                set_at=now,
                generation="b" * 32,
                checked_at=now,
                scopes=["read_api"],
                last_result="ok",
            )
        )
    body = export(owner).text
    assert "sealed-project-token-bytes" not in body
    assert "forge_project_token" not in body and "read_api" not in body
    assert "gitlab.example" not in body  # the row's URL: the project has none of its own here


def test_what_they_wrote(owner: flow.Human, colleague: flow.Human) -> None:
    mine = card(colleague, "Colleague's card", "Colleague's body")
    theirs = card(owner, "Owner's card", "Owner's secret plan")
    message = say(colleague, "Hello from the colleague", task_id=theirs["id"])
    written = note(colleague, theirs["id"], "A note by the colleague")
    asked = created(
        colleague.post(f"{PROJECT}/requests", {"class": "decision", "title": "Ship it?"})
    )
    answered = owner.post(
        f"{PROJECT}/requests/{asked['id']}/answer", {"text": "Yes, the owner says ship"}
    )
    assert answered.status_code == 200, answered.text
    say(owner, "The owner's own words")

    response = export(colleague)
    body = response.json()
    [sent] = body["messages"]
    assert (sent["project"], sent["id"]) == ("maintainer/maity", f"evt-{message['seq']}")
    assert sent["body"] == "Hello from the colleague" and sent["at"]
    # The owner's card is the thing the message belongs to: its title, never its body.
    assert sent["task"] == {"id": theirs["id"], "title": "Owner's card"}
    [created_card] = body["cards_created"]
    assert created_card["id"] == mine["id"] and created_card["project"] == "maintainer/maity"
    assert created_card["as_created"]["title"] == "Colleague's card"
    assert created_card["as_created"]["body"] == "Colleague's body"
    [noted] = body["card_notes"]
    assert (noted["id"], noted["body"]) == (written["id"], "A note by the colleague")
    assert noted["card"] == {"id": theirs["id"], "title": "Owner's card"}
    [request] = body["requests_asked"]
    assert (request["id"], request["title"], request["status"]) == (
        asked["id"],
        "Ship it?",
        "answered",
    )
    assert body["answers_given"] == []
    # Nothing that is only the owner's.
    for text in ("Owner's secret plan", "The owner's own words", "Yes, the owner says ship"):
        assert text not in response.text

    # The owner's export has the answer, under the colleague's title.
    [given] = export(owner).json()["answers_given"]
    assert given["request"] == {"id": asked["id"], "title": "Ship it?"}
    assert given["text"] == "Yes, the owner says ship" and given["answered_at"]


def test_a_review_result_is_exported_with_its_review(
    owner: flow.Human, colleague: flow.Human
) -> None:
    """§8.4: what a review result judged and read is part of the message they wrote."""
    review = {
        "subject": "#743",
        "head": "7039a4b6fd8b988d71a63338711da188fcd95fba",
        "verdict": "changes",
        "cites": [
            {"path": "docs/api.md", "line": 11929, "quote": "the inbox item appears"},
            {"path": "old.py", "line": None, "quote": "def removed():"},
        ],
    }
    say(colleague, "One P1.", type="review_result", review=review)
    say(colleague, "A plain notice")
    [first, second] = export(colleague).json()["messages"]
    assert first["type"] == "review_result" and first["review"] == review
    assert second["type"] == "notice" and second["review"] is None
    # §6.36: the hub's stamp beside it, part of the message they hold (the lead's ruling 4 on
    # part 2, 2026-12-25)
    assert first["review_stamp"] == {
        "vendor": "human",
        "kind": "human",
        "model_source": None,
        "from_harness": False,
    }
    assert second["review_stamp"] is None


def test_an_edited_note_carries_its_mark_and_the_reason_only_where_the_caller_edited(
    owner: flow.Human, colleague: flow.Human
) -> None:
    """§2.9 and §6.16: a note the caller edited shows `edited` with their own reason; one an
    admin edited shows when and by whom, never the admin's reason; an unedited one `null`."""
    theirs = card(owner, "Owner's card")
    own = note(colleague, theirs["id"], "First words")
    other = note(colleague, theirs["id"], "Second words")
    plain = note(colleague, theirs["id"], "Never touched")
    path = f"{PROJECT}/tasks/{theirs['id']}/notes"
    mine = colleague.patch(
        f"{path}/{own['id']}", {"body": "Better words", "base_version": 1, "reason": "typo"}
    )
    assert mine.status_code == 200, mine.text
    theirs_edit = owner.patch(
        f"{path}/{other['id']}",
        {"body": "Tidied", "base_version": 1, "reason": "The admin's own words"},
    )
    assert theirs_edit.status_code == 200, theirs_edit.text

    response = export(colleague)
    notes = {n["id"]: n for n in response.json()["card_notes"]}
    assert notes[own["id"]]["body"] == "Better words"
    edited = notes[own["id"]]["edited"]
    assert (edited["by"], edited["reason"]) == (colleague.id, "typo") and edited["at"]
    edited = notes[other["id"]]["edited"]
    assert (edited["by"], edited["reason"]) == (owner.id, None) and edited["at"]
    assert notes[plain["id"]]["edited"] is None
    assert "The admin's own words" not in response.text


@pytest.mark.parametrize("by", [True, False, None, "7", 7.0])
def test_an_edit_mark_whose_editor_is_no_row_id_reads_as_not_edited(by: Any) -> None:
    """The mark's `by` is a membership row id (§6.16); a JSON `true`, `false`, a string or a
    float is none, so the note reads as not edited rather than naming row 1 or 0."""
    from maity_hub import export as exporting

    mark = {"by": by, "at": "2026-12-07T00:00:00Z", "reason": "x"}
    assert exporting._edited(mark, {1, 7}, {1: "hum-one", 7: "hum-seven"}) is None
    assert exporting._edited({**mark, "by": 7}, {7}, {7: "hum-seven"}) == {
        "at": "2026-12-07T00:00:00Z",
        "by": "hum-seven",
        "reason": "x",
    }


def test_redacted_stays_redacted(owner: flow.Human, colleague: flow.Human) -> None:
    theirs = card(owner, "Owner's card")
    message = say(colleague, "Something I regret")
    written = note(colleague, theirs["id"], "A regretted note")
    redacted = owner.post(
        f"{PROJECT}/events/{message['seq']}/redact", {"reason": "the owner's reason"}
    )
    assert redacted.status_code == 200, redacted.text
    path = f"{PROJECT}/tasks/{theirs['id']}/notes/{written['id']}/redact"
    assert owner.post(path, {"reason": "the owner's reason", "base_version": 1}).status_code == 200

    response = export(colleague)
    body = response.json()
    [sent] = body["messages"]
    assert sent["redacted"] is True and "body" not in sent
    assert sent["redaction"]["by"] == owner.id
    [noted] = body["card_notes"]
    assert noted["redacted"] is True and "body" not in noted
    for text in ("Something I regret", "A regretted note", "the owner's reason"):
        assert text not in response.text


def test_a_project_they_left(owner: flow.Human, colleague: flow.Human) -> None:
    theirs = card(owner, "Owner's card")
    written = note(colleague, theirs["id"], "Written while a member")
    removed = owner.delete(f"{PROJECT}/members/{colleague.id}")
    assert removed.status_code == 200, removed.text

    body = export(colleague).json()
    [membership] = body["memberships"]
    assert membership["project"] == "maintainer/maity" and membership["left_at"]
    [noted] = body["card_notes"]
    assert noted["body"] == "Written while a member" and noted["id"] == written["id"]
    # The card is no longer theirs to read: its id alone.
    assert noted["card"] == {"id": theirs["id"], "title": None}


def test_what_the_hub_built_from_others_words_stays_out(
    owner: flow.Human, colleague: flow.Human, migrated: Engine
) -> None:
    """A jour fixe decision filed in the caller's name and a card a jour fixe adopted
    carry another person's words (§20.6); a withdrawal reason is its withdrawer's."""
    built = created(colleague.post(f"{PROJECT}/requests", {"class": "decision", "title": "JF"}))
    withdrawn = created(
        colleague.post(f"{PROJECT}/requests", {"class": "decision", "title": "Pulled"})
    )
    adopted = card(colleague, "Proposer's title", "Proposer's text")
    with migrated.begin() as conn:
        conn.execute(
            t.request.update()
            .where(t.request.c.id == built["id"])
            .values(jour_fixe={"round_id": "jfr-x", "proposal_id": "p1"})
        )
        conn.execute(
            t.request.update()
            .where(t.request.c.id == withdrawn["id"])
            .values(status="withdrawn", withdrawn_at=clock.now(), withdraw_reason="An admin's word")
        )
        conn.execute(
            t.card.update().where(t.card.c.id == adopted["id"]).values(jour_fixe={"round": "jfr-x"})
        )
    body = export(colleague).json()
    asked = {r["id"]: r for r in body["requests_asked"]}
    assert built["id"] not in asked
    assert (
        asked[withdrawn["id"]]["withdrawn_at"] and asked[withdrawn["id"]]["withdraw_reason"] is None
    )
    [made] = [c for c in body["cards_created"] if c["id"] == adopted["id"]]
    assert made["as_created"] is None


def test_forge_links_are_login_kind_and_created_never_a_token(
    owner: flow.Human, migrated: Engine
) -> None:
    """§2.9: the forge links (§11.4) as login, kind and when made; never a token."""
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(
            t.forge_link.insert().values(
                id="fgl-own", human_id=owner.id, forge="github", installation_id=4711,
                account_id=1, account_login="maintainer-gh", account_type="User",
                repository_selection="all", status="active", linked_at=now, checked_at=now,
            )
        )  # fmt: skip
        conn.execute(
            t.forge_token.insert().values(
                human_id=owner.id, forge="github", login="maintainer-gh",
                token_sealed=b"very-secret-sealed-bytes", status="active", set_at=now,
                checked_at=now,
            )
        )  # fmt: skip
    response = export(owner)
    links = response.json()["forge_links"]
    assert [(link["kind"], link["login"]) for link in links] == [
        ("app", "maintainer-gh"),
        ("token", "maintainer-gh"),
    ]
    assert all(set(link) == {"kind", "forge", "login", "status", "created"} for link in links)
    assert "very-secret-sealed-bytes" not in response.text and "4711" not in response.text


def test_the_organisations_are_handle_role_and_when_they_joined(
    make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_orgs import add_member, make_org

    who = flow.human(make_client, migrated)
    mine = make_org(who, "my-team", "My Team")
    boss = flow.human(make_client, migrated, "boss")
    theirs = make_org(boss, "their-team", "Their Team")
    add_member(migrated, theirs["id"], who.id, "admin")
    gone = make_org(who, "gone-team", "Gone Team")
    assert gone["id"] != mine["id"]
    from tests.test_orgs import delete_org

    assert delete_org(who, "gone-team", "gone-team").status_code == 204
    shown = who.get("/me/export").json()["organisations"]
    assert [(o["handle"], o["role"]) for o in shown] == [
        ("my-team", "owner"),
        ("their-team", "admin"),
    ]
    assert set(shown[0]) == {"handle", "role", "joined"}


def test_the_invitations_a_human_sent_are_in_their_export(
    make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_orgs import make_org

    who = flow.human(make_client, migrated)
    make_org(who, "my-team", "My Team")
    flow.human(make_client, migrated, "guest")
    first = who.post("/orgs/my-team/members/invitations", {"handle": "guest", "role": "admin"})
    second = who.post(
        "/orgs/my-team/members/invitations", {"handle": "nobody-here", "role": "member"}
    )
    assert first.status_code == second.status_code == 202
    assert who.delete(f"/orgs/my-team/members/invitations/{first.json()['id']}").status_code == 204
    shown = who.get("/me/export").json()["organisation_invitations"]
    assert [(i["handle"], i["role"], i["status"]) for i in shown] == [
        ("guest", "admin", "revoked"),
        ("nobody-here", "member", "open"),
    ]
    assert all(i["organisation"] == "my-team" for i in shown)
    assert set(shown[0]) == {
        "organisation",
        "handle",
        "role",
        "status",
        "created",
        "expires",
        "closed",
    }
    assert "request" not in str(shown)


def test_the_campaign_origin_is_in_the_export_while_the_hub_keeps_it(
    owner: flow.Human, migrated: Engine
) -> None:
    from sqlalchemy import insert

    assert export(owner).json()["campaign_origin"] is None
    with migrated.begin() as conn:
        conn.execute(
            insert(t.campaign_origin).values(
                human_id=owner.id,
                variant="maintainers",
                campaign="x-h1-w1",
                registered_at=clock.now(),
            )
        )
    assert export(owner).json()["campaign_origin"] == {
        "variant": "maintainers",
        "campaign": "x-h1-w1",
        "registered_on": clock.now().date().isoformat(),
    }


def test_the_interface_language_is_in_the_export(owner: flow.Human) -> None:
    assert export(owner).json()["account"]["interface_language"] is None
    assert owner.patch("/me", {"interface_language": "de"}).status_code == 200
    assert export(owner).json()["account"]["interface_language"] == "de"


def test_the_public_profile_fields_are_in_the_export_public_stats_among_them(
    owner: flow.Human,
) -> None:
    account = export(owner).json()["account"]
    assert (account["public_profile"], account["public_presence"]) == (True, True)
    assert (account["public_stats"], account["public_bio"]) == (False, None)
    assert account["public_agents"] == "public_projects"
    changed = {"public_stats": True, "public_bio": "hi", "public_agents": "all"}
    assert owner.patch("/me", changed).status_code == 200
    account = export(owner).json()["account"]
    assert (account["public_stats"], account["public_bio"]) == (True, "hi")
    assert account["public_agents"] == "all"
    assert (account["website"], account["social"], account["links_visible"]) == (
        None,
        {},
        "private",
    )


def test_the_account_carries_its_aliases_oldest_first_a_retired_one_too(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9 names the aliases in the account (§6.24): every handle the person gave up, oldest
    first. An account never retires its own aliases (only a deleted profile's are, §6.3), but
    the export reads them retired ones included, so a row kept for the record is shown too."""
    ann = flow.human(make_client, migrated, "ann")
    assert export(ann).json()["account"]["aliases"] == []
    for handle in ("ann-two", "ann-three"):
        renamed = ann.patch("/me", {"handle": handle})
        assert renamed.status_code == 200, renamed.text
    with migrated.begin() as conn:
        conn.execute(
            insert(t.handle_alias).values(
                human_id=ann.id,
                scope=handles.HUMANS,
                handle="ann-retired",
                created_at=clock.now(),
                live=None,
            )
        )
    account = export(ann).json()["account"]
    assert account["handle"] == "ann-three"
    assert account["aliases"] == ["ann", "ann-two", "ann-retired"]
    # Another person's aliases are not the caller's.
    other = flow.human(make_client, migrated, "bob")
    assert export(other).json()["account"]["aliases"] == []


def test_a_withdrawal_reason_is_the_callers_where_they_withdrew_it(
    owner: flow.Human, colleague: flow.Human, migrated: Engine
) -> None:
    """A withdrawal reason is shown only when the caller withdrew the request (§2.9), told by
    the request's own `request_withdrawn` in its project: an event of another project, or one
    whose subject is not a request, never decides it."""
    mine = created(colleague.post(f"{PROJECT}/requests", {"class": "decision", "title": "Mine"}))
    theirs = created(
        colleague.post(f"{PROJECT}/requests", {"class": "decision", "title": "Pulled"})
    )
    pulled = colleague.post(f"{PROJECT}/requests/{mine['id']}/withdraw", {"reason": "My reason"})
    assert pulled.status_code == 200, pulled.text
    other = flow.project(owner, "other")
    elsewhere = factory.membership(migrated, other["id"], "member", human_id=colleague.id)
    with events.transaction(migrated) as conn:
        conn.execute(
            update(t.request)
            .where(t.request.c.id == theirs["id"])
            .values(status="withdrawn", withdrawn_at=clock.now(), withdraw_reason="An admin's word")
        )
        project_id = conn.execute(
            select(t.request.c.project_id).where(t.request.c.id == theirs["id"])
        ).scalar_one()
        here = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.human_id == colleague.id,
            )
        ).scalar_one()
        # The colleague's own events naming that request's id, but in another project, and
        # with another subject type in its own project: neither is its withdrawal.
        events.emit(
            conn,
            other["id"],
            "request_withdrawn",
            [],
            {},
            actor=events.Actor(membership_id=elsewhere),
            subject=("request", theirs["id"]),
        )
        events.emit(
            conn,
            project_id,
            "request_withdrawn",
            [],
            {},
            actor=events.Actor(membership_id=here),
            subject=("task", theirs["id"]),
        )
    asked = {r["id"]: r for r in export(colleague).json()["requests_asked"]}
    assert asked[mine["id"]]["withdraw_reason"] == "My reason"
    assert asked[theirs["id"]]["withdrawn_at"] and asked[theirs["id"]]["withdraw_reason"] is None


def test_the_answers_are_those_of_the_callers_memberships_in_their_projects(
    owner: flow.Human, colleague: flow.Human, migrated: Engine
) -> None:
    """`answers_given` holds what a membership of the caller answered in that membership's
    project; a row naming the membership in a project it is not in is not their answer."""
    asked = created(colleague.post(f"{PROJECT}/requests", {"class": "decision", "title": "Ok?"}))
    done = owner.post(f"{PROJECT}/requests/{asked['id']}/answer", {"text": "Yes"})
    assert done.status_code == 200, done.text
    # A project of the colleague's, which the owner is no member of.
    other = flow.project(colleague, "other")
    forged = created(
        colleague.post("/projects/colleague/other/requests", {"class": "decision", "title": "No"})
    )
    with migrated.begin() as conn:
        answerer = conn.execute(
            select(t.request.c.answered_by).where(t.request.c.id == asked["id"])
        ).scalar_one()
        conn.execute(
            update(t.request)
            .where(t.request.c.id == forged["id"], t.request.c.project_id == other["id"])
            .values(
                status="answered",
                answered_by=answerer,
                answered_at=clock.now(),
                answer={"text": "Not theirs", "by": None},
            )
        )
    given = export(owner).json()["answers_given"]
    assert [(a["id"], a["text"]) for a in given] == [(asked["id"], "Yes")]


def put(who: flow.Human, path: str, body: dict[str, Any]) -> None:
    response = who.client.put(f"/api/v1{path}", json=body, headers={"X-CSRF-Token": who.csrf})
    assert response.status_code == 200, response.text


# --- what tsk-ne6hk5m95dr4 added (the owner's decision of 2026-12-05) -----------------------


def test_every_soul_and_preferences_version_is_in_the_owners_export_only(
    owner: flow.Human, colleague: flow.Human, make_client: ClientFactory
) -> None:
    """§2.9: every version of the souls of their profiles (§19.1) and of their preferences
    (§19.4), not only the current text."""
    agent = flow.agent(make_client, owner)
    put(owner, f"/agents/{agent.id}/soul", {"markdown": "First soul."})
    put(owner, f"/agents/{agent.id}/soul", {"markdown": "Second soul."})
    put(owner, "/me/preferences", {"markdown": "Short answers."})
    put(owner, "/me/preferences", {"markdown": "Direct and short.", "base_version": 1})
    put(colleague, "/me/preferences", {"markdown": "The colleague's own way."})

    response = export(owner)
    body = response.json()
    [profile] = body["agent_profiles"]
    assert [(v["version"], v["markdown"]) for v in profile["soul_versions"]] == [
        (1, "First soul."),
        (2, "Second soul."),
    ]
    assert profile["soul_versions"][0]["by"] == {"kind": "human", "id": owner.id}
    assert set(profile["soul_versions"][0]) == {"version", "markdown", "by", "at"}
    assert [(v["version"], v["markdown"]) for v in body["preferences_versions"]] == [
        (1, "Short answers."),
        (2, "Direct and short."),
    ]
    assert body["preferences_versions"][0]["by_kind"] == "human"
    assert "The colleague's own way." not in response.text

    theirs = export(colleague)
    assert [v["markdown"] for v in theirs.json()["preferences_versions"]] == [
        "The colleague's own way."
    ]
    assert theirs.json()["agent_profiles"] == []
    for text in ("First soul.", "Second soul.", "Short answers.", "Direct and short."):
        assert text not in theirs.text


def test_the_accounts_records_are_in_its_export_and_no_one_elses(
    owner: flow.Human, colleague: flow.Human, migrated: Engine
) -> None:
    """§2.9, §18.1: every audit record the hub keeps about the account, with its data."""
    from maity_hub.notifications import records

    with migrated.begin() as conn:
        records.write(conn, owner.id, "password_changed", {"ip": "198.51.100.8", "os": "Own-OS"})
        records.write(conn, colleague.id, "password_changed", {"ip": "203.0.113.9", "os": "Other"})
        kept = conn.execute(
            select(t.account_record.c.n, t.account_record.c.type)
            .where(t.account_record.c.human_id == owner.id)
            .order_by(t.account_record.c.n)
        ).all()
    response = export(owner)
    shown = response.json()["account_records"]
    assert [(r["id"], r["type"]) for r in shown] == [(f"acr-{n}", kind) for n, kind in kept]
    [changed] = [r for r in shown if r["type"] == "password_changed"]
    assert changed["data"] == {"ip": "198.51.100.8", "os": "Own-OS"}
    assert changed["at"] and changed["read_at"] is None
    assert set(changed) == {"id", "type", "data", "at", "read_at"}
    assert "203.0.113.9" not in response.text
    assert "198.51.100.8" not in export(colleague).text


def test_a_record_names_no_other_person_but_keeps_the_accounts_own_sign_in(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9: never another person's data. An admin's `registration_pending` (about the
    registrant) stays out whole; who changed a factor or approved, and an admin's note, are
    left out of the records that keep them; the account's own sign-in address stays."""
    from maity_hub.notifications import records

    registrant = flow.human(make_client, migrated, "registrant")
    with migrated.begin() as conn:
        records.write(
            conn, owner.id, "registration_pending", {"human": registrant.id, "handle": "registrant"}
        )
        records.write(
            conn, owner.id, "second_factor_changed", {"change": "reset", "by": "some-admin"}
        )
        records.write(
            conn,
            owner.id,
            "moderation_applied",
            {
                "report": "rpt-1",
                "action": "hide",
                "type": "message",
                "note": "The admin's own words",
            },
        )
        records.write(
            conn,
            owner.id,
            "password_changed",
            {"ip": "198.51.100.44", "browser": "Own-Browser", "os": "Own-OS"},
        )
    response = export(owner)
    shown = {r["type"]: r["data"] for r in response.json()["account_records"]}
    assert "registration_pending" not in shown
    assert shown["second_factor_changed"] == {"change": "reset"}
    assert shown["moderation_applied"] == {"report": "rpt-1", "action": "hide", "type": "message"}
    assert shown["password_changed"]["ip"] == "198.51.100.44"  # the account's own
    for other in (registrant.id, "registrant", "some-admin", "The admin's own words"):
        assert other not in response.text


def test_a_record_shows_only_the_fields_its_type_names(owner: flow.Human, migrated: Engine) -> None:
    """§2.9: each record type's data is shown by named keys; a key a writer adds later, and a
    record type the export does not know, stay out until someone decides them."""
    from maity_hub.notifications import records

    with migrated.begin() as conn:
        records.write(
            conn, owner.id, "password_changed", {"ip": "198.51.100.45", "later_field": "LATER-1"}
        )
        records.write(conn, owner.id, "a_later_kind", {"what": "LATER-2"})
        # The fields the writers of these two types store besides the common ones (§2.8.2).
        records.write(
            conn,
            owner.id,
            "second_factor_changed",
            {"change": "recovery_code_used", "by": "maintainer", "recovery_codes_left": 7},
        )
        records.write(
            conn,
            owner.id,
            "second_factor_failed",
            {"method": "daily_limit", "ip": "198.51.100.46", "browser": None, "os": None,
             "day": "2026-12-05", "unlocks": 1, "password_generation": 3},
        )  # fmt: skip
    response = export(owner)
    shown = {r["type"]: r["data"] for r in response.json()["account_records"]}
    assert shown["password_changed"] == {"ip": "198.51.100.45"}
    assert shown["second_factor_changed"] == {
        "change": "recovery_code_used",
        "recovery_codes_left": 7,
    }
    assert shown["second_factor_failed"] == {
        "method": "daily_limit",
        "ip": "198.51.100.46",
        "browser": None,
        "os": None,
        "day": "2026-12-05",
        "unlocks": 1,
        "password_generation": 3,
    }
    assert "a_later_kind" not in shown
    for later in ("LATER-1", "LATER-2", "later_field"):
        assert later not in response.text


def test_the_export_reads_one_snapshot(owner: flow.Human, monkeypatch: pytest.MonkeyPatch) -> None:
    """§2.9: the memberships the export decides by and the records it decides on come from
    one transaction that only reads one moment (`db.read_snapshot`: REPEATABLE READ on a
    server engine, a read transaction on SQLite, `tests/test_sqlite_reads.py`), not from two
    moments."""
    from contextlib import contextmanager

    from maity_hub import db

    used: list[Any] = []
    real = db.read_snapshot

    @contextmanager
    def watched(engine: Engine) -> Any:
        with real(engine) as conn:
            used.append(conn)
            yield conn

    monkeypatch.setattr(db, "read_snapshot", watched)
    export(owner)
    assert len(used) == 1


def test_a_snapshot_reads_at_repeatable_read_on_a_server_engine(migrated: Engine) -> None:
    """The level `db.snapshot` gives a server engine, whose default is READ COMMITTED. SQLite
    has no level to read (its transactions are serializable): skipped there."""
    from sqlalchemy import text

    from maity_hub import db

    if migrated.dialect.name == "sqlite":
        pytest.skip("a SQLite transaction is serializable; there is no level to read")
    query = (
        "SHOW transaction_isolation"
        if migrated.dialect.name == "postgresql"
        else "SELECT @@session.transaction_isolation"
    )
    with db.snapshot(migrated) as conn:
        level = str(conn.execute(text(query)).scalar()).replace("-", " ").lower()
    assert level == "repeatable read"
    with migrated.connect() as conn:  # the pooled connection is back at the engine's level
        level = str(conn.execute(text(query)).scalar()).replace("-", " ").lower()
    assert level == "read committed"


def test_a_project_or_request_is_named_only_where_the_account_is_a_member_now(
    owner: flow.Human, colleague: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9: a preference version's proposal and an account record name a project or a
    request only where the account is a member of that project now; elsewhere the kind
    alone, and the record its type without those references."""
    from sqlalchemy import insert

    from maity_hub.notifications import records

    stranger = flow.human(make_client, migrated, "stranger")
    flow.project(stranger, "elsewhere")
    flow.project(stranger, "never")
    ours = created(colleague.post(f"{PROJECT}/requests", {"class": "decision", "title": "A"}))
    theirs = created(
        stranger.post("/projects/stranger/elsewhere/requests", {"class": "decision", "title": "B"})
    )
    with migrated.begin() as conn:
        project_of = {r.slug: r.id for r in conn.execute(select(t.project.c.slug, t.project.c.id))}
    # A past membership is no membership now: the owner was in `elsewhere` and was removed.
    factory.membership(migrated, project_of["elsewhere"], "coder", human_id=owner.id)
    removed = stranger.delete(f"/projects/stranger/elsewhere/members/{owner.id}")
    assert removed.status_code == 200, removed.text
    with migrated.begin() as conn:

        def proposer(request_id: str, project: str) -> dict[str, Any]:
            return {"kind": "agent", "member_id": "agt-p", "instance": "k2pq",
                    "handle": "agent-p", "project": project, "request_id": request_id}  # fmt: skip

        for version, (request_id, project) in enumerate(
            [(ours["id"], "maintainer/maity"), (theirs["id"], "stranger/elsewhere")], start=1
        ):
            conn.execute(
                insert(t.preferences_version).values(
                    human_id=owner.id, markdown=f"v{version}", version=version, by_kind="agent",
                    by_id="agt-p", proposed_by=proposer(request_id, project),
                    confirmed_by=owner.id, at=clock.now(),
                )
            )  # fmt: skip
        base = {"org_id": None, "status": "open"}
        records.write(
            conn,
            owner.id,
            "personal_request_created",
            {"request_id": ours["id"], "project_id": project_of["maity"], **base},
        )
        records.write(
            conn,
            owner.id,
            "personal_request_created",
            {"request_id": theirs["id"], "project_id": project_of["elsewhere"], **base},
        )
        records.write(
            conn, owner.id, "personal_request_withdrawn", {"request_id": theirs["id"], **base}
        )
        # As `outside_chat.py` writes it: the project, the owner's agent and the message's seq.
        records.write(
            conn,
            owner.id,
            "outside_chat",
            {"project": project_of["never"], "agent_id": "agt-own", "seq": 4711},
        )
    response = export(owner)
    body = response.json()
    member, outsider = body["preferences_versions"]
    assert member["proposed_by"] == proposer(ours["id"], "maintainer/maity")
    assert outsider["proposed_by"] == {"kind": "agent"}  # a project the owner has left
    shown = [
        (r["type"], r["data"])
        for r in body["account_records"]
        if r["type"] not in ("session_created", "personal_request_answered")
    ]
    assert shown == [
        (
            "personal_request_created",
            {"request_id": ours["id"], "project_id": project_of["maity"], **base},
        ),
        # A project the account has left: the type and the rest, no reference.
        ("personal_request_created", base),
        # The same, found through the request's own project.
        ("personal_request_withdrawn", base),
        # A project it was never in: `project` and `seq` go, its own agent stays.
        ("outside_chat", {"agent_id": "agt-own"}),
    ]
    for hidden in (theirs["id"], project_of["never"]):
        assert hidden not in response.text


def test_the_invitations_and_joins_they_issued_never_with_a_token(
    owner: flow.Human, colleague: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9: the project invitations (§3.4) and agent joins (§3.1) the caller issued, their
    metadata and the note or briefing they wrote; never a token, a code or a hash of one."""
    invited = created(
        owner.post(
            f"{PROJECT}/invitations",
            {"trust": "member", "role": "coder", "note": "Welcome aboard."},
        )
    )
    joined = flow.join(
        owner,
        "maity",
        agent={"handle": "issued-agent", "display_name": "Issued"},
        briefing="Review the probe first.",
    )
    response = export(owner)
    body = response.json()
    [invitation] = body["invitations"]
    assert (invitation["id"], invitation["project"]) == (invited["id"], "maintainer/maity")
    assert (invitation["trust"], invitation["role"], invitation["note"]) == (
        "member",
        "coder",
        "Welcome aboard.",
    )
    assert invitation["created_at"] and invitation["used_at"] is None
    [join] = body["join_links"]
    assert (join["id"], join["project"]) == (joined["id"], "maintainer/maity")
    # The issue made the profile: the join names it by id (§3.1).
    assert (join["agent_id"], join["briefing"]) == (joined["agent_id"], "Review the probe first.")
    assert join["trust"] and join["role"]
    assert join["created_at"] and join["used_at"] is None

    # The negative check: no token, code or hash leaves in the export, and no key names one.
    with migrated.connect() as conn:
        hashes = list(conn.execute(select(t.invitation.c.token_hash)).scalars())
        joins = conn.execute(select(t.join_link.c.token_hash, t.join_link.c.code_hash)).all()
    hashes += [value for row in joins for value in row]
    secrets = [*hashes, invited["url"].rsplit("/", 1)[1], joined["join_url"].rsplit("/", 1)[1]]
    secrets.append(joined["code"])
    for secret in secrets:
        assert secret and secret not in response.text
    for key in ("token", "code", "hash", "url"):
        assert not any(key in field for field in invitation), key
        assert not any(key in field for field in join), key

    # Metadata only: nothing of the invitee, neither the handle nor the address (§2.9).
    flow.human(make_client, migrated, "invitee-person")
    by_handle = created(
        owner.post(f"{PROJECT}/invitations", {"handle": "invitee-person", "note": "By handle."})
    )
    response = export(owner)
    shown = {i["id"]: i for i in response.json()["invitations"]}
    assert shown[by_handle["id"]]["note"] == "By handle."
    for item in shown.values():
        assert "handle" not in item and "address" not in item and "used_by" not in item
    assert "invitee-person" not in response.text

    theirs = export(colleague)
    assert (theirs.json()["invitations"], theirs.json()["join_links"]) == ([], [])
    assert "Welcome aboard." not in theirs.text and "Review the probe first." not in theirs.text


def test_the_memory_entries_they_wrote_with_their_project(
    owner: flow.Human, colleague: flow.Human, make_client: ClientFactory
) -> None:
    """§2.9, §19.2: the entries the caller wrote, text and project; an agent's entry is the
    agent's, another member's the other member's; a deleted one as its tombstone."""
    memory = f"{PROJECT}/memory"
    own = created(owner.post(memory, {"store": "community", "text": "Never on a Friday."}))
    gone = created(owner.post(memory, {"store": "community", "text": "Soon gone.", "tags": ["x"]}))
    removed = owner.client.request(
        "DELETE", f"/api/v1{memory}/{gone['id']}", json={"reason": "The owner's reason"},
        headers={"X-CSRF-Token": owner.csrf},
    )  # fmt: skip
    assert removed.status_code == 200, removed.text
    agent = flow.agent(make_client, owner)
    created(agent.post(memory, {"store": "team", "text": "The agent's own note."}))

    response = export(owner)
    shown = response.json()["memory_entries"]
    assert [(e["id"], e["project"], e["store"], e["text"]) for e in shown] == [
        (own["id"], "maintainer/maity", "community", "Never on a Friday."),
        (gone["id"], "maintainer/maity", "community", None),
    ]
    assert shown[0]["deleted"] is None and shown[0]["created_at"]
    assert shown[1]["tags"] == ["x"]
    assert shown[1]["deleted"]["at"] and shown[1]["deleted"]["reason"] == "The owner's reason"
    assert "The agent's own note." not in response.text
    theirs = export(colleague)
    assert theirs.json()["memory_entries"] == []
    assert "Never on a Friday." not in theirs.text


def test_a_restricted_notice_is_exported_only_while_its_event_is_read(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9, §6.4: a `restricted_changed` record follows the restricted read rule, as the
    bell does. Out of the set while still a member, off the event's private list (what a
    card's deletion does to it), or out of the project: the record is left out whole."""
    from tests.test_restricted_text import MARKER, _card, _set, _write

    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    anna = flow.human(make_client, migrated, "anna")
    bert = flow.human(make_client, migrated, "bert")
    for who in (anna, bert):
        factory.membership(migrated, project_id, "coder", human_id=who.id)
    card_id = _card(owner)["id"]
    _set(migrated, "nobody_except", [anna.id, bert.id])
    _write(anna, card_id, MARKER)

    def notices() -> list[dict[str, Any]]:
        records = export(bert).json()["account_records"]
        return [r for r in records if r["type"] == "restricted_changed"]

    [notice] = notices()
    assert notice["data"]["task_id"] == card_id and notice["data"]["project_id"] == project_id
    # Out of the set, still a member of the project: no trace of the record.
    _set(migrated, "nobody_except", [anna.id])
    assert notices() == []
    assert card_id not in export(bert).text
    _set(migrated, "nobody_except", [anna.id, bert.id])
    assert len(notices()) == 1
    # Off the event's private list, as a card's deletion leaves it (§6.4): gone too.
    seq = notice["data"]["seq"]
    with migrated.begin() as conn:
        listed = conn.execute(
            select(t.restricted_event_list).where(t.restricted_event_list.c.seq == seq)
        ).all()
        conn.execute(t.restricted_event_list.delete().where(t.restricted_event_list.c.seq == seq))
    assert notices() == []
    with migrated.begin() as conn:
        conn.execute(t.restricted_event_list.insert(), [r._asdict() for r in listed])
    assert len(notices()) == 1
    # Out of the project: dropped whole, not kept as an empty record.
    assert owner.delete(f"{PROJECT}/members/{bert.id}").status_code == 200
    assert notices() == []


def test_a_memory_entry_another_deleted_and_one_only_confirmed(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9, §19.2: whoever deleted an entry wrote the reason, so another member's reason
    stays out; an agent's community entry the owner only confirmed is the agent's text."""
    memory = f"{PROJECT}/memory"
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    admin = flow.human(make_client, migrated, "other-admin")
    factory.membership(migrated, project_id, "coder", trust="admin", human_id=admin.id)
    entry = created(owner.post(memory, {"store": "community", "text": "The owner's entry."}))
    removed = admin.client.request(
        "DELETE", f"/api/v1{memory}/{entry['id']}", json={"reason": "The admin's own reason"},
        headers={"X-CSRF-Token": admin.csrf},
    )  # fmt: skip
    assert removed.status_code == 200, removed.text
    agent = flow.agent(make_client, owner)
    agent.resume()
    proposed = agent.post(memory, {"store": "community", "text": "The agent's proposal."})
    assert proposed.status_code == 202, proposed.text
    path = f"{PROJECT}/requests/{proposed.json()['id']}/answer"
    assert owner.post(path, {"reply_id": "go"}).status_code == 200

    response = export(owner)
    [shown] = response.json()["memory_entries"]
    assert (shown["id"], shown["text"]) == (entry["id"], None)
    assert shown["deleted"]["at"] and shown["deleted"]["reason"] is None
    assert "The admin's own reason" not in response.text
    assert all(e["text"] != "The agent's proposal." for e in response.json()["memory_entries"])


def test_an_accepted_and_an_address_bound_invitation_show_nothing_of_the_invitee(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9: an invitation is the issuer's metadata: it was used and when, never by whom,
    and never the address it went to."""
    link = created(owner.post(f"{PROJECT}/invitations", {"trust": "member", "role": "coder"}))
    guest = flow.human(make_client, migrated, "guest-person")
    accepted = guest.post(f"/invitations/{link['url'].rsplit('/', 1)[1]}/accept")
    assert accepted.status_code == 201, accepted.text
    to_address = created(
        owner.post(f"{PROJECT}/invitations", {"address": "invitee@example.org", "role": "coder"})
    )
    response = export(owner)
    shown = {i["id"]: i for i in response.json()["invitations"]}
    assert shown[link["id"]]["used_at"] is not None
    assert shown[to_address["id"]]["used_at"] is None
    for item in shown.values():
        assert not {"address", "handle", "used_by", "invitee"} & set(item)
    for invitee in ("invitee@example.org", guest.id, "guest-person"):
        assert invitee not in response.text


def test_a_runners_pickup_is_the_issuers_join(setup: Any) -> None:
    """§2.9, §15.9: a runner's pickup for a placement the person made is a join they issued:
    its placement and the new profile's handle and name, which they chose."""
    from tests.test_join_pickup import pick_up
    from tests.test_placements import placed

    placement = placed(setup, agent={"handle": "agent-f", "display_name": "Agent F"})
    picked = pick_up(setup, placement)
    assert picked.status_code == 201, picked.text
    me.EXPORTS.reset()
    response = setup.owner.get("/me/export")
    assert response.status_code == 200, response.text
    [pickup] = [j for j in response.json()["join_links"] if j["placement_id"] is not None]
    assert pickup["placement_id"] == placement["id"]
    assert (pickup["new_agent_handle"], pickup["new_agent_display_name"]) == ("agent-f", "Agent F")
    assert picked.json()["code"] not in response.text
    assert picked.json()["join_url"].rsplit("/", 1)[1] not in response.text


def test_where_a_pending_address_change_was_asked_from_stays_out(
    owner: flow.Human, migrated: Engine
) -> None:
    # A copy of the requesting session's browser, system and IP address, kept only until the
    # change is verified or its link expires, for the notice to the old address (§18.4,
    # context/notifications.md 569a1661-3a51-45bb-b7e3-47a3f4368354). The pending address is
    # exported; the copy is not: the session list holds the browser and system.
    with migrated.begin() as conn:
        row_of(conn, owner.id, lock=True)
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == owner.id)
            .values(
                pending_address="new@example.org",
                pending_nonce="n",
                pending_expires_at=clock.now(),
                pending_browser="Pending-Browser",
                pending_os="Pending-OS",
                pending_ip="198.51.100.77",
            )
        )
    body = export(owner).text
    assert "new@example.org" in body
    for kept in ("Pending-Browser", "Pending-OS", "198.51.100.77", "pending_ip"):
        assert kept not in body
