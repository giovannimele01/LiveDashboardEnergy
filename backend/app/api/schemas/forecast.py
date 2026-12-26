from datetime import datetime
from typing import Any

from pydantic import BaseModel


class ForecastPointOut(BaseModel):
    ts: datetime
    actual_mw: float | None
    forecast_mw: float | None
    naive_mw: float | None
    model: str
    kind: str  # live | backfill | fallback
    degraded: bool
    quality_notes: str | None
    issued_at: datetime


class ForecastOut(BaseModel):
    start: datetime
    end: datetime
    points: list[ForecastPointOut]


class ModelVersionOut(BaseModel):
    version: str
    created_at: datetime
    metrics: dict[str, float | int | None]
    tags: dict[str, str]


class MlRunOut(BaseModel):
    id: int
    kind: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    model_version: str | None
    details: dict[str, Any] | None
    error: str | None


class ModelsOut(BaseModel):
    world_id: str
    registry: str
    champion: str | None
    versions: list[ModelVersionOut]
    runs: list[MlRunOut]
    running: bool
    registry_error: str | None
