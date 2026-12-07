"""The api, help and uuid commands: `api` makes one raw hub call, `help` prints the hub's own
help, and `uuid` prints UUIDs without a hub; split out of cli.py."""

from __future__ import annotations

import argparse
import json
import uuid
from typing import Any

from maity import (
    hub,
    state,
    textsafe,
)
from maity.commands.common import (
    _read_bytes,
)
from maity.session import (
    EXIT_OK,
    LocalRefusal,
    Session,
    UsageError,
    _print_json,
    hub_for,
)


def cmd_api(args: argparse.Namespace) -> int:
    body: Any = None
    data: bytes | None = None
    if args.json is not None:
        data = _read_bytes(args.json, "--json")
        try:
            body = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UsageError(f"--json is not valid JSON: {getattr(exc, 'msg', exc)}") from exc
    query: list[tuple[str, str]] = []
    for pair in args.query:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise UsageError(f"--query expects key=value, got {pair!r}")
        query.append((key, value))
    session = Session(args.options)
    if args.on_request is not None and data is not None:
        # The owner's go names the body by the hash of its bytes (§2.3): sent as read, never
        # re-serialised, so the bytes `maity ask --action-body` stored are the bytes sent.
        result = session.client.call(
            args.method,
            args.path,
            query=query,
            raw=data,
            content_type="application/json",
            text=True,
        )
    else:
        result = session.client.call(args.method, args.path, query=query, body=body, text=True)
    if isinstance(result, hub.Text):
        # A route that answers Markdown or plain text (`…/rules`): printed as sent, with
        # terminal escapes and other control characters shown, never acted on.
        text = textsafe.clean(result.body)
        print(text, end="" if text.endswith("\n") else "\n")
    elif result is not None:
        _print_json(result)
    return EXIT_OK


def cmd_help(args: argparse.Namespace) -> int:
    if args.hub:
        hub.hub_base(args.hub)  # a --hub that is no hub URL is refused before the state is read
        stored: object = None
        try:
            stored = state.load_state(state.resolve_state_dir()).get("hub")
        except state.NotInClone:
            pass  # outside a clone: before a join, no stored hub to keep
        except state.StateError as exc:
            # A clone whose state cannot be read may name a hub: fails closed, nothing fetched.
            raise LocalRefusal(
                "--hub is checked against the hub this clone is joined to, and its state "
                f"cannot be read: {exc}. Nothing was fetched"
            ) from None
        base = hub.hub_base(hub_for(stored, args.hub))
    else:
        stored = state.load_state(state.resolve_state_dir()).get("hub")
        if not isinstance(stored, str):
            raise state.StateError("not joined in this clone; pass --hub <url>")
        base = hub.hub_base(stored)
    print(textsafe.clean(hub.get_text(f"{base}{hub.API}/help")), end="")
    return EXIT_OK


UUID_MAX = 1000


def _uuid_count(value: str) -> int:
    """N for `maity uuid -n`: a whole number from 1 to UUID_MAX."""
    try:
        count = int(value, 10)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number") from None
    if not 1 <= count <= UUID_MAX:
        raise argparse.ArgumentTypeError(f"must be 1 to {UUID_MAX}, not {count}")
    return count


def cmd_uuid(args: argparse.Namespace) -> int:
    """UUIDs v4 from the OS's randomness (`uuid.uuid4` reads os.urandom), lowercase, one per
    line: no hub, no state, no join, so it runs in any sandbox that lets `maity` run, where
    `uuidgen` often does not (cli/context/commands.md)."""
    print("\n".join(str(uuid.uuid4()) for _ in range(args.count)))
    return EXIT_OK
