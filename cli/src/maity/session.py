"""The client's core, split out of cli.py: exit codes, the errors a command raises, the output
helpers, a joined clone's `Session` with its `Options`, and the member, conversation and paging
reads that `Session` itself needs. Imports nothing of the client's other modules."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import shlex
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from maity import clonecheck, hub, onboarding, sign, state, textsafe
from maity.names import FULL_NAME

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_TIMEOUT = 3
EXIT_REFUSED = 4
EXIT_ISOLATED = 5
EXIT_SUPERSEDED = 6
EXIT_MAINTENANCE = 7  # §13, §16.12: the hub is in a maintenance window; never from `wait`
EXIT_PENDING = 8  # a `202`, nothing set yet: `claim` filed an outsider's claim request (§6.5),
# `duty add` or `edit` waits for the other owner's consent (§21.1, the lead's ruling 2026-12-31)
EXIT_INTERRUPTED = 130

Handler = Callable[[argparse.Namespace], int]


class UsageError(Exception):
    """Arguments argparse accepts but the command cannot use."""


class CommandError(Exception):
    """The hub answered, but not with what the command can act on."""


class LocalRefusal(Exception):
    """The command refused on its own, before sending anything: exit 4."""


def _err(message: str) -> None:
    """One message on stderr. It often carries text the hub, GitHub or the repository wrote
    (ids, statuses, a refusal): cleaned (`textsafe.clean`), so no escape reaches the
    terminal; line breaks the message itself has are kept."""
    print(f"maity: {textsafe.clean(message)}", file=sys.stderr)


def _print_json(data: Any) -> None:
    """JSON of what others wrote: readable in any language, with what `clean` shows as an
    escape escaped here too, so it is safe for a terminal as well as for a parser."""
    text = json.dumps(data, indent=2, ensure_ascii=False)
    print("".join(json.dumps(c)[1:-1] if textsafe.dangerous(c) else c for c in text))


@dataclasses.dataclass
class ProjectClient(hub.Client):
    """A client that follows its project to a new full name (§6.25). A `not_found` on a path
    under the project asks `moved` once where the project is now; when it answers, the call
    is repeated there, and every later path under the old name goes to the new one, the
    wait loop's path built before the move included. A call with a timeout keeps to it: the
    lookup and the repeat share what is left of it."""

    moved: Callable[[str, float | None], str | None] | None = dataclasses.field(
        default=None, repr=False
    )
    renamed: dict[str, str] = dataclasses.field(default_factory=dict, repr=False)

    def call(
        self,
        method: str,
        path: str,
        query: Sequence[tuple[str, str]] = (),
        body: Any = None,
        timeout: float | None = None,
        raw: bytes | None = None,
        content_type: str | None = None,
        text: bool = False,
        with_status: bool = False,
    ) -> Any:
        path = _renamed(path, self.renamed)
        started = time.monotonic()
        try:
            return super().call(
                method, path, query, body, timeout, raw, content_type, text, with_status
            )
        except hub.HubError as exc:
            if exc.code != "not_found" or self.moved is None:
                raise
            left = None if timeout is None else timeout - (time.monotonic() - started)
            moved = self.moved(path, left) if left is None or left > 0 else None
            left = None if timeout is None else timeout - (time.monotonic() - started)
            if moved is None or (left is not None and left <= 0):
                raise
            return super().call(
                method, moved, query, body, left, raw, content_type, text, with_status
            )


def _renamed(path: str, renamed: dict[str, str]) -> str:
    for old, new in renamed.items():
        if path == old or path.startswith(old + "/"):
            return new + path[len(old) :]
    return path


SANDBOXED_CALL = (
    "this session cannot read the clone's credential: a runner placed it, and its sandbox "
    "hides the credential from every command but a `maity` call of its own; run maity alone, "
    "not in a pipe, chained with `;`, `&&` or `||`, with a trailing `&` or inside `$(...)`"
)


# `--hub` under a placement whose clone's state names no hub: the runner's join stores the hub
# with the credential, and under a placement --hub names only the clone's hub, so there is
# nothing it can name (cli/context/credentials.md).
PLACED_NO_HUB = (
    "under a placement, --hub names only the clone's hub, and this clone's state names none: "
    "the runner's join stores it. Nothing was changed or fetched"
)


def _keep_hub(stored: str, given: str) -> None:
    """`--hub` on a clone whose state names a hub: only that hub's origin passes (scheme, host
    and port, `hub.origin`), anything else is refused before anything is written or sent. A
    clone's hub changes only by a new join (cli/context/credentials.md)."""
    if hub.same_origin(stored, given):
        return
    raise LocalRefusal(
        f"this clone is joined to the hub at {hub.shown_origin(stored)}, and --hub names "
        f"{hub.shown_origin(given)}, another origin. A clone's hub is fixed: it changes only "
        "by a new join (`maity join <url> --code <code>`). Nothing was changed"
    )


def hub_for(stored: object, given: str) -> str:
    """The hub a command given `--hub given` talks to, by the hub the clone's state names
    (`stored`): that one, when `given` has its origin (`_keep_hub`); refused under a
    placement whose state names none (PLACED_NO_HUB); otherwise `given`'s base (before a
    join, or a credential from the page-driven join without a state.json yet)."""
    if isinstance(stored, str):
        _keep_hub(stored, given)
        return stored
    if clonecheck.placed():
        raise LocalRefusal(PLACED_NO_HUB)
    return hub.hub_base(given)


@dataclasses.dataclass(frozen=True)
class Options:
    """What one command was given that every `Session` of it reads, built once by `_main` from
    the parsed arguments (`args.options`): `on_request` is the command's `--on-request`,
    `for_target` the global `--for` (§2.3). Passed to each `Session`, never kept in the class, so
    a second `main()` in one process starts from its own arguments."""

    on_request: str | None = None
    for_target: str | None = None
    # Under `task restricted` an unknown `--for` name is refused without repeating it (§13).
    for_quiet: bool = False


# No `--for`, no `--on-request`: the options of a call made outside a command's arguments.
NO_OPTIONS = Options()


class Session:
    """A joined clone: its state directory, its state, and a signing client for its hub, for
    one command's `options`."""

    fingerprint: str | None  # the credential's generation; None for `through`

    def __init__(self, options: Options, hub_url: str | None = None) -> None:
        self.options = options
        self.dir = state.resolve_state_dir()
        if not state.has_credential(self.dir):
            if clonecheck.placed():
                # Under the runner the clone has joined; Claude Code's sandbox hides its
                # credential, and only a `maity` call of its own runs outside the sandbox.
                raise state.StateError(SANDBOXED_CALL)
            raise state.StateError(
                "this clone has not joined a project; run `maity join <url> --code <code>`"
            )
        # The credential's generation: what `save` and `stored_packet` compare, so a command
        # whose directory a join gave to a newer identity meanwhile writes and reads nothing
        # of that identity's (review A3019 of #2324). Taken before the state and the key are
        # read and checked after both, so the state, the key and the generation are of one
        # credential (review 9bnr R3 of #2324, minor 1), all under the directory's join lock
        # held for reading, so a join's credential is never read beside the state.json of the
        # identity it replaces (review 9bnr R4 of #2324). A loose or foreign directory is
        # refused first, before its join lock is waited on (review 9bnr R5 of #2324).
        state.check_private(self.dir)
        self.fingerprint, self.data, credential = self._snapshot()
        if hub_url:  # the clone's hub is fixed: the same origin passes and the stored URL stays
            self.data["hub"] = hub_for(self.data.get("hub"), hub_url)
        stored = self.data.get("hub")
        if not isinstance(stored, str):
            if clonecheck.placed():  # --hub names only the clone's hub here (PLACED_NO_HUB)
                raise state.StateError(
                    "this placed clone holds a credential but no hub URL: ask the runner's "
                    "owner to restart the placement; the runner joins it again"
                )
            raise state.StateError(
                "this clone holds a credential but no hub URL; run `maity resume --hub <url>`"
            )
        key = sign.signing_key(credential)
        self._refuse_split(key.credential_id, stored)
        self.guarded = True
        self.client = ProjectClient(
            hub.hub_base(stored), key, on_request=options.on_request, moved=self._moved
        )
        target = options.for_target
        if target is not None:
            # Sent as `Maity-For` on every call (§13); a handle is resolved as the bridge
            # itself, once a call needs it.
            self.client.for_given = True
            if target.startswith("agt-"):
                self.client.for_member = target
            else:
                self.client.for_resolve = lambda: _for_member_id(self, target)

    def _snapshot(self) -> tuple[str, dict[str, Any], state.Secret]:
        """The credential's fingerprint, `state.json` and the credential, read under the
        directory's join lock held for reading (`state.read_lock`): a lock-aware join writes
        both under it, so they are of one join. Without a lock file they are read unlocked and
        read again under the lock when one appeared meanwhile. The fingerprint is checked again
        after both, against a writer that takes no lock (an older CLI, a hand-run `curl -o`).
        No call is made here; the lock is released before anything is sent."""
        for _ in range(2):
            with state.read_lock(self.dir) as held:
                fingerprint = state.credential_fingerprint(self.dir)
                data = state.load_state(self.dir)
                credential = state.read_credential(self.dir)
                after = state.credential_fingerprint(self.dir)
            if held or not state.has_join_lock(self.dir):
                break
        if fingerprint is None or after != fingerprint:
            raise state.StateError(
                f"{state.credential_path(self.dir)} changed or could not be read while this "
                "command started (a join replaced it); run the command again"
            )
        return fingerprint, data, credential

    def _refuse_split(self, credential_id: str, stored_hub: str) -> None:
        """Refuse a `state.json` written for another credential than the one beside it: a join
        still writing (a writer without the lock), or one interrupted between the credential
        and `state.json` (review 9bnr R4 of #2324). By its mark (STATE_CREDENTIAL) and, when
        it names one, by its `credential_id` against the credential's own id: a mark never
        vouches for a state.json naming another credential (review A3031 of #2324). Without a
        mark (an older CLI's state.json, marked at its next save), by the `credential_id`
        alone. A state.json naming neither passes, as before. The text names only the
        directory, never the credential."""
        mark = self.data.pop(STATE_CREDENTIAL, None)
        recorded = self.data.get("credential_id")
        if mark is not None:
            split = mark != self.fingerprint or (recorded is not None and recorded != credential_id)
        else:
            split = isinstance(recorded, str) and recorded != credential_id
        if split:
            raise state.StateError(
                f"the credential and {state.STATE_FILE} in {self.dir} belong to different joins "
                "(a join is running there or was interrupted): run the command again; if this "
                f"stays, delete {self.dir / state.STATE_FILE} and run "
                f"`maity resume --hub {textsafe.inline(stored_hub)}`"
            )

    @classmethod
    def through(cls, root: Path, top: int, options: Options) -> Session:
        """The session of the runner's clone at `root`, its state and credential read through
        `top`, the clone's `.git` as `clonecheck.opened_clone` checked it (state.read_placed),
        never by a path: for the lead commands of `maity gh` (review A1738 of #2054). Its
        client follows no rename by writing state back, and serves no `--for`."""
        data, credential = state.read_placed(top)
        stored = data.get("hub")
        if not isinstance(stored, str):
            raise state.StateError("the placement's state names no hub; run `maity resume`")
        self = cls.__new__(cls)
        self.options = options
        self.dir = root / ".git" / "maity"
        self.data = data
        self.fingerprint, self.guarded = None, False  # read by descriptor: no path to compare
        self.client = ProjectClient(
            hub.hub_base(stored), sign.signing_key(credential), on_request=options.on_request
        )
        return self

    @property
    def for_member(self) -> str | None:
        """The agent this command acts for through its bridge (`--for`), or None."""
        return self.client.served()

    @property
    def me(self) -> str | None:
        """The member this command acts as: the served agent under `--for`, else this clone."""
        return self.for_member or self.data.get("member_id")

    @property
    def my_instance(self) -> str | None:
        """This clone's instance; none under `--for`, where the served agent acts without one
        (§2.3)."""
        return None if self.options.for_target is not None else self.data.get("instance")

    @property
    def project(self) -> str:
        """The project's `full_name`, `<owner>/<slug>` (§6.25), as the join answer or the
        last resume named it."""
        full_name = self.data.get("full_name")
        if isinstance(full_name, str) and FULL_NAME.fullmatch(full_name):
            return full_name
        joined = self.data.get("project")
        if not (isinstance(joined, str) and FULL_NAME.fullmatch(joined)):
            raise state.StateError("the project is not known yet; run `maity resume`")
        self.data["full_name"] = joined  # the join answer names it in full
        self.data["project"] = joined.split("/", 1)[1]
        self.save()
        return joined

    @staticmethod
    def path_in(full_name: str, *parts: str) -> str:
        """`/projects/<owner>/<slug>/<parts>` of a project named in full, `<owner>/<slug>`: for
        the one name a resume packet gives before it is kept in state."""
        owner, slug = full_name.split("/", 1)
        return "/".join(["", "projects", *map(hub.segment, (owner, slug, *parts))])

    def project_path(self, *parts: str) -> str:
        return self.path_in(self.project, *parts)

    def _moved(self, path: str, timeout: float | None) -> str | None:
        """Where `path` is now, when the project answered `not_found` because it has a new
        full name (a rename of the owner or the project, a transfer): read from `GET /me`,
        which names an agent's one project, kept in state and said once. None for a path
        outside the project, an unchanged name, or a `/me` that does not say."""
        full_name = self.data.get("full_name")
        if not isinstance(full_name, str) or not FULL_NAME.fullmatch(full_name):
            return None
        if self.options.for_target is not None:
            return None  # `/me` is the bridge's own, never asked with --for (§13)
        old = self.project_path()
        if path != old and not path.startswith(old + "/"):
            return None
        try:
            me = self.client.call("GET", "/me", timeout=timeout)
        except hub.HubError:
            return None
        projects = [p for p in (textsafe.get(me, "projects") or []) if isinstance(p, dict)]
        now = projects[0].get("full_name") if len(projects) == 1 else None
        if not isinstance(now, str) or not FULL_NAME.fullmatch(now) or now == full_name:
            return None
        self.data["full_name"] = now
        self.data["project"] = now.split("/", 1)[1]
        self.save()
        new = self.project_path()
        # Flat: every old name points at the current one (a→b→c sends a to c in one step),
        # and a name that is current again is no longer an old one.
        renamed = self.client.renamed
        for key, value in list(renamed.items()):
            if value == old:
                renamed[key] = new
        renamed.pop(new, None)
        renamed[old] = new
        _err(f"project is now {textsafe.inline(now)}; continuing there")
        return new + path[len(old) :]

    def save(self, packet: dict[str, Any] | None = None) -> bool:
        """Write `state.json` and `packet` as LAST_PACKET, each marked with this credential
        (STATE_CREDENTIAL, PACKET_CREDENTIAL), only while
        the directory still holds the credential this command started with: under the
        directory's join lock (`state.join_lock`, never held across a call), so a join cannot
        replace the credential between the comparison and the writes. A changed credential
        (a join gave the directory to a newer identity) drops both writes, says so once, and
        returns False: this command's state is the old identity's (review A3019 of #2324)."""
        if not self.guarded:
            state.save_state(self.dir, self.data)
            return True
        with state.join_lock(self.dir):
            if state.credential_fingerprint(self.dir) != self.fingerprint:
                if not getattr(self, "dropped", False):
                    self.dropped = True
                    _err(
                        f"{self.dir} now holds another credential (a join replaced it during "
                        "this command): this command's state was not written there"
                    )
                return False
            state.save_state(self.dir, {**self.data, STATE_CREDENTIAL: self.fingerprint})
            if packet is not None:
                bound = {**packet, PACKET_CREDENTIAL: self.fingerprint}
                state.save_state(self.dir, bound, name=LAST_PACKET)
        return True

    def stored_packet(self) -> dict[str, Any]:
        """The packet the last resume stored, when it was stored under this credential; empty
        otherwise (none, an older CLI's without a credential mark, or another identity's that a
        failed removal left behind), as when there is none. A session read through a
        placement's descriptor (`through`) has no generation to compare and reads none."""
        if not self.guarded:
            return {}
        data = state.load_state(self.dir, name=LAST_PACKET)
        mark = data.pop(PACKET_CREDENTIAL, None)
        if mark is None or mark != self.fingerprint:
            return {}
        return data


LAST_PACKET = "last-resume.json"
# The key in LAST_PACKET naming the credential it was stored under (`Session.save`); never
# shown: `Session.stored_packet` takes it out.
PACKET_CREDENTIAL = "maity_credential_sha256"
# The same key in state.json: the credential it was written for (`_keep_state`, `Session.save`),
# so a directory whose credential and state.json are of two joins is refused at the start
# (`Session._refuse_split`, review 9bnr R4 of #2324). Taken out of `Session.data` there.
STATE_CREDENTIAL = PACKET_CREDENTIAL


# --- conversations (§9) -------------------------------------------------------------------------


def _conversations(session: Session) -> list[dict[str, Any]]:
    return _all_pages(session, session.project_path("conversations"), [], limit=50)


def _handles(conversation: dict[str, Any]) -> dict[str, str]:
    people = [textsafe.obj(p) for p in conversation.get("participants") or []]
    shown = onboarding.shown_names(
        (p.get("member_id"), p.get("kind"), p.get("handle"), p.get("name")) for p in people
    )
    return {
        p["member_id"]: shown.get(p["member_id"], p["member_id"])
        for p in people
        if isinstance(p.get("member_id"), str)
    }


def _next_cursor(page: Any, seen: set[str]) -> str | None:
    """The page's `next_cursor`, or None on the last page. A cursor that comes back would
    loop for ever: that is an error, never another round."""
    cursor = textsafe.get(page, "next_cursor")
    if not isinstance(cursor, str) or not cursor:
        return None
    if cursor in seen:
        raise CommandError("the hub sent the same page cursor twice; stopping")
    seen.add(cursor)
    return cursor


def _all_pages(
    session: Session, path: str, query: list[tuple[str, str]], limit: int | None = None
) -> list[dict[str, Any]]:
    """`GET path` with `query` (and `limit`, where the hub's default page is not wanted), every
    page: the `items` that are objects, in the hub's order."""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor: str | None = None
    while True:
        page_query = [*query, *([("limit", str(limit))] if limit is not None else [])]
        page = session.client.call(
            "GET", path, query=[*page_query, *([("cursor", cursor)] if cursor else [])]
        )
        items.extend(i for i in (textsafe.get(page, "items") or []) if isinstance(i, dict))
        cursor = _next_cursor(page, seen)
        if cursor is None:
            return items


def _members(session: Session) -> list[dict[str, Any]]:
    answer = session.client.call("GET", session.project_path("members"))
    return [
        m for m in (answer.get("items") if isinstance(answer, dict) else None) or []
        if isinstance(m, dict) and isinstance(m.get("id"), str)
    ]  # fmt: skip


def _names_of(member: dict[str, Any]) -> list[str]:
    """A member's current handle and its aliases, the names an argument may use (§6.24)."""
    aliases = member.get("aliases")
    names = [member.get("handle"), *(aliases if isinstance(aliases, list) else [])]
    return [n.casefold() for n in names if isinstance(n, str) and n]


def resolve_member(members: list[dict[str, Any]], which: str, strict: bool = True) -> str:
    """The member id `which` names: an id; a handle, current or an alias (§6.24); or a global
    name `owner/handle`, where either part may be an alias. A current handle does not beat
    an alias: several candidates are refused as ambiguous unless exactly one of them is a
    human whose current handle it is, as the hub resolves a mention (§8.6). A name no member
    has is refused, or with `strict` off given back as it is, for the hub to judge."""
    for member in members:
        if member["id"] == which:
            return str(member["id"])
    owner, slash, handle = which.casefold().rpartition("/")
    if slash:
        by_id = {m["id"]: m for m in members}

        def owned(m: dict[str, Any]) -> bool:
            name = m.get("name")
            if isinstance(name, str) and name.casefold().startswith(f"{owner}/"):
                return True
            return owner in _names_of(by_id.get(m.get("owner_id"), {}))

        found = [m for m in members if m.get("kind") == "agent" and handle in _names_of(m)]
        found = [m for m in found if owned(m)]
    else:
        found = [m for m in members if handle in _names_of(m)]
        if len(found) > 1:
            current = [
                m for m in found
                if m.get("kind") == "human" and str(m.get("handle")).casefold() == handle
            ]  # fmt: skip
            found = current if len(current) == 1 else found
    if len(found) == 1:
        return str(found[0]["id"])
    shown = textsafe.inline(which)
    if not found and not strict:
        return which
    if not found:
        raise CommandError(f"no member {shown} in this project, by id, handle or former handle")
    names = ", ".join(sorted(onboarding.label(m) for m in found))
    raise CommandError(f"{shown} could mean {names}; name one by its global name or id")


# What an addressee may be besides a member (§7, §8.4): passed on as given.
_TOKENS = ("all", "human", "owner")
_TOKEN_PREFIXES = ("role:", "trust:", "area:", "member:")


def _address(
    session: Session,
    to: str,
    members: list[dict[str, Any]] | None = None,
    *,
    chat_hint: bool = False,
) -> str:
    """An addressee with a handle in it resolved to the member id (§6.24): `<handle>` and
    `<handle>#<instance>` (§6.17). Tokens, ids and names no member has go on unchanged: the
    hub answers for those as before."""
    if to in _TOKENS or to.startswith(_TOKEN_PREFIXES):
        return to
    who, hash_, instance = to.partition("#")
    members = members if members is not None else _members(session)
    member = resolve_member(members, who, False)
    if chat_hint and member == who and not any(m["id"] == who for m in members):
        # An unavailable advisory read must not replace the command's own outcome.
        with contextlib.suppress(hub.HubError):
            if any(c.get("id") == to for c in _conversations(session)):
                shown = shlex.quote(textsafe.inline(to))
                raise UsageError(f"chats take --chat <id>: maity say --chat {shown} <message>")
    return f"{member}{hash_}{instance}"


def _for_member_id(session: Session, target: str) -> str:
    """`--for` resolved to a member id; under `task restricted` a failure names no name."""
    if not session.options.for_quiet:
        return _member_id(session, target)
    try:
        return _member_id(session, target)
    except CommandError:
        raise CommandError(
            "--for names no single agent of this project (the name is not repeated under "
            "task restricted); give the agent's member id"
        ) from None


def _member_id(session: Session, which: str) -> str:
    """The member id for a member named by id, handle, former handle or global name."""
    return resolve_member(_members(session), which)


# The code a failed command's machine line names (`hub.error_code`), set where it is caught.
_FAILED_CODE: list[str | None] = [None]
