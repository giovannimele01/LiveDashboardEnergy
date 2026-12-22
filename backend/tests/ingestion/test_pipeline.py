"""The pipeline works with any DataSource: here a fake in-memory one."""

from datetime import UTC, datetime

import pandas as pd
import pytest

from app.ingestion.base import DataSource, Loader
from app.ingestion.pipeline import run_pipeline
from app.ingestion.sources.demo.simulator import EnergySimulator
from app.ingestion.sources.demo.sources import DemoActualGenerationSource, DemoTotalLoadSource
from app.ingestion.transforms.common import identity
from app.ingestion.validation.schema import GENERATION_SCHEMA, LOAD_SCHEMA

START = datetime(2026, 1, 1, tzinfo=UTC)
END = datetime(2026, 1, 3, tzinfo=UTC)


class FakeSource(DataSource):
    name = "fake"

    def __init__(self, df: pd.DataFrame | Exception) -> None:
        self._df = df

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        if isinstance(self._df, Exception):
            raise self._df
        return self._df


class MemoryLoader(Loader):
    def __init__(self) -> None:
        self.data: dict[str, pd.DataFrame] = {}

    def last_watermark(self, dataset: str) -> datetime | None:
        df = self.data.get(dataset)
        return None if df is None or df.empty else df["ts"].max()

    def upsert(self, dataset: str, df: pd.DataFrame) -> int:
        self.data[dataset] = df
        return len(df)


class MemoryTracker:
    def __init__(self) -> None:
        self.runs: dict[int, dict] = {}

    def start(self, dataset, source, start, end) -> int:
        run_id = len(self.runs) + 1
        self.runs[run_id] = {"dataset": dataset, "status": "running"}
        return run_id

    def finish(
        self, run_id, status, rows_extracted=0, rows_loaded=0, rows_rejected=0, error=None
    ) -> None:
        self.runs[run_id].update(
            status=status, rows_loaded=rows_loaded, rows_rejected=rows_rejected, error=error
        )


def test_pipeline_with_fake_source_tracks_run():
    ts = pd.Timestamp("2026-01-01 10:00", tz="UTC")
    df = pd.DataFrame({"ts": [ts, ts], "source": ["WIND", "UNKNOWN"], "generation_gwh": [1.0, 2.0]})
    loader, tracker = MemoryLoader(), MemoryTracker()

    res = run_pipeline(
        "generation", FakeSource(df), identity, GENERATION_SCHEMA, loader, tracker, START, END
    )

    assert (res.rows_extracted, res.rows_loaded, res.rows_rejected) == (2, 1, 1)
    assert tracker.runs[1]["status"] == "success"
    assert loader.last_watermark("generation") == ts


def test_pipeline_failure_is_tracked():
    tracker = MemoryTracker()
    with pytest.raises(RuntimeError):
        run_pipeline(
            "load",
            FakeSource(RuntimeError("boom")),
            identity,
            LOAD_SCHEMA,
            MemoryLoader(),
            tracker,
            START,
            END,
        )
    assert tracker.runs[1]["status"] == "failed"
    assert tracker.runs[1]["error"] == "boom"


@pytest.mark.parametrize(
    ("source", "schema", "dataset"),
    [
        (DemoTotalLoadSource(EnergySimulator(1)), LOAD_SCHEMA, "load"),
        (DemoActualGenerationSource(EnergySimulator(1)), GENERATION_SCHEMA, "generation"),
    ],
)
def test_demo_sources_produce_valid_data(source, schema, dataset):
    res = run_pipeline(
        dataset, source, identity, schema, MemoryLoader(), MemoryTracker(), START, END
    )
    assert res.rows_loaded > 0
    assert res.rows_rejected == 0
