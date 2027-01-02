"""docs/api.md §11.9: `GET`, `PUT`, `PATCH` and `DELETE /me/decision-model`, the stored model,
its status and what is kept as a secret. The model is never called here: `decision_model.call`
is replaced by a fake that records what it was given and answers as told.

Each attack test names its guard; the counter-check (CONTRIBUTING.md, "Evidence") is the same
test run with that guard removed, which fails for the reason the test states."""

from __future__ import annotations

import json
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import chat_access, decision_model, decision_model_store, secretbox
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_event_by_seq import bridged
from tests.test_proxy_go import Proxy
from tests.test_runners import call as runner_call
from tests.test_runners import paired
from tests.test_two_factor import Clock, code_now, enrol
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)
from tests.test_unconfirmed import mark_unconfirmed, refused

KEY = b"d" * 32  # the instance's MAITY_SECRET_KEY
OTHER_KEY = b"e" * 32
ROUTER_KEY = "sk-or-v1-the-key-never-shown"
OWN_KEY = "own-key-never-shown"
ENDPOINT = "https://models.example.org/v1"
OPERATOR_HOST = "models.internal.example"
PATH = "/me/decision-model"
VIEW = {
    "configured",
    "provider",
    "model",
    "name",
    "form",
    "threshold",
    "threshold_set",
    "status",
    "daily_limit",
    "checks",
    "last_failure",
    "set_at",
    "checked_at",
    "available",
}


@pytest.fixture
def settings(settings: Settings, request: pytest.FixtureRequest) -> Settings:
    """An instance that takes both providers, with a key, and one host on the operator's list;
    without the key for a test that asks for `no_key`."""
    key = None if "no_key" in request.fixturenames else KEY
    return replace(
        settings, secret_key=key, decision_model="any", decision_model_hosts=(OPERATOR_HOST,)
    )


@pytest.fixture
def no_key() -> None:
    """The instance has no MAITY_SECRET_KEY."""


@pytest.fixture
def human(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)


@dataclass
class FakeModel:
    """`decision_model.call` as the routes call it: every call's arguments, one answer."""

    verdict: str | None = decision_model.DELIVER
    reason: str | None = None
    operator_network: bool = False
    calls: list[dict[str, Any]] = field(default_factory=list)
    gate: threading.Event | None = None  # held until set, when set up
    entered: threading.Event = field(default_factory=threading.Event)

    def __call__(self, **kwargs: Any) -> decision_model.Outcome:
        self.calls.append(kwargs)
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(10)
        return decision_model.Outcome(
            verdict=self.verdict,
            reason=self.reason,
            seconds=0.01,
            operator_network=self.operator_network,
        )


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(decision_model, "call", fake)
    return fake


def router(**changes: Any) -> dict[str, Any]:
    return {"provider": "openrouter", "model": "jev", "key": ROUTER_KEY, "consent": True, **changes}


def own(**changes: Any) -> dict[str, Any]:
    return {
        "provider": "custom",
        "endpoint": ENDPOINT,
        "model": "their-model",
        "key": OWN_KEY,
        "consent": True,
        **changes,
    }


def put(who: flow.Human, body: Any) -> Any:
    return who.client.put(f"/api/v1{PATH}", json=body, headers={"X-CSRF-Token": who.csrf})


def put_raw(who: flow.Human, body: bytes) -> Any:
    return who.raw("PUT", PATH, body)


def error(response: Any, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    found: dict[str, Any] = response.json()["error"]
    return found


def rows(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.decision_model)).all())


def records(engine: Engine, human_id: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        found = conn.execute(
            select(t.account_record.c.data)
            .where(
                t.account_record.c.human_id == human_id,
                t.account_record.c.type == "decision_model_changed",
            )
            .order_by(t.account_record.c.n)
        ).scalars()
        return [dict(data) for data in found]


def no_secret_in(text: str) -> None:
    for secret in (ROUTER_KEY, OWN_KEY, ENDPOINT, "models.example.org"):
        assert secret not in text


# --- reading -----------------------------------------------------------------------------------


def test_nothing_stored_reads_configured_false_and_the_list(human: flow.Human) -> None:
    shown = human.get(PATH)
    assert shown.status_code == 200, shown.text
    assert shown.json() == {
        **dict.fromkeys(VIEW - {"configured", "available"}),
        "configured": False,
        "available": [{"id": "jev", "name": "JEV"}],
    }


def test_the_list_is_empty_under_off(
    human: flow.Human, settings: Settings, make_client: ClientFactory, migrated: Engine
) -> None:
    off = flow.human(lambda: make_client(decision_model="off"), migrated, "off")
    assert off.get(PATH).json()["available"] == []
    assert human.get(PATH).json()["available"] == [{"id": "jev", "name": "JEV"}]


# --- storing -----------------------------------------------------------------------------------


def test_an_entry_of_the_list_is_called_once_sealed_and_shown_without_its_key(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    stored = put(human, router(threshold=0.75))
    assert stored.status_code == 200, stored.text
    shown = stored.json()
    assert set(shown) == VIEW
    today = shown["checks"]["day"]
    assert {k: v for k, v in shown.items() if k not in ("set_at", "checked_at")} == {
        "configured": True,
        "provider": "openrouter",
        "model": "jev",
        "name": "JEV",
        "form": "decisions",
        "threshold": 0.75,
        "threshold_set": True,
        "status": "active",
        "daily_limit": 500,
        "checks": {"day": today, "used": 0},
        "last_failure": None,
        "available": [{"id": "jev", "name": "JEV"}],
    }
    assert shown["set_at"] == shown["checked_at"]
    assert human.get(PATH).json() == shown
    # One test call: the router, the listed model's name there, the sample, the 10 seconds.
    [sent] = model.calls
    assert sent == {
        "endpoint": decision_model.ROUTER_ENDPOINT,
        "key": ROUTER_KEY,
        "model": "~typesafe/jev-latest",
        "text": decision_model.SAMPLE_TEXT,
        "deadline": decision_model.TEST_CALL_SECONDS,
        "form": "decisions",
        "operator_hosts": (OPERATOR_HOST,),
        "threshold": 0.75,
    }
    [row] = rows(migrated)
    assert (row.endpoint_sealed, row.form, row.key_id) == (None, None, secretbox.key_id(KEY))
    opened = secretbox.open_sealed(
        KEY, decision_model_store.field("key_sealed", human.id), row.key_sealed
    )
    assert opened == ROUTER_KEY.encode()
    no_secret_in(stored.text)


def test_an_own_endpoint_is_stored_with_its_form_and_the_chat_form_shows_no_threshold(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    stored = put(human, own(form="chat", key=None, daily_limit=20))
    assert stored.status_code == 200, stored.text
    shown = stored.json()
    assert (shown["provider"], shown["model"], shown["name"], shown["form"]) == (
        "custom",
        "their-model",
        None,
        "chat",
    )
    assert (shown["threshold"], shown["threshold_set"], shown["daily_limit"]) == (None, False, 20)
    assert model.calls[0]["endpoint"] == ENDPOINT and model.calls[0]["threshold"] is None
    assert model.calls[0]["key"] is None and model.calls[0]["model"] == "their-model"
    [row] = rows(migrated)
    assert row.key_sealed is None and row.form == "chat"
    opened = secretbox.open_sealed(
        KEY, decision_model_store.field("endpoint_sealed", human.id), row.endpoint_sealed
    )
    assert opened == ENDPOINT.encode()
    no_secret_in(stored.text)
    # Left out, the form of an own endpoint is `decisions`, and the instance's threshold shows.
    again = put(human, own()).json()
    assert (again["form"], again["threshold"], again["threshold_set"]) == ("decisions", 0.9, False)


def test_a_stored_model_changes_no_delivery_yet(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    """Until the worker exists nothing puts a message to a model (§11.9, built in part): the
    answer stays no for everyone though `GET` reads `active`."""
    assert put(human, router()).json()["status"] == "active"
    with migrated.connect() as conn:
        assert chat_access.decision_model_works(conn, human.id) is False


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"model": "jev", "key": ROUTER_KEY, "consent": True}, {"provider": "required"}),
        (router(provider="router"), {"provider": "not_a_provider"}),
        (router(provider=7), {"provider": "not_a_provider"}),
        (router(consent=False), {"consent": "required"}),
        (router(consent="yes"), {"consent": "required"}),
        ({**router(), "consent": None}, {"consent": "required"}),
        (router(endpoint=ENDPOINT), {"endpoint": "fixed"}),
        (router(endpoint=None), {"endpoint": "fixed"}),  # sent, though null
        (router(form="chat"), {"form": "fixed"}),
        (router(form=None), {"form": "fixed"}),
        (router(daily_limit=None), {"daily_limit": "format"}),
        (own(daily_limit=None), {"daily_limit": "format"}),
        (router(model="gpt-unlisted"), {"model": "not_listed"}),
        (router(model=None), {"model": "not_listed"}),
        (router(key=None), {"key": "required"}),
        (router(key="has space"), {"key": "format"}),
        (router(key=7), {"key": "format"}),
        (router(threshold=0.4), {"threshold": "out_of_range"}),
        (router(threshold="0.9"), {"threshold": "format"}),
        (router(threshold=True), {"threshold": "format"}),
        (router(daily_limit=0), {"daily_limit": "out_of_range"}),
        (router(daily_limit=10001), {"daily_limit": "out_of_range"}),
        (router(daily_limit=2.5), {"daily_limit": "format"}),
        (router(daily_limit=True), {"daily_limit": "format"}),
        (router(colour="blue"), {"colour": "unknown"}),
        (own(endpoint=None), {"endpoint": "required"}),
        (own(endpoint="http://models.example.org/v1"), {"endpoint": "not_an_endpoint"}),
        (own(endpoint="https://10.0.0.1/v1"), {"endpoint": "not_an_endpoint"}),
        (own(endpoint=["https://models.example.org"]), {"endpoint": "not_an_endpoint"}),
        (own(form="completion"), {"form": "not_a_form"}),
        (own(form="chat", threshold=0.9), {"threshold": "not_for_form"}),
        (own(model=""), {"model": "required"}),
        (own(model=None), {"model": "required"}),
        (own(model="two\nlines"), {"model": "control_character"}),
        (own(model="m" * 201), {"model": "too_long"}),
        (own(key=""), {"key": "format"}),
        (own(key="k" * 501), {"key": "format"}),
        (
            {"provider": "custom", "consent": False, "model": "", "endpoint": "ftp://x", "q": 1},
            {
                "consent": "required",
                "model": "required",
                "endpoint": "not_an_endpoint",
                "q": "unknown",
            },
        ),
    ],
)
def test_every_refused_field_is_named_by_its_reason_alone_and_nothing_is_called_or_stored(
    human: flow.Human, migrated: Engine, model: FakeModel, body: Any, fields: dict[str, str]
) -> None:
    answer = put(human, body)
    assert error(answer, 400)["details"] == {"fields": fields}
    assert model.calls == [] and rows(migrated) == [] and records(migrated, human.id) == []
    no_secret_in(answer.text)


def test_a_field_left_out_is_taken_where_null_is_refused(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    """Guard: the presence checks in `routes.decision_model._put` (`name in data` for the fixed
    `endpoint` and `form`, the default `daily_limit` only when it is left out): what the list
    fixes and the daily limit are left out, and `form` and `threshold` of an own endpoint may
    be `null` as well (§11.9)."""
    assert put(human, router()).json()["daily_limit"] == 500
    shown = put(human, own(form=None, threshold=None)).json()
    taken = (shown["form"], shown["threshold_set"], shown["daily_limit"])
    assert taken == ("decisions", False, 500)
    assert len(model.calls) == 2


@pytest.mark.parametrize("raw", [b"{", b"[]", b'"text"', b""])
def test_a_body_that_is_no_object_is_refused(
    human: flow.Human, migrated: Engine, model: FakeModel, raw: bytes
) -> None:
    assert error(put_raw(human, raw), 400)["code"] == "invalid"
    assert model.calls == [] and rows(migrated) == []


def test_a_provider_the_instance_does_not_take_is_disabled(
    make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    only_router = flow.human(lambda: make_client(decision_model="openrouter"), migrated, "ro")
    assert error(put(only_router, own()), 400)["details"] == {"fields": {"provider": "disabled"}}
    assert put(only_router, router()).status_code == 200
    off = flow.human(lambda: make_client(decision_model="off"), migrated, "off")
    for body in (own(), router()):
        assert error(put(off, body), 400)["details"] == {"fields": {"provider": "disabled"}}
    assert len(model.calls) == 1 and len(rows(migrated)) == 1


@pytest.mark.parametrize("why", ["unreachable", "refused", "status", "malformed"])
def test_a_test_call_without_a_verdict_stores_nothing_and_replaces_nothing(
    human: flow.Human, migrated: Engine, model: FakeModel, why: str
) -> None:
    """Guard: the `outcome.verdict is None` refusal in `routes.decision_model._put_counted`
    (without it, the failed model is stored over the working one)."""
    assert put(human, router()).status_code == 200
    [before] = rows(migrated)
    model.verdict, model.reason = None, why
    answer = put(human, own())
    assert error(answer, 400)["details"] == {"reason": "model_unreachable", "why": why}
    no_secret_in(answer.text)
    [after] = rows(migrated)
    assert after == before
    assert [r["change"] for r in records(migrated, human.id)] == ["set"]


def test_the_checked_body_shows_neither_key_nor_endpoint_in_its_repr(settings: Settings) -> None:
    from maity_hub.routes import decision_model as routes

    no_secret_in(repr(routes._put(settings, own())))


def test_a_hold_is_a_verdict_and_stores_the_model(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    model.verdict = decision_model.HOLD
    assert put(human, own()).status_code == 200
    assert len(rows(migrated)) == 1


def test_without_the_secret_key_nothing_is_called_or_stored(
    human: flow.Human, migrated: Engine, model: FakeModel, no_key: None
) -> None:
    answer = put(human, router())
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "secret_key_missing")
    assert model.calls == [] and rows(migrated) == []


# --- the limits ----------------------------------------------------------------------------------


def test_five_puts_an_hour_counted_before_the_body(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    """Guard: `_counted(PUTS, …)` before `_object` in `routes.decision_model.put_model`
    (without it, the five bodies that are no JSON are not counted and the sixth is called)."""
    for _ in range(5):
        assert error(put_raw(human, b"{"), 400)["details"] == {"fields": {"body": "json_invalid"}}
    limited = put(human, router())
    assert error(limited, 429)["code"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) > 0
    assert model.calls == [] and rows(migrated) == []
    # The PATCH is counted apart (below), and the GET and the DELETE not at all.
    assert human.get(PATH).status_code == 200
    assert human.delete(PATH).status_code == 204


def test_one_test_call_at_a_time_per_human(
    human: flow.Human, make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    """A second `PUT` while the first one's test call runs is `rate_limited` and calls nothing;
    another human's is not held up; once the first is answered a third goes through."""
    model.gate = threading.Event()
    other = flow.human(make_client, migrated, "other")
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(put, human, router())
        assert model.entered.wait(10)
        second = put(human, own())
        assert error(second, 429)["code"] == "rate_limited"
        model.gate.set()
        assert first.result(10).status_code == 200
    assert put(other, router()).status_code == 200
    assert put(human, own()).status_code == 200
    assert len(model.calls) == 3
    assert [r["change"] for r in records(migrated, human.id)] == ["set", "replaced"]


# --- replacing, the record, the day's count ------------------------------------------------------


def test_a_replacement_keeps_the_days_count_and_writes_one_record_each(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    assert put(human, router()).status_code == 200
    today = date.fromisoformat(human.get(PATH).json()["checks"]["day"])
    with migrated.begin() as conn:
        conn.execute(update(t.decision_model).values(checks_day=today, checks_used=7))
    [before] = rows(migrated)
    replaced = put(human, own(threshold=0.6)).json()
    assert replaced["checks"] == {"day": today.isoformat(), "used": 7}
    [after] = rows(migrated)
    assert after.set_at > before.set_at
    assert records(migrated, human.id) == [
        {"change": "set", "provider": "openrouter", "model": "jev"},
        {"change": "replaced", "provider": "custom", "model": "their-model"},
    ]
    everything = json.dumps(records(migrated, human.id))
    assert ROUTER_KEY not in everything and ENDPOINT not in everything


def test_set_at_grows_though_the_clock_stands_still(
    human: flow.Human, migrated: Engine, model: FakeModel, moment: Clock
) -> None:
    put(human, router())
    first = rows(migrated)[0].set_at
    put(human, router())
    assert rows(migrated)[0].set_at > first


# --- deleting -----------------------------------------------------------------------------------


def test_delete_removes_the_row_and_deletes_again_as_204(
    human: flow.Human, migrated: Engine, model: FakeModel, settings: Settings
) -> None:
    assert human.delete(PATH).status_code == 204  # nothing stored: no record
    put(human, own())
    assert human.delete(PATH).status_code == 204
    assert rows(migrated) == []
    assert human.delete(PATH).status_code == 204
    assert human.get(PATH).json()["configured"] is False
    assert [r["change"] for r in records(migrated, human.id)] == ["set", "removed"]


def test_delete_needs_no_key(
    make_client: ClientFactory, migrated: Engine, model: FakeModel, human: flow.Human
) -> None:
    put(human, router())
    keyless = make_client(secret_key=None)
    assert factory.login(keyless, human.id, engine=migrated).status_code == 200
    csrf = keyless.get("/api/v1/auth/session").json()["csrf_token"]
    keyless_human = flow.Human(keyless, csrf, human.id)
    assert keyless_human.get(PATH).json()["status"] == "unreadable"
    assert keyless_human.delete(PATH).status_code == 204
    assert rows(migrated) == []


# --- what is kept as a secret -------------------------------------------------------------------


def test_a_sealed_value_copied_to_another_row_or_field_does_not_open(
    human: flow.Human, make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    """Guard: the human's id and the column in `decision_model_store.field` (without them, a
    copied value opens and the copy reads `active`)."""
    other = flow.human(make_client, migrated, "other")
    put(human, own())
    put(other, own(endpoint="https://theirs.example.org/v1"))
    mine = {r.human_id: r for r in rows(migrated)}[human.id]
    with migrated.begin() as conn:  # their row with my endpoint, then my key as my endpoint
        conn.execute(
            update(t.decision_model)
            .where(t.decision_model.c.human_id == other.id)
            .values(endpoint_sealed=mine.endpoint_sealed)
        )
    assert other.get(PATH).json()["status"] == "unreadable"
    assert human.get(PATH).json()["status"] == "active"
    with migrated.begin() as conn:
        conn.execute(
            update(t.decision_model)
            .where(t.decision_model.c.human_id == human.id)
            .values(endpoint_sealed=mine.key_sealed)
        )
    assert human.get(PATH).json()["status"] == "unreadable"


def test_a_row_under_a_key_the_hub_lacks_is_told_by_its_key_id(
    human: flow.Human, make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    put(human, router())

    def as_hub(**env: Any) -> flow.Human:
        client = make_client(**env)
        assert factory.login(client, human.id, engine=migrated).status_code == 200
        csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
        return flow.Human(client, csrf, human.id)

    replaced = as_hub(secret_key=OTHER_KEY)
    assert replaced.get(PATH).json()["status"] == "unreadable"
    rotating = as_hub(secret_key=OTHER_KEY, secret_key_old=KEY)
    assert rotating.get(PATH).json()["status"] == "active"
    # A row whose key id names a key the hub holds, but sealed with another, does not open.
    with migrated.begin() as conn:
        conn.execute(update(t.decision_model).values(key_id=secretbox.key_id(OTHER_KEY)))
    assert replaced.get(PATH).json()["status"] == "unreadable"
    no_secret_in(replaced.get(PATH).text)


def test_status_disabled_follows_the_instance_the_list_and_the_operators_hosts(
    human: flow.Human, make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    put(human, router())

    def status_under(**env: Any) -> str:
        client = make_client(**env)
        assert factory.login(client, human.id, engine=migrated).status_code == 200
        found: str = client.get(f"/api/v1{PATH}").json()["status"]
        return found

    assert status_under(decision_model="off") == "disabled"
    assert status_under(decision_model="openrouter") == "active"
    with migrated.begin() as conn:
        conn.execute(update(t.decision_model).values(model="gone-from-the-list"))
    assert human.get(PATH).json()["status"] == "disabled"
    assert human.get(PATH).json()["name"] is None
    # An endpoint reached at an address only the operator's list allows.
    model.operator_network = True
    stored = put(human, own(endpoint=f"https://{OPERATOR_HOST}/v1")).json()
    assert stored["status"] == "active" and rows(migrated)[0].operator_host is True
    assert status_under(decision_model_hosts=()) == "disabled"
    assert status_under(decision_model="openrouter") == "disabled"
    with migrated.begin() as conn:
        conn.execute(update(t.decision_model).values(rejected=True))
    assert human.get(PATH).json()["status"] == "rejected"
    assert status_under(decision_model_hosts=()) == "disabled"  # disabled before rejected


# --- the step-up (§2.8.4) ------------------------------------------------------------------------


def test_a_put_needs_a_recent_factor_before_anything_is_called(
    human: flow.Human, migrated: Engine, model: FakeModel, moment: Clock
) -> None:
    secret, _ = enrol(human, moment)
    moment.move(minutes=11)
    answer = put(human, router())
    assert error(answer, 403)["details"]["reason"] == "step_up_required"
    assert model.calls == [] and rows(migrated) == []
    assert human.post("/auth/second-factor/verify", {"code": code_now(secret, moment.at)})
    assert put(human, router()).status_code == 200
    moment.move(minutes=11)
    assert human.delete(PATH).status_code == 204  # removing holds more: no step-up


# --- who may call -------------------------------------------------------------------------------


def _agent_call(client: Any, value: str, method: str, body: Any, served: str | None) -> Any:
    headers = {"Authorization": f"Bearer {value}", "Idempotency-Key": secrets.token_urlsafe(12)}
    if served is not None:
        headers["Maity-For"] = served
    return client.request(method, f"/api/v1{PATH}", json=body, headers=headers)


CALLS = [("GET", None), ("PUT", router()), ("PATCH", {"daily_limit": 10}), ("DELETE", None)]


def test_an_agent_a_proxy_and_a_bridge_are_humans_only(
    make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    put(owner, router())
    agent = flow.agent(make_client, owner)
    served, bridge = bridged(migrated, owner)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    proxy = Proxy(make_client(), factory.agent(migrated, project_id, owner.id, "proxy"))
    client = make_client()
    for method, body in CALLS:
        for answer in (
            _agent_call(agent.client, agent.credential, method, body, None),
            _agent_call(client, bridge.value, method, body, None),
            proxy.call(method, PATH, json.dumps(body) if body is not None else None),
        ):
            assert error(answer, 403)["details"]["reason"] == "humans_only", (method, answer.text)
        # `Maity-For` is taken on project routes only, before the caller's kind is looked at.
        carried = _agent_call(client, bridge.value, method, body, served.agent_id)
        assert error(carried, 400)["details"]["fields"] == {"Maity-For": "route"}
    assert len(model.calls) == 1 and len(rows(migrated)) == 1
    assert [r["change"] for r in records(migrated, owner.id)] == ["set"]


def test_a_runner_reads_and_writes_none(
    human: flow.Human, make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    runner = paired(make_client, human)
    client = make_client()
    for method, _ in CALLS:
        answer = runner_call(client, runner, method, f"/api/v1{PATH}")
        assert error(answer, 403)["code"] == "forbidden", (method, answer.text)
        assert "scope" not in answer.json()["error"].get("details", {})
    assert model.calls == []


def test_an_unconfirmed_account_reads_and_removes_and_its_put_waits(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    """§2.11.3: a `PUT` is `address_unconfirmed` before its body; `GET`, `DELETE` and a `PATCH`
    that holds more wait for nothing; a `PATCH` that would need the step-up waits."""
    put(human, own(threshold=0.8, daily_limit=50))
    mark_unconfirmed(migrated, human.id)
    assert refused(put(human, router()))
    assert refused(put_raw(human, b"{"))
    assert human.get(PATH).json()["configured"] is True
    assert human.patch(PATH, {"threshold": 0.95, "daily_limit": 10}).status_code == 200
    assert refused(human.patch(PATH, {"threshold": 0.7}))
    assert refused(human.patch(PATH, {"daily_limit": 11}))
    assert human.delete(PATH).status_code == 204
    assert len(model.calls) == 1


# --- PATCH --------------------------------------------------------------------------------------


def test_a_patch_changes_the_two_fields_calls_nothing_and_records_from_and_to(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    put(human, own(threshold=0.8, daily_limit=50))
    [before] = rows(migrated)
    changed = human.patch(PATH, {"threshold": 0.95, "daily_limit": 40})
    assert changed.status_code == 200, changed.text
    shown = changed.json()
    assert (shown["threshold"], shown["threshold_set"], shown["daily_limit"]) == (0.95, True, 40)
    [after] = rows(migrated)
    assert (after.set_at, after.checked_at, after.key_sealed) == (
        before.set_at,
        before.checked_at,
        before.key_sealed,
    )
    assert len(model.calls) == 1  # the PUT's alone
    # Sent as it is, or the owner's threshold cleared to an equal instance value: no record.
    assert human.patch(PATH, {"daily_limit": 40}).status_code == 200
    assert human.patch(PATH, {"threshold": 0.9}).status_code == 200
    assert human.patch(PATH, {"threshold": None}).json()["threshold_set"] is False
    assert records(migrated, human.id)[1:] == [
        {"change": "threshold", "provider": "custom", "model": "their-model", "from": 0.8,
         "to": 0.95},
        {"change": "daily_limit", "provider": "custom", "model": "their-model", "from": 50,
         "to": 40},
        {"change": "threshold", "provider": "custom", "model": "their-model", "from": 0.95,
         "to": 0.9},
    ]  # fmt: skip


def test_a_patch_needs_the_step_up_only_when_it_lets_more_through(
    human: flow.Human, migrated: Engine, model: FakeModel, moment: Clock
) -> None:
    """Guard: `loosens` in `routes.decision_model.patch_model` (asked always, a tightening is
    refused; asked never, a loosening goes through)."""
    secret, _ = enrol(human, moment)
    put(human, own(threshold=0.95, daily_limit=50))
    moment.move(minutes=11)
    for tighter in ({"threshold": 0.99}, {"daily_limit": 40}, {"threshold": 1, "daily_limit": 30}):
        assert human.patch(PATH, tighter).status_code == 200, tighter
    [kept] = rows(migrated)
    for looser in (
        {"threshold": 0.98},
        {"threshold": None},  # the instance's 0.9 is lower than the owner's 1
        {"daily_limit": 31},
        {"threshold": 1, "daily_limit": 31},  # one field looser refuses both
    ):
        answer = human.patch(PATH, looser)
        assert error(answer, 403)["details"]["reason"] == "step_up_required", looser
    assert rows(migrated) == [kept]
    assert human.post("/auth/second-factor/verify", {"code": code_now(secret, moment.at)})
    assert human.patch(PATH, {"threshold": None, "daily_limit": 500}).status_code == 200
    assert len(model.calls) == 1


def test_a_patch_names_what_it_does_not_take(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    assert error(human.patch(PATH, {"daily_limit": 10}), 404)["code"] == "not_found"
    put(human, own(form="chat"))
    assert error(human.patch(PATH, {}), 400)["details"] == {"reason": "empty"}
    put_only = {"provider": "custom", "endpoint": ENDPOINT, "key": "k", "model": "m",
                "form": "chat", "consent": True, "colour": 1}  # fmt: skip
    assert error(human.patch(PATH, put_only), 400)["details"] == {
        "fields": {
            **dict.fromkeys(
                ("provider", "endpoint", "key", "model", "form", "consent"), "put_only"
            ),
            "colour": "unknown",
        }
    }
    assert error(human.patch(PATH, {"daily_limit": 0}), 400)["details"] == {
        "fields": {"daily_limit": "out_of_range"}
    }
    for value in (0.9, 2, "x"):  # the chat form takes no threshold but null
        answer = human.patch(PATH, {"threshold": value})
        assert error(answer, 400)["details"] == {"fields": {"threshold": "not_for_form"}}
    assert human.patch(PATH, {"threshold": None}).status_code == 200
    assert error(human.patch(PATH, ["x"]), 400)["code"] == "invalid"
    assert len(model.calls) == 1
    no_secret_in(human.patch(PATH, put_only).text)


def test_a_patch_is_taken_whatever_the_status(
    human: flow.Human, make_client: ClientFactory, migrated: Engine, model: FakeModel
) -> None:
    put(human, router())
    keyless = make_client(secret_key=None)
    assert factory.login(keyless, human.id, engine=migrated).status_code == 200
    csrf = keyless.get("/api/v1/auth/session").json()["csrf_token"]
    lacking = flow.Human(keyless, csrf, human.id)
    changed = lacking.patch(PATH, {"daily_limit": 100})
    assert changed.status_code == 200, changed.text
    assert changed.json()["status"] == "unreadable"


def test_twenty_patches_an_hour_apart_from_the_puts(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    """Guard: `_counted(PATCHES, …)` before `_object` in `routes.decision_model.patch_model`."""
    put(human, router())
    for _ in range(20):
        assert error(human.raw("PATCH", PATH, b"{"), 400)["code"] == "invalid"
    assert error(human.patch(PATH, {"daily_limit": 10}), 429)["code"] == "rate_limited"
    assert put(human, router()).status_code == 200  # the PUTs count apart
    assert rows(migrated)[0].daily_limit == 500


# --- the records, the bell, the export (§18.1, §2.9) ---------------------------------------------


def titles(who: flow.Human) -> list[str]:
    found = who.get("/me/notifications").json()["items"]
    return [i["title"] for i in found if i["kind"] == "security"]


def test_what_lets_more_through_is_a_security_item_and_what_holds_more_is_not(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    """§18.1: `set`, `replaced`, `removed`, a threshold lowered, a daily limit raised; a
    threshold raised, a daily limit lowered and `rejected` are records alone, in the bell and
    in the SQL that leaves them out of the pinned block (`items.records_without_item`)."""
    from maity_hub.notifications import items
    from maity_hub.notifications import records as account_records

    put(human, router())
    put(human, own(threshold=0.8, daily_limit=50))
    human.patch(PATH, {"threshold": 0.95, "daily_limit": 40})  # holds more: no item
    human.patch(PATH, {"threshold": 0.85, "daily_limit": 60})  # lets more through
    with migrated.begin() as conn:
        account_records.decision_model_changed(conn, human.id, "rejected", "custom", "their-model")
    human.delete(PATH)
    assert sorted(titles(human)) == sorted(
        [
            "Decision model set: jev (openrouter)",
            "Decision model replaced: their-model (custom)",
            "Decision model threshold lowered: 0.95 to 0.85",
            "Decision model daily limit raised: 40 to 60",
            "Decision model removed",
        ]
    )
    with migrated.connect() as conn:
        left_out = conn.execute(
            select(t.account_record.c.data).where(
                t.account_record.c.human_id == human.id, items.records_without_item()
            )
        ).scalars()
        assert sorted((d["change"], d.get("to")) for d in left_out) == [
            ("daily_limit", 40),
            ("rejected", None),
            ("threshold", 0.95),
        ]
    everything = json.dumps(records(migrated, human.id)) + json.dumps(titles(human))
    no_secret_in(everything)


def test_a_lowered_threshold_reads_each_value_apart(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    """Guard: `repr` in `items._number` (with six digits, `:g`, the title read `0.9 to 0.9`)."""
    put(human, own(threshold=0.9000002))
    assert human.patch(PATH, {"threshold": 0.9000001}).status_code == 200
    assert "Decision model threshold lowered: 0.9000002 to 0.9000001" in titles(human)


def test_a_number_in_a_title_is_as_short_as_reads_back() -> None:
    from maity_hub.notifications import items

    assert [items._number(v) for v in (0.9, 0.85, 1.0, 1, 500, 0.9000001)] == [
        "0.9", "0.85", "1", "1", "500", "0.9000001"
    ]  # fmt: skip
    assert [items._number(v) for v in (None, True, "0.9")] == ["", "", ""]


def test_a_refused_put_or_patch_and_a_delete_of_nothing_write_no_record(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    human.delete(PATH)
    put(human, router(key=None))
    model.verdict, model.reason = None, "refused"
    put(human, router())
    assert records(migrated, human.id) == [] and titles(human) == []
    model.verdict = decision_model.DELIVER
    put(human, router())
    human.patch(PATH, {"colour": 1})
    human.patch(PATH, {"daily_limit": 500})  # the value in effect stays
    assert [r["change"] for r in records(migrated, human.id)] == ["set"]


def test_the_export_holds_the_model_without_its_key_or_endpoint(
    human: flow.Human, migrated: Engine, model: FakeModel
) -> None:
    put(human, own(threshold=0.8))
    human.patch(PATH, {"daily_limit": 60})
    exported = human.get("/me/export")
    assert exported.status_code == 200, exported.text
    body = exported.json()
    shown = human.get(PATH).json()
    del shown["available"]
    assert body["decision_model"] == shown
    assert shown["provider"] == "custom" and shown["threshold"] == 0.8
    kept = [r["data"] for r in body["account_records"] if r["type"] == "decision_model_changed"]
    assert kept == [
        {"change": "set", "provider": "custom", "model": "their-model"},
        {"change": "daily_limit", "provider": "custom", "model": "their-model", "from": 500,
         "to": 60},
    ]  # fmt: skip
    no_secret_in(exported.text)
