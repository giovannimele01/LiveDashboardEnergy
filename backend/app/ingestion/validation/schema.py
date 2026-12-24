"""Lightweight validation of transformed data before loading."""

import logging
from dataclasses import dataclass, field

import pandas as pd

from app.domain.energy import SOURCE_LABELS, TOTAL_ZONE, ZONE_LABELS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TableSchema:
    key_columns: tuple[str, ...]
    value_columns: tuple[str, ...]
    allowed_values: dict[str, frozenset[str]] = field(default_factory=dict)
    non_negative: tuple[str, ...] = ()
    ranges: dict[str, tuple[float, float]] = field(default_factory=dict)  # inclusive
    # (a, b): a must be strictly before b (e.g. a forecast is available after its issue).
    ordered: tuple[tuple[str, str], ...] = ()


@dataclass
class ValidationResult:
    valid: pd.DataFrame
    rejected: pd.DataFrame  # same columns + "reason"

    def reasons_summary(self) -> dict[str, int]:
        if self.rejected.empty:
            return {}
        return {str(k): int(v) for k, v in self.rejected["reason"].value_counts().items()}


def validate(df: pd.DataFrame, schema: TableSchema) -> ValidationResult:
    expected = [*schema.key_columns, *schema.value_columns]
    missing = [c for c in expected if c not in df.columns]
    if missing:
        raise ValueError(f"Missing columns after transform: {missing}")
    df = df[expected].reset_index(drop=True)
    reason = pd.Series("", index=df.index, dtype=object)

    def flag(mask: pd.Series, text: str) -> None:
        reason.loc[mask & (reason == "")] = text

    for col in schema.key_columns:
        flag(df[col].isna(), f"null {col}")
    for col, allowed in schema.allowed_values.items():
        flag(~df[col].isin(allowed), f"value not allowed in {col}")
    flag(df[list(schema.value_columns)].isna().all(axis=1), "all values null")
    for col in schema.non_negative:
        flag(df[col] < 0, f"negative {col}")
    for col, (lo, hi) in schema.ranges.items():
        flag(df[col].notna() & ((df[col] < lo) | (df[col] > hi)), f"{col} out of range")
    for before, after in schema.ordered:
        flag(~(df[before] < df[after]), f"{before} not before {after}")

    ok = reason == ""
    dup = df[ok].duplicated(subset=list(schema.key_columns), keep="last")
    flag(dup.reindex(df.index, fill_value=False), "duplicate key")
    ok = reason == ""

    rejected = df[~ok].assign(reason=reason[~ok])
    return ValidationResult(valid=df[ok].reset_index(drop=True), rejected=rejected)


LOAD_SCHEMA = TableSchema(
    key_columns=("ts", "zone"),
    value_columns=("total_load_mw", "forecast_load_mw"),
    allowed_values={"zone": frozenset(ZONE_LABELS)},
    non_negative=("total_load_mw",),
)

GENERATION_SCHEMA = TableSchema(
    key_columns=("ts", "source"),
    value_columns=("generation_gwh",),
    allowed_values={"source": frozenset(SOURCE_LABELS)},
)

# Weather is per market zone: there is no national temperature in the raw data.
WEATHER_ZONES = frozenset(z for z in ZONE_LABELS if z != TOTAL_ZONE)
TEMPERATURE_RANGE_C = (-30.0, 50.0)

WEATHER_OBSERVATION_SCHEMA = TableSchema(
    key_columns=("ts", "zone"),
    value_columns=("temperature_c",),
    allowed_values={"zone": WEATHER_ZONES},
    ranges={"temperature_c": TEMPERATURE_RANGE_C},
)

WEATHER_FORECAST_SCHEMA = TableSchema(
    key_columns=("issued_at", "ts", "zone"),
    value_columns=("available_at", "temperature_c"),
    allowed_values={"zone": WEATHER_ZONES},
    ranges={"temperature_c": TEMPERATURE_RANGE_C},
    ordered=(("issued_at", "available_at"), ("issued_at", "ts")),
)
