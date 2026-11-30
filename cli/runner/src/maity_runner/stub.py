"""The `stub` harness's command (runner design §6.4); what it runs is `maity.runner.stub`, on
the agents' side."""

from __future__ import annotations

from .asuser import RUNNER, AsUser


def argv(exit_code: int, run_seconds: int, as_user: AsUser = RUNNER) -> list[str]:
    """The adapter's command: the stub module where the agents run, two numbers."""
    return [
        *as_user.runner_module("stub"),
        "--exit-code", str(exit_code), "--run-seconds", str(run_seconds),
    ]  # fmt: skip
