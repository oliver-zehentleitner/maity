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
    cards = ["card-approval", "card-empty-models", "card-unreported"]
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
    # Reported true/never stays never over the base's update = "daily" (review A3213).
    assert codex.install and codex.update == "never"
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
    # A report without require_local_approval leaves it to the file too (review A3213): merged
    # into a file that requires local approval, it stays required.
    no_key = tomllib.loads(cases["card-no-approval-key-service"]["config"])
    assert "require_local_approval" not in no_key["limits"]
    base = tomllib.loads(cases["complete-service"]["config"])
    base["limits"]["require_local_approval"] = True
    cfg = config.parse(merged(base, no_key), Path("card-no-approval-key-service.toml"))
    assert cfg.limits.require_local_approval


def restrictive(cases: dict[str, Any], way: str, models: list[str]) -> dict[str, Any]:
    """The complete proposal of `way` as a file that allows less: no project, no repository,
    no pull request, every tool supervised only, and Claude Code with only `models`, the
    first its default_model."""
    base = tomllib.loads(cases["complete-service" if way == "service" else "complete"]["config"])
    base["limits"]["projects"] = []
    base["limits"]["repositories"] = []
    for grant in base["repositories"].values():
        grant["pull_requests"] = False
    for harness in base["harness"].values():
        harness["modes"] = ["supervised"]
    base["harness"]["claude-code"]["models"] = models
    base["harness"]["claude-code"]["default_model"] = models[0]
    return base


# Each card and the Claude Code models of the file it is merged into: one that reports its
# models names them; one that reports none, or nothing yet, may name any (review A3213).
CARD_MODELS = {
    "card-approval": ["opus"],
    "card-no-approval-key": ["opus"],
    "card-empty-models": ["haiku"],
    "card-unreported": ["haiku"],
}


def test_a_card_never_widens_what_the_runner_allows(cases: dict[str, Any]) -> None:
    """Review A3212: merged into a file that keeps pull requests off, or (before the runner
    reports its lists) allows no project or repository, a card's settings turn nothing on.
    Review A3213: nor do they widen Claude Code's models or break its default_model."""
    for name, models in CARD_MODELS.items():
        for way in ("", "-service"):
            case = cases[name + way]
            settings = tomllib.loads(case["config"])
            raw = merged(restrictive(cases, case["way"], models), settings)
            cfg = config.parse(raw, Path(f"{name}{way}.toml"))
            assert cfg.repositories, name + way
            assert not any(g.pull_requests for g in cfg.repositories.values()), name + way
            claude = cfg.harnesses["claude-code"]
            assert claude.models == tuple(models) and claude.default_model == models[0], name + way
            assert "default_model" not in settings["harness"]["claude-code"], name + way
            if name in ("card-empty-models", "card-unreported"):
                assert "models" not in settings["harness"]["claude-code"], name + way
            if name == "card-unreported":
                assert cfg.limits.projects == () and cfg.limits.repositories == (), name + way
                assert all(h.modes == ("supervised",) for h in cfg.harnesses.values()), name + way
                assert "models" not in settings["harness"]["codex"], name + way
    # A runner that reported its lists keeps them as reported.
    card = tomllib.loads(cases["card-approval-service"]["config"])
    reported = merged(restrictive(cases, "service", ["opus"]), card)
    cfg = config.parse(reported, Path("card-approval-service.toml"))
    assert cfg.limits.projects == ("maintainer/maity",)
    assert cfg.limits.repositories == ("github.com/oliver-zehentleitner/*",)
    assert card["harness"]["claude-code"]["models"] == ["opus"]
    assert cfg.harnesses["codex"].models == ("gpt-5.1-codex",)


def test_the_complete_proposal_holds_what_a_working_runner_needs(cases: dict[str, Any]) -> None:
    cfg = read(cases["complete-service"], "complete-service")
    assert cfg.git.configured
    assert (cfg.git.name, cfg.git.email) == ("Maity agents", "agents@example.org")
    assert set(cfg.harnesses) == {"claude-code", "codex", "antigravity"}
    # Review A3231: the runner has an installer for agy too (installers.py), so the service
    # proposal installs it and keeps it current like the others.
    for tool in ("claude-code", "codex", "antigravity"):
        assert cfg.harnesses[tool].install and cfg.harnesses[tool].update == "daily"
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


def test_a_card_keeps_a_reported_agy_install(cases: dict[str, Any]) -> None:
    """Review A3231: a runner that reports agy installed and kept current keeps both on its
    card, and a tool it reports no install for gets no install key; merged into a file that
    installs nothing, only agy is installed."""
    for name in ("card-agy", "card-agy-service"):
        settings = tomllib.loads(cases[name]["config"])
        agy = settings["harness"]["antigravity"]
        assert agy["install"] is True and agy["update"] == "daily", name
        assert "install" not in settings["harness"]["claude-code"], name
        assert "update" not in settings["harness"]["claude-code"], name
        base = tomllib.loads(cases["complete"]["config"])
        cfg = config.parse(merged(base, settings), Path(f"{name}.toml"))
        assert config.unsupported(cfg) == [], name
        assert cfg.harnesses["antigravity"].install, name
        assert cfg.harnesses["antigravity"].update == "daily", name
        assert not cfg.harnesses["claude-code"].install, name
        assert cfg.harnesses["claude-code"].update == "never", name


POLICIES = {
    "false-daily": (False, "daily"),
    "true-never": (True, "never"),
    "false-never": (False, "never"),
    "true-daily": (True, "daily"),
}
FULL_AGY_NOTE = "# installs agy: an unsigned download, needs a CPU with PCLMULQDQ, updates itself"
UPDATE_AGY_NOTE = (
    "# updates an agy the runner installed earlier, never installs a missing one: each update"
    " is an unsigned download, needs a CPU with PCLMULQDQ, and agy updates itself"
)


def test_a_card_writes_install_and_update_as_reported(cases: dict[str, Any]) -> None:
    """Review A3231 closure: a card writes each reported tool's install and update exactly as
    reported, false and "never" too, so merged over a file with the opposite values the
    result is the runner's; a tool it does not report gets neither key. agy's comment says
    what the pair does: the full caveat when it installs, an update-only one, or none."""
    for policy, (install, update) in POLICIES.items():
        for way in ("", "-service"):
            name = f"card-policy-{policy}{way}"
            settings = tomllib.loads(cases[name]["config"])
            for tool in ("codex", "antigravity"):
                assert settings["harness"][tool]["install"] is install, name
                assert settings["harness"][tool]["update"] == update, name
            assert "install" not in settings["harness"]["claude-code"], name
            assert "update" not in settings["harness"]["claude-code"], name
            # Over a destination with the other value of each key.
            base = tomllib.loads(cases["complete-service"]["config"])
            for tool in ("claude-code", "codex", "antigravity"):
                base["harness"][tool]["install"] = not install
                base["harness"][tool]["update"] = "never" if update == "daily" else "daily"
            cfg = config.parse(merged(base, settings), Path(f"{name}.toml"))
            assert config.unsupported(cfg) == [], name
            for tool in ("codex", "antigravity"):
                assert cfg.harnesses[tool].install is install, (name, tool)
                assert cfg.harnesses[tool].update == update, (name, tool)
            # Claude Code, unreported, keeps the destination's.
            assert cfg.harnesses["claude-code"].install is (not install), name
            text = cases[name]["config"]
            assert (FULL_AGY_NOTE in text) is install, name
            assert (UPDATE_AGY_NOTE in text) is (not install and update == "daily"), name
            if not install and update == "never":
                assert "unsigned" not in text and "PCLMULQDQ" not in text, name


def test_the_terminal_proposal_installs_nothing(cases: dict[str, Any]) -> None:
    cfg = read(cases["complete"], "complete")
    assert all(not h.install and h.update == "never" for h in cfg.harnesses.values())
    assert "state_dir" not in tomllib.loads(cases["complete"]["config"])["hub"]
