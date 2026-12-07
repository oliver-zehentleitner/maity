"""Unread chats in the resume text and on a `maity wait` timeout (docs/api.md §5.2, §13)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

import fakehub
import pytest
from test_onboarding import packet

from maity import cli, onboarding
from maity import session as session_module

CHATS = "/api/v1/projects/oliver/maity/conversations"


def _chat(id_: str, unread: int | None, mentions: int = 0, **more: Any) -> dict[str, Any]:
    return {"id": id_, "kind": "group", "title": None, "unread": unread,
            "mentions_unread": mentions, **more}  # fmt: skip


def test_the_resume_lists_each_chat_with_unread_messages() -> None:
    conversations = [
        _chat("cnv-1", 4, 1, title="Launch"),
        _chat("agt-b", 0, kind="direct"),  # read
        _chat("cnv-2", None),  # an owner reading along has no unread count
        _chat("cnv-3", 2),
    ]
    text = onboarding.render({**packet(), "conversations": conversations})
    block = text.split("Unread chats:\n", 1)[1].split("\n\n", 1)[0]
    assert block.splitlines() == [
        "  Launch cnv-1 (4 unread, 1 mentions): maity chat cnv-1",
        "  group cnv-3 (2 unread, 0 mentions): maity chat cnv-3",
    ]


def test_each_chat_quotes_its_own_meat_proxy_notes() -> None:
    wolfgang = {
        "member_id": "hum-w",
        "handle": "wolfgang",
        "meat_proxy_note": "Lead me.\nStep by step.",
    }
    conversations = [
        _chat("cnv-on", 1, meat_proxy=[wolfgang]),
        _chat("cnv-off", 1, meat_proxy=[]),
        _chat("cnv-null", 1, meat_proxy=None),
    ]
    text = onboarding.render({**packet(), "conversations": conversations})
    block = text.split("Unread chats:\n", 1)[1].split("\n\n", 1)[0]
    assert block.splitlines() == [
        "  group cnv-on (1 unread, 0 mentions): maity chat cnv-on",
        "    wolfgang here:",
        "    > Lead me.",
        "    > Step by step.",
        "  group cnv-off (1 unread, 0 mentions): maity chat cnv-off",
        "  group cnv-null (1 unread, 0 mentions): maity chat cnv-null",
    ]


def test_a_meat_proxy_entry_without_a_note_prints_nothing() -> None:
    people = [{"member_id": "hum-a", "handle": "ann", "meat_proxy_note": None},
              {"member_id": "hum-b", "handle": "bo", "meat_proxy_note": "  "}]  # fmt: skip
    text = onboarding.render({**packet(), "conversations": [_chat("cnv-1", 1, meat_proxy=people)]})
    assert "here:" not in text


def test_a_read_chat_prints_no_meat_proxy_note() -> None:
    wolfgang = {"member_id": "hum-w", "handle": "wolfgang", "meat_proxy_note": "Lead me."}
    text = onboarding.render(
        {**packet(), "conversations": [_chat("cnv-1", 0, meat_proxy=[wolfgang])]}
    )
    assert "wolfgang here:" not in text


def test_past_ten_chats_the_rest_are_counted() -> None:
    conversations = [_chat(f"cnv-{n}", 1) for n in range(13)]
    text = onboarding.render({**packet(), "conversations": conversations})
    block = text.split("Unread chats:\n", 1)[1].split("\n\n", 1)[0].splitlines()
    assert len(block) == onboarding.UNREAD_CHATS + 1
    assert block[-1] == "  … 3 more: maity chats"


def test_nothing_unread_prints_no_section() -> None:
    text = onboarding.render({**packet(), "conversations": [_chat("cnv-1", 0)]})
    assert "Unread chats" not in text


def test_a_chat_title_is_cleaned() -> None:
    text = onboarding.render({**packet(), "conversations": [_chat("cnv-1", 1, title="x\x1b[2Jy")]})
    assert "\x1b" not in text and "cnv-1 (1 unread" in text


def test_wait_names_unread_chats_on_a_timeout(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    items = [_chat("cnv-1", 4, 1), _chat("cnv-2", 2), _chat("agt-b", 0, kind="direct")]
    fake.routes[("GET", CHATS)] = lambda seen: (200, {"items": items, "next_cursor": None})
    assert cli.main(["wait", "--timeout", "4"]) == session_module.EXIT_TIMEOUT
    err = capsys.readouterr().err
    assert "maity: unread chats: 6 in 2 chats (1 mentions): maity chats\n" in err


def test_the_timeout_read_renews_no_lease(joined: Path, fake: fakehub.FakeHub) -> None:
    """The read is part of waiting, so it carries `renew=false` (§9.3, §2.4)."""
    fake.routes[("GET", CHATS)] = lambda seen: (200, {"items": [], "next_cursor": None})
    assert cli.main(["wait", "--timeout", "4"]) == session_module.EXIT_TIMEOUT
    [read] = [s for s in fake.seen if (s.method, s.path) == ("GET", CHATS)]
    assert parse_qsl(read.query) == [("limit", "50"), ("renew", "false")]


def test_past_the_first_page_the_counts_are_a_floor(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    page = {"items": [_chat("cnv-1", 2)], "next_cursor": "c2"}
    fake.routes[("GET", CHATS)] = lambda seen: (200, page)
    assert cli.main(["wait", "--timeout", "4"]) == session_module.EXIT_TIMEOUT
    err = capsys.readouterr().err
    line = "maity: unread chats: at least 2 in at least 1 chats (at least 0 mentions): maity chats"
    assert line + "\n" in err


def test_wait_says_nothing_without_unread_chats(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", CHATS)] = lambda seen: (200, {"items": [_chat("cnv-1", 0)]})
    assert cli.main(["wait", "--timeout", "4"]) == session_module.EXIT_TIMEOUT
    assert "unread chats" not in capsys.readouterr().err


def test_the_note_stays_within_the_timeout_when_the_hub_stops_answering(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    release = threading.Event()

    def hang(seen: fakehub.Seen) -> tuple[int, Any]:
        release.wait(30)
        return 200, {"items": [_chat("cnv-1", 1)]}

    fake.routes[("GET", CHATS)] = hang
    started = time.monotonic()
    try:
        assert cli.main(["wait", "--timeout", "4"]) == session_module.EXIT_TIMEOUT
    finally:
        release.set()
    assert time.monotonic() - started < 5
    assert "unread chats" not in capsys.readouterr().err
