"""Synthetic, deterministic data for running the dashboard without Terna credentials.

Demo sources emit data already in the internal schema (identity transform), which also
shows that the pipeline does not depend on the Terna format.
"""

from datetime import datetime

import numpy as np
import pandas as pd

from app.ingestion.base import DataSource

_ZONE_BASE_MW = {
    "NORD": 20000.0,
    "CNOR": 3500.0,
    "CSUD": 5500.0,
    "SUD": 2600.0,
    "CALA": 700.0,
    "SICI": 2200.0,
    "SARD": 1000.0,
}


def _index(start: datetime, end: datetime, freq: str) -> pd.DatetimeIndex:
    first = pd.Timestamp(start).tz_convert("UTC").floor(freq)
    return pd.date_range(first, pd.Timestamp(end).tz_convert("UTC"), freq=freq)


def _local_hour(idx: pd.DatetimeIndex) -> np.ndarray:
    local = idx.tz_convert("Europe/Rome")
    return np.asarray(local.hour + local.minute / 60.0, dtype=float)


def _weekly_factor(idx: pd.DatetimeIndex) -> np.ndarray:
    dow = np.asarray(idx.tz_convert("Europe/Rome").day_of_week)
    return np.where(dow >= 5, 0.85, 1.0)


class DemoTotalLoadSource(DataSource):
    name = "demo.total_load"

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        idx = _index(start, end, "15min")
        hours = _local_hour(idx)
        epoch_h = np.asarray(idx.asi8 // 3_600_000_000_000, dtype=float)
        daily = 1.0 + 0.22 * np.sin((hours - 8.0) / 24.0 * 2 * np.pi)
        weekly = _weekly_factor(idx)
        frames = []
        total = np.zeros(len(idx))
        for i, (zone, base) in enumerate(_ZONE_BASE_MW.items()):
            noise = 1.0 + 0.03 * np.sin(epoch_h / (7.0 + i)) + 0.02 * np.cos(epoch_h / 3.1)
            load = base * daily * weekly * noise
            total += load
            frames.append(self._frame(idx, zone, load, epoch_h, i))
        frames.append(self._frame(idx, "ITALIA", total, epoch_h, 99))
        return pd.concat(frames, ignore_index=True)

    @staticmethod
    def _frame(
        idx: pd.DatetimeIndex, zone: str, load: np.ndarray, epoch_h: np.ndarray, seed: int
    ) -> pd.DataFrame:
        forecast = load * (1.0 + 0.025 * np.sin(epoch_h / (5.0 + seed % 7)))
        return pd.DataFrame(
            {
                "ts": idx,
                "zone": zone,
                "total_load_mw": load.round(3),
                "forecast_load_mw": forecast.round(3),
            }
        )


class DemoActualGenerationSource(DataSource):
    name = "demo.actual_generation"

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        idx = _index(start, end, "1h")
        hours = _local_hour(idx)
        epoch_h = np.asarray(idx.asi8 // 3_600_000_000_000, dtype=float)
        daylight = np.clip(np.sin((hours - 6.0) / 14.0 * np.pi), 0.0, None)
        series = {
            "THERMAL": 13.0 + 3.0 * np.sin((hours - 10.0) / 24.0 * 2 * np.pi),
            "HYDRO": 4.5 + 0.8 * np.sin(epoch_h / 50.0),
            "WIND": 2.2 + 1.8 * np.sin(epoch_h / 17.0) ** 2,
            "SOLAR": 9.0 * daylight * (0.8 + 0.2 * np.cos(epoch_h / 40.0)),
            "GEOTHERMAL": np.full(len(idx), 0.62),
            "SELF_CONSUMPTION": 0.75 + 0.05 * np.sin(epoch_h / 9.0),
        }
        return pd.concat(
            [
                pd.DataFrame({"ts": idx, "source": src, "generation_gwh": values.round(4)})
                for src, values in series.items()
            ],
            ignore_index=True,
        )
