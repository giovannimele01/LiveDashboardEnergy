"""Table definitions: the single source of truth for the schema (used by Alembic)."""

from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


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
