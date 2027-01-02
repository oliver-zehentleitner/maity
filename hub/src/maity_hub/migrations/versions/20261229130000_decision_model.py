"""An owner's decision model (docs/api.md §11.9): the table `decision_model`, one row per human.

- `provider` `openrouter` (an entry of the shipped list, named by its `id` in `model`) or
  `custom` (an endpoint of the owner's own, with its `form`).
- `endpoint_sealed` and `key_sealed`: sealed with the instance key, each with the table, the
  column and the human's id as associated data; `key_id` the id of the key they are sealed
  with. `custom` always has an endpoint and a form and may have no key; `openrouter` has a key
  and neither of the other two (`ck_decision_model_shape`).
- `operator_host`: the test call reached the endpoint at an address only the operator's list
  allows (§16.14, `MAITY_DECISION_MODEL_HOSTS`).
- `threshold`: the owner's own, from 0.5 to 1, or NULL for the instance's; a double, since a
  MariaDB FLOAT is single precision.
- `daily_limit` from 1 to 10,000; `rejected`, `checks_day`, `checks_used`,
  `last_failure_reason` and `last_failure_at` for the worker that screens messages, which
  writes none of them yet; `set_at` the last `PUT`, `checked_at` the last verdict.

Additive: no decision model exists before this revision. The downgrade drops the table whole,
with every stored model and its sealed key and endpoint.

Revision ID: 20261229130000_decision_model
Revises: 20261231003000_calendar_c3_roles
Create Date: 2026-12-29
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261229130000_decision_model"
down_revision: str | None = "20261231003000_calendar_c3_roles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
MYSQL: dict[str, Any] = {
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
}
PROVIDERS = "provider IN ('openrouter', 'custom')"
FORM = "form IS NULL OR form IN ('chat', 'decisions')"
SHAPE = (
    "(provider = 'custom' AND form IS NOT NULL AND endpoint_sealed IS NOT NULL)"
    " OR (provider = 'openrouter' AND form IS NULL AND endpoint_sealed IS NULL"
    " AND key_sealed IS NOT NULL)"
)
THRESHOLD = "threshold IS NULL OR (threshold >= 0.5 AND threshold <= 1)"
DAILY_LIMIT = "daily_limit >= 1 AND daily_limit <= 10000"


def upgrade() -> None:
    op.create_table(
        "decision_model",
        sa.Column("human_id", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("form", sa.String(length=16), nullable=True),
        sa.Column("endpoint_sealed", sa.LargeBinary(), nullable=True),
        sa.Column("key_sealed", sa.LargeBinary(), nullable=True),
        sa.Column("key_id", sa.String(length=12), nullable=False),
        sa.Column("operator_host", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("threshold", sa.Double(), nullable=True),
        sa.Column("daily_limit", sa.Integer(), nullable=False),
        sa.Column("rejected", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("checks_day", sa.Date(), nullable=True),
        sa.Column("checks_used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_failure_reason", sa.String(length=16), nullable=True),
        sa.Column("last_failure_at", TIMESTAMP, nullable=True),
        sa.Column("set_at", TIMESTAMP, nullable=False),
        sa.Column("checked_at", TIMESTAMP, nullable=True),
        sa.CheckConstraint(PROVIDERS, name=op.f("ck_decision_model_provider")),
        sa.CheckConstraint(FORM, name=op.f("ck_decision_model_form")),
        sa.CheckConstraint(SHAPE, name=op.f("ck_decision_model_shape")),
        sa.CheckConstraint(THRESHOLD, name=op.f("ck_decision_model_threshold")),
        sa.CheckConstraint(DAILY_LIMIT, name=op.f("ck_decision_model_daily_limit")),
        sa.CheckConstraint("checks_used >= 0", name=op.f("ck_decision_model_checks_used")),
        sa.ForeignKeyConstraint(
            ["human_id"], ["human.id"], name=op.f("fk_decision_model_human_id_human")
        ),
        sa.PrimaryKeyConstraint("human_id", name=op.f("pk_decision_model")),
        **MYSQL,
    )


def downgrade() -> None:
    op.drop_table("decision_model")
