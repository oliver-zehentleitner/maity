"""The runner is its own package, `maity-runner` (`maity_runner`), beside `maity` at one version;
what the runner starts as the agents' user stays in `maity` as `maity.runner`
(cli/context/runner.md)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tomllib
from importlib import resources
from pathlib import Path

import pytest
from maity_runner import cli as runner_cli

import maity
from maity import cli
from maity import parser as parser_module
from maity.runner import internal

CLI = Path(__file__).resolve().parents[1]
AGENTS_SIDE = (
    "folder", "internal", "limitread", "logcap", "loop", "plaincall", "restart", "scratchop",
    "skillop", "trust", "worktree", "codexd", "stub", "procstat",
)  # fmt: skip


def test_maity_imports_nothing_of_the_runner() -> None:
    """An agent's `maity` carries no runner: maity's CLI and every module of its agents' side
    import, in an interpreter that has `maity` alone, and load no `maity_runner` module."""
    code = (
        "import sys, importlib\n"
        "import maity.cli\n"
        f"for name in {AGENTS_SIDE!r}:\n"
        "    importlib.import_module('maity.runner.' + name)\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] == 'maity_runner')\n"
        "assert not loaded, loaded\n"
        "print('ok')\n"
    )
    # -S: no site, so no installed or editable package (the runner's included) is on the path;
    # only cli/src, through PYTHONPATH. The check first shows maity_runner is not importable.
    code = (
        "try:\n"
        "    import maity_runner  # noqa: F401\n"
        "except ImportError:\n"
        "    pass\n"
        "else:\n"
        "    raise SystemExit('maity_runner is importable here; the check proves nothing')\n" + code
    )
    env = {**os.environ, "PYTHONPATH": str(CLI / "src")}
    done = subprocess.run(
        [sys.executable, "-S", "-c", code], env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ok"


def test_the_two_packages_share_one_version() -> None:
    """The runner uses maity's own modules, so it pins maity exactly: the four places name one
    version (release-cli.yml checks the tag against them too)."""
    with (CLI / "pyproject.toml").open("rb") as fh:
        project = tomllib.load(fh)["project"]
    with (CLI / "runner" / "pyproject.toml").open("rb") as fh:
        runner = tomllib.load(fh)["project"]
    assert project["name"] == "maity" and runner["name"] == "maity-runner"
    assert project["version"] == maity.__version__ == runner["version"]
    assert runner["dependencies"] == [f"maity=={maity.__version__}"]


@pytest.mark.skipif(sys.platform == "win32", reason="`maity runner` refuses on Windows first")
@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["pair", "https://h/r/x", "--code", "a"], internal.EXIT_MOVED),
        (["serve", "--config", "/x"], internal.EXIT_MOVED_SERVE),
        (["install", "https://h/r/x", "--code-file", "-"], internal.EXIT_MOVED),
        (["stop-all", "--grace", "5", "--config", "/x"], internal.EXIT_MOVED),
    ],
)
def test_an_operator_command_under_maity_names_the_new_package(
    argv: list[str], code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """`maity runner <command>` from before the split says where it went, whatever options the
    old line had; `serve` exits 78 so an old systemd unit stops instead of restarting."""
    assert cli.main(["runner", *argv]) == code
    err = capsys.readouterr().err
    assert "pipx install maity-runner" in err and f"maity-runner {argv[0]}" in err


def _choices(parser: argparse.ArgumentParser) -> set[str]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("no subcommands")


def test_every_runner_command_has_its_moved_line_in_maity() -> None:
    """Each command of `maity-runner` is one `maity runner` names as moved, and maity keeps no
    other handler for any of them."""
    commands = _choices(runner_cli.build_parser())
    assert commands == set(internal.MOVED)
    runner = parser_module.build_parser()
    sub = next(a for a in runner._actions if isinstance(a, argparse._SubParsersAction)).choices[
        "runner"
    ]
    for name in commands:
        assert sub.parse_known_args([name])[0].handler is internal._moved


def test_the_unit_and_the_release_key_ship_with_the_runner_only() -> None:
    """The systemd unit and Claude Code's release key are the runner's: in maity_runner, not in
    maity's wheel."""
    runner = resources.files("maity_runner")
    agents = resources.files("maity.runner")
    for name in ("maity-runner.service", "claude-code-release.asc"):
        assert runner.joinpath(name).is_file()
        assert not agents.joinpath(name).is_file()
