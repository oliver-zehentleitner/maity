"""The values the runner writes into the coding tool's `config.toml` (adapters.codex_config) read
back as written: every network host, every path and the `[projects."<clone>"]` key."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from maity_runner import adapters, config, install, tomltext

# Each value goes into a host, the effort, and the last part of every path the file names. The
# second item is the quoted form the file has held so far, byte for byte; None where only the
# value read back is pinned (the quoting may change, the value does not).
ORDINARY = [
    pytest.param("plain.example", '"plain.example"', id="ascii"),
    pytest.param('a"b', '"a\\"b"', id="quote"),
    pytest.param("a\\b", '"a\\\\b"', id="backslash"),
    pytest.param("a\x01b\x1fc", '"a\\u0001b\\u001fc"', id="controls-as-u-escapes"),
    pytest.param("a\x7fb", '"a\\u007fb"', id="del"),
    # A character of the Basic Multilingual Plane beyond ASCII: written `é` so far.
    pytest.param("café.example", None, id="bmp-non-ascii"),
    # Tab, newline, carriage return, backspace and form feed: written `\t` and the like so far.
    pytest.param("a\tb\nc\rd\be\ff", None, id="controls-short-escapes"),
]


def codex_context(tmp_path: Path, value: str) -> adapters.Context:
    agent_dir = tmp_path / "st" / "agents" / "plc-0003"
    agent_dir.mkdir(parents=True, mode=0o700)
    return adapters.Context(
        placement={"id": "plc-0003", "mode": "interactive", "effort": value},
        harness=config.Harness("codex", ("interactive", "supervised"), "interactive"),
        binary="/usr/bin/codex",
        clone=Path("/w") / f"c{value}",
        agent_dir=agent_dir,
        grant=config.RepositoryGrant(network=(value,)),
        restart=config.Restart(),
        hosts=("maity.team",),
        workspaces=Path("/w"),
        private=(Path("/p") / f"x{value}",),
        scratch=Path("/w/.scratch/prj") / f"s{value}",
    )


def assert_reads_back(ctx: adapters.Context, value: str) -> None:
    found = tomllib.loads(adapters.codex_config(ctx))
    assert found["model_reasoning_effort"] == value
    assert found["projects"][str(ctx.clone)] == {"trust_level": "untrusted"}
    assert found["permissions"]["maity"]["network"]["domains"][value] == "allow"
    assert ctx.scratch is not None
    assert found["permissions"]["maity"]["filesystem"] == {
        "/w": "none",
        str(Path("/p") / f"x{value}"): "none",
        str(ctx.clone): "write",
        str(ctx.clone / ".git"): "write",
        str(ctx.clone / ".git" / "hooks"): "read",
        str(ctx.clone / ".git" / "config"): "read",
        str(ctx.scratch): "write",
        str(ctx.scratch / "codex-home"): "read",
    }


@pytest.mark.parametrize(("value", "quoted"), ORDINARY)
def test_ordinary_values_read_back_as_written(
    tmp_path: Path, value: str, quoted: str | None
) -> None:
    ctx = codex_context(tmp_path, value)
    assert_reads_back(ctx, value)
    if quoted is None:
        return
    inner = quoted[1:-1]
    lines = adapters.codex_config(ctx).splitlines()
    for line in (
        f"model_reasoning_effort = {quoted}",
        f'[projects."/w/c{inner}"]',
        f'"/p/x{inner}" = "none"',
        f'"/w/c{inner}" = "write"',
        f'"/w/c{inner}/.git" = "write"',
        f'"/w/c{inner}/.git/hooks" = "read"',
        f'"/w/c{inner}/.git/config" = "read"',
        f'"/w/.scratch/prj/s{inner}" = "write"',
        f'"/w/.scratch/prj/s{inner}/codex-home" = "read"',
        f'{quoted} = "allow"',
    ):
        assert line in lines


def test_a_host_and_a_path_outside_the_bmp_read_back(tmp_path: Path) -> None:
    """Written as itself, not as a surrogate pair, which TOML does not allow: one such host
    or path made the whole file unreadable."""
    value = "emoji😀.example"
    ctx = codex_context(tmp_path, value)
    assert_reads_back(ctx, value)
    assert '"emoji😀.example" = "allow"' in adapters.codex_config(ctx).splitlines()


def test_one_toml_str_for_the_installer_and_the_adapters() -> None:
    assert install.toml_str is tomltext.toml_str
    for value in ("plain", 'a"b\\c', "café", "a\t\n\x01\x7fb", "emoji😀"):
        assert tomllib.loads(f"k = {tomltext.toml_str(value)}\n")["k"] == value
