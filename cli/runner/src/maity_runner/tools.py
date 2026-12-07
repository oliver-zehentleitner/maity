"""The harness tools the runner manages, and `maity` itself (docs/api.md §15.16).

Each managed tool lives under `<tools_dir>/<id>/` (config.Config.tools_dir): one
directory per installed version (`versions/<version>/`) and `state.json`, which names the
version new sessions start with, the one kept for a rollback, and what the last check
found. A session keeps the absolute binary path it started with, so switching the version
in use never touches a running session. A tool the configuration does not manage is looked
up on the agents' PATH as before.

The installers themselves (which vendor package belongs to which tool) are fixed in code
(`INSTALLERS`), never taken from the configuration or the hub.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

STATES = ("current", "rolled_back", "missing", "installing", "updating", "login_needed", "failed")
REASONS = ("installer_failed", "version_failed", "network", "no_space")
_VERSION = re.compile(r"^\d+(?:\.\d+){0,3}$")


class InstallError(Exception):
    """An installer that could not finish; `reason` is one of REASONS."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


class Installer(Protocol):
    """One tool's vendor package, pinned to an exact version."""

    def latest(self) -> str:
        """The newest version the vendor offers; InstallError("network") when unreachable."""

    def install(self, version: str, into: Path) -> Path:
        """Install exactly `version` into the empty directory `into`, verifying what the
        vendor lets us verify; return the binary's path. Raise InstallError, never fall back
        to an unverified download."""

    def version_of(self, binary: Path) -> str | None:
        """The tool's own version answer, or None when it does not run."""


# Filled by the installer modules: tool id -> factory. A harness without one cannot be
# configured with `install` or `update` (config.py refuses it at load).
INSTALLERS: dict[str, Callable[[], Installer]] = {}


def version_key(version: str) -> tuple[int, ...] | None:
    """A plain dotted version as numbers; None for anything else (never ordered)."""
    return tuple(int(part) for part in version.split(".")) if _VERSION.fullmatch(version) else None


def newer(candidate: str, than: str | None) -> bool:
    if than is None:
        return True
    a, b = version_key(candidate), version_key(than)
    return a is not None and b is not None and a > b


def hold(latest: str | None, cap: str | None) -> str | None:
    """The version a cap holds the update at: `cap` when the vendor's newest (`latest`) is
    later, or when either cannot be read (never a fall back to the newest); None without a
    cap, before the first check, or when the newest is not later."""
    if cap is None or latest is None:
        return None
    if version_key(cap) is None or version_key(latest) is None or newer(latest, cap):
        return cap
    return None


@dataclass
class ToolState:
    version: str | None = None
    previous_version: str | None = None
    latest: str | None = None
    state: str = "current"
    reason: str | None = None
    checked_at: str | None = None
    updated_at: str | None = None
    update_requested_at: str | None = None
    # Versions the runner does not take again on its own (§15.16 "Rollback"): `skipped` holds
    # every one, the ones a rollback left and the ones that failed their version answer, so a
    # runner from before `failed` (which drops it on save) still never retakes them. `failed`
    # marks only the second kind and is always a subset of `skipped`: a later check that finds
    # a target in `skipped` and not in `failed` reports `rolled_back`, one in `failed` reports
    # `failed` / `version_failed` again. A state file from before `failed` has none.
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    # The version a cap (`track = "checked"`) held the last check at, when the vendor's newest
    # (`latest`) was later; None otherwise. Local only (the keeper's log), never sent to the
    # hub: `latest` keeps its meaning there (§15.16). `maity runner tools` and its rollback
    # work it out again from the active `track` (`hold`), so a switch counts at once.
    held: str | None = None


BINARY_FILE = "binary.path"  # the binary's path inside its version directory
LOCK_FILE = "lock"


class Busy(Exception):
    """Another process (the runner's install, or `maity runner tools rollback`) holds the
    tool's lock."""


def root(tools_dir: Path, tool_id: str) -> Path:
    return tools_dir / tool_id


def load(tools_dir: Path, tool_id: str) -> ToolState:
    path = root(tools_dir, tool_id) / "state.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ToolState()
    known = {k: v for k, v in data.items() if k in ToolState.__dataclass_fields__}
    return ToolState(**known)


def save(tools_dir: Path, tool_id: str, state: ToolState) -> None:
    folder = root(tools_dir, tool_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = folder / "state.json.tmp"
    tmp.write_text(json.dumps(asdict(state), indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, folder / "state.json")


@contextmanager
def locked(tools_dir: Path, tool_id: str, *, wait: bool = True) -> Iterator[None]:
    """The tool's lock across processes: `serve`'s install or update and a `rollback` from
    the command line never write `state.json` or remove a version at the same time. Without
    `wait`, Busy when another process holds it. The runner does not run on Windows
    (context/credentials.md), where nothing is locked."""
    if sys.platform == "win32":
        yield
        return
    import fcntl

    folder = root(tools_dir, tool_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(folder / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Busy(f"{tool_id}: an install or update is running") from None
        yield
    finally:
        os.close(fd)  # closing it releases the lock


def version_dir(tools_dir: Path, tool_id: str, version: str) -> Path:
    return root(tools_dir, tool_id) / "versions" / version


def binary(tools_dir: Path, tool_id: str) -> Path | None:
    """The managed binary new sessions start with, or None when none is installed."""
    state = load(tools_dir, tool_id)
    if state.version is None:
        return None
    folder = version_dir(tools_dir, tool_id, state.version)
    try:
        relative = (folder / BINARY_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    found = folder / relative
    if not relative or ".." in Path(relative).parts or not inside(found, folder):
        return None
    return found if found.is_file() else None


def inside(path: Path, folder: Path) -> bool:
    """`path` lies in `folder` as written and once every link is followed."""
    return path.is_relative_to(folder) and path.resolve().is_relative_to(folder.resolve())


def rollback(tools_dir: Path, tool_id: str, *, cap: str | None = None) -> ToolState:
    """Swap the version in use with the kept one (§15.16); a second rollback swaps back.
    The version it leaves is not taken again on its own; a newer one ends that, and under a
    cap so does the held version when it is newer than the one in use, even below the left
    one (checked means run the checked version). `cap` is the active one (keeper.cap), not
    the last check's: `rolled_back` is measured against what
    the runner would take now, right after a switch of `track` too. ValueError while an
    install or update of the tool runs: it would overwrite the swap."""
    try:
        with locked(tools_dir, tool_id, wait=False):
            return _rollback(tools_dir, tool_id, cap)
    except Busy as exc:
        raise ValueError(f"{exc}; try again when it is done") from None


def _rollback(tools_dir: Path, tool_id: str, cap: str | None) -> ToolState:
    state = load(tools_dir, tool_id)
    if state.previous_version is None or state.version is None:
        raise ValueError(f"{tool_id}: no kept version to go back to")
    left = state.version
    state.version, state.previous_version = state.previous_version, left
    state.skipped = [v for v in state.skipped if v != state.version] + [left]
    state.failed = [v for v in state.failed if v not in (left, state.version)]  # rollback owns it
    # Against what the runner would take: the held target under a cap, else the newest.
    state.held = hold(state.latest, cap)
    target = state.held or state.latest
    state.state = (
        "rolled_back" if target is not None and newer(target, state.version) else "current"
    )
    state.reason = None
    save(tools_dir, tool_id, state)
    return state


def report(
    tools_dir: Path, tool_id: str, *, install: bool, update: str, sessions_on_older: int
) -> dict[str, Any]:
    """One entry of `capabilities.tools` (§15.16)."""
    state = load(tools_dir, tool_id)
    shown = state.state
    if state.version is None and shown == "current":
        shown = "missing"
    return {
        "id": tool_id,
        "install": install,
        "update": update,
        "version": state.version,
        "previous_version": state.previous_version,
        "latest": state.latest if update != "never" else None,
        "state": shown,
        "reason": state.reason if shown == "failed" else None,
        "checked_at": state.checked_at,
        "updated_at": state.updated_at,
        "sessions_on_older": sessions_on_older,
        "update_requested_at": state.update_requested_at,
    }


def take(
    tools_dir: Path,
    tool_id: str,
    installer: Installer,
    now: str,
    *,
    requested_at: str | None = None,
    started: Callable[[], None] = lambda: None,
    cap: str | None = None,
) -> ToolState:
    """Look for a newer version and install it beside the one in use (§15.16). Used for the
    first install, the daily check and `Update now` alike. Holds the tool's lock throughout,
    so a rollback waits for it; `started` is called once `installing` or `updating` is
    saved. Never removes a version: older ones go in `prune`, once no session uses them.

    With `cap` (the sandbox-checked version, `track = "checked"`), the version taken is the
    vendor's newest when that is not later than `cap`, else `cap` itself: the newest version
    at or below it, since the vendor lists no versions and `cap` is a release that was
    checked. `latest` still records the vendor's newest, `held` the target. A runner at its
    target reports `current`: nothing is pending, the cap is the operator's setting. A
    version in use above `cap` stays: the update never goes back on its own
    (docs/runners.md)."""
    with locked(tools_dir, tool_id):
        return _take(tools_dir, tool_id, installer, now, requested_at, started, cap)


def _take(
    tools_dir: Path,
    tool_id: str,
    installer: Installer,
    now: str,
    requested_at: str | None,
    started: Callable[[], None],
    cap: str | None = None,
) -> ToolState:
    state = load(tools_dir, tool_id)
    if requested_at is not None:
        state.update_requested_at = requested_at
    first = state.version is None
    state.state, state.reason = ("installing" if first else "updating"), None
    save(tools_dir, tool_id, state)
    started()
    try:
        latest = installer.latest()
    except InstallError as error:
        return _failed(tools_dir, tool_id, state, error.reason, now)
    except Exception:  # noqa: BLE001 - an installer's slip still ends the attempt as failed
        return _failed(tools_dir, tool_id, state, "installer_failed", now)
    state.latest, state.checked_at = latest, now
    # An unreadable cap holds too: the installer then refuses it, never a fall back to newest.
    state.held = hold(latest, cap)
    latest = state.held or latest
    if (
        latest == state.version
        or latest in state.skipped
        or latest in state.failed
        or not newer(latest, state.version)
    ):
        # Only a left version above the one in use: under a cap the held one can itself be in
        # `skipped` after a rollback forward, with the version in use above it.
        above = state.version is not None and newer(latest, state.version)
        if latest in state.failed and newer(latest, state.version):  # a failed answer, no rollback
            state.state, state.reason = "failed", "version_failed"
        else:
            state.state = "rolled_back" if above and latest in state.skipped else "current"
            state.reason = None
        save(tools_dir, tool_id, state)
        return state
    target = version_dir(tools_dir, tool_id, latest)
    staging = target.with_name(latest + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    try:  # a staging that cannot be made ends the attempt as failed, never left `installing`
        staging.mkdir(parents=True, mode=0o700)
    except OSError as error:
        reason = "no_space" if error.errno == errno.ENOSPC else "installer_failed"
        return _failed(tools_dir, tool_id, state, reason, now)
    try:
        found = installer.install(latest, staging)
    except InstallError as error:
        shutil.rmtree(staging, ignore_errors=True)
        return _failed(tools_dir, tool_id, state, error.reason, now)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True)
        return _failed(tools_dir, tool_id, state, "no_space", now)
    except Exception:  # noqa: BLE001 - never left `installing` with a half-filled staging
        shutil.rmtree(staging, ignore_errors=True)
        return _failed(tools_dir, tool_id, state, "installer_failed", now)
    # Checked before anything runs it: a binary outside its directory is never started, nor
    # one reached through a link that leads out of it.
    if not inside(found, staging):  # an installer must stay in its directory
        shutil.rmtree(staging, ignore_errors=True)
        return _failed(tools_dir, tool_id, state, "installer_failed", now)
    try:
        answered = installer.version_of(found)
    except Exception:  # noqa: BLE001 - a binary that cannot answer did not answer
        answered = None
    if answered != latest:
        shutil.rmtree(staging, ignore_errors=True)
        state.skipped.append(latest)
        state.failed.append(latest)
        return _failed(tools_dir, tool_id, state, "version_failed", now)
    (staging / BINARY_FILE).write_text(str(found.relative_to(staging)) + "\n", encoding="utf-8")
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    state.previous_version, state.version = state.version, latest
    state.updated_at, state.state, state.reason = now, "current", None
    state.skipped = [v for v in state.skipped if newer(v, latest)]
    state.failed = [v for v in state.failed if newer(v, latest)]
    save(tools_dir, tool_id, state)
    return state


def prune(tools_dir: Path, tool_id: str, in_use: set[str] | None) -> list[str]:
    """Remove the installed versions that are neither in use nor kept for a rollback, and
    that no running session started from: `in_use` holds those sessions' binaries, None
    when one of them is not known (nothing is removed then). Skipped while an install or
    rollback holds the lock; the next round tries again. Returns the versions removed."""
    if in_use is None:
        return []
    try:
        with locked(tools_dir, tool_id, wait=False):
            state = load(tools_dir, tool_id)
            keep = {state.version, state.previous_version}
            folder = root(tools_dir, tool_id) / "versions"
            removed = []
            for path in sorted(folder.iterdir()) if folder.is_dir() else []:
                if path.name in keep or any(Path(b).is_relative_to(path) for b in in_use):
                    continue
                shutil.rmtree(path, ignore_errors=True)
                removed.append(path.name)
            return removed
    except Busy:
        return []


def _failed(tools_dir: Path, tool_id: str, state: ToolState, reason: str, now: str) -> ToolState:
    state.state, state.reason, state.checked_at = "failed", reason, now
    save(tools_dir, tool_id, state)
    return state
