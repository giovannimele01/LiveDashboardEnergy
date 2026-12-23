"""Demo data sources: synthetic hourly data from the seeded simulator.

They emit data already in the internal schema (identity transform), which also shows that
the pipeline does not depend on the Terna format. Since the simulator is a pure function
of (seed, timestamp), re-extracting an interval always returns the same values.
"""

from datetime import datetime

import pandas as pd

from app.ingestion.base import DataSource
from app.ingestion.sources.demo.simulator import EnergySimulator, hourly_index


class DemoTotalLoadSource(DataSource):
    name = "demo.total_load"

    def __init__(self, simulator: EnergySimulator) -> None:
        self._sim = simulator

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        return self._sim.load(hourly_index(start, end))


class DemoActualGenerationSource(DataSource):
    name = "demo.actual_generation"

    def __init__(self, simulator: EnergySimulator) -> None:
        self._sim = simulator

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        return self._sim.generation(hourly_index(start, end))
