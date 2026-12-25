"""The answers `errors.forge_refusal_for` and `errors.probe_unavailable` give, pinned byte for byte
at every route that gives them (§11.4): status, `Maity-Error`, no `Retry-After`, and the body's
exact bytes. Written against the copies these helpers replaced; they pass unchanged after it."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import clock, contract_text, errors, forge, probe
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_contract_text import contract
from tests.test_forge_org_links import (
    FakeApp,
    FakeForge,
    _cached_export,
    _confirm,
    _observed_then_not_admin,
    _operators,
    _org_link,
    _readers,
)
from tests.test_forge_org_links import app as app  # noqa: F401  (the fixtures)
from tests.test_forge_org_links import owner as owner  # noqa: F401
from tests.test_forge_org_links import repo as repo  # noqa: F401
from tests.test_forge_org_links import settings as settings  # noqa: F401
from tests.test_project_images import FakeForge as ImageForge

AT = datetime(2099, 11, 3, 12, 0, tzinfo=UTC)
AT_TEXT = "2099-11-03T12:00:00Z"
NOT_CONFIGURED = "no forge access covers this repository"
NO_ANSWER = "the forge did not answer"
SPENT = "the forge's rate limit is spent"
KTW = "the Keep the Why export could not be read"
ISSUE_URL = "https://github.com/acme/private-thing/issues/5"

PROBE = "/projects/maintainer/maity/probe?branch=main"
CONTRACT = "/projects/maintainer/maity/contract"
EXPORT = "/projects/maintainer/maity/keep-the-why/export"
BODIES = "/projects/maintainer/maity/keep-the-why/bodies"
WHY = "/projects/maintainer/maity/keep-the-why"
IMPORT = "/projects/maintainer/maity/tasks/import"
LOGO = "/projects/maintainer/maity/logo"


def _bytes(code: str, message: str, details: dict[str, Any]) -> bytes:
    """The body as the hub renders it (`JSONResponse`): compact, UTF-8, keys in envelope order."""
    body = {"error": {"code": code, "message": message, "details": details}}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


def _canonical(value: Any) -> str:
    """JSON with sorted keys: key order drops out, a type does not (`true` is not `1`)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _same_json(got: Any, expected: Any) -> bool:
    return _canonical(got) == _canonical(expected)


def _pinned(answer: Any, status: int, code: str, message: str, details: dict[str, Any]) -> None:
    """`details.last` compares as canonical JSON: its keys follow the stored observation, whose
    order the database keeps (PostgreSQL's jsonb sorts them), not the 200 answer's, while every
    value keeps its JSON type. Every other byte is pinned: the expected `last` is laid out in the
    received key order, its values all taken from the expected side, and the whole body compared."""
    where = answer.request.url
    assert answer.status_code == status, (where, answer.text)
    assert answer.headers["Maity-Error"] == code, where
    assert "Retry-After" not in answer.headers, where
    if "last" in details:
        got = answer.json()["error"]["details"]
        assert "last" in got, (where, answer.text)
        assert _same_json(got["last"], details["last"]), (where, answer.text)
        expected_last = details["last"]
        details = {**details, "last": {key: expected_last[key] for key in got["last"]}}
    assert answer.content == _bytes(code, message, details), (where, answer.text)


def _not_configured(answer: Any, details: dict[str, Any]) -> None:
    _pinned(answer, 409, "probe_not_configured", NOT_CONFIGURED, details)


def _unavailable(answer: Any, details: dict[str, Any], message: str = NO_ANSWER) -> None:
    _pinned(answer, 503, "probe_unavailable", message, details)


def _task_contract(card_id: str) -> str:
    return f"/projects/maintainer/maity/tasks/{card_id}/contract"


def _imported(who: flow.Human) -> Any:
    return who.post(IMPORT, {"issue_url": ISSUE_URL})


def _spent_error(*_: Any, **__: Any) -> None:
    raise forge.ForgeUnavailableError("spent", rate_limited=True, retry_at=AT)


def _down_error(*_: Any, **__: Any) -> None:
    raise forge.ForgeUnavailableError("the forge did not answer: timeout")


# --- forge_refusal_for: every reader, every route ------------------------------------------------


@pytest.mark.parametrize(
    ("status", "checked", "ok", "specific"),
    [
        ("not_admin", timedelta(minutes=1), None, "installation_not_admin"),
        ("suspended", timedelta(minutes=1), timedelta(minutes=1), "installation_suspended"),
        ("removed", timedelta(minutes=1), timedelta(minutes=1), "installation_removed"),
    ],
)
def test_a_link_that_serves_nothing_is_answered_by_reader_on_every_route(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    make_client: ClientFactory,
    status: str,
    checked: timedelta,
    ok: timedelta | None,
    specific: str,
) -> None:
    card_id = contract(owner, section="6.2")
    _org_link(migrated, owner.id, status=status, checked=checked, ok=ok)
    _confirm(owner)
    admin, guest = _readers(owner, make_client, migrated)
    reads = (PROBE, CONTRACT, _task_contract(card_id), EXPORT, BODIES, WHY)
    for path in reads:
        _not_configured(owner.get(path), {"reason": specific})
        _not_configured(admin.get(path), {"reason": "installation_link_invalid"})
        _not_configured(guest.get(path), {})
    _not_configured(_imported(owner), {"reason": specific})
    _not_configured(_imported(admin), {"reason": "installation_link_invalid"})


def test_an_unanswered_owner_check_is_answered_by_reader_on_every_route(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    make_client: ClientFactory,
) -> None:
    card_id = contract(owner, section="6.2")
    _org_link(migrated, owner.id, checked=timedelta(minutes=2), ok=timedelta(minutes=12))
    _confirm(owner)
    admin, guest = _readers(owner, make_client, migrated)
    for path in (PROBE, CONTRACT, _task_contract(card_id)):
        _unavailable(owner.get(path), {})
    _unavailable(_imported(owner), {})
    for path in (EXPORT, BODIES, WHY):
        _pinned(owner.get(path), 503, "ktw_unavailable", KTW, {"reason": "forge_unavailable"})
    for path in (PROBE, CONTRACT, _task_contract(card_id), EXPORT, BODIES, WHY):
        _not_configured(admin.get(path), {"reason": "installation_link_invalid"})
        _not_configured(guest.get(path), {})
    _not_configured(_imported(admin), {"reason": "installation_link_invalid"})


def test_the_probes_refusal_to_the_confirmer_carries_the_last_observation(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    make_client: ClientFactory,
) -> None:
    link = _org_link(migrated, owner.id, checked=timedelta(minutes=9), ok=timedelta(minutes=9))
    _confirm(owner)
    seen = owner.get(PROBE)
    assert seen.status_code == 200, seen.text
    last = {**seen.json()["branch"], "observed_at": seen.json()["observed_at"]}
    _set_unanswered(migrated, link)
    admin, guest = _readers(owner, make_client, migrated)
    _unavailable(owner.get(PROBE + "&max_age=0"), {"last": last})
    _not_configured(admin.get(PROBE + "&max_age=0"), {"reason": "installation_link_invalid"})
    _not_configured(guest.get(PROBE + "&max_age=0"), {})


def _set_unanswered(engine: Engine, link_id: str) -> None:
    """The link checked a minute ago without an answer, its last success 11 minutes old."""
    with engine.begin() as conn:
        conn.execute(
            update(t.forge_link)
            .where(t.forge_link.c.id == link_id)
            .values(
                checked_at=clock.now() - timedelta(minutes=1),
                owner_ok_at=clock.now() - timedelta(minutes=11),
            )
        )


def test_a_repository_that_moved_after_such_a_link_is_answered_by_reader_on_the_why(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    make_client: ClientFactory,
) -> None:
    _org_link(migrated, owner.id, checked=timedelta(minutes=1), ok=timedelta(minutes=12))
    _confirm(owner)
    admin, guest = _readers(owner, make_client, migrated)
    for who in (owner, admin, guest):
        _operators(who)
    _cached_export(migrated)
    repo.moved = True
    for path in (WHY, EXPORT, BODIES):
        _not_configured(owner.get(path), {"reason": "repository_moved"})
        _not_configured(admin.get(path), {"reason": "repository_moved"})
        _not_configured(guest.get(path), {})


# --- probe_unavailable: every copy -----------------------------------------------------------


@pytest.mark.parametrize("spent", [True, False])
def test_the_contract_reads_answer_an_unanswering_forge(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    spent: bool,
) -> None:
    card_id = contract(owner, section="6.2")
    _org_link(migrated, owner.id)
    _confirm(owner)
    failing = _spent_error if spent else _down_error
    monkeypatch.setattr(contract_text, "read", failing)
    monkeypatch.setattr(contract_text, "read_whole", failing)
    details = {"retry_at": AT_TEXT} if spent else {}
    _unavailable(owner.get(_task_contract(card_id)), details)
    _unavailable(owner.get(CONTRACT), details)


@pytest.mark.parametrize("spent", [True, False])
def test_the_import_answers_an_unanswering_forge(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    spent: bool,
) -> None:
    _org_link(migrated, owner.id)
    _confirm(owner)
    monkeypatch.setattr(forge.Forge, "issue", _spent_error if spent else _down_error)
    _unavailable(_imported(owner), {"retry_at": AT_TEXT} if spent else {})


@pytest.mark.parametrize("spent", [True, False])
def test_the_probe_answers_an_unread_visibility_after_such_a_link(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    spent: bool,
) -> None:
    _observed_then_not_admin(owner, migrated)
    if spent:
        monkeypatch.setattr(forge.Forge, "require_covered", _spent_error)
    else:
        repo.down = True
    _unavailable(owner.get(PROBE), {"retry_at": AT_TEXT} if spent else {})


@pytest.mark.parametrize("spent", [True, False])
@pytest.mark.parametrize("observed", [True, False])
def test_the_probe_answers_an_unanswering_forge_with_what_it_last_saw(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    spent: bool,
    observed: bool,
) -> None:
    _org_link(migrated, owner.id)
    _confirm(owner)
    details: dict[str, Any] = {}
    if observed:
        seen = owner.get(PROBE)
        assert seen.status_code == 200, seen.text
        details["last"] = {**seen.json()["branch"], "observed_at": seen.json()["observed_at"]}
    if spent:
        details["retry_at"] = AT_TEXT
    monkeypatch.setattr(probe, "observe", _spent_error if spent else _down_error)
    _unavailable(owner.get(PROBE + "&max_age=0"), details)


def test_an_image_the_forge_does_not_answer_for_is_probe_unavailable(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    images = ImageForge(monkeypatch)
    images.forge_down = True
    _unavailable(owner.get(LOGO), {})


def test_the_views_reads_answer_a_spent_budget_with_their_own_message(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _org_link(migrated, owner.id)
    _confirm(owner)
    monkeypatch.setattr(forge.Forge, "retry_at", lambda _self: AT)
    for path in (EXPORT, BODIES):
        _unavailable(owner.get(path), {"retry_at": AT_TEXT}, SPENT)


@pytest.mark.parametrize("spent", [True, False])
def test_the_why_after_such_a_link_answers_an_unread_visibility(
    owner: flow.Human,  # noqa: F811
    app: FakeApp,  # noqa: F811
    repo: FakeForge,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    spent: bool,
) -> None:
    """A spent budget is `_spent`'s answer; one without `retry_at` stays `ktw_unavailable`."""
    _org_link(migrated, owner.id, checked=timedelta(minutes=1), ok=timedelta(minutes=12))
    _confirm(owner)
    _operators(owner)
    _cached_export(migrated)
    if spent:
        monkeypatch.setattr(forge.Forge, "require_covered", _spent_error)
        _unavailable(owner.get(WHY), {"retry_at": AT_TEXT}, SPENT)
    else:
        repo.down = True
        _pinned(owner.get(WHY), 503, "ktw_unavailable", KTW, {"reason": "forge_unavailable"})


# --- _pinned itself: key order drops out, a JSON type does not -----------------------------------


class _Answer:
    """What `_pinned` reads off a response, built from a body's bytes."""

    def __init__(self, body: bytes) -> None:
        self.request = type("Request", (), {"url": PROBE})()
        self.status_code = 503
        self.headers = {"Maity-Error": "probe_unavailable"}
        self.content = body
        self.text = body.decode()

    def json(self) -> Any:
        return json.loads(self.content)


def test_pinned_takes_last_with_its_keys_reordered_but_not_with_a_changed_type() -> None:
    last = {"name": "main", "found": True, "observed_at": AT_TEXT}
    expected = {"last": last, "retry_at": AT_TEXT}
    reordered = {"observed_at": AT_TEXT, "found": True, "name": "main"}
    assert list(reordered) != list(last)
    reordered_body = {"last": reordered, "retry_at": AT_TEXT}
    _unavailable(_Answer(_bytes("probe_unavailable", NO_ANSWER, reordered_body)), expected)
    for found in (1, False):
        assert found == last["found"] or found is False  # 1 == True in Python: the trap itself
        changed = {"last": {**last, "found": found}, "retry_at": AT_TEXT}
        with pytest.raises(AssertionError):
            _unavailable(_Answer(_bytes("probe_unavailable", NO_ANSWER, changed)), expected)
    assert _same_json(reordered, last)
    assert not _same_json({**last, "found": 1}, last)
    assert not _same_json({**last, "found": False}, last)


# --- the helpers themselves: an argument dropped shows ------------------------------------------


def _envelope(error: errors.ApiError) -> tuple[int, str, str, dict[str, Any]]:
    return error.status, error.code, error.message, error.details


def test_probe_unavailable_carries_its_message_details_and_retry_at() -> None:
    assert _envelope(errors.probe_unavailable()) == (503, "probe_unavailable", NO_ANSWER, {})
    carried = errors.probe_unavailable(AT, {"last": {"found": True}}, message=SPENT)
    assert _envelope(carried) == (
        503,
        "probe_unavailable",
        SPENT,
        {"last": {"found": True}, "retry_at": AT_TEXT},
    )
    assert list(carried.details) == ["last", "retry_at"]  # the order the probe answered in


class _Mine:
    def __init__(self, admin: bool, confirmed_by: str | None) -> None:
        self.admin = admin
        self.project = type(
            "Project",
            (),
            {"repository_owner_confirmed": True, "repository_confirmed_by": confirmed_by},
        )()

    def may(self, scope: str) -> bool:
        return self.admin and scope == "project:admin"


class _Caller:
    kind = "human"
    principal_id = "hum-confirmer"


def test_forge_refusal_for_reads_the_reader_and_carries_details_and_views() -> None:
    caller, last = _Caller(), {"last": {"found": True}}
    confirmer = _Mine(admin=True, confirmed_by="hum-confirmer")
    other_admin = _Mine(admin=True, confirmed_by="hum-other")
    guest = _Mine(admin=False, confirmed_by="hum-other")
    unanswered = errors.ORG_UNANSWERED
    probed = errors.forge_refusal_for(caller, confirmer, unanswered, details=last)
    assert _envelope(probed) == (503, "probe_unavailable", NO_ANSWER, last)
    viewed = errors.forge_refusal_for(caller, confirmer, unanswered, views=True, details=last)
    assert _envelope(viewed) == (503, "ktw_unavailable", KTW, {"reason": "forge_unavailable"})
    invalid = errors.forge_refusal_for(caller, other_admin, unanswered)
    assert invalid.details == {"reason": "installation_link_invalid"}
    assert errors.forge_refusal_for(caller, guest, unanswered).details == {}
    assert errors.forge_refusal_for(caller, other_admin, "no_grant").details == {
        "reason": "no_grant"
    }
