from datetime import datetime

from pydantic import BaseModel

from app.core.modes import DataMode


class MetricOut(BaseModel):
    id: str
    label: str
    unit: str
    description: str


class DatasetOut(BaseModel):
    id: str
    label: str
    description: str
    dimension_label: str
    metrics: list[MetricOut]


class DatasetsOut(BaseModel):
    max_days: int
    datasets: list[DatasetOut]


class AggregateRowOut(BaseModel):
    member: str
    label: str
    value: float | None
    samples: int


class AggregateOut(BaseModel):
    dataset: str
    metric: str
    metric_label: str
    unit: str
    days: int
    window_start: datetime | None
    window_end: datetime | None
    rows: list[AggregateRowOut]
    total: AggregateRowOut | None


class RunOut(BaseModel):
    status: str
    started_at: datetime
    finished_at: datetime | None
    rows_extracted: int
    rows_loaded: int
    rows_rejected: int
    error: str | None


class DatasetStatusOut(BaseModel):
    dataset: str
    last_data_ts: datetime | None
    last_run: RunOut | None


class RefreshStateOut(BaseModel):
    running: bool
    status: str
    kind: str | None
    mode: str | None
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    datasets: dict[str, str]


class StatusOut(BaseModel):
    mode: DataMode | None
    demo_paused: bool
    sim_now: datetime | None = None  # demo: the simulated clock
    refresh: RefreshStateOut
    datasets: list[DatasetStatusOut]


class RefreshAcceptedOut(BaseModel):
    started: bool
    refresh: RefreshStateOut
