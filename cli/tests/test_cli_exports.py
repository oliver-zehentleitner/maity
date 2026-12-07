"""What `maity.cli` hands on (tsk-h0jr5438j96c): the entry point and the names a released
maity-runner reads from it (`from maity import cli as maity_cli`), nothing a test alone needs.
The tests read every other name in the module that defines it."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from maity import cli, parser, session

CLI = Path(__file__).resolve().parents[1]
TESTS = CLI / "tests"
RUNNER_CLI = CLI / "runner" / "src" / "maity_runner" / "cli.py"

# The union over every released runner: `git grep 'maity_cli\.'` at each `cli-v*` and `v*` tag.
# cli-v0.1.0 and v0.1.0 to v0.1.3 read these eight; no earlier tag has a separate runner package.
RUNNER_READS = {
    "VersionAction",
    "_utf8_streams",
    "_explain",
    "EXIT_ERROR",
    "EXIT_USAGE",
    "EXIT_REFUSED",
    "EXIT_MAINTENANCE",
    "EXIT_INTERRUPTED",
}
ENTRY_POINT = {"main"}  # `maity = "maity.cli:main"`, `python -m maity`


def test_all_is_the_entry_point_and_the_runners_names() -> None:
    assert len(cli.__all__) == len(set(cli.__all__))
    assert set(cli.__all__) == ENTRY_POINT | RUNNER_READS


@pytest.mark.parametrize("name", sorted(ENTRY_POINT | RUNNER_READS))
def test_each_name_is_importable_from_maity_cli(name: str) -> None:
    namespace: dict[str, object] = {}
    exec("from maity.cli import *", namespace)  # noqa: S102
    assert namespace[name] is getattr(cli, name)


def test_the_re_exports_are_the_defining_modules_objects() -> None:
    assert cli.VersionAction is parser.VersionAction
    for name in sorted(RUNNER_READS):
        if name.startswith("EXIT_"):
            assert getattr(cli, name) is getattr(session, name), name


def attributes_read(source: str, alias: str) -> set[str]:
    return {
        node.attr
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == alias
    }


def test_the_runner_in_this_tree_reads_only_exported_names() -> None:
    """A new read by maity_runner is a new name in the released interface: add it to
    RUNNER_READS and to `__all__` together."""
    read = attributes_read(RUNNER_CLI.read_text(encoding="utf-8"), "maity_cli")
    assert read and read <= set(cli.__all__)


def defined_in_cli() -> set[str]:
    """The names cli.py defines itself (functions, classes, assignments), not what it imports."""
    tree = ast.parse(Path(cli.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names.update(n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name))
    return names


def cli_reads(source: str, where: str, allowed: set[str]) -> list[str]:
    """Every `cli.<name>` in a test's source, `cli` being `from maity import cli`, whose name
    `maity.cli` neither defines nor exports."""
    tree = ast.parse(source)
    aliases = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "maity" and not node.level
        for alias in node.names
        if alias.name == "cli"
    }
    return [
        f"{where}: cli.{name}"
        for alias in sorted(aliases)
        for name in sorted(attributes_read(source, alias))
        if name not in allowed and not name.startswith("__")
    ]


def test_tests_read_from_maity_cli_only_what_it_defines_or_exports() -> None:
    allowed = defined_in_cli() | set(cli.__all__)
    findings: list[str] = []
    for path in sorted(TESTS.glob("*.py")):
        findings += cli_reads(path.read_text(encoding="utf-8"), path.name, allowed)
    assert findings == []


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("from maity import cli\ncli.Session\n", ["t.py: cli.Session"]),
        ("from maity import cli as c\nc.cmd_wait\n", ["t.py: cli.cmd_wait"]),
        ("from maity import cli\ncli.main\ncli._load_texts\ncli.EXIT_USAGE\n", []),
        ("from maity import session as cli\ncli.Session\n", []),
    ],
)
def test_the_read_check_finds_a_name_cli_does_not_hand_on(source: str, found: list[str]) -> None:
    allowed = defined_in_cli() | set(cli.__all__)
    assert cli_reads(source, "t.py", allowed) == found
