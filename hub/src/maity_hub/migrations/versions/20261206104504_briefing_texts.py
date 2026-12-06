"""The briefing texts of an account and of a project, the layers' held versions, "discuss
first" and an agent profile's `project_texts` (docs/api.md §6.28, §6.3, §19.4).

- `briefing_text`: the current version of each account or project text, keyed by
  `(scope, scope_id, path)`; a removal keeps the row with `markdown` null.
- `briefing_text_version`: every version of each, the current one included.
- `briefing_hold`: per membership and layer, the version another owner's agent keeps under
  `consent_per_change` while a newer one waits for its owner's go.
- `human.discuss_first` (not null, default false), `membership.discuss_first` (nullable: null
  follows the human's preference) and `agent_profile.project_texts` (not null, default
  `consent_at_join`).

Backfill, additive: each project's onboarding briefing (`settings.onboarding.briefing`, §6.1)
becomes its `project` text with the setting's `version`, writer and time; each project role's
stored guide (`project.roles[].guide`, kept since `PUT …/roles` refused it, §2.3) becomes its
`guides.role.<name>` text, version 1, its writer found by the stored handle; a project role that
kept a built-in role's name (`marketing`, §2.3) is left out, since that path means the
built-in role, and its stored guide stays the one it reads. Nothing is taken
out: both stay where they are, so a hub of the revision before reads what it read. The two
are copies at this point, and the hub keeps the onboarding briefing equal to the `project`
text while the setting still takes it (the transition of req-yg92aqzf1knw).

The downgrade drops the three tables and the three columns, and with them every text, version
and hold written since; the onboarding briefing and the stored guides it leaves as they are.

Revision ID: 20261206104504_briefing_texts
Revises: 20261205184453_request_tombstone
Create Date: 2026-12-06
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

revision: str = "20261206104504_briefing_texts"
down_revision: str | None = "20261205184453_request_tombstone"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
MARKDOWN_TEXT = sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql", "mariadb")
JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)
ID = 40
CHARSET: dict[str, Any] = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
}

project = sa.table(
    "project",
    sa.column("id", sa.String(ID)),
    sa.column("settings", JSON_VALUE),
    sa.column("roles", JSON_VALUE),
)
# The built-in roles at this revision (maity_hub.scopes.ROLES), inlined so that a later role
# does not change what this revision wrote.
BUILTIN_ROLES = frozenset(
    {
        "coder", "reviewer", "tester", "designer", "ops", "writer", "marketing", "proxy",
        "manager", "red-team", "blue-team", "purple-team", "expert", "steward",
    }
)  # fmt: skip
human = sa.table("human", sa.column("id", sa.String(ID)), sa.column("handle", sa.String(64)))
alias = sa.table(
    "handle_alias", sa.column("human_id", sa.String(ID)), sa.column("handle", sa.String(64))
)


def upgrade() -> None:
    with op.batch_alter_table("human", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("discuss_first", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    with op.batch_alter_table("membership", schema=None) as batch_op:
        batch_op.add_column(sa.Column("discuss_first", sa.Boolean(), nullable=True))
    with op.batch_alter_table("agent_profile", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "project_texts",
                sa.String(24),
                nullable=False,
                server_default="consent_at_join",
            )
        )
    text = op.create_table(
        "briefing_text",
        sa.Column("scope", sa.String(8), nullable=False),
        sa.Column("scope_id", sa.String(ID), nullable=False),
        sa.Column("path", sa.String(64), nullable=False),
        sa.Column("markdown", MARKDOWN_TEXT, nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("by_kind", sa.String(8), nullable=False),
        sa.Column("by_id", sa.String(ID), nullable=True),
        sa.Column("updated_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("scope", "scope_id", "path", name="pk_briefing_text"),
        **CHARSET,
    )
    versions = op.create_table(
        "briefing_text_version",
        sa.Column("scope", sa.String(8), nullable=False),
        sa.Column("scope_id", sa.String(ID), nullable=False),
        sa.Column("path", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("markdown", MARKDOWN_TEXT, nullable=True),
        sa.Column("by_kind", sa.String(8), nullable=False),
        sa.Column("by_id", sa.String(ID), nullable=True),
        sa.Column("at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint(
            "scope", "scope_id", "path", "version", name="pk_briefing_text_version"
        ),
        **CHARSET,
    )
    op.create_table(
        "briefing_hold",
        sa.Column("membership_id", sa.Integer(), nullable=False),
        sa.Column("layer", sa.String(24), nullable=False),
        sa.Column("scope", sa.String(8), nullable=True),
        sa.Column("scope_id", sa.String(ID), nullable=True),
        sa.Column("path", sa.String(64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("request_id", sa.String(ID), nullable=True),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["membership.id"],
            name="fk_briefing_hold_membership_id_membership",
        ),
        sa.ForeignKeyConstraint(
            ["request_id"], ["request.id"], name="fk_briefing_hold_request_id_request"
        ),
        sa.PrimaryKeyConstraint("membership_id", "layer", name="pk_briefing_hold"),
        **CHARSET,
    )
    backfill(op.get_bind(), text, versions)


def downgrade() -> None:
    op.drop_table("briefing_hold")
    op.drop_table("briefing_text_version")
    op.drop_table("briefing_text")
    with op.batch_alter_table("agent_profile", schema=None) as batch_op:
        batch_op.drop_column("project_texts")
    with op.batch_alter_table("membership", schema=None) as batch_op:
        batch_op.drop_column("discuss_first")
    with op.batch_alter_table("human", schema=None) as batch_op:
        batch_op.drop_column("discuss_first")


def _json(value: Any) -> Any:
    """A JSON column as read: decoded on every engine."""
    return json.loads(value) if isinstance(value, str) else value


def _when(value: Any, now: datetime) -> datetime:
    """The setting's `updated_at` (RFC 3339) as naive UTC, or this run's time."""
    if not isinstance(value, str):
        return now
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return now
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _writer(by: Any) -> tuple[str, str | None]:
    """The onboarding setting's `by` (`{id, handle, kind}`, §6.1) as `(by_kind, by_id)`."""
    if not isinstance(by, dict):
        return "unknown", None
    kind, principal = by.get("kind"), by.get("id")
    if kind == "hub":
        return "hub", None
    if kind in ("human", "agent") and isinstance(principal, str):
        return kind, principal
    return "unknown", None


def rows(bind: sa.Connection, now: datetime) -> list[dict[str, Any]]:
    """The texts the backfill writes, one dict per text, in project order."""
    # A writer by any handle it had: its current one first, then its former ones (§6.24), so a
    # guide whose author was renamed since keeps its author.
    handles = {
        h: i
        for i, h in bind.execute(
            sa.select(alias.c.human_id, alias.c.handle).where(alias.c.human_id.isnot(None))
        )
    }
    handles.update({h: i for i, h in bind.execute(sa.select(human.c.id, human.c.handle))})
    found: list[dict[str, Any]] = []
    for project_id, settings, roles in bind.execute(
        sa.select(project.c.id, project.c.settings, project.c.roles).order_by(project.c.id)
    ):
        stored = (_json(settings) or {}).get("onboarding")
        onboarding: dict[str, Any] = stored if isinstance(stored, dict) else {}
        briefing = onboarding.get("briefing")
        if isinstance(briefing, str) and briefing:
            kind, principal = _writer(onboarding.get("by"))
            version = onboarding.get("version")
            found.append(
                {
                    "scope": "project",
                    "scope_id": project_id,
                    "path": "project",
                    "markdown": briefing,
                    "version": (
                        version
                        if isinstance(version, int)
                        and not isinstance(version, bool)
                        and version > 0
                        else 1
                    ),
                    "by_kind": kind,
                    "by_id": principal,
                    "at": _when(onboarding.get("updated_at"), now),
                }
            )
        for role in _json(roles) or []:
            guide = role.get("guide") if isinstance(role, dict) else None
            if not isinstance(guide, str) or not guide or not isinstance(role.get("name"), str):
                continue
            if role["name"] in BUILTIN_ROLES:
                # A project role that kept a built-in role's name: the path means the built-in
                # role, so its guide stays where it is stored and is read from there.
                continue
            writer = handles.get(role.get("guide_by"))
            found.append(
                {
                    "scope": "project",
                    "scope_id": project_id,
                    "path": f"guides.role.{role['name']}",
                    "markdown": guide,
                    "version": 1,
                    "by_kind": "human" if writer else "unknown",
                    "by_id": writer,
                    "at": now,
                }
            )
    return found


def backfill(bind: sa.Connection, text: sa.Table, versions: sa.Table) -> int:
    """Write the texts of `rows`; returns how many."""
    now = datetime.now(UTC).replace(tzinfo=None)
    found = rows(bind, now)
    for item in found:
        at = item.pop("at")
        bind.execute(text.insert().values(updated_at=at, **item))
        bind.execute(versions.insert().values(at=at, **item))
    return len(found)
