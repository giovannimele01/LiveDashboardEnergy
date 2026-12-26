from datetime import date, datetime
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
    retraining: bool
    registry_error: str | None


class DailyScoreOut(BaseModel):
    target_day: date
    model: str
    hours: int
    mape: float | None
    naive_mape: float | None
    mae_mw: float | None
    peak_error: float | None
    skill: float | None
    mape_7d: float | None
    naive_mape_7d: float | None
    skill_7d: float | None
    days_7d: int
    mape_28d: float | None
    naive_mape_28d: float | None
    skill_28d: float | None
    days_28d: int


class CheckOut(BaseModel):
    day: date
    name: str
    family: str  # performance | concept | data_drift | input_quality
    value: float | None
    threshold: float | None
    alert: bool  # the value is beyond the threshold
    raised: bool  # a new alarm
    details: dict[str, Any] | None


class AlertOut(BaseModel):
    day: date
    name: str
    family: str
    value: float | None
    threshold: float | None
    details: dict[str, Any] | None
    created_at: datetime


class FamilyDetectionOut(BaseModel):
    family: str
    drifts: int
    detected: int
    median_delay_days: float | None


class TrueDriftOut(BaseModel):
    family: str
    subtype: str
    start: date
    end: date
    detected: bool
    detected_by: str | None
    delay_days: int | None


class ExplainedAlarmOut(BaseModel):
    day: date
    name: str
    explained_by: str | None  # family of the true drift, None = false alarm


class DetectionOut(BaseModel):
    first: date
    last: date
    families: list[FamilyDetectionOut]
    drifts: list[TrueDriftOut]
    alarms: list[ExplainedAlarmOut]
    false_alarms: int
    supply_drifts: int
