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
def test_a_uuid_command_is_left_to_the_permission_rules(
    tmp_path: Path,
    command: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The runner's own hook: it prints nothing and leaves the call to the `dontAsk` rules,
    which refuse it without naming another way."""
    args = hook_args(adapters.claude_settings(context(tmp_path, sandbox=True)))
    assert run_hook(args, command, monkeypatch, capsys) == (0, "")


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
