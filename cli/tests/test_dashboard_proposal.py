"""The runner.toml the dashboard proposes (web/js/runners.js, tsk-9s7wtctmpc67) through the
runner's own reader: every case web/tools/starter-configs.js prints parses without a problem
and asks for nothing this version does not do, so the page never proposes a file the runner
refuses. Skipped without node; CI's web job also runs the same cases through `maity-runner
check` (web/tools/starter_configs.py).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from maity_runner import config

GENERATOR = Path(__file__).resolve().parents[2] / "web" / "tools" / "starter-configs.js"


@pytest.fixture(scope="module")
def cases() -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    out = subprocess.run(
        [node, str(GENERATOR)], capture_output=True, text=True, check=True, timeout=60
    )
    found: dict[str, Any] = json.loads(out.stdout)
    return found


def read(case: dict[str, Any], name: str) -> config.Config:
    return config.parse(tomllib.loads(case["config"]), Path(f"{name}.toml"))


def merged(base: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """`base` with `settings` merged in as the card asks: a table key by key, a value replaced."""
    out = dict(base)
    for key, value in settings.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merged(out[key], value)
        else:
            out[key] = value
    return out


def read_merged(cases: dict[str, Any], name: str) -> config.Config:
    """A card's settings (`merge`) merged into the complete proposal of the same way."""
    base = cases["complete-service" if cases[name]["way"] == "service" else "complete"]
    raw = merged(tomllib.loads(base["config"]), tomllib.loads(cases[name]["config"]))
    return config.parse(raw, Path(f"{name}.toml"))


def test_every_proposal_is_one_the_runner_reads(cases: dict[str, Any]) -> None:
    assert {"complete", "complete-service", "no-project-service", "card-approval"} <= set(cases)
    for name, case in cases.items():
        cfg = read_merged(cases, name) if case.get("merge") else read(case, name)
        assert config.unsupported(cfg) == [], name


def test_a_cards_settings_keep_what_the_runner_restricts(cases: dict[str, Any]) -> None:
    """Review A3212: a paired runner's card proposes settings to merge, never [hub] or
    [backend], and keeps local approval and the rest the runner reports."""
    cards = ["card-approval", "card-unreported"]
    for name in cards + [card + "-service" for card in cards]:
        settings = tomllib.loads(cases[name]["config"])
        assert "hub" not in settings and "backend" not in settings, name
        assert "command" not in cases[name], name
    cfg = read_merged(cases, "card-approval-service")
    assert cfg.limits.require_local_approval
    assert cfg.limits.max_agents == 2
    assert cfg.limits.projects == ("maintainer/maity",)
    assert cfg.limits.repositories == ("github.com/oliver-zehentleitner/*",)
    assert cfg.harnesses["claude-code"].modes == ("supervised",)
    assert cfg.harnesses["claude-code"].install and cfg.harnesses["claude-code"].update == "daily"
    codex = cfg.harnesses["codex"]
    assert codex.modes == ("supervised", "interactive") and codex.default_mode == "interactive"
    assert codex.efforts == ("low", "high")
    # The base file's own [backend] and state_dir stay: the card's settings name neither.
    assert cfg.state_dir.as_posix() == "/var/lib/maity-runner/state"
    assert cfg.local is not None
    assert cfg.local.workspaces.as_posix() == "/var/lib/maity-runner/workspaces"
    # A runner that reported nothing yet leaves approval and max_agents to its file.
    unreported = tomllib.loads(cases["card-unreported"]["config"])
    assert "require_local_approval" not in unreported["limits"]
    assert "max_agents" not in unreported["limits"]


def test_the_complete_proposal_holds_what_a_working_runner_needs(cases: dict[str, Any]) -> None:
    cfg = read(cases["complete-service"], "complete-service")
    assert cfg.git.configured
    assert (cfg.git.name, cfg.git.email) == ("Maity agents", "agents@example.org")
    assert set(cfg.harnesses) == {"claude-code", "codex", "antigravity"}
    for tool in ("claude-code", "codex"):
        assert cfg.harnesses[tool].install and cfg.harnesses[tool].update == "daily"
    assert not cfg.harnesses["antigravity"].install
    assert cfg.harnesses["antigravity"].update == "never"
    assert cfg.harnesses["codex"].models == ("gpt-5.1-codex",)
    # The same repository from two projects (an https and an ssh URL) is one grant; an scp-style
    # URL, which is no host/owner/name, is left out rather than refused.
    repos = {"github.com/oliver-zehentleitner/maity", "github.com/Example/sample-shop"}
    assert set(cfg.repositories) == repos and set(cfg.limits.repositories) == repos
    assert all(grant.pull_requests and not grant.allow for grant in cfg.repositories.values())
    assert cfg.limits.max_agents == 4
    # as_posix(): the proposal names a Linux service's paths, which a Windows Path prints with
    # backslashes.
    assert cfg.state_dir.as_posix() == "/var/lib/maity-runner/state"
    assert cfg.local is not None
    assert cfg.local.workspaces.as_posix() == "/var/lib/maity-runner/workspaces"


def test_the_terminal_proposal_installs_nothing(cases: dict[str, Any]) -> None:
    cfg = read(cases["complete"], "complete")
    assert all(not h.install and h.update == "never" for h in cfg.harnesses.values())
    assert "state_dir" not in tomllib.loads(cases["complete"]["config"])["hub"]
