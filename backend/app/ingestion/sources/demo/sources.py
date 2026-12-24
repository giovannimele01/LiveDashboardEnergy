"""Demo data sources: synthetic hourly data from the seeded simulator.

They emit data already in the internal schema (identity transform), which also shows that
the pipeline does not depend on the Terna format. The simulator is a pure function of
(seed, time): re-extracting an interval returns the same values, except for load hours
whose publication is delayed past the end of the interval (the extraction "now").
"""

from datetime import datetime

import pandas as pd

from app.ingestion.base import DataSource
from app.ingestion.sources.demo.simulator import EnergySimulator, hourly_index


class _DemoSource(DataSource):
    def __init__(self, simulator: EnergySimulator) -> None:
        self._sim = simulator


class DemoTotalLoadSource(_DemoSource):
    name = "demo.total_load"

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        return self._sim.load(hourly_index(start, end), now=end)


class DemoActualGenerationSource(_DemoSource):
    name = "demo.actual_generation"

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        return self._sim.generation(hourly_index(start, end))


class DemoWeatherObservationSource(_DemoSource):
    name = "demo.weather_observation"

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        return self._sim.weather_observations(hourly_index(start, end))


class DemoWeatherForecastSource(_DemoSource):
    """Weather forecast runs that became available in the interval."""

    name = "demo.weather_forecast"

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        return self._sim.weather_forecasts(start, end)
