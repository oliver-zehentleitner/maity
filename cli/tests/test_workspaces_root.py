"""The workspaces root as the agents' side names it (workspace.agents_root): resolved here,
as given on an ssh host. Every caller is pinned with the same root, a link to a real directory:
a local target names the real directory, an ssh target names the link as given, and the
sandbox deny lists name the root the way `scratch_of` does (tsk-ev3tbfynctj9)."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from maity_runner import commands, config, supervisor, workspace
from maity_runner.asuser import REALPATHS, RUNNER, AsUser, Ssh
from maity_runner.install import toml_str
from test_runner import minimal, parse

from maity.runner import scratchop


class Side:
    """An agents' side that only records the root each call is anchored at."""

    def __init__(self, remote: bool, there: bool = True) -> None:
        self.here = not remote
        self.direct = not remote
        self.user = None
        self.there = there
        self.calls: list[tuple[str, Any]] = []

    def pg(self, op: str, under: Path, path: Path) -> dict[str, Any]:
        self.calls.append((f"pg {op}", (under, path)))
        return {}

    def scratch(self, op: str, root: Path, holder: Path) -> None:
        self.calls.append((f"scratch {op}", (root, holder)))
        raise OSError("stop here")

    def exists(self, path: Path, kind: str = "-e") -> bool:
        self.calls.append(("exists", path))
        return self.there

    def git_leftovers(self, under: Path, repo: Path) -> dict[str, Any]:
        self.calls.append(("git_leftovers", under))
        return {"removed": [], "kept": []}


@pytest.fixture(params=["local", "ssh"])
def given(request: pytest.FixtureRequest, tmp_path: Path) -> SimpleNamespace:
    """A root that is a link: `named` is what the agents' side calls it on this target."""
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    remote = request.param == "ssh"
    return SimpleNamespace(
        link=link, real=real, remote=remote, host="build-1" if remote else "",
        named=link if remote else real.resolve(),
    )  # fmt: skip


def target_of(given: SimpleNamespace, side: Side) -> Any:
    return SimpleNamespace(
        as_user=side, workspaces=given.link, host=given.host, name=given.host or "local"
    )


def test_the_helper_resolves_here_and_keeps_the_root_as_given_on_a_host(
    given: SimpleNamespace,
) -> None:
    assert workspace.agents_root(given.link, given.host) == given.named
    assert workspace.agents_root(given.link, given.remote) == given.named
    assert workspace.agents_root(given.link) == given.link.resolve()


def test_scratch_clone_and_holder_are_built_below_that_root(given: SimpleNamespace) -> None:
    root = given.named
    assert workspace.scratch_holder_of(given.link, given.host) == root / ".scratch"
    now = workspace.scratch_of(given.link, "maity", "plc-0003", given.host)
    assert now == root / ".scratch" / "maity" / "plc-0003"
    old = workspace.scratch_of(given.link, "maity", "plc-0003", given.host, former=True)
    assert old == root / "maity" / ".scratch" / "plc-0003"
    place = workspace.locate(given.link, "maity", "agent-3", given.host)
    assert place.path == root / "maity" / "agent-3" and place.host == given.host


def test_the_password_holder_and_its_file_are_named_below_that_root(
    given: SimpleNamespace,
) -> None:
    side = Side(given.remote)
    target = target_of(given, side)
    logs: list[str] = []
    stub = cast(Any, SimpleNamespace(log=logs.append))
    holder = supervisor.Supervisor._pg_holder(stub, target)
    assert holder == given.named / scratchop.PG_HOLDER
    assert side.calls == [("pg make", (given.named, holder))]
    side.calls.clear()
    assert supervisor.Supervisor._remove_pg_pass(stub, {"id": "plc-0003"}, target)
    assert side.calls == [
        ("pg remove", (given.named, given.named / scratchop.PG_HOLDER / "plc-0003"))
    ]


def test_the_scratch_layout_probe_and_the_holder_check_use_that_root(
    given: SimpleNamespace,
) -> None:
    side = Side(given.remote)
    target = target_of(given, side)
    asked: list[Path] = []

    def there(_: Any, path: Path, name_only: bool = False) -> bool:
        asked.append(path)
        return True

    stub = cast(Any, SimpleNamespace(
        _is_there_on=there, lock=threading.Lock(), layout_unknown=set(), log=print
    ))  # fmt: skip
    supervisor.Supervisor._host_layout(stub, target)
    assert asked == [given.named, given.named / ".scratch"]
    assert side.calls == [("scratch holder", (given.named, given.named / ".scratch"))]


def test_a_start_makes_the_holder_under_that_root(given: SimpleNamespace) -> None:
    side = Side(given.remote)
    target = target_of(given, side)
    stub = cast(Any, SimpleNamespace(log=print))
    placement = {"id": "plc-0003", "project_id": "maity"}
    harness = config.Harness("codex", ("supervised",), "supervised")
    with pytest.raises(workspace.Refused):
        supervisor.Supervisor._scratch(stub, placement, harness, target)
    assert side.calls == [("scratch holder", (given.named, given.named / ".scratch"))]


def test_the_git_leftovers_are_anchored_at_that_root(
    given: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspace, "owned", lambda *args, **kwargs: None)
    side = Side(given.remote)
    target = target_of(given, side)
    place = workspace.Workspace(given.named / "maity" / "agent-3", "maity", "agent-3", given.host)
    stub = cast(Any, SimpleNamespace(log=print, cfg=None))
    supervisor.Supervisor._clear_git_leftovers(stub, {"id": "plc-0003"}, place, "agent-3", target)
    assert ("git_leftovers", given.named) in side.calls


def test_the_other_scratches_are_listed_and_named_below_that_root(
    given: SimpleNamespace,
) -> None:
    named = given.named / ".scratch" / "maity"  # another project's directory in the holder
    side = Side(given.remote)
    if given.remote:
        side.run = lambda argv, **_: subprocess.CompletedProcess(argv, 0, f"{named}\0", "")  # type: ignore[attr-defined]
    else:
        (given.real / ".scratch" / "maity" / "plc-0004").mkdir(parents=True)
    found = supervisor.other_scratches(given.link, None, cast(Any, side), given.host)
    assert found == [named]
    if given.remote:
        assert ("exists", given.named) in side.calls


def test_the_other_clones_credentials_are_named_below_that_root(given: SimpleNamespace) -> None:
    other = given.named / "maity" / "agent-4" / ".git" / "maity"
    side = Side(given.remote)
    clone = given.named / "maity" / "agent-3"
    if given.remote:
        asked: list[list[str]] = []

        def run(argv: list[str], **_: Any) -> Any:
            asked.append(argv)  # the paths are answered as the host would, as they were given
            out = "\0".join(argv[4:]) + "\0" if argv[2] == REALPATHS else ""
            return subprocess.CompletedProcess(argv, 0, out, "")

        side.run = run  # type: ignore[attr-defined]
        assert supervisor.other_credentials(given.link, clone, cast(Any, side)) == []
        assert ("exists", given.link) in side.calls  # asked for as given, never resolved here
        assert asked[0][4:] == [str(given.link), str(clone)]
    else:
        other.mkdir(parents=True)
        (given.real / "maity" / "agent-3").mkdir(parents=True)
        found = supervisor.other_credentials(given.link, clone, cast(Any, side))
        assert found == [other]


def agents_side(given: SimpleNamespace, tmp_path: Path) -> AsUser:
    return Ssh(name="b", address="b.lan", login="m", known_hosts=tmp_path / "k") if (
        given.remote) else RUNNER  # fmt: skip


def configured(given: SimpleNamespace, harness: str) -> config.Config:
    return parse(
        minimal(
            c=f"\n[harness.{harness}]\n",
            ws=f"\n[backend.local]\nworkspaces = {toml_str(str(given.link))}\n",
        )
    )


def test_check_names_that_root_for_codex_and_claude_code(
    given: SimpleNamespace, tmp_path: Path
) -> None:
    side = agents_side(given, tmp_path)
    report = commands.Report()
    commands._check_codex_home(report, configured(given, "codex"), side)
    assert [t for lvl, t in report.lines if lvl == "ok"] == [
        f"harness codex: CODEX_HOME lies in each placement's scratch under {given.named}, "
        "which the codex sandbox re-opens"
    ]
    report = commands.Report()
    commands._check_claude_root(report, configured(given, "claude-code"), side, agent_path="/bin")
    assert [t for lvl, t in report.lines if lvl == "ok"] == [
        f"harness claude-code: nothing a session needs lies under the workspaces root "
        f"{given.named}, which is hidden from its commands"
    ]


def test_check_looks_for_a_work_tree_above_that_root(
    given: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the host's file system is this one, asked as the ssh host is: no path is resolved first
    monkeypatch.setattr(
        Ssh, "exists", lambda self, path, kind="-e": kind == "-L" and path.is_symlink()
        or kind != "-L" and path.exists(),  # fmt: skip
    )
    (tmp_path / ".git").mkdir()  # above both the link and the real directory
    report = commands.Report()
    commands._check_agy_workspaces(report, given.link, agents_side(given, tmp_path))
    assert report.failed
    text = report.lines[0][1]
    assert f"{tmp_path} has an entry .git" in text and f"under {given.link}" in text
    # an ssh host's path is looked at as given: its own link's directory first
    (given.link / ".git").mkdir()
    again = commands.Report()
    commands._check_agy_workspaces(again, given.link, agents_side(given, tmp_path))
    assert f"{given.named} has an entry .git" in again.lines[0][1]
