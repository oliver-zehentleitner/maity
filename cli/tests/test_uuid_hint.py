"""The usual UUID commands in a sandboxed Claude Code session: what the runner's PreToolUse
hook (plaincall) answers for them, and that a command the grant allows is never refused by
it (cli/context/runner.md)."""

from __future__ import annotations

import io
import json
import sys
import time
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


# The two forms the hook answers: `uuidgen`, and `cat`, `head` or `tail` of the kernel's uuid
# file, the Keep the Why skill's own sources.
UUID_COMMANDS = [
    "uuidgen",
    "uuidgen -r",
    "/usr/bin/uuidgen",
    "uuidgen | tr A-F a-f",
    "LC_ALL=C uuidgen",
    "git status; uuidgen",
    "cat /proc/sys/kernel/random/uuid",
    "/bin/cat /proc/sys/kernel/random/uuid",
    "head -n 1 /proc/sys/kernel/random/uuid",
    "tail -1 /proc/sys/kernel/random/uuid",
]

# Other UUID sources the hook does not look for: left to the rules, which refuse them without a
# hint. A hint that misses one costs a retry; one that matches an allowed command refuses it.
NOT_COVERED = [
    "python3 -c 'import uuid; print(uuid.uuid4())'",
    'python3 -c "import uuid; print(uuid.uuid4())"',
    "python -c 'import uuid;print(uuid.uuid4())'",
    "python3.12 -c 'from uuid import uuid4; print(uuid4())'",
    "od -x /dev/urandom | head -1",
    "od -An -N16 -tx1 /dev/urandom",
    "head -c 16 /dev/urandom | od -An -tx1",
    "head -c 16 /dev/urandom",
    "head -c16 /dev/urandom",
    "python3 -I -c 'import uuid; print(uuid.uuid4())'",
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
    # A redirection's target, a heredoc's body and a comment are no command: a line with a
    # redirection, a heredoc or a `#` gets no hint at all.
    "echo x > uuidgen",
    "cat > notes.txt <<'EOF'\nuuidgen\nEOF",
    "cat <<'EOF'\nuuidgen\nEOF",
    "echo ok # ; uuidgen",
    "uuidgen 2>/dev/null",
    # Python, node and /dev/urandom are not looked for at all.
    "python3 -c 'print(1)' uuid_list.txt",
    "python3 tools/run.py -c uuid",
    "node -e 'console.log(1)' crypto.txt",
    "node app.js -e randomUUID",
    # The reader and its input in the same simple command.
    "od -x README.md; echo /dev/urandom",
    "cat README.md && echo /proc/sys/kernel/random/uuid",
    "echo cat; echo /proc/sys/kernel/random/uuid",
    "head -n 1 /dev/urandom",
    # python_tools calls with uuid in a script's own options.
    "python3 tools/check.py -c uuid",
    "python3 tools/check.py --flag -c config_uuid.toml",
    "python3 tools/check.py -c foo --uuid",
    "node tools/x.js -e randomUUID",
    "node tools/x.js --flag -p crypto",
    # Redirections, heredocs and comments around a word `uuidgen`.
    'git diff > "$MAITY_SCRATCH/uuidgen"',
    "git status > uuidgen",
    "git log 2> /tmp/uuidgen",
    "git commit -F - <<'EOF'\nuuidgen is refused\nEOF",
    "git status # ; uuidgen",
    # No hint for a redirection, also when it reads the uuid file: left to the rules.
    "cat < /proc/sys/kernel/random/uuid",
    *NOT_COVERED,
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


LONG_LINES = [
    "cat;" * 20000,
    "od;" * 20000,
    "uuidgen x;" * 20000,
    "cat /proc/sys/kernel/random/uuid;" * 5000,  # 170 000 characters
    "x | " * 20000 + "uuidgen",
    "a=1 " * 20000 + "uuidgen",
    "cat " + "f " * 20000 + "/proc/sys/kernel/random/uuid",
    "tail " + "-n1 " * 20000,
]


@pytest.mark.parametrize("line", LONG_LINES, ids=lambda line: line[:16])
def test_the_hint_reads_a_long_line_in_linear_time(line: str) -> None:
    """Every command's words are read once: a long line of commands, options or assignments
    takes well under a second (a whole-line scan per command was quadratic)."""
    start = time.monotonic()
    plaincall.uuid_command(line, frozenset({"make"}))
    assert time.monotonic() - start < 1.0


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
        ["--uuid-hint", "--granted", "a/b"],
        ["--uuid-hint", "--granted", "make", "--granted", "\N{LATIN SMALL LETTER E WITH ACUTE}"],
    ],
)
def test_a_hint_argument_the_hook_cannot_read_turns_the_hint_off_and_refuses_nothing(
    args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the hint the hook answers as before it, so nothing is let through that was
    refused, and no call is refused for an argument the runner should not have passed."""
    assert plaincall._options(args) == (None, None)
    assert run_hook(args, "uuidgen", monkeypatch, capsys) == (0, "")
    assert run_hook(args, "ls", monkeypatch, capsys) == (0, "")
    assert run_hook(args, "maity a | x", monkeypatch, capsys) == (2, plaincall.REFUSED + "\n")


@pytest.mark.parametrize("args", [["--uuid-hint", "--clone"], ["--uuid-hint", "--other", "x"]])
def test_other_arguments_the_hook_cannot_read_still_refuse_every_call(
    args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The python_tools arguments keep their rule (test_python_tools.py)."""
    with pytest.raises(ValueError):
        plaincall._options(args)
    assert run_hook(args, "ls", monkeypatch, capsys) == (2, plaincall.FAILED + "\n")


# Program names a grant accepts (config.plain_command): long, upper case, digits, dots, plus,
# underscores, hyphens, a path, a Windows extension.
ODD_PROGRAMS = [
    "A" * 300,
    "b" * 129,
    "Py3.12-Tool_X+",
    "./bin/run.sh",
    "/opt/x/BIN/Mk.EXE",
    "-dash",
    "0",
    "a.b.c",
    "c++",
]


@pytest.mark.parametrize("program", ODD_PROGRAMS)
def test_every_program_name_the_grant_accepts_reaches_the_hook_and_is_read(
    tmp_path: Path,
    program: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    grant = config.RepositoryGrant(allow=(f"{program} --flag", "make test"))
    assert config.plain_command(f"{program} --flag")
    ctx = context(tmp_path, sandbox=True, grant=grant)
    args = hook_args(adapters.claude_settings(ctx))
    names = config.allowed_programs(grant)
    assert args == ["--uuid-hint", *[w for n in names for w in ("--granted", n)]]
    assert all(plaincall.GRANTED_NAME.fullmatch(name) for name in names)
    assert plaincall._options(args) == (None, frozenset(names))
    assert run_hook(args, "uuidgen", monkeypatch, capsys) == (2, plaincall.UUID_HINT + "\n")
    assert run_hook(args, f"{program} -c 'uuid'; uuidgen", monkeypatch, capsys) == (0, "")


def test_every_name_allowed_programs_can_give_is_in_the_hooks_grammar() -> None:
    """config.allowed_programs gives the last path part of `_PROGRAM`, lowercased, so every
    character it can hold is one GRANTED_NAME takes."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_./+-"
    for c in alphabet:
        for word in (c, f"x{c}y", f"{c}{c}"):
            grant = config.RepositoryGrant(allow=(word,))
            for name in config.allowed_programs(grant):
                assert plaincall.GRANTED_NAME.fullmatch(name), (word, name)


def test_a_name_outside_the_hooks_grammar_turns_the_hint_off_at_the_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never reached with config.allowed_programs as it is; held so that a later change to
    either grammar leaves out the hint, not a granted program."""
    monkeypatch.setattr(config, "allowed_programs", lambda grant: ("make", "Bad Name"))
    args = hook_args(adapters.claude_settings(context(tmp_path, sandbox=True)))
    assert args == []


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
