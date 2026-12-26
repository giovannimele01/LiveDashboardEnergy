"""ml_runs and load_forecasts: jobs and outputs of the day-ahead load forecast

Data tables: created in every data schema, like the others (the forecast runs only on demo
data for now).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ml_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("model_version", sa.String(32), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ml_runs_kind_started_at", "ml_runs", ["kind", "started_at"])
    op.create_table(
        "load_forecasts",
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model", sa.String(32), nullable=False),
        sa.Column("forecast_mw", sa.Float(), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("degraded", sa.Boolean(), nullable=False),
        sa.Column("quality_notes", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("issued_at", "ts", "model"),
    )
    op.create_index("ix_load_forecasts_ts", "load_forecasts", ["ts"])


def downgrade() -> None:
    op.drop_index("ix_load_forecasts_ts", table_name="load_forecasts")
    op.drop_table("load_forecasts")
    op.drop_index("ix_ml_runs_kind_started_at", table_name="ml_runs")
    op.drop_table("ml_runs")
