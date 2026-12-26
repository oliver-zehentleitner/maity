"""docs/api.md §11.8: who acts with which forge write credential. An agent profile's
assignments (`/agents/{id}/forge-credentials`), the owner's defaults
(`/me/forge/credential-defaults`), the resolution and `forge_identity` where each reader sees
it, the event `forge_identity_changed`, and the daily check (`forge_recheck`).

The credentials are made through `POST /me/forge/credentials` against GitHub's fake
(`test_forge_credentials`), so every one is checked and sealed as in use."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, forge_identity, forge_recheck
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.routes import me
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.forge_fakes import FakeOpener, WithHeaders
from tests.list_rows import flat_rows, rows_under, same_for_3_and_30
from tests.test_forge_credentials import FINE, LAB, PATH, USER, create, records, titles
from tests.test_forge_credentials import github as github  # noqa: F401  (the fixtures)
from tests.test_forge_credentials import human as human  # noqa: F401
from tests.test_forge_credentials import settings as settings  # noqa: F401
from tests.test_two_factor import Clock, code_now, enrol
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

REPO = "https://github.com/acme/widget"
OTHER = "https://github.com/acme/other"
PROJECT = "maintainer/maity"
DEFAULTS = "/me/forge/credential-defaults"


def assignments_path(agent_id: str) -> str:
    return f"/agents/{agent_id}/forge-credentials"


def put(who: flow.Human, path: str, body: Any) -> Any:
    return who.client.put(f"/api/v1{path}", json=body, headers={"X-CSRF-Token": who.csrf})


def assign(who: flow.Human, agent_id: str, *entries: tuple[str, str | None]) -> Any:
    body = {"assignments": [{"credential": c, "project": p} for c, p in entries]}
    return put(who, assignments_path(agent_id), body)


def set_defaults(who: flow.Human, *entries: tuple[str, str, str]) -> Any:
    body = {"defaults": [{"project": p, "role": r, "credential": c} for p, r, c in entries]}
    return put(who, DEFAULTS, body)


def credential(who: flow.Human, name: str, **changes: Any) -> str:
    made = create(who, name=name, **changes)
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


@pytest.fixture
def placed(human: flow.Human, make_client: ClientFactory, github: FakeOpener) -> flow.Agent:
    """The maintainer's project on a GitHub repository, with an agent of theirs as a coder."""
    flow.project(human, "maity", repository={"url": REPO})
    return flow.agent(make_client, human, role="coder")


def resolved(who: flow.Human, agent_id: str) -> dict[str, Any]:
    found = who.get(assignments_path(agent_id))
    assert found.status_code == 200, found.text
    [entry] = found.json()["resolved"]
    return dict(entry)


def identity_events(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.event)
                .where(t.event.c.kind == forge_identity.EVENT)
                .order_by(t.event.c.seq)
            ).all()
        )


def handle_of(who: flow.Human, agent_id: str) -> str:
    return str(who.get(f"/agents/{agent_id}").json()["handle"])


# --- the assignments ---------------------------------------------------------------------------


def test_an_assignment_resolves_and_is_shown_with_its_record(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    credential_id = credential(human, "coder bot")
    done = assign(human, placed.id, (credential_id, PROJECT))
    assert done.status_code == 200, done.text
    named = {"id": credential_id, "name": "coder bot"}
    assert done.json() == {
        "assignments": [{"credential": named, "project": PROJECT}],
        "resolved": [
            {
                "project": PROJECT,
                "host": "github.com",
                "credential": named,
                "login": "coder-bot",
                "status": "active",
                "source": "agent",
            }
        ],
    }
    assert human.get(assignments_path(placed.id)).json() == done.json()
    handle = handle_of(human, placed.id)
    shown = human.get(f"{PATH}/{credential_id}").json()
    assert (shown["assignments"], shown["defaults"]) == (
        [{"agent": {"id": placed.id, "handle": handle}, "project": PROJECT}],
        [],
    )
    assert human.get(PATH).json()["credentials"][0]["assignments"] == shown["assignments"]
    assert records(migrated, human.id)[-1] == {
        "forge": "github",
        "source": "write_credential",
        "change": "assigned",
        "credential": named,
        "login": "coder-bot",
        "agent": {"id": placed.id, "handle": handle},
        "project": PROJECT,
    }
    assert f"Forge write credential assigned: coder bot to {handle} in {PROJECT}" in titles(human)


def test_the_first_match_decides_and_a_dead_one_is_not_replaced(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    """Step by step (§11.8, "Resolution"): the project's assignment, the general one, the
    owner's default, none; a `rejected` credential that counts still decides."""
    own = credential(human, "for maity")
    general = credential(human, "general")
    fallback = credential(human, "default")
    assert assign(human, placed.id, (own, PROJECT), (general, None)).status_code == 200
    assert set_defaults(human, (PROJECT, "coder", fallback)).status_code == 200
    assert (resolved(human, placed.id)["source"], resolved(human, placed.id)["credential"]) == (
        "agent",
        {"id": own, "name": "for maity"},
    )
    with migrated.begin() as conn:
        conn.execute(
            update(t.forge_credential)
            .where(t.forge_credential.c.id == own)
            .values(status="rejected")
        )
    dead = resolved(human, placed.id)
    assert (dead["source"], dead["status"], dead["credential"]["id"]) == ("agent", "rejected", own)
    assert assign(human, placed.id, (general, None)).status_code == 200
    assert resolved(human, placed.id)["source"] == "all_projects"
    assert assign(human, placed.id).status_code == 200
    assert (resolved(human, placed.id)["source"], resolved(human, placed.id)["credential"]) == (
        "default",
        {"id": fallback, "name": "default"},
    )
    assert set_defaults(human).status_code == 200
    assert resolved(human, placed.id) == {
        "project": PROJECT,
        "host": "github.com",
        "credential": None,
        "login": None,
        "status": None,
        "source": "none",
    }


def test_repositories_that_do_not_admit_the_project_let_the_next_step_decide(
    human: flow.Human, placed: flow.Agent
) -> None:
    narrow = credential(human, "other repo", repositories=[OTHER])
    general = credential(human, "general")
    assert assign(human, placed.id, (narrow, PROJECT), (general, None)).status_code == 200
    assert resolved(human, placed.id)["credential"]["id"] == general
    human.patch(f"{PATH}/{narrow}", {"repositories": [OTHER, REPO + ".git"]})
    assert resolved(human, placed.id)["credential"]["id"] == narrow


def test_a_project_off_a_known_forge_resolves_to_none(
    human: flow.Human, make_client: ClientFactory, github: FakeOpener
) -> None:
    flow.project(human, "maity")  # no repository
    agent = flow.agent(make_client, human, role="coder")
    general = credential(human, "general")
    assert assign(human, agent.id, (general, None)).status_code == 200
    assert resolved(human, agent.id) == {
        "project": PROJECT,
        "host": None,
        "credential": None,
        "login": None,
        "status": None,
        "source": "none",
    }
    place = forge_identity.place_of("https://gitea.example.org/acme/widget", ((LAB, "gitlab"),))
    assert (place.forge, place.host) == (None, None)
    place = forge_identity.place_of(f"https://{LAB}/acme/widget", ((LAB, "gitlab"),))
    assert (place.forge, place.host) == ("gitlab", LAB)


@pytest.mark.parametrize(
    ("entries", "status", "details"),
    [
        ([("other", PROJECT)], 403, {"reason": "not_yours"}),
        ([("fcr-000000000000", PROJECT)], 403, {"reason": "not_yours"}),
        (
            [("mine", "maintainer/nothing")],
            400,
            {"fields": {"assignments.0.project": "unknown_project"}},
        ),
        (
            [("mine", PROJECT), ("second", PROJECT)],
            400,
            {"fields": {"assignments.1": "duplicate_host"}},
        ),
        ([("mine", None), ("second", None)], 400, {"fields": {"assignments.1": "duplicate_host"}}),
        ([("mine", PROJECT)] * 21, 400, {"fields": {"assignments": "too_many"}}),
    ],
    ids=["another human's", "none", "unknown project", "same project", "both general", "21"],
)
def test_an_assignment_names_an_own_credential_a_read_project_and_one_per_host(
    human: flow.Human,
    placed: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    entries: list[tuple[str, str | None]],
    status: int,
    details: dict[str, Any],
) -> None:
    other = flow.human(make_client, migrated, "other")
    ids = {
        "mine": credential(human, "mine"),
        "second": credential(human, "second"),
        "other": credential(other, "theirs"),
    }
    sent = [(ids.get(c, c), p) for c, p in entries]
    refused = assign(human, placed.id, *sent)
    assert refused.status_code == status, refused.text
    assert refused.json()["error"]["details"] == details
    assert human.get(assignments_path(placed.id)).json()["assignments"] == []


def test_a_project_and_a_general_entry_on_one_host_both_stand(
    human: flow.Human, placed: flow.Agent
) -> None:
    first = credential(human, "first")
    second = credential(human, "second")
    assert assign(human, placed.id, (first, PROJECT), (second, None)).status_code == 200


def test_only_the_profiles_owner_reads_and_sets_and_no_agent(
    human: flow.Human, placed: flow.Agent, make_client: ClientFactory, migrated: Engine
) -> None:
    credential_id = credential(human, "coder bot")
    other = flow.human(make_client, migrated, "other")
    assert other.get(assignments_path(placed.id)).status_code == 404
    assert assign(other, placed.id).status_code == 404
    for answered in (
        placed.get(assignments_path(placed.id)),
        placed.client.put(
            f"/api/v1{assignments_path(placed.id)}", json={"assignments": []}, headers=placed.auth
        ),
        placed.get(DEFAULTS),
    ):
        assert answered.status_code == 403, answered.text
        assert answered.json()["error"]["details"]["reason"] == "humans_only"
    assert human.get(assignments_path("agt-000000000000")).status_code == 404
    assert assign(human, placed.id, (credential_id, PROJECT)).status_code == 200


def test_every_change_of_a_set_needs_a_recent_factor_and_the_same_set_none(
    human: flow.Human, placed: flow.Agent, moment: Clock
) -> None:
    secret, _ = enrol(human, moment)
    credential_id = credential(human, "coder bot")
    assert assign(human, placed.id, (credential_id, PROJECT)).status_code == 200
    assert set_defaults(human, (PROJECT, "coder", credential_id)).status_code == 200
    moment.move(minutes=11)
    for refused in (
        assign(human, placed.id),  # a removal as much as an addition
        assign(human, placed.id, (credential_id, None)),
        set_defaults(human),
        set_defaults(human, (PROJECT, "reviewer", credential_id)),
    ):
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"]["reason"] == "step_up_required"
    assert assign(human, placed.id, (credential_id, PROJECT)).status_code == 200
    assert set_defaults(human, (PROJECT, "coder", credential_id)).status_code == 200
    assert human.post("/auth/second-factor/verify", {"code": code_now(secret, moment.at)})
    assert assign(human, placed.id).status_code == 200
    assert human.get(assignments_path(placed.id)).json()["assignments"] == []


# --- the defaults ------------------------------------------------------------------------------


def test_a_default_resolves_for_the_owners_agent_of_that_role_and_is_recorded(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    credential_id = credential(human, "coder bot")
    done = set_defaults(human, (PROJECT, "coder", credential_id))
    assert done.status_code == 200, done.text
    named = {"id": credential_id, "name": "coder bot"}
    assert done.json() == {
        "defaults": [
            {"project": PROJECT, "role": "coder", "credential": named, "host": "github.com"}
        ]
    }
    assert human.get(DEFAULTS).json() == done.json()
    assert resolved(human, placed.id)["source"] == "default"
    assert human.get(f"{PATH}/{credential_id}").json()["defaults"] == [
        {"project": PROJECT, "role": "coder"}
    ]
    assert set_defaults(human, (PROJECT, "reviewer", credential_id)).status_code == 200
    assert resolved(human, placed.id)["source"] == "none"  # another role
    assert [(r["change"], r.get("default")) for r in records(migrated, human.id)[-3:]] == [
        ("assigned", {"project": PROJECT, "role": "coder"}),
        ("unassigned", {"project": PROJECT, "role": "coder"}),
        ("assigned", {"project": PROJECT, "role": "reviewer"}),
    ]
    assert {
        f"Forge write credential set as default: coder bot for coder in {PROJECT}",
        f"Forge write credential no longer default: coder bot for coder in {PROJECT}",
    } <= set(titles(human))


@pytest.mark.parametrize(
    ("entries", "details"),
    [
        ([(PROJECT, "boss", "mine")], {"defaults.0.role": "unknown_role"}),
        ([("maintainer/nothing", "coder", "mine")], {"defaults.0.project": "unknown_project"}),
        (
            [(PROJECT, "coder", "mine"), (PROJECT, "coder", "second")],
            {"defaults.1": "duplicate_host"},
        ),
    ],
    ids=["unknown role", "unknown project", "same role and host"],
)
def test_a_default_names_a_role_of_a_read_project_once_per_host(
    human: flow.Human,
    placed: flow.Agent,
    entries: list[tuple[str, str, str]],
    details: dict[str, str],
) -> None:
    ids = {"mine": credential(human, "mine"), "second": credential(human, "second")}
    refused = set_defaults(human, *[(p, r, ids[c]) for p, r, c in entries])
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"] == {"fields": details}
    assert set_defaults(human, (PROJECT, "coder", ids["mine"]), (PROJECT, "reviewer", ids["mine"]))


def test_another_owners_default_never_applies(
    human: flow.Human, placed: flow.Agent, make_client: ClientFactory, migrated: Engine
) -> None:
    """A default is for the owner's own agents (§11.8): another member's default for the same
    project and role does not reach the maintainer's agent."""
    other = flow.human(make_client, migrated, "other")
    theirs = credential(other, "theirs")
    with migrated.begin() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
        conn.execute(
            t.forge_default.insert().values(
                human_id=other.id,
                project_id=project_id,
                role="coder",
                credential_id=theirs,
                created_at=clock.now(),
            )
        )
    assert resolved(human, placed.id)["source"] == "none"


# --- the cost of the lists ---------------------------------------------------------------------


@flat_rows("/agents/{}/forge-credentials")
def test_an_agents_assignments_and_resolution_cost_the_same_for_3_and_for_30(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    """`resolved` grows with the profile's memberships, one more project each, and
    `assignments` with it up to its cap of 20 (§1.7): one for each new project."""
    credential_id = credential(human, "coder bot")
    count = [0]

    def grow(n: int) -> None:
        for _ in range(n):
            count[0] += 1
            project_id = factory.project(
                migrated, f"grown-{count[0]}", repository_url=f"https://github.com/acme/r{count[0]}"
            )
            factory.membership(migrated, project_id, "coder", agent_id=placed.id)
            if count[0] <= forge_identity.ASSIGNMENTS_MAX:
                with migrated.begin() as conn:
                    conn.execute(
                        insert(t.forge_assignment).values(
                            agent_id=placed.id,
                            credential_id=credential_id,
                            project_id=project_id,
                            created_at=clock.now(),
                        )
                    )

    path = assignments_path(placed.id)
    same_for_3_and_30(
        migrated,
        "/agents/{}/forge-credentials",
        lambda: human.get(path),
        grow,
        rows=rows_under("resolved"),
    )


@flat_rows("/me/forge/credential-defaults")
def test_the_defaults_cost_the_same_for_3_and_for_30(
    human: flow.Human, github: FakeOpener, migrated: Engine
) -> None:
    """One default in one more project each, all naming one credential."""
    credential_id = credential(human, "coder bot")
    count = [0]

    def grow(n: int) -> None:
        for _ in range(n):
            count[0] += 1
            project_id = factory.project(migrated, f"grown-{count[0]}")
            with migrated.begin() as conn:
                conn.execute(
                    insert(t.forge_default).values(
                        human_id=human.id,
                        project_id=project_id,
                        role="coder",
                        credential_id=credential_id,
                        created_at=clock.now(),
                    )
                )

    same_for_3_and_30(
        migrated, DEFAULTS, lambda: human.get(DEFAULTS), grow, rows=rows_under("defaults")
    )


# --- who sees what ---------------------------------------------------------------------------


def test_each_reader_sees_what_is_theirs(human: flow.Human, placed: flow.Agent) -> None:
    """The admin's member view: `forge_identity` without the id; another member (here an agent
    member, without `members:admin`): `forge_login` alone; a human member neither; the agent
    itself its identity with the id, in its resume packet and in `GET /me`."""
    credential_id = credential(human, "coder bot", memo="private note")
    assign(human, placed.id, (credential_id, PROJECT))
    seen_by_admin = human.get(f"/projects/{PROJECT}/members").json()["items"]
    agent_view = next(v for v in seen_by_admin if v["id"] == placed.id)
    human_view = next(v for v in seen_by_admin if v["kind"] == "human")
    assert agent_view["forge_identity"] == {
        "credential": {"name": "coder bot"},
        "forge": "github",
        "host": "github.com",
        "login": "coder-bot",
        "status": "active",
        "source": "agent",
    }
    assert "forge_login" not in agent_view
    assert "forge_identity" not in human_view and "forge_login" not in human_view
    one = human.get(f"/projects/{PROJECT}/members/{placed.id}").json()
    assert one["forge_identity"] == agent_view["forge_identity"]
    seen_by_agent = placed.get(f"/projects/{PROJECT}/members").json()["items"]
    itself = next(v for v in seen_by_agent if v["id"] == placed.id)
    assert itself["forge_login"] == "coder-bot" and "forge_identity" not in itself
    own = {**agent_view["forge_identity"], "credential": {"id": credential_id, "name": "coder bot"}}
    packet = placed.resume()
    assert packet.status_code == 200, packet.text
    assert packet.json()["membership"]["forge_identity"] == own
    assert [p["forge_identity"] for p in placed.get("/me").json()["projects"]] == [own]
    everything = str(seen_by_admin) + packet.text
    assert "private note" not in everything and FINE not in everything


def test_a_dead_credential_shows_no_login_to_a_member(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, PROJECT))
    with migrated.begin() as conn:
        conn.execute(update(t.forge_credential).values(status="rejected"))
    seen = placed.get(f"/projects/{PROJECT}/members").json()["items"]
    assert next(v for v in seen if v["id"] == placed.id)["forge_login"] is None


# --- the event -------------------------------------------------------------------------------


def test_a_change_of_the_identity_is_an_event_without_the_id(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    credential_id = credential(human, "coder bot")
    assert identity_events(migrated) == []
    assign(human, placed.id, (credential_id, PROJECT))
    assign(human, placed.id, (credential_id, PROJECT))  # the same set: no event
    [event] = identity_events(migrated)
    assert event.audience == [f"member:{placed.id}", "trust:admin", "trust:owner"]
    assert event.payload == {
        "member": placed.id,
        "forge_identity": {
            "credential": {"name": "coder bot"},
            "forge": "github",
            "host": "github.com",
            "login": "coder-bot",
            "status": "active",
            "source": "agent",
        },
    }
    human.patch(f"{PATH}/{credential_id}", {"name": "renamed", "memo": "note"})
    assert len(identity_events(migrated)) == 1  # a rename is no change of the identity
    assert human.delete(f"{PATH}/{credential_id}").status_code == 204
    gone = identity_events(migrated)[-1].payload["forge_identity"]
    assert (gone["source"], gone["credential"]) == ("none", None)


def test_a_replaced_token_with_another_login_is_an_event(
    human: flow.Human, placed: flow.Agent, migrated: Engine, github: FakeOpener
) -> None:
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, PROJECT))
    github.answers["/user"] = WithHeaders({"id": 8, "login": "other-bot"}, {})
    replaced = human.client.put(
        f"/api/v1{PATH}/{credential_id}/token",
        json={"token": FINE},
        headers={"X-CSRF-Token": human.csrf},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["assignments"] != []
    assert identity_events(migrated)[-1].payload["forge_identity"]["login"] == "other-bot"


# --- deletions ---------------------------------------------------------------------------------


def test_a_deleted_credential_takes_its_assignments_and_defaults(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, PROJECT))
    set_defaults(human, (PROJECT, "coder", credential_id))
    assert human.delete(f"{PATH}/{credential_id}").status_code == 204
    assert human.get(assignments_path(placed.id)).json()["assignments"] == []
    assert human.get(DEFAULTS).json() == {"defaults": []}
    assert records(migrated, human.id)[-1]["change"] == "credential_deleted"


def test_a_deleted_profile_takes_its_assignments(
    human: flow.Human, placed: flow.Agent, migrated: Engine
) -> None:
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, None))
    deleted = human.client.delete(
        f"/api/v1/agents/{placed.id}?cascade=true", headers={"X-CSRF-Token": human.csrf}
    )
    assert deleted.status_code == 200, deleted.text
    with migrated.connect() as conn:
        assert conn.execute(select(t.forge_assignment)).all() == []
    assert human.get(f"{PATH}/{credential_id}").json()["assignments"] == []


def test_the_export_holds_the_assignments_and_defaults(
    human: flow.Human, placed: flow.Agent
) -> None:
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, None))
    set_defaults(human, (PROJECT, "coder", credential_id))
    me.EXPORTS.reset()
    [exported] = human.get("/me/export").json()["forge_credentials"]
    assert exported["assignments"] == [
        {"agent": {"id": placed.id, "handle": handle_of(human, placed.id)}, "project": None}
    ]
    assert exported["defaults"] == [{"project": PROJECT, "role": "coder"}]


# --- the daily check ---------------------------------------------------------------------------


def stored(engine: Engine, credential_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.forge_credential).where(t.forge_credential.c.id == credential_id)
        ).one()


def test_the_daily_check_waits_a_day_and_marks_a_refused_token_rejected(
    human: flow.Human,
    placed: flow.Agent,
    migrated: Engine,
    settings: Settings,
    github: FakeOpener,
    moment: Clock,
) -> None:
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, PROJECT))
    asked = len(github.requests)
    assert forge_recheck.run(migrated, settings) == 0  # checked just now
    moment.move(days=1, minutes=1)
    github.answers["/user"] = 401
    assert forge_recheck.run(migrated, settings) == 1
    assert len(github.requests) == asked + 1
    assert stored(migrated, credential_id).status == "rejected"
    assert records(migrated, human.id)[-1]["change"] == "token_rejected"
    assert not any("rejected" in title for title in titles(human))  # no notification
    assert identity_events(migrated)[-1].payload["forge_identity"]["status"] == "rejected"
    moment.move(days=2)
    assert forge_recheck.run(migrated, settings) == 0  # a rejected token is not sent again
    assert len(github.requests) == asked + 1


def test_the_daily_check_stores_a_new_login_and_an_unanswered_one_only_the_time(
    human: flow.Human, migrated: Engine, settings: Settings, github: FakeOpener, moment: Clock
) -> None:
    credential_id = credential(human, "coder bot")
    before = stored(migrated, credential_id)
    moment.move(days=1, minutes=1)
    github.answers["/user"] = 500
    forge_recheck.run(migrated, settings)
    unanswered = stored(migrated, credential_id)
    assert (unanswered.status, unanswered.login) == ("active", "coder-bot")
    assert unanswered.checked_at > before.checked_at
    moment.move(days=1, minutes=1)
    github.answers["/user"] = WithHeaders({**USER, "login": "renamed-bot"}, {})
    forge_recheck.run(migrated, settings)
    after = stored(migrated, credential_id)
    assert (after.status, after.login, after.generation) == (
        "active",
        "renamed-bot",
        before.generation,
    )


def test_the_daily_check_sets_an_expiry_passed_without_asking(
    human: flow.Human, migrated: Engine, settings: Settings, github: FakeOpener, moment: Clock
) -> None:
    github.answers["/user"] = WithHeaders(
        USER, {"GitHub-Authentication-Token-Expiration": "2026-10-26 00:00:00 UTC"}
    )
    credential_id = credential(human, "coder bot")
    asked = len(github.requests)
    moment.move(days=2)
    forge_recheck.run(migrated, settings)
    assert stored(migrated, credential_id).status == "expired"
    assert len(github.requests) == asked


def test_a_passed_expiry_is_one_event_at_the_daily_check_and_never_again(
    human: flow.Human,
    placed: flow.Agent,
    migrated: Engine,
    settings: Settings,
    github: FakeOpener,
    moment: Clock,
) -> None:
    github.answers["/user"] = WithHeaders(
        USER, {"GitHub-Authentication-Token-Expiration": "2026-10-26 00:00:00 UTC"}
    )
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, PROJECT))
    assigned = len(identity_events(migrated))
    moment.move(days=2)
    assert resolved(human, placed.id)["status"] == "expired"  # read at once, no event yet
    assert len(identity_events(migrated)) == assigned
    assert forge_recheck.run(migrated, settings) == 1
    assert stored(migrated, credential_id).status == "expired"
    [event] = identity_events(migrated)[assigned:]
    assert event.audience == [f"member:{placed.id}", "trust:admin", "trust:owner"]
    assert event.payload == {
        "member": placed.id,
        "forge_identity": {
            "credential": {"name": "coder bot"},
            "forge": "github",
            "host": "github.com",
            "login": "coder-bot",
            "status": "expired",
            "source": "agent",
        },
    }
    assert forge_recheck.run(migrated, settings) == 0
    moment.move(days=1, minutes=1)
    assert forge_recheck.run(migrated, settings) == 0  # stored `expired`: not due again
    assert len(identity_events(migrated)) == assigned + 1


def replace(who: flow.Human, credential_id: str) -> None:
    replaced = who.client.put(
        f"/api/v1{PATH}/{credential_id}/token",
        json={"token": FINE},
        headers={"X-CSRF-Token": who.csrf},
    )
    assert replaced.status_code == 200, replaced.text


def test_a_passed_expiry_replaced_by_an_expired_token_is_one_event_at_the_replacement(
    human: flow.Human,
    placed: flow.Agent,
    migrated: Engine,
    settings: Settings,
    github: FakeOpener,
    moment: Clock,
) -> None:
    """Before the daily check stores the passed expiry, the owner replaces the token with one
    already expired: read `expired` before and after, but stored `active` before and
    `expired` after, so the replacement emits the event, compared as stored as the daily check
    compares, and the daily check, finding the row stored `expired`, emits none after it."""
    expired = WithHeaders(
        USER, {"GitHub-Authentication-Token-Expiration": "2026-10-26 00:00:00 UTC"}
    )
    github.answers["/user"] = expired
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, PROJECT))
    assigned = len(identity_events(migrated))
    moment.move(days=2)
    assert resolved(human, placed.id)["status"] == "expired"  # read at once, no event yet
    replace(human, credential_id)
    assert stored(migrated, credential_id).status == "expired"
    [event] = identity_events(migrated)[assigned:]
    assert event.payload["forge_identity"]["status"] == "expired"
    moment.move(days=1, minutes=1)
    assert forge_recheck.run(migrated, settings) == 0  # stored `expired`: not due
    assert len(identity_events(migrated)) == assigned + 1


def test_a_replacement_that_leaves_the_stored_status_and_login_is_no_event(
    human: flow.Human, placed: flow.Agent, migrated: Engine, github: FakeOpener, moment: Clock
) -> None:
    """Active before and after with the same login: no event. Nor after a passed expiry that
    nothing announced, replaced by a live token: stored `active` before and after."""
    credential_id = credential(human, "coder bot")
    assign(human, placed.id, (credential_id, PROJECT))
    assigned = len(identity_events(migrated))
    replace(human, credential_id)
    assert len(identity_events(migrated)) == assigned
    github.answers["/user"] = WithHeaders(
        USER, {"GitHub-Authentication-Token-Expiration": "2026-10-26 00:00:00 UTC"}
    )
    replace(human, credential_id)  # still live now, so stored `active`
    moment.move(days=2)
    assert resolved(human, placed.id)["status"] == "expired"
    github.answers["/user"] = WithHeaders(USER, {})
    replace(human, credential_id)
    assert stored(migrated, credential_id).status == "active"
    assert len(identity_events(migrated)) == assigned


def test_a_check_lands_only_on_the_token_it_asked_about(
    human: flow.Human, migrated: Engine, settings: Settings, github: FakeOpener, moment: Clock
) -> None:
    credential_id = credential(human, "coder bot")
    moment.move(days=1, minutes=1)
    with migrated.connect() as conn:
        [due] = forge_recheck.due(conn, clock.now())
    with migrated.begin() as conn:  # the owner replaced the token meanwhile
        conn.execute(update(t.forge_credential).values(generation="f" * 32))
    github.answers["/user"] = 401
    forge_recheck.check_one(migrated, settings, b"w" * 32, due)
    assert stored(migrated, credential_id).status == "active"
