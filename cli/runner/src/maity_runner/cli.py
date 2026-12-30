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
from maity import clonecheck, exitmap, textsafe

from . import __version__, commands, config

PROG = "maity-runner"


def _err(message: str) -> None:
    """One message on stderr, cleaned as `maity`'s are."""
    print(f"{PROG}: {textsafe.clean(message)}", file=sys.stderr)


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
    exitmap.utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        _err(f"{exitmap.RUNNER_ON_WINDOWS}; the maity CLI works here")
        return maity_cli.EXIT_REFUSED
    if clonecheck.placed():  # set, even empty: a placed session
        _err("maity-runner is the operator's: it does not run for a placed agent")
        return maity_cli.EXIT_REFUSED
    try:
        code: int = args.handler(args)
        return code
    except exitmap.ERRORS as exc:
        line, code = exitmap.failure(exc)
        _err(line)
        return code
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
