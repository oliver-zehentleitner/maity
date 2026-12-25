"""Signed request forwarding and claiming, with authority left to the hub."""

from __future__ import annotations

import json
from pathlib import Path

import fakehub
import pytest

from maity import cli
from maity import session as session_module

BASE = "/api/v1/projects/oliver/maity/requests/req-4"
REQUEST = {"id": "req-4", "status": "open", "title": "Review \u202ethis\x85 request"}


@pytest.mark.parametrize(
    ("target", "reason", "resolved"),
    [
        ("trust:admin", None, "trust:admin"),
        ("hum-1", "Needs a decision", "hum-1"),
        ("m", None, "hum-1"),
    ],
)
def test_forward_resolves_the_target_and_posts_once(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    target: str,
    reason: str | None,
    resolved: str,
) -> None:
    fake.routes[("POST", f"{BASE}/forward")] = lambda s: (200, REQUEST)
    argv = ["request", "forward", "req-4", "--to", target]
    if reason is not None:
        argv += ["--reason", reason]
    assert cli.main(argv) == session_module.EXIT_OK
    writes = [s for s in fake.signed() if s.method == "POST"]
    assert len(writes) == 1
    assert writes[0].json() == {"to": resolved, **({} if reason is None else {"reason": reason})}
    assert writes[0].headers.get("idempotency-key")
    assert capsys.readouterr().out == "forwarded req-4\n"


@pytest.mark.parametrize("owner", ["m", "hum-1"])
def test_forward_on_behalf_of_names_the_owner_by_id(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], owner: str
) -> None:
    fake.routes[("POST", f"{BASE}/forward")] = lambda s: (200, REQUEST)
    argv = ["request", "forward", "req-4", "--to", "trust:admin", "--on-behalf-of", owner]
    assert cli.main(argv) == session_module.EXIT_OK
    writes = [s for s in fake.signed() if s.method == "POST"]
    assert len(writes) == 1
    assert writes[0].json() == {"to": "trust:admin", "on_behalf_of": "hum-1"}
    assert capsys.readouterr().out == "forwarded req-4\n"


def test_forward_on_behalf_of_reads_the_members_once_for_both_names(
    joined: Path, fake: fakehub.FakeHub
) -> None:
    fake.routes[("POST", f"{BASE}/forward")] = lambda s: (200, REQUEST)
    argv = ["request", "forward", "req-4", "--to", "agent-b", "--on-behalf-of", "m"]
    assert cli.main(argv) == session_module.EXIT_OK
    assert [s.method for s in fake.signed()] == ["GET", "POST"]
    assert fake.signed()[-1].json() == {"to": "agt-b", "on_behalf_of": "hum-1"}


def test_forward_without_on_behalf_of_reads_no_members(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("POST", f"{BASE}/forward")] = lambda s: (200, REQUEST)
    argv = ["request", "forward", "req-4", "--to", "trust:admin", "--reason", "r"]
    assert cli.main(argv) == session_module.EXIT_OK
    assert [s.method for s in fake.signed()] == ["POST"]
    assert fake.signed()[-1].json() == {"to": "trust:admin", "reason": "r"}


def test_forward_help_names_on_behalf_of(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exited:
        cli.main(["request", "forward", "--help"])
    assert exited.value.code == session_module.EXIT_OK
    out = " ".join(capsys.readouterr().out.split())
    assert "--on-behalf-of MEMBER" in out
    assert "relays its owner's forward with --on-behalf-of" in out
    assert fake.signed() == []


def test_forward_on_behalf_of_an_unknown_name_sends_nothing(
    joined: Path, fake: fakehub.FakeHub
) -> None:
    argv = ["request", "forward", "req-4", "--to", "trust:admin", "--on-behalf-of", "nobody"]
    assert cli.main(argv) != session_module.EXIT_OK
    assert [s for s in fake.signed() if s.method == "POST"] == []


@pytest.mark.parametrize(
    ("flags", "status", "code", "details"),
    [
        ([], 403, "forbidden", {"reason": "proxy_relays_only"}),
        (["--on-behalf-of", "m"], 400, "invalid", {"fields": {"on_behalf_of": "not_an_owner"}}),
        (["--on-behalf-of", "m"], 400, "invalid", {"fields": {"on_behalf_of": "proxy_only"}}),
    ],
)
def test_forward_on_behalf_refusals_are_shown_as_for_answer(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    status: int,
    code: str,
    details: dict[str, object],
) -> None:
    refusal = {"error": {"code": code, "message": "refused", "details": details}}
    fake.routes[("POST", f"{BASE}/forward")] = lambda s: (status, refusal)
    argv = ["request", "forward", "req-4", "--to", "trust:admin", *flags]
    assert cli.main(argv) == session_module.EXIT_ERROR
    assert f"{code}: refused" in capsys.readouterr().err
    assert [s.path for s in fake.signed() if s.method == "POST"] == [f"{BASE}/forward"]
    # The same refusal on `maity answer` reads the same way: neither command rewords it.
    fake.routes[("POST", f"{BASE}/answer")] = lambda s: (status, refusal)
    assert cli.main(["answer", "req-4", "--text", "t", *flags]) == session_module.EXIT_ERROR
    assert f"{code}: refused" in capsys.readouterr().err


def test_claim_posts_an_empty_body_once(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("POST", f"{BASE}/claim")] = lambda s: (200, REQUEST)
    assert cli.main(["request", "claim", "req-4"]) == session_module.EXIT_OK
    assert len(fake.signed()) == 1
    assert fake.signed()[0].json() == {}
    assert fake.signed()[0].headers.get("idempotency-key")
    assert capsys.readouterr().out == "claimed req-4\n"


@pytest.mark.parametrize("action", ["forward", "claim"])
def test_json_preserves_the_answer_and_escapes_terminal_controls(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], action: str
) -> None:
    fake.routes[("POST", f"{BASE}/{action}")] = lambda s: (200, REQUEST)
    argv = ["request", action, "req-4", "--json"]
    if action == "forward":
        argv += ["--to", "trust:admin"]
    assert cli.main(argv) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert out.isascii() and json.loads(out) == REQUEST


@pytest.mark.parametrize(
    ("action", "status", "code", "reason"),
    [
        ("forward", 403, "forbidden", "not_request_holder"),
        ("claim", 403, "forbidden", "humans_only"),
        ("claim", 409, "request_claimed", "already held"),
        ("forward", 404, "not_found", "no such request"),
        ("claim", 404, "not_found", "no such request"),
    ],
)
def test_hub_refusals_are_preserved_without_another_write(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    action: str,
    status: int,
    code: str,
    reason: str,
) -> None:
    path = f"{BASE}/{action}"
    fake.routes[("POST", path)] = lambda s: (
        status,
        {"error": {"code": code, "message": reason, "details": {}}},
    )
    argv = ["request", action, "req-4"]
    if action == "forward":
        argv += ["--to", "trust:admin"]
    assert cli.main(argv) == session_module.EXIT_ERROR
    assert f"{code}: {reason}" in capsys.readouterr().err
    assert [s.path for s in fake.signed() if s.method == "POST"] == [path]


@pytest.mark.parametrize(
    "argv",
    [
        ["forward", "req-4"],
        ["forward", "--to", "trust:admin"],
        ["claim"],
        ["claim", "req-4", "--to", "trust:admin"],
    ],
)
def test_missing_or_inapplicable_arguments_send_nothing(
    joined: Path, fake: fakehub.FakeHub, argv: list[str]
) -> None:
    with pytest.raises(SystemExit) as exited:
        cli.main(["request", *argv])
    assert exited.value.code == session_module.EXIT_USAGE
    assert fake.signed() == []


def test_an_empty_forwarding_reason_sends_nothing(joined: Path, fake: fakehub.FakeHub) -> None:
    argv = ["request", "forward", "req-4", "--to", "trust:admin", "--reason", " "]
    assert cli.main(argv) == session_module.EXIT_USAGE
    assert fake.signed() == []
