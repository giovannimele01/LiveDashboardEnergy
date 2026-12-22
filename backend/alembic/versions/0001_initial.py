"""initial schema: load, generation, ingestion_runs

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "load",
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("zone", sa.String(32), nullable=False),
        sa.Column("total_load_mw", sa.Float(), nullable=True),
        sa.Column("forecast_load_mw", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("ts", "zone"),
    )
    op.create_table(
        "generation",
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("generation_gwh", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("ts", "source"),
    )
    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("interval_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interval_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("rows_extracted", sa.Integer(), nullable=False),
        sa.Column("rows_loaded", sa.Integer(), nullable=False),
        sa.Column("rows_rejected", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ingestion_runs_dataset", "ingestion_runs", ["dataset"])


def downgrade() -> None:
    op.drop_index("ix_ingestion_runs_dataset", table_name="ingestion_runs")
    op.drop_table("ingestion_runs")
    op.drop_table("generation")
    op.drop_table("load")
