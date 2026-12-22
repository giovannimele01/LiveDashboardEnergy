"""Data modes: where the dashboard data comes from and which schema stores it.

- "real": data ingested from the real source (today the Terna API), schema `public`.
- "demo": synthetic data from the simulator, schema `demo`.

The two schemas have identical tables, so demo data can never mix with real data.
"""

from typing import Literal, get_args

DataMode = Literal["demo", "real"]
DATA_MODES: tuple[DataMode, ...] = get_args(DataMode)

MODE_SCHEMA: dict[DataMode, str] = {"real": "public", "demo": "demo"}

# Schemas managed by Alembic: every migration is applied to each of them.
DATA_SCHEMAS: tuple[str, ...] = tuple(MODE_SCHEMA.values())
# Schema holding application-wide tables (e.g. app_settings), not duplicated per mode.
GLOBAL_SCHEMA = "public"
