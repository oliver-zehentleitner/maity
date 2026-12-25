"""How a ticker item is read (docs/api.md §17.5): who may read a decision, `detail`,
the per-reader shape, and who it wakes.

Kept apart from `ticker.py`, which writes items through `events`: `events` and
`event_views` read through these functions on every read path, so this module imports
neither of them. Who reads a decision is `inbox.may_read_in_project`, the project route's
rule; `inbox` reads `events` through `proposals`, so it is imported where it is called.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import tables as t
from maity_hub.replies import replies
from maity_hub.scopes import GOVERNANCE, has_scope

# What a bridge never calls under for the agent it serves (`access.BRIDGE_WITHHELD`, §2.3).
_BRIDGE_WITHHELD = frozenset({*GOVERNANCE, "line:lead"})


@dataclass(frozen=True)
class RequestReader:
    """A member as `inbox.may_read_in_project` decides for it (`inbox.Reader`), from a
    `ticker.Member` or a membership row: `may` is `access.Membership.may` without a proxy's
    go, which opens no read. `bridged` is a bridge's read for the agent (`events.CarriedRow`,
    `Maity-For`, §2.3), whose trust the row already holds without `owner` and `admin`."""

    id: int
    principal_id: str
    trust: str
    role: str
    role_base: str
    kind: str
    bridged: bool = False

    @classmethod
    def of_member(cls, member: Any) -> RequestReader:
        """A `ticker.Member`: an active membership as the item's writer read it."""
        return cls(
            member.membership_id,
            member.principal,
            member.trust,
            member.role,
            member.role_base,
            member.kind,
        )

    @classmethod
    def of_row(cls, row: Any) -> RequestReader:
        """A membership row, or the row a bridge reads for its agent (`bridged_read`)."""
        return cls(
            row.id,
            row.agent_id or row.human_id,
            row.trust,
            row.role,
            row.role_base,
            "agent" if row.agent_id else "human",
            bool(getattr(row, "bridged_read", False)),
        )

    def may(self, scope: str) -> bool:
        if self.bridged and scope in _BRIDGE_WITHHELD:
            return False
        return has_scope(self.trust, self.role_base, self.kind, scope)


def _decision_request(row: Any) -> str | None:
    """The request a decision item is about; from its subject, which a redaction keeps
    (the payload it replaces, §8.5)."""
    if row.kind != "ticker" or row.subject_type != "request":
        return None
    request_id: str | None = row.subject_id
    return request_id


def withheld(conn: Connection, rows: Sequence[Any], membership: Any) -> frozenset[int]:
    """The `seq`s of the decision items among `rows`, redacted ones included, that
    `membership` may not read now on the project route (`inbox.may_read_in_project`): no item
    and no placeholder for it (§17.5). A bridge's read for an agent passes the agent's row as
    the bridge reads it (`events.CarriedRow`), whose trust holds nothing `owner` and `admin`
    add and which calls under no governance scope (§2.3). One statement, whatever the batch
    holds: the requests with their rounds' `config` (`inbox.owners_round`)."""
    if membership is None:
        return frozenset()
    wanted = {r.seq: _decision_request(r) for r in rows}
    ids = {request_id for request_id in wanted.values() if request_id}
    if not ids:
        return frozenset()
    from maity_hub import inbox  # it reads `events` through `proposals`

    # The requests with the `config` of the round each was filed from, in one statement: what
    # `inbox.owners_alone` would read from the rounds afterwards.
    rounds = t.jour_fixe_round
    found = conn.execute(
        select(t.request, rounds.c.config.label("round_config"))
        .select_from(
            t.request.outerjoin(
                rounds, rounds.c.id == t.request.c.jour_fixe["round_id"].as_string()
            )
        )
        .where(t.request.c.id.in_(ids))
    ).all()
    requests = {r.id: r for r in found}
    alone = {r.id for r in found if r.jour_fixe and inbox.owners_round(r.round_config)}
    reader = RequestReader.of_row(membership)
    hidden = set()
    for seq, request_id in wanted.items():
        if request_id is None:
            continue
        request = requests.get(request_id)
        if request is None or not inbox.may_read_in_project(conn, request, reader, alone):
            hidden.add(seq)
    return frozenset(hidden)


def sees_everyones(reader: Any) -> bool:
    """Human owners and admins see every member's reasons and subscription (§17.5, §17.8)."""
    return reader is not None and reader.kind == "human" and reader.trust in ("owner", "admin")


def details(conn: Connection, rows: Sequence[Any]) -> dict[int, dict[str, Any]]:
    """`detail` of the live decision items among `rows`, read now: the request's title and
    the label of the chosen reply; `null` for an answer in words, whose text never
    appears (§17.5)."""
    wanted = {r.seq: _decision_request(r) for r in rows if not r.redacted}
    ids = {request_id for request_id in wanted.values() if request_id}
    if not ids:
        return {}
    requests = {
        r.id: r for r in conn.execute(select(t.request).where(t.request.c.id.in_(ids))).all()
    }
    found: dict[int, dict[str, Any]] = {}
    for seq, request_id in wanted.items():
        request = requests.get(request_id) if request_id else None
        if request is None:
            continue
        chosen = (request.answer or {}).get("reply_id")
        options = replies(
            getattr(request, "class"), request.options or [], action=request.action is not None
        )
        label = next((o["label"] for o in options if o["id"] == chosen), None)
        found[seq] = {"request_title": request.title, "reply_label": label}
    return found


def shaped_audience(audience: list[str], reader: Any) -> list[str]:
    """`all` and the reader's own token, for everyone but human owners and admins."""
    if sees_everyones(reader):
        return audience
    principal = reader.principal_id if reader is not None else None
    return [a for a in audience if a == "all" or a == f"member:{principal}"]


def shaped(
    payload: dict[str, Any], audience: list[str], reader: Any, detail: Any
) -> tuple[dict[str, Any], list[str]]:
    """A live ticker item's payload and audience as `reader` sees them (§17.5)."""
    out = {**payload, "detail": detail if payload.get("type") == "decision" else None}
    if sees_everyones(reader):
        return out, audience
    principal = reader.principal_id if reader is not None else None
    out["reasons"] = [r for r in payload.get("reasons", []) if r.get("member_id") == principal]
    return out, shaped_audience(audience, reader)


def reason_of(payload: dict[str, Any], principal: str) -> dict[str, Any] | None:
    found: dict[str, Any] | None = next(
        (r for r in payload.get("reasons", []) if r.get("member_id") == principal), None
    )
    return found


def wakes(row: Any, principal: str, instance: str | None = None) -> bool:
    """§17.5: `all` never wakes; a member is woken only by a reason with `wake: true`. A
    redacted item wakes no one. A member named only as a card's holder is woken at the holding
    instance (`instances`); a reader without an instance is the whole member."""
    if row.redacted:
        return False
    entry = reason_of(row.payload or {}, principal)
    if not entry or not entry.get("wake"):
        return False
    instances = entry.get("instances")
    return not instances or instance is None or instance in instances


def ticker_subjects(conn: Connection, rows: Sequence[Any]) -> set[str]:
    """The `subject_id`s of the `event_redacted` among `rows` that removed a ticker item."""
    seqs = {
        int(r.subject_id)
        for r in rows
        if r.kind == "event_redacted" and r.subject_type == "event" and r.subject_id
    }  # a round's redaction (§20.8) names the round, not a seq
    if not seqs:
        return set()
    return {
        str(seq)
        for seq in conn.execute(
            select(t.event.c.seq).where(t.event.c.seq.in_(seqs), t.event.c.kind == "ticker")
        ).scalars()
    }
