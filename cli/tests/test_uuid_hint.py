"""The usual UUID commands in a sandboxed Claude Code session: what the runner's PreToolUse
hook (plaincall) answers for them, and that a command the grant allows is never refused by
it (cli/context/runner.md)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from maity_runner import adapters, config
from test_adapters import context
from test_python_tools import hook_words

from maity.runner import plaincall


def bash(command: str) -> dict[str, object]:
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": command, "description": "x"}}  # fmt: skip


def hook_args(settings: dict[str, object]) -> list[str]:
    """The arguments the runner gives the hook: its words after the module."""
    words = hook_words(settings)
    return words[words.index("maity.runner.plaincall") + 1 :]


def run_hook(
    args: list[str],
    command: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, str]:
    """The hook's exit code and what it printed on stderr, for one Bash call."""
    data = json.dumps(bash(command)).encode()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    code = plaincall.main(args)
    return code, capsys.readouterr().err


# The commands an agent reaches for to make a UUID: the Keep the Why skill's own sources and the
# usual one-liners.
UUID_COMMANDS = [
    "uuidgen",
    "uuidgen -r",
    "/usr/bin/uuidgen",
    "uuidgen | tr A-F a-f",
    "LC_ALL=C uuidgen",
    "cat /proc/sys/kernel/random/uuid",
    "head -n 1 /proc/sys/kernel/random/uuid",
    "python3 -c 'import uuid; print(uuid.uuid4())'",
    'python3 -c "import uuid; print(uuid.uuid4())"',
    "python -c 'import uuid;print(uuid.uuid4())'",
    "python3.12 -c 'from uuid import uuid4; print(uuid4())'",
    "od -x /dev/urandom | head -1",
    "od -An -N16 -tx1 /dev/urandom",
    "head -c 16 /dev/urandom | od -An -tx1",
    "node -e 'console.log(crypto.randomUUID())'",
    "node -e \"console.log(require('crypto').randomUUID())\"",
    "node -p 'crypto.randomUUID()'",
    'node --eval \'console.log(require("node:crypto").randomBytes(16).toString("hex"))\'',
]

# Lines that mention such a command or path without running it, and the same programs run for
# something else.
NOT_UUID_COMMANDS = [
    "git grep -n uuidgen -- cli",
    "git log --grep uuid",
    "grep -rn /proc/sys/kernel/random/uuid cli/context",
    "echo /proc/sys/kernel/random/uuid",
    "git commit -m 'uuidgen is refused here'",
    "cat README.md",
    "python3 -m pytest -k uuid",
    "python3 tools/uuid_check.py",
    "od -x README.md",
    "node -e 'console.log(1)'",
    "node scripts/crypto.js",
    "make test",
]


@pytest.mark.parametrize("command", UUID_COMMANDS + NOT_UUID_COMMANDS)
def test_without_hook_arguments_a_uuid_command_is_left_to_the_permission_rules(
    command: str,
) -> None:
    """The hook as an ssh host's `maity` runs it, with no arguments: it decides nothing here."""
    assert plaincall.refusal(bash(command)) is None


@pytest.mark.parametrize("command", UUID_COMMANDS)
def test_a_uuid_command_is_refused_with_one_line_naming_maity_uuid(
    tmp_path: Path,
    command: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The runner's own hook: the `dontAsk` rules refuse such a call without naming another
    way, so the hook refuses it first, with the way that works here."""
    args = hook_args(adapters.claude_settings(context(tmp_path, sandbox=True)))
    assert run_hook(args, command, monkeypatch, capsys) == (2, plaincall.UUID_HINT + "\n")


def test_the_hint_is_one_line_that_names_maity_uuid_and_its_count() -> None:
    assert "\n" not in plaincall.UUID_HINT
    assert "`maity uuid`" in plaincall.UUID_HINT and "`-n N`" in plaincall.UUID_HINT


@pytest.mark.parametrize(
    "command",
    ["maity uuid; uuidgen", "uuidgen > maity.txt; maity uuid", "TZ=UTC maity uuid | uuidgen"],
)
def test_a_line_refused_for_its_maity_call_keeps_that_reason(command: str) -> None:
    reason = plaincall.refusal(bash(command), granted=frozenset())
    assert reason is not None and reason != plaincall.UUID_HINT


def test_a_line_the_split_does_not_read_is_no_uuid_command() -> None:
    """Such a line keeps the reason it had (the hook does not read it to the end)."""
    assert not plaincall.uuid_command("uuidgen 'x", frozenset())
    assert plaincall.refusal(bash("uuidgen 'x"), granted=frozenset()) == plaincall.RUNNER_REFUSED


def test_the_runner_passes_each_program_the_grant_allows_once() -> None:
    grant = config.RepositoryGrant(allow=("make test", "make lint", "/usr/bin/Node *", "env X"))
    assert config.allowed_programs(grant) == ("make", "node")  # env: no rule (plain_command)


@pytest.mark.parametrize(
    "args",
    [
        ["--granted", "make"],  # without --uuid-hint
        ["--uuid-hint", "--granted"],
        ["--uuid-hint", "--granted", "Make"],
        ["--uuid-hint", "--granted", "a b"],
        ["--uuid-hint", "--granted", ""],
        ["--uuid-hint", "--clone"],
        ["--uuid-hint", "--other", "x"],
    ],
)
def test_the_hook_refuses_every_call_on_hint_arguments_it_cannot_read(
    args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(ValueError):
        plaincall._options(args)
    assert run_hook(args, "ls", monkeypatch, capsys) == (2, plaincall.FAILED + "\n")


def test_the_hint_arguments_and_the_python_tools_arguments_read_together() -> None:
    tools, granted = plaincall._options(
        ["--uuid-hint", "--granted", "make", "--clone", "/c", "--python-tools", "tools"]
    )
    assert granted == frozenset({"make"})
    assert tools == plaincall.PythonTools(clone=Path("/c"), dirs=("tools",))
    assert plaincall._options([]) == (None, None)
    assert plaincall._options(["--uuid-hint"]) == (None, frozenset())


@pytest.mark.parametrize("command", NOT_UUID_COMMANDS)
def test_a_line_that_runs_no_uuid_command_is_left_to_the_permission_rules(
    tmp_path: Path,
    command: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = hook_args(adapters.claude_settings(context(tmp_path, sandbox=True)))
    assert run_hook(args, command, monkeypatch, capsys) == (0, "")


GRANTED = [
    ("uuidgen", "uuidgen"),
    ("uuidgen *", "uuidgen -r"),
    ("cat *", "cat /proc/sys/kernel/random/uuid"),
    ("python3 *", "python3 -c 'import uuid; print(uuid.uuid4())'"),
    ("od *", "od -An -N16 -tx1 /dev/urandom"),
    ("node *", "node -e 'console.log(crypto.randomUUID())'"),
    ("/usr/bin/node *", "node -p 'crypto.randomUUID()'"),
]


@pytest.mark.parametrize(("rule", "command"), GRANTED)
def test_a_uuid_command_the_grant_allows_is_not_refused_by_the_hook(
    tmp_path: Path,
    rule: str,
    command: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A grant's allow rule lets the command run today: the hook leaves it to that rule."""
    ctx = context(tmp_path, sandbox=True, grant=config.RepositoryGrant(allow=(rule,)))
    settings = adapters.claude_settings(ctx)
    assert f"Bash({rule})" in settings["permissions"]["allow"]
    assert run_hook(hook_args(settings), command, monkeypatch, capsys) == (0, "")
