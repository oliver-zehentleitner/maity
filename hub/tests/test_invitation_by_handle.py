"""docs/api.md §3.4, an invitation by handle: bound to one approved, active person at issue,
answered in that person's inbox as a personal consent request (§7), `go` accepting with the
checks of accept and `no` declining; every other handle refused, nothing stored."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select, update

from maity_hub import account_deletion, clock, events, invitations
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_invitations import (
    PATH,
    STANDING,
    accept,
    ada_by_mail,
    by_device_code,
    issue,
    kinds,
    member,
    project_id,
    reason,
    token_of,
)
from tests.test_orgs import make_org


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    invitations.PER_PROJECT.reset()
    yield


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def invite(by: flow.Human, handle: str, **body: Any) -> Any:
    return by.post(PATH, {"handle": handle, **body})


def requests_of(who: flow.Human, status: str = "open") -> list[dict[str, Any]]:
    got = who.get("/requests", params={"status": status})
    assert got.status_code == 200, got.text
    items: list[dict[str, Any]] = got.json()["items"]
    return items


def answer(who: flow.Human, request_id: str, reply: str) -> Any:
    return who.post(f"/requests/{request_id}/answer", {"reply_id": reply})


def row_of(engine: Engine, invitation_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.invitation).where(t.invitation.c.id == invitation_id)).one()


def request_status(engine: Engine, request_id: str) -> str:
    with engine.connect() as conn:
        found = conn.execute(select(t.request.c.status).where(t.request.c.id == request_id))
        return str(found.scalar_one())


def is_member(engine: Engine, human_id: str) -> bool:
    with engine.connect() as conn:
        found = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
            )
        ).first()
    return found is not None


def test_an_invitation_by_handle_reaches_the_person_in_their_inbox(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna", trust="guest", role="reviewer", note="The web side.")
    assert made.status_code == 201, made.text
    body = made.json()
    with migrated.connect() as conn:
        shown = conn.execute(select(t.human.c.display_name).where(t.human.c.id == anna.id))
        display_name = shown.scalar_one()
    assert body["handle"] == "anna" and body["address"] is None
    assert body["invitee"] == {"handle": "anna", "display_name": display_name}
    assert "url" not in body  # answered in the inbox, never by link
    [pending] = requests_of(anna)
    assert pending["personal"] is True and pending["class"] == "consent"
    assert "reviewer" in pending["title"] and "guest" in pending["title"]
    row = row_of(migrated, body["id"])
    assert (row.invitee_id, row.request_id) == (anna.id, pending["id"])
    created = kinds(migrated)[-1]
    assert created.kind == "invitation_created"
    assert created.payload["handle_bound"] is True and created.payload["address_bound"] is False
    assert "anna" not in str(created.payload)
    # nobody but the person answers it
    stranger = flow.human(make_client, migrated, "stranger")
    assert answer(stranger, pending["id"], "go").status_code == 404
    # a replay of the same issue answers the same item
    listed = owner.get(PATH).json()["items"][0]
    assert listed["handle"] == "anna" and listed["declined_at"] is None


def test_go_makes_the_person_a_member_with_the_invited_trust_and_role(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna", trust="guest", role="reviewer").json()
    [pending] = requests_of(anna)
    answered = answer(anna, pending["id"], "go")
    assert answered.status_code == 200, answered.text
    with migrated.connect() as conn:
        seat = conn.execute(
            select(t.membership.c.trust, t.membership.c.role).where(
                t.membership.c.human_id == anna.id
            )
        ).one()
    assert tuple(seat) == ("guest", "reviewer")
    row = row_of(migrated, made["id"])
    assert row.used_by == anna.id and row.used_at is not None
    assert [e.kind for e in kinds(migrated)][-1] == "invitation_used"
    assert answer(anna, pending["id"], "go").status_code == 409  # answered already


@pytest.mark.parametrize("how", ["email_link", "email_code"])
def test_a_go_from_a_session_fresh_from_the_mailbox_accepts_nothing(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    """§3.4 "By handle": a `go` accepts with the same checks as the token's accept, good
    standing (§2.6.5) among them; refused, the request stays open and nothing changes."""
    two = ada_by_mail(make_client, migrated, monkeypatch, how)
    made = invite(owner, "ada")
    assert made.status_code == 201, made.text
    [pending] = requests_of(two.by_mail)
    refused = answer(two.by_mail, pending["id"], "go")
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "forbidden"
    assert reason(refused) == "not_in_good_standing"
    assert request_status(migrated, pending["id"]) == "open"
    assert not is_member(migrated, two.id)
    row = row_of(migrated, made.json()["id"])
    assert (row.used_at, row.voided_at, row.declined_at) == (None, None, None)
    assert [e.kind for e in kinds(migrated)] == ["invitation_created"]
    # "This was me" from her password session: the same session's go now accepts.
    confirmed = two.confirm_from_password()
    assert confirmed.status_code == 200, confirmed.text
    joined = answer(two.by_mail, pending["id"], "go")
    assert joined.status_code == 200, joined.text
    assert is_member(migrated, two.id)


def test_a_go_from_a_device_code_session_accepts_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    guest = by_device_code(make_client, migrated, "guest")
    made = invite(owner, "guest")
    assert made.status_code == 201, made.text
    [pending] = requests_of(guest.phone)
    refused = answer(guest.phone, pending["id"], "go")
    assert (refused.status_code, reason(refused)) == (403, "not_in_good_standing")
    assert request_status(migrated, pending["id"]) == "open"
    assert not is_member(migrated, guest.desk.id)
    assert [e.kind for e in kinds(migrated)] == ["invitation_created"]
    assert guest.confirm_from_desk().status_code == 200
    joined = answer(guest.phone, pending["id"], "go")
    assert joined.status_code == 200, joined.text
    assert is_member(migrated, guest.desk.id)


@pytest.mark.parametrize("way", sorted(STANDING))
def test_a_go_from_every_way_into_good_standing_accepts(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    two = ada_by_mail(make_client, migrated, monkeypatch, "email_code")
    two.mail_session(**STANDING[way])
    assert invite(owner, "ada").status_code == 201
    [pending] = requests_of(two.by_mail)
    joined = answer(two.by_mail, pending["id"], "go")
    assert joined.status_code == 200, joined.text
    assert is_member(migrated, two.id)


def test_a_no_from_a_session_not_in_good_standing_still_declines(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Declining grants nothing, so it needs no standing."""
    two = ada_by_mail(make_client, migrated, monkeypatch, "email_link")
    made = invite(owner, "ada").json()
    [pending] = requests_of(two.by_mail)
    assert answer(two.by_mail, pending["id"], "no").status_code == 200
    assert row_of(migrated, made["id"]).declined_at is not None
    assert not is_member(migrated, two.id)


def test_go_writes_the_membership_and_its_events_as_an_accept_by_token_does(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`go` makes the answerer a member in their own name: the membership's `changed_via` and
    the `invitation_used` and `member_joined` events carry the caller's session and `via`,
    as an accept by token does (#1570 review)."""
    anna = flow.human(make_client, migrated, "anna")
    ben = flow.human(make_client, migrated, "ben")
    invite(owner, "anna")
    [pending] = requests_of(anna)
    assert answer(anna, pending["id"], "go").status_code == 200
    assert accept(ben, token_of(issue(owner))).status_code == 201

    def written(human_id: str) -> list[Any]:
        with migrated.connect() as conn:
            seat = conn.execute(
                select(t.membership.c.id, t.membership.c.changed_via).where(
                    t.membership.c.human_id == human_id
                )
            ).one()
            found = conn.execute(
                select(t.event.c.kind, t.event.c.actor_via, t.event.c.actor_session_id)
                .where(
                    t.event.c.actor_membership == seat.id,
                    t.event.c.kind.in_(("invitation_used", "member_joined")),
                )
                .order_by(t.event.c.seq)
            ).all()
        assert found, human_id
        return [seat.changed_via, [(kind, via, sid is not None) for kind, via, sid in found]]

    by_go, by_token = written(anna.id), written(ben.id)
    assert by_go == by_token
    assert by_go[0] is not None


@pytest.mark.parametrize("way", ["no", "withdraw"])
def test_no_and_the_persons_own_withdrawal_decline_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, way: str
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna").json()
    [pending] = requests_of(anna)
    if way == "no":
        done = answer(anna, pending["id"], "no")
    else:
        done = anna.post(f"/requests/{pending['id']}/withdraw", {})
    assert done.status_code == 200, done.text
    row = row_of(migrated, made["id"])
    assert row.declined_at is not None and row.used_at is None
    assert not is_member(migrated, anna.id)
    declined = kinds(migrated)[-1]
    assert declined.kind == "invitation_declined"
    assert f"member:{owner.id}" in declined.audience
    assert declined.payload["handle_bound"] is True
    assert owner.get(PATH).json()["items"][0]["declined_at"] is not None
    # declined is an end, and the inviter has invited her once (§3.4, "Once")
    again = invite(owner, "anna")
    assert (again.status_code, reason(again)) == (403, "already_invited"), again.text


def test_every_handle_but_an_active_persons_is_refused_and_nothing_is_stored(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    for handle in ("pending-one", "suspended-one", "deleted-one", "member-one", "invited-one"):
        flow.human(make_client, migrated, handle)
    with migrated.begin() as conn:
        human = t.human.c
        conn.execute(
            update(t.human).where(human.handle == "pending-one").values(account_status="pending")
        )
        conn.execute(
            update(t.human).where(human.handle == "suspended-one").values(suspended_at=clock.now())
        )
        conn.execute(
            update(t.human).where(human.handle == "deleted-one").values(deleted_at=clock.now())
        )
        member_id = conn.execute(select(human.id).where(human.handle == "member-one")).scalar_one()
    factory.membership(migrated, project_id(migrated), "member", human_id=member_id)
    make_org(owner)  # oz-team
    assert invite(owner, "invited-one").status_code == 201
    with migrated.connect() as conn:
        before = conn.execute(select(func.count()).select_from(t.invitation)).scalar_one()
        requests_before = conn.execute(select(func.count()).select_from(t.request)).scalar_one()
    cases = {
        "nobody-here": "unknown",
        "pending-one": "unknown",
        "suspended-one": "unknown",
        "deleted-one": "unknown",
        "oz-team": "not_a_person",
        "member-one": "member",
        "maintainer": "member",
        "invited-one": "invited",
        "Not_A_Handle": "format",
    }
    for handle, expected in cases.items():
        refused = invite(owner, handle)
        assert refused.status_code == 400, (handle, refused.text)
        assert refused.json()["error"]["details"]["fields"] == {"handle": expected}, handle
    both = owner.post(PATH, {"handle": "anna", "address": "anna@example.org"})
    assert both.status_code == 400
    assert both.json()["error"]["details"]["fields"]["handle"] == "with_address"
    with migrated.connect() as conn:
        assert conn.execute(select(func.count()).select_from(t.invitation)).scalar_one() == before
        after = conn.execute(select(func.count()).select_from(t.request)).scalar_one()
    assert after == requests_before


def test_an_agents_bare_handle_names_nobody(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An agent's handle is unique within its owner's profiles only (§6.24): bare, it is no
    owner's handle, and `GET /people` answers `not_found` for it."""
    agent = factory.agent(migrated, project_id(migrated), owner.id)
    with migrated.connect() as conn:
        handle = conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == agent.agent_id)
        ).scalar_one()
    refused = invite(owner, handle)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"handle": "unknown"}


def test_a_person_whose_profile_shows_the_inviter_nothing_can_be_invited(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Handles are public (§6.29, as a contact is added): an approved, active person qualifies
    without a shared project or a public page, and a live organisation, seen or not, is
    `not_a_person` (#1570 review, the lead's call)."""
    flow.human(make_client, migrated, "hidden")
    other = flow.human(make_client, migrated, "other-owner")
    make_org(other, "their-team", "Their Team")
    assert owner.get("/people/hidden").status_code == 404
    made = invite(owner, "hidden")
    assert made.status_code == 201, made.text
    refused = invite(owner, "their-team")
    assert refused.json()["error"]["details"]["fields"] == {"handle": "not_a_person"}


def test_a_deleted_organisations_handle_is_answered_as_nobody(
    owner: flow.Human, migrated: Engine
) -> None:
    make_org(owner, "old-team", "Old Team")
    with migrated.begin() as conn:
        conn.execute(
            update(t.org).where(t.org.c.handle == "old-team").values(deleted_at=clock.now())
        )
    assert owner.get("/people/old-team").status_code == 404
    refused = invite(owner, "old-team")
    assert refused.status_code == 400, refused.text
    assert refused.json() == invite(owner, "nobody-here").json()


def test_a_refused_handle_counts_against_the_projects_rate(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Probing handles costs what issuing does: every refused handle is an attempt against
    `PER_PROJECT`, counted before the handle is looked at (#1570 review)."""
    flow.human(make_client, migrated, "anna")
    for n in range(invitations.PER_PROJECT.limit):
        refused = invite(owner, f"nobody-{n}")
        assert refused.status_code == 400, refused.text
    limited = invite(owner, "anna")
    assert limited.status_code == 429, limited.text
    with migrated.connect() as conn:
        assert conn.execute(select(func.count()).select_from(t.invitation)).scalar_one() == 0


def test_an_alias_binds_the_account_and_the_list_shows_the_handle_as_it_is_now(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.handle_alias).values(
                human_id=anna.id, scope="human", handle="anna-old", created_at=clock.now()
            )
        )
    made = invite(owner, "anna-old")
    assert made.status_code == 201, made.text
    assert made.json()["handle"] == "anna" and made.json()["invitee"]["handle"] == "anna"
    with migrated.begin() as conn:  # renamed after issue
        conn.execute(update(t.human).where(t.human.c.id == anna.id).values(handle="anna-new"))
    assert owner.get(PATH).json()["items"][0]["handle"] == "anna-new"
    [pending] = requests_of(anna)
    assert answer(anna, pending["id"], "go").status_code == 200  # the rename keeps it


def test_a_declined_invitation_is_no_open_one_for_its_role_or_a_maintenance_shift(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A `no` ends the invitation: it no longer keeps a custom role in use (§2.3
    `role_in_use`), and a maintenance window does not move its `expires_at` (§16.12)
    (#1570 review)."""
    from maity_hub import maintenance
    from tests.test_project_roles import LEGAL
    from tests.test_project_roles import put as put_roles

    assert put_roles(owner, [LEGAL]).status_code == 200
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna", role="legal").json()
    [pending] = requests_of(anna)
    assert answer(anna, pending["id"], "no").status_code == 200
    before = row_of(migrated, made["id"]).expires_at
    with events.transaction(migrated) as conn:
        maintenance.shift(conn, clock.now() - timedelta(hours=1), before)
    assert row_of(migrated, made["id"]).expires_at == before
    removed = put_roles(owner, [])
    assert removed.status_code == 200, removed.text


ORG_INVITATIONS = "/orgs/oz-team/members/invitations"
LIMIT = invitations.OPEN_INVITATIONS_PER_INVITEE


@dataclass
class Issuer:
    """A human owning a project of their own; `path` is its invitations."""

    human: flow.Human
    path: str

    def invite(self, handle: str, **body: Any) -> Any:
        return self.human.post(self.path, {"handle": handle, **body})


def issuers(
    make_client: ClientFactory, engine: Engine, n: int, prefix: str = "issuer"
) -> list[Issuer]:
    """`n` issuers: one project holds at most one open invitation per person (`invited`),
    so filling a person's count takes as many projects."""
    from maity_hub.routes.auth import LOGIN_BY_ADDRESS

    found = []
    for k in range(n):
        LOGIN_BY_ADDRESS.reset()  # every test client signs in from the same address
        human = flow.human(make_client, engine, f"{prefix}-{k}")
        flow.project(human, "work")
        found.append(Issuer(human, f"/projects/{prefix}-{k}/work/invitations"))
    return found


def fill(by: list[Issuer], handle: str, **body: Any) -> list[dict[str, Any]]:
    """One open invitation to `handle` from each of `by`."""
    made = []
    for issuer in by:
        got = issuer.invite(handle, **body)
        assert got.status_code == 201, got.text
        made.append(got.json())
    return made


def retry_after(response: Any) -> int:
    assert response.status_code == 429, response.text
    return int(response.headers["Retry-After"])


def test_ten_open_invitations_to_one_person_and_the_eleventh_waits_for_the_first_expiry(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: the count is of the person's open invitations, whoever issued them. Over it,
    `Retry-After` is the time until the first of them expires."""
    flow.human(make_client, migrated, "anna")
    by = issuers(make_client, migrated, LIMIT)
    fill(by[:1], "anna", ttl_seconds=3600)
    fill(by[1:], "anna")
    wait = retry_after(invite(owner, "anna"))
    assert 3600 - 60 < wait <= 3600


def test_retry_after_is_at_most_a_day_when_the_first_expiry_is_further(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: a decline can free a place long before the first expiry, which can be a week
    away; a client is told to ask again a day later at most."""
    flow.human(make_client, migrated, "anna")
    fill(issuers(make_client, migrated, LIMIT), "anna", ttl_seconds=invitations.TTL_MAX)
    assert retry_after(invite(owner, "anna")) == invitations.INVITEE_WAIT_MAX == 86_400


def test_another_projects_revoked_invitations_leave_the_person_reachable(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: a project that issues, revokes and tries again up to its own hourly limit holds
    no place in the person's count; this project and an organisation still reach the person.
    Its inviter invites her by handle once: the tries after the first are `already_invited`,
    and each counts against the project's rate all the same."""
    make_org(owner)
    anna = flow.human(make_client, migrated, "anna")
    [other] = issuers(make_client, migrated, 1, "other")
    made = other.invite("anna")
    assert made.status_code == 201, made.text
    assert other.human.delete(f"{other.path}/{made.json()['id']}").status_code == 200
    for _ in range(invitations.PER_PROJECT.limit - 1):
        again = other.invite("anna")
        assert (again.status_code, reason(again)) == (403, "already_invited"), again.text
    assert other.invite("anna").status_code == 429  # its own hourly limit, not the person's
    mine = invite(owner, "anna")
    assert mine.status_code == 201, mine.text
    assert owner.post(ORG_INVITATIONS, {"handle": "anna", "role": "member"}).status_code == 202
    assert len(requests_of(anna)) == 2  # both reached her


def _close(
    how: str, engine: Engine, issuer: Issuer, anna: flow.Human, made: dict[str, Any]
) -> None:
    if how == "revoked":
        assert issuer.human.delete(f"{issuer.path}/{made['id']}").status_code == 200
    elif how in ("declined", "accepted"):
        [pending] = [
            r for r in requests_of(anna) if r["id"] == row_of(engine, made["id"]).request_id
        ]
        assert answer(anna, pending["id"], "no" if how == "declined" else "go").status_code == 200
    elif how == "expired":  # before the sweep has run: the row is still untouched
        start = clock.now()
        clock.set_source(lambda: start + timedelta(seconds=61))
        assert invitations.state(row_of(engine, made["id"])) == "expired"
        assert row_of(engine, made["id"]).voided_at is None
    else:
        row = row_of(engine, made["id"])
        with events.transaction(engine) as conn:
            invitations.void(conn, row, None, "issuer")


@pytest.mark.parametrize("how", ["revoked", "declined", "accepted", "expired", "voided"])
def test_every_way_an_invitation_closes_frees_its_place(
    how: str, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: an invitation counts only while it is open, however it closes; an expired one
    from its `expires_at`, before the sweep ends it."""
    anna = flow.human(make_client, migrated, "anna")
    by = issuers(make_client, migrated, LIMIT + 1)
    [first] = fill(by[:1], "anna", ttl_seconds=60)
    fill(by[1:LIMIT], "anna")
    retry_after(invite(owner, "anna"))
    _close(how, migrated, by[0], anna, first)
    made = invite(owner, "anna")
    assert made.status_code == 201, made.text
    retry_after(by[LIMIT].invite("anna"))  # one place, and it is taken again


def test_one_count_with_the_organisations_invitations_to_the_person(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4, §6.26: a project's open invitations by handle and an organisation's that reached
    the person as a request share the person's count. Over it a project's issue is 429; an
    organisation's gets the same 202 and files no request, since a 429 would tell an active
    person from every other name. An organisation's invitation that filed no request never
    counts."""
    make_org(owner)
    anna = flow.human(make_client, migrated, "anna")
    bob = flow.human(make_client, migrated, "bob")
    by = issuers(make_client, migrated, LIMIT)
    # anna: all but one by projects, the last by the organisation; a project is refused
    fill(by[:-1], "anna")
    by_org = owner.post(ORG_INVITATIONS, {"handle": "anna", "role": "member"})
    assert by_org.status_code == 202, by_org.text
    assert len(requests_of(anna)) == LIMIT  # it counted: it reached her
    retry_after(invite(owner, "anna"))
    # bob: projects fill the count; the organisation's answer is the same, no request
    made = fill(by, "bob")
    quiet = owner.post(ORG_INVITATIONS, {"handle": "bob", "role": "member"})
    nobody = owner.post(ORG_INVITATIONS, {"handle": "nobody-here", "role": "member"})
    assert (quiet.status_code, nobody.status_code) == (202, 202), quiet.text
    assert set(quiet.json()) == set(nobody.json())
    assert len(requests_of(bob)) == LIMIT
    with migrated.connect() as conn:
        filed = conn.execute(
            select(t.org_invitation.c.request_id).where(t.org_invitation.c.handle == "bob")
        ).scalar_one()
    assert filed is None
    # the organisation's open invitation without a request holds no place of bob's
    assert by[0].human.delete(f"{by[0].path}/{made[0]['id']}").status_code == 200
    assert invite(owner, "bob").status_code == 201
    [extra] = issuers(make_client, migrated, 1, "extra")  # by[0] invited bob once already
    retry_after(extra.invite("bob"))


def test_throwaway_issuers_hold_the_count_until_the_person_declines_or_the_first_expires(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: ten issuers made for the purpose can fill a person's count. The person sees
    every one of them in the inbox and frees a place by declining one; without that, nothing
    frees before the first of them expires, which is when `Retry-After` says."""
    anna = flow.human(make_client, migrated, "anna")
    [bea] = issuers(make_client, migrated, 1, "bea")
    throwaway = issuers(make_client, migrated, LIMIT, "throwaway")
    fill(throwaway[:1], "anna", ttl_seconds=7200)
    *_, last = fill(throwaway[1:], "anna")
    start = clock.now()
    clock.set_source(lambda: start)
    retry_after(invite(owner, "anna"))
    inbox = requests_of(anna)
    assert len(inbox) == LIMIT and all(r["personal"] for r in inbox)
    # the person declines one: the real issuer gets through, and the count is full again
    assert answer(anna, row_of(migrated, last["id"]).request_id, "no").status_code == 200
    assert invite(owner, "anna").status_code == 201
    wait = retry_after(bea.invite("anna"))
    assert 7200 - 60 < wait <= 7200
    # nothing frees on its own before the first expiry, and it does when `Retry-After` says
    clock.set_source(lambda: start + timedelta(seconds=wait - 120))
    retry_after(bea.invite("anna"))
    clock.set_source(lambda: start + timedelta(seconds=wait))
    made = bea.invite("anna")
    assert made.status_code == 201, made.text


def freeze(at: datetime | None = None) -> datetime:
    """Stop the clock at `at`, by default the next whole second, and return it."""
    if at is None:
        at = (clock.now() + timedelta(seconds=1)).replace(microsecond=0)
    clock.set_source(lambda: at)
    return at


@pytest.mark.parametrize(
    ("ttl", "later", "expected"),
    [
        (3600, 0.0, 3600),  # exactly N seconds away: N, not N + 1
        (3600, 0.5, 3600),  # N - 0.5 seconds away: N
        (60, 59.75, 1),  # less than a second away: 1
        (invitations.TTL_MAX, 0.0, invitations.INVITEE_WAIT_MAX),  # beyond a day: the cap
    ],
)
def test_retry_after_is_the_exact_wait_until_the_first_expiry(
    ttl: int,
    later: float,
    expected: int,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§3.4: `Retry-After` is the seconds until the first open invitation expires, rounded
    up, at least 1 and at most a day; an issue exactly that much later gets through."""
    flow.human(make_client, migrated, "anna")
    by = issuers(make_client, migrated, LIMIT)
    start = freeze()
    fill(by[:1], "anna", ttl_seconds=ttl)
    fill(by[1:], "anna", ttl_seconds=invitations.TTL_MAX)
    asked = freeze(start + timedelta(seconds=later))
    wait = retry_after(invite(owner, "anna"))
    assert wait == expected
    if expected == invitations.INVITEE_WAIT_MAX:
        return
    freeze(asked + timedelta(seconds=wait - 1))
    retry_after(invite(owner, "anna"))
    freeze(asked + timedelta(seconds=wait))
    made = invite(owner, "anna")
    assert made.status_code == 201, made.text


def org_invite(by: flow.Human, handle: str) -> dict[str, Any]:
    made = by.post(ORG_INVITATIONS, {"handle": handle, "role": "member"})
    assert made.status_code == 202, made.text
    body: dict[str, Any] = made.json()
    return body


def org_row(engine: Engine, invitation_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.org_invitation).where(t.org_invitation.c.id == invitation_id)
        ).one()


def org_expires(engine: Engine, invitation_id: str, at: datetime) -> None:
    """Move an organisation's invitation's expiry, as the lifetime of 14 days cannot be
    waited out with live sessions."""
    with engine.begin() as conn:
        conn.execute(
            update(t.org_invitation)
            .where(t.org_invitation.c.id == invitation_id)
            .values(expires_at=at)
        )


@pytest.mark.parametrize("how", ["revoked", "declined", "accepted", "expired"])
def test_every_way_an_organisations_invitation_closes_frees_its_place(
    how: str, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4, §6.26: an organisation's invitation counts only while it is open; revoked,
    declined or accepted it frees its place, and so does its expiry before the sweep ends
    it."""
    make_org(owner)
    anna = flow.human(make_client, migrated, "anna")
    by = issuers(make_client, migrated, LIMIT)
    fill(by[: LIMIT - 1], "anna")
    made = org_invite(owner, "anna")
    retry_after(invite(owner, "anna"))
    if how == "revoked":
        gone = owner.delete(f"{ORG_INVITATIONS}/{made['id']}")
        assert gone.status_code == 204, gone.text
    elif how in ("declined", "accepted"):
        request_id = org_row(migrated, made["id"]).request_id
        reply = "no" if how == "declined" else "go"
        assert answer(anna, request_id, reply).status_code == 200
    else:
        start = freeze()
        org_expires(migrated, made["id"], start + timedelta(seconds=60))
        freeze(start + timedelta(seconds=60))
        row = org_row(migrated, made["id"])
        assert row.live is True and request_status(migrated, row.request_id) == "open"
    mine = invite(owner, "anna")
    assert mine.status_code == 201, mine.text
    retry_after(by[LIMIT - 1].invite("anna"))  # one place, and it is taken again


def test_a_superseded_organisations_invitation_frees_its_place(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.26: the person accepts an organisation's invitation to one of their names; the
    one to their other name is superseded, and both places free."""
    make_org(owner)
    anna = flow.human(make_client, migrated, "anna")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.handle_alias).values(
                human_id=anna.id, scope="human", handle="anna-old", created_at=clock.now()
            )
        )
    by = issuers(make_client, migrated, LIMIT)
    fill(by[: LIMIT - 2], "anna")
    accepted = org_invite(owner, "anna")
    superseded = org_invite(owner, "anna-old")
    retry_after(invite(owner, "anna"))
    request_id = org_row(migrated, accepted["id"]).request_id
    assert answer(anna, request_id, "go").status_code == 200
    assert org_row(migrated, superseded["id"]).closed_by == "superseded"
    mine = invite(owner, "anna")
    assert mine.status_code == 201, mine.text
    made = by[LIMIT - 2].invite("anna")
    assert made.status_code == 201, made.text
    retry_after(by[LIMIT - 1].invite("anna"))


@pytest.mark.parametrize(
    ("expires_in", "expected"),
    [(1800, 1800), (2 * 86_400, invitations.INVITEE_WAIT_MAX)],
)
def test_an_organisations_invitation_expiring_first_names_the_wait(
    expires_in: int,
    expected: int,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§3.4: when an organisation's invitation is the first of the person's open ones to
    expire, `Retry-After` is the time until it does, at most a day."""
    make_org(owner)
    flow.human(make_client, migrated, "anna")
    by = issuers(make_client, migrated, LIMIT - 1)
    start = freeze()
    fill(by, "anna", ttl_seconds=invitations.TTL_MAX)
    made = org_invite(owner, "anna")
    org_expires(migrated, made["id"], start + timedelta(seconds=expires_in))
    assert retry_after(invite(owner, "anna")) == expected


def test_open_invitations_moved_by_a_maintenance_window_still_count(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§16.12: a maintenance window moves the expiry of open invitations, a project's and an
    organisation's; past their usual lifetime they are still open, and still counted: a
    project's issue gets 429, an organisation's the same 202 with no request filed."""
    from maity_hub import maintenance

    make_org(owner)
    make_org(owner, "oz-two", "OZ Two")
    anna = flow.human(make_client, migrated, "anna")
    by = issuers(make_client, migrated, LIMIT - 1)
    start = freeze()
    fill(by, "anna", ttl_seconds=invitations.TTL_MAX)
    org_invite(owner, "anna")
    with events.transaction(migrated) as conn:
        maintenance.shift(conn, start, start + timedelta(days=14))
    # past a project's lifetime of 7 days; the owner's session is used, so it stays live
    freeze(start + timedelta(days=7, hours=1))
    assert retry_after(invite(owner, "anna")) == invitations.INVITEE_WAIT_MAX
    assert len(requests_of(anna)) == LIMIT
    # past an organisation's lifetime of 14 days too
    freeze(start + timedelta(days=14, hours=1))
    assert retry_after(invite(owner, "anna")) == invitations.INVITEE_WAIT_MAX
    quiet = owner.post("/orgs/oz-two/members/invitations", {"handle": "anna", "role": "member"})
    assert quiet.status_code == 202, quiet.text
    assert org_row(migrated, quiet.json()["id"]).request_id is None
    assert len(requests_of(anna)) == LIMIT


def test_two_issuers_racing_for_the_last_place_leave_ten_open(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The count is taken under the person's row lock: a second issue waits for the first,
    then reads its invitation and is refused."""
    from maity_hub.codes import digest
    from tests.concurrency import finished, race, waiting

    anna = flow.human(make_client, migrated, "anna")
    by = issuers(make_client, migrated, LIMIT + 1)
    fill(by[: LIMIT - 1], "anna")
    with migrated.connect() as conn:
        last = conn.execute(
            select(t.project.c.id).where(t.project.c.owner_id == by[-1].human.id)
        ).scalar_one()
    with race(migrated) as r:
        first = r.first
        assert invitations.invitee_wait(first, anna.id) is None  # holds anna's row lock
        now = clock.now()
        first.execute(
            insert(t.invitation).values(
                id="inv-race",
                project_id=last,
                role="member",
                trust="member",
                token_hash=digest("race-token"),
                created_by=by[-1].human.id,
                created_at=now,
                expires_at=now + timedelta(days=1),
                handle="anna",
                invitee_id=anna.id,
            )
        )
        step = r.run(r.second, lambda: by[-2].invite("anna"))
        assert waiting(step)  # on anna's row lock
        first.commit()
        refused = finished(step)
    assert retry_after(refused) > 0
    with migrated.connect() as conn:
        rows = conn.execute(select(t.invitation).where(t.invitation.c.invitee_id == anna.id)).all()
    assert sum(1 for row in rows if invitations.state(row) == "open") == LIMIT


SECOND = "/projects/maintainer/second/invitations"


def follow(who: flow.Human, handle: str) -> None:
    from tests.test_contacts import put

    assert put(who, handle).status_code == 204


def counts(engine: Engine) -> tuple[int, int, int]:
    """The invitations, the requests and the records of "once"."""
    with engine.connect() as conn:
        return tuple(  # type: ignore[return-value]
            conn.execute(select(func.count()).select_from(table)).scalar_one()
            for table in (t.invitation, t.request, t.invitation_once)
        )


def once_of(engine: Engine) -> set[tuple[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(select(t.invitation_once)).all()
    return {(row.inviter_id, row.invitee_id) for row in rows}


def _end_first(
    how: str, engine: Engine, owner: flow.Human, anna: flow.Human, made: dict[str, Any]
) -> None:
    """End `made` the way `how` names; `open` and `accepted` leave it open or the person a
    member."""
    request_id = row_of(engine, made["id"]).request_id
    if how in ("declined", "accepted", "left"):
        reply = "no" if how == "declined" else "go"
        assert answer(anna, request_id, reply).status_code == 200
    if how == "left":
        gone = owner.delete(f"/projects/maintainer/maity/members/{anna.id}")
        assert gone.status_code == 200, gone.text
    elif how == "revoked":
        assert owner.delete(f"{PATH}/{made['id']}").status_code == 200
    elif how == "voided":
        row = row_of(engine, made["id"])
        with events.transaction(engine) as conn:
            invitations.void(conn, row, None, "issuer")
    elif how == "expired":
        start = clock.now()
        clock.set_source(lambda: start + timedelta(seconds=61))


@pytest.mark.parametrize(
    ("how", "here"),
    [
        ("open", "invited"),  # the handle's checks come first in the same project
        ("accepted", "member"),
        ("declined", "already_invited"),
        ("revoked", "already_invited"),
        ("voided", "already_invited"),
        ("expired", "already_invited"),
        ("left", "already_invited"),
    ],
)
def test_once_refuses_a_second_invitation_by_handle_whatever_became_of_the_first(
    how: str, here: str, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4, "Once": an inviter invites a person by handle once, across every project. A
    further one is `forbidden`, `already_invited`, the same answer however the first ended;
    within its own project an open one still answers `invited` and a member `member`. Nothing
    is created, and another inviter still reaches the person."""
    anna = flow.human(make_client, migrated, "anna")
    flow.project(owner, "second")
    made = invite(owner, "anna", ttl_seconds=60).json()
    assert once_of(migrated) == {(owner.id, anna.id)}
    _end_first(how, migrated, owner, anna, made)
    before = counts(migrated)
    same = invite(owner, "anna")
    if here == "already_invited":
        assert (same.status_code, reason(same)) == (403, "already_invited"), same.text
        assert same.json()["error"]["code"] == "forbidden"
        assert "follow" in same.json()["error"]["message"]
    else:
        assert same.status_code == 400, same.text
        assert same.json()["error"]["details"]["fields"] == {"handle": here}
    elsewhere = owner.post(SECOND, {"handle": "anna"})
    assert (elsewhere.status_code, reason(elsewhere)) == (403, "already_invited"), elsewhere.text
    assert counts(migrated) == before
    [bea] = issuers(make_client, migrated, 1, "bea")
    assert bea.invite("anna").status_code == 201


def test_once_holds_for_an_invitation_from_before_it_through_the_backfill(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The lead's ruling Q3: an invitation by handle issued before "once" counts for it. The
    migration records the pair from the stored invitation, so the next one is refused."""
    import importlib.util
    from importlib.resources import files

    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna").json()
    assert owner.delete(f"{PATH}/{made['id']}").status_code == 200
    with migrated.begin() as conn:  # as it stood before the revision
        conn.execute(t.invitation_once.delete())
    assert once_of(migrated) == set()
    path = files("maity_hub") / "migrations" / "versions" / "20261230120000_invitation_once.py"
    spec = importlib.util.spec_from_file_location("m_once", str(path))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with migrated.begin() as conn:
        module.backfill(conn)
    assert once_of(migrated) == {(owner.id, anna.id)}
    refused = invite(owner, "anna")
    assert (refused.status_code, reason(refused)) == (403, "already_invited"), refused.text


def test_a_person_who_follows_the_inviter_is_invited_past_once_and_the_ten(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4, §6.29: when the person follows the inviter at the issue, the invitation is past
    "once" and the ten, is stored `exempt`, and still counts for "once": after the person
    unfollows, the inviter's next invitation by handle is `already_invited`."""
    anna = flow.human(make_client, migrated, "anna")
    fill(issuers(make_client, migrated, LIMIT), "anna")
    retry_after(invite(owner, "anna"))  # a stranger to her: over the ten
    follow(anna, "maintainer")
    first = invite(owner, "anna")
    assert first.status_code == 201, first.text
    assert row_of(migrated, first.json()["id"]).exempt is True
    assert "exempt" not in first.json()  # the flag is the hub's, not the answer's
    request_id = row_of(migrated, first.json()["id"]).request_id
    assert answer(anna, request_id, "no").status_code == 200
    again = invite(owner, "anna")  # past "once" too
    assert again.status_code == 201, again.text
    assert row_of(migrated, again.json()["id"]).exempt is True
    assert once_of(migrated) >= {(owner.id, anna.id)}
    assert owner.delete(f"{PATH}/{again.json()['id']}").status_code == 200
    from tests.test_contacts import remove

    assert remove(anna, "maintainer").status_code == 204
    refused = invite(owner, "anna")
    assert (refused.status_code, reason(refused)) == (403, "already_invited"), refused.text


def test_an_exempt_invitation_takes_no_place_among_the_ten(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: an invitation to a person who follows its inviter takes no place among the ten,
    a project's and an organisation's alike; a stranger's still does."""
    make_org(owner)
    anna = flow.human(make_client, migrated, "anna")
    follow(anna, "maintainer")
    mine = invite(owner, "anna")
    assert mine.status_code == 201, mine.text
    by_org = org_invite(owner, "anna")
    assert org_row(migrated, by_org["id"]).exempt is True
    by = issuers(make_client, migrated, LIMIT + 1)
    made = fill(by[:LIMIT], "anna")  # ten strangers' invitations fit beside the two
    for found in made:
        assert row_of(migrated, found["id"]).exempt is False
    assert len(requests_of(anna)) == LIMIT + 2
    retry_after(by[LIMIT].invite("anna"))
    with migrated.connect() as conn:
        assert invitations.invitee_wait(conn, anna.id) is not None


def test_an_organisations_invitation_reaches_a_follower_past_the_ten(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.26: an organisation's invitation from a human the invited human follows is past the
    ten: its request is filed although ten open invitations hold the person's count, with the
    same `202`. "Once" is a project's rule alone: the organisation invites again after a
    revocation, and the project's invitation from the same inviter is unaffected by it."""
    make_org(owner)
    anna = flow.human(make_client, migrated, "anna")
    fill(issuers(make_client, migrated, LIMIT), "anna")
    quiet = org_invite(owner, "anna")  # a stranger: no request over the ten
    assert org_row(migrated, quiet["id"]).request_id is None
    assert org_row(migrated, quiet["id"]).exempt is False
    assert owner.delete(f"{ORG_INVITATIONS}/{quiet['id']}").status_code == 204
    follow(anna, "maintainer")
    made = org_invite(owner, "anna")
    assert set(made) == set(quiet)
    row = org_row(migrated, made["id"])
    assert row.exempt is True and request_status(migrated, row.request_id) == "open"
    assert owner.delete(f"{ORG_INVITATIONS}/{made['id']}").status_code == 204
    again = org_invite(owner, "anna")
    assert org_row(migrated, again["id"]).request_id is not None
    assert (owner.id, anna.id) not in once_of(migrated)  # an organisation's records nothing
    assert invite(owner, "anna").status_code == 201


def test_an_invitation_by_address_meets_neither_once_nor_the_exemption(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: "An invitation by address neither counts nor is refused here": the same address
    gets a second link, nothing is recorded for "once", the row is never exempt, and a later
    invitation by handle to the person behind the address still gets through."""
    anna = flow.human(make_client, migrated, "anna")
    follow(anna, "maintainer")  # following changes nothing for a link
    links = [issue(owner, address="anna@example.org") for _ in range(2)]
    for link in links:
        assert link["address"] == "anna@example.org"
        assert row_of(migrated, link["id"]).exempt is False
    assert once_of(migrated) == set()
    by_handle = invite(owner, "anna")
    assert by_handle.status_code == 201, by_handle.text
    assert once_of(migrated) == {(owner.id, anna.id)}


def test_two_issues_from_one_inviter_to_one_person_go_in_turn(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: "once" is read under the person's row lock: a second issue from the same inviter,
    for another project, waits for the first and then reads its record."""
    from tests.concurrency import finished, race, waiting

    anna = flow.human(make_client, migrated, "anna")
    flow.project(owner, "second")
    with race(migrated) as r:
        first = r.first
        assert invitations.person_limits(first, owner.id, anna.id) is False
        invitations.remember_once(first, owner.id, anna.id, clock.now())
        step = r.run(r.second, lambda: owner.post(SECOND, {"handle": "anna"}))
        assert waiting(step)  # on anna's row lock
        first.commit()
        refused = finished(step)
    assert (refused.status_code, reason(refused)) == (403, "already_invited"), refused.text


def test_a_revocation_withdraws_the_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna").json()
    [pending] = requests_of(anna)
    assert owner.delete(f"{PATH}/{made['id']}").status_code == 200
    assert request_status(migrated, pending["id"]) == "withdrawn"
    assert row_of(migrated, made["id"]).declined_at is None  # revoked, not declined
    assert requests_of(anna) == []


def test_an_expired_invitation_by_handle_is_withdrawn_by_the_sweep(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna", ttl_seconds=60).json()
    [pending] = requests_of(anna)
    start = clock.now()
    clock.set_source(lambda: start + timedelta(seconds=61))
    invitations.sweep(migrated)
    assert request_status(migrated, pending["id"]) == "withdrawn"
    row = row_of(migrated, made["id"])
    assert invitations.state(row) == "expired" and row.declined_at is None


def test_a_go_after_the_expiry_withdraws_it_as_expired(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna").json()
    [pending] = requests_of(anna)
    with migrated.begin() as conn:
        conn.execute(update(t.invitation).values(expires_at=clock.now() - timedelta(seconds=1)))
    stale = answer(anna, pending["id"], "go")
    assert stale.status_code == 409, stale.text
    assert request_status(migrated, pending["id"]) == "withdrawn"
    row = row_of(migrated, made["id"])
    assert invitations.state(row) == "expired" and row.declined_at is None
    assert not is_member(migrated, anna.id)


def test_a_go_after_the_issuer_lost_the_authority_voids_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = member(make_client, migrated, "an-admin", "admin")
    anna = flow.human(make_client, migrated, "anna")
    made = invite(admin, "anna").json()
    [pending] = requests_of(anna)
    with migrated.begin() as conn:  # demoted between issue and answer
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == admin.id).values(trust="member")
        )
    void = answer(anna, pending["id"], "go")
    assert (void.status_code, reason(void)) == (403, "invitation_void")
    row = row_of(migrated, made["id"])
    assert row.voided_at is not None and row.void_reason == "issuer"
    assert request_status(migrated, pending["id"]) == "withdrawn"
    assert not is_member(migrated, anna.id)
    voided = kinds(migrated)[-1]
    assert voided.kind == "invitation_voided" and f"member:{admin.id}" in voided.audience


def test_the_invited_persons_deletion_voids_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna").json()
    [pending] = requests_of(anna)
    with events.transaction(migrated) as conn:
        invitations.invitee_deleted(conn, anna.id)
    row = row_of(migrated, made["id"])
    assert row.voided_at is not None and row.void_reason == "invitee"
    assert request_status(migrated, pending["id"]) == "withdrawn"


def test_an_issue_that_waits_for_the_persons_deletion_is_refused(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The issue takes the person's account lock before the project's: a deletion that holds
    it (and has run its one scan of the invitations, `invitee_deleted`) makes the issue wait,
    and after its commit the issue reads the account deleted. Without the lock the issue
    commits an open invitation and request for an account that is gone (#1570 review)."""
    from tests.concurrency import finished, race, waiting

    anna = flow.human(make_client, migrated, "anna")
    with race(migrated) as r:
        deletion = r.first
        account_deletion.lock_account(deletion, anna.id)
        account_deletion.delete_account(deletion, anna.client.app.state.settings, anna.id)  # type: ignore[attr-defined]
        step = r.run(r.second, lambda: invite(owner, "anna"))
        assert waiting(step)  # on anna's account lock
        deletion.commit()
        refused = finished(step)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"handle": "unknown"}
    with migrated.connect() as conn:
        assert conn.execute(select(func.count()).select_from(t.invitation)).scalar_one() == 0
        opened = select(func.count()).select_from(t.request).where(t.request.c.status == "open")
        assert conn.execute(opened).scalar_one() == 0


def test_joining_by_another_invitation_uses_up_the_one_by_handle(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    by_handle = invite(owner, "anna").json()
    [pending] = requests_of(anna)
    link = issue(owner)
    assert accept(anna, token_of(link)).status_code == 201
    row = row_of(migrated, by_handle["id"])
    assert row.used_by == anna.id
    assert request_status(migrated, pending["id"]) == "withdrawn"


def test_an_invitation_by_handle_has_no_page_and_no_accept_by_token(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Its token was never given out; even someone who had it gets the uniform `not_found`."""
    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna").json()
    token = "x" * 22
    with migrated.begin() as conn:
        from maity_hub.codes import digest

        conn.execute(
            update(t.invitation)
            .where(t.invitation.c.id == made["id"])
            .values(token_hash=digest(token))
        )
    assert anna.client.get(f"/api/v1/invitations/{token}").status_code == 404
    assert accept(anna, token).status_code == 404


def test_every_invitation_event_is_for_humans_only() -> None:
    """§3.4: invitations never wake an agent, the decline included."""
    assert set(invitations.KINDS) <= events.HUMANS_ONLY_KINDS


def test_the_downgrade_withdraws_the_open_request_of_an_issued_invitation(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An older hub knows no proposal kind `invitation`: nothing there would close the
    request, and the person's own withdrawal fails. The downgrade withdraws it as the hub's
    `close_request` does, with the person's record, before the link to it goes (#1570
    review)."""
    from maity_hub.db import downgrade
    from tests.test_migrations import _before

    anna = flow.human(make_client, migrated, "anna")
    made = invite(owner, "anna")
    assert made.status_code == 201, made.text
    [pending] = requests_of(anna)
    downgrade(migrated, _before(migrated, "20261109200000_invite_by_handle"))
    with migrated.connect() as conn:
        closed = conn.execute(
            select(
                t.request.c.status,
                t.request.c.withdrawn_at,
                t.request.c.withdraw_reason,
                t.request.c.task_snapshot,
            ).where(t.request.c.id == pending["id"])
        ).one()
        records = conn.execute(
            select(t.account_record.c.type, t.account_record.c.data)
            .where(t.account_record.c.human_id == anna.id)
            .order_by(t.account_record.c.n)
        ).all()
        revoked = conn.execute(
            select(t.invitation.c.revoked_at).where(t.invitation.c.id == made.json()["id"])
        ).scalar_one()
    assert closed.status == "withdrawn" and closed.withdrawn_at is not None
    assert closed.withdraw_reason and "downgraded" in closed.withdraw_reason
    assert closed.task_snapshot is None
    assert records[-1].type == "personal_request_withdrawn"
    assert records[-1].data["request_id"] == pending["id"]
    assert records[-1].data["status"] == "withdrawn"
    assert revoked is not None
