"""weather tables (observed, forecast with issue time) and manual drift events

Weather tables are data tables: created in every data schema. `demo_drift_overrides`
belongs to the demo simulator: created only in the demo schema.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.core.modes import MODE_SCHEMA
from app.db.migration_utils import current_schema

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEMO_SCHEMA = MODE_SCHEMA["demo"]


def upgrade() -> None:
    op.create_table(
        "weather_observation",
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("zone", sa.String(32), nullable=False),
        sa.Column("temperature_c", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("ts", "zone"),
    )
    op.create_table(
        "weather_forecast",
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("zone", sa.String(32), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("temperature_c", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("issued_at", "ts", "zone"),
    )
    op.create_index("ix_weather_forecast_ts", "weather_forecast", ["ts"])
    op.create_index("ix_weather_forecast_available_at", "weather_forecast", ["available_at"])
    if current_schema() == DEMO_SCHEMA:
        op.create_table(
            "demo_drift_overrides",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("family", sa.String(16), nullable=False),
            sa.Column("onset", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            schema=DEMO_SCHEMA,
        )


def downgrade() -> None:
    if current_schema() == DEMO_SCHEMA:
        op.drop_table("demo_drift_overrides", schema=DEMO_SCHEMA)
    op.drop_index("ix_weather_forecast_available_at", table_name="weather_forecast")
    op.drop_index("ix_weather_forecast_ts", table_name="weather_forecast")
    op.drop_table("weather_forecast")
    op.drop_table("weather_observation")
