"""A serving process of the hub is not dumpable and keeps no secret in its environment
(`process_guard`, hub/context/images.md "The hub's process is not dumpable"); the decoder
child sets `no_new_privs` (`avatar_decode`, tested in test_avatars.py)."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from typing import Any

import pytest

from maity_hub import avatar_decode, process_guard, settings_overview

linux = pytest.mark.skipif(sys.platform != "linux", reason="prctl and /proc are Linux's")


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_off_linux_nothing_is_loaded_or_called(
    platform: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("prctl reached off Linux")

    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(ctypes, "CDLL", refused)
    monkeypatch.setattr(process_guard, "_prctl", refused)
    assert process_guard.undumpable() is False
    assert process_guard.dumpable() is None
    assert avatar_decode._no_new_privs() is None  # reaches neither stand-in, reports nothing


def test_a_refused_prctl_is_logged_and_the_hub_serves_anyway(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A seccomp profile may forbid `prctl`: the hub served without the flag before, and a
    hardening that stops it would take the hub down for what is a narrowing."""

    def refused(option: int, value: int) -> int:
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(process_guard, "_prctl", refused)
    with caplog.at_level(logging.WARNING, logger="maity_hub.process_guard"):
        assert process_guard.undumpable() is False
    assert "could not be marked not dumpable" in caplog.text


def test_the_secret_settings_leave_the_environment_and_nothing_else_does() -> None:
    names = process_guard.secret_names()
    # The overview's list of secrets is the one list (settings_overview.ENTRIES).
    assert names == tuple(e.name for e in settings_overview.ENTRIES if e.secret)
    for name in ("MAITY_DATABASE_URL", "MAITY_SECRET_KEY", "MAITY_SMTP_PASSWORD"):
        assert name in names
    assert "MAITY_FORGE_GITHUB_APP_PRIVATE_KEY" in names
    env = {name: "x" for name in names} | {"MAITY_BIND": "127.0.0.1:1", "AWS_REGION": "eu"}
    del env["MAITY_SMTP_USERNAME"]
    dropped = process_guard.drop_secrets(env)
    assert set(dropped) == set(names) - {"MAITY_SMTP_USERNAME"}
    assert env == {"MAITY_BIND": "127.0.0.1:1", "AWS_REGION": "eu"}


# The hub's stand-in: a fresh process (so the flag of this test process does not count), its
# secret in its environment, guarded as `maity-hub serve` is or not, that starts a child as
# `avatars.decode` does (`python -I`, an empty environment) and prints what the child saw.
HUB = r"""
import subprocess, sys
from maity_hub import process_guard
if sys.argv[1] == "guarded":
    assert "MAITY_SECRET_KEY" in process_guard.drop_secrets()
# Read before the flag: once not dumpable, the entries are root's, for the process itself too.
with open("/proc/self/environ", "rb") as own:  # the kernel's copy keeps the starting value
    print("own", "secret" if sys.argv[3].encode() in own.read() else "none")
if sys.argv[1] == "guarded":
    process_guard.undumpable()
print("dumpable", process_guard.dumpable())
child = subprocess.run(
    [sys.executable, "-I", "-c", sys.argv[2], sys.argv[3]], env={}, capture_output=True,
    check=True,
)
sys.stdout.write(child.stdout.decode())
"""

CHILD = r"""
import os, sys
hub = os.getppid()
for name in ("environ", "maps", "mem", "fd"):
    path = f"/proc/{hub}/{name}"
    try:
        if name == "fd":
            os.listdir(path)
            print(name, "read")
        else:
            with open(path, "rb") as f:  # opening is what the kernel checks for mem
                seen = f.read() if name == "environ" else b""
            print(name, "secret" if sys.argv[1].encode() in seen else "read")
    except PermissionError:
        print(name, "denied")
"""


def _seen(mode: str) -> dict[str, str]:
    marker = "secret-marker-0f3a9c"
    done = subprocess.run(
        [sys.executable, "-c", HUB, mode, CHILD, marker],
        env={**os.environ, "MAITY_SECRET_KEY": marker},
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr.decode()
    return dict(line.split(" ", 1) for line in done.stdout.decode().splitlines())


@linux
def test_a_child_of_the_hub_cannot_read_its_proc_entries() -> None:
    seen = _seen("guarded")
    assert seen == {
        "own": "secret",  # os.environ.pop leaves the kernel's copy: the flag is what closes it
        "dumpable": "False",
        "environ": "denied",
        "maps": "denied",
        "mem": "denied",
        "fd": "denied",
    }


@linux
def test_without_the_flag_the_child_reads_the_hubs_secret() -> None:
    """The counter-check: the same child reads the starting environment of a hub that is
    dumpable, the secret included (`mem` is left out: Yama may refuse it to a child)."""
    seen = _seen("plain")
    assert seen["own"] == "secret" and seen["dumpable"] == "True"
    assert seen["environ"] == "secret" and seen["maps"] == "read"
