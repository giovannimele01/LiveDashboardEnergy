"""app_settings: runtime settings chosen from the UI (data mode, demo cadence, seed)

Application-wide table: created only in the global schema, not once per data schema.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.modes import GLOBAL_SCHEMA
from app.db.migration_utils import is_global_pass

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if not is_global_pass():
        return
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("value", postgresql.JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
        schema=GLOBAL_SCHEMA,
    )


def downgrade() -> None:
    if not is_global_pass():
        return
    op.drop_table("app_settings", schema=GLOBAL_SCHEMA)
