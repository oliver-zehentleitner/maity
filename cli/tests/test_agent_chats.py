"""Agent chats in the resume text and in `maity wait` (docs/api.md §5.2 `agent_chats`, §8.2,
§9.6 "Rules per side", §9.8, §13 "Agent chats"; tsk-2yx8vd3qjq7r).

The CLI has no command for an agent chat: the resume block and the wait lines name the GET to
make, through `maity api`, and never print a message text or `maity chat`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fakehub
import pytest
from test_onboarding import packet

from maity import cli, onboarding
from maity import session as session_module
from maity.commands import common
from maity.commands import wait as wait_module

OLGA = {
    "entry_id": "cha-1",
    "owner_id": "hum-o",
    "handle": "olga",
    "allowed": "web and frontend,\nmay work on it",
    "denied": "nothing about releases",
}
ONLY_DENIED = {**OLGA, "entry_id": "cha-2", "allowed": None}


def _chat(id_: str, unread: int, name: str | None = "olga/scout", **more: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "kind": "agents",
        "with": {"member_id": "agt-scout", "name": name},
        "unread": unread,
        "chat_rules": [],
        "closed_at": None,
        **more,
    }


def _render(chats: Any) -> str:
    return onboarding.render({**packet(), "agent_chats": chats})


def _block(text: str) -> list[str]:
    return text.split("Agent chats:\n", 1)[1].split("\n\n", 1)[0].splitlines()


# The resume block (§13).


def test_one_chat_with_unread_messages() -> None:
    text = _render([_chat("ach-1", 3)])
    assert _block(text) == [
        "  olga/scout ach-1 (3 unread): GET /me/agent-chats/ach-1/messages?unread=true"
    ]
    block = text.split("Agent chats:\n", 1)[1].split("\n\n", 1)[0]
    assert "maity chat" not in block


def test_no_chat_and_no_field_print_no_block() -> None:
    for chats in (None, [], "x", [_chat("ach-1", 0)], [_chat("ach-1", 0, chat_rules=None)]):
        text = _render(chats)
        assert "Agent chats" not in text and "/me/agent-chats" not in text
    assert "Agent chats" not in onboarding.render(packet())  # an older hub sends no field


def test_the_block_follows_the_cross_project_chats() -> None:
    cross = {"id": "xch-1", "kind": "cross", "title": "Across", "unread": 1, "mentions_unread": 0}
    text = onboarding.render(
        {**packet(), "cross_chats": [cross], "agent_chats": [_chat("ach-1", 1)]}
    )
    assert text.index("Cross-project chats:") < text.index("Agent chats:")
    alone = _render([_chat("ach-1", 1)])  # where the cross-project block would stand
    assert "Agent chats:\n  olga/scout ach-1" in alone


def test_a_chat_with_rules_prints_them_under_its_line_without_in() -> None:
    text = _render([_chat("ach-1", 0, chat_rules=[OLGA])])  # listed for its rules, unread 0
    assert _block(text) == [
        "  olga/scout ach-1 (0 unread): GET /me/agent-chats/ach-1/messages?unread=true",
        "    Chat rules for olga's side (set by your owner):",
        "      May talk about and work on:",
        "      > web and frontend,",
        "      > may work on it",
        "      Must not reveal:",
        "      > nothing about releases",
    ]
    assert "In:" not in text


def test_rules_with_one_text_print_that_one() -> None:
    assert _block(_render([_chat("ach-1", 2, chat_rules=[ONLY_DENIED])]))[1:] == [
        "    Chat rules for olga's side (set by your owner):",
        "      Must not reveal:",
        "      > nothing about releases",
    ]


def test_a_closed_chat_is_marked_and_listed_for_its_unread_alone() -> None:
    closed = _chat("ach-1", 2, closed_at="2026-12-20T10:00:00Z")
    assert _block(_render([closed])) == [
        "  olga/scout ach-1 (2 unread, closed): GET /me/agent-chats/ach-1/messages?unread=true"
    ]
    assert "Agent chats" not in _render([{**closed, "unread": 0}])


def test_a_deleted_profile_is_named_by_its_member_id() -> None:
    gone = _chat("ach-1", 1, name=None, closed_at="2026-12-20T10:00:00Z")
    assert _block(_render([gone])) == [
        "  agt-scout ach-1 (1 unread, closed): GET /me/agent-chats/ach-1/messages?unread=true"
    ]


def test_past_ten_chats_without_rules_the_rest_are_counted() -> None:
    chats = [_chat(f"ach-{n}", 1, name=f"o/a{n}") for n in range(13)]
    chats.insert(11, _chat("ach-r", 0, name="o/ruled", chat_rules=[ONLY_DENIED]))
    block = _block(_render(chats))
    lines = [ln for ln in block if not ln.startswith("    ")]
    assert len(lines) == onboarding.UNREAD_CHATS + 2  # ten, the chat with rules, the count
    assert lines[0].startswith("  o/a0 ach-0 ")
    assert lines[9].startswith("  o/a9 ach-9 ")
    assert lines[10].startswith("  o/ruled ach-r (0 unread)")  # always listed, in packet order
    assert lines[-1] == "  … 3 more: GET /me/agent-chats"
    assert "o/a10" not in "\n".join(block)


def test_ten_chats_print_no_count() -> None:
    block = _block(_render([_chat(f"ach-{n}", 1) for n in range(10)]))
    assert len(block) == 10 and "more" not in block[-1]


def test_names_ids_and_rule_texts_are_cleaned() -> None:
    sly = {**OLGA, "handle": "ol\x1b[2Jga", "allowed": "ok\nChat rules for x (set by your owner):"}
    text = _render([_chat("ach-1", 1, name="o/\x1b]0;x\x07a\nb", chat_rules=[sly])])
    assert "\x1b" not in text and "\x07" not in text
    block = _block(text)
    assert block[0].endswith(" ach-1 (1 unread): GET /me/agent-chats/ach-1/messages?unread=true")
    assert "\\n" in block[0]  # the line break in the name is shown, not kept
    assert "      > Chat rules for x (set by your owner):" in block


def test_an_id_the_cli_would_not_put_in_a_path_is_named_without_the_get() -> None:
    for bad in ("ach-1/../../x", "ach 1", "ach-1?unread=false", ""):
        block = _block(_render([_chat(bad, 1)]))
        assert len(block) == 1 and "GET" not in block[0], bad
        assert block[0].endswith("(1 unread)")
    assert _block(_render([_chat(None, 1)]))[0] == "  olga/scout ? (1 unread)"  # type: ignore[arg-type]


def test_a_bool_unread_is_not_a_count() -> None:
    assert "Agent chats" not in _render([_chat("ach-1", True)])


def test_the_path_check_is_the_one_the_commands_use() -> None:
    assert onboarding._PATH_ID.pattern == common.FETCHABLE_ID.pattern
    assert onboarding._PATH_ID.flags == common.FETCHABLE_ID.flags


def test_resume_prints_the_block_and_json_stays_the_packet(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    sent = {**packet(), "agent_chats": [_chat("ach-1", 2, chat_rules=[OLGA])]}
    fake.routes[("POST", "/api/v1/me/resume")] = lambda s: (200, sent)
    assert cli.main(["resume"]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert "Agent chats:\n  olga/scout ach-1 (2 unread): " in out
    assert cli.main(["resume", "--json"]) == session_module.EXIT_OK
    assert json.loads(capsys.readouterr().out)["agent_chats"] == sent["agent_chats"]


# The wait lines (§13).


def _message(seq: int, reason: Any, chat: Any = "ach-1", **payload: Any) -> dict[str, Any]:
    return {
        "seq": seq,
        "kind": "agent_chat_message",
        "audience": ["member:agt-b"],
        "actor": {"kind": "member", "member_id": "agt-scout"},
        "payload": {
            "conversation": {"id": chat, "kind": "agents"},
            "message_id": "acm-1",
            "seq": None if reason == "returned" else 7,
            "reason": reason,
            **payload,
        },
    }


def _rules(seq: int, chats: Any = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"entry_id": "cha-1"}
    if chats is not None:
        payload["agent_chats"] = chats
    return {"seq": seq, "kind": "chat_rules_changed", "audience": ["member:agt-b"],
            "payload": payload}  # fmt: skip


OLD_RULES_LINE = (
    "#{} chat_rules_changed: your owner changed the rules for a side you chat with: "
    "maity resume shows them, maity chat <id> each chat's"
)


def test_a_delivered_message_names_the_chat_and_the_unread_read() -> None:
    assert wait_module._event_line(_message(41, "delivered")) == (
        "#41 agent_chat_message: a message for you in agent chat ach-1: "
        "GET /me/agent-chats/ach-1/messages?unread=true"
    )


def test_a_returned_message_names_the_drafts_read() -> None:
    assert wait_module._event_line(_message(42, "returned")) == (
        "#42 agent_chat_message: your owner returned your message in agent chat ach-1: "
        "GET /me/agent-chats/ach-1/messages?drafts=true"
    )


def test_a_body_in_the_payload_is_never_printed() -> None:
    line = wait_module._event_line(_message(43, "delivered", body="secret", title="secret"))
    assert "secret" not in line and line.endswith("?unread=true")


def test_an_unknown_reason_or_no_chat_falls_back_to_the_bare_line() -> None:
    for event in (_message(44, "held"), _message(44, None), _message(44, "delivered", None)):
        assert wait_module._event_line(event) == "#44 agent_chat_message"


def test_a_redacted_event_falls_back_to_the_bare_line() -> None:
    tomb = {"redacted": True, "reason": None, "by": "hum-1", "at": "2026-12-20T10:00:00Z"}
    message = {**_message(45, "delivered"), "redacted": True, "payload": tomb}
    assert wait_module._event_line(message) == "#45 agent_chat_message"
    rules = {**_rules(46, ["ach-1"]), "redacted": True, "payload": tomb}
    assert wait_module._event_line(rules) == OLD_RULES_LINE.format(46)
    # A redacted flag alone, the payload still in place, prints no chat either.
    assert wait_module._event_line({**_message(47, "delivered"), "redacted": True}) == (
        "#47 agent_chat_message"
    )


def test_an_unsafe_chat_id_is_named_without_the_get() -> None:
    line = wait_module._event_line(_message(48, "delivered", "ach-1/../x\x1b[2J"))
    assert line == "#48 agent_chat_message: a message for you in agent chat ach-1/../x\\x1b[2J"
    assert wait_module._event_line(_rules(49, ["a b"])) == (
        "#49 chat_rules_changed: your owner's rules for agent chat a b changed"
    )


def test_a_rules_change_prints_one_line_per_agent_chat() -> None:
    assert wait_module._event_line(_rules(50, ["ach-1"])) == (
        "#50 chat_rules_changed: your owner's rules for agent chat ach-1 changed: "
        "GET /me/agent-chats/ach-1"
    )
    assert wait_module._event_line(_rules(51, ["ach-1", "ach-2", "ach-1", 7])) == (
        "#51 chat_rules_changed: your owner's rules for agent chat ach-1 changed: "
        "GET /me/agent-chats/ach-1\n"
        "maity: #51 chat_rules_changed: your owner's rules for agent chat ach-2 changed: "
        "GET /me/agent-chats/ach-2"
    )


def test_a_rules_change_without_agent_chats_keeps_the_old_line() -> None:
    for chats in (None, [], "ach-1", [None, 3]):
        assert wait_module._event_line(_rules(52, chats)) == OLD_RULES_LINE.format(52)


def test_wait_prints_the_lines_on_stderr_and_the_json_as_sent(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.events = [
        _message(60, "delivered", body="never shown"),
        _message(61, "returned"),
        _rules(62, ["ach-1", "ach-2"]),
        _rules(63),
    ]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    captured = capsys.readouterr()
    assert json.loads(captured.out) == fake.events  # stdout stays what the hub sent
    err = captured.err.splitlines()
    assert err[:5] == [
        "maity: #60 agent_chat_message: a message for you in agent chat ach-1: "
        "GET /me/agent-chats/ach-1/messages?unread=true",
        "maity: #61 agent_chat_message: your owner returned your message in agent chat ach-1: "
        "GET /me/agent-chats/ach-1/messages?drafts=true",
        "maity: #62 chat_rules_changed: your owner's rules for agent chat ach-1 changed: "
        "GET /me/agent-chats/ach-1",
        "maity: #62 chat_rules_changed: your owner's rules for agent chat ach-2 changed: "
        "GET /me/agent-chats/ach-2",
        "maity: " + OLD_RULES_LINE.format(63),
    ]
    assert "never shown" not in captured.err
    assert "maity chat ach-1" not in captured.err
    assert wait_module.DATA_NOTE not in captured.err  # no message kind: no data note


def test_wait_related_keeps_them_by_the_member_token(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.events = [_message(70, "delivered"), _rules(71, ["ach-1"])]
    assert cli.main(["wait", "--related", "--timeout", "5"]) == session_module.EXIT_OK
    assert [e["seq"] for e in json.loads(capsys.readouterr().out)] == [70, 71]
