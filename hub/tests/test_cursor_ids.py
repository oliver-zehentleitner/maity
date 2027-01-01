"""docs/api.md §1.4: a time cursor (`paging.cursor`) whose id holds a lone surrogate or a NUL
is refused as 400 `invalid` on every route that reads one, before its id reaches a query.
Such an id is no text a driver binds: a lone surrogate does not encode as UTF-8 and
PostgreSQL refuses a NUL in text, so the client got a 500 (tsk-tjjgzhepgpdp). Each case
first pages with a well-formed id under the same scope, so the refusal is the id's and not
a cursor bound to other filters. The same for the cursor's time, below: one without a zone
or out of range in UTC (tsk-vve8mbd2hh9x)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from maity_hub import contacts, paging
from maity_hub.errors import ApiError
from maity_hub.routes.conversations import _BAND_ORDER
from tests import flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"

# Each route that reads a time cursor: its path, the scope it binds the cursor to, and how
# its id is built from a card-like id (some carry more than an id in it).
ROUTES: dict[str, tuple[str, str | None, str]] = {
    "tasks-updated": (
        f"{PROJECT}/tasks?order=updated",
        paging.scope(
            status="all",
            kind=None,
            label=None,
            needs=None,
            holder=None,
            assigned_to=None,
            area=None,
            parent=None,
            closed_after=None,
            order="updated",
        ),
        "{}",
    ),
    "runner-enrollments": ("/runners/enrollments", None, "{}"),
    "conversations": (
        f"{PROJECT}/conversations",
        paging.scope(observed=False, bands=_BAND_ORDER),
        "0\x1f{}",
    ),
    "takeovers": (f"{PROJECT}/takeovers", paging.scope(status="open", task_id=None), "{}"),
    "admin-reports": (
        "/admin/reports",
        paging.scope(list="admin/reports", status="all", type=None),
        "0:{}",
    ),
    "contacts": ("/me/contacts", paging.scope(list=contacts.CONTACTS), "{}"),
    "admin-orgs": ("/admin/orgs", paging.scope(list="admin/orgs", q=None, suspended=None), "{}"),
    "maintenance-changes": ("/admin/maintenance/changes", None, "{}"),
}


@pytest.fixture
def admin(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """The instance admin (the earliest account), owner of a project."""
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("bad", ["tsk-\ud800x", "tsk-\x00x"], ids=["lone-surrogate", "nul"])
def test_a_cursor_whose_id_no_driver_binds_is_invalid(
    admin: flow.Human, route: str, bad: str
) -> None:
    path, bound, shape = ROUTES[route]
    at = datetime.now(UTC)
    joiner = "&" if "?" in path else "?"
    good = admin.get(f"{path}{joiner}cursor={paging.cursor(at, shape.format('tsk-x'), bound)}")
    assert good.status_code == 200, good.text
    refused = admin.get(f"{path}{joiner}cursor={paging.cursor(at, shape.format(bad), bound)}")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "invalid"
    assert refused.json()["error"]["details"]["fields"] == {"cursor": "invalid"}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("", True),
        ("tsk-x", True),
        ("tsk-\U0001f600x", True),  # an astral character: JSON's surrogate pair, decoded
        ("\U0010ffff", True),
        (chr(0xE000), True),  # a private-use character next to the surrogates
        ("tsk-\x00x", False),
        ("tsk-\ud800x", False),  # a lone high half
        ("tsk-\udfffx", False),  # a lone low half
        # Both halves, as two characters: UTF-8 takes neither.
        (f"tsk-{chr(0xD83D)}{chr(0xDE00)}x", False),
        (None, False),
        (["tsk-x"], False),
    ],
)
def test_a_bindable_text_is_one_without_a_nul_or_a_surrogate(text: Any, expected: bool) -> None:
    """`paging.bindable`: what a driver binds as text, on every database (tsk-tjjgzhepgpdp)."""
    assert paging.bindable(text) is expected


# --- the cursor's time (tsk-vve8mbd2hh9x) ---------------------------------------------------
#
# A time cursor whose time has no zone, or lies out of the datetime range once in UTC, is
# refused as 400 `invalid` on every route that reads one. Bound to a query, either failed in
# `UtcDateTime` and the client got a 500; the two conversation lists compare the time in
# Python, where a naive one failed against a stored time of the cursor's band; the
# organisations' list does not use the time and took any.

# No cursor the hub gave: `paging.cursor` writes every time with its offset, `+00:00`.
TIMES_REFUSED = {
    "naive": "2026-11-01T12:00:00",
    "date only": "2026-11-01",
    "year 1 at +14:00": "0001-01-01T00:00:00+14:00",
    "year 9999 at -14:00": "9999-12-31T23:59:59-14:00",
}

# Every route that reads a time cursor, one name per route: `paging.uncursor` has 20 callers,
# two of which serve two routes each (the claim requests, the contacts).
TIME_ROUTES = (
    "tasks-updated",
    "card-history",
    "card-notes",
    "claim-requests",
    "project-claim-requests",
    "runner-enrollments",
    "conversations",
    "me-conversations",
    "cross-chats",
    "agent-chats",
    "takeovers",
    "pending-attachments",
    "admin-reports",
    "me-reports",
    "contacts",
    "contact-of",
    "admin-orgs",
    "admin-registrations",
    "maintenance-changes",
    "memory",
    "invitations",
    "jour-fixe-rounds",
)


def _time_routes(
    human_id: str, project_id: str, card_id: str
) -> dict[str, tuple[str, str | None, str]]:
    """`ROUTES`, and the routes it lacks, as the instance admin `human_id` reads them in its
    project `project_id` with the card `card_id`. The conversation lists name the band of
    chats without unread or pin (3), where the admin's chat with its agent is, so the
    cursor's time is compared with that chat's."""
    bands = paging.scope(observed=False, bands=_BAND_ORDER)
    return {
        **ROUTES,
        "conversations": (f"{PROJECT}/conversations", bands, "3\x1f{}"),
        "me-conversations": (
            "/me/conversations",
            paging.scope(me=True, observed=False, bands=_BAND_ORDER),
            "3\x1fmaintainer/maity\x1f{}",
        ),
        "card-history": (f"{PROJECT}/tasks/{card_id}/history", None, "{}"),
        "card-notes": (f"{PROJECT}/tasks/{card_id}/notes", paging.scope(state="open"), "{}"),
        "claim-requests": ("/claim-requests", paging.scope(list="all"), "{}"),
        "project-claim-requests": (
            f"{PROJECT}/claim-requests",
            paging.scope(list="project", project=project_id),
            "{}",
        ),
        "cross-chats": ("/me/cross-chats", paging.scope(reader=human_id), "{}"),
        "agent-chats": (
            "/me/agent-chats",
            paging.scope(reader=human_id, list="agent-chats"),
            "{}",
        ),
        "pending-attachments": (
            f"{PROJECT}/attachments?status=pending",
            paging.scope(uploaded_by=None),
            "{}",
        ),
        "me-reports": ("/me/reports", paging.scope(list="me/reports"), "{}"),
        "contact-of": ("/me/contact-of", paging.scope(list=contacts.CONTACT_OF), "{}"),
        "admin-registrations": ("/admin/registrations", "registrations", "{}"),
        "memory": (f"{PROJECT}/memory", None, "{}"),
        "invitations": (f"{PROJECT}/invitations", None, "{}"),
        "jour-fixe-rounds": (
            f"{PROJECT}/jour-fixe/rounds",
            paging.scope(status=None, series=None),
            "{}",
        ),
    }


@pytest.fixture
def swept(
    make_client: ClientFactory, migrated: Engine, tmp_path: Path
) -> tuple[flow.Human, dict[str, tuple[str, str | None, str]]]:
    """The instance admin of a hub with an attachment store, owner of a project with a card
    and an agent, so its conversation lists hold a chat; and the routes it reads."""
    blobs = tmp_path / "blobs"
    blobs.mkdir()

    def stored(**overrides: Any) -> TestClient:
        return make_client(attachment_dir=blobs, **overrides)

    human = flow.human(stored, migrated)
    project = flow.project(human)
    flow.agent(make_client, human)
    card = human.post(f"{PROJECT}/tasks", {"title": "A card"})
    assert card.status_code == 201, card.text
    return human, _time_routes(human.id, project["id"], card.json()["id"])


def test_the_sweep_names_every_route() -> None:
    assert set(TIME_ROUTES) == set(_time_routes("hum-x", "prj-x", "tsk-x"))
    assert len(TIME_ROUTES) == len(set(TIME_ROUTES)) == 22


@pytest.mark.parametrize("route", TIME_ROUTES)
def test_a_cursor_whose_time_has_no_zone_or_is_out_of_range_is_invalid(
    swept: tuple[flow.Human, dict[str, tuple[str, str | None, str]]], route: str
) -> None:
    admin, routes = swept
    path, bound, shape = routes[route]
    row_id = shape.format("tsk-x")
    joiner = "&" if "?" in path else "?"
    # The time is now: on a list newest first every row lies after it, so the conversation
    # lists compare it with the chat's time.
    given = paging.cursor(datetime.now(UTC), row_id, bound)
    good = admin.get(f"{path}{joiner}cursor={given}")
    assert good.status_code == 200, good.text
    for name, time in TIMES_REFUSED.items():
        forged = paging.encode_cursor([time, row_id] + ([bound] if bound is not None else []))
        refused = admin.get(f"{path}{joiner}cursor={forged}")
        assert refused.status_code == 400, (name, refused.text)
        assert refused.json()["error"]["code"] == "invalid", name
        assert refused.json()["error"]["details"]["fields"] == {"cursor": "invalid"}, name


@pytest.mark.parametrize("time", TIMES_REFUSED.values(), ids=list(TIMES_REFUSED))
@pytest.mark.parametrize("bound", [None, "0123456789abcdef"])
def test_uncursor_refuses_a_time_without_a_zone_or_out_of_range(
    time: str, bound: str | None
) -> None:
    text = paging.encode_cursor([time, "tsk-x"] + ([bound] if bound is not None else []))
    with pytest.raises(ApiError) as refused:
        paging.uncursor(text, bound)
    assert (refused.value.status, refused.value.code) == (400, "invalid")
    assert refused.value.details["fields"] == {"cursor": "invalid"}


def test_uncursor_gives_a_time_with_a_zone_back_in_utc() -> None:
    """The hub's own cursor comes back as the time it was made from, and makes the same
    cursor again; a time at another offset, which the hub does not write, is the same
    moment in UTC."""
    at = datetime(2026, 11, 1, 12, 0, 0, 123456, tzinfo=UTC)
    for bound in (None, "0123456789abcdef"):
        own = paging.cursor(at, "tsk-x", bound)
        back, row_id = paging.uncursor(own, bound)
        assert (back, row_id) == (at, "tsk-x")
        assert back.utcoffset() == timedelta(0)
        assert paging.cursor(back, row_id, bound) == own
    for written in ("2026-11-01T12:00:00.123456+00:00", "2026-11-01T14:00:00.123456+02:00"):
        back, _ = paging.uncursor(paging.encode_cursor([written, "tsk-x"]))
        assert back == at
        assert back.isoformat() == "2026-11-01T12:00:00.123456+00:00"
