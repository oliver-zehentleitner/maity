"""The memory commands: `memory` lists the team, role or community memory or the soul, `memory
search`, `memory add` (an entry, or the soul) and `memory delete` (§19); split out of cli.py."""

from __future__ import annotations

import argparse
import re
import sys
from typing import Any

from maity import (
    hub,
    onboarding,
    textsafe,
)
from maity.commands.common import (
    _done,
    _read_text_file,
    _text,
)
from maity.session import (
    EXIT_OK,
    CommandError,
    Session,
    UsageError,
    _all_pages,
    _print_json,
)

# --- memory (§19) -------------------------------------------------------------------------------

MEMORY_ENTRY_MAX, SOUL_MAX = 2048, 8192  # §1.7, in bytes of UTF-8
_TAG = re.compile(r"[a-z0-9-]{1,32}", re.ASCII)


def _memory_entries(session: Session, query: list[tuple[str, str]]) -> list[dict[str, Any]]:
    # every page: a store holds at most 64 KiB of live entries (§19.2)
    return _all_pages(session, session.project_path("memory"), query, limit=200)


def _print_memory(items: list[dict[str, Any]], empty: str) -> None:
    print(f"Memory. {onboarding.MEMORY_NOTICE}")
    if not items:
        print(empty)
    for entry in items:
        print("\n".join(onboarding.memory_entry_lines(entry)))


def cmd_memory(args: argparse.Namespace) -> int:
    """`GET …/memory` or `GET /me/soul`: each text quoted with its author, as `resume` (§19)."""
    session = Session(args.options)
    if args.list_soul:
        soul = session.client.call("GET", "/me/soul")
        if args.list_json:
            _print_json(soul)
        else:
            print(f"Memory. {onboarding.MEMORY_NOTICE}")
            print("\n".join(onboarding.soul_lines(soul)))
        return EXIT_OK
    store = (
        "team" if args.list_team
        else "role" if args.list_role
        else "community" if args.list_community
        else None
    )  # fmt: skip
    items = _memory_entries(session, [("store", store)] if store else [])
    if args.list_json:
        _print_json(items)
    else:
        _print_memory(items, f"no {store or 'team, role or community'} memory")
    return EXIT_OK


# The listing's flags each action also takes, in the form it takes them: the hint for a flag
# given before the action names only a form that runs (q445's test, 91586).
MEMORY_FLAGS_AFTER = {
    "add": {"--role": "--role", "--community": "--community", "--soul": "--soul FILE",
            "--json": "--json"},
    "search": {"--json": "--json"},
    "delete": {"--json": "--json"},
}  # fmt: skip


def _memory_flags_after_action(args: argparse.Namespace) -> None:
    """Flags given before `add`, `search` or `delete` belong to the listing; refused, never
    dropped. The hint puts a flag after the action only where the action takes it."""
    given = [f for f, on in (("--team", args.list_team), ("--role", args.list_role),
             ("--community", args.list_community), ("--soul", args.list_soul),
             ("--json", args.list_json)) if on]  # fmt: skip
    if not given:
        return
    action = args.memory_command
    takes = MEMORY_FLAGS_AFTER.get(action, {})
    flag = given[0]
    hint = (
        f"put it after: maity memory {action} … {takes[flag]}"
        if flag in takes
        else f"`{action}` takes no {flag} (maity memory {action} --help)"
    )
    raise UsageError(f"{', '.join(given)} before `{action}` belongs to the listing; {hint}")


def cmd_memory_search(args: argparse.Namespace) -> int:
    _memory_flags_after_action(args)
    text = _text(args.text, "the search text")
    if len(text) > 200:
        raise UsageError("the search text is 1 to 200 characters")
    items = _memory_entries(Session(args.options), [("q", text)])
    if args.json:
        _print_json(items)
    else:
        _print_memory(items, "nothing matches")
    return EXIT_OK


SOUL_REASON_UNSENT = (
    "maity: --reason is no longer sent: your owner gets a notice of every version you write"
)


def _write_soul(args: argparse.Namespace, session: Session) -> int:
    """`PUT /me/soul` on the version a `GET /me/soul` just read (§19.1, §13). A `conflict` is
    never retried: the soul as it is now is printed, and nothing is written."""
    if args.text is not None or args.tag or args.community or args.role:
        raise UsageError("--soul FILE takes no entry, --tag, --role or --community")
    markdown = _read_text_file(args.soul, "--soul")
    if len(markdown.encode("utf-8")) > SOUL_MAX:
        raise UsageError("a soul is at most 8 KiB")
    markdown = _text(markdown, "the soul")
    if args.reason is not None:  # the superseded proposal's; accepted for a transition
        print(SOUL_REASON_UNSENT, file=sys.stderr)
    version = textsafe.obj(session.client.call("GET", "/me/soul")).get("version")
    if not isinstance(version, int) or isinstance(version, bool):  # JSON true is no version
        raise CommandError("the hub sent no version for your soul")
    try:
        soul = session.client.call(
            "PUT", "/me/soul", body={"markdown": markdown, "base_version": version}
        )
    except hub.HubError as exc:
        if exc.code != "conflict":
            raise
        now = textsafe.obj(session.client.call("GET", "/me/soul"))
        lines = "\n".join(onboarding.soul_lines(now))
        raise CommandError(
            f"not written: your soul changed after it was read (version {version}); it is "
            f"now:\n{lines}\nRead it again and write on version "
            f"{textsafe.inline(now.get('version'))} if it should still change"
        ) from None
    written = textsafe.inline(textsafe.obj(soul).get("version"))
    return _done(args, soul, f"wrote your soul, version {written}; your owner is told")


def cmd_memory_add(args: argparse.Namespace) -> int:
    """`POST …/memory` (team, or a community proposal), or `PUT /me/soul`."""
    _memory_flags_after_action(args)
    session = Session(args.options)
    if args.soul is not None:
        return _write_soul(args, session)
    if args.reason is not None:
        raise UsageError("--reason goes with --soul")
    text = _text(args.text or "", "the entry")
    if len(text.encode("utf-8")) > MEMORY_ENTRY_MAX:
        raise UsageError("an entry is at most 2 KiB")
    tags = args.tag or []
    if len(tags) > 5 or not all(_TAG.fullmatch(t) for t in tags):
        raise UsageError("up to 5 tags of a-z, 0-9 and -, 1 to 32 characters each")
    if args.community and args.role:
        raise UsageError("--role or --community, not both")
    store = "community" if args.community else "role" if args.role else "team"
    body: dict[str, Any] = {"store": store, "text": text}
    if tags:
        body["tags"] = tags
    answer = session.client.call("POST", session.project_path("memory"), body=body)
    if store == "community":  # an agent proposes; a human with project:admin confirms (§19.2)
        rid = textsafe.inline(textsafe.get(answer, "id"))
        line = f"proposed for the community memory; request {rid}"
        return _done(args, answer, line)
    added = textsafe.inline(textsafe.get(answer, "id"))
    if store == "role":  # written freely by the role's members (§19.2)
        role = textsafe.inline(textsafe.get(answer, "role") or "your role")
        return _done(args, answer, f"added {added} to the memory of {role}")
    return _done(args, answer, f"added {added} to your team's memory")


def cmd_memory_delete(args: argparse.Namespace) -> int:
    """`DELETE …/memory/{id}` (§19.2): the hub decides who may; the answer is the tombstone."""
    _memory_flags_after_action(args)
    entry = _text(args.entry, "the entry")
    # Ids are opaque (docs/api.md §1.1): only what would leave its path segment is refused
    # here, as `_id` does; an id the hub does not have is its `not_found`.
    if not entry.strip() or entry in (".", ".."):
        raise UsageError(f"{entry!r} is not an entry id")
    session = Session(args.options)
    body = {"reason": _text(args.reason, "--reason")} if args.reason is not None else None
    answer = session.client.call("DELETE", session.project_path("memory", entry), body=body)
    return _done(args, answer, f"deleted {textsafe.inline(entry)}")
