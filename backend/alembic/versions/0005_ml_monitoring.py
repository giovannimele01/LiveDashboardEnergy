"""ml_daily_scores and ml_checks: evaluation and monitoring of the load forecast

Created in every data schema, like the other ML tables.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ml_daily_scores",
        sa.Column("target_day", sa.Date(), nullable=False),
        sa.Column("model", sa.String(32), nullable=False),
        sa.Column("hours", sa.Integer(), nullable=False),
        sa.Column("mape", sa.Float(), nullable=False),
        sa.Column("naive_mape", sa.Float(), nullable=False),
        sa.Column("mae_mw", sa.Float(), nullable=False),
        sa.Column("peak_error", sa.Float(), nullable=False),
        sa.Column("skill", sa.Float(), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("target_day"),
    )
    op.create_table(
        "ml_checks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("family", sa.String(16), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("alert", sa.Boolean(), nullable=False),
        sa.Column("raised", sa.Boolean(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("day", "name", name="uq_ml_checks_day_name"),
    )
    op.create_index("ix_ml_checks_name_day", "ml_checks", ["name", "day"])


def downgrade() -> None:
    op.drop_index("ix_ml_checks_name_day", table_name="ml_checks")
    op.drop_table("ml_checks")
    op.drop_table("ml_daily_scores")
