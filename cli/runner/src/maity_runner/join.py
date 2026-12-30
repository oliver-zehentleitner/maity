"""`maity join` run in a placement's clone (§15.9), with the refusal codes and log lines of a
join step; the clone's credential is written by that child, never by the runner."""

from __future__ import annotations

import os
import re
import secrets
import subprocess
from pathlib import Path
from typing import Any

from maity import __version__, hub, state

from . import workspace
from .asuser import RUNNER, AsUser

JOIN_TIMEOUT = 120.0
# `join_failed` carries the hub's own error code (§15.7): any code in this form, never text.
DETAIL_CODE = hub.ERROR_CODE  # fullmatch only
# The child's last stderr line under MAITY_ERROR_LINE=<nonce> (cli.main), and nothing else.
_ERROR_LINE = re.compile(
    r"maity-error ([0-9a-f]{32}): (?:-|([a-z][a-z0-9_]{0,63})(?: ([a-z][a-z0-9_]{0,63}))?)"
)


def join_detail(code: str | None, reason: Any = None) -> str | None:
    """The `join_failed` detail for a hub refusal: its error code, or for `forbidden` the
    `details.reason` that says which rule refused (`member_join_limit`, `member_agents_max`,
    §3.1). None when neither has the form of a code, or `code` is no string at all."""
    if code == "forbidden" and isinstance(reason, str) and DETAIL_CODE.fullmatch(reason):
        return reason
    return code if isinstance(code, str) and DETAIL_CODE.fullmatch(code) else None


def _code_or_dash(value: Any) -> str:
    """`value` when it has the form of a code, else `-`: only values of code form reach the
    log, so no line break, control character, message text or token-shaped value does. The
    form says nothing about where a value came from: an unknown code shows as itself."""
    return value if isinstance(value, str) and DETAIL_CODE.fullmatch(value) else "-"


def refusal_line(step: str, code: Any, reason: Any = None, why: Any = None) -> str:
    """The warning the runner logs for a refused join step (`pickup` or `exchange`, §15.9):
    the hub's code, `details.reason` and `details.why`, each in code form or `-`. A pickup's
    `pickup_not_allowed` names its cause only in `why` (`credential_issued`, `handle_taken`,
    …), which the reported detail does not carry (tsk-fveaj86ec6e2)."""
    return (
        f"warning: join {step} refused: {_code_or_dash(code)}"
        f" (reason {_code_or_dash(reason)}, why {_code_or_dash(why)})"
    )


class Retry(Exception):
    """A step that may succeed on the next tick (a pickup whose answer was lost)."""


class HubRefused(workspace.Refused):
    """A pickup or join the hub refused with an error code (`detail`): `join_failed` as any
    refusal, and the watch's `pickup_refused` finding on that report (§15.7, §15.14). Not for
    `network`, a bare 404, a refusal without a code or a missing credential: no hub answer
    named a code there."""


def run_join(
    place: workspace.Workspace,
    url: str,
    code: str,
    cwd: Path,
    as_user: AsUser = RUNNER,
    agent_path: str | None = None,
) -> tuple[bool, str | None]:
    """`maity join --join-file -` in the clone: (joined, the `join_failed` detail when not:
    the hub's code, `network`, or None). The detail comes only from the child's last stderr
    line, `maity-error <nonce>: …` with this call's own nonce (`MAITY_ERROR_LINE`), built from
    the error's code fields: no message or traceback text knows the nonce, so none can pass for
    a code.

    `MAITY_STATE_DIR` points at the clone's own state directory, so the agent-side CLI
    finds it without running git in a clone the agent can write (§5.3). Python runs isolated
    (`-I`) from a directory outside the clone, so no module in the repository is imported
    by the process that reads the code. In the agent_user layout it runs as the agents'
    user, who then owns the credential; on an ssh host it is the host's own `maity`, found
    on the target's `agent_path`. Its output is never logged: an error names the join URL,
    and with it the token."""
    nonce = secrets.token_hex(16)  # only this call's own machine line carries it
    if not as_user.direct:  # sudo and ssh start empty: pass only what the join needs
        env = {state.STATE_DIR_ENV: str(place.credential.parent), hub.ERROR_LINE_ENV: nonce}
        if not as_user.here and agent_path:
            env["PATH"] = agent_path
        cwd = Path("/")
    else:
        env = {k: v for k, v in os.environ.items() if k != state.STATE_DIR_ENV}
        env[state.STATE_DIR_ENV] = str(place.credential.parent)
        env[hub.ERROR_LINE_ENV] = nonce
    command = [
        *as_user.maity, "join", "--join-file", "-", "--no-resume", "--no-pointer",
        "--client", f"maity-runner/{__version__}",
    ]  # fmt: skip
    try:
        done = subprocess.run(  # noqa: S603 - this interpreter, fixed arguments
            as_user.argv(command, env) if not as_user.direct else command,
            cwd=cwd, env=None if not as_user.direct else env, input=f"{url}\n{code}\n",
            capture_output=True, text=True, timeout=JOIN_TIMEOUT, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return False, "network"
    if done.returncode == 0:
        return True, None
    lines = done.stderr.splitlines()
    found = _ERROR_LINE.fullmatch(lines[-1]) if lines else None
    if found is None or not secrets.compare_digest(found.group(1), nonce) or not found.group(2):
        return False, None
    if found.group(2) == "network" and found.group(3) is None:
        return False, "network"
    return False, join_detail(found.group(2), found.group(3))


# The agent-side state the runner reads after a join (its member id): far below this.
STATE_MAX = 64 * 1024
