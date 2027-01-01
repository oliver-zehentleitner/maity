"""`cli.py` is split into modules without a change of meaning (tsk-kg27jk3305bn, item 14): every
command still routes to its handler, from the module the split put it in; the parser's options,
texts and defaults are as pinned; each module of the client imports on its own; and a test's
monkeypatch reaches the code it patches. `tools/split_check.py` compares the moved code itself.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from maity import cli
from maity import parser as parser_module

CLI = Path(__file__).resolve().parents[1]
SRC = CLI / "src"
TESTS = CLI / "tests"
GOLDEN = TESTS / "data" / "cli_parser.json"
WRITE_GOLDEN = "MAITY_WRITE_PARSER_GOLDEN"

HANDLERS = """
cmd_join cmd_resume cmd_wait cmd_gh cmd_report cmd_ack cmd_dormant cmd_ask cmd_request_withdraw
cmd_request_forward cmd_request_claim cmd_claim cmd_unclaim cmd_watch cmd_unwatch cmd_checkpoint
cmd_files_put cmd_files_get cmd_chats cmd_chat cmd_say cmd_messages cmd_memory cmd_memory_search
cmd_memory_add cmd_memory_delete cmd_takeover cmd_answer cmd_task_list cmd_task_show
cmd_task_create cmd_task_edit cmd_task_restricted_show cmd_task_restricted_set
cmd_task_restricted_clear cmd_release_list cmd_placement_list cmd_placement_start
cmd_placement_stop cmd_placement_restart cmd_runners cmd_roles cmd_profile_avatar cmd_limit
cmd_note_add cmd_note_list cmd_note_resolve cmd_link_add cmd_link_list cmd_link_remove cmd_ticker
cmd_ticker_post cmd_ticker_subscription cmd_jourfixe cmd_jourfixe_answer cmd_jourfixe_answers
cmd_jourfixe_withdraw cmd_jourfixe_statement cmd_jourfixe_post cmd_jourfixe_step
cmd_jourfixe_report cmd_jourfixe_start cmd_jourfixe_moderators cmd_jourfixe_opt_out
cmd_jourfixe_report_to cmd_release_show cmd_release_tick cmd_api cmd_help cmd_uuid cmd_git_push
cmd_glab cmd_duty_list cmd_duty_done cmd_duty_skip cmd_duty_snooze cmd_duty_take cmd_duty_add
cmd_duty_edit cmd_duty_rm
""".split()

# The module each handler lives in once its group has moved; every other handler is in maity.cli.
HOMES: dict[str, str] = {
    "cmd_ack": "maity.commands.report",
    "cmd_answer": "maity.commands.work",
    "cmd_api": "maity.commands.api",
    "cmd_ask": "maity.commands.work",
    "cmd_chat": "maity.commands.chats",
    "cmd_chats": "maity.commands.chats",
    "cmd_checkpoint": "maity.commands.work",
    "cmd_claim": "maity.commands.work",
    "cmd_dormant": "maity.commands.report",
    "cmd_duty_add": "maity.commands.duty",
    "cmd_duty_done": "maity.commands.duty",
    "cmd_duty_edit": "maity.commands.duty",
    "cmd_duty_list": "maity.commands.duty",
    "cmd_duty_rm": "maity.commands.duty",
    "cmd_duty_skip": "maity.commands.duty",
    "cmd_duty_snooze": "maity.commands.duty",
    "cmd_duty_take": "maity.commands.duty",
    "cmd_files_get": "maity.commands.files",
    "cmd_files_put": "maity.commands.files",
    "cmd_gh": "maity.commands.report",
    "cmd_git_push": "maity.commands.report",
    "cmd_glab": "maity.commands.report",
    "cmd_help": "maity.commands.api",
    "cmd_join": "maity.commands.join",
    "cmd_jourfixe": "maity.commands.jourfixe",
    "cmd_jourfixe_answer": "maity.commands.jourfixe",
    "cmd_jourfixe_answers": "maity.commands.jourfixe",
    "cmd_jourfixe_moderators": "maity.commands.jourfixe",
    "cmd_jourfixe_opt_out": "maity.commands.jourfixe",
    "cmd_jourfixe_post": "maity.commands.jourfixe",
    "cmd_jourfixe_report": "maity.commands.jourfixe",
    "cmd_jourfixe_report_to": "maity.commands.jourfixe",
    "cmd_jourfixe_start": "maity.commands.jourfixe",
    "cmd_jourfixe_statement": "maity.commands.jourfixe",
    "cmd_jourfixe_step": "maity.commands.jourfixe",
    "cmd_jourfixe_withdraw": "maity.commands.jourfixe",
    "cmd_limit": "maity.commands.limit",
    "cmd_link_add": "maity.commands.notes",
    "cmd_link_list": "maity.commands.notes",
    "cmd_link_remove": "maity.commands.notes",
    "cmd_memory": "maity.commands.memory",
    "cmd_memory_add": "maity.commands.memory",
    "cmd_memory_delete": "maity.commands.memory",
    "cmd_memory_search": "maity.commands.memory",
    "cmd_messages": "maity.commands.messages",
    "cmd_note_add": "maity.commands.notes",
    "cmd_note_list": "maity.commands.notes",
    "cmd_note_resolve": "maity.commands.notes",
    "cmd_placement_list": "maity.commands.placements",
    "cmd_placement_restart": "maity.commands.placements",
    "cmd_placement_start": "maity.commands.placements",
    "cmd_placement_stop": "maity.commands.placements",
    "cmd_profile_avatar": "maity.commands.profile",
    "cmd_release_list": "maity.commands.releases",
    "cmd_release_show": "maity.commands.releases",
    "cmd_release_tick": "maity.commands.releases",
    "cmd_report": "maity.commands.report",
    "cmd_request_claim": "maity.commands.work",
    "cmd_request_forward": "maity.commands.work",
    "cmd_request_withdraw": "maity.commands.work",
    "cmd_resume": "maity.commands.join",
    "cmd_roles": "maity.commands.placements",
    "cmd_runners": "maity.commands.placements",
    "cmd_say": "maity.commands.chats",
    "cmd_takeover": "maity.commands.takeover",
    "cmd_task_create": "maity.commands.tasks",
    "cmd_task_edit": "maity.commands.tasks",
    "cmd_task_list": "maity.commands.tasks",
    "cmd_task_restricted_clear": "maity.commands.restricted",
    "cmd_task_restricted_set": "maity.commands.restricted",
    "cmd_task_restricted_show": "maity.commands.restricted",
    "cmd_task_show": "maity.commands.tasks",
    "cmd_ticker": "maity.commands.ticker",
    "cmd_ticker_post": "maity.commands.ticker",
    "cmd_ticker_subscription": "maity.commands.ticker",
    "cmd_unclaim": "maity.commands.work",
    "cmd_unwatch": "maity.commands.work",
    "cmd_uuid": "maity.commands.api",
    "cmd_wait": "maity.commands.wait",
    "cmd_watch": "maity.commands.work",
}

# The client's modules: a monkeypatch on one of them is checked below.
CLIENT = re.compile(r"maity\.(?:cli|session|parser|commands\.[a-z_]+)")


def parsers(
    parser: argparse.ArgumentParser, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], argparse.ArgumentParser]]:
    yield path, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                yield from parsers(sub, (*path, name))


def test_every_command_routes_to_its_handler_where_the_split_put_it() -> None:
    routed: dict[str, Any] = {}
    for _, parser in parsers(parser_module.build_parser()):
        handler = parser.get_default("handler")
        name = getattr(handler, "__name__", "")
        if name.startswith("cmd_") and not handler.__module__.startswith("maity.runner"):
            routed[name] = handler  # the runner's agents'-side ops are maity.runner's own
    assert sorted(routed) == sorted(HANDLERS)
    for name, handler in routed.items():
        home = HOMES.get(name, "maity.cli")
        assert handler.__module__ == home, name
        assert getattr(importlib.import_module(home), name) is handler, name
        # TEXT_ARGS and the handler sets in cli.py compare handlers by identity.
        if name in vars(cli):
            assert getattr(cli, name) is handler, name


def _shown(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return repr(value)


def _action(action: argparse.Action) -> dict[str, Any]:
    """An action's settings. `required` not for a positional: it takes no `required`
    (argparse refuses it), argparse derives it from `nargs`, and the derivation changed in
    Python 3.13 (`*` and REMAINDER positionals are no longer required), so on 3.11 and 3.12
    it would differ from the pinned file while nothing of the CLI did."""
    choices = action.choices
    shown = {
        "class": type(action).__name__,
        "option_strings": list(action.option_strings),
        "dest": action.dest,
        "nargs": _shown(action.nargs),
        "const": _shown(action.const),
        "default": _shown(action.default),
        "type": getattr(action.type, "__name__", _shown(action.type)),
        "choices": list(choices) if choices is not None else None,
        "required": action.required,
        "help": action.help,
        "metavar": _shown(action.metavar),
    }
    if not action.option_strings and not isinstance(action, argparse._SubParsersAction):
        del shown["required"]  # a subcommand's `required` is set (add_subparsers), not derived
    return shown


def structure() -> dict[str, Any]:
    pages: dict[str, Any] = {}
    for path, parser in parsers(parser_module.build_parser()):
        handler = parser.get_default("handler")
        pages[" ".join(("maity", *path))] = {
            "prog": parser.prog,
            "description": parser.description,
            "epilog": parser.epilog,
            "formatter": getattr(parser.formatter_class, "__name__", None),
            "handler": getattr(handler, "__name__", None) if handler is not None else None,
            "actions": [_action(a) for a in parser._actions],
        }
    return pages


def test_the_parser_is_as_pinned() -> None:
    """Every page's options, help texts, choices, defaults and handler, as at the split's base. The
    rendered help differs between Python versions; split_check compares it against the base."""
    now = structure()
    if os.environ.get(WRITE_GOLDEN) == "1":
        GOLDEN.write_text(json.dumps(now, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    pinned = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert sorted(now) == sorted(pinned)
    for page, shape in pinned.items():
        assert now[page] == shape, page


def client_modules() -> list[str]:
    package = SRC / "maity"
    names = ["maity.cli"]
    names += [f"maity.{n}" for n in ("session", "parser") if (package / f"{n}.py").is_file()]
    for path in sorted((package / "commands").glob("*.py")):
        if path.name != "__init__.py":
            names.append(f"maity.commands.{path.stem}")
    return names


@pytest.mark.parametrize("module", client_modules())
def test_each_module_of_the_client_imports_on_its_own(module: str) -> None:
    """Imported first, in a fresh interpreter: no module depends on cli.py having loaded first."""
    done = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        env={**os.environ, "PYTHONPATH": str(SRC)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def patchable(module: str) -> set[str]:
    """The names `module` binds at its top level and its own code also reads: a monkeypatch on
    one reaches that code. A name it only re-exports (bound by an import, read nowhere in it)
    is not among them: patching it there reaches no caller. Empty for a module that does not
    exist."""
    spec = importlib.util.find_spec(module)
    if spec is None or spec.origin is None:
        return set()
    tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
    bound: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            bound.update(n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((a.asname or a.name).split(".")[0] for a in node.names)
    read = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return bound & read


def _dotted(node: ast.expr) -> str | None:
    """`a.b.c` written as names and attributes, as text; None for anything else."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return f"{head}.{node.attr}" if head is not None else None
    return None


def patch_findings(source: str, where: str) -> tuple[int, list[str]]:
    """The monkeypatches on client modules in a test's `source`, and what is wrong with them.
    Both forms of `setattr`: a module object and a name (`setattr(cli, "x", value)`, the module
    imported under any name, or written dotted, `maity.cli`), and a dotted string
    (`setattr("maity.cli.x", value)`). Each must name something the module binds and reads,
    and must not pass `raising`, by keyword or by position."""
    tree = ast.parse(source)
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if CLIENT.fullmatch(f"{node.module}.{alias.name}"):
                    aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname and CLIENT.fullmatch(alias.name):
                    aliases[alias.asname] = alias.name
    count, findings = 0, []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "setattr"
            and node.args
        ):
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            module, _, name = first.value.rpartition(".")
            positional = 2  # target, value
        else:
            dotted = _dotted(first)
            module = aliases.get(dotted, dotted) if dotted is not None else ""
            second = node.args[1] if len(node.args) > 1 else None
            if not (isinstance(second, ast.Constant) and isinstance(second.value, str)):
                continue
            name, positional = second.value, 3  # target, name, value
        if not CLIENT.fullmatch(module):
            continue
        count += 1
        at = f"{where}:{node.lineno}"
        if len(node.args) > positional or any(k.arg == "raising" for k in node.keywords):
            findings.append(f"{at}: passes raising")
        if name not in patchable(module):
            findings.append(f"{at}: no code in {module} reads a {name} of its own")
    return count, findings


def test_a_monkeypatch_on_the_client_reaches_the_code_it_patches() -> None:
    """A monkeypatch on a client module names something the module binds and its own code
    reads, and never passes raising: a patch of a name the module only re-exports, or of one
    it no longer has, would test nothing."""
    total, findings = 0, list[str]()
    for path in sorted(TESTS.glob("test_*.py")):
        count, found = patch_findings(path.read_text(encoding="utf-8"), path.name)
        total, findings = total + count, findings + found
    assert findings == []
    assert total  # the check sees the patches it is about


@pytest.mark.parametrize(
    ("line", "finding"),
    [
        # A name cli.py no longer re-exports (tsk-h0jr5438j96c): it lives in maity.session or a
        # command module, and a patch on maity.cli would reach nothing.
        ('monkeypatch.setattr("maity.cli.ProjectClient", object)', "reads a ProjectClient"),
        ('monkeypatch.setattr(cli, "cmd_wait", print)', "reads a cmd_wait"),
        ('monkeypatch.setattr(cli, "_event_line", print)', "reads a _event_line"),
        # Exported for maity_runner, but no code in cli.py reads it: patching it there tests
        # nothing either.
        ('monkeypatch.setattr(cli, "VersionAction", object)', "reads a VersionAction"),
        ('monkeypatch.setattr(cli, "ProjectClient", object)', "reads a ProjectClient"),
        ('monkeypatch.setattr(maity.cli, "ProjectClient", object)', "reads a ProjectClient"),
        ('monkeypatch.setattr("maity.cli.no_such_name", 1, raising=False)', "passes raising"),
        ('monkeypatch.setattr("maity.cli.no_such_name", 1, raising=False)', "no_such_name"),
        ('monkeypatch.setattr("maity.session.time", object(), False)', "passes raising"),
        ('monkeypatch.setattr(cli, "_main", print, False)', "passes raising"),
        ('monkeypatch.setattr(core, "time", object(), raising=True)', "passes raising"),
    ],
)
def test_the_patch_guard_finds_what_reaches_nothing(line: str, finding: str) -> None:
    source = f"import maity.cli\nfrom maity import cli\nfrom maity import session as core\n{line}\n"
    count, findings = patch_findings(source, "t.py")
    assert count == 1
    assert any(finding in f for f in findings), findings


@pytest.mark.parametrize(
    "line",
    [
        'monkeypatch.setattr("maity.session.time", object())',
        'monkeypatch.setattr(core, "time", object())',
        'monkeypatch.setattr(cli, "_main", print)',
    ],
)
def test_the_patch_guard_passes_a_patch_that_reaches_its_code(line: str) -> None:
    source = f"from maity import cli\nfrom maity import session as core\n{line}\n"
    assert patch_findings(source, "t.py") == (1, [])
