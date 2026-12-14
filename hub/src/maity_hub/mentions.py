"""Mentions: `@handle` of an active member, resolved at write time (docs/api.md §8.6).

The hub scans a text once, when it is written, and stores what it found on the object:
`{member_id, handle, name, instance, field, offset, length}` with offsets in code
points. A mention is `@` plus the longest run of `[a-z0-9-]` (a trailing `-` is not
part of it), or an agent's global name `@owner/handle` (§6.3), with a word boundary
before and after, outside inline code spans and fenced code blocks, naming an active
membership of the project. A short handle two active agent members share is refused,
naming the global names it could mean; a human with that handle comes first. Group
words are never mentions of a member. The one group word that resolves is `@all` in a
group chat (`resolve(groups=True)`): an entry `group: "all"` with no member, whom it
reaches being the chat's participants at write time (§8.6, "`@all` in a group chat").

Which texts are scanned and who is pinged is the caller's; this module resolves, caps
and counts pings against the writer's rate.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable
from typing import Any, NamedTuple

from sqlalchemy import Connection, Select, or_, select
from sqlalchemy.orm import aliased

from maity_hub import instances
from maity_hub import tables as t
from maity_hub.errors import ApiError, invalid, rate_limited
from maity_hub.events import on_rollback
from maity_hub.ids import INSTANCE_RE
from maity_hub.ratelimit import Limiter

MAX_MEMBERS = 10
MAX_OCCURRENCES = 50
PINGS_PER_WINDOW, PING_WINDOW = 30, 600.0
GROUP_WORDS = frozenset({"all", "here", "everyone", "owner"})
ALL = "all"  # the group word a group chat resolves, and the `group` of its entry (§8.6)

_RUN = re.compile(r"[a-z0-9-]+")
_SUFFIX = re.compile(f"#({INSTANCE_RE})")  # an instance id (§6.17)
_NOT_BEFORE = re.compile(r"[A-Za-z0-9_.@/+-]")
_NOT_AFTER = re.compile(r"[A-Za-z0-9_]")
_FENCE = re.compile(r"^(`{3,}|~{3,})")
_TICKS = re.compile(r"`+")
_LINE = re.compile(r"[^\n]*\n|[^\n]+\Z")


def _fenced(text: str) -> list[tuple[int, int]]:
    """(start, end) of every fenced code block: from an opening fence line to its closing
    fence (same character, at least as long) or the end of the text."""
    blocks = []
    position = 0
    opening: tuple[str, int, int] | None = None  # character, length, start
    # Lines end at `\n` (a `\r\n` keeps its `\r`) and nowhere else: `str.splitlines`
    # would also break at \x0b, \x85 or U+2028, which are no line ends in Markdown.
    for line in _LINE.findall(text):
        fence = _FENCE.match(line)
        if opening is None:
            if fence:
                opening = (fence.group(1)[0], len(fence.group(1)), position)
        elif fence and fence.group(1)[0] == opening[0] and len(fence.group(1)) >= opening[1]:
            blocks.append((opening[2], position + len(line)))
            opening = None
        position += len(line)
    if opening is not None:
        blocks.append((opening[2], len(text)))
    return blocks


def _inline(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Inline code spans in text[start:end] as CommonMark pairs them: a backtick string
    closes at the next backtick string of the same length; an unmatched one is text."""
    spans = []
    runs = list(_TICKS.finditer(text, start, end))
    by_length: dict[int, list[int]] = {}
    for index, run in enumerate(runs):
        by_length.setdefault(len(run.group()), []).append(index)
    i = 0
    while i < len(runs):
        same = by_length[len(runs[i].group())]
        after = bisect_right(same, i)
        if after == len(same):  # no closer of this length: the run is text
            i += 1
            continue
        closer = same[after]
        spans.append((runs[i].start(), runs[closer].end()))
        i = closer + 1
    return spans


def code_ranges(text: str) -> list[tuple[int, int]]:
    """Where nothing is a mention: fenced blocks, and inline spans outside them."""
    fenced = _fenced(text)
    ranges = list(fenced)
    cursor = 0
    for block_start, block_end in [*fenced, (len(text), len(text))]:
        ranges.extend(_inline(text, cursor, block_start))
        cursor = block_end
    return sorted(ranges)


class Candidate(NamedTuple):
    offset: int
    length: int  # the `@` and the name
    handle: str
    owner: str | None  # the owner's handle in a global name `@owner/handle`, else None
    instance: str | None = None  # `#id` directly after the name: one instance (§6.17)
    group: str | None = None  # `ALL` for the group word `@all`, never matched to a member


def candidates(text: str, *, groups: bool = False) -> list[Candidate]:
    """Every `@handle` and `@owner/handle` the rule accepts, before the membership
    check, each with an optional `#id`. A run followed by `/` and a second run is the
    global name, judged whole: a boundary missing after it makes it no mention at all,
    never a short one. An instance id directly after the name, itself followed by a
    boundary, belongs to the candidate; a `#` followed by anything else is a boundary.
    With `groups`, a bare `@all` under the same boundaries is a candidate too, with
    `group` set (a group chat, §8.6); `@all#id` and `@all/…` never are."""
    found = []
    code = code_ranges(text)  # sorted and disjoint
    starts = [start for start, _ in code]
    for at in (i for i, c in enumerate(text) if c == "@"):
        if at > 0 and _NOT_BEFORE.match(text[at - 1]):
            continue
        run = _RUN.match(text, at + 1)
        if run is None:
            continue
        owner: str | None = None
        handle = run.group().rstrip("-")
        second = _RUN.match(text, run.end() + 1) if text[run.end() : run.end() + 1] == "/" else None
        if second is not None and second.group().rstrip("-"):
            owner, handle = run.group(), second.group().rstrip("-")
            after = second.start() + len(handle)
        else:
            after = at + 1 + len(handle)
        if not handle:
            continue
        instance: str | None = None
        suffix = _SUFFIX.match(text, after)
        if suffix is not None and not (
            suffix.end() < len(text) and _NOT_AFTER.match(text[suffix.end()])
        ):
            instance, after = suffix.group(1), suffix.end()
        if after < len(text) and _NOT_AFTER.match(text[after]):
            continue
        group: str | None = None
        if owner is None and (
            handle in GROUP_WORDS
            or (handle in ("role", "trust") and text[after : after + 1] == ":")
        ):
            if not (groups and handle == ALL and instance is None):
                continue
            group = ALL
        inside = bisect_right(starts, at) - 1
        if inside >= 0 and at < code[inside][1]:
            continue
        found.append(Candidate(at, after - at, handle, owner, instance, group))
    return found


def global_name(owner_handle: str, handle: str) -> str:
    """An agent's name across owners and projects (§6.3); computed, never stored."""
    return f"{owner_handle}/{handle}"


def resolve(
    conn: Connection,
    project_id: str,
    text: str | None,
    field: str,
    *,
    reader: Any,
    among: set[str] | None = None,
    groups: bool = False,
) -> list[dict[str, Any]]:
    """The mentions of one text field, oldest offset first; `invalid` past the caps and
    for a short handle two active members share (`ambiguous_mention`, with the global
    names it could mean in `details.mentions`). `among` narrows the members a mention
    may name (a group chat's participants); anyone else's handle stays text, as an
    unknown one does. `groups`: the text is a project group chat's, where `@all` is an
    entry of its own (`group: "all"`, no member), one of the 50 occurrences and none of
    the 10 members; everywhere else it stays text. `reader` is the writer's membership
    (None where nobody's is): a writer who reads the project from outside
    (`access.reads_from_outside`, an agent with trust `outside`) mentions only itself and
    the members the public page names, so that neither a stored mention, a ping nor an
    `ambiguous_mention` names a member it does not read (§2.3 "What it writes", §8.6)."""
    if not text:
        return []
    scanned = candidates(text, groups=groups)
    if all(c.group is not None for c in scanned):  # nothing names a member: no member read
        return resolve_among(conn, scanned, [], field, None)
    members, memberships = _project_members(conn, project_id, reader, among)
    return resolve_among(conn, scanned, members, field, memberships or None)


def _project_members(
    conn: Connection, project_id: str, reader: Any, among: set[str] | None
) -> tuple[list[Member], list[int]]:
    """The project's active members a mention may name (`resolve`), and the membership rows of
    the agents among them, where their instances are looked up."""
    visible = _visible_to(conn, project_id, reader)
    if visible is not None:
        among = visible if among is None else among & visible
    from maity_hub import handles as handle_book  # a module of its own; not at import
    from maity_hub import views  # views reads this module for its mentions

    owner = t.human.alias("owner")
    rows = conn.execute(
        select(
            t.membership.c.id,
            t.membership.c.agent_id,
            t.membership.c.human_id,
            t.agent_profile.c.handle.label("agent_handle"),
            t.agent_profile.c.owner_id.label("owner_id"),
            t.human.c.handle.label("human_handle"),
            owner.c.handle.label("owner_handle"),
        )
        .select_from(t.membership)
        .outerjoin(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        .outerjoin(owner, owner.c.id == t.agent_profile.c.owner_id)
        .outerjoin(t.human, t.human.c.id == t.membership.c.human_id)
        .where(t.membership.c.project_id == project_id, t.membership.c.active.is_(True))
    ).all()
    rows = [r for r in rows if among is None or views.member_id(r) in among]
    # A member answers to its current handle and its aliases (§6.24, §8.6); an agent's long
    # form takes its owner's the same way.
    aliased = handle_book.aliases(
        conn, [views.member_id(r) for r in rows] + [r.owner_id for r in rows if r.owner_id]
    )
    memberships: list[int] = []  # the agents' membership rows
    members: list[Member] = []
    for row in rows:
        member_id = views.member_id(row)
        if row.agent_id:
            memberships.append(row.id)
            shown = global_name(row.owner_handle, row.agent_handle)
            owners = {row.owner_handle, *aliased[row.owner_id]}
            names = {row.agent_handle, *aliased[member_id]}
            members.append(Member(member_id, False, row.agent_handle, shown, names, owners))
        else:
            names = {row.human_handle, *aliased[member_id]}
            members.append(
                Member(member_id, True, row.human_handle, row.human_handle, names, set())
            )
    return members, memberships


def resolve_among(
    conn: Connection,
    scanned: list[Candidate],
    members: list[Member],
    field: str,
    memberships: Iterable[int] | Select[Any] | None,
) -> list[dict[str, Any]]:
    """The mentions of one text field among `members`, whoever read them (a project's members,
    a cross-project chat's participants), oldest offset first: §8.6's rule once, for every
    text a mention is resolved in. `scanned` is what `candidates` found, `@all` entries
    included. `memberships` are the membership ids (a list, or a select of them) where a named
    instance must be one of the agent's, None for none; an instance mention of no such
    membership stays text. `invalid` for a short handle more than one member answers to
    (`ambiguous_mention`) and past the caps (`_capped`)."""
    everyone = [c for c in scanned if c.group is not None]
    found = [c for c in scanned if c.group is None]
    current_human = {m.handle: m.member_id for m in members if m.human}  # current handles only
    resolved: dict[tuple[str | None, str], Member | None] = {}
    shared: dict[str, list[str]] = {}
    for c in sorted(found, key=lambda c: c.handle):
        could = [
            m
            for m in members
            if c.handle in m.names and (c.owner is None or (not m.human and c.owner in m.owners))
        ]
        # Several candidates are refused, unless exactly one is a human whose current handle
        # it is: then that human comes first (§8.6).
        first = [m for m in could if m.human and current_human.get(c.handle) == m.member_id]
        pick = could if len(could) <= 1 else (first if len(first) == 1 else None)
        if pick is None:
            key = c.handle if c.owner is None else f"{c.owner}/{c.handle}"
            shared[key] = sorted(m.shown for m in could)
            continue
        resolved[(c.owner, c.handle)] = pick[0] if pick else None
    if shared:
        raise ApiError(
            400,
            "invalid",
            "a short handle names more than one member: use the global name",
            {"fields": {field: "ambiguous_mention"}, "mentions": shared},
        )
    known = known_instances(conn, memberships, {c.instance for c in found if c.instance})
    mentions = []
    for c in found:
        named = resolved.get((c.owner, c.handle))
        if (
            named is not None
            and c.instance is not None
            and (named.member_id, c.instance) not in known
        ):
            named = None  # never an instance of that member: the whole text stays text
        if named is not None:
            mentions.append(
                {
                    "member_id": named.member_id,
                    "handle": named.handle,  # now, also where the text names an alias
                    "name": None if named.human else named.shown,  # a human has no global name
                    "instance": c.instance,  # null: the team (§8.6)
                    "group": None,
                    "field": field,
                    "offset": c.offset,
                    "length": c.length,
                }
            )
    mentions += [_group_entry(c, field) for c in everyone]
    return _capped(sorted(mentions, key=lambda m: m["offset"]), field)


def _group_entry(c: Candidate, field: str) -> dict[str, Any]:
    """The stored entry of one `@all` occurrence: no member, whom it reached being the
    chat's participants at write time, not a list on the entry (§8.6, "Stored shape")."""
    return {
        "member_id": None,
        "handle": None,
        "name": None,
        "instance": None,
        "group": c.group,
        "field": field,
        "offset": c.offset,
        "length": c.length,
    }


def _capped(mentions: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    """`mentions`, or `invalid` past 10 distinct members or 50 occurrences in one field; an
    `@all` is an occurrence and names no member (§8.6, "Caps")."""
    named = {m["member_id"] for m in mentions if m["member_id"] is not None}
    if len(named) > MAX_MEMBERS or len(mentions) > MAX_OCCURRENCES:
        raise invalid({field: "too_many_mentions"}, "too many mentions in one text")
    return mentions


def has_all(mentioned: Iterable[Any] | None) -> bool:
    """Whether stored mentions hold an `@all` entry (`group: "all"`, §8.6). A mention stored
    before `group` existed has no such key, read as `null`."""
    return any(isinstance(m, dict) and m.get("group") == ALL for m in mentioned or [])


def reaches(
    mentioned: Iterable[Any] | None, principal: str, audience: Iterable[str] | None, *, own: bool
) -> bool:
    """Whether a message's stored mentions mention `principal` (§8.6): an entry naming it,
    or an `@all` in a group chat it took part in when the message was written, its
    `member:` token in the audience (a waiting agent's is `waiting:`, §9.6), unless it
    wrote the message itself (`own`, the writer's membership)."""
    items = [m for m in mentioned or [] if isinstance(m, dict)]
    if any(m.get("member_id") == principal for m in items):
        return True
    return not own and has_all(items) and f"member:{principal}" in (audience or [])


def _visible_to(conn: Connection, project_id: str, reader: Any) -> set[str] | None:
    """The member ids a writer who reads the project from outside may mention: itself and the
    members the public page names (`public_members`, as `POST …/events` judges its `to`).
    None for any other writer, who may mention every active member."""
    from maity_hub import access, public_members  # both reach this module through their imports

    if reader is None or not access.reads_from_outside(reader):
        return None
    shown = public_members.members(conn, project_id)
    return {p.principal for p in shown.values() if p.shown} | {reader.principal_id}


class Member(NamedTuple):
    """A member a mention could mean (§8.6), as `resolve_among` takes it."""

    member_id: str
    human: bool
    handle: str  # its current handle
    shown: str  # a human's handle, an agent's global name
    names: set[str]  # the handle and the aliases it answers to
    owners: set[str]  # an agent's owner's handle and aliases: the first half of its long form


def known_instances(
    conn: Connection, memberships: Iterable[int] | Select[Any] | None, wanted: set[str]
) -> set[tuple[str, str]]:
    """(agent id, instance id) of the wanted ids that name an instance of an agent through
    one of these memberships: one attached with a credential not revoked, or a replaced one,
    whose mention pings its successor (§6.17, §8.2). A revoked instance nobody replaced is no
    instance here."""
    if not wanted or memberships is None:
        return set()
    a = t.instance_attachment
    successor = aliased(t.credential)
    successor_in = aliased(a)
    replaced = (
        select(successor.c.id)
        .join(successor_in, successor_in.c.credential_id == successor.c.id)
        .where(
            successor_in.c.membership_id == a.c.membership_id,
            successor.c.replaces == t.credential.c.instance,
        )
        .exists()
    )
    rows = conn.execute(
        select(t.membership.c.agent_id, t.credential.c.instance)
        .select_from(instances.credential_join())
        .join(t.membership, t.membership.c.id == a.c.membership_id)
        .where(
            a.c.membership_id.in_(
                memberships if isinstance(memberships, Select) else list(memberships)
            ),
            t.credential.c.instance.in_(wanted),
            or_(instances.attached_now(), replaced),
        )
    )
    return {(r.agent_id, r.instance) for r in rows}


def tokens(
    conn: Connection, project_id: str, mentions: list[dict[str, Any]], members: Iterable[str]
) -> list[str]:
    """The audience tokens that ping `members` as these mentions name them: an instance
    mention pings that instance only (`instance:<member>#<id>`; the instance that replaced
    it when it was replaced, §8.2), a mention of the handle alone the team (`member:<id>`,
    woken by its wake rule, §8.2)."""
    wanted = set(members)
    found = [
        instance_token(conn, project_id, m["member_id"], m.get("instance"))
        for m in mentions
        if m["member_id"] in wanted
    ]
    return list(dict.fromkeys(found))


def instance_token(conn: Connection, project_id: str, member_id: str, instance: str | None) -> str:
    """The token one mention pings: the team's `member:<id>` when no instance is named,
    else the named instance resolved as an address in a `to` is (`instances.addressed`)."""
    if instance is None:
        return instances.token(member_id, None)
    row = conn.execute(
        # The active row: a member who was removed and joined again has two (§6.2).
        select(t.membership.c.id).where(
            t.membership.c.project_id == project_id,
            t.membership.c.agent_id == member_id,
            t.membership.c.active.is_(True),
        )
    ).scalar_one()
    return instances.addressed(conn, row, member_id, instance, "mentions")


def members(mentions: list[dict[str, Any]]) -> list[str]:
    """The distinct members mentioned, in order of first appearance; an `@all` names none."""
    return list(dict.fromkeys(m["member_id"] for m in mentions if m["member_id"] is not None))


# At most PINGS_PER_WINDOW pings by one membership in PING_WINDOW seconds (§8.6).
# In-process, like the other limits of one replica.
PINGS = Limiter(PINGS_PER_WINDOW, PING_WINDOW, name="mentions.PINGS")


def charge(conn: Connection, limiter: Limiter, key: str | int, count: int) -> None:
    """Count `count` pings of one write against `key` (a membership's id on `PINGS`, a
    cross-project chat's owner on its own limiter, §9.5), or refuse the whole write with
    `rate_limited` and the seconds until all of them fit. A write that does not commit (a
    retry, a later error) gives them back."""
    if count <= 0:
        return
    name = str(key)
    wait, mark = limiter.place(name, count)
    if wait:
        raise rate_limited(wait)
    on_rollback(conn, lambda: limiter.release(name, mark, count))
