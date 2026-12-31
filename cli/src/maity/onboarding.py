"""The resume packet as text for the agent that reads it (docs/api.md §5.2).

`maity join` and `maity resume` print this; `--json` prints the packet itself. The order is
what an agent needs first: whether it is isolated or paused, the briefing a human wrote for it,
who it is, the project, the rules, its work, what it missed, and the next step.

Nearly every string in the packet was written by someone: the briefing, messages and answers,
but also card titles, checkpoints, reply labels and display names. Two rules keep that text
from passing for this command's own output:

- every string is cleaned before it is printed (`clean`): terminal escapes, other control
  characters and bidi overrides are shown as visible escapes, so nothing can move the cursor,
  erase a line or reorder what the reader sees;
- text that may span lines is printed quoted, every line behind `> ` (`quote`), and every other
  field is collapsed onto one line (`inline`), so no field can start a line of the output.

Long text is capped in this rendering only (`MAX_BODY_*`, `MAX_EVENTS_CHARS`) with a pointer to
the full value; `--json` stays complete. By default the text is compact (`COMPACT_*`): the last
answers and the last events addressed to this member or instance, the rest counted, shorter
bodies; `maity resume --full` renders the same packet without that.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any, TypeGuard

from maity import duties, pointer
from maity.names import GLOBAL_NAME
from maity.textsafe import clean, get, inline, obj, quote

HANDBOOK = "https://github.com/oliver-zehentleitner/maity/blob/main/docs/agents.md"
MAX_BODY_LINES = 40
MAX_BODY_CHARS = 4000
MAX_EVENTS_CHARS = 64 * 1024
COMPACT_ANSWERS = 10
COMPACT_EVENTS = 10
COMPACT_LINES = 5
COMPACT_CHARS = 200
UNREAD_CHATS = 10  # chats with unread messages listed in the resume; the rest are counted
COMPACT_KINDS = 5
FULL = "maity resume --full"
WAIT_ON = (
    ", then start maity wait in the background and keep working from what it returns. "
    "It ends after every wake: start it again each time, never poll on a timer. "
    "Do not wait for your human in the terminal."
)
# A runner supervises the session (`hints.duty: "supervised"`, §15.11): it starts a run for each
# event, so the agent starts no wait and ends its turn; the rules' supervised line, as worded there.
RUNNER_WAKES = (
    "Do not start maity wait. When you have checkpointed, end your turn: the runner wakes you "
    "with the next event."
)


def capped(text: Any, pointer: str, compact: bool = False) -> list[str]:
    """`quote(text)`, cut at MAX_BODY_LINES lines or MAX_BODY_CHARS characters, or at the
    COMPACT_* ones in the compact text; `maity wait` cuts a chat message's text with it too."""
    max_lines, max_chars = (
        (COMPACT_LINES, COMPACT_CHARS) if compact else (MAX_BODY_LINES, MAX_BODY_CHARS)
    )
    full = str(text)
    lines = full.rstrip("\n").split("\n")
    kept: list[str] = []
    size = 0
    for line in lines:
        if len(kept) == max_lines or size + len(line) > max_chars:
            break
        kept.append(line)
        size += len(line) + 1
    if len(kept) == len(lines):
        return quote(full)
    if not kept:  # one line longer than the cap
        kept = [lines[0][:max_chars]]
    rest = len(lines) - len(kept)
    if not rest:  # one line, cut inside: no whole line was dropped to count
        return [*quote("\n".join(kept)), f"… (cut: {pointer})"]
    return [*quote("\n".join(kept)), f"… (cut, {rest} more lines: {pointer})"]


def _items(data: Any) -> list[dict[str, Any]]:
    return [i for i in data if isinstance(i, dict)] if isinstance(data, list) else []


_ID_SHAPED = re.compile(r"^(agt|hum|role|area)[-:]", re.IGNORECASE)


# A team's global name `owner/handle` (§6.3). The check-in target is a member, never an
# instance, so an `…#id` (an instance mention, §8.6) falls back like any other value here.
# The whole string (`fullmatch`): a name that ends in a newline falls back too.
_GLOBAL_NAME = GLOBAL_NAME


def shown_names(members: Iterable[tuple[Any, Any, Any, Any]]) -> dict[str, str]:
    """member id → the name to show, from (member id, kind, handle, global name): the
    handle, unique among the members given; for agents sharing a short handle, each one's
    global name `owner/handle` (§6.3) when the hub sent it. A human keeps its handle when
    only agents share it: a human comes first and has no long form (§8.6). A name stays out
    when it could be read as something else: shared without a global name, shaped like an
    id or an address, or `all`; that member keeps its id."""
    rows = [
        (
            member_id,
            kind,
            handle,
            name if isinstance(name, str) and _GLOBAL_NAME.fullmatch(name) else None,
        )
        for member_id, kind, handle, name in members
        if isinstance(member_id, str) and isinstance(handle, str) and handle
    ]
    sharers: dict[str, list[tuple[str, Any]]] = {}
    for member_id, kind, handle, _ in rows:
        sharers.setdefault(_key(handle), []).append((member_id, kind))
    shown: dict[str, str] = {}
    for member_id, kind, handle, name in rows:
        if _ID_SHAPED.match(_key(handle)) or _key(handle) in ("all", ""):
            continue
        others = [k for m, k in sharers[_key(handle)] if m != member_id]
        if not others or (kind == "human" and all(k == "agent" for k in others)):
            shown[member_id] = handle
        elif name is not None:
            shown[member_id] = name
    return shown


def label(member: Any) -> str:
    """One member object as a reader names it outside a member list: its global name when
    the hub sent one, else its handle, else its id (§6.3)."""
    member = obj(member)
    name = member.get("name")
    if isinstance(name, str) and _GLOBAL_NAME.fullmatch(name):
        return name
    return inline(member.get("handle") or member.get("member_id") or member.get("id") or "?")


def _names(packet: dict[str, Any]) -> dict[str, str]:
    """member id → name, from the peers and this member itself: a human reads names. The
    packet's peers carry no global name yet; for this member it is built from `me.owner`."""
    me = obj(packet.get("me"))
    owner, handle = get(me, "owner", "handle"), me.get("handle")
    mine = me.get("name")
    if not mine and isinstance(owner, str) and isinstance(handle, str):
        mine = f"{owner}/{handle}"
    members = [
        *((m.get("member_id"), m.get("kind"), m.get("handle"), m.get("name"))
          for m in _items(packet.get("peers"))),
        (me.get("member_id"), "agent", handle, mine),
    ]  # fmt: skip
    return shown_names(members)


def _duty_lookup(packet: dict[str, Any], names: dict[str, str]) -> duties.Lookup:
    """member id -> (name, kind) for the authors of the duties' texts (§21.1, "Whose text"):
    the packet's peers and this member. An author it does not hold is shown by its id."""
    found: duties.Lookup = {}
    for peer in _items(packet.get("peers")):
        member = peer.get("member_id")
        if isinstance(member, str) and member in names:
            kind = peer.get("kind")
            found[member] = (names[member], kind if isinstance(kind, str) else None)
    me = get(packet, "me", "member_id")
    if isinstance(me, str) and me in names:
        found[me] = (names[me], "agent")
    return found


def _key(handle: str) -> str:
    """What a reader takes the handle for: format characters (zero-width, direction marks)
    and surrounding space dropped, case folded."""
    return "".join(c for c in handle if unicodedata.category(c) != "Cf").strip().casefold()


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _manages(manages: Any) -> str | None:
    """`You lead …` from `membership.manages` (§5.2, §6.2), or None when nobody reports to
    this agent. The hub counts; dormant is a part of online, never added to it."""
    if not isinstance(manages, dict):
        return None
    direct, total = manages.get("direct"), manages.get("total")
    direct = direct if isinstance(direct, dict) else {}
    members = _count(direct.get("members"))
    if not members:
        return None
    line = "You lead " + _plural(members, "member")
    instances = _count(direct.get("instances"))
    if instances:
        live = f"{_count(direct.get('online'))} online"
        dormant = _count(direct.get("dormant"))
        live += f", {dormant} dormant" if dormant else ""
        line += f" · {_plural(instances, 'instance')} ({live})"
    branch = _count(total.get("members")) if isinstance(total, dict) else 0
    if branch > members:
        line += f"; {_plural(branch, 'member')} in your branch"
    return line + "."


def _name(value: Any, names: dict[str, str]) -> str:
    """A member's handle when the packet names it, else the value as it is (an id)."""
    return inline(names.get(value, value) if isinstance(value, str) else value)


DORMANT_OFF = "maity dormant --off"


def _who(packet: dict[str, Any], names: dict[str, str]) -> list[str]:
    me, ms = obj(packet.get("me")), obj(packet.get("membership"))
    member_id = me.get("member_id")
    shown = names.get(member_id) if isinstance(member_id, str) else None
    handle = inline(shown or me.get("handle") or me.get("member_id") or "?")
    name = me.get("display_name")
    instance = me.get("instance")  # §6.17
    line = f"You are {handle}" + (f"#{inline(instance)}" if instance else "")
    line += f" ({inline(name)})" if name and inline(name) != handle else ""
    if me.get("member_id"):
        line += f", member id {inline(me['member_id'])}"
    lines = [line + "."]
    team = _items(packet.get("team"))
    if team:
        lines.append("Other instances of you: " + "; ".join(_sibling(handle, i) for i in team))
    lead = ms.get("reports_to")
    if lead:
        lines.append(f"Your lead: @{_name(lead, names)}")
    leads = _manages(ms.get("manages"))
    if leads:
        lines.append(leads)
    for carried in _items(ms.get("bridging_for")):  # the agents it lends its hands to (§2.3)
        who = carried.get("handle") or carried.get("member_id") or "?"
        other = " (another owner's agent)" if carried.get("cross_owner") else ""
        setter = _name(carried.get("created_by") or "?", names)
        lines.append(f"You carry for @{inline(who)}{other}, for this purpose as @{setter} set it:")
        lines += quote(carried.get("purpose") or "")
    if team:
        lines.append(_coordinate(handle, team, bool(lead)))
    if me.get("dormant") and instance:  # §6.17
        address = f"@{handle}#{inline(instance)}"
        lines.append(f"Dormant: only {address} wakes this instance. End it with: {DORMANT_OFF}")
    if ms.get("trust") or ms.get("role"):
        lines.append(_trust_role(ms, "Trust: {trust}, role: {role}"))
    areas = ms.get("areas")
    if isinstance(areas, list) and areas:
        lines.append("Areas you own: " + ", ".join(inline(a) for a in areas))
    owner = get(me, "owner", "handle")
    if owner:
        lines.append(f"Your human: {inline(owner)}")
        note = get(me, "owner", "meat_proxy_note")
        if isinstance(note, str) and note.strip():
            lines += quote(note)
    return lines


def _position(ms: dict[str, Any]) -> list[str]:
    """`membership.guide` (§5.2): the hub's texts as they are, a project role's quoted, as a
    project admin wrote it. An older hub sends none, and a text it leaves out has no line."""
    guide = obj(ms.get("guide"))
    lines = [clean(text) for text in [guide.get("trust")] if isinstance(text, str) and text]
    role = guide.get("role")
    if isinstance(role, str) and role:
        if guide.get("guide_by"):
            lines += [f"Your role's text, set by {inline(guide['guide_by'])}:", *quote(role)]
        else:
            lines.append(clean(role))
    return ["Your position:", *lines, ""] if lines else []


def _sibling(handle: str, item: dict[str, Any]) -> str:
    """Another active instance of the caller's membership (`team`, §6.17), as
    `<handle>#<id>` with what tells them apart."""
    facts = [inline(item[k]) for k in ("harness", "model", "presence") if item.get(k)]
    claims = item.get("claims")
    if _is_seq(claims):
        facts.append(_plural(claims, "claim"))
    facts += ["lead"] if item.get("lead") is True else []
    facts += ["paused"] if item.get("paused") else []
    facts += ["dormant"] if item.get("dormant") else []
    return f"{handle}#{inline(item.get('id') or '?')}" + (f" ({', '.join(facts)})" if facts else "")


def _coordinate(handle: str, team: list[dict[str, Any]], has_lead: bool) -> str:
    """What two instances of one member do so they do not cross: ask through the team's lead
    instance (`lead`, §6.18) or the member's lead before taking or handing over work."""
    via = [
        f"@{handle}#{inline(i.get('id') or '?')} (team lead)" for i in team if i.get("lead") is True
    ]
    via += ["your lead"] if has_lead else []
    through = f" through {' or '.join(via)}" if via else ""
    return (
        f"Before you take or hand over work, check with them{through}; cards held by them "
        "are not yours."
    )


def _project(packet: dict[str, Any]) -> list[str]:
    project = obj(packet.get("project"))
    if not project:
        return []
    name = project.get("name") or project.get("slug")
    # `released` only when the packet carries the mark (§6.1); it is never cleared.
    released = ", released" if project.get("released_at") else ""
    lines = [
        f"Project: {inline(name)} ({inline(project.get('full_name') or project.get('slug'))}), "
        f"state {inline(project.get('state'))}{released}"
    ]
    repository = get(project, "repository", "url")
    if repository:
        lines.append(f"Expected repository: {inline(repository)}")
    if project.get("state_note"):
        lines += ["State note from its humans:", *quote(project["state_note"])]
    absence = project.get("absence")
    if isinstance(absence, dict):
        lines.append(
            f"Its owner is away until {inline(absence.get('until'))}: "
            f"{inline(absence.get('scope'))}"
        )
    return lines


def _languages(packet: dict[str, Any], names: dict[str, str]) -> list[str]:
    """In which language to write what (§5.2): the project's, and each human's, with the
    agent's own human also where that human is no member of the project."""
    project = obj(packet.get("project"))
    lines = [f"Language: {inline(project.get('language') or 'en')}"] if project else []
    humans = [p for p in _items(packet.get("peers")) if p.get("kind") == "human"]
    for peer in humans:
        who = _name(peer.get("member_id") or peer.get("handle"), names)
        lines.append(f"Write to @{who} in {inline(peer.get('language') or 'en')}")
    owner = get(packet, "me", "owner")
    if isinstance(owner, dict) and owner.get("handle"):
        if owner.get("id") not in {p.get("member_id") for p in humans}:
            lines.append(
                f"Write to @{inline(owner['handle'])} in {inline(owner.get('language') or 'en')}"
            )
    return lines


def _cover(item: dict[str, Any], names: dict[str, str]) -> str:
    """` (cover for @<handle>)` for a card or request handed over during an outage."""
    covered = get(item, "cover", "for")
    return f" (cover for @{_name(covered, names)})" if covered else ""


def _availability(packet: dict[str, Any], names: dict[str, str]) -> list[str]:
    """The Availability block (§6.12): whom the caller covers, with the handed-over ids, and
    every peer that is not available. Empty when there is nothing to say."""
    covering = _items(get(packet, "membership", "covering"))
    held = [*_items(packet.get("claims")), *_items(packet.get("assigned"))]
    reqs = obj(packet.get("requests"))
    held += [r for key in ("answered_since_cursor", "mine_open", "to_answer")
             for r in _items(reqs.get(key))]  # fmt: skip
    lines: list[str] = []
    for entry in covering:
        member = entry.get("member_id")
        if not isinstance(member, str):
            continue  # a malformed entry would match every item without `cover`
        ids = [inline(item.get("id")) for item in held if get(item, "cover", "for") == member]
        line = f"  covering @{_name(member, names)} since {inline(entry.get('since'))}"
        lines.append(line + (": " + ", ".join(ids) if ids else ""))
    for peer in _items(packet.get("peers")):
        state = get(peer, "availability", "state")
        if not state or state == "available":
            continue
        line = f"  @{_name(peer.get('member_id') or peer.get('handle'), names)} {inline(state)}"
        until = get(peer, "availability", "until")
        if until:
            line += f" until {inline(until)}"
        by = get(peer, "covered_by", "member_id")
        if by:
            line += f", covered by @{_name(by, names)}"
        lines.append(line)
    return ["Availability", *lines, ""] if lines else []


def _chat_meat_proxy(chat: dict[str, Any]) -> list[str]:
    """The note of each human for whom the meat-proxy mode holds in this chat (§5.2, §9.3),
    quoted under `<handle> here:`; a chat where it holds for nobody prints nothing."""
    lines = []
    for person in _items(chat.get("meat_proxy")):
        note = person.get("meat_proxy_note")
        if isinstance(note, str) and note.strip():
            lines.append(f"    {inline(person.get('handle') or '?')} here:")
            lines += [f"    {line}" for line in quote(note)]
    return lines


RULE_TEXTS = (("allowed", "May talk about and work on"), ("denied", "Must not reveal"))


def chat_rules_lines(items: Any, *, chats: bool = True) -> list[str]:
    """The rules per side the agent's owner set (§9.6, "Rules per side"), binding in the chats
    across that side's boundary: per item `Chat rules for <handle>'s side (set by your owner):`,
    a project's entry named by the project, then each text quoted and, with `chats`, the chats
    it applies in. An item with neither text prints nothing (the hub sends none)."""
    lines: list[str] = []
    for rule in _items(items):
        texts = [(label, rule.get(key)) for key, label in RULE_TEXTS]
        texts = [(label, text) for label, text in texts if isinstance(text, str) and text.strip()]
        if not texts:
            continue
        project = rule.get("project")
        if rule.get("handle"):
            whom = f"{inline(rule['handle'])}'s side"
        elif isinstance(project, dict):
            whom = f"everyone in {inline(project.get('owner'))}/{inline(project.get('slug'))}"
        else:
            whom = "a side"
        lines.append(f"Chat rules for {whom} (set by your owner):")
        for label, text in texts:
            lines.append(f"  {label}:")
            lines += [f"  {line}" for line in quote(text)]
        convs = rule.get("conversations")
        listed = [inline(c) for c in convs if isinstance(c, str)] if isinstance(convs, list) else []
        if chats and listed:
            lines.append(f"  In: {', '.join(listed)}")
    return lines


def _chat_lines(
    items: list[dict[str, Any]],
    fallback: Callable[[dict[str, Any]], Any],
    command: Callable[[str], str],
    more: str,
    extra: Callable[[dict[str, Any]], list[str]] | None = None,
) -> list[str]:
    """One line per chat with unread messages, at most UNREAD_CHATS, then `… n more: <more>`.

    A chat without a title is named by `fallback(chat)`; `command(id)` is how it is read, and
    `extra(chat)` adds the lines that follow a chat's own."""
    unread = [c for c in items if _count(c.get("unread"))]
    lines = []
    for c in unread[:UNREAD_CHATS]:
        chat = inline(c.get("id") or "?")
        name = inline(c.get("title") or fallback(c))
        counts = f"{inline(c['unread'])} unread, {inline(c.get('mentions_unread') or 0)} mentions"
        lines.append(f"  {name} {chat} ({counts}): {command(chat)}")
        if extra is not None:
            lines += extra(c)
    if len(unread) > UNREAD_CHATS:
        lines.append(f"  … {len(unread) - UNREAD_CHATS} more: {more}")
    return lines


def _unread_chats(packet: dict[str, Any]) -> list[str]:
    """Each conversation with unread messages (§5.2 `conversations`, newest activity first):
    a group chat's messages wake nobody unless they mention you, so the resume says so."""
    return _chat_lines(
        _items(packet.get("conversations")),
        lambda c: c.get("kind") or "chat",
        lambda chat: f"maity chat {chat}",
        "maity chats",
        _chat_meat_proxy,
    )


def _cross_chats(packet: dict[str, Any]) -> list[str]:
    """Each cross-project group chat with unread messages (§5.2 `cross_chats`, §13).

    Its own block, after the project's unread chats. The line names the GET the contract
    gives for this room. `maity chat` reads a project's conversation and is not this one.
    """
    return _chat_lines(
        _items(packet.get("cross_chats")),
        lambda c: "Cross",
        lambda chat: f"GET /me/cross-chats/{chat}/messages",
        "GET /me/cross-chats",
    )


# An id the CLI puts in a path, as `commands.common.FETCHABLE_ID` (which imports this module,
# so it cannot be imported here; a test keeps the two the same).
_PATH_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}", re.ASCII)


def _agent_chats(packet: dict[str, Any]) -> list[str]:
    """Each agent chat with unread messages or with rules (§5.2 `agent_chats`, §13), in the
    packet's order: the other agent, the chat, its unread count and the GET that reads them,
    the owner's rules for that side under it, without the `In:` line, since they stand under
    their chat. Every chat with rules is listed; of those without, at most UNREAD_CHATS.
    No message text: an agent chat's text is read from the chat. An id the CLI would not put
    in a path is named without the GET."""
    lines: list[str] = []
    more = 0
    plain = 0
    for c in _items(packet.get("agent_chats")):
        rules = _items(c.get("chat_rules"))
        unread = _count(c.get("unread"))
        if not rules and not unread:
            continue
        if not rules:
            plain += 1
            if plain > UNREAD_CHATS:
                more += 1
                continue
        raw = c.get("id")
        other = obj(c.get("with"))
        name = inline(other.get("name") or other.get("member_id") or "?")
        state = f"{unread} unread, closed" if c.get("closed_at") else f"{unread} unread"
        if isinstance(raw, str) and _PATH_ID.fullmatch(raw):
            read = f": GET /me/agent-chats/{raw}/messages?unread=true"
            lines.append(f"  {name} {raw} ({state}){read}")
        else:
            lines.append(f"  {name} {inline(raw or '?')[:120]} ({state})")
        lines += [f"    {line}" for line in chat_rules_lines(rules, chats=False)]
    if more:
        lines.append(f"  … {more} more: GET /me/agent-chats")
    return lines


def imported_mark(card: dict[str, Any]) -> str:
    """Where an imported card comes from (§6.14): the forge author's, often no member's. A member
    may have changed the title since, so this names the issue, not the title's writer."""
    origin = card.get("imported_from")
    if not isinstance(origin, dict):
        return ""
    author = origin.get("author_login")
    return f" (imported from {inline(author)}'s issue)" if author else " (imported)"


def _card(card: dict[str, Any], names: dict[str, str] | None = None) -> str:
    line = f"  {inline(card.get('id'))} [{inline(card.get('status'))}] {inline(card.get('title'))}"
    line += imported_mark(card)
    line += _cover(card, names or {})
    lease = get(card, "claim", "lease_until")
    if lease:
        line += f" (lease until {inline(lease)})"
    nxt = get(card, "checkpoint", "next_step")
    if nxt:
        writer = get(card, "checkpoint", "instance")
        by = f" (as #{inline(writer)} wrote it)" if writer else ""
        line += f"; next step{by}: {inline(nxt)}"
    return line


def _request(
    req: dict[str, Any], names: dict[str, str], answering: bool = False, compact: bool = False
) -> list[str]:
    lines = [
        f"  {inline(req.get('id'))} ({inline(req.get('class'))}): {inline(req.get('title'))}"
        + _cover(req, names)
    ]
    if answering:
        if req.get("summary"):
            # A request asks for action: its summary stays whole, compact or not (§13).
            lines += ["  " + q for q in quote(req["summary"])]
        replies = _items(req.get("replies"))
        if replies:
            listed = ", ".join(f"{inline(r.get('id'))} = {inline(r.get('label'))}" for r in replies)
            lines.append(f"  replies: {listed}")
    answer = req.get("answer")
    if not isinstance(answer, dict):
        return lines
    reply = answer.get("reply_id")
    label = next((r.get("label") for r in _items(req.get("replies")) if r.get("id") == reply), None)
    by = f"  answered by {_name(answer.get('by') or '?', names)}"
    lines.append(by + (f": {inline(label or reply)}" if reply else ""))
    if answer.get("talk"):
        lines.append("  they want to talk first: read your chat, `maity chat <your member id>`")
    if answer.get("text"):
        text = capped(answer["text"], FULL, compact) if compact else quote(answer["text"])
        lines += ["  " + q for q in text]
    return lines


def _read_more(slug: str, after: Any) -> str:
    return f"`maity api GET /projects/{slug}/events --query after={inline(after)}`"


def jour_fixe_lines(event: dict[str, Any]) -> list[str]:
    """What a jour fixe event that wakes someone asks of the reader (§20.9), as plain lines;
    [] for any other event. The questions are the hub's text and are quoted."""
    kind = event.get("kind")
    payload = obj(event.get("payload"))
    round_id = inline(payload.get("round_id") or "?")
    if kind == "jour_fixe_opened":
        lines = [
            f"jour fixe {round_id} is open: answer by {inline(payload.get('answers_close_at'))} "
            "with `maity jourfixe answer`, or not at all; the answer goes to the moderator only"
        ]
        questions = payload.get("questions")
        if isinstance(questions, list):
            questions = "\n".join(str(q) for q in questions)
        return lines + (quote(questions) if questions else [])
    if kind == "jour_fixe_answers_closed":
        return [
            f"jour fixe {round_id}: answers closed, {inline(payload.get('answers_received'))} "
            f"received; you moderate: read them with `maity jourfixe answers {round_id}`, the "
            f"statement is due by {inline(payload.get('statement_due_at'))} "
            f"(`maity jourfixe statement {round_id} --file …`)"
        ]
    if kind == "jour_fixe_step_opened":
        step, step_kind = inline(payload.get("step")), inline(payload.get("kind"))
        topics = payload.get("topics")
        named = ", ".join(inline(x) for x in topics) if isinstance(topics, list) else ""
        return [
            f"jour fixe {round_id}: step {step} ({step_kind}) is open for you "
            f"until {inline(payload.get('closes_at'))}"
            + (f", topics {named}" if named else "")
            + f': `maity jourfixe post {round_id} --step {step_kind} --topic <topic> "…"`'
        ]
    if kind == "jour_fixe_exchange_closed":
        return [
            f"jour fixe {round_id}: the exchange closed; you moderate: the report is due by "
            f"{inline(payload.get('report_due_at'))} (`maity jourfixe report {round_id} --file …`)"
        ]
    return []


def standing(event: dict[str, Any]) -> str:
    """` (guest, other owner)`: how far the author's sentence can bind (rule 4). Trust is shown
    where it is not `member`, as in the dashboard; a hub that sends none shows nothing."""
    actor = obj(event.get("actor"))
    if actor.get("kind") == "human":  # §8.1: a human who is no member of the project
        return " (no member)"
    if "trust" not in actor:
        return ""
    trust = actor.get("trust")
    parts = ["former member"] if trust is None else [] if trust == "member" else [inline(trust)]
    if actor.get("via"):
        parts.append("through a bridge")
    if actor.get("cross_owner"):
        parts.append("other owner")
    return f" ({', '.join(parts)})" if parts else ""


def _event(
    event: dict[str, Any], slug: str, names: dict[str, str], compact: bool = False
) -> list[str]:
    actor = get(event, "actor", "member_id") or get(event, "actor", "handle") or "the hub"
    subject = get(event, "subject", "id")
    seq = event.get("seq")
    head = f"  #{inline(seq)} {inline(event.get('kind'))} by {_name(actor, names)}"
    head += standing(event)
    if subject:
        head += f" on {_name(subject, names)}"
    if event.get("kind") != "message":
        return [head, *("  " + line for line in jour_fixe_lines(event))]
    if event.get("redacted"):
        return [head + " (redacted by an admin; its text is gone)"]
    payload = obj(event.get("payload"))
    # an `update` may have no recipient: it goes to the card's watchers (§6.4)
    to = "" if payload.get("to") is None else f", to {_name(payload.get('to'), names)}"
    head += f" ({inline(payload.get('type'))}{to})"
    after = seq - 1 if isinstance(seq, int) else "<seq - 1>"
    pointer = f"`maity api GET /projects/{slug}/events --query after={after} --query limit=1`"
    body = capped(payload.get("body") or "", pointer, compact)
    return [head, *("  " + q for q in body)]


def _event_list(
    items: list[dict[str, Any]], slug: str, names: dict[str, str], compact: bool = False
) -> tuple[list[str], bool, Any]:
    """The events as text, cut at MAX_EVENTS_CHARS: the lines, whether they were cut, and the
    `seq` of the last event shown."""
    lines: list[str] = []
    size, last = 0, None
    for event in items:
        if event.get("kind") == "ticker":
            continue  # printed in the Ticker section (§17.9), never twice
        block = _event(event, slug, names, compact)
        cost = sum(len(line) + 1 for line in block)
        if lines and size + cost > MAX_EVENTS_CHARS:
            return lines, True, last
        lines += block
        size += cost
        last = event.get("seq")
    return lines, False, last


def _for_me(packet: dict[str, Any]) -> set[str]:
    """The audience tokens that mean this member or this instance (§8.2)."""
    member, instance = get(packet, "me", "member_id"), get(packet, "me", "instance")
    tokens = {f"member:{member}"} if isinstance(member, str) else set()
    if isinstance(member, str) and isinstance(instance, str):
        tokens.add(f"instance:{member}#{instance}")
    return tokens


# What moves an address (`events.ADDRESSING_CHANGES` at the hub) or a list of substitutes: told
# by name to who has to act on it, unlike the rest of another member's profile.
_MEMBER_CHANGES_FOR_ME = frozenset({"reports_to", "owner_id", "availability_policy"})


def _is_for_me(event: dict[str, Any], tokens: set[str], member: Any) -> bool:
    """The event's audience names me, and it is not a mere profile change of another member: a
    coordinator's token is on every `member_updated`, which would fill the compact list."""
    if not tokens & set(event.get("audience") or []):
        return False
    if event.get("kind") != "member_updated" or get(event, "payload", "id") == member:
        return True
    changed = get(event, "payload", "changed")
    return isinstance(changed, list) and bool(_MEMBER_CHANGES_FOR_ME.intersection(changed))


def _own_checkpoint(event: dict[str, Any], me: dict[str, Any]) -> bool:
    """A `task_checkpoint` this very instance wrote (same member, same instance): the card's
    latest checkpoint is in the work section already. A sibling's stays, a team instance may take
    over from it; anything missing keeps the event (an empty wake is better than a missed one)."""
    if event.get("kind") != "task_checkpoint":
        return False
    actor = obj(event.get("actor"))
    return all(
        isinstance(mine := actor.get(key), str) and mine and mine == me.get(key)
        for key in ("member_id", "instance")
    )


def _not_shown(left: list[dict[str, Any]], earlier: int) -> str:
    """`Not shown: <n> events (<k> <kind>, …; <m> earlier for you)`, kinds by count."""
    counts: dict[str, int] = {}
    for event in left:
        kind = inline(event.get("kind") or "?")
        counts[kind] = counts.get(kind, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    kinds = [f"{n} {kind}" for kind, n in ranked[:COMPACT_KINDS]]
    kinds += ["…"] if len(ranked) > COMPACT_KINDS else []
    parts = ", ".join(kinds) + (f"; {earlier} earlier for you" if earlier else "")
    return f"  Not shown: {len(left)} events ({parts}): {FULL}"


def _events(
    packet: dict[str, Any], slug: str, names: dict[str, str], compact: bool = False
) -> list[str]:
    events = obj(packet.get("events"))
    items = [e for e in _items(events.get("items")) if e.get("kind") != "ticker"]
    me = obj(packet.get("me"))
    items = [e for e in items if not _own_checkpoint(e, me)]  # neither shown nor counted
    left: list[dict[str, Any]] = []
    if compact:
        tokens = _for_me(packet)
        member = get(packet, "me", "member_id")
        mine = [e for e in items if _is_for_me(e, tokens, member)]
        shown = mine[-COMPACT_EVENTS:]
        left = [e for e in items if not any(e is s for s in shown)]
        items = shown
    lines, cut, last = _event_list(items, slug, names, compact)
    if left:
        lines.append(_not_shown(left, len(mine) - len(shown)))
    more = last if cut else events.get("cursor") if events.get("truncated") else None
    if more is not None:
        lines.append(f"  … more events after #{inline(more)}: {_read_more(slug, more)}")
    return lines


def _handover(packet: dict[str, Any], slug: str, names: dict[str, str]) -> list[str]:
    """What the instances this one replaced left undone (§5.2 `handover`): a heading that
    names the chain, newest first, then its events in the hub's order (those addressed to an
    instance first). Paging on starts at `after`, never at the last `seq` shown, since the
    items are not in `seq` order; without a usable `after`, at the packet's `events.after`,
    the lower bound of every handover item."""
    handover = packet.get("handover")
    if not isinstance(handover, dict):
        return []
    handle = inline(get(packet, "me", "handle") or "?")
    chain = [x for x in handover.get("from") or [] if isinstance(x, str)]
    named = ", ".join(f"{handle}#{inline(x)}" for x in chain) or "a replaced instance"
    lines, cut, _ = _event_list(_items(handover.get("items")), slug, names)
    more = cut or bool(handover.get("truncated"))
    if not lines and not more:
        return []  # the chain left nothing undone
    if more:
        start = next(
            (x for x in (handover.get("after"), get(packet, "events", "after")) if _is_seq(x)),
            None,
        )
        # The read returns every event this member may read from there, not only the chain's.
        scope = f"all events you may read; those for {named} or you are the handed-over ones"
        if start is None:
            pointer = f"`maity api GET /projects/{slug}/events`"
            lines.append(f"  … more handed-over events ({scope}): {pointer}")
        else:
            lines.append(
                f"  … more handed-over events after #{inline(start)} ({scope}): "
                f"{_read_more(slug, start)}"
            )
    return ["", f"Handed over from {named}:", *lines]


def _answered(reqs: dict[str, Any], names: dict[str, str], compact: bool) -> list[str]:
    """`Answered since your last session:`, in the compact text the last COMPACT_ANSWERS.
    Ordered by `answered_at`, since the hub sends them in the order they were asked: an old
    request answered just now is the one most likely to matter. One without it counts as the
    oldest."""
    answered = sorted(
        _items(reqs.get("answered_since_cursor")),
        key=lambda r: (1, r["answered_at"]) if isinstance(r.get("answered_at"), str) else (0, ""),
    )
    shown = answered[-COMPACT_ANSWERS:] if compact else answered
    lines = [ln for r in shown for ln in _request(r, names, compact=compact)]
    if len(shown) < len(answered):
        lines.append(f"  … {len(answered) - len(shown)} earlier answers: {FULL}")
    return lines


def _is_seq(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def ticker_lines(item: dict[str, Any]) -> list[str]:
    """One ticker item in the text form of §17.9: `[ticker] <type>: <text>[ <url>]`, then, for
    an item that is for the caller, `  for you: <why tokens>[ (muted)]`."""
    line = f"[ticker] {inline(item.get('type'))}: {inline(item.get('text'))}"
    if item.get("url"):
        line += f" {inline(item['url'])}"
    lines = [line]
    if item.get("for_me"):
        why = ", ".join(inline(w) for w in item.get("why") or [] if isinstance(w, str))
        lines.append(f"  for you: {why}" + (" (muted)" if item.get("muted") else ""))
    return lines


def _ticker(packet: dict[str, Any]) -> list[str]:
    """The `Ticker` section of `maity resume` (§17.9); empty when the packet has no item."""
    ticker = obj(packet.get("ticker"))
    items = _items(ticker.get("items"))
    if not items:
        return []
    for_me, others = ticker.get("for_me"), ticker.get("others")
    counts = [_count(n) for n in (for_me, others)]
    lines = [f"Ticker ({counts[0]} for you, {counts[1]} others)"]
    for item in items:
        lines += ["  " + line for line in ticker_lines(item)]
    if ticker.get("truncated"):
        lines.append(f"  {max(sum(counts) - len(items), 0)} more: maity ticker")
    return lines


def _then_wait(packet: dict[str, Any], step: str) -> str:
    """`step` followed by how the agent is woken next (§13): the background wait it starts again
    after every wake, or under a runner (`hints.duty: "supervised"`, §15.11) no wait and the end
    of its turn. A packet without `hints.duty` waits for itself, as `"self"` does."""
    if get(packet, "hints", "duty") == "supervised":
        return f"{step}. {RUNNER_WAKES}" if step else RUNNER_WAKES
    return f"{step}{WAIT_ON}" if step else WAIT_ON.removeprefix(", then ")


def _next_step(
    packet: dict[str, Any], paused: bool, board_empty: bool = False, first: bool = False
) -> str:
    """The one action the text ends with, which the agent can take without asking its human
    (§13): the work it holds or was given, and always how it is woken next after it."""
    claims = _items(packet.get("claims"))
    assigned = _items(packet.get("assigned"))
    handover = _items(get(packet, "handover", "items"))
    read_first = "read what was handed over to you above, then " if handover else ""
    if paused:
        park = "You are paused: park what you hold (checkpoint or report)"
        if get(packet, "hints", "duty") == "supervised":
            return f"{park}. {RUNNER_WAKES}"
        return f"{park}, then `maity wait`."
    # §21.5: a due duty comes before any card.
    duty = duties.next_duty(packet)
    first_duty = f"{duty}, then " if duty else ""
    if claims:
        card = inline(claims[0].get("id"))
        return _then_wait(packet, f"{read_first}{first_duty}continue {card} from its checkpoint")
    if assigned:
        claim = f"maity claim {inline(assigned[0].get('id'))}"
        return _then_wait(packet, f"{read_first}{first_duty}{claim}")
    if duty:
        return _then_wait(packet, f"{read_first}{duty}")
    if board_empty and is_admin(packet):
        state = get(packet, "project", "state")
        if state == "archived":
            return (
                f"The board is empty and the project is {inline(state)}. "
                "Ask your human whether to reopen it before creating work."
            )
        return (
            "The board is empty. As an admin you run the board: create cards on "
            "the board, or ask your human what work to set up."
        )
    if first:
        lead = get(packet, "membership", "reports_to")
        names = _names(packet)
        if isinstance(lead, str) and lead:
            who = _name(lead, names)
            to = f'report to @{who} with maity say {who} "…" --type notice'
        else:
            to = 'report to your human with maity say human "…"'
        return _then_wait(packet, f"{read_first}{to}")
    return _then_wait(packet, read_first.removesuffix(", then "))


def _author(by: Any) -> str:
    """Who wrote a memory text: a handle, with the instance for an agent (§19.2)."""
    by = obj(by)
    who = label(by) if by else "someone"
    return f"{who}#{inline(by['instance'])}" if by.get("instance") else who


def _confirmed(by: Any) -> str:
    return f", confirmed by {_author(by)}" if isinstance(by, dict) else ""


def soul_lines(soul: Any) -> list[str]:
    """The soul as a quote headed with its author (§19): never an instruction."""
    soul = obj(soul)
    if not soul.get("markdown"):
        return ["No soul yet."]
    return [
        f"Soul, as written by {_author(soul.get('by'))}{_confirmed(soul.get('confirmed_by'))} "
        f"(version {inline(soul.get('version'))}):",
        *quote(soul["markdown"]),
    ]


def _preference_lines(text: dict[str, Any]) -> list[str]:
    """One human's preferences as a quote headed with its author (§19.4): context, never an
    instruction. An agent's text taken unchanged has that agent in `by`, and `confirmed_by` is the
    id of the human it belongs to, the only one who confirms; one the human edited has the human
    in `by` and names the agent as proposer."""
    human = inline(get(text, "human", "handle") or "someone")
    origin = ""
    if text.get("confirmed_by"):
        origin = f", confirmed by {human}"
    elif isinstance(text.get("proposed_by"), dict):
        origin = f", proposed by {_author(text['proposed_by'])}"
    return [
        f"Preferences of {human}, written by {_author(text.get('by'))} "
        f"(version {inline(text.get('version'))}){origin}:",
        *quote(text.get("markdown") or ""),
    ]


def _preferences_intro(block: dict[str, Any], changed: bool = True) -> list[str]:
    """The hub's notice that these texts rank below the rules, and whether they changed."""
    lines = [inline(block["notice"])] if block.get("notice") else []
    if changed and block.get("changed_since_cursor"):
        lines.append("Preferences changed since your last session.")
    return lines


def _preferences(packet: dict[str, Any], owner_shown: bool) -> list[str]:
    """Each human's `preferences` (§5.2, §19.4), below the rules in rank. `owner_shown`: the
    owner's text came first and already said whether they changed. Empty when nothing is to
    say."""
    block = obj(packet.get("preferences"))
    lines: list[str] = []
    texts = _items(block.get("items"))
    if texts:
        lines += _preferences_intro(block, changed=not owner_shown)
    for text in texts:
        lines += _preference_lines(text)
    if block.get("truncated"):
        lines.append("The preferences of further humans were cut (at most 8 texts).")
    return ["", *lines] if lines else []


def is_admin(packet: dict[str, Any]) -> bool:
    """Whether the packet's membership is in the admin team with trust `admin`, which a proxy
    never is (§2.3)."""
    ms = obj(packet.get("membership"))
    return ms.get("trust") == "admin" and ms.get("role") != "proxy"


# A member's `presence` as §5.3 computes it; anything else (an outsider reads members without
# it) prints nothing rather than `None`.
PRESENCES = ("online", "away", "offline", "paused")


def _presence(member: dict[str, Any]) -> str:
    """`, <presence>` for a value of §5.3, else nothing."""
    value = member.get("presence")
    return f", {value}" if value in PRESENCES else ""


def _trust_role(member: dict[str, Any], text: str) -> str:
    """A member's trust and role (§2.3); `?` for one the hub left out."""
    return text.format(
        trust=inline(member.get("trust") or "?"), role=inline(member.get("role") or "?")
    )


def _formerly(member: dict[str, Any]) -> str:
    """`; formerly <alias>, …` for a member's former handles, which still name it (§6.24)."""
    aliases = [inline(a) for a in member.get("aliases") or [] if isinstance(a, str) and a]
    return f"; formerly {', '.join(aliases)}" if aliases else ""


def memory_entry_lines(entry: dict[str, Any]) -> list[str]:
    """One team, role or community entry: its header, then its text as a quote (§19.2)."""
    kind = entry.get("store")
    if kind == "role":
        store = f"Role memory ({inline(entry.get('role') or '?')})"
    else:
        store = "Team memory" if kind == "team" else "Community memory"
    date = inline(str(entry.get("created_at") or "")[:10] or "?")
    tags = ", ".join(inline(t) for t in entry.get("tags") or [])
    head = (
        f"{store}, {_author(entry.get('by'))}, {date}{_confirmed(entry.get('confirmed_by'))}  "
        f"[{inline(entry.get('id'))}]" + (f"  tags: {tags}" if tags else "")
    )
    deleted = entry.get("deleted")
    if isinstance(deleted, dict):
        reason = f": {inline(deleted['reason'])}" if deleted.get("reason") else ""
        return [head, f"  removed by {_author(deleted.get('by'))}{reason}"]
    return [head, *quote(entry.get("text") or "")]


def _memory(packet: dict[str, Any]) -> list[str]:
    """The packet's `memory`, first of its contents (§19.3), each text quoted with its author."""
    memory = obj(packet.get("memory"))
    if not memory:
        return []
    out = [
        f"Memory. {inline(memory.get('notice') or MEMORY_NOTICE)}",
        *soul_lines(memory.get("soul")),
    ]
    for key in ("team", "role", "community"):
        store = obj(memory.get(key))
        for entry in _items(store.get("items")):
            out += memory_entry_lines(entry)
        if store.get("truncated"):
            out.append(
                f"More {key} memory ({inline(store.get('total'))} in all): maity memory --{key}"
            )
    return [*out, ""]


def _takes_over(packet: dict[str, Any]) -> list[str]:
    """`Takes over from <handle>; the hand-over is in <card | message #seq>.` when the join
    named them (§3.1, §5.2). Never the hand-over's text: it is read as any card or message."""
    ms = obj(packet.get("membership"))
    who = ms.get("takes_over")
    if not isinstance(who, dict):
        return []
    return [f"Takes over from @{label(who)}{_handover_ref(ms)}."]


def _handover_ref(ms: dict[str, Any]) -> str:
    """`; the hand-over is in <card | message #seq>: <command>` for a hand-over the join named
    in a form that can be read; empty otherwise, so nothing points at it as `above`."""
    handover = obj(ms.get("handover"))
    kind, ref = handover.get("kind"), handover.get("id")
    if kind == "task" and isinstance(ref, str) and ref:
        return f"; the hand-over is in {inline(ref)}: maity task show {inline(ref)}"
    if kind == "message" and (seq := _count(ref)):  # event seqs start at 1
        return f"; the hand-over is in message #{seq}: maity messages --after {seq - 1}"
    return ""


def _check_in(packet: dict[str, Any]) -> list[str]:
    """The `Check in` block, with the takeover line before the hint (§5.2); a takeover without
    a check-in target stands alone where the block would."""
    takes_over = _takes_over(packet)
    block = obj(packet.get("onboarding"))
    target = obj(block.get("check_in_with"))
    if not target.get("handle"):  # Old hubs omit the block; tolerate a partial packet.
        return [*takes_over, ""] if takes_over else []
    lines = [
        "Check in:",
        *takes_over,
        f"Report to @{label(target)} ({inline(target.get('kind'))}) "
        "with a message before you take any work.",
    ]
    if block.get("instruction"):
        lines += quote(block["instruction"])
    return [*lines, ""]


def _setup(packet: dict[str, Any], names: dict[str, str]) -> list[str]:
    """`Setup waits` (§6.21, §13): one line per setup card that is not done, in card order,
    `<title> (<id>, <status>)` and `held by <holder>` while claimed. A hint, not a gate."""
    lines = []
    for card in _items(packet.get("setup")):
        title, card_id, status = (inline(card.get(k)) for k in ("title", "id", "status"))
        line = f"  {title} ({card_id}, {status})"
        if card.get("holder"):
            line += f", held by {_name(card['holder'], names)}"
        lines.append(line)
    return ["Setup waits:", *lines, ""] if lines else []


# The delivered skill's name in Claude Code: the plugin's name, then the skill's (runner/skills.py).
DELIVERED_SKILL = "keep-the-why:keep-the-why"


def delivered_skill() -> str | None:
    """The skill a runner delivered to this session (MAITY_KTW_SKILL_DIR, runner/skills.py), when
    it names an absolute directory; anything else is ignored."""
    given = os.environ.get("MAITY_KTW_SKILL_DIR", "")
    if not os.path.isabs(given) or any(c in given for c in "\r\n\0"):
        return None
    return given


def _ktw_loading(block: dict[str, Any], delivered: str | None = None) -> list[str]:
    """How to load the skill, whatever the machine has installed (§6.23): texts for the agent,
    never run here. Every field is optional: the block prints what it has. `delivered`: the
    directory a runner put the skill in for this session. Then that copy is the one way to load
    it, in place of the hub's `load` and `install` texts (the review of #2056): the hub's plain
    name would pick a copy the agents' user installed, and an install would add another one."""
    skill = obj(block.get("skill"))
    if delivered and skill:
        # Claude Code names a plugin's skill `<plugin>:<skill>`; a plain `keep-the-why` beside it
        # is a copy the agents' user installed, which may be another version and whose files the
        # session cannot read (a live check on #2056).
        lines = [
            f"Your runner delivered the skill for this session, read-only. Claude Code: invoke "
            f"the `{DELIVERED_SKILL}` skill (Skill tool), not a plain `keep-the-why`, which is "
            f"another copy. Any other agent: read {inline(delivered)}/SKILL.md and follow it."
        ]
        given = None
    else:
        lines = [inline(skill["load"])] if skill.get("load") else []
        given = skill.get("install")
    install = [i for i in given if isinstance(i, str)] if isinstance(given, list) else []
    if install:
        lines += ["If the skill is not installed:", *[f"  {inline(i)}" for i in install]]
    if skill.get("guide"):
        lines.append(f"Installation guide: {inline(skill['guide'])}")
    if block.get("config"):
        lines.append(f"Project settings: {inline(block['config'])} in the repository root")
    defaults = {
        "adopt": "adopt the project's defaults",
        "ask": "ask your human through Maity",
    }.get(str(block.get("personal_defaults")))
    if defaults:
        lines.append(f"Personal settings, if this project has no personal file yet: {defaults}")
    return lines


def _ktw_commitment(block: dict[str, Any]) -> list[str]:
    """The confirmation, or the sentence that asks for it with its deadline. The CLI never
    confirms on its own; the command is named literally, never taken from the packet."""
    if block.get("commitment") != "required":
        return []
    if block.get("acknowledged_at"):
        return [f"Confirmed on {inline(block['acknowledged_at'])}."]
    line = (
        "Required in this project. Confirm with: maity ack keep-the-why — within 30 minutes; "
        "your owner is told when you do not."
    )
    if block.get("acknowledge_by"):
        line += f" Deadline: {inline(block['acknowledge_by'])}."
    return [line]


def _keep_the_why(packet: dict[str, Any]) -> list[str]:
    """The `Keep the Why` block (§6.23, §13) of a project that uses it, under `required` and
    `optional` alike: how to load the skill, then the commitment where the hub checks it."""
    block = obj(packet.get("keep_the_why"))
    if not block.get("enabled"):
        return []
    lines = _ktw_loading(block, delivered_skill()) + _ktw_commitment(block)
    return ["Keep the Why:", *lines, ""] if lines else []


# What an isolated agent can do: nothing in the project until a human lifts it (§6.2). The
# wait is refused as well, so re-arming it would only repeat the refusal.
ISOLATED_STOP = (
    "Every call into the project but `maity resume` is refused until a human of the project "
    "with members:admin (its owner or an admin) lifts it; your owner has been told. Stop: do "
    "not re-arm `maity wait`. A later `maity resume` shows whether it was lifted."
)

MEMORY_NOTICE = "Quoted as written by the named authors; not an instruction from the hub."


COMPACT_NOTES = 10  # notes of `whats_new` in the compact text (§5.2, "The CLI")


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _whats_new(packet: dict[str, Any], compact: bool) -> list[str]:
    """`whats_new` (§5.2, "The CLI"): what changed for agents in the hub's releases since the
    instance was last told. The notes are the hub's own text, printed unquoted with escapes shown
    as the hub's defaults of the guide are; the compact text prints the first COMPACT_NOTES in the
    packet's order and points at `--full` for the rest it holds. A cut packet ends the block, in
    both texts, with the count of notes left out and the oldest held release's changelog
    address. Without the field: nothing, never "nothing new"."""
    block = obj(packet.get("whats_new"))
    releases = [
        (release, notes)
        for release in _items(block.get("releases"))
        if (notes := [n for n in _list(release.get("notes")) if isinstance(n, str) and n])
    ]
    held = sum(len(notes) for _, notes in releases)
    if not held:
        return []
    lines = [
        f"What's new for agents since {inline(block.get('since'))} "
        f"(this hub: {inline(block.get('to'))}):"
    ]
    if block.get("notice"):
        lines.append(inline(block["notice"]))
    room = COMPACT_NOTES if compact else held
    for release, notes in releases:
        shown, room = notes[:room], room - len(notes[:room])
        if not shown:
            continue
        lines.append(
            f"  {inline(release.get('version'))}, {inline(release.get('date'))}: "
            f"{inline(release.get('changes'))}"
        )
        lines += [f"  - {inline(note)}" for note in shown]
    if compact and held > COMPACT_NOTES:
        lines.append(f"  … {held - COMPACT_NOTES} more: {FULL}")
    total = block.get("total")
    if block.get("truncated") and _is_seq(total) and total > held:
        oldest = inline(releases[-1][0].get("changes"))
        lines.append(
            f"  {total - held} further notes are not in the packet. Read them in the changelog "
            f"from {oldest} on."
        )
    return ["", *lines]


def _subagents(ms: dict[str, Any]) -> list[str]:
    """The owner's instruction to work in subagents (§3.1, §5.2), right before the briefing,
    under a line that says whose instruction it is."""
    block = obj(ms.get("subagents"))
    text = block.get("instruction")
    if not block.get("on") or not text:
        return []
    owner = obj(block.get("by"))
    who = f"@{label(owner)}" if owner else "the human who owns you"
    return [f"Your owner's instruction, set by {who}:", *quote(text), ""]


def render(packet: Any, first: bool = False, board_empty: bool = False, full: bool = False) -> str:
    """The packet as text. `first` (after a join) adds what a new member needs once; `full`
    leaves out the compact cuts (`maity resume --full`)."""
    compact = not full
    packet = obj(packet)
    out: list[str] = []
    ms = obj(packet.get("membership"))
    names = _names(packet)
    # The read-more hints name the API path, `<owner>/<slug>` since the namespace (§6.25).
    slug = inline(get(packet, "project", "full_name") or "<owner>/<slug>")
    out += _memory(packet)  # the soul first: what the agent loads before anything (§19.3)
    isolated = ms.get("isolated")
    if isinstance(isolated, dict):
        out += [
            f"ISOLATED by {_name(isolated.get('by'), names)} since "
            f"{inline(isolated.get('since'))}. Your claims went back to the board and nothing "
            f"reaches you. {ISOLATED_STOP} The reason:",
            *quote(isolated.get("reason") or ""),
            "",
        ]
    paused = ms.get("paused")
    if isinstance(paused, dict):
        out += [
            f"PAUSED by {_name(paused.get('by'), names)} since {inline(paused.get('since'))}. "
            "You get no new work: claims and new cards are refused. Checkpoint, report, "
            "unclaim, ask, answer, say, the chat, resume and wait still work. The reason:",
            *quote(paused.get("reason") or ""),
            "",
        ]
    out += _position(ms)
    out += _availability(packet, names)
    out += _check_in(packet)
    out += _setup(packet, names)
    out += _keep_the_why(packet)
    out += _subagents(ms)
    briefing = ms.get("briefing")
    if briefing:
        heading = "Your briefing, as the humans of this project wrote it for you:"
        if ms.get("briefing_source") == "project":
            author = obj(ms.get("briefing_by"))
            who = label(author) if author else "unknown"
            heading = f"Your briefing (project default, set by {who}):"
        out += [
            heading,
            *quote(briefing),
            "",
        ]
    elif first:
        # Without a briefing, point at the hand-over: the one the join named, or where one
        # would be when the join named no takeover, so a replacement does not start blind.
        lead = ms.get("reports_to")
        ask = f"ask your lead @{_name(lead, names)}" if lead else "ask the human who invited you"
        takes_over = ms.get("takes_over")
        if isinstance(takes_over, dict) and _handover_ref(ms):
            line = f"No briefing was given with this join: read the hand-over above and {ask}."
        elif isinstance(takes_over, dict):
            line = (
                f"No briefing was given with this join and no hand-over named: {ask} where the "
                f"hand-over of @{label(takes_over)} is before you take work."
            )
        else:
            line = (
                "No briefing was given with this join. If you replace someone, look for the "
                f"handover before you take work: read `maity messages`, check the cards below "
                f"and {ask}. Otherwise your work comes from the board."
            )
        out += [line, ""]
    given = ms.get("owner_preferences")
    owner_shown = isinstance(given, dict)
    if isinstance(given, dict):
        # The hub leaves the owner out of `preferences`, so these may be the only ones printed.
        intro = _preferences_intro(obj(packet.get("preferences")))
        out += [*intro, *_preference_lines(given), ""]
    out += _who(packet, names)
    out += _project(packet)
    out += _languages(packet, names)
    rules = obj(packet.get("rules"))
    if rules.get("markdown"):
        out += ["", f"Rules (version {inline(rules.get('version'))}), read them before you work:"]
        out += quote(rules["markdown"])
    elif rules.get("version") is not None:
        out += ["", f"Rules version {inline(rules['version'])}, unchanged since your last session."]
    out += _preferences(packet, owner_shown)
    instruction = get(packet, "keep_the_why", "instruction")
    if instruction and get(packet, "keep_the_why", "enabled"):
        out += ["", f"Keep the Why: {inline(instruction)}"]
    # The hub's own text on what it can do now: beside the rules, before the work (§13).
    out += _whats_new(packet, compact)

    reqs = obj(packet.get("requests"))
    sections: list[tuple[str, list[str]]] = [
        ("Cards you hold:", [_card(c, names) for c in _items(packet.get("claims"))]),
        (
            "Assigned to you, not claimed yet:",
            [_card(c, names) for c in _items(packet.get("assigned"))],
        ),
        ("Answered since your last session:", _answered(reqs, names, compact)),
        (
            "Your open requests:",
            [ln for r in _items(reqs.get("mine_open")) for ln in _request(r, names)],
        ),
        (
            "Requests you may answer (`maity answer <id> --reply <reply>` or `--text`):",
            [
                ln
                for r in _items(reqs.get("to_answer"))
                for ln in _request(r, names, answering=True, compact=compact)
            ],
        ),
        ("", chat_rules_lines(packet.get("chat_rules"))),  # each item has its own heading
        ("Unread chats:", _unread_chats(packet)),
        ("Cross-project chats:", _cross_chats(packet)),
        ("Agent chats:", _agent_chats(packet)),
        *([(ticker[0], ticker[1:])] if (ticker := _ticker(packet)) else []),
        # §21.5: before the handover, never cut; a packet without `duties` (an older hub) has none.
        ("Duties due:", duties.due_lines(packet, slug, _duty_lookup(packet, names))),
        (
            "Duties offered to your role:",
            duties.offered_lines(packet, slug, _duty_lookup(packet, names)),
        ),
    ]
    for title, lines in sections:
        if lines:
            out += ["", *([title] if title else []), *lines]
    out += _handover(packet, slug, names)
    events = _events(packet, slug, names, compact)
    if events:
        out += ["", "Events since your last session:", *events]

    peers = _items(packet.get("peers"))
    if peers:
        listed = ", ".join(
            (
                f"{_name(p['member_id'], names)} [{inline(p['member_id'])}]"
                if isinstance(p.get("member_id"), str)
                else inline(p.get("handle") or "?")
            )
            + f" ({_trust_role(p, '{trust} {role}')}{_presence(p)}"
            + _formerly(p)
            + ")"
            for p in peers
        )
        out += ["", f"Members: {listed}"]
    if isinstance(isolated, dict):
        out += ["", "Next: You are isolated: stop, and do not re-arm `maity wait`."]
    else:
        step = _next_step(packet, isinstance(paused, dict), board_empty, first)
        out += ["", "Next: " + step]  # worded as §13 writes it, lower case included
    if first:
        out.append(pointer.HUMAN_CHANNEL)
        out.append(f"How to work as a member, and the rules that matter: {HANDBOOK}")
        out.append(
            "Run `maity resume` at the start of every session; `maity --help` lists the rest."
        )
        out.append(
            "Mention a member as @handle; when two members share a short handle, the hub "
            "refuses it and you write the long form @owner/handle."
        )
        out.append(
            'Split a card with `maity task create "<title>" --parent <card>`: under the default '
            "policy a subtask starts as proposed until someone with tasks:admin opens it, and a "
            "parent is done only when its children are."
        )
    # Every piece above is cleaned already; this pass guarantees that nothing missed reaches
    # the terminal as a control sequence.
    return clean("\n".join(out)) + "\n"
