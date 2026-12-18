"""The runner's managed harness tools (docs/api.md §15.16): configuration, side-by-side
versions, the update check and rollback, against a fake vendor installer."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest
from maity_runner import installers, tools
from test_runner import MINIMAL, parse, problems

# The real installers register on import (config imports them lazily); imported first, so a
# test's fake replaces them and nothing here ever reaches a vendor.
assert installers.INSTALLERS_REGISTERED

BASE = MINIMAL.format(url="https://hub.example", state_dir="/srv/runner-state")


class FakeInstaller:
    """Writes a script that prints its version; `broken` versions print something else."""

    def __init__(self, latest: str = "1.0.0") -> None:
        self.offered = latest
        self.broken: set[str] = set()
        self.unreachable = False
        self.installed: list[str] = []

    def latest(self) -> str:
        if self.unreachable:
            raise tools.InstallError("network")
        return self.offered

    def install(self, version: str, into: Path) -> Path:
        self.installed.append(version)
        found = into / "bin" / "tool"
        found.parent.mkdir()
        answer = "garbage" if version in self.broken else version
        found.write_text(f"#!/bin/sh\necho {answer}\n", encoding="utf-8")
        found.chmod(found.stat().st_mode | stat.S_IXUSR)
        return found

    def version_of(self, binary: Path) -> str | None:
        text = binary.read_text(encoding="utf-8")
        return text.split("echo ", 1)[1].strip()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeInstaller:
    installer = FakeInstaller()
    monkeypatch.setitem(tools.INSTALLERS, "codex", lambda: installer)
    return installer


def test_install_and_update_are_off_by_default() -> None:
    cfg = parse(BASE + "\n[harness.codex]\n")
    assert (cfg.harnesses["codex"].install, cfg.harnesses["codex"].update) == (False, "never")
    assert cfg.maity_update == "never"


def test_the_configuration_names_install_and_update(fake: FakeInstaller) -> None:
    cfg = parse(
        BASE + '\n[harness.codex]\ninstall = true\nupdate = "daily"\n[maity]\nupdate = "daily"\n'
    )
    assert (cfg.harnesses["codex"].install, cfg.harnesses["codex"].update) == (True, "daily")
    assert cfg.maity_update == "daily"


def test_a_harness_without_an_installer_cannot_be_managed() -> None:
    found = problems(BASE + "\n[harness.pi]\ninstall = true\n")
    assert any("no installer for this harness" in p for p in found), found
    found = problems(BASE + '\n[harness.pi]\nupdate = "daily"\n')
    assert any("no installer for this harness" in p for p in found), found


def test_antigravity_can_be_installed_and_updated() -> None:
    """As Google's installer checks it (req-d0y0e1cgkk90, tsk-p2hsxnhydz0w)."""
    cfg = parse(BASE + '\n[harness.antigravity]\ninstall = true\nupdate = "daily"\n')
    harness = cfg.harnesses["antigravity"]
    assert (harness.install, harness.update) == (True, "daily")
    assert tools.INSTALLERS["antigravity"] is installers.Antigravity
    found = problems(BASE + '\n[harness.antigravity]\ninstall = true\ntrack = "newest"\n')
    assert any("only a harness with a sandbox-checked version" in p for p in found), found


def test_check_names_a_cpu_agy_fails_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    """agy fails on a CPU without PCLMULQDQ: `check` says so as an error, before the runner
    has installed it too, and says nothing where it cannot tell."""
    from maity_runner import commands

    def lines(has: bool | None, table: str = "install = true") -> list[tuple[str, str]]:
        cfg = parse(BASE + f"\n[harness.antigravity]\n{table}\n")
        monkeypatch.setattr(installers, "pclmul", lambda: has)
        report = commands.Report()
        commands._check_harness(
            report, cfg.harnesses["antigravity"], str(tmp_path / "empty"),
            tools_dir=tmp_path / "tools", layout="single",
        )  # fmt: skip
        return [(level, text) for level, text in report.lines if "PCLMULQDQ" in text]

    found = lines(False)
    assert len(found) == 1 and found[0][0] == "error", found
    assert "the runner's install and update refuse it here" in found[0][1]
    # Managed by its update alone, as keeper.managed counts it, the same.
    assert "refuse it here" in lines(False, 'update = "daily"')[0][1]
    # Not managed: the error stays, without the runner's part.
    unmanaged = lines(False, "")
    assert unmanaged[0][0] == "error" and "refuse it here" not in unmanaged[0][1]
    assert [level for level, _ in lines(True)] == ["ok"]
    assert lines(None) == []


def test_check_warns_when_a_managed_binary_answers_another_version(tmp_path: Path) -> None:
    """agy updates itself in the background; `check` names a managed binary whose own answer
    is not the version the runner installed."""
    from maity_runner import commands

    cfg = parse(BASE + '\n[harness.antigravity]\nupdate = "daily"\n')
    harness = cfg.harnesses["antigravity"]
    tools.save(tmp_path, "antigravity", tools.ToolState(version="1.5.24"))
    report = commands.Report()
    commands._check_managed_version(report, harness, "1.5.30", tmp_path)
    assert [level for level, _ in report.lines] == ["warn"]
    assert "answers 1.5.30" in report.lines[0][1] and "agy updates itself" in report.lines[0][1]
    report = commands.Report()
    commands._check_managed_version(report, harness, "1.5.24", tmp_path)
    commands._check_managed_version(report, cfg.harnesses["antigravity"], None, tmp_path)
    assert report.lines == []


def test_opencode_can_be_installed_and_updated() -> None:
    cfg = parse(
        BASE + '\n[harness.opencode]\ninstall = true\nupdate = "daily"\n'
        'models = ["xai/grok-4"]\n'
    )
    assert (cfg.harnesses["opencode"].install, cfg.harnesses["opencode"].update) == (
        True,
        "daily",
    )
    assert tools.INSTALLERS["opencode"] is installers.OpenCode
    # `track` stays for a harness with a sandbox-checked version only.
    found = problems(BASE + '\n[harness.opencode]\ninstall = true\ntrack = "newest"\n')
    assert any("only a harness with a sandbox-checked version" in p for p in found), found


def test_check_says_opencode_can_replace_the_other_managed_tools() -> None:
    """In the `single` layout an installed opencode still has no OS sandbox, so `check` keeps
    saying that its agents can replace the binaries of the other tools the runner manages."""
    from maity_runner import commands

    def warnings(harnesses: str) -> list[str]:
        report = commands.Report()
        commands._check_managed_beside_unsandboxed(report, parse(BASE + harnesses))
        return [text for level, text in report.lines if level == "warn"]

    opencode = '\n[harness.opencode]\ninstall = true\nmodels = ["xai/grok-4"]\n'
    found = warnings(opencode + '[harness.codex]\nupdate = "daily"\n[harness.claude-code]\n')
    assert len(found) == 1 and "replace the binaries" in found[0], found
    assert "(codex)" in found[0]  # claude-code is not managed here, opencode itself is left out
    assert warnings(opencode) == []
    assert warnings("\n[harness.codex]\ninstall = true\n") == []


def test_check_names_an_opencode_still_to_be_installed_as_unsandboxed(tmp_path: Path) -> None:
    """A managed opencode the runner has not installed yet is no reason to skip what `check`
    says about opencode's missing sandbox."""
    from maity_runner import commands

    cfg = parse(BASE + '\n[harness.opencode]\ninstall = true\nmodels = ["xai/grok-4"]\n')
    report = commands.Report()
    commands._check_harness(
        report, cfg.harnesses["opencode"], str(tmp_path / "empty"),
        tools_dir=tmp_path / "tools", layout="single",
    )  # fmt: skip
    texts = [(level, text) for level, text in report.lines]
    assert any("not installed yet" in text for _, text in texts), texts
    assert any(
        level == "warn" and "harness opencode: no OS sandbox" in text for level, text in texts
    ), texts


def test_a_staging_that_cannot_be_made_ends_failed_not_installing(tmp_path: Path) -> None:
    """A version directory that cannot be made (here `versions` is a file) ends the attempt
    as `failed`, never left `installing`, and installs nothing."""
    installer = FakeInstaller("1.2.3")
    tools.root(tmp_path, "codex").mkdir(parents=True)
    (tools.root(tmp_path, "codex") / "versions").write_text("not a directory\n")
    state = tools.take(tmp_path, "codex", installer, "t")
    assert (state.state, state.reason) == ("failed", "installer_failed")
    assert tools.load(tmp_path, "codex").state == "failed"
    assert installer.installed == []


def test_a_managed_tool_takes_no_binary_of_the_operators(fake: FakeInstaller) -> None:
    found = problems(BASE + '\n[harness.codex]\nupdate = "daily"\nbinary = "/opt/codex"\n')
    assert any("binary" in p for p in found), found
    assert problems(BASE + '\n[harness.codex]\nupdate = "weekly"\n')
    assert problems(BASE + '\n[maity]\nupdate = "hourly"\n')


def test_the_first_install_and_an_update_keep_the_version_before(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    state = tools.take(tmp_path, "codex", fake, "2026-11-14T06:00:00Z")
    assert (state.version, state.previous_version, state.state) == ("1.0.0", None, "current")
    first = tools.binary(tmp_path, "codex")
    assert first is not None and first.is_file()
    fake.offered = "1.1.0"
    state = tools.take(tmp_path, "codex", fake, "2026-11-15T06:00:00Z")
    assert (state.version, state.previous_version) == ("1.1.0", "1.0.0")
    assert first.is_file()  # a session that started on it keeps running it
    assert tools.binary(tmp_path, "codex") != first
    fake.offered = "1.2.0"
    tools.take(tmp_path, "codex", fake, "2026-11-16T06:00:00Z")
    assert first.is_file()  # an install never removes a version: prune does
    assert tools.prune(tmp_path, "codex", set()) == ["1.0.0"]
    assert not first.exists()  # one kept version, not more
    assert tools.take(tmp_path, "codex", fake, "now").version == "1.2.0"  # nothing newer
    assert fake.installed == ["1.0.0", "1.1.0", "1.2.0"]


def test_prune_keeps_a_version_a_running_session_started_from(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    tools.take(tmp_path, "codex", fake, "t1")
    first = tools.binary(tmp_path, "codex")
    assert first is not None
    for version in ("1.1.0", "1.2.0"):
        fake.offered = version
        tools.take(tmp_path, "codex", fake, "t")
    assert tools.prune(tmp_path, "codex", {str(first)}) == []  # a session still runs it
    assert tools.prune(tmp_path, "codex", None) == []  # a session whose binary is unknown
    assert first.is_file()
    assert tools.prune(tmp_path, "codex", set()) == ["1.0.0"]  # it has ended
    assert sorted(p.name for p in (tmp_path / "codex" / "versions").iterdir()) == [
        "1.1.0", "1.2.0",
    ]  # fmt: skip


def test_a_rollback_while_an_update_runs_is_refused_and_overwrites_nothing(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "1.1.0"
    tools.take(tmp_path, "codex", fake, "t2")
    seen: list[str] = []
    install = fake.install

    def install_with_a_rollback(version: str, into: Path) -> Path:
        # `maity-runner tools rollback` from another shell, mid-install; a new open file,
        # so the lock is contended as from another process
        with pytest.raises(ValueError, match="an install or update is running"):
            tools.rollback(tmp_path, "codex")
        seen.append(str(tools.prune(tmp_path, "codex", set())))  # nor is anything removed
        return install(version, into)

    fake.install = install_with_a_rollback  # type: ignore[method-assign]
    fake.offered = "1.2.0"
    state = tools.take(tmp_path, "codex", fake, "t3")
    assert seen == ["[]"]
    assert (state.version, state.previous_version) == ("1.2.0", "1.1.0")
    assert tools.load(tmp_path, "codex").version == "1.2.0"
    assert (tmp_path / "codex" / "versions" / "1.0.0").is_dir()
    done = tools.rollback(tmp_path, "codex")  # once the update is done, it goes through
    assert (done.version, done.previous_version) == ("1.1.0", "1.2.0")


def test_the_tool_lock_fails_fast_without_wait_and_waits_with_it(tmp_path: Path) -> None:
    """Held from another open file, as another process holds it: without `wait` Busy at once
    with the tool named; with `wait` the lock is taken once the holder lets go."""
    import fcntl
    import os
    import threading

    (tmp_path / "codex").mkdir()
    fd = os.open(tmp_path / "codex" / tools.LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    inside = threading.Event()

    def waiter() -> None:
        with tools.locked(tmp_path, "codex"):
            inside.set()

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(tools.Busy) as busy:
            with tools.locked(tmp_path, "codex", wait=False):
                pass
        assert str(busy.value) == "codex: an install or update is running"
        thread = threading.Thread(target=waiter, daemon=True)
        thread.start()
        assert not inside.wait(0.3)  # still waiting while the lock is held
    finally:
        os.close(fd)
    assert inside.wait(10)
    thread.join(10)
    with tools.locked(tmp_path, "codex", wait=False):  # released again on exit
        pass


def test_a_version_that_does_not_run_is_removed_and_reported(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "1.1.0"
    fake.broken.add("1.1.0")
    state = tools.take(tmp_path, "codex", fake, "t2")
    assert (state.version, state.state, state.reason) == ("1.0.0", "failed", "version_failed")
    assert not tools.version_dir(tmp_path, "codex", "1.1.0").exists()
    later = tools.take(tmp_path, "codex", fake, "t3")
    assert later.version == "1.0.0"  # not tried again
    assert fake.installed == ["1.0.0", "1.1.0"]
    # No rollback happened: the later check keeps the state the failed answer gave (§15.16).
    assert (later.state, later.reason) == ("failed", "version_failed")
    # Both lists: `skipped` keeps a runner from before `failed` from retaking it.
    assert (later.skipped, later.failed) == (["1.1.0"], ["1.1.0"])
    shown = tools.report(tmp_path, "codex", install=True, update="always", sessions_on_older=0)
    assert (shown["state"], shown["reason"], shown["version"]) == (
        "failed", "version_failed", "1.0.0",
    )  # fmt: skip


def test_a_failed_first_install_is_not_reported_current_by_a_later_check(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    fake.broken.add("1.0.0")
    tools.take(tmp_path, "codex", fake, "t1")
    later = tools.take(tmp_path, "codex", fake, "t2")
    assert (later.version, later.state, later.reason) == (None, "failed", "version_failed")
    assert fake.installed == ["1.0.0"]  # not tried again


def test_a_newer_take_prunes_a_failed_version_it_passes(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "1.1.0"
    fake.broken.add("1.1.0")
    tools.take(tmp_path, "codex", fake, "t2")
    assert tools.load(tmp_path, "codex").failed == ["1.1.0"]
    fake.offered = "1.2.0"
    state = tools.take(tmp_path, "codex", fake, "t3")
    assert (state.version, state.state, state.reason) == ("1.2.0", "current", None)
    assert (state.skipped, state.failed) == ([], [])  # 1.1.0 is below the version now in use
    saved = tools.load(tmp_path, "codex")
    assert (saved.skipped, saved.failed) == ([], [])


def test_a_rollback_left_version_reports_rolled_back_not_failed(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    fake.offered = "1.0.0"
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "1.1.0"
    tools.take(tmp_path, "codex", fake, "t2")
    tools.rollback(tmp_path, "codex")
    later = tools.take(tmp_path, "codex", fake, "t3")
    assert (later.version, later.state, later.reason) == ("1.0.0", "rolled_back", None)
    assert (later.skipped, later.failed) == (["1.1.0"], [])


# What a runner from before `failed` (c927fcf9) does with `state.json`: its ToolState has no
# `failed`, so it loads without it and every save writes the file back without it.
LEGACY_FIELDS = (
    "version", "previous_version", "latest", "state", "reason", "checked_at", "updated_at",
    "update_requested_at", "skipped", "held",
)  # fmt: skip


def legacy_load_save(tmp_path: Path) -> dict[str, object]:
    path = tools.root(tmp_path, "codex") / "state.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    legacy = {k: v for k, v in data.items() if k in LEGACY_FIELDS}
    path.write_text(json.dumps(legacy, indent=1) + "\n", encoding="utf-8")
    return legacy


def test_a_downgrade_round_trip_does_not_let_the_old_runner_retake_a_failed_version(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "1.1.0"
    fake.broken.add("1.1.0")
    tools.take(tmp_path, "codex", fake, "t2")
    # The previous runner reads and rewrites the file: `failed` is gone, `skipped` is not, so
    # its own check finds 1.1.0 in `skipped` and does not install it.
    legacy = legacy_load_save(tmp_path)
    assert "failed" not in legacy
    assert legacy["skipped"] == ["1.1.0"]
    # Back on the new runner: not retaken. The one thing a legacy write loses is the kind, so
    # the check reports `rolled_back` once more (cli/context/runner.md).
    back = tools.take(tmp_path, "codex", fake, "t3")
    assert fake.installed == ["1.0.0", "1.1.0"]
    assert (back.version, back.state, back.reason) == ("1.0.0", "rolled_back", None)
    assert (back.skipped, back.failed) == (["1.1.0"], [])


def test_a_state_file_from_before_failed_loads_and_keeps_its_skipped(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    """`skipped` was one list for both kinds and `state.json` had no `failed`: such a file
    loads with `failed` empty, and its skipped version is reported as before."""
    fake.offered = "1.0.0"
    tools.take(tmp_path, "codex", fake, "t1")
    path = tools.root(tmp_path, "codex") / "state.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("failed", None)
    data["skipped"] = ["1.1.0"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert tools.load(tmp_path, "codex").failed == []
    fake.offered = "1.1.0"
    later = tools.take(tmp_path, "codex", fake, "t2")
    assert (later.version, later.state, later.skipped, later.failed) == (
        "1.0.0", "rolled_back", ["1.1.0"], [],
    )  # fmt: skip
    assert fake.installed == ["1.0.0"]


def test_an_unreachable_vendor_is_network(tmp_path: Path, fake: FakeInstaller) -> None:
    fake.unreachable = True
    state = tools.take(tmp_path, "codex", fake, "t1")
    assert (state.version, state.state, state.reason) == (None, "failed", "network")


def test_rollback_swaps_and_a_second_rollback_swaps_back(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    """The contract's example: 320 in use, 308 kept, latest 320 (§15.16)."""
    fake.offered = "2.1.308"
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "2.1.320"
    tools.take(tmp_path, "codex", fake, "t2")
    state = tools.rollback(tmp_path, "codex")
    assert (state.version, state.previous_version, state.state) == (
        "2.1.308",
        "2.1.320",
        "rolled_back",
    )
    again = tools.take(tmp_path, "codex", fake, "t3")  # the daily check finds 320 and leaves it
    assert (again.version, again.state) == ("2.1.308", "rolled_back")
    state = tools.rollback(tmp_path, "codex")
    assert (state.version, state.previous_version, state.state) == (
        "2.1.320",
        "2.1.308",
        "current",
    )
    tools.rollback(tmp_path, "codex")
    fake.offered = "2.1.321"  # a newer one ends rolled_back
    state = tools.take(tmp_path, "codex", fake, "t4")
    assert (state.version, state.previous_version, state.state) == (
        "2.1.321",
        "2.1.308",
        "current",
    )


def test_rollback_needs_a_kept_version(tmp_path: Path, fake: FakeInstaller) -> None:
    tools.take(tmp_path, "codex", fake, "t1")
    with pytest.raises(ValueError, match="no kept version"):
        tools.rollback(tmp_path, "codex")


def test_the_report_follows_the_contract(tmp_path: Path, fake: FakeInstaller) -> None:
    missing = tools.report(tmp_path, "codex", install=False, update="never", sessions_on_older=0)
    assert (missing["version"], missing["state"], missing["latest"]) == (None, "missing", None)
    tools.take(tmp_path, "codex", fake, "2026-11-14T06:00:00Z", requested_at="R1")
    entry = tools.report(tmp_path, "codex", install=True, update="daily", sessions_on_older=2)
    assert entry == {
        "id": "codex",
        "install": True,
        "update": "daily",
        "version": "1.0.0",
        "previous_version": None,
        "latest": "1.0.0",
        "state": "current",
        "reason": None,
        "checked_at": "2026-11-14T06:00:00Z",
        "updated_at": "2026-11-14T06:00:00Z",
        "sessions_on_older": 2,
        "update_requested_at": "R1",
    }
    assert set(entry) == {
        "id", "install", "update", "version", "previous_version", "latest", "state",
        "reason", "checked_at", "updated_at", "sessions_on_older", "update_requested_at",
    }  # fmt: skip


def test_an_installer_that_leaves_its_directory_is_refused(
    tmp_path: Path, fake: FakeInstaller, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "elsewhere"

    def install(version: str, into: Path) -> Path:
        outside.write_text("#!/bin/sh\necho 1.0.0\n", encoding="utf-8")
        return outside

    monkeypatch.setattr(fake, "install", install)
    monkeypatch.setattr(fake, "version_of", lambda binary: "1.0.0")
    state = tools.take(tmp_path, "codex", fake, "t1")
    assert (state.version, state.state, state.reason) == (None, "failed", "installer_failed")


def test_tools_are_managed_on_the_local_single_layout_only(fake: FakeInstaller) -> None:
    """§15.16 "Where": an ssh target is only reported on; the agent_user layout's agents could
    not reach the runner's private state_dir, so it is refused there for now."""
    managed = '\n[harness.codex]\nupdate = "daily"\n'
    shared = '\n[backend]\nkind = "local"\n[backend.local]\nlayout = "agent_user"\n'
    found = problems(BASE + shared + 'agent_user = "maity-agents"\n' + managed)
    assert any("not available in the agent_user layout" in p for p in found), found
    assert parse(BASE + shared + 'agent_user = "maity-agents"\n' + "\n[harness.codex]\n")


def test_an_installer_that_raises_anything_ends_as_failed(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    """A body cut short (IncompleteRead) or any other slip of an installer: the attempt is
    failed, nothing half-installed stays, and the next round does not see `installing`."""
    import http.client

    def cut_short(version: str, into: Path) -> Path:
        (into / "part").write_text("x")
        raise http.client.IncompleteRead(b"x", 10)

    fake.install = cut_short  # type: ignore[method-assign]
    state = tools.take(tmp_path, "codex", fake, "t1")
    assert (state.state, state.reason, state.version) == ("failed", "installer_failed", None)
    assert tools.load(tmp_path, "codex").state == "failed"
    assert list((tmp_path / "codex" / "versions").iterdir()) == []

    def no_answer() -> str:
        raise RuntimeError("the vendor's page changed")

    fake.latest = no_answer  # type: ignore[method-assign]
    assert tools.take(tmp_path, "codex", fake, "t2").reason == "installer_failed"


def test_a_binary_outside_its_directory_is_never_run(tmp_path: Path, fake: FakeInstaller) -> None:
    outside = tmp_path / "elsewhere"
    outside.write_text("#!/bin/sh\necho 1.0.0\n")
    asked: list[Path] = []
    fake.install = lambda version, into: outside  # type: ignore[method-assign]

    def answer(binary: Path) -> str:
        asked.append(binary)
        return "1.0.0"

    fake.version_of = answer  # type: ignore[method-assign]
    state = tools.take(tmp_path, "codex", fake, "t")
    assert (state.state, state.reason) == ("failed", "installer_failed")
    assert asked == []  # refused before its version answer runs it


def test_a_link_out_of_the_directory_is_neither_installed_nor_started(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    outside = tmp_path / "elsewhere"
    outside.write_text("#!/bin/sh\necho 1.0.0\n")

    def linked(version: str, into: Path) -> Path:
        (into / "bin").mkdir()
        (into / "bin" / "tool").symlink_to(outside)  # inside as written, outside followed
        return into / "bin" / "tool"

    fake.install = linked  # type: ignore[method-assign]
    state = tools.take(tmp_path / "t", "codex", fake, "t")
    assert (state.state, state.reason) == ("failed", "installer_failed")
    # and one planted after the install is not started either
    good = FakeInstaller()
    tools.take(tmp_path, "codex", good, "t")
    found = tools.binary(tmp_path, "codex")
    assert found is not None
    found.unlink()
    found.symlink_to(outside)
    assert tools.binary(tmp_path, "codex") is None


# --- track: the update held at the sandbox-checked version, or the newest -----------------------


def test_track_defaults_to_checked_and_names_its_values() -> None:
    cfg = parse(BASE + "\n[harness.claude-code]\n")
    assert cfg.harnesses["claude-code"].track == "checked"
    cfg = parse(BASE + '\n[harness.claude-code]\ntrack = "newest"\n')
    assert cfg.harnesses["claude-code"].track == "newest"
    found = problems(BASE + '\n[harness.claude-code]\ntrack = "latest"\n')
    assert any("track" in p and "one of checked, newest" in p for p in found), found


def test_track_is_refused_where_no_version_was_checked() -> None:
    found = problems(BASE + '\n[harness.codex]\ntrack = "newest"\n')
    assert any("harness.codex.track" in p and "sandbox-checked version" in p for p in found), found


def test_a_cap_installs_the_checked_version_not_the_newest(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    fake.offered = "2.1.330"
    state = tools.take(tmp_path, "codex", fake, "t1", cap="2.1.325")
    assert (state.version, state.latest, state.held, state.state) == (
        "2.1.325", "2.1.330", "2.1.325", "current",
    )  # fmt: skip
    assert fake.installed == ["2.1.325"]
    entry = tools.report(tmp_path, "codex", install=True, update="daily", sessions_on_older=0)
    # The hub sees the vendor's newest as before (§15.16) and `current`: nothing is pending.
    assert (entry["version"], entry["latest"], entry["state"]) == ("2.1.325", "2.1.330", "current")
    assert "held" not in entry  # the hub's fields only
    again = tools.take(tmp_path, "codex", fake, "t2", cap="2.1.325")  # the next daily check
    assert (again.version, again.state, fake.installed) == ("2.1.325", "current", ["2.1.325"])
    state = tools.take(tmp_path, "codex", fake, "t3")  # newest: no cap
    assert (state.version, state.previous_version, state.held) == ("2.1.330", "2.1.325", None)


def test_a_cap_above_the_newest_takes_the_newest(tmp_path: Path, fake: FakeInstaller) -> None:
    fake.offered = "2.1.320"
    state = tools.take(tmp_path, "codex", fake, "t1", cap="2.1.325")
    assert (state.version, state.latest, state.held) == ("2.1.320", "2.1.320", None)


def test_a_cap_never_goes_back_on_its_own(tmp_path: Path, fake: FakeInstaller) -> None:
    """After a switch from newest to checked, the version above the cap stays in use."""
    fake.offered = "2.1.330"
    tools.take(tmp_path, "codex", fake, "t1")
    state = tools.take(tmp_path, "codex", fake, "t2", cap="2.1.325")
    assert (state.version, state.previous_version, state.state) == ("2.1.330", None, "current")
    assert fake.installed == ["2.1.330"]


def test_an_unreadable_cap_holds_rather_than_take_the_newest(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    fake.offered = "2.1.330"
    state = tools.take(tmp_path, "codex", fake, "t1", cap="2.1.x")
    assert state.version != "2.1.330" and "2.1.330" not in fake.installed


def test_rollback_works_under_a_cap(tmp_path: Path, fake: FakeInstaller) -> None:
    fake.offered = "2.1.318"
    tools.take(tmp_path, "codex", fake, "t1", cap="2.1.325")
    fake.offered = "2.1.330"
    tools.take(tmp_path, "codex", fake, "t2", cap="2.1.325")
    state = tools.rollback(tmp_path, "codex", cap="2.1.325")
    assert (state.version, state.previous_version, state.state) == (
        "2.1.318", "2.1.325", "rolled_back",
    )  # fmt: skip
    again = tools.take(tmp_path, "codex", fake, "t3", cap="2.1.325")  # leaves the left one
    assert (again.version, again.state) == ("2.1.318", "rolled_back")
    state = tools.rollback(tmp_path, "codex", cap="2.1.325")  # back at the held target
    assert (state.version, state.latest, state.state) == ("2.1.325", "2.1.330", "current")
    raised = tools.take(tmp_path, "codex", fake, "t4", cap="2.1.330")  # CHECKED rose
    assert (raised.version, raised.previous_version, raised.held, raised.latest) == (
        "2.1.330", "2.1.325", None, "2.1.330",
    )  # fmt: skip


def test_a_runner_above_its_held_version_is_not_rolled_back(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    """After a rollback and a rollback forward the held version is itself in `skipped`: the
    next capped check still reports `current` for the version in use above it."""
    fake.offered = "2.1.325"
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "2.1.330"
    tools.take(tmp_path, "codex", fake, "t2")  # newest: 2.1.330, 2.1.325 kept
    tools.take(tmp_path, "codex", fake, "t3", cap="2.1.325")  # switched to checked
    tools.rollback(tmp_path, "codex", cap="2.1.325")
    state = tools.rollback(tmp_path, "codex", cap="2.1.325")  # forward again
    assert (state.version, state.skipped, state.state) == ("2.1.330", ["2.1.325"], "current")
    daily = tools.take(tmp_path, "codex", fake, "t4", cap="2.1.325")
    assert (daily.version, daily.held, daily.state) == ("2.1.330", "2.1.325", "current")


def test_a_rollback_is_measured_against_the_active_cap_not_the_last_check(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    """Right after a switch to checked (no capped check yet, `held` unset), a rollback to the
    checked version is `current`; right after a switch back to newest, the last check's hold
    no longer counts."""
    fake.offered = "2.1.325"
    tools.take(tmp_path, "codex", fake, "t1")
    fake.offered = "2.1.330"
    tools.take(tmp_path, "codex", fake, "t2")  # newest: 2.1.330, 2.1.325 kept, held None
    state = tools.rollback(tmp_path, "codex", cap="2.1.325")
    assert (state.version, state.held, state.state) == ("2.1.325", "2.1.325", "current")
    state = tools.rollback(tmp_path, "codex", cap="2.1.325")  # forward to 2.1.330
    state = tools.rollback(tmp_path, "codex")  # switched back to newest: 2.1.325 again
    assert (state.version, state.held, state.state) == ("2.1.325", None, "rolled_back")


def test_an_unreadable_newest_holds_at_the_cap(tmp_path: Path, fake: FakeInstaller) -> None:
    fake.offered = "2.1.x"
    state = tools.take(tmp_path, "codex", fake, "t1", cap="2.1.325")
    assert (fake.installed, state.version, state.held) == (["2.1.325"], "2.1.325", "2.1.325")


def test_track_on_a_harness_without_a_checked_version_is_one_problem() -> None:
    found = [p for p in problems(BASE + '\n[harness.codex]\ntrack = "bad"\n') if "track" in p]
    assert len(found) == 1 and "sandbox-checked version" in found[0], found


@pytest.mark.parametrize("value", ["true", "1", '["checked"]', '{ value = "checked" }'])
def test_a_track_that_is_no_string_names_both_choices(value: str) -> None:
    """A Boolean, integer, array or table gets one problem naming both choices; on a harness
    without a checked version it stays the one problem that the key does not belong there."""
    said = problems(BASE + f"\n[harness.claude-code]\ntrack = {value}\n")
    found = [p for p in said if "track" in p]
    assert found == ["harness.claude-code.track: expected a string, one of checked, newest"], found
    found = [p for p in problems(BASE + f"\n[harness.codex]\ntrack = {value}\n") if "track" in p]
    assert len(found) == 1 and "sandbox-checked version" in found[0], found


def test_a_rollback_from_an_unchecked_version_rejects_that_version_not_the_checked_one(
    tmp_path: Path, fake: FakeInstaller
) -> None:
    """Case F (A2207): from 2.1.320 to 2.1.335 under newest, then track = checked with
    CHECKED 2.1.330 and a rollback to the kept 2.1.320. The next capped check takes the held
    2.1.330, older than the left 2.1.335: checked means run the checked version (§15.16
    "Rollback"). The left version stays in `skipped`, is no longer kept for a rollback, and
    goes once no session uses it; a second rollback returns to 2.1.320."""
    fake.offered = "2.1.320"
    tools.take(tmp_path, "claude-code", fake, "t1")
    fake.offered = "2.1.335"
    tools.take(tmp_path, "claude-code", fake, "t2")  # newest: 2.1.335, 2.1.320 kept
    state = tools.rollback(tmp_path, "claude-code", cap="2.1.330")  # now checked
    assert (state.version, state.previous_version, state.skipped, state.state) == (
        "2.1.320", "2.1.335", ["2.1.335"], "rolled_back",
    )  # fmt: skip
    fake.installed.clear()
    daily = tools.take(tmp_path, "claude-code", fake, "t3", cap="2.1.330")
    assert fake.installed == ["2.1.330"]
    assert (daily.version, daily.previous_version, daily.latest, daily.held) == (
        "2.1.330", "2.1.320", "2.1.335", "2.1.330",
    )  # fmt: skip
    assert (daily.skipped, daily.state) == (["2.1.335"], "current")
    assert tools.prune(tmp_path, "claude-code", set()) == ["2.1.335"]
    again = tools.take(tmp_path, "claude-code", fake, "t4", cap="2.1.330")
    assert (fake.installed, again.version, again.state) == (["2.1.330"], "2.1.330", "current")
    newest = tools.take(tmp_path, "claude-code", fake, "t5")  # back to newest: not on its own
    assert (fake.installed, newest.version, newest.state) == (["2.1.330"], "2.1.330", "rolled_back")
    back = tools.rollback(tmp_path, "claude-code", cap="2.1.330")
    assert (back.version, back.previous_version) == ("2.1.320", "2.1.330")


@pytest.mark.parametrize(
    ("version", "above"),
    [("2.1.326", True), ("2.1.326-rc.1", True), ("2.1.325", False), ("2.1.325+b1", False),
     ("2.1.325-rc.1", False), ("2.1.318", False), (None, False), ("garbage", False)],
)  # fmt: skip
def test_above_the_checked_version_reads_as_the_gate_does(
    version: str | None, above: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_runner import capabilities

    monkeypatch.setitem(capabilities.CHECKED, "claude-code", "2.1.325")
    assert capabilities.above_checked("claude-code", version) is above
    assert capabilities.above_checked("codex", version) is False
