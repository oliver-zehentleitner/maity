"""`pgenv`: the session's command started with its own test cluster and password, or neither
(tsk-w7qtcbzcshn9, the review of #2032)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import posix
from maity_runner import pgenv

from maity import clonecheck
from maity.runner import scratchop

pytestmark = [
    posix,
    pytest.mark.skipif(not scratchop.supported(), reason="no descriptor-relative open here"),
]


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """What pgenv would have exec'd: the command and the environment it would have had."""
    seen: list[dict[str, Any]] = []

    def execvp(file: str, args: list[str]) -> None:
        seen.append({"file": file, "args": list(args), "env": dict(os.environ)})
        raise SystemExit(0)  # an exec does not return

    monkeypatch.setattr(os, "execvp", execvp)
    for name in (pgenv.PASSWORD, pgenv.PG_DIR, clonecheck.PLACEMENT_ENV):
        monkeypatch.delenv(name, raising=False)
    return seen


def _holder(tmp_path: Path) -> tuple[Path, Path, str]:
    root = tmp_path / "ws"
    root.mkdir()
    leaf = root / scratchop.PG_HOLDER / "plc-0003"
    assert scratchop.pg_make(str(root), str(leaf))["pg_pass"] is True
    return root, leaf, leaf.read_text().strip()


def _run(root: Path, leaf: Path, cluster: str = "/s/pg") -> None:
    with pytest.raises(SystemExit):
        pgenv.main([str(root), str(leaf), cluster, "--", "sh", "-c", "true"])


def test_the_own_placement_gets_its_cluster_and_password(
    tmp_path: Path, started: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, leaf, password = _holder(tmp_path)
    monkeypatch.setenv(clonecheck.PLACEMENT_ENV, "plc-0003")
    _run(root, leaf)
    (call,) = started
    assert call["file"] == "sh" and call["args"] == ["sh", "-c", "true"]
    assert call["env"][pgenv.PASSWORD] == password and call["env"][pgenv.PG_DIR] == "/s/pg"
    assert password not in " ".join(call["args"])


@pytest.mark.parametrize("placed", ["plc-0004", "", None])
def test_another_or_no_placement_gets_neither(
    tmp_path: Path, started: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
    placed: str | None,
) -> None:  # fmt: skip
    root, leaf, _ = _holder(tmp_path)
    if placed is not None:
        monkeypatch.setenv(clonecheck.PLACEMENT_ENV, placed)
    _run(root, leaf)
    (call,) = started
    assert pgenv.PASSWORD not in call["env"] and pgenv.PG_DIR not in call["env"]


@pytest.mark.parametrize("planted", ["missing", "wide", "link", "odd"])
def test_a_password_file_not_vouched_for_gives_neither(
    tmp_path: Path, started: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
    planted: str,
) -> None:  # fmt: skip
    root, leaf, _ = _holder(tmp_path)
    if planted == "missing":
        leaf.unlink()
    elif planted == "wide":
        leaf.chmod(0o644)
    elif planted == "link":
        leaf.unlink()
        other = tmp_path / "other"
        other.write_text("b" * 64 + "\n")
        other.chmod(0o600)
        leaf.symlink_to(other)
    else:
        leaf.write_text("a b\n")
    monkeypatch.setenv(clonecheck.PLACEMENT_ENV, "plc-0003")
    _run(root, leaf)
    (call,) = started
    assert pgenv.PASSWORD not in call["env"] and pgenv.PG_DIR not in call["env"]


def test_values_set_before_are_cleared_when_none_is_given(
    tmp_path: Path, started: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A MAITY_PG_DIR or password the launch environment carried never survives without the
    password pgenv read: a cluster dir without its password would be made with trust."""
    root, leaf, _ = _holder(tmp_path)
    monkeypatch.setenv(pgenv.PG_DIR, "/elsewhere/pg")
    monkeypatch.setenv(pgenv.PASSWORD, "planted")
    _run(root, leaf)  # no MAITY_PLACEMENT: nothing is read
    (call,) = started
    assert pgenv.PASSWORD not in call["env"] and pgenv.PG_DIR not in call["env"]


def _planted(tmp_path: Path) -> Path:
    """A directory whose `maity` and `maity_runner` fail on import: the session's clone could
    hold them. Under `-I` neither the working directory nor PYTHONPATH is searched."""
    here = tmp_path / "clone"
    for package in ("maity", "maity_runner"):
        (here / package).mkdir(parents=True)
        (here / package / "__init__.py").write_text("raise SystemExit('planted package loaded')\n")
    return here


@pytest.mark.parametrize("placed", ["plc-0003", "plc-0004", "", "plc-0003\n", "not an id", None])
def test_run_as_the_runner_launches_it(tmp_path: Path, placed: str | None) -> None:
    """Started the way adapters.pg_launch starts it (this interpreter, `-I -m
    maity_runner.pgenv`), from a directory with planted packages and PYTHONPATH naming it: the
    installed maity imports (clonecheck through scratchop) and only the own placement id gets
    the cluster and its password; another, an empty or a malformed id, or none, gets neither."""
    root, leaf, password = _holder(tmp_path)
    here = _planted(tmp_path)
    env = {k: v for k, v in os.environ.items() if k not in (pgenv.PASSWORD, pgenv.PG_DIR)}
    env.pop(clonecheck.PLACEMENT_ENV, None)
    env["PYTHONPATH"] = str(here)
    if placed is not None:
        env[clonecheck.PLACEMENT_ENV] = placed
    show = 'printf "%s|%s" "${MAITY_PG_DIR-unset}" "${MAITY_PG_PASSWORD-unset}"'
    argv = [sys.executable, "-I", "-m", "maity_runner.pgenv", str(root), str(leaf), "/s/pg",
            "--", "sh", "-c", show]  # fmt: skip
    done = subprocess.run(argv, cwd=here, env=env, capture_output=True, text=True, timeout=60,
                          check=False)  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert "planted" not in done.stderr
    assert done.stdout == (f"/s/pg|{password}" if placed == "plc-0003" else "unset|unset")


def test_run_as_the_runner_loads_clonecheck(tmp_path: Path) -> None:
    """The import chain under `-I`: pgenv loads maity.clonecheck, the installed one. The
    reference is the same interpreter's, with `-I` from a clean directory and no PYTHONPATH,
    not this process's: pytest puts the checkout's sources first (pyproject's pythonpath), and
    a regular install's file is elsewhere."""
    here = _planted(tmp_path)
    clean = tmp_path / "clean"
    clean.mkdir()
    probe = "import sys, maity_runner.pgenv; print(sys.modules['maity.clonecheck'].__file__)"
    plain = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    reference = subprocess.run([sys.executable, "-I", "-c", probe], cwd=clean, env=plain,
                               capture_output=True, text=True, timeout=60, check=True)  # fmt: skip
    done = subprocess.run([sys.executable, "-I", "-c", probe], cwd=here,
                          env={**plain, "PYTHONPATH": str(here)}, capture_output=True,
                          text=True, timeout=60, check=True)  # fmt: skip
    loaded = Path(done.stdout.strip())
    assert loaded == Path(reference.stdout.strip())
    assert here not in loaded.parents


def test_a_malformed_call_starts_nothing(started: list[dict[str, Any]]) -> None:
    assert pgenv.main(["/w", "/w/.maity-pg/plc-0003", "/s/pg", "sh"]) == 2  # no `--`
    assert pgenv.main(["/w", "/w/.maity-pg/plc-0003", "/s/pg", "--"]) == 2  # no command
    assert started == []
