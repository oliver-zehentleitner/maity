"""The change ticker (docs/api.md §17): an item is an event of kind `ticker`.

Writing an item computes its audience once (§17.3), applies the members' follow and
mute (§17.8), checks its dedupe key (§17.7) and emits it. Reading shapes it per
reader (§17.5): a `decision` only to who may read its request now, `detail` added,
`reasons` and `audience` reduced for everyone but the human owners and admins. The
listing (§17.9) is the compact form of the same events.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, insert, or_, select, update

from maity_hub import cards, clock, events
from maity_hub import tables as t
from maity_hub.scopes import OUTSIDE, tokens_of
from maity_hub.ticker_read import RequestReader, reason_of
from maity_hub.views import event_views

log = logging.getLogger(__name__)

# The item types (§17.1); the listing filters by every one of them (§17.9).
TYPES = ("merge", "decision", "deploy", "release", "jour_fixe", "rename", "note")
# `contract` is a merge with `contract` set, as a filter and in a subscription (§17.8).
FILTER_TYPES = ("contract", *TYPES)
# What follow and mute act on (§17.8): not `jour_fixe` and `rename`, whose audience is `all`
# alone, so that a subscription to them would change nothing.
SUBSCRIPTION_TYPES = ("merge", "contract", "decision", "deploy", "release", "note")
TEXT_MAX = 280
ENVIRONMENT_MAX = 64  # a deploy's environment, by hand or from the forge (§17.6)
SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")  # SHA-1, or SHA-256 repositories
DECISION_CLASSES = ("decision", "consent", "contract")


def settings(project: Any) -> dict[str, Any]:
    """`settings.ticker` with its defaults (§17.3): off until a human switches it on."""
    given = (project.settings or {}).get("ticker") or {}
    return {
        "enabled": bool(given.get("enabled", False)),
        "contract_files": list(given.get("contract_files", [])),
        "contract_implementers": dict(given.get("contract_implementers", {})),
    }


def _forge_quoted(title: str) -> str:
    """A title from the forge, often no member's text, in quotes it can't end: `"` and `\\`
    escaped. Who wrote it goes after it without an `@`, as it is no mention."""
    escaped = title.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _card_title(card: Any) -> str:
    """A card's title in a ticker text: an imported one (§6.14) as the forge's, quoted."""
    origin = card.imported_from
    if not isinstance(origin, dict):
        return str(card.title)
    login = origin.get("author_login")
    return f"{_forge_quoted(card.title)} ({login}'s issue)" if login else _forge_quoted(card.title)


def cut(text: str) -> str:
    """At most 280 code points, a composed text cut with `…` (§17.2)."""
    points = list(text)
    return text if len(points) <= TEXT_MAX else "".join(points[: TEXT_MAX - 1]) + "…"


# --- who is in a project --------------------------------------------------------------


@dataclass(frozen=True)
class Member:
    membership_id: int
    principal: str
    trust: str
    role: str
    role_base: str  # the built-in role whose scopes `role` has (§2.3)
    kind: str  # human, agent
    areas: tuple[str, ...]
    # An expert's declared sources (§2.3 "The expert", §17.3); empty for everyone else.
    expert_sources: tuple[str, ...] = ()


def members(conn: Connection, project_id: str) -> list[Member]:
    rows = conn.execute(
        select(t.membership)
        .where(t.membership.c.project_id == project_id, t.membership.c.active.is_(True))
        .order_by(t.membership.c.id)
    ).all()
    return [
        Member(
            r.id,
            r.agent_id or r.human_id,
            r.trust,
            r.role,
            r.role_base,
            "agent" if r.agent_id else "human",
            tuple(r.areas or ()),
            tuple(r.expert_sources or ()) if r.role == "expert" else (),
        )
        for r in rows
    ]


def contains(area: str, path: str) -> bool:
    """An area is a path prefix (§6.2); `/` contains every path. `hub` and `hub/` name the
    same directory."""
    if area == "/":
        return True
    bare = area.rstrip("/")
    return path == bare or path.rstrip("/") == bare or path.startswith(bare + "/")


def owns_areas(m: Member) -> bool:
    """Whether `m` counts as an area's owner: a steward never does, as area routing skips it
    (§2.3 "The steward", §6.2). Its own `steward` reason reaches it on every merge, and an area
    it holds must not hide the owner of the wider area around it (A2692 P2-2)."""
    return m.role != "steward"


def area_owner(people: Sequence[Member], path: str) -> tuple[Member, str] | None:
    """The member owning the narrowest area that contains `path`, `/` last (§6.2), among
    the members that own areas (`owns_areas`)."""
    best: tuple[Member, str] | None = None
    for m in people:
        if not owns_areas(m):
            continue
        for area in m.areas:
            if not contains(area, path):
                continue
            depth = -1 if area == "/" else len(area)
            if best is None or depth > (-1 if best[1] == "/" else len(best[1])):
                best = (m, area)
    return best


def resolve(people: Sequence[Member], token: str) -> list[Member]:
    """`member:<id>`, `role:<role>`, `trust:<trust>`, `area:<path>` (§17.6); nobody for
    what names nobody."""
    kind, _, value = token.partition(":")
    if kind == "member":
        return [m for m in people if m.principal == value]
    if kind in ("role", "trust"):
        return [m for m in people if token in tokens_of(m.trust, m.role, m.role_base)]
    if kind == "area":
        owner = area_owner(people, value)
        return [owner[0]] if owner else []
    return []


# --- the audience -----------------------------------------------------------------------


@dataclass
class Entry:
    why: list[str] = field(default_factory=list)
    wake: bool = True
    muted: bool = False
    holding: set[str] = field(default_factory=set)  # the instances holding its cards


def _holding_instances(entry: Entry) -> dict[str, list[str]]:
    """`instances` when the member is here only for cards it holds: the card's instance is
    the one to wake (§17.3); any other reason is the member's, and wakes it by its rule."""
    if entry.holding and all(why.startswith("card_holder:") for why in entry.why):
        return {"instances": sorted(entry.holding)}
    return {}


class Audience:
    """Members by principal, each with its reasons, in the order they were added."""

    def __init__(self) -> None:
        self.entries: dict[str, Entry] = {}

    def add(self, principal: str, why: str) -> None:
        entry = self.entries.setdefault(principal, Entry())
        if why not in entry.why:
            entry.why.append(why)

    def __contains__(self, principal: object) -> bool:
        return principal in self.entries


EMPTY_LISTS: dict[str, list[str]] = {"areas": [], "types": []}


def subscription_of(conn: Connection, membership_id: int) -> dict[str, Any]:
    row = conn.execute(
        select(t.ticker_subscription).where(t.ticker_subscription.c.membership_id == membership_id)
    ).first()
    if row is None:
        return {"follow": dict(EMPTY_LISTS), "mute": dict(EMPTY_LISTS), "updated_at": None}
    return {"follow": row.follow, "mute": row.mute, "updated_at": row.updated_at}


def _subscriptions(conn: Connection, ids: Iterable[int]) -> dict[int, Any]:
    wanted = list(ids)
    if not wanted:
        return {}
    rows = conn.execute(
        select(t.ticker_subscription).where(t.ticker_subscription.c.membership_id.in_(wanted))
    ).all()
    return {r.membership_id: r for r in rows}


def _matches(
    lists: dict[str, list[str]], kind: str, contract: bool, places: Sequence[str]
) -> list[str]:
    """The follow or mute values an item matches: by type (`contract` for a merge with
    `contract`) and by area (an item's paths or areas under the value, §17.8)."""
    found = []
    for value in lists.get("types", []):
        if value == kind or (value == "contract" and kind == "merge" and contract):
            found.append(f"follow:type:{value}")
    for value in lists.get("areas", []):
        if any(contains(value, p) for p in places):
            found.append(f"follow:{value}")
    return found


def apply_subscriptions(
    conn: Connection,
    people: Sequence[Member],
    audience: Audience,
    kind: str,
    contract: bool,
    places: Sequence[str],
    *,
    protected: frozenset[str] = frozenset(),
    may_read: Callable[[Member], bool] | None = None,
) -> None:
    """§17.3 then §17.8: followers are added (`follow:<area>`, `follow:type:<type>`); a mute
    removes a member, or, where a follow also matched, leaves it listed with `muted` and no
    wake. A decision is followed only by who may read its request, and its asker, the
    member asked for and the card's holder cannot mute it away (`protected`)."""
    subs = _subscriptions(conn, (m.membership_id for m in people))
    for m in people:
        sub = subs.get(m.membership_id)
        if sub is None:
            continue
        follows = _matches(sub.follow, kind, contract, places)
        if kind == "decision" and may_read is not None and not may_read(m):
            follows = []
        computed = m.principal in audience
        for why in follows:
            audience.add(m.principal, why)
        if follows and kind == "decision" and not computed:
            # A decision wakes only its computed audience; its followers list it (§17.5).
            audience.entries[m.principal].wake = False
        mutes = _matches(sub.mute, kind, contract, places)
        if not mutes or m.principal not in audience or m.principal in protected:
            continue
        if follows:
            entry = audience.entries[m.principal]
            entry.muted, entry.wake = True, False
        else:
            del audience.entries[m.principal]


# --- writing -----------------------------------------------------------------------------


def existing(conn: Connection, project_id: str, key: str) -> int | None:
    seq = conn.execute(
        select(t.ticker_dedupe.c.seq).where(
            t.ticker_dedupe.c.project_id == project_id, t.ticker_dedupe.c.dedupe_key == key
        )
    ).scalar()
    return int(seq) if seq is not None else None


def write(
    conn: Connection,
    project_id: str,
    *,
    kind: str,
    text: str,
    url: str | None,
    audience: Audience,
    origin: str,
    delivery: str | None = None,
    actor: events.Actor | None = None,
    actor_principal: str | None = None,
    subject: tuple[str, str] | None = None,
    dedupe_key: str | None = None,
    readers: Sequence[str] = (),
    broadcast: bool = True,
    facts: dict[str, Any] | None = None,
    held: Sequence[str] = (),
    people: Sequence[Member] | None = None,
) -> int | None:
    """Emit one item; `None` when its dedupe key is taken (the first item stands, §17.7).

    `broadcast` puts `all` in the audience (every type but a decision, §17.12);
    `readers` are further members who may read it without a reason (a decision's
    request readers). Only members with a waking reason get a `member:` token beside
    `all`; the actor is never woken by its own item. `held` stays `[]`: no item holds an
    agent any more (§17.6); items written while manual posts still held keep their
    `held:<id>` tokens, which keep `all` from reaching those agents. `people` is the project's
    active members as the caller has just read them; without it they are read here, and only
    when the audience names anyone."""
    events.lock_project(conn, project_id)
    if dedupe_key is not None and existing(conn, project_id, dedupe_key) is not None:
        return None
    # The hub wakes no human (§17.10): for a human the item is "for me", never a wake.
    if people is None and (audience.entries or readers):
        people = members(conn, project_id)
    # An agent with trust `outside` reads an item only as the project's page shows it, and is
    # never named or woken by one (§17.5): no reason, no `member:` token, its own card's merge
    # included.
    outside = {m.principal for m in people or () if m.trust == OUTSIDE}
    for principal in outside & set(audience.entries):
        del audience.entries[principal]
    readers = [p for p in readers if p not in outside]
    humans = {m.principal for m in people or () if m.kind == "human"}
    for principal, entry in audience.entries.items():
        if principal in humans:
            entry.wake = False
    tokens = ["all"] if broadcast else []
    for principal, entry in audience.entries.items():
        # Every unmuted entry is a token, woken or not: it is what names a human for
        # its notification (§18.1); a followed-and-muted member gets none (§17.8).
        if not entry.muted or not broadcast:
            tokens.append(f"member:{principal}")
    for principal in readers:
        if f"member:{principal}" not in tokens:
            tokens.append(f"member:{principal}")
    tokens.extend(f"held:{principal}" for principal in held)
    base: dict[str, Any] = {
        "merge": None,
        "request": None,
        "release": None,
        "deploy": None,
        "paths": [],
        "paths_total": 0,
        "paths_truncated": False,
        "areas": [],
        "contract": None,
        "tasks": [],
    }
    payload = {
        "held": list(held),
        "type": kind,
        "text": cut(text),
        "url": url,
        "dedupe_key": dedupe_key,
        "origin": {"via": origin, "delivery": delivery},
        **base,
        **(facts or {}),
        "reasons": [
            {
                "member_id": principal,
                "why": entry.why,
                "wake": entry.wake and principal != actor_principal,
                "muted": entry.muted,
                **_holding_instances(entry),
            }
            for principal, entry in audience.entries.items()
        ],
    }
    seq = events.emit(conn, project_id, "ticker", tokens, payload, actor=actor, subject=subject)
    if dedupe_key is not None:
        conn.execute(
            insert(t.ticker_dedupe).values(project_id=project_id, dedupe_key=dedupe_key, seq=seq)
        )
    return seq


# --- the hub's own sources: decisions and releases (§17.2) --------------------------------


def _card(conn: Connection, card_id: str | None) -> Any:
    if card_id is None:
        return None
    return conn.execute(select(t.card).where(t.card.c.id == card_id)).first()


def _principal_of(conn: Connection, membership_id: int | None) -> str | None:
    if membership_id is None:
        return None
    row = conn.execute(
        select(t.membership.c.agent_id, t.membership.c.human_id).where(
            t.membership.c.id == membership_id
        )
    ).first()
    return (row.agent_id or row.human_id) if row else None


def decision_text(card: Any, request_id: str) -> str:
    """A decision entry's text: the card's id and title as the card has them, or the request
    alone. Stored with the entry, and built again from the card as it is now wherever a
    visitor reads the entry (§16.9), so a later title edit leaves no old title on a page."""
    if card is None:
        return f"Decided: {request_id}"
    return f"Decided: {card.id} {_card_title(card)} ({request_id})"


def on_request_answered(
    conn: Connection, project: Any, request: Any, actor: events.Actor | None
) -> None:
    """A `decision`, `consent` or `contract` answered with a reply or a text, not `talk`
    (§17.2); nothing while the ticker is off."""
    answer = request.answer or {}
    if not settings(project)["enabled"] or getattr(request, "class") not in DECISION_CLASSES:
        return
    if answer.get("talk") or not (answer.get("reply_id") or answer.get("text")):
        return
    from maity_hub import inbox

    if inbox.owners_alone(conn, [request]):  # no item of an owner's round (§20.7, §20.9)
        return
    people = members(conn, project.id)
    # Exactly who reads the request on the project route (§7, §17.5); not of an owner's round,
    # as above, so `alone` is empty and no member costs a statement.
    readable = [
        m
        for m in people
        if inbox.may_read_in_project(conn, request, RequestReader.of_member(m), set())
    ]
    may = {m.principal for m in readable}
    audience = Audience()
    asker = _principal_of(conn, request.asked_by)
    on_behalf = _principal_of(conn, request.on_behalf_of)
    card = _card(conn, request.task_id)
    holder = _principal_of(conn, card.claim_holder) if card is not None else None
    assignee = _principal_of(conn, card.assigned_to) if card is not None else None
    if asker in may:
        audience.add(asker, "decision_asker")
    if on_behalf and on_behalf in may:
        audience.add(on_behalf, "decision_on_behalf_of")
    if card is not None:
        # The card's holder and its assignee, both (§17.3); "the assignee while nobody holds
        # it" is the merge rule.
        if holder in may:
            audience.add(holder, f"card_holder:{card.id}")
        if assignee in may:
            audience.add(assignee, f"card_assignee:{card.id}")
        if getattr(request, "class") == "contract":
            for watcher in (card.contract or {}).get("watchers", []):
                if watcher in may:
                    audience.add(watcher, "contract_watcher")
    protected = frozenset(p for p in (asker, on_behalf, holder) if p)
    apply_subscriptions(
        conn,
        people,
        audience,
        "decision",
        False,
        (),
        protected=protected,
        may_read=lambda m: m.principal in may,
    )
    text = decision_text(card, request.id)
    write(
        conn,
        project.id,
        kind="decision",
        text=text,
        url=None,
        audience=audience,
        origin="hub",
        actor=actor,
        actor_principal=answer.get("by"),
        subject=("request", request.id),
        dedupe_key=f"decision:{request.id}",
        readers=[m.principal for m in readable],
        broadcast=False,
        facts={
            "request": {
                "id": request.id,
                "class": getattr(request, "class"),
                "task_id": request.task_id,
            },
            "tasks": [request.task_id] if request.task_id else [],
        },
        people=people,
    )


@dataclass(frozen=True)
class ReleaseFacts:
    version: str
    key: str
    facts: dict[str, Any]


def release_facts(card: Any) -> ReleaseFacts:
    """A release item's version, dedupe key and facts, from its card: the one place both the
    manual post and `on_release_done` take them from, so the two keep deduplicating each
    other (§17.7). `release_data`'s version first, then `release_version`, else empty."""
    version = (card.release_data or {}).get("version") or card.release_version or ""
    return ReleaseFacts(
        version=version,
        key=f"release:{version}",
        facts={"release": {"task_id": card.id, "version": version}, "tasks": [card.id]},
    )


def on_release_done(
    conn: Connection, project: Any, card: Any, actor: events.Actor | None, by: str | None
) -> None:
    """A release card moved to `done` (§17.2): every active member; nothing while off."""
    if not settings(project)["enabled"] or card.kind != "release":
        return
    release = release_facts(card)
    people = members(conn, project.id)
    audience = Audience()
    for m in people:
        audience.add(m.principal, "all_members")
    apply_subscriptions(conn, people, audience, "release", False, ())
    write(
        conn,
        project.id,
        kind="release",
        text=f"Released {release.version}: {card.title}",
        url=None,
        audience=audience,
        origin="hub",
        actor=actor,
        actor_principal=by,
        subject=("task", card.id),
        dedupe_key=release.key,
        facts=release.facts,
        people=people,
    )


def write_rename(
    conn: Connection,
    project_id: str,
    old: str,
    new: str,
    actor: events.Actor | None,
    by: str | None,
) -> None:
    """`<old> is now <new>` (§17.1): a handle's rename (§6.24) or a project's rename or
    transfer (§6.25). Its audience is `all` alone, so it is listed for every member and
    wakes nobody; it is written whether the ticker is on or not, since it is no forge
    source, and has no dedupe key."""
    write(
        conn,
        project_id,
        kind="rename",
        text=f"{old} is now {new}",
        url=None,
        audience=Audience(),
        origin="hub",
        actor=actor,
        actor_principal=by,
    )


# --- the manual post's audience (§17.6) --------------------------------------------------


def manual_audience(
    conn: Connection, people: Sequence[Member], kind: str, to: Any, areas: Sequence[str]
) -> Audience:
    """`to: all` every member; a token list the members it resolves to; `computed` the
    owners of a note's areas, every member for a release (`all_members`) or a deploy;
    then the subscriptions."""
    audience = Audience()
    if to == "all":
        for m in people:
            audience.add(m.principal, "posted_to_all")
    elif isinstance(to, list):
        for token in to:
            for m in resolve(people, token):
                audience.add(m.principal, "addressed")
    elif kind == "note":
        for area in areas:
            owner = area_owner(people, area)
            if owner:
                audience.add(owner[0].principal, f"area_owner:{owner[1]}")
    elif kind == "release":
        for m in people:
            audience.add(m.principal, "all_members")
    else:  # a deploy to whom it concerns: every member (§17.6)
        for m in people:
            audience.add(m.principal, "addressed")
    apply_subscriptions(conn, people, audience, kind, False, areas)
    return audience


# --- the listing and the resume packet (§17.9) -----------------------------------------


def as_page(mine: Any) -> bool:
    """Whether `mine` reads the ticker as the project's page shows it (§17.5): an agent with
    trust `outside`. It is never "for" such a reader, whatever an item stored before names."""
    return getattr(getattr(mine, "row", None), "trust", None) == OUTSIDE


def _page_compact(view: dict[str, Any]) -> dict[str, Any]:
    """An item in the listing's form from the page's entry (`public_snapshot.entry_of`), as an
    agent with trust `outside` is served it: a merge's public areas, nothing for it, no
    contract, cards or detail (§17.5, §16.9)."""
    p = view["payload"] or {}
    merge = p.get("merge") or {}
    return {
        "id": f"tck-{view['seq']}",
        "seq": view["seq"],
        "at": view["at"],
        "type": p.get("type"),
        "text": p.get("text"),
        "url": p.get("url"),
        "actor": None,
        "subject": view["subject"],
        "areas": list(merge.get("areas") or []),
        "contract": None,
        "tasks": [],
        "for_me": False,
        "why": [],
        "muted": False,
        "detail": None,
        "redacted": view["redacted"],
    }


def _page_places(conn: Connection, row: Any) -> tuple[str | None, list[str]]:
    """An item's type and areas as the page shows them, for the filters of a reader with
    trust `outside` (§17.5): never the stored paths, contract or reasons."""
    from maity_hub import public_snapshot  # the public pages read events

    entry = public_snapshot.entry_of(conn, row.payload or {})
    return entry["type"], list((entry["merge"] or {}).get("areas") or [])


def compact(view: dict[str, Any], principal: str, *, page: bool = False) -> dict[str, Any]:
    """An item in the listing's form, with the caller's own `why` and `muted`; with `page`,
    as an agent with trust `outside` reads it (`_page_compact`)."""
    if page:
        return _page_compact(view)
    p = view["payload"] or {}
    mine = reason_of(p, principal)
    return {
        "id": f"tck-{view['seq']}",
        "seq": view["seq"],
        "at": view["at"],
        "type": p.get("type"),
        "text": p.get("text"),
        "url": p.get("url"),
        "actor": view["actor"],
        "subject": view["subject"],
        "areas": p.get("areas", []),
        "contract": p.get("contract"),
        "tasks": p.get("tasks", []),
        "for_me": mine is not None,
        "why": mine["why"] if mine else [],
        "muted": bool(mine and mine.get("muted")),
        "detail": p.get("detail"),
        "redacted": view["redacted"],
    }


def _keep(
    row: Any,
    principal: str,
    types: list[str] | None,
    area: str | None,
    for_me: bool,
    since: datetime | None,
    *,
    page: tuple[str | None, list[str]] | None = None,
) -> bool:
    """The filters, on the stored row (the reader's own reason is in it either way); with
    `page` (an item's type and areas as the page shows them), on that alone: no `contract`
    type, no paths, and nothing is "for me" (§17.5)."""
    if page is not None:
        kind, places = page
        if types is not None and kind not in types:
            return False
        if area is not None and not any(contains(area, x) for x in places):
            return False
        return not for_me and (since is None or row.at >= since)
    p = row.payload or {}
    if types is not None:
        kind = p.get("type")
        if not (kind in types or ("contract" in types and kind == "merge" and p.get("contract"))):
            return False
    if area is not None:
        places = list(p.get("areas", [])) + list(p.get("paths", []))
        if not any(contains(area, x) for x in places):
            return False
    if for_me and reason_of(p, principal) is None:
        return False
    return since is None or row.at >= since


def _readable(
    conn: Connection,
    mine: Any,
    *,
    before: int | None,
    after: int | None,
    only: Sequence[Any] = (),
    size: int = 200,
) -> Iterator[Any]:
    """The project's ticker events the caller may read, newest first below `before`, or
    oldest first above `after`, in batches of `size`. `only` narrows the events in SQL
    before the reader rules judge them; it never widens what they let through."""
    edge = before if after is None else after
    while True:
        query = select(t.event).where(
            t.event.c.project_id == mine.project.id, t.event.c.kind == "ticker", *only
        )
        if after is not None:
            query = query.where(t.event.c.seq > edge).order_by(t.event.c.seq)
        else:
            if edge is not None:
                query = query.where(t.event.c.seq < edge)
            query = query.order_by(t.event.c.seq.desc())
        batch = conn.execute(query.limit(size)).all()
        hidden = events.hidden_redactions(conn, batch, mine.row)
        # A bridge's read for the agent (`Maity-For`, §2.3) is judged as the events judge it:
        # it reads no ticker item for an agent with trust `outside` (§17.5).
        carried = bool(getattr(mine, "bridged", False))
        for row in batch:
            if events.readable_by(row, mine.row, mine.principal_id, hidden, carried=carried):
                yield row
        if len(batch) < size:
            return
        edge = batch[-1].seq


def listing(
    conn: Connection,
    mine: Any,
    *,
    types: list[str] | None = None,
    area: str | None = None,
    for_me: bool = False,
    since: datetime | None = None,
    before: int | None = None,
    after: int | None = None,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], bool]:
    """One page of the readable items matching the filters, in the listing's form, and
    whether more follow. Every filter but the reader's shape works on the stored row, so
    only the page itself is turned into views. `for=me`, `area` and `since` still scan the
    project's ticker events (hub/context/ticker.md)."""
    rows: list[Any] = []
    more = False
    page = as_page(mine)
    for row in _readable(conn, mine, before=before, after=after):
        shown = _page_places(conn, row) if page else None
        if _keep(row, mine.principal_id, types, area, for_me, since, page=shown):
            if len(rows) == limit:
                more = True
                break
            rows.append(row)
    views = event_views(conn, rows, mine)
    return [compact(v, mine.principal_id, page=page) for v in views], more


def merges(conn: Connection, mine: Any, *, named: set[int], limit: int) -> list[dict[str, Any]]:
    """The project overview's `merges` (§6.11): the newest `limit` merge items the caller may
    read, in the listing's form, leaving out a merge whose pull request number is in `named`
    (the PRs its card reports already show). Read and shaped as the listing reads them.

    Only merge items are read: `write_merge` alone writes one, always with the subject
    `pull_request`, and a redacted one (its payload a tombstone) or one in the reader's hidden
    windows is never listed, so SQL leaves those out before the reader rules judge the rest.
    The query seeks `ix_event_project_kind_subject_seq` to the pull request items in seq
    order, so the project's other ticker items add no work to it (hub/context/overview.md).
    A batch is `limit` plus the named PRs, all that is needed when every merge is readable;
    the read pages on only past merges the caller may not read, never past other items."""
    if events.is_isolated(mine.row):
        return []  # an isolated agent reads no item (§6.2): no statement for it
    only = [t.event.c.subject_type == "pull_request", t.event.c.redacted.is_(False)]
    windows = events.outside_windows(mine.row)
    if windows is not None:
        only.append(windows)
    rows: list[Any] = []
    page = as_page(mine)
    for row in _readable(conn, mine, before=None, after=None, only=only, size=limit + len(named)):
        shown = _page_places(conn, row) if page else None
        if not _keep(row, mine.principal_id, ["merge"], None, False, None, page=shown):
            continue
        if ((row.payload or {}).get("merge") or {}).get("pr") in named:
            continue
        rows.append(row)
        if len(rows) == limit:
            break
    return [compact(v, mine.principal_id, page=page) for v in event_views(conn, rows, mine)]


PACKET_ITEMS = 20


def packet(conn: Connection, mine: Any, cursor: int) -> dict[str, Any]:
    """The resume packet's `ticker`: the items after the cursor the member may read, at most
    20, those for it first, then the newest; `for_me` and `others` count every one of them."""
    mine_rows: list[Any] = []
    other_rows: list[Any] = []
    page = as_page(mine)  # nothing is for an agent with trust `outside` (§17.5)
    for row in _readable(conn, mine, before=None, after=cursor):
        named = not page and reason_of(row.payload or {}, mine.principal_id)
        (mine_rows if named else other_rows).append(row)
    chosen = [*reversed(mine_rows), *reversed(other_rows)][:PACKET_ITEMS]
    views = event_views(conn, chosen, mine)
    return {
        "items": [compact(v, mine.principal_id, page=page) for v in views],
        "for_me": len(mine_rows),
        "others": len(other_rows),
        "truncated": len(mine_rows) + len(other_rows) > PACKET_ITEMS,
    }


# --- the subscription (§17.8) ----------------------------------------------------------


def lock_subscription(conn: Connection, project_id: str, membership_id: int) -> dict[str, Any]:
    """The member's subscription, read under the project lock: two changes of the same
    member at once both land, one after the other (§17.8)."""
    events.lock_project(conn, project_id)
    return subscription_of(conn, membership_id)


def store_subscription(conn: Connection, membership_id: int, lists: dict[str, Any]) -> None:
    """Insert or update, under the lock `lock_subscription` took."""
    values = {"follow": lists["follow"], "mute": lists["mute"], "updated_at": lists["updated_at"]}
    done = conn.execute(
        update(t.ticker_subscription)
        .where(t.ticker_subscription.c.membership_id == membership_id)
        .values(**values)
    ).rowcount
    if not done:
        conn.execute(insert(t.ticker_subscription).values(membership_id=membership_id, **values))


# --- merges (§17.2–§17.4): written from what the probe observed --------------------------


# A merge the probe did not see while it happened is delivered only inside this
# window (§17.4). Exactly this old is still delivered; older is discarded.
MISSED_MERGE_MAX = timedelta(hours=1)


def missed_merge_too_old(merged_at: str, at: datetime) -> bool:
    """Whether a forge `merged_at` (RFC 3339, such as `2099-01-01T10:00:00Z`) is more
    than `MISSED_MERGE_MAX` before `at`. Exactly one hour before `at` is not too old.
    A value that is not a timestamp is not too old: the scan's other checks decide it."""
    if not isinstance(merged_at, str):
        return False
    try:
        moment = datetime.fromisoformat(merged_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    return moment < at - MISSED_MERGE_MAX


def switched_on(conn: Connection, project_id: str) -> None:
    """The ticker was switched on: the probe announces merges from this moment (§17.4)."""
    now = clock.now()
    found = conn.execute(
        select(t.ticker_source.c.project_id).where(t.ticker_source.c.project_id == project_id)
    ).first()
    fresh = {"merges_since": now, "scanned_until": None, "resume_page": None, "round_started": None}
    if found:
        conn.execute(
            update(t.ticker_source)
            .where(t.ticker_source.c.project_id == project_id)
            .values(**fresh)
        )
    else:
        conn.execute(insert(t.ticker_source).values(project_id=project_id, **fresh))


def merge_scan(conn: Connection, project_id: str) -> Any:
    """The project's `ticker_source` row, or None before the ticker was ever switched on."""
    return conn.execute(
        select(t.ticker_source).where(t.ticker_source.c.project_id == project_id)
    ).first()


def scan_done(
    conn: Connection, project_id: str, next_page: int | None, round_started: datetime
) -> None:
    """After a round: go on from `next_page` in the next one, or, the interval read to its
    end, move `scanned_until` to the moment this scan began, so later rounds stop there."""
    if next_page is not None:
        values: dict[str, Any] = {"resume_page": next_page, "round_started": round_started}
    else:
        values = {"scanned_until": round_started, "resume_page": None, "round_started": None}
    conn.execute(
        update(t.ticker_source).where(t.ticker_source.c.project_id == project_id).values(**values)
    )


def merges_since(conn: Connection, project_id: str) -> Any:
    return conn.execute(
        select(t.ticker_source.c.merges_since).where(t.ticker_source.c.project_id == project_id)
    ).scalar()


CONTRACT_CAP = 1024 * 1024  # a contract file over 1 MiB: sections unknown (§17.3)
LINKED_MAX = 20
HEADING = re.compile(r"^#{2,3} (\d+(?:\.\d+)*)\b")
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def headings(text: str) -> list[tuple[int, str]]:
    """The numbered level-two and level-three ATX headings of a contract file:
    (1-based line, section) — `## 8. Events` → `8`, `### 8.2 Kinds` → `8.2`."""
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = HEADING.match(line)
        if match:
            found.append((number, match.group(1)))
    return found


def section_at(marks: Sequence[tuple[int, str]], line: int) -> str | None:
    """The section of the nearest numbered heading at or above `line`."""
    current = None
    for number, section in marks:
        if number > line:
            break
        current = section
    return current


def changed_lines(patch: str) -> tuple[list[int], list[int]]:
    """The lines a unified diff adds (in the new file) and deletes (in the old file)."""
    added: list[int] = []
    deleted: list[int] = []
    old = new = 0
    for line in patch.splitlines():
        hunk = HUNK.match(line)
        if hunk:
            old, new = int(hunk.group(1)), int(hunk.group(2))
            continue
        if line.startswith("+"):
            added.append(new)
            new += 1
        elif line.startswith("-"):
            deleted.append(old)
            old += 1
        elif line.startswith("\\"):
            continue  # "\ No newline at end of file"
        else:
            old += 1
            new += 1
    return added, deleted


def sections(after: str, before: str | None, patch: str) -> set[str]:
    """§17.3: a changed line belongs to the nearest numbered heading above it in the file
    at the merge commit, a deleted line to the one above it at the base; a changed
    heading line to its own section."""
    added, deleted = changed_lines(patch)
    found = {s for s in (section_at(headings(after), n) for n in added) if s}
    if before is not None:
        found |= {s for s in (section_at(headings(before), n) for n in deleted) if s}
    return found


def section_key(section: str) -> tuple[int, ...]:
    return tuple(int(p) for p in section.split("."))


def implementers(mapping: dict[str, list[str]], section: str) -> list[str]:
    """The tokens for a section: the longest matching key (`8.2` before `8`), `*` when no
    key matches (§17.3)."""
    matching = [k for k in mapping if k != "*" and (section == k or section.startswith(k + "."))]
    if matching:
        return list(mapping[max(matching, key=len)])
    return list(mapping.get("*", []))


def linked_cards(conn: Connection, project_id: str, number: int, head: str | None) -> list[Any]:
    """§17.3: cards whose latest report names the pull request, cards whose latest
    checkpoint names its head branch, and release cards that list it typed; at most 20,
    oldest first. The read is narrowed in SQL to the cards that may match (a release card
    whatever its list, compared here) and to the columns the merge item reads."""
    c = t.card.c
    maybe = [cards.may_name_pr(number), c.release_data.is_not(None)]
    if head is not None:
        maybe.append(c.checkpoint["branch"].as_string() == head)
    rows = conn.execute(
        select(
            c.id,
            c.claim_holder,
            c.claim_instance,
            c.assigned_to,
            c.report,
            c.checkpoint,
            c.release_data,
        )
        .where(c.project_id == project_id, or_(*maybe))
        .order_by(c.created_at, c.id)
    ).all()
    found = []
    for card in rows:
        report_pr = cards.pr_number(card)
        branch = (card.checkpoint or {}).get("branch")
        typed = [p.get("number") for p in (card.release_data or {}).get("pull_requests_typed", [])]
        if report_pr == number or (head is not None and branch == head) or number in typed:
            found.append(card)
        if len(found) == LINKED_MAX:
            break
    return found


@dataclass
class Merge:
    """A merged pull request as the probe read it, with what it changed."""

    number: int
    title: str
    url: str | None
    merge_sha: str | None
    base: str
    merged_at: str
    author: str | None
    head: str | None
    paths: list[str]
    paths_truncated: bool
    # contract file → its sections, or None when they could not be told
    contract: dict[str, set[str] | None] = field(default_factory=dict)
    # Whether the read found the repository public, whichever source read it (§11.4).
    public: bool = False
    # How the text names it: `#<n>` a pull request, `!<n>` a GitLab merge request, since
    # `#<n>` is an issue there (§17.4.1). The dedupe key and the subject keep the number.
    sign: str = "#"


def write_merge(
    conn: Connection, project: Any, merge: Merge, delivery: str | None = None
) -> int | None:
    """The item of one merge (§17.2), its audience per §17.3; None when it was announced."""
    conf = settings(project)
    people = members(conn, project.id)
    audience = Audience()
    areas: list[str] = []
    for path in merge.paths:
        owner = area_owner(people, path)
        if owner is None:
            continue
        if owner[1] not in areas:
            areas.append(owner[1])
        if not merge.paths_truncated:
            audience.add(owner[0].principal, f"area_owner:{owner[1]}")
    if merge.paths_truncated:  # more reach, never less: every area's owner (§17.3)
        for m in people:
            if m.areas and owns_areas(m):
                audience.add(m.principal, "area_owner:*")
    for m in people:  # an expert whose declared source changed (§2.3 "The expert", §17.3)
        if not m.expert_sources:
            continue
        if merge.paths_truncated:
            audience.add(m.principal, "expert_source:*")
            continue
        for source in m.expert_sources:
            if any(contains(source, path) for path in merge.paths):
                audience.add(m.principal, f"expert_source:{source}")
    for m in people:  # every steward, whatever the merge touches (§2.3 "The steward", §17.3)
        if m.role == "steward":
            audience.add(m.principal, "steward")
    linked = linked_cards(conn, project.id, merge.number, merge.head)
    for card in linked:
        holder = _principal_of(conn, card.claim_holder)
        assignee = _principal_of(conn, card.assigned_to)
        if holder:
            audience.add(holder, f"card_holder:{card.id}")
            if card.claim_instance:
                audience.entries[holder].holding.add(card.claim_instance)
        elif assignee:
            audience.add(assignee, f"card_assignee:{card.id}")
    contract = None
    touched = [f for f in conf["contract_files"] if f in merge.contract]
    if touched:
        unknown = any(merge.contract[f] is None for f in touched)
        found: set[str] = set()
        for f in touched:
            found |= merge.contract[f] or set()
        ordered = sorted(found, key=section_key)
        contract = {"sections": ordered, "sections_unknown": unknown}
        mapping = conf["contract_implementers"]
        if unknown:
            for key, tokens in mapping.items():
                for token in tokens:
                    for m in resolve(people, token):
                        audience.add(m.principal, f"contract_implementer:{key}")
        for section in ordered:
            for token in implementers(mapping, section):
                for m in resolve(people, token):
                    audience.add(m.principal, f"contract_implementer:{section}")
        for m in people:
            if "trust:admin" in tokens_of(m.trust, m.role, m.role_base):
                audience.add(m.principal, "trust:admin")
    apply_subscriptions(
        conn, people, audience, "merge", contract is not None, [*merge.paths, *areas]
    )
    touches = ", ".join(areas) or "no area"
    title = _forge_quoted(merge.title)
    by = f" by {merge.author}" if merge.author else ""
    text = f"{merge.sign}{merge.number} {title}{by} — merged into {merge.base}; touches {touches}"
    for f in touched:
        secs = merge.contract[f]
        text += (
            f", {f} ("
            + (
                ", ".join(f"§{s}" for s in sorted(secs, key=section_key))
                if secs
                else "sections unknown"
            )
            + ")"
        )
    return write(
        conn,
        project.id,
        kind="merge",
        text=text,
        url=merge.url,
        audience=audience,
        origin="webhook" if delivery else "probe",
        delivery=delivery,
        subject=("pull_request", str(merge.number)),
        dedupe_key=f"merge:{merge.number}",
        facts={
            "merge": {
                "pr": merge.number,
                "title": merge.title,
                "merge_sha": merge.merge_sha,
                "base": merge.base,
                "merged_at": merge.merged_at,
                "author": merge.author,
                "public": merge.public,
            },
            "paths": merge.paths[:50],
            "paths_total": len(merge.paths),
            "paths_truncated": merge.paths_truncated,
            "areas": areas,
            "contract": contract,
            "tasks": [c.id for c in linked],
        },
        people=people,
    )


URL_MAX = 2048
# fullmatch; the scheme in any case of ASCII letters only, spelled out: IGNORECASE folds U+017F
# LATIN SMALL LETTER LONG S onto `s` (`http\u017f://` would pass for `https://`), and
# `re.ASCII` would also narrow `\S`, so a URL with a Unicode space (U+00A0) would pass whole.
_HTTPS = re.compile(r"[Hh][Tt][Tt][Pp][Ss]://\S+")


def https_url(value: Any) -> bool:
    """One absolute https URL of at most URL_MAX characters (§17.1): an item's `url` and a
    deploy's `log_url`, whether a forge or a manual post names it."""
    return isinstance(value, str) and len(value) <= URL_MAX and _HTTPS.fullmatch(value) is not None


def _https_or_none(value: Any) -> str | None:
    """A forge's URL as an item's `url`, or none (§17.1)."""
    return value if https_url(value) else None


def write_deploy(
    conn: Connection, project: Any, deployment: dict[str, Any], delivery: str | None
) -> int | None:
    """An automatic deploy (§17.2–§17.4): what the forge reports as a successful
    deployment, read through the probe. Listed for every member, waking no one: the
    audience is `all` alone, no reasons, subscriptions included (§17.3)."""
    environment = str(deployment["environment"])
    sha = str(deployment["sha"]).lower()
    if not 1 <= len(environment) <= ENVIRONMENT_MAX or not SHA.fullmatch(sha):
        # The forge's word, bounded like a manual post's (§17.6): nothing else is announced.
        log.warning("ticker: a deployment of %s with an unusable environment or sha", project.slug)
        return None
    log_url = _https_or_none(deployment.get("log_url"))
    return write(
        conn,
        project.id,
        kind="deploy",
        text=f"Deployed {sha[:7]} to {environment}",
        url=log_url,
        audience=Audience(),
        origin="webhook",
        delivery=delivery,
        subject=("deploy", f"{environment}@{sha}"),
        dedupe_key=f"deploy:{environment}:{sha}",
        facts={
            "deploy": {
                "environment": environment,
                "sha": sha,
                "version": None,
                "log_url": log_url,
            }
        },
    )
