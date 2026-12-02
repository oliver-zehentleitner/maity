"""docs/api.md §16.8 and §6.26: `suspend` on a report about a project of an organisation applies
to the organisation, never to a person."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_orgs import add_member, delete_org, make_org
from tests.test_reports import report
from tests.test_two_factor import Clock
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

PROJECT = "oz-team/shop"


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine, moment: Clock) -> dict[str, Any]:
    """The instance admin `maintainer` (the earliest account); an organisation of `boss` and
    `second` with a project `oz-team/shop`; `pat`, a member of the project, reports it."""
    admin = flow.human(make_client, migrated)
    moment.move(seconds=1)
    boss = flow.human(make_client, migrated, "boss")
    second = flow.human(make_client, migrated, "second")
    org = make_org(boss, "oz-team", "OZ Team")
    add_member(migrated, org["id"], second.id, "owner")
    made = boss.post("/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team"})
    assert made.status_code in (200, 201), made.text
    pat = flow.human(make_client, migrated, "pat")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "member", human_id=pat.id)
    return {
        "admin": admin,
        "boss": boss,
        "second": second,
        "pat": pat,
        "org": org,
        "project_id": project_id,
    }


def resolve(world: dict[str, Any], report_id: str, action: str, note: str | None = None) -> Any:
    body: dict[str, Any] = {"action": action}
    if note is not None:
        body["note"] = note
    return world["admin"].post(f"/admin/reports/{report_id}/resolve", body)


def filed(world: dict[str, Any]) -> str:
    made = report(world["pat"], {"type": "project", "id": PROJECT}, "spam")
    assert made.status_code == 201, made.text
    found: str = made.json()["id"]
    return found


def held(response: Any) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["error"]["details"]["reason"] == "moderation_hold"


def test_a_suspension_marks_the_organisation_and_touches_no_person(
    world: dict[str, Any], migrated: Engine
) -> None:
    boss = world["boss"]
    id_ = filed(world)
    done = resolve(world, id_, "suspend", "a scam shop")
    assert done.status_code == 200, done.text
    shown = boss.get("/orgs/oz-team").json()
    assert shown["moderation"]["action"] == "suspend" and shown["moderation"]["report_id"] == id_
    assert shown["public_page"] == "off"
    with migrated.connect() as conn:
        assert conn.execute(select(t.project.c.state)).scalar_one() == "archived"
        # nobody's account is suspended, and the members stay members
        assert conn.execute(select(t.human.c.suspended_at)).scalars().all() == [None] * 4
        assert len(conn.execute(select(t.org_member)).all()) == 2
        notices = conn.execute(
            select(t.account_record.c.human_id, t.account_record.c.data).where(
                t.account_record.c.type == "moderation_applied"
            )
        ).all()
    assert sorted(n.human_id for n in notices) == sorted([boss.id, world["second"].id])
    assert all(n.data["action"] == "suspend" and n.data["note"] == "a scam shop" for n in notices)


def test_while_suspended_the_organisation_takes_nothing_new(
    world: dict[str, Any], migrated: Engine
) -> None:
    boss = world["boss"]
    assert resolve(world, filed(world), "suspend").status_code == 200
    held(boss.post("/projects", {"slug": "again", "name": "Again", "owner": "oz-team"}))
    held(boss.post("/orgs/oz-team/members/invitations", {"handle": "pat", "role": "member"}))
    held(boss.patch("/orgs/oz-team", {"public_page": "on"}))
    held(boss.patch("/orgs/oz-team", {"handle": "oz-crew"}))
    assert boss.patch("/orgs/oz-team", {"handle": "oz-team"}).status_code == 200  # a no-op
    # what stays allowed: its settings, its members and roles, its deletion
    assert boss.patch("/orgs/oz-team", {"display_name": "OZ Team II"}).status_code == 200
    assert boss.patch("/orgs/oz-team", {"public_page": "off"}).status_code == 200
    second = world["second"]
    assert boss.patch(f"/orgs/oz-team/members/{second.id}", {"role": "admin"}).status_code == 200
    assert delete_org(boss, "oz-team", "oz-team").status_code == 204  # its project is archived


def test_dismissing_the_report_lifts_the_hold_and_restores_nothing(
    world: dict[str, Any], migrated: Engine
) -> None:
    boss = world["boss"]
    id_ = filed(world)
    assert resolve(world, id_, "suspend").status_code == 200
    assert resolve(world, id_, "dismiss").status_code == 200
    assert "moderation" not in boss.get("/orgs/oz-team").json()
    with migrated.connect() as conn:  # the project stays archived: the owners reopen what they want
        assert conn.execute(select(t.project.c.state)).scalar_one() == "archived"
    assert boss.post(
        "/projects", {"slug": "again", "name": "Again", "owner": "oz-team"}
    ).status_code in (
        200,
        201,
    )
    assert boss.patch("/orgs/oz-team", {"public_page": "on"}).status_code == 200


def test_every_open_transfer_into_the_organisation_is_withdrawn(
    world: dict[str, Any], migrated: Engine
) -> None:
    with migrated.begin() as conn:
        asker = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == world["pat"].id)
        ).scalar_one()
        request_id = "req-transfer-into"
        conn.execute(
            insert(t.request).values(
                id=request_id,
                project_id=world["project_id"],
                org_id=world["org"]["id"],
                **{"class": "consent"},
                title="Take over a project into oz-team",
                options=[],
                priority="normal",
                to_kind="human",
                to_human=world["boss"].id,
                personal=True,
                asked_by=asker,
                while_open="wait",
                status="open",
                created_at=clock.now(),
                proposal={
                    "kind": "project_transfer",
                    "project_id": world["project_id"],
                    "owner_id": "hum-x",
                    "full_name": "x/y",
                    "to": world["org"]["id"],
                },
            )
        )
    assert resolve(world, filed(world), "suspend").status_code == 200
    with migrated.connect() as conn:
        status = conn.execute(
            select(t.request.c.status).where(t.request.c.id == request_id)
        ).scalar_one()
    assert status == "withdrawn"


def test_a_deleted_organisation_cannot_be_suspended(
    world: dict[str, Any], migrated: Engine
) -> None:
    id_ = filed(world)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    assert delete_org(world["boss"], "oz-team", "oz-team").status_code == 204
    refused = resolve(world, id_, "suspend")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["reason"] == "no_org"


def test_hide_and_remove_notify_every_owner_of_the_organisation(
    world: dict[str, Any], migrated: Engine
) -> None:
    assert resolve(world, filed(world), "remove", "gone").status_code == 200
    with migrated.connect() as conn:
        owners = sorted(
            r.human_id
            for r in conn.execute(
                select(t.account_record.c.human_id).where(
                    t.account_record.c.type == "moderation_applied"
                )
            ).all()
        )
    assert owners == sorted([world["boss"].id, world["second"].id])


def test_while_suspended_its_archived_projects_cannot_be_reopened_or_made_public(
    world: dict[str, Any], migrated: Engine
) -> None:
    boss = world["boss"]
    id_ = filed(world)
    assert resolve(world, id_, "suspend").status_code == 200
    reopen = boss.patch(f"/projects/{PROJECT}", {"state": "build", "reason": "back again"})
    held(reopen)
    held(boss.patch(f"/projects/{PROJECT}", {"policy": {"badge": "members"}, "reason": "show"}))
    assert boss.get(f"/projects/{PROJECT}").json()["state"] == "archived"
    # lifted, the owners change what they want: nothing was restored by the lifting
    assert resolve(world, id_, "dismiss").status_code == 200
    assert boss.get(f"/projects/{PROJECT}").json()["state"] == "archived"
    again = boss.patch(f"/projects/{PROJECT}", {"state": "build", "reason": "back again"})
    assert again.status_code == 200, again.text
    assert boss.get(f"/projects/{PROJECT}").json()["state"] == "build"


def test_while_suspended_the_project_page_alone_is_not_turned_on_either(
    world: dict[str, Any],
) -> None:
    # §16.8: `public_page` on its own, without the policy, meets the organisation's hold too.
    boss = world["boss"]
    assert boss.patch(f"/projects/{PROJECT}", {"public_page": "off"}).status_code == 200
    assert resolve(world, filed(world), "suspend").status_code == 200
    held(boss.patch(f"/projects/{PROJECT}", {"public_page": "on"}))
    assert boss.get(f"/projects/{PROJECT}").json()["public_page"] == "off"


def test_a_hide_of_the_project_does_not_hide_the_suspension_of_its_organisation(
    world: dict[str, Any], migrated: Engine
) -> None:
    boss = world["boss"]
    hidden = filed(world)
    assert resolve(world, hidden, "hide").status_code == 200
    assert boss.patch(f"/projects/{PROJECT}", {"state": "build", "reason": "up"}).status_code == 200
    assert (
        boss.patch(f"/projects/{PROJECT}", {"state": "archived", "reason": "down"}).status_code
        == 200
    )
    made = report(world["pat"], {"type": "project", "id": PROJECT}, "abuse")
    assert made.status_code == 201, made.text
    assert resolve(world, made.json()["id"], "suspend").status_code == 200
    held(boss.patch(f"/projects/{PROJECT}", {"state": "build", "reason": "back again"}))
    assert boss.get(f"/projects/{PROJECT}").json()["state"] == "archived"


def test_nothing_moves_into_a_suspended_organisation(
    world: dict[str, Any], migrated: Engine, make_client: ClientFactory
) -> None:
    second, boss = world["second"], world["boss"]
    adm = flow.human(make_client, migrated, "adm")
    add_member(migrated, world["org"]["id"], adm.id, "admin")
    flow.project(second, "mine")
    flow.project(adm, "theirs")
    org_id = world["org"]["id"]
    # an admin's request is open when the suspension comes: it is withdrawn with it
    filed_by_admin = adm.post("/projects/adm/theirs/transfer", {"to": org_id})
    assert filed_by_admin.status_code == 202, filed_by_admin.text
    assert resolve(world, filed(world), "suspend").status_code == 200
    held(second.post("/projects/second/mine/transfer", {"to": org_id}))
    held(adm.post("/projects/adm/theirs/transfer", {"to": org_id}))
    # a `go` on a request that is open nevertheless answers `forbidden`, and the request stays open
    with migrated.begin() as conn:
        conn.execute(
            update(t.request)
            .where(t.request.c.status == "withdrawn")
            .values(status="open", withdrawn_at=None, withdraw_reason=None)
        )
    [open_one] = [
        r for r in boss.get("/requests", params={"status": "open"}).json()["items"] if r["personal"]
    ]
    held(boss.post(f"/requests/{open_one['id']}/answer", {"reply_id": "go"}))
    assert adm.get("/projects/adm/theirs").json()["owner"]["id"] != org_id


def test_nothing_moves_out_of_a_suspended_organisation(
    world: dict[str, Any], migrated: Engine
) -> None:
    boss, second = world["boss"], world["second"]
    other = make_org(boss, "oz-other", "OZ Other")
    # a transfer to another owner is filed before the suspension; their `go` comes after it
    filed_out = boss.post(f"/projects/{PROJECT}/transfer", {"to": second.id})
    assert filed_out.status_code == 202, filed_out.text
    assert resolve(world, filed(world), "suspend").status_code == 200
    held(boss.post(f"/projects/{PROJECT}/transfer", {"to": boss.id}))
    held(boss.post(f"/projects/{PROJECT}/transfer", {"to": second.id}))
    held(boss.post(f"/projects/{PROJECT}/transfer", {"to": other["id"]}))
    held(
        second.post(
            f"/projects/{PROJECT}/requests/{filed_out.json()['id']}/answer", {"reply_id": "go"}
        )
    )
    assert boss.get(f"/projects/{PROJECT}").json()["owner"]["id"] == world["org"]["id"]


INVITATIONS = "/orgs/oz-team/members/invitations"


def _invited_as_owner(world: dict[str, Any]) -> str:
    """`boss` invites `pat` as `owner`; the id of `pat`'s request."""
    made = world["boss"].post(INVITATIONS, {"handle": "pat", "role": "owner"})
    assert made.status_code == 202, made.text
    [pending] = [
        r
        for r in world["pat"].get("/requests", params={"status": "open"}).json()["items"]
        if r["personal"]
    ]
    found: str = pending["id"]
    return found


def _no_owner_seat(world: dict[str, Any], migrated: Engine) -> None:
    """`pat` is no member of the organisation and keeps their own seat in its project."""
    pat_id = world["pat"].id
    with migrated.connect() as conn:
        joined = conn.execute(
            select(t.org_member.c.human_id).where(t.org_member.c.human_id == pat_id)
        ).first()
        trust = conn.execute(
            select(t.membership.c.trust).where(t.membership.c.human_id == pat_id)
        ).scalar_one()
    assert (joined, trust) == (None, "member")


def test_a_suspension_withdraws_the_open_invitations_and_a_lifting_restores_none(
    world: dict[str, Any], migrated: Engine
) -> None:
    boss, pat = world["boss"], world["pat"]
    request_id = _invited_as_owner(world)
    id_ = filed(world)
    assert resolve(world, id_, "suspend").status_code == 200
    assert boss.get(INVITATIONS).json() == {"items": []}
    with migrated.connect() as conn:
        closed_by = conn.execute(select(t.org_invitation.c.closed_by)).scalar_one()
        status = conn.execute(
            select(t.request.c.status).where(t.request.c.id == request_id)
        ).scalar_one()
    assert (closed_by, status) == ("org_suspended", "withdrawn")
    late = pat.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert late.status_code == 409, late.text
    _no_owner_seat(world, migrated)
    assert resolve(world, id_, "dismiss").status_code == 200
    assert boss.get(INVITATIONS).json() == {"items": []}  # nothing comes back by the lifting
    _no_owner_seat(world, migrated)


def test_a_suspension_frees_the_withdrawn_invitations_places_in_the_open_count(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The per-person count reads the open rows (§3.4): a withdrawn invitation holds no place.
    from maity_hub import invitations

    monkeypatch.setattr(invitations, "OPEN_INVITATIONS_PER_INVITEE", 1)
    pat_id = world["pat"].id
    _invited_as_owner(world)
    with migrated.begin() as conn:
        assert invitations.invitee_wait(conn, pat_id) is not None
    assert resolve(world, filed(world), "suspend").status_code == 200
    with migrated.begin() as conn:
        assert invitations.invitee_wait(conn, pat_id) is None


def test_a_suspension_archives_its_projects_before_it_touches_an_invitees_row(
    world: dict[str, Any], migrated: Engine
) -> None:
    """The order project work takes, project before human (hub/context/reports.md): the
    withdrawal writes the invitee's account record, which locks their human row, so it comes
    after the archive loop has locked the organisation's projects (review A3058, S188). Before,
    an invitation by handle to the same person in one of its projects (the project, then the
    person's row) could deadlock with it."""
    from tests.test_moderation import transactions

    _invited_as_owner(world)
    id_ = filed(world)
    with transactions(migrated) as seen:
        assert resolve(world, id_, "suspend").status_code == 200
    [statements] = [s for s in seen if any(x.startswith("UPDATE org_invitation") for x in s)]
    archived = [i for i, x in enumerate(statements) if x.startswith("UPDATE project SET state")]
    recorded = [i for i, x in enumerate(statements) if x.startswith("INSERT INTO account_record")]
    withdrawn = [i for i, x in enumerate(statements) if x.startswith("UPDATE org_invitation")]
    assert archived and recorded and withdrawn, statements
    assert max(archived) < min(withdrawn) and max(archived) < min(recorded), statements


def test_a_go_on_an_invitation_still_open_under_the_hold_is_refused_and_stays_open(
    world: dict[str, Any], migrated: Engine
) -> None:
    # A backstop: an invitation open although the organisation is suspended (one the
    # withdrawal missed) settles no more than a new one is filed.
    request_id = _invited_as_owner(world)
    assert resolve(world, filed(world), "suspend").status_code == 200
    with migrated.begin() as conn:
        conn.execute(update(t.org_invitation).values(live=True, closed_at=None, closed_by=None))
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request_id)
            .values(status="open", withdrawn_at=None, withdraw_reason=None)
        )
    held(world["pat"].post(f"/requests/{request_id}/answer", {"reply_id": "go"}))
    with migrated.connect() as conn:
        status = conn.execute(
            select(t.request.c.status).where(t.request.c.id == request_id)
        ).scalar_one()
        live = conn.execute(select(t.org_invitation.c.live)).scalar_one()
    assert (status, live) == ("open", True)
    _no_owner_seat(world, migrated)


def test_the_admin_list_shows_a_suspension_and_filters_by_it(
    world: dict[str, Any], migrated: Engine, make_client: ClientFactory
) -> None:
    admin = world["admin"]
    make_org(flow.human(make_client, migrated, "other"), "calm-team", "Calm Team")

    def listed(**query: Any) -> list[tuple[str, bool]]:
        got = admin.get("/admin/orgs", params=query)
        assert got.status_code == 200, got.text
        return [(i["handle"], i["suspended"]) for i in got.json()["items"]]

    assert listed() == [("calm-team", False), ("oz-team", False)]
    id_ = filed(world)
    assert resolve(world, id_, "suspend").status_code == 200
    assert listed() == [("calm-team", False), ("oz-team", True)]
    assert listed(suspended="true") == [("oz-team", True)]
    assert listed(suspended="false") == [("calm-team", False)]
    assert resolve(world, id_, "dismiss").status_code == 200
    assert listed(suspended="true") == []
