"""Table definitions: the single source of truth for the schema (used by Alembic).

Data tables have no explicit schema: they exist once per data mode (`public` for real
data, `demo` for synthetic data) and are resolved through the connection search_path.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.modes import GLOBAL_SCHEMA, MODE_SCHEMA


class Base(DeclarativeBase):
    pass


class AppSetting(Base):
    """Application-wide runtime settings chosen from the UI (data mode, demo cadence...)."""

    __tablename__ = "app_settings"
    __table_args__ = {"schema": GLOBAL_SCHEMA}

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Load(Base):
    """Total load per bidding zone (timestamps in UTC)."""

    __tablename__ = "load"

    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    zone: Mapped[str] = mapped_column(String(32), primary_key=True)
    total_load_mw: Mapped[float | None] = mapped_column(Float)
    forecast_load_mw: Mapped[float | None] = mapped_column(Float)


class Generation(Base):
    """Actual generation per primary source (timestamps in UTC)."""

    __tablename__ = "generation"

    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    generation_gwh: Mapped[float | None] = mapped_column(Float)


class WeatherObservation(Base):
    """Observed temperature per market zone (one representative point per zone)."""

    __tablename__ = "weather_observation"

    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    zone: Mapped[str] = mapped_column(String(32), primary_key=True)
    temperature_c: Mapped[float | None] = mapped_column(Float)


class WeatherForecast(Base):
    """Temperature forecasts, with the time they were issued and became available.

    A model may only use the forecasts with `available_at` before the moment it predicts:
    that is what keeps training and production consistent (no leakage).
    """

    __tablename__ = "weather_forecast"
    __table_args__ = (
        Index("ix_weather_forecast_ts", "ts"),
        Index("ix_weather_forecast_available_at", "available_at"),
    )

    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    zone: Mapped[str] = mapped_column(String(32), primary_key=True)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    temperature_c: Mapped[float | None] = mapped_column(Float)


class DemoDriftOverride(Base):
    """Drift events triggered by hand from the dashboard (demo schema only)."""

    __tablename__ = "demo_drift_overrides"
    __table_args__ = {"schema": MODE_SCHEMA["demo"]}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    family: Mapped[str] = mapped_column(String(16))
    onset: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(64))
    interval_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    interval_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    rows_extracted: Mapped[int] = mapped_column(Integer, default=0)
    rows_loaded: Mapped[int] = mapped_column(Integer, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class MlRun(Base):
    """Jobs of the load forecast: training, daily forecast, backfill (spec 0002, §9.3)."""

    __tablename__ = "ml_runs"
    __table_args__ = (Index("ix_ml_runs_kind_started_at", "kind", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    model_version: Mapped[str | None] = mapped_column(String(32))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # parameters, metrics
    error: Mapped[str | None] = mapped_column(Text)


class LoadForecast(Base):
    """Day-ahead forecasts of the national load, one row per target hour and model.

    `model` is a version of the registered model, or "naive" for the benchmark (same hour
    last week), stored at the same decision so that the comparison uses the same hours.
    `kind`: "live" (daily forecast), "backfill" (history rebuilt after the first training),
    "benchmark" (naive row), "fallback" (naive row published because the model could not
    predict).
    """

    __tablename__ = "load_forecasts"
    __table_args__ = (Index("ix_load_forecasts_ts", "ts"),)

    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    model: Mapped[str] = mapped_column(String(32), primary_key=True)
    forecast_mw: Mapped[float | None] = mapped_column(Float)
    kind: Mapped[str] = mapped_column(String(16))
    degraded: Mapped[bool] = mapped_column(Boolean, default=False)
    quality_notes: Mapped[str | None] = mapped_column(Text)


class MlDailyScore(Base):
    """Evaluation of the published forecast of one target day (spec 0002, §8.1)."""

    __tablename__ = "ml_daily_scores"

    target_day: Mapped[date] = mapped_column(Date, primary_key=True)  # local date
    model: Mapped[str] = mapped_column(String(32))  # most frequent model of the day
    hours: Mapped[int] = mapped_column(Integer)
    mape: Mapped[float] = mapped_column(Float)  # %
    naive_mape: Mapped[float] = mapped_column(Float)  # %
    mae_mw: Mapped[float] = mapped_column(Float)
    peak_error: Mapped[float] = mapped_column(Float)  # %
    skill: Mapped[float | None] = mapped_column(Float)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MlCheck(Base):
    """Result of a monitoring check (spec 0002, §8): one row per check and day.

    `alert`: the value is beyond the threshold. `raised`: a new alarm (the condition was not
    already present in the previous quiet period); these are the alarms shown and notified.
    """

    __tablename__ = "ml_checks"
    __table_args__ = (
        UniqueConstraint("day", "name", name="uq_ml_checks_day_name"),
        Index("ix_ml_checks_name_day", "name", "day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[date] = mapped_column(Date)  # evaluated target day, or decision day
    name: Mapped[str] = mapped_column(String(32))
    family: Mapped[str] = mapped_column(String(16))
    value: Mapped[float | None] = mapped_column(Float)
    threshold: Mapped[float | None] = mapped_column(Float)
    alert: Mapped[bool] = mapped_column(Boolean)
    raised: Mapped[bool] = mapped_column(Boolean)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# Tables of the forecast: emptied with the demo data, which they describe.
ML_TABLES = (
    MlRun.__table__,
    LoadForecast.__table__,
    MlDailyScore.__table__,
    MlCheck.__table__,
)
