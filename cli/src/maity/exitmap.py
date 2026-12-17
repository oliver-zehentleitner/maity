"""What an entry point says and exits for an error, shared by `maity` (`cli._main`) and the
runner's own command (`maity_runner.cli.main`), so the two cannot drift apart
(tsk-j7f8dfd7ehfw). Each main keeps what is its alone: its message prefix, the errors only its
commands raise, and maity's isolation exit and machine error line."""

from __future__ import annotations

import io
import sys
from typing import Any

from maity import gitfacts, hub, onboarding, proc, sign, state
from maity.commands.common import _by_since, _reason_last
from maity.session import EXIT_ERROR, EXIT_MAINTENANCE

# The errors both mains say in one line and exit for (failure); maity also maps its commands'
# CommandError, which the runner's never raise.
ERRORS: tuple[type[Exception], ...] = (
    state.StateError,
    gitfacts.FactsError,
    hub.HubError,
    sign.CredentialFormatError,
    proc.ToolError,
    OSError,
)

# The start of both mains' refusal on Windows; each ends it with what does work there.
RUNNER_ON_WINDOWS = (
    "the runner does not run on Windows: it needs tmux and POSIX OS users. Run it inside WSL"
)

STILL_WORKS = "checkpoint, report, unclaim, ask, answer, say, the chat, resume and wait"


def utf8_streams() -> None:
    """On Windows a pipe takes the machine's code page, cp1252 and the like: a harness reading
    maity through a pipe would get an error at the first `…`, and a body on stdin would arrive
    wrong. The hub and the files maity writes speak UTF-8, and so does this. Output never stops
    at a character; input in another encoding is refused (`_stdin_text`), never altered."""
    if sys.platform != "win32":
        return
    for stream, errors in (
        (sys.stdin, "strict"),
        (sys.stdout, "backslashreplace"),
        (sys.stderr, "backslashreplace"),
    ):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors=errors)


def isolated(exc: Exception) -> dict[str, Any] | None:
    """`details.isolated` of a refusal because a human isolated this agent (§6.2); None for
    any other error. `{}` when the hub named the reason without the details."""
    if not isinstance(exc, hub.HubError) or exc.code != "forbidden":
        return None
    if exc.details.get("reason") != "isolated":
        return None
    found = exc.details.get("isolated")
    return found if isinstance(found, dict) else {}


def explain(exc: Exception) -> str:
    """The error line; a refusal because a human paused or isolated this agent says what
    that means."""
    stop = isolated(exc)
    if stop is not None:
        return (
            f"refused: you are isolated in this project {_by_since(stop)}. "
            f"{onboarding.ISOLATED_STOP}{_reason_last(stop)}"
        )
    if isinstance(exc, hub.HubError) and exc.code == "paused":
        paused = exc.details.get("paused")
        paused = paused if isinstance(paused, dict) else {}
        return (
            f"refused: you are paused {_by_since(paused)}. You take no new work until the "
            f"pause is lifted; {STILL_WORKS} still work. Park what you hold, then "
            f"`maity wait`.{_reason_last(paused)}"
        )
    return str(exc)


def failure(exc: Exception) -> tuple[str, int]:
    """The line to say and the exit for an error of ERRORS: a maintenance window's end and 7
    (§13, §16.12), else `explain` and 1."""
    until = hub.maintenance_until(exc) if isinstance(exc, hub.HubError) else None
    if until is not None:
        return f"Maintenance until {until} UTC, try again then", EXIT_MAINTENANCE
    return explain(exc), EXIT_ERROR
