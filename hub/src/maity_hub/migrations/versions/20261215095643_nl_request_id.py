"""The last per-episode not-listening requests are withdrawn; the column naming them goes (§5.3).

Before the owner's digest (tsk-9cft0j3wz3tz) an episode filed a hub notice of its own and kept
its id in `agent_session_project.not_listening_request_id`. Since then nothing files one: the
hourly digest pass withdrew those still open for every owner, and the end of an episode
withdrew its own. Both compatibility paths go with this revision, and so does a digest request
filed before its lines were stored (`request.not_listening` NULL), which the pass counted as
changed. A running hub may still hold such rows, so this revision closes them first, in SQL,
then drops the column (tsk-mpqqc07cww6v):

- Every open request a session still names: `status` `withdrawn`, `withdrawn_at` now,
  `withdraw_reason` "the owner's digest replaces it" (the reason the pass gave),
  `task_snapshot` NULL (such a notice names no card), `changed_by_credential` and
  `changed_via` NULL.
- Every open digest request without stored lines, found by the digest's whole identity as
  `requests.file_hub_digest` has always filed it: personal, filed by the hub, class `info`,
  with neither project, organisation, report, proposal nor asker. An owner's chat-access
  consent (`chat_request`: class `consent`, a proposal) and a report's request share the rest
  of that shape and stay as they are. The same fields, with the reason the pass gave for a
  changed digest. The next hourly pass files a new one if an instance is still away.
- For each, the addressee's account record `personal_request_withdrawn`
  (`{request_id, project_id, org_id, status}`), at now or just after the human's newest
  record, as `notifications.records.write` stamps it.

What the hub did beyond that is not done here, since no migration writes events or calls the
app: no `request_withdrawn` event for a per-episode notice and no bell ring. Only rows still
open, and for the notices still named by a session, are touched, so a second run finds
nothing and changes nothing.

The downgrade re-adds the column, empty. It reopens nothing and names no request again.

The chain follows whatever head `main` has when it lands.

Revision ID: 20261215095643_nl_request_id
Revises: 20261213011231_verdict_set_seq
Create Date: 2026-12-15
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

from maity_hub.types import JSON_VALUE, UtcDateTime

revision: str = "20261215095643_nl_request_id"
down_revision: str | None = "20261213011231_verdict_set_seq"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The reasons the hourly pass wrote (`not_listening_digest`, before this revision).
EPISODE_REASON = "the owner's digest replaces it"
DIGEST_REASON = "what the digest shows changed; a new one follows when something is new"

position = sa.table("agent_session_project", sa.column("not_listening_request_id", sa.String(40)))
request = sa.table(
    "request",
    sa.column("id", sa.String(40)),
    sa.column("project_id", sa.String(40)),
    sa.column("org_id", sa.String(40)),
    sa.column("report_id", sa.String(40)),
    sa.column("class", sa.String(16)),
    sa.column("proposal", JSON_VALUE),
    sa.column("asked_by", sa.BigInteger),
    sa.column("asked_by_human", sa.String(40)),
    sa.column("to_human", sa.String(40)),
    sa.column("personal", sa.Boolean),
    sa.column("filed_by", sa.String(16)),
    sa.column("status", sa.String(16)),
    sa.column("not_listening", JSON_VALUE),
    sa.column("withdrawn_at", UtcDateTime),
    sa.column("withdraw_reason", sa.Text),
    sa.column("task_snapshot", JSON_VALUE),
    sa.column("changed_by_credential", sa.String(40)),
    sa.column("changed_via", sa.String(16)),
)
record = sa.table(
    "account_record",
    sa.column("human_id", sa.String(40)),
    sa.column("type", sa.String(40)),
    sa.column("data", JSON_VALUE),
    sa.column("at", UtcDateTime),
)


def _withdraw(conn: sa.Connection, rows: Sequence[Any], reason: str, now: datetime) -> None:
    for row in rows:
        done = conn.execute(
            sa.update(request)
            .where(request.c.id == row.id, request.c.status == "open")
            .values(
                status="withdrawn",
                withdrawn_at=now,
                withdraw_reason=reason,
                task_snapshot=None,
                changed_by_credential=None,
                changed_via=None,
            )
        ).rowcount
        if done != 1 or row.to_human is None or not row.personal:
            continue
        newest = conn.execute(
            sa.select(sa.func.max(record.c.at)).where(record.c.human_id == row.to_human)
        ).scalar()
        conn.execute(
            sa.insert(record).values(
                human_id=row.to_human,
                type="personal_request_withdrawn",
                data={
                    "request_id": row.id,
                    "project_id": row.project_id,
                    "org_id": row.org_id,
                    "status": "withdrawn",
                },
                at=max(now, newest) if newest is not None else now,
            )
        )


def upgrade() -> None:
    conn = op.get_bind()
    now = datetime.now(UTC)
    shown = (request.c.id, request.c.to_human, request.c.personal, request.c.project_id)
    named = sa.select(position.c.not_listening_request_id).where(
        position.c.not_listening_request_id.is_not(None)
    )
    episodes = conn.execute(
        sa.select(*shown, request.c.org_id)
        .where(request.c.status == "open", request.c.id.in_(named))
        .order_by(request.c.id)
    ).all()
    _withdraw(conn, episodes, EPISODE_REASON, now)
    digests = conn.execute(
        sa.select(*shown, request.c.org_id)
        .where(
            request.c.status == "open",
            request.c.to_human.is_not(None),
            request.c.personal.is_(True),
            request.c.filed_by == "hub",
            request.c["class"] == "info",
            request.c.project_id.is_(None),
            request.c.org_id.is_(None),
            request.c.report_id.is_(None),
            request.c.proposal.is_(None),
            request.c.asked_by.is_(None),
            request.c.asked_by_human.is_(None),
            request.c.not_listening.is_(None),
        )
        .order_by(request.c.id)
    ).all()
    _withdraw(conn, digests, DIGEST_REASON, now)
    with op.batch_alter_table("agent_session_project", schema=None) as batch_op:
        batch_op.drop_column("not_listening_request_id")


def downgrade() -> None:
    with op.batch_alter_table("agent_session_project", schema=None) as batch_op:
        batch_op.add_column(sa.Column("not_listening_request_id", sa.String(40), nullable=True))
