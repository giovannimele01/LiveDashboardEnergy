from datetime import datetime

from pydantic import BaseModel, Field

from app.core.modes import DataMode
from app.services.data_mode import MAX_SEED


class ModeOptionOut(BaseModel):
    id: DataMode
    label: str
    available: bool
    reason: str | None


class DemoConfigOut(BaseModel):
    cadence_s: int
    seed: int
    paused: bool
    cadence_options_s: list[int]
    history_days: int
    step_hours: int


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
    onset: datetime
    kind: str
    ramp_hours: int
    params: dict[str, float]
