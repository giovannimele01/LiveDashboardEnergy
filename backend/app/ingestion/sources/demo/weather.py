"""Synthetic weather: hourly temperature per market zone, observed and forecast.

Observed temperature = climate (yearly cycle) + daily cycle + anomalies (fronts and
anticyclones, partly shared across Italy) + covariate drift (heat waves, cold spells).

Forecasts are issued twice a day (00 and 12 UTC), become available 5 hours later and
cover the next 60 hours. Their error grows with the lead time, is smooth along the lead
time, partly shared across zones, and can be degraded by the "forecast" drift family.
Every forecast carries its issue and availability time, so that a model can be trained
only with the forecasts it would really have had (no leakage).

Pure function of (seed, time): the forecast for a given run and hour is always the same.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from app.ingestion.sources.demo import noise
from app.ingestion.sources.demo.drift import DriftModel

_YEAR_DAYS = 365.25
_COLDEST_DOY = 20.0

RUN_EVERY_H = 12  # runs at 00 and 12 UTC
AVAILABLE_AFTER_H = 5
HORIZON_H = 60


@dataclass(frozen=True)
class WeatherPoint:
    city: str
    jan_c: float  # mean temperature in January
    jul_c: float  # mean temperature in July
    half_range_winter_c: float  # half of the day/night swing
    half_range_summer_c: float


# One representative city per market zone (indicative climate values).
WEATHER_POINTS: dict[str, WeatherPoint] = {
    "NORD": WeatherPoint("Milano", 3.0, 24.5, 3.0, 5.5),
    "CNOR": WeatherPoint("Firenze", 6.0, 25.5, 3.5, 6.5),
    "CSUD": WeatherPoint("Roma", 8.0, 25.0, 3.5, 5.5),
    "SUD": WeatherPoint("Bari", 9.0, 25.5, 3.0, 4.5),
    "CALA": WeatherPoint("Reggio Calabria", 12.0, 27.0, 2.5, 4.0),
    "SICI": WeatherPoint("Palermo", 12.0, 26.5, 2.5, 3.5),
    "SARD": WeatherPoint("Cagliari", 10.5, 26.0, 3.5, 5.0),
}


def hours_of(idx: pd.DatetimeIndex) -> np.ndarray:
    """Whole hours since the Unix epoch (explicit unit: pandas may store s, ms, us or ns)."""
    return np.asarray(idx.as_unit("s").asi8 // 3600, dtype=np.int64)


def index_of(hours: np.ndarray) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(
        pd.to_datetime(np.asarray(hours, dtype=np.int64) * 3600, unit="s", utc=True)
    )


def _soft_limits(temp: np.ndarray) -> np.ndarray:
    """Compress the extremes: above 38 °C and below -12 °C values grow ever more slowly
    (at most ~45 °C and ~-20 °C), as real extremes do, even when a heat wave adds up with
    a strong anomaly."""
    hot = 38.0 + 7.0 * np.tanh((temp - 38.0) / 7.0)
    cold = -12.0 + 8.0 * np.tanh((temp + 12.0) / 8.0)
    return np.asarray(np.where(temp > 38.0, hot, np.where(temp < -12.0, cold, temp)))


def error_std_c(lead_h: np.ndarray) -> np.ndarray:
    """Standard deviation of the forecast error (°C) at a given lead time."""
    return np.asarray(0.6 + 0.03 * np.asarray(lead_h, dtype=np.float64))


class WeatherModel:
    def __init__(self, seed: int, drift: DriftModel) -> None:
        self.seed = seed
        self.drift = drift

    # ---- observed ----------------------------------------------------------------------

    def observed(self, idx: pd.DatetimeIndex) -> dict[str, np.ndarray]:
        """zone -> observed temperature (°C) at each hour of `idx`."""
        local = idx.tz_convert("Europe/Rome")
        doy = np.asarray(local.day_of_year, dtype=np.float64)
        hour = np.asarray(local.hour, dtype=np.float64)
        t = hours_of(idx).astype(np.float64)
        season = np.cos(2 * np.pi * (doy + hour / 24.0 - _COLDEST_DOY) / _YEAR_DAYS)
        summer01 = (1.0 - season) / 2.0  # 0 mid-January, 1 mid-July
        daily = np.cos(2 * np.pi * (hour - 15.0) / 24.0)  # warmest mid-afternoon
        national = 2.6 * noise.smooth(self.seed, "wx.national", t, 96.0)
        shift = self.drift.params_at(t)["temp_shift"]
        out = {}
        for zone, p in WEATHER_POINTS.items():
            mean, amp = (p.jan_c + p.jul_c) / 2.0, (p.jul_c - p.jan_c) / 2.0
            half_range = (
                p.half_range_winter_c + (p.half_range_summer_c - p.half_range_winter_c) * summer01
            )
            local_anomaly = 1.3 * noise.smooth(self.seed, f"wx.{zone}", t, 48.0)
            white = 0.25 * noise.normal(self.seed, f"wx.{zone}.white", t.astype(np.int64))
            out[zone] = mean - amp * season + half_range * daily + national + local_anomaly
            out[zone] = _soft_limits(out[zone] + white + shift)
        return out

    def observed_frame(self, idx: pd.DatetimeIndex) -> pd.DataFrame:
        temps = self.observed(idx)
        return pd.concat(
            [
                pd.DataFrame({"ts": idx, "zone": zone, "temperature_c": np.round(values, 2)})
                for zone, values in temps.items()
            ],
            ignore_index=True,
        )

    # ---- forecasts ---------------------------------------------------------------------

    def forecast_error(self, zone: str, run_h: np.ndarray, target_h: np.ndarray) -> np.ndarray:
        """Forecast minus observed temperature (°C) for runs issued at `run_h`."""
        run = np.asarray(run_h, dtype=np.int64)
        lead = np.asarray(target_h, dtype=np.float64) - run
        params = self.drift.params_at(np.asarray(run, dtype=np.float64).ravel())
        scale = params["wx_error_scale"].reshape(run.shape)
        bias = params["wx_bias"].reshape(run.shape)
        key = run // RUN_EVERY_H
        shared = noise.smooth_keyed(self.seed, "wxerr.national", key, lead, 18.0)
        local = noise.smooth_keyed(self.seed, f"wxerr.{zone}", key, lead, 12.0)
        return np.asarray(error_std_c(lead) * scale * (0.75 * shared + 0.66 * local) + bias)

    @staticmethod
    def runs_available_between(start: datetime, end: datetime) -> np.ndarray:
        """Issue times (hours) of the runs that became available in [start, end]."""
        first = int(np.ceil((start.timestamp() / 3600 - AVAILABLE_AFTER_H) / RUN_EVERY_H))
        last = int(np.floor((end.timestamp() / 3600 - AVAILABLE_AFTER_H) / RUN_EVERY_H))
        return np.arange(first, last + 1, dtype=np.int64) * RUN_EVERY_H

    @staticmethod
    def latest_run_available_at(at_h: np.ndarray) -> np.ndarray:
        """Issue time of the latest run available at each hour."""
        at = np.asarray(at_h, dtype=np.int64)
        return np.asarray((at - AVAILABLE_AFTER_H) // RUN_EVERY_H * RUN_EVERY_H)

    def forecast_frame(self, runs_h: np.ndarray) -> pd.DataFrame:
        """All forecasts of the given runs: issued_at, available_at, ts, zone, temperature_c."""
        runs = np.asarray(runs_h, dtype=np.int64)
        columns = ["issued_at", "available_at", "ts", "zone", "temperature_c"]
        if runs.size == 0:
            return pd.DataFrame(columns=columns)
        leads = np.arange(1, HORIZON_H + 1, dtype=np.int64)
        run_grid = np.repeat(runs, leads.size)
        target = run_grid + np.tile(leads, runs.size)
        # Observed temperatures over the whole span, then picked for each (run, lead).
        span = np.arange(target.min(), target.max() + 1, dtype=np.int64)
        observed = self.observed(index_of(span))
        pos = target - span[0]
        issued = index_of(run_grid)
        available = issued + timedelta(hours=AVAILABLE_AFTER_H)
        ts = index_of(target)
        frames = []
        for zone in WEATHER_POINTS:
            value = observed[zone][pos] + self.forecast_error(zone, run_grid, target)
            frames.append(
                pd.DataFrame(
                    {
                        "issued_at": issued,
                        "available_at": available,
                        "ts": ts,
                        "zone": zone,
                        "temperature_c": np.round(value, 2),
                    }
                )
            )
        return pd.concat(frames, ignore_index=True)[columns]
