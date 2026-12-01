"""`maity-runner`: the runner's own command (docs/runners.md).

`maity-runner pair|check|serve|status|tools|unit|install|uninstall|logs|approve|stop-all|gc|
workspace`, as `maity runner …` was before the runner was its own package. Errors are said and
exit as `maity`'s: 1 for an error, 2 for a usage error or a refusal, 130 when interrupted.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from maity import cli as maity_cli
from maity import clonecheck, gitfacts, hub, onboarding, proc, sign, state

from . import __version__, commands, config

PROG = "maity-runner"


def _err(message: str) -> None:
    """One message on stderr, cleaned as `maity`'s are."""
    print(f"{PROG}: {onboarding.clean(message)}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    fmt = argparse.RawDescriptionHelpFormatter
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="The Maity runner: pair this machine with a hub, check its configuration, "
        "and start or stop agents on placements (Python 3.11+, Linux or macOS). Reads its own "
        f"configuration ({config.DEFAULT_PATH}, or --config), never MAITY_STATE_DIR. The agents "
        "it starts use the maity CLI, installed beside it at the same version.",
        formatter_class=fmt,
    )
    parser.add_argument(
        "--version",
        action=maity_cli.VersionAction,
        nargs=0,
        default=argparse.SUPPRESS,
        help="show the release version and code build",
    )
    rsub = parser.add_subparsers(dest="runner_command", metavar="<command>", required=True)
    commands.add_parser(rsub, fmt)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    maity_cli._utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        _err(
            "the runner does not run on Windows: it needs tmux and POSIX OS users. "
            "Run it inside WSL; the maity CLI works here"
        )
        return maity_cli.EXIT_REFUSED
    if clonecheck.placed():  # set, even empty: a placed session
        _err("maity-runner is the operator's: it does not run for a placed agent")
        return maity_cli.EXIT_REFUSED
    try:
        code: int = args.handler(args)
        return code
    except (
        state.StateError,
        gitfacts.FactsError,
        hub.HubError,
        sign.CredentialFormatError,
        proc.ToolError,
        OSError,
    ) as exc:
        until = hub.maintenance_until(exc) if isinstance(exc, hub.HubError) else None
        if until is not None:
            _err(f"Maintenance until {until} UTC, try again then")
            return maity_cli.EXIT_MAINTENANCE
        _err(maity_cli._explain(exc))
        return maity_cli.EXIT_ERROR
    except config.ConfigError as exc:
        for problem in exc.problems:
            _err(problem)
        return maity_cli.EXIT_ERROR
    except commands.Refused as exc:
        _err(str(exc))
        return maity_cli.EXIT_USAGE
    except KeyboardInterrupt:
        return maity_cli.EXIT_INTERRUPTED


__all__ = ["__version__", "build_parser", "main"]
