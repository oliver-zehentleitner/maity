"""Events as the API shows them (docs/api.md §8), each as its reader may read it."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import (
    access,
    agent_owners,
    events,
    mentions,
    moderation,
    public_cards,
    public_snapshot,
    restricted,
    review_lists,
    ticker_read,
)
from maity_hub import tables as t
from maity_hub.board import notes
from maity_hub.clock import ts
from maity_hub.deleted_accounts import deleted, deleted_person, shape_deleted
from maity_hub.group_chats import reason_readers as group_reason_readers
from maity_hub.instances import instances_of
from maity_hub.principals import principal_ids
from maity_hub.scopes import OUTSIDE


def sees_reasons(reader: Any) -> bool:
    """A redaction's reason reaches the human owners and admins (§8.5); the redactor
    reads its own reason in any case."""
    return reader is not None and reader.kind == "human" and reader.trust in ("owner", "admin")


def sees_chat_reasons(reader: Any, group_readers: set[str] | None = None) -> bool:
    """A chat message's redaction reason (§8.5): a direct chat's human party sees it, an
    agent never does. In a group chat, `group_readers` names the humans it reaches
    (`group_chats.reason_readers`): an owner reading along is a human but not one."""
    if reader is None or reader.kind != "human":
        return False
    return group_readers is None or reader.principal_id in group_readers


def without_reason(row: Any, reader: Any, group_readers: set[str] | None = None) -> Any:
    """`row.payload` as `reader` sees it: the reason of a redaction (the `event_redacted`
    notice and the tombstone it leaves) is null for everyone it is not for (§8.5).
    Every other event's `reason` is untouched."""
    payload = row.payload
    if isinstance(payload, dict) and not row.redacted:
        # A redacted card field copied into an event (`task.title` of `mentioned`,
        # `note_added`, `note_edited`, §20.8) shows its reason as the card's history does.
        payload = _task_copy_for(payload, reader)
    if row.kind in ("note_added", "note_edited") and isinstance(payload, dict) and not row.redacted:
        # A redacted note's tombstone sits inside the event that carried it (§6.16).
        note = payload.get("note")
        body = note.get("body") if isinstance(note, dict) else None
        if isinstance(note, dict) and isinstance(body, dict) and body.get("redacted"):
            return {**payload, "note": {**note, "body": notes.tombstone_for(body, reader)}}
        return payload
    task_event = row.kind in ("task_created", "task_updated")
    if task_event and isinstance(payload, dict) and not row.redacted:
        # A redacted history entry's tombstone sits in the field values of the event its
        # write emitted (§6.15).
        return _field_tombstones_for(payload, reader)
    redaction = row.kind == "event_redacted" or row.redacted
    if not redaction or not isinstance(payload, dict):
        return payload
    chat = row.conversation_id is not None
    if sees_chat_reasons(reader, group_readers) if chat else sees_reasons(reader):
        return payload
    if reader is not None and row.kind == "event_redacted" and row.actor_membership == reader.id:
        return payload  # the redactor's own notice
    if reader is not None and row.redacted and payload.get("by") == reader.principal_id:
        return payload  # the redactor's own tombstone
    return {**payload, "reason": None}  # no reader known: hidden, never shown by default


def is_tombstone(value: Any) -> bool:
    """A redaction's tombstone (§8.5): `redacted: true` with who and when, so a field whose
    value happens to be a dict is never taken for one."""
    return (
        isinstance(value, dict)
        and value.get("redacted") is True
        and "by" in value
        and "at" in value
    )


def _field_tombstones_for(payload: dict[str, Any], reader: Any) -> dict[str, Any]:
    """A task event's field values with each tombstone's reason as `reader` may read it."""
    if not any(is_tombstone(v) for v in payload.values()):
        return payload
    return {k: notes.tombstone_for(v, reader) if is_tombstone(v) else v for k, v in payload.items()}


def _task_copy_for(payload: dict[str, Any], reader: Any) -> dict[str, Any]:
    """An event's copy of a card (`task`) with each redacted field's reason as `reader` may
    read it."""
    task = payload.get("task")
    if not isinstance(task, dict) or not any(is_tombstone(v) for v in task.values()):
        return payload
    return {**payload, "task": _field_tombstones_for(task, reader)}


def _standing_of(conn: Connection, events: Sequence[Any], reader: Any) -> dict[int, dict[str, Any]]:
    """Per event `seq`, what a sentence of its actor can bind this reader to (docs/agents.md
    rule 4, §8.1): `trust` and `role` today, null once it left, and whether it answers to another
    owner than the reader. Only for a member, who reads all of it in the member list anyway. A
    bridge's call counts as the hub ran it (§2.3): its trust capped as in `Membership.trust`, and
    the bridge's owner counts too, since the text is the bridge's."""
    wanted = {e.actor_membership for e in events if e.actor_membership is not None}
    if getattr(reader, "trust", None) is None or not wanted:  # nobody, or an `Outsider` (§9.2)
        return {}
    m = t.membership.c
    rows = conn.execute(
        select(m.id, m.agent_id, m.human_id, m.trust, m.role, m.active, t.agent_profile.c.owner_id)
        .select_from(t.membership.outerjoin(t.agent_profile, t.agent_profile.c.id == m.agent_id))
        .where(m.id.in_({*wanted, reader.id}))
    ).all()
    members = {r.id: r for r in rows}
    owners = {r.id: r.owner_id if r.agent_id is not None else r.human_id for r in rows}
    mine = owners.get(reader.id)
    bridges = {e.actor_bridge["member_id"] for e in events if e.actor_bridge}
    # In chunks of 500 by design (one statement up to 500 ids): under bind-parameter limits.
    bridge_owners = agent_owners.owners_of(conn, bridges)
    found: dict[int, dict[str, Any]] = {}
    for event in events:
        row = members.get(event.actor_membership)
        if row is None:
            continue
        trust = row.trust if row.active else None
        cross = owners[row.id] != mine
        if event.actor_bridge:
            trust = "member" if trust in ("owner", "admin") else trust
            cross = cross or bridge_owners.get(event.actor_bridge["member_id"]) != mine
        found[event.seq] = {
            "trust": trust,
            "role": row.role if row.active else None,
            "cross_owner": cross,
        }
    return found


def event_views(conn: Connection, rows: Sequence[Any], reader: Any = None) -> list[dict[str, Any]]:
    """Events as §8.1 shows them, with one query for the actors. `reader` (a
    `Membership`) is the member the views are for; without one a redaction's reason is
    hidden, so a caller that forgets to pass it shows less, never more."""
    actors = principal_ids(conn, (r.actor_membership for r in rows))
    instance_of = instances_of(
        conn, (r.actor_credential_id for r in rows if r.actor_membership is not None)
    )
    human_ids = {r.actor_human_id for r in rows if r.actor_human_id is not None}
    human_rows = (
        {
            h.id: h
            for h in conn.execute(
                select(t.human.c.id, t.human.c.handle, t.human.c.deleted_at).where(
                    t.human.c.id.in_(human_ids)
                )
            )
        }
        if human_ids
        else {}
    )
    agent_ids = {r.actor_agent_id for r in rows if getattr(r, "actor_agent_id", None)}
    agent_rows = {}
    if agent_ids:
        owner = t.human.alias("agent_owner")
        agent_rows = {
            r.id: r
            for r in conn.execute(
                select(
                    t.agent_profile.c.id,
                    t.agent_profile.c.handle,
                    owner.c.handle.label("owner_handle"),
                )
                .join(owner, owner.c.id == t.agent_profile.c.owner_id)
                .where(t.agent_profile.c.id.in_(agent_ids))
            ).all()
        }
    runner_ids = {r.actor_runner_id for r in rows if r.actor_runner_id is not None}
    runner_names = (
        dict(
            conn.execute(
                select(t.runner.c.id, t.runner.c.name).where(t.runner.c.id.in_(runner_ids))
            ).all()
        )
        if runner_ids
        else {}
    )
    reason_readers = group_reason_readers(
        conn,
        {
            r.conversation_id
            for r in rows
            if r.conversation_id and (r.redacted or r.kind == "event_redacted")
        },
    )
    decided = ticker_read.details(conn, rows)
    notices = ticker_read.ticker_subjects(conn, rows)
    standing = _standing_of(conn, rows, reader)
    restricted_reads = _RestrictedReads(conn, reader)
    reads_lists = review_lists.reads_lists(reader)
    views = []
    for row in rows:
        actor: dict[str, Any] | None = None
        if row.actor_membership is not None:
            actor = {
                "kind": "member",
                "member_id": actors[row.actor_membership],
                # Through a bridge the served agent has no instance; `via` names the bridge's.
                "instance": (
                    None if row.actor_bridge else instance_of.get(row.actor_credential_id or "")
                ),
                "session_id": row.actor_session_id,
                "harness": row.actor_harness,
                "model": row.actor_model,
            }
            if row.actor_bridge:  # made by a bridge for the member (§2.3)
                actor["via"] = row.actor_bridge
            actor.update(standing.get(row.seq, {}))
        elif row.actor_human_id is not None:  # §8.1
            who = human_rows.get(row.actor_human_id)
            actor = {
                "kind": "human",
                "id": row.actor_human_id,
                "handle": who.handle if who is not None else None,
                "via": row.actor_via,
            }
            if who is not None and deleted(who):
                actor.update(deleted_person())
        elif getattr(row, "actor_agent_id", None) is not None:  # §8.1, §9.5
            who = agent_rows.get(row.actor_agent_id)
            actor = {
                "kind": "agent",
                "id": row.actor_agent_id,
                "handle": who.handle if who is not None else None,
                "name": (
                    mentions.global_name(who.owner_handle, who.handle) if who is not None else None
                ),
                "instance": row.actor_instance,
            }
        elif row.actor_report_id is not None:  # §16.8: the admin is named in the report only
            actor = {"kind": "moderation", "report_id": row.actor_report_id}
        elif row.actor_runner_id is not None:  # §15.10
            actor = {
                "kind": "runner",
                "id": row.actor_runner_id,
                "name": runner_names.get(row.actor_runner_id),
                "credential_id": row.actor_credential_id,
                "session_id": row.actor_session_id,
                "via": row.actor_via,
            }
        payload = without_reason(row, reader, reason_readers.get(row.conversation_id or ""))
        if row.kind == "project_updated":
            payload = shaped_restricted(row, payload, restricted_reads)
        elif row.kind == "policy_changed" and not row.redacted:
            payload = shaped_review_lists(conn, payload, reads_lists)
        audience = row.audience
        if row.kind == "event_redacted" and row.subject_id in notices:
            audience = ticker_read.shaped_audience(audience, reader)  # like the item it removed
        as_page = row.kind == "ticker" and getattr(reader, "trust", None) == OUTSIDE
        if as_page:
            # As the project's page shows it, no more (§17.5, §16.9): no actor, no audience
            # but `all`, no `wakes`, no paths, reasons or request.
            actor = None
            audience = ["all"]
            if not row.redacted:
                payload = public_snapshot.entry_of(conn, row.payload or {})
        elif row.kind == "ticker":
            # Shaped per reader on every path that returns it (§17.5), its tombstone too.
            if row.redacted:
                audience = ticker_read.shaped_audience(audience, reader)
            else:
                payload, audience = ticker_read.shaped(
                    payload, audience, reader, decided.get(row.seq)
                )
        views.append(
            {
                "seq": row.seq,
                "kind": row.kind,
                "at": ts(row.at),
                "actor": actor,
                "subject": (
                    {"type": row.subject_type, "id": row.subject_id} if row.subject_type else None
                ),
                "audience": audience,
                **({} if as_page else _wakes(row, reader)),
                "payload": payload,
                "redacted": row.redacted,
            }
        )
    # A deleted account in a stored payload is shown as one, for every reader (§2.9).
    for view, payload in zip(
        views, shape_deleted(conn, [v["payload"] for v in views]), strict=True
    ):
        view["payload"] = payload
    held = moderation.holds_of(
        conn, "message", [f"{r.project_id}/{r.seq}" for r in rows if r.kind == "message"]
    )
    for row, view in zip(rows, views, strict=True):
        found = held.get(f"{row.project_id}/{row.seq}") if row.kind == "message" else None
        if found is not None:  # only while a hold stands on the message (§16.8)
            view["moderation"] = found
    if access.reads_from_outside(reader):
        # Project the saved edges at read time, the same way as the card itself. A partial
        # update keeps only fields present in that event; the event's stored body stays intact.
        cards = [
            {**view["payload"], "id": events.event_card(row), "_seq": row.seq}
            for row, view in zip(rows, views, strict=True)
            if row.kind in events.OUTSIDE_CARD_KINDS
        ]
        projected = {card["_seq"]: card for card in public_cards.outside_views(conn, cards)}
        kept = []
        for row, view in zip(rows, views, strict=True):
            if row.kind in events.OUTSIDE_CARD_KINDS:
                projected_card = projected.get(row.seq)
                if projected_card is None:
                    continue
                payload = dict(view["payload"])
                # A report and its observation as the card's view shows them (§2.3, §6.6).
                for key in (
                    *public_cards.EDGE_FIELDS,
                    "children",
                    "release",
                    "parent",
                    "report",
                    "observed",
                    "mismatch",
                ):
                    if key in payload:
                        payload[key] = projected_card[key]
                view["payload"] = payload
            kept.append(view)
        return kept
    return views


class _RestrictedReads:
    """How one reader reads `settings.restricted_access` in `project_updated` (§6.1 "Reading
    the setting"), decided once per batch and only when a batch holds such an event."""

    def __init__(self, conn: Connection, reader: Any) -> None:
        self.conn, self.reader = conn, reader
        self._full: bool | None = None

    def shape(self, value: Any) -> Any:
        project = getattr(self.reader, "project", None)
        if project is None:
            return restricted.announced(self.conn, None, value, None, False)
        if self._full is None:
            self._full = restricted.reads_members(self.conn, project, self.reader)
        return restricted.announced(self.conn, project, value, self.reader, self._full)


def shaped_restricted(row: Any, payload: Any, reads: _RestrictedReads) -> Any:
    """A `project_updated` naming `settings.restricted_access`, served per reader at read: the
    stored `{mode, members}` or `{mode, included}` (§6.1)."""
    fields = (payload or {}).get("fields") if isinstance(payload, dict) else None
    if not isinstance(fields, dict) or "settings.restricted_access" not in fields:
        return payload
    value = reads.shape(fields["settings.restricted_access"])
    return {**payload, "fields": {**fields, "settings.restricted_access": value}}


def shaped_review_lists(conn: Connection, payload: Any, full: bool) -> Any:
    """A `policy_changed` served per reader at read (§6.1, §6.35 "Who reads the lists"): the
    stored payload keeps the lists' ids, `old` and `new` show them as `review_lists.served`
    does, and where they differ on either list the `reason`, which may name a person, is
    `null` for a reader of counts. A payload without the lists (a role change, or one stored
    before them) is returned as it is."""
    if not isinstance(payload, dict):
        return payload
    old, new = payload.get("old"), payload.get("new")
    if not isinstance(old, dict) or not isinstance(new, dict):
        return payload
    shaped = {
        **payload,
        "old": review_lists.served(conn, old, full),
        "new": review_lists.served(conn, new, full),
    }
    if not full and review_lists.lists_differ(old, new):
        shaped["reason"] = None
    return shaped


def _wakes(row: Any, reader: Any = None) -> dict[str, Any]:
    """The instances a team's wake rule chose, as addresses; absent when no team's rule
    narrowed the event (§8.2). Where the audience holds a watch's token, or a restricted text's
    (`restricted:`), only the reader's own entries: the others would tell who watches the card,
    or who is in the set (§6.4)."""
    if row.wakes is None:
        return {}
    chosen = row.wakes
    if any(
        isinstance(token, str) and token.startswith(("watchers:", "restricted:"))
        for token in row.audience or []
    ):
        own = getattr(reader, "principal_id", None)
        chosen = {member: ids for member, ids in chosen.items() if member == own}
        if not chosen:
            return {}
    return {"wakes": [f"{member}#{instance}" for member, ids in chosen.items() for instance in ids]}
