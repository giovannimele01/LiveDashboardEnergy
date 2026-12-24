from datetime import datetime

from pydantic import BaseModel, Field

from app.core.modes import DataMode
from app.services.data_mode import MAX_SEED


class ModeOptionOut(BaseModel):
    id: DataMode
    label: str
    available: bool
    reason: str | None


class DriftFamilyOut(BaseModel):
    id: str
    label: str


class DemoConfigOut(BaseModel):
    cadence_s: int
    seed: int
    paused: bool
    cadence_options_s: list[int]
    history_days: int
    step_hours: int
    simulator_version: int
    drift_families: list[DriftFamilyOut]


class ModeOut(BaseModel):
    mode: DataMode | None
    options: list[ModeOptionOut]
    demo: DemoConfigOut


class ModeIn(BaseModel):
    mode: DataMode


class DemoSettingsIn(BaseModel):
    cadence_s: int | None = None
    paused: bool | None = None


class DemoResetIn(BaseModel):
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED, description="vuoto = casuale")


class DriftEventOut(BaseModel):
    family: str
    subtype: str
    onset: datetime
    kind: str
    ramp_hours: int
    duration_hours: int | None
    params: dict[str, float]
    source: str


class DriftTriggerIn(BaseModel):
    family: str


class DataIncidentOut(BaseModel):
    kind: str
    zone: str | None
    start: datetime
    hours: int
    detail: dict[str, float]
