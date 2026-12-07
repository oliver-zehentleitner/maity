"""Checks that moving code out of `cli.py` into other modules is a pure move (tsk-kg27jk3305bn,
item 14). Standard library only; run from `cli/` (`make split-check BASE=<commit>`).

`check BASE`: the top-level definitions of `src/maity/cli.py` at BASE (functions, classes,
assignments, each with its decorators and the comment lines above it) are compared with those of
the client's modules in the working tree (cli.py, session.py, parser.py, commands/*.py):

- every definition of BASE has exactly one home, and its text there is byte-identical (cut
  into lines as Python counts them, newlines untranslated);
- the package initializer commands/__init__.py holds a docstring at most;
- no module has a definition that BASE did not have (imports, module docstrings and cli.py's
  `__all__`, the list of what it re-exports, aside);
- every `cli.<name>` the tests read, and every `maity_cli.<name>` maity_runner reads, is still
  bound in cli.py (defined there or imported);
- the parser built by BASE's cli.py and the one built now print the same help, in this
  interpreter, for `maity` and every command and subcommand, and route each to a handler of the
  same name.

It prints which definitions live in which module, and exits 1 on any finding.

`deps [NAME...]`: for the top-level definitions of the client's modules in the working tree, the
top-level names of those modules each one uses, and which module defines them: what a
definition needs where it is moved to. Without NAME, every definition.

`ranges [MODULE]`: each top-level definition of a client module (maity.cli by default) with its
first and last line, its comment lines included: the lines a move takes.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import importlib
import os
import re
import subprocess
import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

CLI = Path(__file__).resolve().parents[1]
SRC = CLI / "src"
PACKAGE = SRC / "maity"
OLD_PATH = "cli/src/maity/cli.py"
COLUMNS = "100"


@dataclass(frozen=True)
class Segment:
    names: tuple[str, ...]
    text: str  # the comment lines above, the decorators and the statement, as whole lines
    line: int
    first: int = 0  # the segment's first and last line, its comment lines included
    last: int = 0


def modules() -> dict[str, Path]:
    """The client's modules in the working tree, by dotted name."""
    found = {"maity.cli": PACKAGE / "cli.py"}
    for name in ("session", "parser"):
        if (PACKAGE / f"{name}.py").is_file():
            found[f"maity.{name}"] = PACKAGE / f"{name}.py"
    commands = PACKAGE / "commands"
    if commands.is_dir():
        for path in sorted(commands.glob("*.py")):
            if path.name != "__init__.py":
                found[f"maity.commands.{path.stem}"] = path
    return found


def bound_names(node: ast.stmt) -> tuple[str, ...]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return (node.name,)
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign):
        targets = list(node.targets)
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        targets = [node.target]
    names: list[str] = []
    for target in targets:
        for sub in ast.walk(target):
            if isinstance(sub, ast.Name):
                names.append(sub.id)
    return tuple(names)


def is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


LINE_END = re.compile(r"\r\n|\r|\n")


def physical_lines(source: str) -> list[str]:
    """The source's lines as Python counts them (`lineno`): ended only by \\n, \\r\\n or \\r.
    Not `str.splitlines`, which also ends a line at U+2028, U+0085 and other characters
    Python keeps inside one line (in a string or a comment), and would shift every slice."""
    lines: list[str] = []
    start = 0
    for end in LINE_END.finditer(source):
        lines.append(source[start : end.end()])
        start = end.end()
    if start < len(source):
        lines.append(source[start:])
    return lines


def initializer_findings(path: Path) -> list[str]:
    """The package initializer may hold a docstring and nothing else: code there would be
    code the comparison with BASE never sees."""
    tree = ast.parse(source_of(path))
    body = tree.body[1:] if tree.body and is_docstring(tree.body[0]) else tree.body
    return [
        f"{path.name}:{node.lineno}: a top-level {type(node).__name__} in the package initializer"
        for node in body
    ]


def segments(source: str, where: str) -> tuple[list[Segment], list[str]]:
    """The module's top-level definitions, and a finding for every other kind of statement."""
    tree = ast.parse(source)
    lines = physical_lines(source)
    found: list[Segment] = []
    problems: list[str] = []
    previous_end = 0
    for index, node in enumerate(tree.body):
        start = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
        end = node.end_lineno or node.lineno
        if isinstance(node, (ast.Import, ast.ImportFrom)) or (index == 0 and is_docstring(node)):
            previous_end = end
            continue
        names = bound_names(node)
        if not names:
            problems.append(f"{where}:{node.lineno}: a top-level {type(node).__name__} that binds no name")
            previous_end = end
            continue
        first, stop = previous_end, start - 1  # 0-based: lines[first:stop] lie above
        while first < stop and not lines[first].strip():
            first += 1
        while stop > first and not lines[stop - 1].strip():
            stop -= 1
        text = "".join(lines[first:stop] + lines[start - 1 : end])
        found.append(Segment(names, text, node.lineno, first + 1 if stop > first else start, end))
        previous_end = end
    return found, problems


def old_source(base: str) -> str:
    """cli.py at BASE, its bytes decoded as they are (no newline translation)."""
    shown = subprocess.run(
        ["git", "show", f"{base}:{OLD_PATH}"], cwd=CLI, check=True, capture_output=True
    )
    return shown.stdout.decode("utf-8")


def source_of(path: Path) -> str:
    """A module's bytes decoded as they are: `read_text` would turn \\r\\n into \\n."""
    return path.read_bytes().decode("utf-8")


def bindings(source: str) -> set[str]:
    """Every name a module binds at its top level: definitions and imports."""
    names: set[str] = set()
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        else:
            names.update(bound_names(node))
    return names


def attributes_read(path: Path, module_alias: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == module_alias
        ):
            names.add(node.attr)
    return names


def parsers(parser: argparse.ArgumentParser, path: tuple[str, ...] = ()) -> Iterator[
    tuple[tuple[str, ...], argparse.ArgumentParser]
]:
    yield path, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                yield from parsers(sub, (*path, name))


def help_pages(build: object) -> dict[tuple[str, ...], tuple[str, str]]:
    assert callable(build)
    pages: dict[tuple[str, ...], tuple[str, str]] = {}
    for path, parser in parsers(build()):
        handler = parser.get_default("handler")
        pages[path] = (parser.format_help(), getattr(handler, "__name__", repr(handler)))
    return pages


def load_old(source: str) -> types.ModuleType:
    module = types.ModuleType("cli_at_base")
    module.__file__ = str(PACKAGE / "cli.py")
    sys.modules[module.__name__] = module  # dataclasses look their module up
    exec(compile(source, "cli.py at BASE", "exec"), module.__dict__)  # noqa: S102
    return module


def check(base: str) -> int:
    findings: list[str] = []
    old, problems = segments(old_source(base), f"cli.py@{base}")
    findings += problems
    initializer = PACKAGE / "commands" / "__init__.py"
    if initializer.is_file():
        findings += initializer_findings(initializer)
    homes: dict[tuple[str, ...], list[tuple[str, Segment]]] = {}
    texts: dict[str, str] = {}
    for module, path in modules().items():
        texts[module] = source_of(path)
        found, problems = segments(texts[module], str(path.relative_to(CLI)))
        findings += problems
        for segment in found:
            homes.setdefault(segment.names, []).append((module, segment))
    placed: dict[str, list[str]] = {}
    old_names = set()
    for segment in old:
        old_names.add(segment.names)
        shown = ", ".join(segment.names)
        at = homes.get(segment.names, [])
        if not at:
            findings.append(f"{shown} (cli.py:{segment.line} at BASE) is in no module")
            continue
        if len(at) > 1:
            findings.append(f"{shown} is defined in {len(at)} places: {[m for m, _ in at]}")
        module, now = at[0]
        if now.text != segment.text:
            diff = difflib.unified_diff(
                segment.text.splitlines(keepends=True),
                now.text.splitlines(keepends=True),
                f"cli.py@{base}",
                module,
            )
            findings.append(f"{shown} changed in {module}:\n{''.join(diff)}")
        placed.setdefault(module, []).append(shown)
    for names, at in homes.items():
        if names not in old_names:
            for module, segment in at:
                if module == "maity.cli" and names == ("__all__",):
                    continue  # the re-exports' list, for mypy's no_implicit_reexport
                findings.append(f"{', '.join(names)} in {module}:{segment.line} is not BASE's")
    cli_names = bindings(texts["maity.cli"])
    readers = [(p, "cli") for p in sorted((CLI / "tests").glob("*.py"))]
    readers.append((CLI / "runner" / "src" / "maity_runner" / "cli.py", "maity_cli"))
    for path, alias in readers:
        for name in sorted(attributes_read(path, alias) - cli_names):
            if not name.startswith("__") and name not in ("py", "yml", "js", "tar"):
                findings.append(f"{path.relative_to(CLI)} reads cli.{name}, not bound in cli.py")
    os.environ["COLUMNS"] = COLUMNS
    sys.path.insert(0, str(SRC))
    before = help_pages(load_old(old_source(base)).build_parser)
    after = help_pages(importlib.import_module("maity.cli").build_parser)
    for path in sorted(set(before) | set(after)):
        shown = " ".join(("maity", *path))
        if path not in after:
            findings.append(f"`{shown}` is gone")
        elif path not in before:
            findings.append(f"`{shown}` is new")
        elif before[path][1] != after[path][1]:
            findings.append(f"`{shown}` routes to {after[path][1]}, was {before[path][1]}")
        elif before[path][0] != after[path][0]:
            diff = difflib.unified_diff(
                before[path][0].splitlines(keepends=True),
                after[path][0].splitlines(keepends=True),
                "BASE",
                "now",
            )
            findings.append(f"`{shown} --help` changed:\n{''.join(diff)}")
    for module in modules():
        names = placed.get(module, [])
        print(f"{module}: {len(names)} definitions")
        if module != "maity.cli" and names:
            print("  " + " ".join(names))
    print(f"help pages compared: {len(before)}, BASE {base}")
    for finding in findings:
        print(f"split-check: {finding}", file=sys.stderr)
    if findings:
        print(f"split-check: {len(findings)} finding(s)", file=sys.stderr)
        return 1
    print("split-check: a pure move")
    return 0


def deps(wanted: list[str]) -> int:
    defined: dict[str, str] = {}
    trees: dict[str, ast.Module] = {}
    for module, path in modules().items():
        trees[module] = ast.parse(source_of(path))
        for node in trees[module].body:
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                for name in bound_names(node):
                    defined[name] = module
    for module, tree in trees.items():
        for node in tree.body:
            names = bound_names(node) if not isinstance(node, (ast.Import, ast.ImportFrom)) else ()
            if not names or (wanted and not set(names) & set(wanted)):
                continue
            used = {
                sub.id
                for sub in ast.walk(node)
                if isinstance(sub, ast.Name) and sub.id in defined and sub.id not in names
            }
            shown = " ".join(f"{n}[{defined[n].rsplit('.', 1)[-1]}]" for n in sorted(used))
            print(f"{module}:{node.lineno} {','.join(names)}: {shown}")
    return 0


def ranges(module: str) -> int:
    path = modules()[module]
    found, _ = segments(source_of(path), str(path))
    for segment in found:
        print(f"{segment.first} {segment.last} {','.join(segment.names)}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="split_check", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    one = sub.add_parser("check", help="compare with cli.py at BASE")
    one.add_argument("base", help="the commit the split started from")
    two = sub.add_parser("deps", help="what each definition uses")
    two.add_argument("names", nargs="*")
    three = sub.add_parser("ranges", help="each definition's first and last line")
    three.add_argument("module", nargs="?", default="maity.cli")
    args = parser.parse_args(argv)
    if args.action == "check":
        return check(args.base)
    if args.action == "ranges":
        return ranges(args.module)
    return deps(args.names)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
