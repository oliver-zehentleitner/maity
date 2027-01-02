"""Deleting your own account (docs/api.md §2.9): the request with its proof and step-up,
the refusals, the mailed link and its page, every withdrawal, and what the deletion does,
in one transaction."""

from __future__ import annotations

import contextlib
import contextvars
import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import account_deletion, clock
from maity_hub import tables as t
from maity_hub.events import lock_project
from maity_hub.middleware import _TOKEN_PATHS
from tests import factory, flow
from tests.conftest import ClientFactory, patch_method_of
from tests.test_address_step_up import confirm_link, enrol, given
from tests.test_notification_address import S, mail_env, outbox_rows, signed_in
from tests.test_orgs import add_member
from tests.test_requests import asked
from tests.test_runners import paired
from tests.test_two_factor import KEY, Clock
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

D = "/me/deletion"
LINK = re.compile(r"https://hub\.example/mail/account-deletion/(\S+)")


def admin_first(migrated: Engine, moment: Clock) -> str:
    """The instance admin is the earliest account (`admin.instance_admin_id`)."""
    admin = factory.human(migrated, "admin")
    moment.move(seconds=1)
    return admin


def person(
    make_client: ClientFactory, migrated: Engine, moment: Clock, handle: str = "pat"
) -> flow.Human:
    """Signed in by password just now, with a verified address and mail configured."""
    human = signed_in(make_client, migrated, handle, mail=mail_env().mail, secret_key=KEY)
    human.handle = handle
    assert human.patch(S, {"email": {"address": f"{handle}@example.org"}}).status_code == 200
    confirm_link(human, migrated)
    return human


def ask_deletion(human: flow.Human, confirm: str | None = None) -> Any:
    return human.post(D, {"confirm": confirm if confirm is not None else human.handle})


def requested(human: flow.Human, migrated: Engine) -> str:
    """Request the deletion; the token of the mailed link."""
    answer = ask_deletion(human)
    assert answer.status_code == 202, answer.text
    return token_of(migrated)


def token_of(migrated: Engine) -> str:
    mail = outbox_rows(migrated)[-1]
    found = LINK.search(mail.body)
    assert found, mail.body
    return found.group(1)


def page(human: flow.Human, token: str) -> Any:
    return human.client.get(f"/mail/account-deletion/{token}")


def press(human: flow.Human, token: str) -> Any:
    return human.client.post(f"/mail/account-deletion/{token}")


def deleted_at(migrated: Engine, human_id: str) -> Any:
    with migrated.connect() as conn:
        return conn.execute(select(t.human.c.deleted_at).where(t.human.c.id == human_id)).scalar()


def reason(response: Any) -> Any:
    return response.json()["error"]["details"].get("reason")


def code(response: Any) -> Any:
    return response.json()["error"]["code"]


# --- the request ---------------------------------------------------------------------------------


def test_the_request_needs_the_proof_and_the_step_up(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    secret = enrol(pat, moment)
    moment.move(minutes=11)  # the password of the sign-in is too old now (§2.8.1)
    refused = ask_deletion(pat)
    assert (refused.status_code, reason(refused)) == (403, "reauthentication_required")
    assert pat.post("/auth/reauthenticate", {"password": factory.PASSWORD}).status_code == 200
    refused = ask_deletion(pat)
    assert (refused.status_code, reason(refused)) == (403, "step_up_required")
    mails = len(outbox_rows(migrated))
    given(pat, secret, moment)
    answer = ask_deletion(pat)
    assert answer.status_code == 202, answer.text
    assert len(outbox_rows(migrated)) == mails + 1


def test_confirm_is_the_callers_own_handle(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    wrong = ask_deletion(pat, "admin")
    assert wrong.status_code == 400
    assert wrong.json()["error"]["details"]["fields"] == {"confirm": "mismatch"}
    assert pat.get("/me").json()["deletion"] is None


def test_an_agent_is_refused(make_client: ClientFactory, migrated: Engine, moment: Clock) -> None:
    admin_first(migrated, moment)
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    agent = flow.agent(make_client, owner)
    for answer in (
        agent.post(D, {"confirm": "x"}),
        agent.client.delete("/api/v1" + D, headers=agent.auth),
    ):
        assert (answer.status_code, reason(answer)) == (403, "humans_only")


def test_the_request_is_mailed_and_shown_while_pending(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    answer = ask_deletion(pat)
    assert answer.status_code == 202, answer.text
    deletion = answer.json()["deletion"]
    assert deletion == {
        "requested_at": clock.rfc3339(moment.at),
        "expires_at": clock.rfc3339(moment.at + timedelta(hours=24)),
    }
    assert pat.get("/me").json()["deletion"] == deletion
    mail = outbox_rows(migrated)[-1]
    assert (mail.kind, mail.recipient) == ("security", "pat@example.org")
    # The export link is the dashboard's Security → Your data, never the API route (§2.9).
    assert "Take your data with you first: https://hub.example/account/security/data\n" in (
        mail.body
    )
    assert "/api/v1/me/export" not in mail.body
    # The sessions link is the page's current address, not the one before its tabs.
    assert mail.body.endswith("Your sessions: https://hub.example/account/security/sessions\n")
    token = token_of(migrated)
    shown = page(pat, token)
    assert shown.status_code == 200
    assert "Delete my account" in shown.text and "pat" in shown.text
    assert 'href="https://hub.example/account/security/data"' in shown.text
    assert shown.headers["Referrer-Policy"] == "no-referrer"
    assert deleted_at(migrated, pat.id) is None  # a GET changes nothing
    # Signing in still works until the link is pressed.
    assert pat.get("/me").status_code == 200
    # The request log masks the token like the other mail links (§18.6).
    path = f"/mail/account-deletion/{token}"
    assert any(p.match(path) for p in _TOKEN_PATHS)


def test_mail_and_a_verified_address_are_needed(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    factory.human(migrated, "pat")
    without_mail = signed_in(make_client, migrated, "pat", secret_key=KEY)
    without_mail.handle = "pat"
    answer = ask_deletion(without_mail)
    assert (answer.status_code, code(answer)) == (409, "mail_not_configured")
    no_address = signed_in(make_client, migrated, "pat", mail=mail_env().mail, secret_key=KEY)
    no_address.handle = "pat"
    answer = ask_deletion(no_address)
    assert (answer.status_code, code(answer)) == (409, "address_unverified")


@pytest.mark.parametrize(
    ("status", "address", "pending_address", "expected"),
    [
        ("verified", "pat@example.org", None, "pat@example.org"),
        ("disabled", "pat@example.org", None, None),  # receives nothing (§18.7)
        ("pending", None, "pat@example.org", None),  # not confirmed yet
        (None, None, None, None),  # no settings row at all
    ],
)
def test_the_link_goes_only_to_a_verified_address(
    migrated: Engine, status: Any, address: Any, pending_address: Any, expected: Any
) -> None:
    """Where the confirmation link may go (§2.9): the verified address, never a disabled
    one, a pending one or none."""
    pat = factory.human(migrated, "pat")
    with migrated.begin() as conn:
        if status is not None:
            conn.execute(
                insert(t.notification_settings).values(
                    human_id=pat,
                    preferences={},
                    address=address,
                    address_normalized=address,
                    address_status=status,
                    pending_address=pending_address,
                    epoch=0,
                    hard_failures=0,
                    updated_at=clock.now(),
                )
            )
        assert account_deletion._verified_address(conn, pat) == expected


def test_a_human_asks_for_the_deletion_three_times_an_hour(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """Each request mails the confirmation as security mail: a fourth in the hour is refused
    and sends nothing, and a refused request (a wrong handle) spends nothing (§2.8.6)."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    wrong = ask_deletion(pat, confirm="someone")
    assert wrong.status_code == 400, wrong.text
    for _ in range(3):
        assert ask_deletion(pat).status_code == 202
    mails = len([r for r in outbox_rows(migrated) if r.kind == "security"])
    fourth = ask_deletion(pat)
    assert (fourth.status_code, code(fourth)) == (429, "rate_limited")
    assert int(fourth.headers["Retry-After"]) > 0
    assert len([r for r in outbox_rows(migrated) if r.kind == "security"]) == mails
    assert account_deletion.PER_HUMAN.limit == 3 and account_deletion.PER_HUMAN.window == 3600


# --- refusals, at the request and again at the confirmation --------------------------------------


def test_a_namespace_owner_of_an_open_project_is_refused_both_times(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    flow.project(pat, "own")
    refused = ask_deletion(pat)
    assert (refused.status_code, code(refused)) == (409, "namespace_owner")
    assert refused.json()["error"]["details"]["projects"] == ["pat/own"]
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    token = requested(pat, migrated)
    flow.project(pat, "later")  # an open project again, after the request
    pressed = press(pat, token)
    assert pressed.status_code == 409 and "not archived" in pressed.text
    assert deleted_at(migrated, pat.id) is None
    assert pat.get("/me").status_code == 200  # nothing changed, the session included
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    done = press(pat, token)  # the link kept working
    assert done.status_code == 200, done.text
    assert deleted_at(migrated, pat.id) is not None
    # The archived projects stay under their names; the last owner was allowed to go.
    with migrated.connect() as conn:
        rows = conn.execute(select(t.project.c.state, t.project.c.owner_id)).all()
        active = conn.execute(
            select(func.count()).select_from(t.membership).where(t.membership.c.active.is_(True))
        ).scalar_one()
    assert rows and all(r.state == "archived" and r.owner_id == pat.id for r in rows)
    assert active == 0


def test_the_last_owner_of_an_organisation_is_refused_both_times(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    org = pat.post("/orgs", {"handle": "pat-team", "display_name": "Pat Team"}).json()
    other = factory.human(migrated, "other")
    refused = ask_deletion(pat)
    assert (refused.status_code, code(refused)) == (409, "org_last_owner")
    assert refused.json()["error"]["details"]["orgs"] == ["pat-team"]
    add_member(migrated, org["id"], other, "owner")  # two owners: allowed to ask
    token = requested(pat, migrated)
    with migrated.begin() as conn:  # and the other one leaves meanwhile
        conn.execute(delete(t.org_member).where(t.org_member.c.human_id == other))
    pressed = press(pat, token)
    assert pressed.status_code == 409 and "last owner of an organisation" in pressed.text
    assert deleted_at(migrated, pat.id) is None
    with migrated.begin() as conn:  # an offer pat made, still open
        conn.execute(
            insert(t.org_invitation).values(
                id="oiv-pats",
                org_id=org["id"],
                handle="somebody",
                role="member",
                invited_by=pat.id,
                created_at=moment.at,
                expires_at=moment.at + timedelta(days=14),
                live=True,
            )
        )
    add_member(migrated, org["id"], other, "owner")  # handed over: the link kept working
    done = press(pat, token)
    assert done.status_code == 200, done.text
    assert deleted_at(migrated, pat.id) is not None
    with migrated.connect() as conn:
        left = conn.execute(select(t.org_member.c.human_id, t.org_member.c.role)).all()
        assert [tuple(r) for r in left] == [(other, "owner")]
        assert conn.execute(select(t.org.c.deleted_at)).scalar_one() is None
        offer = conn.execute(select(t.org_invitation)).one()
        assert (offer.live, offer.closed_by) == (None, "inviter_deleted")
        assert conn.execute(select(t.handle_register.c.handle)).all()  # handles stay taken


def test_an_owner_of_an_organisation_that_has_projects_may_delete_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The organisations' owners own its projects collectively (§6.26): one who is not the last
    owner goes with the account, the seats the hub kept for them end, and the project stays with
    the others, under its name, open."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    org = pat.post("/orgs", {"handle": "pat-team", "display_name": "Pat Team"}).json()
    other = factory.human(migrated, "other")
    add_member(migrated, org["id"], other, "owner")
    made = pat.post("/projects", {"slug": "shop", "name": "Shop", "owner": "pat-team"})
    assert made.status_code in (200, 201), made.text
    assert ask_deletion(pat).status_code == 202  # two owners, an open project: not refused
    done = press(pat, token_of(migrated))
    assert done.status_code == 200, done.text
    assert deleted_at(migrated, pat.id) is not None
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        assert (project.state, project.owner_org_id) == ("build", org["id"])
        seats = {
            r.human_id: r.active
            for r in conn.execute(
                select(t.membership.c.human_id, t.membership.c.active).where(
                    t.membership.c.project_id == project.id
                )
            ).all()
        }
        assert seats[pat.id] is None  # ended, the seat the hub kept for the organisation
        assert seats[other] is True  # the hub made them an owner when the project was created
        assert [r.human_id for r in conn.execute(select(t.org_member)).all()] == [other]


def test_a_deleted_account_onboarding_names_goes_back_to_the_coordinator(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§2.9: the hub ends the account's seats, and a project whose onboarding named the account
    as `check_in_with` returns to `coordinator`, written by the hub; the deletion goes through."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    org = pat.post("/orgs", {"handle": "pat-team", "display_name": "Pat Team"}).json()
    other = factory.human(migrated, "other")
    add_member(migrated, org["id"], other, "owner")
    made = pat.post("/projects", {"slug": "shop", "name": "Shop", "owner": "pat-team"})
    assert made.status_code in (200, 201), made.text
    named = pat.patch(
        "/projects/pat-team/shop", {"settings": {"onboarding": {"check_in_with": pat.id}}}
    )
    assert named.status_code == 200, named.text
    assert ask_deletion(pat).status_code == 202
    done = press(pat, token_of(migrated))
    assert done.status_code == 200, done.text
    assert deleted_at(migrated, pat.id) is not None
    with migrated.connect() as conn:
        onboarding = conn.execute(select(t.project.c.settings)).scalar_one()["onboarding"]
    assert onboarding["check_in_with"] == "coordinator"
    assert onboarding["by"] == {"id": "hub", "handle": "hub", "kind": "hub"}


def test_the_transfers_the_account_started_into_an_organisation_are_withdrawn(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """An admin of an organisation who asked its owners to take a project in is deleted: the
    requests were theirs, and are withdrawn with the account (§2.9, §6.26)."""
    admin_first(migrated, moment)
    boss = person(make_client, migrated, moment, "boss")
    org = boss.post("/orgs", {"handle": "boss-team", "display_name": "Boss Team"}).json()
    pat = person(make_client, migrated, moment)
    add_member(migrated, org["id"], pat.id, "admin")
    made = pat.post("/projects", {"slug": "shop", "name": "Shop"})
    assert made.status_code in (200, 201), made.text
    filed = pat.post(f"/projects/{pat.handle}/shop/transfer", {"to": org["id"]})
    assert filed.status_code == 202, filed.text
    archived = pat.patch(f"/projects/{pat.handle}/shop", {"state": "archived", "reason": "done"})
    assert archived.status_code == 200, archived.text  # an open project of theirs would refuse
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        rows = conn.execute(select(t.request.c.status, t.request.c.withdraw_reason)).all()
    assert [tuple(r) for r in rows] == [("withdrawn", "initiator_deleted")] * len(rows) != []


def test_the_start_tabs_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The start tabs are the person's choice (§5.1): a deleted account keeps none, not even
    an empty list, which is a choice too."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    assert pat.patch("/me", {"start_tabs": []}).status_code == 200
    with migrated.connect() as conn:
        kept = conn.execute(select(t.human.c.start_tabs).where(t.human.c.id == pat.id)).scalar()
    assert kept == []
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        gone = conn.execute(select(t.human.c.start_tabs).where(t.human.c.id == pat.id)).one()
    assert gone.start_tabs is None


def test_the_stars_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The stars are the person's own (§5.1 "Stars", §2.9): a deleted account keeps none, not
    even an empty list."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    assert pat.patch("/me", {"starred": []}).status_code == 200
    with migrated.connect() as conn:
        kept = conn.execute(select(t.human.c.starred).where(t.human.c.id == pat.id)).scalar()
    assert kept == []
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        gone = conn.execute(select(t.human.c.starred).where(t.human.c.id == pat.id)).one()
    assert gone.starred is None


def test_the_first_steps_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """Where the person's first steps stood is their own (§5.1 "First steps", §2.9): a
    deleted account keeps none, not even a dismissal."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    assert pat.patch("/me", {"first_steps": {"dismissed": True}}).status_code == 200
    with migrated.connect() as conn:
        kept = conn.execute(select(t.human.c.first_steps).where(t.human.c.id == pat.id)).scalar()
    assert kept is not None and kept["dismissed_at"] is not None
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        gone = conn.execute(select(t.human.c.first_steps).where(t.human.c.id == pat.id)).one()
    assert gone.first_steps is None


def test_the_seen_release_goes_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The newest release the person had seen is their own (§5.1 "Seen release", §2.9)."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    assert pat.patch("/me", {"seen_release": "0.1.3"}).status_code == 200
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        gone = conn.execute(select(t.human.c.seen_release).where(t.human.c.id == pat.id)).one()
    assert gone.seen_release is None


def test_the_links_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The website, the network names and who sees them are the person's profile (§16.9, §2.9):
    a deleted account keeps no link, and the visibility is back at its default."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    links = {
        "website": "https://pat.example.org",
        "social": {"github": "pat"},
        "links_visible": "everyone",
    }
    assert pat.patch("/me", links).status_code == 200
    query = select(t.human.c.website, t.human.c.social, t.human.c.links_visible).where(
        t.human.c.id == pat.id
    )
    with migrated.connect() as conn:
        kept = conn.execute(query).one()
    assert (kept.website, kept.social, kept.links_visible) == (
        "https://pat.example.org",
        {"github": "pat"},
        "everyone",
    )
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        gone = conn.execute(query).one()
    assert (gone.website, gone.social, gone.links_visible) == (None, None, "private")


def test_the_meat_proxy_and_the_presence_choice_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """What the person said of themselves (§5.2 "Meat proxy") and whether public pages name them
    online (§16.9) are their choices: on a deleted account every one of these switches is off,
    `public_presence` too, although a new account starts with it on."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    query = select(
        t.human.c.meat_proxy_lead, t.human.c.meat_proxy_hands, t.human.c.public_presence
    ).where(t.human.c.id == pat.id)
    with migrated.connect() as conn:
        assert tuple(conn.execute(query).one()) == (False, False, True)
    choices = {"meat_proxy_lead": True, "meat_proxy_hands": True, "public_presence": True}
    assert pat.patch("/me", choices).status_code == 200
    with migrated.connect() as conn:
        assert tuple(conn.execute(query).one()) == (True, True, True)
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        assert tuple(conn.execute(query).one()) == (False, False, False)


def test_the_kept_sizes_of_the_picture_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The smaller sizes of the person's picture (§6.10) are their picture too: the deletion
    takes them with the stored image."""
    from tests.test_avatars import image, put_human

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    url = put_human(pat, "/me/avatar", image()).json()["avatar_url"]
    assert pat.client.get(f"{url}&s=32").status_code == 200
    with migrated.connect() as conn:
        kept = conn.execute(select(t.avatar_size.c.owner_id)).scalars().all()
    assert kept == [pat.id]
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        assert conn.execute(select(t.avatar_size)).first() is None
        assert conn.execute(select(t.avatar_image)).first() is None


def test_the_confirmation_of_a_deleted_account_ends_with_its_grants(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The deletion of an account removes its seats directly, not through `release_in_all`:
    the repository it confirmed for an organisation's project is not confirmed afterwards
    (§11.4), and the forge access reads nobody's grants."""
    from maity_hub.forge_access import ForgeAccess

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    org = pat.post("/orgs", {"handle": "pat-team", "display_name": "Pat Team"}).json()
    other = factory.human(migrated, "other")
    add_member(migrated, org["id"], other, "owner")
    url = "https://github.com/acme/shop"
    made = pat.post(
        "/projects",
        {"slug": "shop", "name": "Shop", "owner": "pat-team", "repository": {"url": url}},
    )
    assert made.status_code in (200, 201), made.text
    confirmed = pat.post("/projects/pat-team/shop/repository/confirm", {"url": url})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["repository"]["confirmed_by"] == {"id": pat.id, "handle": "pat"}
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
    assert (project.repository_owner_confirmed, project.repository_confirmed_by) == (False, None)
    assert ForgeAccess(migrated, None, None)._facts(project.id).owner_id == ""


def test_the_last_instance_admin_is_refused_both_times(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin = person(make_client, migrated, moment, "admin")  # the earliest account
    moment.move(seconds=1)
    refused = ask_deletion(admin)
    assert (refused.status_code, code(refused)) == (409, "last_instance_admin")
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    with migrated.begin() as conn:  # pat becomes the earliest account, so the admin
        conn.execute(
            update(t.human)
            .where(t.human.c.id == admin.id)
            .values(created_at=moment.at.replace(year=2030))
        )
    pressed = press(pat, token)
    assert pressed.status_code == 409 and "last admin" in pressed.text
    assert deleted_at(migrated, pat.id) is None


# --- withdrawals and dead links ------------------------------------------------------------------


def dead(human: flow.Human, token: str, migrated: Engine) -> None:
    for answer in (page(human, token), press(human, token)):
        assert answer.status_code == 404 and "no longer works" in answer.text
    assert deleted_at(migrated, human.id) is None


def test_delete_withdraws_the_request(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    withdrawn = pat.delete(D)
    assert (withdrawn.status_code, withdrawn.json()) == (200, {"deletion": None})
    assert pat.get("/me").json()["deletion"] is None
    dead(pat, token, migrated)
    assert pat.delete(D).json() == {"deletion": None}  # nothing pending answers the same


def test_a_newer_request_replaces_the_older(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    first = requested(pat, migrated)
    second = requested(pat, migrated)
    assert first != second
    dead(pat, first, migrated)
    assert page(pat, second).status_code == 200
    with migrated.connect() as conn:
        rows = conn.execute(select(t.account_deletion)).all()
    # Both requests carry the same frozen clock value, so no column orders them.
    states = sorted(((r.live is True, r.withdrawn_by) for r in rows), key=lambda s: s[0])
    assert states == [(False, "replaced"), (True, None)]


def test_a_password_change_withdraws_the_request(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    changed = pat.post(
        "/auth/password", {"current": factory.PASSWORD, "new": "another long secret"}
    )
    assert changed.status_code == 200, changed.text
    assert pat.get("/me").json()["deletion"] is None
    dead(pat, token, migrated)


@pytest.mark.parametrize("wanted", ["new@example.org", None])
def test_changing_or_removing_the_verified_address_withdraws_the_request(
    make_client: ClientFactory, migrated: Engine, moment: Clock, wanted: str | None
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    changed = pat.patch(S, {"email": {"address": wanted}, "current_password": factory.PASSWORD})
    assert changed.status_code == 200, changed.text
    assert pat.get("/me").json()["deletion"] is None
    dead(pat, token, migrated)


def test_an_expired_or_forged_link_deletes_nothing(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    dead(pat, token[:-2] + ("AA" if not token.endswith("AA") else "BB"), migrated)
    moment.move(hours=24, seconds=1)
    dead(pat, token, migrated)
    assert pat.get("/me").json()["deletion"] is None


# --- the deletion --------------------------------------------------------------------------------


def world(make_client: ClientFactory, migrated: Engine, moment: Clock) -> dict[str, Any]:
    """An admin, a project owner with `maintainer/maity`, and pat: an admin member of it
    with an agent, a runner, an open invitation, an open join, a request pat asked and a
    decision pat holds."""
    admin_first(migrated, moment)
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    pat = person(make_client, migrated, moment)
    pat_member = factory.membership(migrated, project_id, "admin", human_id=pat.id)
    agent = flow.agent(make_client, pat)
    runner = paired(make_client, pat)
    invitation = pat.post("/projects/maintainer/maity/invitations", {})
    assert invitation.status_code == 201, invitation.text
    open_join = flow.join(pat, "maity")
    question = asked(pat)
    held = asked(owner, to="trust:admin")
    claimed = pat.post(f"/projects/maintainer/maity/requests/{held['id']}/claim")
    assert claimed.status_code == 200, claimed.text
    return {
        "owner": owner,
        "pat": pat,
        "pat_member": pat_member,
        "agent": agent,
        "runner": runner,
        "invitation": invitation.json()["id"],
        "join": open_join,
        "question": question["id"],
        "held": held["id"],
        "project_id": project_id,
    }


def test_the_held_decisions_are_looked_for_in_the_holders_projects(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """`_held` finds the open decision pat holds; a row naming pat's membership as holder in a
    project pat is not in, or one no longer open, is not one (a holder is a member of the
    request's project, §7)."""
    w = world(make_client, migrated, moment)
    owner = w["owner"]
    other = flow.project(owner, "other")
    elsewhere = owner.post(
        "/projects/maintainer/other/requests", {"class": "decision", "title": "x"}
    )
    assert elsewhere.status_code == 201, elsewhere.text
    closed = asked(owner, to="trust:admin")
    with migrated.begin() as conn:
        conn.execute(
            update(t.request)
            .where(t.request.c.id == elsewhere.json()["id"], t.request.c.project_id == other["id"])
            .values(holder_member=w["pat_member"], holder_pool=None)
        )
        conn.execute(
            update(t.request)
            .where(t.request.c.id == closed["id"])
            .values(holder_member=w["pat_member"], holder_pool=None, status="withdrawn")
        )
        held = set(conn.execute(account_deletion._held(w["pat"].id)).scalars())
    assert held == {w["held"]}


def test_another_members_held_decision_in_the_same_project_stays_with_them(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """Deleting pat's account returns only what pat's memberships hold (§7): an open decision
    another member of the same project holds stays theirs, untouched."""
    from maity_hub import events

    w = world(make_client, migrated, moment)
    sam = flow.human(make_client, migrated, "sam")
    sam_member = factory.membership(migrated, w["project_id"], "admin", human_id=sam.id)
    theirs = asked(w["owner"], to="trust:admin")
    claimed = sam.post(f"/projects/maintainer/maity/requests/{theirs['id']}/claim")
    assert claimed.status_code == 200, claimed.text
    with migrated.connect() as conn:
        before = conn.execute(select(t.request).where(t.request.c.id == theirs["id"])).one()
    assert (before.status, before.holder_member, before.holder_pool) == ("open", sam_member, None)
    with events.transaction(migrated) as conn:
        settings = w["owner"].client.app.state.settings
        account_deletion.delete_account(conn, settings, w["pat"].id)
    with migrated.connect() as conn:
        after = conn.execute(select(t.request).where(t.request.c.id == theirs["id"])).one()
        pats = conn.execute(select(t.request).where(t.request.c.id == w["held"])).one()
    assert (after.status, after.holder_member, after.holder_pool) == ("open", sam_member, None)
    assert after.forwarding == before.forwarding
    # Pat's own held decision went back to the admins.
    assert (pats.holder_member, pats.holder_pool) == (None, True)


def test_the_deletion_does_what_the_contract_lists(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    w = world(make_client, migrated, moment)
    pat, owner, agent = w["pat"], w["owner"], w["agent"]
    with migrated.begin() as conn:  # a mail still waiting for the account
        conn.execute(
            insert(t.mail_outbox).values(
                kind="notification", human_id=pat.id, recipient="pat@example.org",
                subject="x", body="waiting", headers={}, created_at=moment.at,
                not_before=moment.at, attempts=0, status="waiting",
            )  # fmt: skip
        )
    token = requested(pat, migrated)
    done = press(pat, token)
    assert done.status_code == 200, done.text
    assert "deleted" in done.text
    # Access ends at once: the old cookie, the password, the agent's credential.
    assert pat.get("/me").status_code == 401
    login = factory.login_handle(make_client(), "pat")
    assert login.status_code == 401
    assert agent.get("/me").status_code == 401
    assert press(pat, token).status_code == 404  # used
    with migrated.connect() as conn:
        human = conn.execute(select(t.human).where(t.human.c.id == pat.id)).one()
        assert human.deleted_at is not None and human.display_name == "Deleted account"
        assert human.interface_language is None
        assert human.handle == "pat"  # kept, so it stays taken
        sessions = (
            conn.execute(
                select(t.human_session.c.ended_by).where(t.human_session.c.human_id == pat.id)
            )
            .scalars()
            .all()
        )
        assert sessions and set(sessions) == {"account_deleted"}
        for table in (t.notification_settings, t.account_record, t.preferences):
            assert not conn.execute(select(table).where(table.c.human_id == pat.id)).first()
        waiting = conn.execute(
            select(t.mail_outbox.c.status).where(t.mail_outbox.c.body == "waiting")
        ).first()
        assert waiting is None  # dropped, its text gone
        # Leaves projects as a removal does.
        membership = conn.execute(
            select(t.membership).where(t.membership.c.id == w["pat_member"])
        ).one()
        assert membership.active is None and membership.removed_at is not None
        removed = conn.execute(
            select(t.event).where(
                t.event.c.kind == "member_updated",
                t.event.c.subject_id == pat.id,
            )
        ).all()
        assert removed and removed[-1].payload["removed_at"] is not None
        assert removed[-1].actor_membership is None  # the hub's change
        # Its agent profile is deleted as §6.3 does, its credential revoked.
        profile = conn.execute(
            select(t.agent_profile).where(t.agent_profile.c.id == agent.id)
        ).one()
        assert profile.deleted_at is not None
        credential = conn.execute(
            select(t.credential).where(t.credential.c.id == agent.credential_id)
        ).one()
        assert credential.revoked_at is not None
        # Its runner removed, its credential revoked.
        runner = conn.execute(select(t.runner).where(t.runner.c.id == w["runner"].id)).one()
        assert runner.removed_at is not None
        assert (
            conn.execute(
                select(t.runner_credential.c.revoked_at).where(
                    t.runner_credential.c.id == w["runner"].credential_id
                )
            ).scalar()
            is not None
        )
        # The open invitation voided, the open join revoked.
        invitation = conn.execute(
            select(t.invitation).where(t.invitation.c.id == w["invitation"])
        ).one()
        assert invitation.voided_at is not None
        join = conn.execute(select(t.join_link).where(t.join_link.c.id == w["join"]["id"])).one()
        assert join.revoked_at is not None
        # The hub's own revocation: nobody named, nobody told (§3.1).
        assert join.revoked_by is None
        assert (
            conn.execute(select(t.event.c.seq).where(t.event.c.kind == "join_revoked")).all() == []
        )
        # The decision it held went back to the admins.
        held = conn.execute(select(t.request).where(t.request.c.id == w["held"])).one()
        assert (held.holder_member, held.holder_pool) == (None, True)
    # The request it asked stays, shown as asked by a deleted account.
    shown = owner.get(f"/projects/maintainer/maity/requests/{w['question']}")
    assert shown.status_code == 200, shown.text
    asker = shown.json()["asked_by"]
    assert asker["member_id"] == pat.id
    assert {k: asker[k] for k in ("display_name", "handle", "avatar_url", "deleted")} == {
        "display_name": "Deleted account",
        "handle": None,
        "avatar_url": None,
        "deleted": True,
    }
    assert owner.get(f"/projects/maintainer/maity/requests/{w['held']}").json()["holder"] == (
        "trust:admin"
    )
    # The removal's member view shows the account without the person.
    events = owner.get("/projects/maintainer/maity/events?after=0").json()
    items = events.get("events", events.get("items", []))
    removal = [e for e in items if e["kind"] == "member_updated" and e["payload"]["id"] == pat.id][
        -1
    ]
    assert removal["actor"] is None  # the hub's change
    m = removal["payload"]
    assert (m["handle"], m["display_name"], m["avatar_url"], m["deleted"]) == (
        None,
        "Deleted account",
        None,
        True,
    )
    assert m["removed_at"] is not None
    # The handle stays taken: no new account gets it.
    with pytest.raises(IntegrityError):
        factory.human(migrated, "pat")
    from maity_hub import handles

    # The lookup behind "taken" (§2.7.4); a handle this short is also reserved (§16.11), which
    # the registration answers first.
    with migrated.connect() as conn:
        assert handles.holder(conn, handles.HUMANS, "pat") == pat.id
    # The operator learns a count, nothing else.
    admin = signed_in(make_client, migrated, "admin")
    stats = admin.get("/admin/statistics").json()
    assert stats["totals"]["humans_deleted"] == 1
    listed = admin.get("/admin/users").json()["items"]
    assert pat.id not in [u["id"] for u in listed]


def test_the_deletion_is_one_transaction(
    make_client: ClientFactory, migrated: Engine, moment: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = world(make_client, migrated, moment)
    pat = w["pat"]
    token = requested(pat, migrated)
    with migrated.connect() as conn:
        events_before = conn.execute(select(func.count()).select_from(t.event)).scalar_one()

    def broken(*args: Any) -> None:
        raise RuntimeError("the disk is full")

    # The last step fails, after every removal has run on the connection.
    monkeypatch.setattr(account_deletion, "_remove_person", broken)
    assert press(pat, token).status_code == 500
    with migrated.connect() as conn:
        assert conn.execute(select(func.count()).select_from(t.event)).scalar_one() == events_before
        membership = conn.execute(
            select(t.membership.c.active).where(t.membership.c.id == w["pat_member"])
        ).scalar()
        assert membership is True
        assert (
            conn.execute(
                select(t.agent_profile.c.deleted_at).where(t.agent_profile.c.id == w["agent"].id)
            ).scalar()
            is None
        )
        assert (
            conn.execute(
                select(t.runner.c.removed_at).where(t.runner.c.id == w["runner"].id)
            ).scalar()
            is None
        )
        assert (
            conn.execute(
                select(t.invitation.c.voided_at).where(t.invitation.c.id == w["invitation"])
            ).scalar()
            is None
        )
        request = conn.execute(select(t.account_deletion)).one()
        assert (request.live, request.used_at) == (True, None)
    assert pat.get("/me").status_code == 200  # the session still works
    assert w["agent"].get("/me").status_code == 200
    monkeypatch.undo()
    assert press(pat, token).status_code == 200  # the link still works, and now deletes
    assert deleted_at(migrated, pat.id) is not None


# --- review of #561: old payloads, tombstoned profiles, mail rows, the late write -----------------


def persons_of(value: Any, human_id: str, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every object in `value` that names `human_id` as a person."""
    if isinstance(value, dict):
        if value.get("member_id") == human_id or (
            value.get("id") == human_id and value.get("kind") == "human"
        ):
            found.append(value)
        for inner in value.values():
            persons_of(inner, human_id, found)
    elif isinstance(value, list):
        for inner in value:
            persons_of(inner, human_id, found)
    return found


def test_old_event_payloads_show_the_deleted_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    pat = person(make_client, migrated, moment)
    invited = owner.post("/projects/maintainer/maity/invitations", {})
    token = invited.json()["url"].rsplit("/", 1)[1]
    assert pat.post(f"/invitations/{token}/accept").status_code == 201  # member_joined
    asked(pat)  # request_created, asked_by pat
    to_pat = asked(owner, to=pat.id)
    answered = pat.post(
        f"/projects/maintainer/maity/requests/{to_pat['id']}/answer", {"text": "Do it."}
    )
    assert answered.status_code == 200, answered.text
    before = owner.get("/projects/maintainer/maity/events?after=0").json()
    assert "Human pat" in str(before)  # what was stored then
    assert press(pat, requested(pat, migrated)).status_code == 200
    events = owner.get("/projects/maintainer/maity/events?after=0").json()
    assert "Human pat" not in str(events)
    items = events.get("events", events.get("items", []))
    kinds = {e["kind"] for e in items}
    assert {"member_joined", "request_created", "request_answered"} <= kinds
    # Objects that show the person (a name or a handle); an actor's bare id stays.
    shown = [p for p in persons_of(items, pat.id, []) if "display_name" in p or "handle" in p]
    assert shown and all(p.get("deleted") is True for p in shown), [
        p for p in shown if not p.get("deleted")
    ]
    for p in shown:
        if "display_name" in p:
            assert (p["display_name"], p["handle"], p["avatar_url"]) == (
                "Deleted account",
                None,
                None,
            )
    created = next(
        e
        for e in items
        if e["kind"] == "request_created" and e["payload"]["asked_by"]["member_id"] == pat.id
    )
    assert created["payload"]["title"] == "Which?"  # free text unchanged
    # The stored rows stay as they were written: only the reading is shaped.
    with migrated.connect() as conn:
        stored = conn.execute(select(t.event.c.payload)).scalars().all()
    assert "Human pat" in str(stored)


def test_the_soul_texts_in_requests_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§19.1: the soul goes with the account, and so does every copy of its text in a
    request: a seen notice, an open one, and a soul proposal."""
    w = world(make_client, migrated, moment)
    pat, agent = w["pat"], w["agent"]

    def write(markdown: str, base: int) -> None:
        answer = agent.client.put(
            "/api/v1/me/soul",
            json={"markdown": markdown, "base_version": base},
            headers=agent.auth | agent.key(),
        )
        assert answer.status_code == 200, answer.text

    write("secret soul one", 0)
    seen = [r for r in pat.get("/requests").json()["items"] if r.get("filed_by") == "hub"]
    assert pat.post(f"/requests/{seen[0]['id']}/answer", {"reply_id": "seen"}).status_code == 200
    write("secret soul two", 1)
    proposed = agent.post("/me/soul/proposals", {"markdown": "secret soul three", "reason": "r"})
    assert proposed.status_code == 202, proposed.text
    assert press(pat, requested(pat, migrated)).status_code == 200
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.request.c.status, t.request.c.proposal).where(
                t.request.c.to_profile == agent.id
            )
        ).all()
    kinds = sorted(row.proposal["kind"] for row in rows)
    assert kinds == ["soul", "soul_notice", "soul_notice"]
    assert {row.status for row in rows} >= {"answered", "withdrawn"}
    for row in rows:
        assert "secret soul" not in str(row.proposal)
        keys = ("markdown",) if row.proposal["kind"] == "soul" else ("old", "new", "diff")
        assert all(row.proposal[key] is None for key in keys)


def test_tombstoned_profiles_lose_git_identity_and_soul(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    created = pat.post(
        "/agents",
        {
            "handle": "early",
            "display_name": "Early",
            "git_identity": {"name": "Early", "email": "early@example.org"},
        },
    )
    assert created.status_code == 201, created.text
    agent_id = created.json()["id"]
    with migrated.begin() as conn:
        conn.execute(
            insert(t.soul).values(
                agent_id=agent_id, markdown="who I am", version=1, by_kind="human",
                by_id=pat.id, updated_at=moment.at,
            )  # fmt: skip
        )
        conn.execute(
            insert(t.soul_version).values(
                agent_id=agent_id, version=1, markdown="who I am", by_kind="human",
                by_id=pat.id, at=moment.at,
            )  # fmt: skip
        )
    gone = pat.client.delete(
        f"/api/v1/agents/{agent_id}?cascade=true", headers={"X-CSRF-Token": pat.csrf}
    )
    assert gone.status_code == 200
    assert press(pat, requested(pat, migrated)).status_code == 200
    with migrated.connect() as conn:
        profile = conn.execute(
            select(t.agent_profile).where(t.agent_profile.c.id == agent_id)
        ).one()
        assert (profile.git_name, profile.git_email) == (None, None)
        for table in (t.soul, t.soul_version):
            assert not conn.execute(select(table).where(table.c.agent_id == agent_id)).first()


def test_every_public_note_goes_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§2.9, §6.3: the note of a live agent goes with its profile, and a note a tombstone
    still held (written straight into the table here: no route leaves one) goes too."""
    w = world(make_client, migrated, moment)
    pat, agent = w["pat"], w["agent"]
    written = agent.client.put(
        "/api/v1/me/public-note", json={"text": "Mine."}, headers=agent.auth | agent.key()
    )
    assert written.status_code == 200, written.text
    early = pat.post("/agents", {"handle": "early", "display_name": "Early"})
    assert early.status_code == 201, early.text
    early_id = early.json()["id"]
    gone = pat.client.delete(f"/api/v1/agents/{early_id}", headers={"X-CSRF-Token": pat.csrf})
    assert gone.status_code == 200, gone.text
    with migrated.begin() as conn:
        conn.execute(
            insert(t.public_note).values(
                agent_id=early_id, text="Left over.", by_kind="agent", by_id=early_id,
                updated_at=moment.at,
            )  # fmt: skip
        )
    assert press(pat, requested(pat, migrated)).status_code == 200
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).all() == []


def test_no_mail_row_keeps_the_address(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    with migrated.begin() as conn:
        for status in ("waiting", "sent", "failed"):
            conn.execute(
                insert(t.mail_outbox).values(
                    kind="notification", human_id=pat.id, recipient="pat@example.org",
                    subject="[Maity] pat", body="Hello pat", headers={"X": "pat"},
                    created_at=moment.at, not_before=moment.at, attempts=0, status=status,
                )  # fmt: skip
            )
        # A mail to the address that names no account (an invitation's).
        conn.execute(
            insert(t.mail_outbox).values(
                kind="security", human_id=None, recipient=" Pat@Example.org",
                subject="Invited", body="pat@example.org", headers={}, created_at=moment.at,
                not_before=moment.at, attempts=0, status="sent",
            )  # fmt: skip
        )
    assert press(pat, requested(pat, migrated)).status_code == 200
    with migrated.connect() as conn:
        for table in (t.mail_outbox, t.mail_delivery, t.pending_registration, t.invitation):
            for row in conn.execute(select(table)).all():
                assert "pat@example.org" not in str(tuple(row)).lower(), (table.name, row)
        statuses = conn.execute(select(t.mail_outbox.c.status)).scalars().all()
    assert "sent" in statuses and "failed" in statuses  # the counters' metadata stays


def test_the_deletion_takes_the_campaign_origin_along(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§16.7.2: the origin is personal data of the account; the confirmed link removes it."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    with migrated.begin() as conn:
        conn.execute(
            insert(t.campaign_origin).values(
                human_id=pat.id,
                variant="maintainers",
                campaign="x-h1-w1",
                registered_at=clock.now(),
            )
        )
    token = requested(pat, migrated)
    with migrated.connect() as conn:
        assert conn.execute(select(t.campaign_origin)).all() != []  # a request alone keeps it
    assert press(pat, token).status_code == 200
    with migrated.connect() as conn:
        assert conn.execute(select(t.campaign_origin)).all() == []


def test_the_deletion_takes_the_pins_along(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§2.9, §9.3: a pin is personal data of the account; the confirmed link removes it."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    project_id = factory.project(migrated, "pinned")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.conversation_pin).values(
                human_id=pat.id,
                project_id=project_id,
                conversation_id="cnv-pinned",
                pinned_at=clock.now(),
            )
        )
    token = requested(pat, migrated)
    assert press(pat, token).status_code == 200
    with migrated.connect() as conn:
        assert conn.execute(select(t.conversation_pin)).all() == []


def test_the_deletion_takes_the_records_of_once_along_both_ways(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§2.9, §3.4: the records that the account invited a person by handle once, or was
    invited once, go with it; a record between two other people stays."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    ann, ben = factory.human(migrated, "ann"), factory.human(migrated, "ben")
    with migrated.begin() as conn:
        for inviter, invitee in ((pat.id, ann), (ben, pat.id), (ann, ben)):
            conn.execute(
                insert(t.invitation_once).values(
                    inviter_id=inviter, invitee_id=invitee, at=clock.now()
                )
            )
    token = requested(pat, migrated)
    with migrated.connect() as conn:
        assert len(conn.execute(select(t.invitation_once)).all()) == 3  # a request keeps them
    assert press(pat, token).status_code == 200
    with migrated.connect() as conn:
        left = conn.execute(select(t.invitation_once)).all()
    assert [(row.inviter_id, row.invitee_id) for row in left] == [(ann, ben)]


def test_the_deletion_takes_the_meat_proxy_choices_along(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§9.3: a human's own choice per chat is personal data; the confirmed link removes it."""
    from maity_hub import chat_meat_proxy

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    project = flow.project(pat, "own")
    with migrated.begin() as conn:
        chat_meat_proxy.put(conn, pat.id, project["id"], "agt-someone", True)
        conn.execute(update(t.project).values(state="archived"))
    token = requested(pat, migrated)
    with migrated.connect() as conn:
        assert conn.execute(select(t.conversation_meat_proxy)).all() != []  # a request keeps it
    assert press(pat, token).status_code == 200
    with migrated.connect() as conn:
        assert conn.execute(select(t.conversation_meat_proxy)).all() == []


def test_a_write_held_past_its_authentication_is_refused_after_the_deletion(
    make_client: ClientFactory, migrated: Engine, moment: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's race: POST /agents is authenticated, the account is deleted, then
    the write runs. It must not commit."""
    from maity_hub import events, idempotency
    from maity_hub.deps import settings_of

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    original = idempotency.run

    def held(engine: Engine, request: Any, caller: Any, action: Any) -> Any:
        # Between the authentication and the write: the link is pressed now, as its own
        # request (no caller bound, as on the link's page).
        def press_link() -> None:
            with events.transaction(engine) as conn:
                assert account_deletion.confirm(conn, settings_of(request), token) == "deleted"

        contextvars.Context().run(press_link)
        return original(engine, request, caller, action)

    monkeypatch.setattr(idempotency, "run", held)
    late = pat.post(
        "/agents",
        {
            "handle": "late-agent",
            "display_name": "Late",
            "git_identity": {"name": "Late", "email": "late@example.org"},
        },
    )
    assert late.status_code == 401, late.text
    monkeypatch.undo()
    assert deleted_at(migrated, pat.id) is not None
    with migrated.connect() as conn:
        assert not conn.execute(
            select(t.agent_profile).where(t.agent_profile.c.handle == "late-agent")
        ).first()


def test_a_reopen_racing_the_confirmation_is_seen(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """A reopen of an archived project in the namespace holds the project's lock; the
    confirmation's re-check waits for it and then refuses (PostgreSQL, MariaDB)."""
    from tests.concurrency import finished, race, waiting

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    flow.project(pat, "own")
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    token = requested(pat, migrated)
    hub = mail_env()
    with race(migrated) as r:
        reopen, deletion = r.first, r.second
        lock_project(reopen, project_id)
        reopen.execute(update(t.project).where(t.project.c.id == project_id).values(state="build"))
        step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
        assert waiting(step)  # blocked on the project's lock
        reopen.commit()
        assert finished(step) == "namespace_owner"
        deletion.rollback()
    assert deleted_at(migrated, pat.id) is None


# --- re-review of #561: stored mentions on every read path, one lock order -----------------------


def deleted_mentions(value: Any, human_id: str) -> list[dict[str, Any]]:
    named = [p for p in persons_of(value, human_id, []) if "handle" in p]
    assert named, value
    return named


def test_stored_mentions_in_requests_and_cards_show_the_deleted_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    pat = person(make_client, migrated, moment)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "member", human_id=pat.id)
    request = asked(owner, summary="What does @pat think?")
    card = owner.post("/projects/maintainer/maity/tasks", {"title": "A card", "body": "For @pat"})
    assert card.status_code == 201, card.text
    assert deleted_mentions(request["mentions"], pat.id)[0]["handle"] == "pat"
    assert press(pat, requested(pat, migrated)).status_code == 200
    base = "/projects/maintainer/maity"
    reads = {
        "request": owner.get(f"{base}/requests/{request['id']}").json(),
        "requests": owner.get(f"{base}/requests?status=all").json(),
        "card": owner.get(f"{base}/tasks/{card.json()['id']}").json(),
        "cards": owner.get(f"{base}/tasks").json(),
    }
    for name, body in reads.items():
        for mention in deleted_mentions(body, pat.id):
            assert (mention["handle"], mention["deleted"]) == (None, True), name
    # Free text is unchanged.
    assert reads["request"]["summary"] == "What does @pat think?"
    assert reads["card"]["body"] == "For @pat"


def test_the_account_lock_comes_before_any_other_lock_of_a_human_write(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """Every transaction of a human caller that locks anything takes `account_lock`
    first (`write_guard`), so it shares the deletion's order."""
    from sqlalchemy import event

    from maity_hub import write_guard

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    flow.project(pat, "own")
    seen: list[list[str]] = []

    def begin(conn: Any) -> None:
        seen.append([])

    def statement(conn: Any, cursor: Any, text: str, *args: Any) -> None:
        if seen:
            seen[-1].append(text)

    event.listen(migrated, "begin", begin)
    event.listen(migrated, "before_cursor_execute", statement)
    try:
        assert pat.post("/agents", {"handle": "first", "display_name": "First"}).status_code == 201
        assert pat.patch("/projects/pat/own", {"name": "Renamed"}).status_code == 200
    finally:
        event.remove(migrated, "begin", begin)
        event.remove(migrated, "before_cursor_execute", statement)
    guarded = 0
    for statements in seen:
        statements = [s for s in statements if not s.upper().startswith("BEGIN")]
        first = next((i for i, s in enumerate(statements) if write_guard.locking(s)), None)
        if first is None or "human_session" in statements[first]:
            continue  # read-only, or the authentication's own (checked by `_cookie`)
        # The account lock's read is the first locking statement itself (its `FOR SHARE` on
        # PostgreSQL and MariaDB) or, on SQLite, which renders no lock clause, comes before it.
        through_first = statements[: first + 1]
        assert any("FROM account_lock" in s for s in through_first), statements
        guarded += 1
    assert guarded >= 2  # the profile's and the project's transactions


def test_the_account_lock_is_taken_outside_any_savepoint(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """A transaction that opens a savepoint before its first lock takes `account_lock`
    before the SAVEPOINT, so a rolled-back savepoint cannot give the lock up."""
    from sqlalchemy import event, insert, update

    from maity_hub import write_guard
    from maity_hub.errors import ApiError

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    seen: list[str] = []

    def statement(conn: Any, cursor: Any, text: str, *args: Any) -> None:
        seen.append(text)

    event.listen(migrated, "before_cursor_execute", statement)
    token = write_guard._HUMAN.set(pat.id)
    try:
        with migrated.begin() as conn:
            try:
                with conn.begin_nested():
                    conn.execute(insert(t.account_lock).values(human_id=pat.id))  # a duplicate
            except Exception:
                pass  # the savepoint rolls back, as a helper's caught IntegrityError does
            conn.execute(update(t.human).where(t.human.c.id == pat.id).values(display_name="Pat"))
    except ApiError:
        raise
    finally:
        write_guard._HUMAN.reset(token)
        event.remove(migrated, "before_cursor_execute", statement)
    savepoint = next(i for i, s in enumerate(seen) if s.upper().startswith("SAVEPOINT"))
    assert any("FROM account_lock" in s for s in seen[:savepoint]), seen


def test_a_profile_delete_racing_the_deletion_does_not_deadlock(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The reviewer's interleaving: pat's `DELETE /agents/{id}` holds the profile lock,
    the confirmation starts; with one lock order the confirmation waits for the account
    lock, the profile deletion commits, then the account is deleted (PostgreSQL, MariaDB)."""
    from maity_hub import write_guard
    from maity_hub.routes.agents import delete_profile, owned
    from tests.concurrency import finished, race, waiting

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    created = pat.post("/agents", {"handle": "doomed", "display_name": "Doomed"})
    agent_id = created.json()["id"]
    token = requested(pat, migrated)
    hub = mail_env()
    with race(migrated) as r:
        profile, deletion = r.first, r.second
        write_guard.hold(profile, pat.id)  # what the hook does before the first lock
        owned(profile, agent_id, pat.id, deleted=True, lock=True)
        step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
        assert waiting(step)  # on the account lock, holding nothing the profile needs
        delete_profile(
            profile, agent_id, actor_in=lambda _p: account_deletion.HUB, by=pat.id,
            credential_id=None, via=None,
        )  # fmt: skip
        profile.commit()
        assert finished(step) == "deleted"
        deletion.commit()
    assert deleted_at(migrated, pat.id) is not None


# --- the anonymous mail links and the operator against the deletion (one lock order) -----------


def reset_link(migrated: Engine, hub: Any, human_id: str) -> str:
    """A live password reset link of the human (§2.10)."""
    from maity_hub.auth import password_resets

    with migrated.begin() as conn:
        issued = password_resets.issue(
            conn, human_id=human_id, source="198.51.100.7", requested_at=clock.now()
        )
        assert issued is not None
        generation = conn.execute(
            select(t.human.c.password_generation).where(t.human.c.id == human_id)
        ).scalar_one()
        epoch = conn.execute(
            select(t.notification_settings.c.epoch).where(
                t.notification_settings.c.human_id == human_id
            )
        ).scalar_one()
    return password_resets.token(hub.mail.signing_key, human_id, issued, generation, epoch)


def unlock_link(migrated: Engine, hub: Any, human_id: str) -> str:
    """The link that lifts the human's daily cap (§2.8.6), the cap reached and alerted."""
    from maity_hub.auth import second_factor

    day = second_factor._today()
    with migrated.begin() as conn:
        conn.execute(insert(t.second_factor).values(human_id=human_id))
        conn.execute(
            insert(t.second_factor_day).values(
                human_id=human_id, day=day, wrong_codes=50, unlocks=0, alerted=True
            )
        )
        generation = conn.execute(
            select(t.human.c.password_generation).where(t.human.c.id == human_id)
        ).scalar_one()
    return second_factor.unlock_token(hub.mail.signing_key, human_id, day, 0, generation)


def enrolled_factor(migrated: Engine, human_id: str) -> None:
    with migrated.begin() as conn:
        conn.execute(
            insert(t.second_factor).values(
                human_id=human_id, secret=b"sealed", enrolled_at=clock.now(), generation=0
            )
        )


def admin_reset_link(migrated: Engine, hub: Any, human_id: str, admin: str) -> str:
    """A live link of an admin's second-factor reset (§2.8.3), the human enrolled."""
    from maity_hub.auth import second_factor_reset
    from maity_hub.notifications import tokens

    enrolled_factor(migrated, human_id)
    now = clock.now()
    expires = now + timedelta(hours=1)
    with migrated.begin() as conn:
        conn.execute(
            insert(t.second_factor_reset).values(
                id=second_factor_reset._nonce_id("n0nce"), human_id=human_id, generation=0,
                requested_by=admin, reason="lost the phone", created_at=now, expires_at=expires,
            )
        )  # fmt: skip
    return tokens.make(
        hub.mail.signing_key,
        {
            "h": human_id,
            "p": second_factor_reset.PURPOSE,
            "n": "n0nce",
            "g": 0,
            "x": int(expires.timestamp()),
        },
    )


def link_parts(kind: str, migrated: Engine, hub: Any, pat: flow.Human, admin: str) -> Any:
    """`(hold, press)` of one mail link: what its `POST` locks before it changes anything,
    and the whole `POST` (True when it changed something), each on the given connection."""
    from maity_hub.auth import second_factor, second_factor_reset
    from maity_hub.routes import password_reset

    if kind == "password_reset":
        link = reset_link(migrated, hub, pat.id)
        body = password_reset.ResetComplete(token=link, new="a brand new passphrase")
        return (
            lambda conn: password_reset._live(conn, hub, link, lock=True),
            lambda conn: password_reset._complete(conn, hub, body, "198.51.100.7", None, None),
        )
    if kind == "unlock":
        link = unlock_link(migrated, hub, pat.id)
        return (
            lambda conn: second_factor._unlockable(conn, hub, link, lock=True),
            lambda conn: second_factor.unlock(conn, hub, link),
        )
    link = admin_reset_link(migrated, hub, pat.id, admin)
    return (
        lambda conn: second_factor_reset._alive(conn, hub, link, lock=True),
        lambda conn: second_factor_reset.take_effect(conn, hub, link),
    )


LINKS = ["password_reset", "unlock", "admin_second_factor_reset"]


@pytest.mark.parametrize("kind", LINKS)
def test_a_mail_link_pressed_first_runs_before_the_deletion(
    make_client: ClientFactory, migrated: Engine, moment: Clock, kind: str
) -> None:
    """The link's `POST` holds what it locks when the confirmation starts. Both take the
    account lock first, so the confirmation waits for it, the link commits, and then the
    confirmation goes on: a password reset has withdrawn the pending deletion, which then
    deletes nothing; after the other links the account is deleted (PostgreSQL, MariaDB)."""
    from tests.concurrency import finished, race, waiting

    admin = admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    hub = mail_env()
    hold, press_link = link_parts(kind, migrated, hub, pat, admin)
    with race(migrated) as r:
        link, deletion = r.first, r.second
        assert hold(link) is not None
        step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
        assert waiting(step)  # on the account lock, holding nothing the link needs
        assert press_link(link)
        link.commit()
        outcome = finished(step)
        deletion.commit()
    if kind == "password_reset":
        assert outcome is None  # the reset withdrew the request
        assert deleted_at(migrated, pat.id) is None
    else:
        assert outcome == "deleted"
        assert deleted_at(migrated, pat.id) is not None


@pytest.mark.parametrize("kind", LINKS)
def test_a_mail_link_pressed_second_waits_and_then_does_nothing(
    make_client: ClientFactory, migrated: Engine, moment: Clock, kind: str
) -> None:
    """The confirmation holds the account lock when the link's `POST` comes: the link waits
    on it, and once the deletion commits it finds nothing left to change (PostgreSQL,
    MariaDB)."""
    from tests.concurrency import finished, race, waiting

    admin = admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    hub = mail_env()
    _, press_link = link_parts(kind, migrated, hub, pat, admin)
    with race(migrated) as r:
        deletion, link = r.first, r.second
        assert account_deletion.confirm(deletion, hub, token) == "deleted"
        step = r.run(link, lambda: press_link(link))
        assert waiting(step)  # on the account lock the deletion holds
        deletion.commit()
        assert finished(step) is False
        link.commit()
    assert deleted_at(migrated, pat.id) is not None


def paused(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> tuple[Any, Any]:
    """Stop `owner.name` at its call until `go` is set; `reached` says it got there. The
    call runs on once `go` is set. `owner` is a module or a class, or one object (a limiter),
    whose method is then patched on its class for that object alone, so nothing of it stays on
    the object."""
    import threading
    from types import ModuleType

    from tests.concurrency import FINISH_WITHIN

    reached, go = threading.Event(), threading.Event()
    original = getattr(owner, name)

    def held(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        go.wait(FINISH_WITHIN)
        return original(*args, **kwargs)

    if isinstance(owner, (type, ModuleType)):
        monkeypatch.setattr(owner, name, held)
    else:
        patch_method_of(monkeypatch, owner, name, held)
    return reached, go


@pytest.mark.parametrize("who", ["admin", "operator"])
def test_a_second_factor_reset_by_the_admin_or_the_operator_runs_before_the_deletion(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    monkeypatch: pytest.MonkeyPatch,
    who: str,
) -> None:
    """An admin's request for a reset link (§2.8.3) and the operator's reset lock another
    human's factor: each takes that human's account lock first, so a confirmation that
    starts while they hold the factor waits for them. Each is stopped right after its factor
    lock, before the writes that cross the deletion's (PostgreSQL, MariaDB)."""
    from types import SimpleNamespace

    from maity_hub.auth import second_factor_reset
    from tests.concurrency import FINISH_WITHIN, finished, race, waiting

    admin = admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    token = requested(pat, migrated)
    hub = mail_env()
    enrolled_factor(migrated, pat.id)
    if who == "admin":
        reached, go = paused(monkeypatch, second_factor_reset.BY_HUMAN, "hit")
        caller = SimpleNamespace(kind="human", human_session=None, principal_id=admin)

        def reset(conn: Any) -> Any:
            return second_factor_reset.request(conn, hub, caller, pat.id, "lost the phone")

    else:
        reached, go = paused(monkeypatch, second_factor_reset, "_reset")

        def reset(conn: Any) -> Any:
            return second_factor_reset.operator_reset(conn, "pat")

    with race(migrated) as r:
        first, deletion = r.first, r.second
        resetting = r.run(first, lambda: reset(first))
        try:
            assert reached.wait(FINISH_WITHIN)  # the factor is locked
            step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
            assert waiting(step)  # on the account lock, holding nothing the reset needs
        finally:
            go.set()
        assert finished(resetting)
        first.commit()
        assert finished(step) == "deleted"
        deletion.commit()
    assert deleted_at(migrated, pat.id) is not None


def test_forge_links_and_sign_in_links_go_with_the_account(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """§2.9 "Ends access at once": the forge links with their pending state and token
    (§11.4), the pending sign-in links (§2.6.3), with the day's wrong-code count, the open
    reset links (§2.10) with their wrong codes, and the decision model (§11.9) go."""
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(
            insert(t.email_sign_in).values(
                nonce_hash="a" * 64, pending_hash="b" * 64, human_id=pat.id, address_epoch=1,
                source="password", next_path="/", wrong_codes=0, created_at=now,
                expires_at=now + timedelta(minutes=15),
            )
        )  # fmt: skip
        conn.execute(
            insert(t.email_sign_in_day).values(human_id=pat.id, day="2026-10-29", wrong_codes=2)
        )
        conn.execute(
            insert(t.password_reset).values(
                nonce_hash="e" * 64, human_id=pat.id, source="198.51.100.7", created_at=now,
                expires_at=now + timedelta(minutes=30),
            )
        )  # fmt: skip
        conn.execute(insert(t.password_reset_wrong).values(human_id=pat.id, at=now))
        conn.execute(
            insert(t.forge_link).values(
                id="fgl-pat", human_id=pat.id, forge="github", installation_id=4711,
                account_id=1, account_login="pat", account_type="User",
                repository_selection="all", status="active", linked_at=now, checked_at=now,
            )
        )  # fmt: skip
        conn.execute(
            insert(t.forge_link_state).values(
                state_hash="c" * 64, human_id=pat.id, session_hash="d" * 64,
                expires_at=now + timedelta(minutes=10),
            )
        )  # fmt: skip
        conn.execute(
            insert(t.forge_token).values(
                human_id=pat.id, forge="github", login="pat", token_sealed=b"sealed",
                status="active", set_at=now, checked_at=now,
            )
        )  # fmt: skip
        conn.execute(
            insert(t.forge_credential).values(
                id="fcr-pat", human_id=pat.id, name="bot", forge="github", host="github.com",
                kind="token", token_type="github_fine_grained", login="pat-bot",
                status="active", token_sealed=b"sealed", generation="c" * 32, checked_at=now,
                set_at=now, created_at=now,
            )
        )  # fmt: skip
        conn.execute(  # §11.9: the decision model with its sealed key and endpoint
            insert(t.decision_model).values(
                human_id=pat.id, provider="custom", model="m", form="decisions",
                endpoint_sealed=b"sealed", key_sealed=b"sealed", key_id="0" * 12,
                daily_limit=500, set_at=now,
            )
        )  # fmt: skip
    token = requested(pat, migrated)
    assert press(pat, token).status_code == 200
    with migrated.connect() as conn:
        for table in (
            t.email_sign_in,
            t.email_sign_in_day,
            t.password_reset,
            t.password_reset_wrong,
            t.forge_link,
            t.forge_link_state,
            t.forge_token,
            t.forge_credential,
            t.decision_model,
        ):
            left = conn.execute(select(table).where(table.c.human_id == pat.id)).first()
            assert left is None, table.name


# --- the paths that change another human's rows, against the deletion (one lock order) -----------


def member_of_a_project(make_client: ClientFactory, migrated: Engine, pat: flow.Human) -> None:
    """pat in a project of someone else: the deletion ends that membership (`_leave_projects`)."""
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=pat.id)


def way_in(kind: str, make_client: ClientFactory, migrated: Engine, hub: Any) -> Any:
    """A sign-in of pat, or the mail of a link asked for, made ready up to the call that races
    the deletion; that call, which returns the answer's status, or whether a link was made."""
    from maity_hub.routes import email_sign_in, password_reset
    from tests.test_email_sign_in import ask, mail

    source = "198.51.100.7"
    if kind == "password":
        browser = make_client(mail=hub.mail, secret_key=KEY)
        return lambda: factory.login_handle(browser, "pat").status_code
    if kind == "password_reset_request":
        reset_link(migrated, hub, pat_id(migrated))  # an unused link from the same source

        def ask_reset() -> bool:
            password_reset.deliver(migrated, hub, "pat@example.org", source, None, clock.now())
            return len(reset_rows(migrated)) > 1

        return ask_reset

    def ask_link() -> bool:
        email_sign_in.deliver(
            migrated, hub, "pat@example.org", "pending", source, "/", None, clock.now()
        )
        return len(sign_in_rows(migrated)) > 1

    if kind == "email_link_request":
        ask_link()  # an unused link from the same source
        return ask_link
    browser = make_client(mail=hub.mail, secret_key=KEY)
    assert ask(browser, "pat@example.org").status_code == 202
    url, code = mail(migrated)
    if kind == "email_code":
        return lambda: browser.post(
            "/api/v1/auth/email-code",
            json={"code": code},
            headers={"x-csrf-token": browser.cookies.get("maity_csrf") or ""},
        ).status_code
    assert browser.get(url).status_code == 200  # the form's cookie
    form = browser.cookies.get("maity_form")
    return lambda: browser.post(
        url, data={"form": form}, headers={"sec-fetch-site": "same-origin"}, follow_redirects=False
    ).status_code


def pat_id(migrated: Engine) -> str:
    with migrated.connect() as conn:
        return str(conn.execute(select(t.human.c.id).where(t.human.c.handle == "pat")).scalar_one())


def sign_in_rows(migrated: Engine) -> list[Any]:
    with migrated.connect() as conn:
        return list(conn.execute(select(t.email_sign_in)).all())


def reset_rows(migrated: Engine) -> list[Any]:
    with migrated.connect() as conn:
        return list(conn.execute(select(t.password_reset)).all())


# What each way in answers once the account is gone: the wrong password, the dead code, the
# dead link's page; the mails of a link are not sent (a 500 would be the deadlock).
WAYS_IN = {
    "password": 401,
    "email_code": 403,
    "email_link": 404,
    "email_link_request": False,
    "password_reset_request": False,
}


@pytest.mark.parametrize("kind", list(WAYS_IN))
def test_a_way_in_racing_the_deletion_waits_for_it_and_finds_nothing(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    """A sign-in by password or mail, and the mail of a sign-in or reset link, have no session
    and lock the human's row before their other rows of the account. Each takes the account
    lock shared first: the deletion, stopped after it ended the memberships and removed the
    links but before it writes the human's row, holds it, so the sign-in waits for the
    deletion's commit and then finds no account to let in (PostgreSQL, MariaDB)."""
    from maity_hub.auth import email_links
    from maity_hub.routes import email_sign_in
    from tests.concurrency import FINISH_WITHIN, finished, race, waiting

    monkeypatch.setattr(email_sign_in, "LIMITS", email_links.RequestLimits())
    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    member_of_a_project(make_client, migrated, pat)
    hub = mail_env()
    attempt = way_in(kind, make_client, migrated, hub)
    token = requested(pat, migrated)
    assert pat.post("/auth/logout").status_code in (200, 204)  # no live session left
    reached, go = paused(monkeypatch, account_deletion, "_remove_person")
    with race(migrated) as r:
        other, deletion = r.first, r.second
        step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
        try:
            assert reached.wait(FINISH_WITHIN)  # memberships ended, links gone, human row not
            trying = r.run(other, attempt)
            assert waiting(trying)  # on the account lock the deletion holds
        finally:
            go.set()
        assert finished(step) == "deleted"
        deletion.commit()
        assert finished(trying) == WAYS_IN[kind]
    assert deleted_at(migrated, pat.id) is not None


def test_the_hourly_digest_pass_runs_before_the_deletion(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hourly pass (§5.3) has no caller and locks the owner's row before the open digest
    request it withdraws; the deletion withdraws that request before it writes the human's
    record. The pass takes the owner's account lock shared first, so a confirmation that
    starts while the pass holds the owner's row waits for it (PostgreSQL, MariaDB)."""
    from maity_hub import not_listening_digest
    from maity_hub.routes.requests import file_hub_digest
    from tests.concurrency import FINISH_WITHIN, finished, race, waiting

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    with migrated.begin() as conn:
        file_hub_digest(conn, pat.id, "1 agent instance away", "-", [{"kind": "gone"}])
    token = requested(pat, migrated)
    hub = mail_env()
    reached, go = paused(monkeypatch, not_listening_digest, "open_digest")
    with race(migrated) as r:
        hourly, deletion = r.first, r.second
        passing = r.run(hourly, lambda: not_listening_digest.reconcile(hourly, pat.id))
        try:
            assert reached.wait(FINISH_WITHIN)  # the owner's row is locked
            step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
            assert waiting(step)  # on the account lock, holding nothing the pass needs
        finally:
            go.set()
        finished(passing)
        hourly.commit()
        assert finished(step) == "deleted"
        deletion.commit()
    assert deleted_at(migrated, pat.id) is not None


@pytest.mark.parametrize("mode", ["bell", "inbox"])
def test_the_hourly_pass_leaves_an_owner_deleted_after_it_was_collected_alone(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    mode: str,
) -> None:
    """The opposite order of the test above: the hourly pass (§5.3) collects pat, whose agent
    instance is away, and the deletion commits before the pass reaches pat. The episode is
    still read after the deletion, but the pass finds the owner deleted under the account lock
    and leaves them alone: no digest request is filed and no record is written for them."""
    from datetime import timedelta

    from maity_hub import events, not_listening_digest
    from tests.test_not_listening_digest import _agent, _episode

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)
    member_of_a_project(make_client, migrated, pat)
    assert (
        pat.patch("/me/notification-settings", {"not_listening": {"mode": mode}}).status_code == 200
    )
    agent = _agent(make_client, pat)
    _episode(migrated, agent, timedelta(hours=2))
    token = requested(pat, migrated)
    reached: list[str] = []

    class DeletedFirst:
        """The pass asks before each owner's transaction whether to stop: the first time, once
        the owners are collected, the deletion commits."""

        def is_set(self) -> bool:
            if not reached:
                reached.append(pat.id)
                with events.transaction(migrated) as conn:
                    assert account_deletion.confirm(conn, mail_env(), token) == "deleted"
            return False

    not_listening_digest.run(migrated, stop=DeletedFirst())
    assert reached == [pat.id]
    assert deleted_at(migrated, pat.id) is not None
    with migrated.connect() as conn:
        assert (
            conn.execute(
                select(t.account_record).where(t.account_record.c.human_id == pat.id)
            ).all()
            == []
        )
        open_ = conn.execute(
            select(t.request.c.id).where(
                t.request.c.to_human == pat.id, t.request.c.status == "open"
            )
        ).all()
        assert open_ == []


def worker_parts(kind: str, migrated: Engine, pat: flow.Human) -> tuple[Any, Any]:
    """`(owner, name)` of the call to stop a worker's write at, after it locked a row of
    pat's that the deletion removes and before it writes pat's record; and the write, on the
    given connection."""
    from types import SimpleNamespace

    from maity_hub import forge_access, forge_links
    from maity_hub.mail import outbox, smtp
    from maity_hub.notifications import records

    now = clock.now()
    with migrated.begin() as conn:
        if kind == "mail_hard_failure":
            conn.execute(
                update(t.notification_settings)
                .where(t.notification_settings.c.human_id == pat.id)
                .values(hard_failures=2)
            )
            conn.execute(
                insert(t.mail_outbox).values(
                    kind="notification", human_id=pat.id, recipient="pat@example.org",
                    subject="x", body="waiting", headers={}, created_at=now, not_before=now,
                    attempts=0, status="sending",
                )
            )  # fmt: skip
        elif kind == "forge_token_rejected":
            conn.execute(
                insert(t.forge_token).values(
                    human_id=pat.id, forge="github", login="pat", token_sealed=b"sealed",
                    status="active", set_at=now, checked_at=now,
                )
            )  # fmt: skip
        else:
            conn.execute(
                insert(t.forge_link).values(
                    id="fgl-pat", human_id=pat.id, forge="github", installation_id=4711,
                    account_id=1, account_login="pat", account_type="User",
                    repository_selection="all", status="active", linked_at=now, checked_at=now,
                )
            )  # fmt: skip
        row = conn.execute(select(t.mail_outbox).where(t.mail_outbox.c.human_id == pat.id)).first()
    if kind == "mail_hard_failure":
        refused = smtp.Outcome(ok=False, stage="rcpt_to", smtp_code=550, detail="no", at=now)
        return (outbox, "_address_row"), lambda conn: outbox._settle(conn, row, refused)
    if kind == "forge_token_rejected":
        access = SimpleNamespace(engine=migrated)
        digest = forge_access._digest(b"sealed")
        return (records, "forge_access_changed"), lambda conn: (
            forge_access.ForgeAccess._token_rejected_owner(access, pat.id, digest)  # type: ignore[arg-type]
        )
    return (records, "forge_access_changed"), lambda conn: (
        forge_links.set_status(conn, "fgl-pat", "suspended")
    )


WORKERS = ["mail_hard_failure", "forge_token_rejected", "forge_link_suspended"]


@pytest.mark.parametrize("kind", WORKERS)
def test_a_worker_writing_the_humans_record_runs_before_the_deletion(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    """The mail worker's third hard failure (§18.7) and the forge's refusals (§11.4) lock a
    row of the human's (the mail, the token, the link) and then write the human's record; the
    deletion writes that record for the ended sessions first and removes those rows after. Each
    takes the account lock shared first, so a confirmation that starts while the worker holds
    its row waits for it (PostgreSQL, MariaDB)."""
    from tests.concurrency import FINISH_WITHIN, finished, race, waiting

    admin_first(migrated, moment)
    pat = person(make_client, migrated, moment)  # signed in: the deletion ends a session
    token = requested(pat, migrated)
    hub = mail_env()
    (owner, name), write = worker_parts(kind, migrated, pat)
    reached, go = paused(monkeypatch, owner, name)
    with race(migrated) as r:
        worker, deletion = r.first, r.second
        writing = r.run(worker, lambda: write(worker))
        try:
            assert reached.wait(FINISH_WITHIN)  # the human's row of this kind is locked
            step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
            assert waiting(step)  # on the account lock, holding nothing the worker needs
        finally:
            go.set()
        finished(writing)
        worker.commit()
        assert finished(step) == "deleted"
        deletion.commit()
    assert deleted_at(migrated, pat.id) is not None


# --- the writers that hold a project's or an organisation's lock, then the human's row ----------


def personal_request(migrated: Engine, project_id: str, to_human: str, asker: str) -> str:
    """An open personal request to `to_human` in the project, as a human outside it asks one."""
    from maity_hub.ids import new_id

    request_id = new_id("request")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.request).values(
                id=request_id, project_id=project_id, **{"class": "question"}, title="Q",
                summary="-", options=[], priority="normal", to_kind="human", to_human=to_human,
                personal=True, asked_by=None, asked_by_human=asker, while_open="wait",
                status="open", created_at=clock.now(),
            )
        )  # fmt: skip
    return request_id


def paused_after_first_record(
    monkeypatch: pytest.MonkeyPatch, human_id: str
) -> tuple[Any, Any, list[str]]:
    """Stop the deletion right after it wrote the human's record for the first request it
    withdrew: it holds the human's row from there on. `reached`, `go` as `paused`; the list
    gets that request's id."""
    import threading

    from maity_hub.notifications import records
    from tests.concurrency import FINISH_WITHIN

    reached, go = threading.Event(), threading.Event()
    first: list[str] = []
    original = records.personal_request

    def held(conn: Any, request: Any) -> None:
        original(conn, request)
        if not first and request.to_human == human_id and request.status == "withdrawn":
            first.append(request.id)
            reached.set()
            go.wait(FINISH_WITHIN)

    monkeypatch.setattr(records, "personal_request", held)
    return reached, go, first


def two_projects(make_client: ClientFactory, migrated: Engine) -> tuple[flow.Human, str, str]:
    """An owner with two projects, `first` and `second`, in the order of their ids."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "one")
    flow.project(owner, "two")
    with migrated.connect() as conn:
        ids = sorted(conn.execute(select(t.project.c.id)).scalars())
    return owner, ids[0], ids[1]


def project_writer(
    kind: str,
    make_client: ClientFactory,
    migrated: Engine,
    owner: flow.Human,
    pat: Any,
    project: str,
) -> Any:
    """What `kind` writes to pat under the project's lock, ready to run on a connection: the
    project's lock first, then the write that locks pat's row."""
    from types import SimpleNamespace

    from maity_hub import chat_request, restricted
    from maity_hub.auth.caller import Caller
    from maity_hub.jourfixe import moderators
    from maity_hub.routes.requests import file_to_human_outside

    if kind == "personal_request":
        # A real caller: the request's actor is `Caller.nonmember_actor`, a human's alone.
        caller = Caller(kind="human", via="cookie", human_id=owner.id)

        def file_personal(conn: Any) -> None:
            lock_project(conn, project)
            file_to_human_outside(
                conn, project, caller, pat.id, "Boss", "-",
                {"kind": "cross_owner_reports_to", "requests": []},
            )  # fmt: skip

        return file_personal
    if kind == "chat_request":
        writer = factory.human(migrated, "writer")
        factory.membership(migrated, project, "member", human_id=writer)
        made = pat.post("/agents", {"handle": "pats-agent", "display_name": "Pat's agent"})
        assert made.status_code == 201, made.text
        theirs = made.json()["id"]  # pat's agent, no member of `project`

        def note_held(conn: Any) -> None:
            lock_project(conn, project)
            chat_request.note_held(conn, project, 1, "notice", (writer, "human"), writer, [theirs])

        return note_held
    if kind == "restricted_notice":
        ended = factory.membership(migrated, project, "member", human_id=pat.id)
        with migrated.begin() as conn:  # on the card's list, its membership ended since
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == ended)
                .values(active=None, removed_at=clock.now())
            )

        def notify(conn: Any) -> None:
            lock_project(conn, project)
            restricted._notify(conn, project, None, 1, [ended], set())

        return notify
    assert kind == "jour_fixe"
    asker = factory.membership(migrated, project, "admin", human_id=factory.human(migrated, "jf"))
    series = SimpleNamespace(id="jfs-test", project_id=project)
    proposal = {"kind": moderators.KIND, "series_id": series.id, "membership_id": asker,
                "side": "owner", "requests": []}  # fmt: skip

    def file_jour_fixe(conn: Any) -> None:
        lock_project(conn, project)
        moderators._file_by_hub(
            conn, series, SimpleNamespace(id=asker), pat.id, "Moderator", "-", proposal
        )

    return file_jour_fixe


PROJECT_WRITERS = ["personal_request", "chat_request", "restricted_notice", "jour_fixe"]


def test_the_personal_request_writer_runs_alone_on_every_backend(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    """The personal request's writer of the race below, run alone, so SQLite runs it too: the
    race runs only on PostgreSQL and MariaDB, and a stub caller there broke unseen once the
    request's actor became `Caller.nonmember_actor` (tsk-jc3f15y1j8gy)."""
    from maity_hub import events

    admin_first(migrated, moment)
    owner, _, second = two_projects(make_client, migrated)
    pat = person(make_client, migrated, moment)
    write = project_writer("personal_request", make_client, migrated, owner, pat, second)
    with events.transaction(migrated) as conn:
        write(conn)
    e = t.event.c
    with migrated.connect() as conn:
        actors = conn.execute(
            select(e.actor_human_id, e.actor_membership, e.actor_via).where(
                e.kind == "request_created", e.project_id == second
            )
        ).all()
    assert [tuple(r) for r in actors] == [(owner.id, None, "cookie")]


@pytest.mark.parametrize("kind", PROJECT_WRITERS)
def test_a_writer_holding_a_project_lock_meets_the_deletion_in_its_first_pass(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    """The deletion withdraws pat's open personal requests one by one, and each writes pat's
    record (pat's row locked). A write in the second request's project that holds the project's
    lock and then locks pat's row (a personal request filed to pat, a chat request, a restricted
    card's notice, a jour fixe filing) deadlocked with the deletion's later lock of that project.
    The deletion locks every project it locks later in its first pass: stopped after the first
    record, it holds the second project already, so the write waits for its commit
    (PostgreSQL, MariaDB)."""
    from tests.concurrency import FINISH_WITHIN, finished, race, waiting

    admin_first(migrated, moment)
    owner, first, second = two_projects(make_client, migrated)
    pat = person(make_client, migrated, moment)
    personal_request(migrated, first, pat.id, owner.id)
    moment.move(seconds=1)
    personal_request(migrated, second, pat.id, owner.id)
    write = project_writer(kind, make_client, migrated, owner, pat, second)
    token = requested(pat, migrated)
    hub = mail_env()
    reached, go, _ = paused_after_first_record(monkeypatch, pat.id)
    with race(migrated) as r:
        writer, deletion = r.first, r.second
        step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
        try:
            assert reached.wait(FINISH_WITHIN)  # pat's row locked, the second project next
            writing = r.run(writer, lambda: write(writer))
            assert waiting(writing)  # on the second project's lock the deletion holds
        finally:
            go.set()
        assert finished(step) == "deleted"
        deletion.commit()
        finished(writing)
        writer.commit()
    assert deleted_at(migrated, pat.id) is not None


def test_an_organisations_invitation_meets_the_deletion_in_its_first_pass(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two organisations invite pat. The deletion withdraws the invitations one by one, writing
    pat's record for each; a revocation of the other one holds its organisation's lock and the
    invitation's row and then locks pat's row, and deadlocked with the deletion's later update
    of that row. The deletion locks the organisations of the invitations to pat in its first
    pass, so the revocation waits for its commit and then finds nothing to revoke
    (PostgreSQL, MariaDB)."""
    from maity_hub import org_invitations, orgs
    from maity_hub.errors import ApiError
    from tests.concurrency import FINISH_WITHIN, finished, race, waiting
    from tests.test_orgs import make_org

    admin_first(migrated, moment)
    owner = flow.human(make_client, migrated)
    made = [make_org(owner, handle, handle.title()) for handle in ("org-one", "org-two")]
    pat = person(make_client, migrated, moment)
    for org in made:
        sent = owner.post(
            f"/orgs/{org['handle']}/members/invitations", {"handle": "pat", "role": "member"}
        )
        assert sent.status_code == 202, sent.text
    with migrated.connect() as conn:
        invited = {
            row.request_id: row
            for row in conn.execute(
                select(t.org_invitation).where(t.org_invitation.c.live.is_(True))
            )
        }
    token = requested(pat, migrated)
    hub = mail_env()
    reached, go, first = paused_after_first_record(monkeypatch, pat.id)

    def revoke_the_other(conn: Any) -> None:
        [other] = [row for request_id, row in invited.items() if request_id != first[0]]
        org = orgs.lock(conn, other.org_id)
        with contextlib.suppress(ApiError):  # withdrawn by the deletion meanwhile
            org_invitations.revoke(conn, org, "owner", other.id)

    with race(migrated) as r:
        revoker, deletion = r.first, r.second
        step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
        try:
            assert reached.wait(FINISH_WITHIN)  # pat's row locked, the other invitation next
            revoking = r.run(revoker, lambda: revoke_the_other(revoker))
            assert waiting(revoking)  # on the organisation's lock the deletion holds
        finally:
            go.set()
        assert finished(step) == "deleted"
        deletion.commit()
        finished(revoking)
        revoker.commit()
    assert deleted_at(migrated, pat.id) is not None
    with migrated.connect() as conn:
        closed = conn.execute(select(t.org_invitation.c.closed_by)).scalars().all()
    assert sorted(closed) == ["invitee_deleted", "invitee_deleted"]


def test_a_sign_in_ending_the_presented_session_meets_the_deletion_first(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Someone signs in in a browser that still holds pat's live session: the sign-in ends that
    session and writes pat's record (`auth.end_presented`). The deletion, past pat's first
    record, ends pat's sessions later; the two deadlocked on the session's row and pat's row.
    The sign-in takes pat's account lock shared before it touches the session, so it waits for
    the deletion, finds the session ended and signs in (PostgreSQL, MariaDB)."""
    from tests.concurrency import FINISH_WITHIN, finished, race, waiting

    admin_first(migrated, moment)
    owner, first, _ = two_projects(make_client, migrated)
    pat = person(make_client, migrated, moment)  # pat's browser holds pat's live session
    factory.human(migrated, "quinn")
    personal_request(migrated, first, pat.id, owner.id)
    token = requested(pat, migrated)
    hub = mail_env()
    reached, go, _ = paused_after_first_record(monkeypatch, pat.id)
    with race(migrated) as r:
        other, deletion = r.first, r.second
        step = r.run(deletion, lambda: account_deletion.confirm(deletion, hub, token))
        try:
            assert reached.wait(FINISH_WITHIN)  # pat's row locked, the sessions not ended yet
            signing_in = r.run(other, lambda: factory.login_handle(pat.client, "quinn").status_code)
            assert waiting(signing_in)  # on pat's account lock the deletion holds
        finally:
            go.set()
        assert finished(step) == "deleted"
        deletion.commit()
        assert finished(signing_in) == 200
    assert deleted_at(migrated, pat.id) is not None
    with migrated.connect() as conn:
        ended = conn.execute(
            select(t.human_session.c.ended_by).where(t.human_session.c.human_id == pat.id)
        ).scalars()
        assert set(ended) == {"account_deleted"}


def test_the_deletion_takes_no_project_or_organisation_lock_after_its_first_pass(
    make_client: ClientFactory, migrated: Engine, moment: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every project and organisation the deletion locks, it locks in its first pass
    (`account_deletion.lock_first`): the world's project with pat's membership, agent, runner,
    invitation and held decision, and further projects with personal requests to pat, an
    invitation by handle to pat and a repository pat confirmed, and organisations pat belongs
    to or is invited to. Read off the statements, so it holds on every database."""
    from sqlalchemy import event

    from maity_hub import events
    from tests.test_orgs import make_org

    w = world(make_client, migrated, moment)
    pat, owner = w["pat"], w["owner"]
    for slug in ("asks", "invites", "confirmed"):
        flow.project(owner, slug)
    with migrated.connect() as conn:
        slugs = dict(conn.execute(select(t.project.c.slug, t.project.c.id)).all())
    personal_request(migrated, slugs["asks"], pat.id, owner.id)
    sent = owner.post("/projects/maintainer/invites/invitations", {"handle": "pat"})
    assert sent.status_code in (201, 202), sent.text
    with migrated.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == slugs["confirmed"])
            .values(repository_owner_confirmed=True, repository_confirmed_by=pat.id)
        )
    org = make_org(owner, "org-invites", "Org Invites")
    sent = owner.post(
        f"/orgs/{org['handle']}/members/invitations", {"handle": "pat", "role": "member"}
    )
    assert sent.status_code == 202, sent.text
    token = requested(pat, migrated)
    locked: list[tuple[str, str]] = []

    def seen(conn: Any, clause: Any, *args: Any) -> None:
        if getattr(clause, "_for_update_arg", None) is None:
            return
        tables = {f.name for f in clause.get_final_froms() if hasattr(f, "name")}
        for name in ("project", "org"):
            if name in tables:
                params = clause.compile().params
                locked.append((name, str(next(v for k, v in params.items() if k.startswith("id")))))

    original = account_deletion.lock_first

    def marked(conn: Any, human_id: str) -> None:
        original(conn, human_id)
        locked.append(("pass", "end"))

    monkeypatch.setattr(account_deletion, "lock_first", marked)
    event.listen(migrated, "before_execute", seen)
    try:
        with events.transaction(migrated) as conn:
            assert account_deletion.confirm(conn, mail_env(), token) == "deleted"
    finally:
        event.remove(migrated, "before_execute", seen)
    end = locked.index(("pass", "end"))
    first, later = set(locked[:end]), set(locked[end + 1 :])
    assert later, "the deletion locked nothing after its pass: the world is too small"
    assert later <= first, sorted(later - first)
    assert {("project", slugs[s]) for s in ("asks", "invites", "confirmed")} <= first
    assert ("org", org["id"]) in first
    projects = [v for k, v in locked[:end] if k == "project"]
    assert projects == sorted(projects)
