"""Synthetic hourly energy data: load per zone (actual + forecast) and generation per source.

Each value is a pure function of (seed, timestamp):
    deterministic shape (daily, weekly and yearly seasonality)
    x drift regime (see `drift.py`)
    x seeded noise, both autocorrelated (weather-like) and white.
The generation mix is tied to the national load: thermal plants cover what renewables and
imports do not, so a drift in solar or load also moves the thermal output.
"""

from datetime import datetime

import numpy as np
import pandas as pd

from app.domain.energy import TOTAL_ZONE
from app.ingestion.sources.demo import noise
from app.ingestion.sources.demo.drift import DriftConfig, DriftModel

ZONE_BASE_MW: dict[str, float] = {
    "NORD": 20000.0,
    "CNOR": 3500.0,
    "CSUD": 5500.0,
    "SUD": 2600.0,
    "CALA": 700.0,
    "SICI": 2200.0,
    "SARD": 1000.0,
}

_HOUR_S = 3600
_YEAR_DAYS = 365.25


def hourly_index(start: datetime, end: datetime) -> pd.DatetimeIndex:
    """Whole UTC hours within [start, end]."""
    first = pd.Timestamp(start).tz_convert("UTC").ceil("h")
    last = pd.Timestamp(end).tz_convert("UTC").floor("h")
    return pd.date_range(first, last, freq="h")


class _Calendar:
    """Time features of an hourly index, in local time (Europe/Rome)."""

    def __init__(self, idx: pd.DatetimeIndex) -> None:
        local = idx.tz_convert("Europe/Rome")
        # Explicit unit: pandas may store timestamps in ns, us or s depending on the input.
        seconds = np.asarray(idx.as_unit("s").asi8, dtype=np.int64)
        self.counter = seconds // _HOUR_S  # hours since the Unix epoch
        self.t = self.counter.astype(np.float64)
        self.hour = np.asarray(local.hour, dtype=np.float64)
        self.dow = np.asarray(local.day_of_week)
        self.doy = np.asarray(local.day_of_year, dtype=np.float64)


class EnergySimulator:
    def __init__(self, seed: int, drift: DriftConfig | None = None) -> None:
        self.seed = seed
        self.drift = DriftModel(seed, drift)

    def _smooth(self, stream: str, cal: _Calendar, period_h: float) -> np.ndarray:
        return noise.smooth(self.seed, stream, cal.t, period_h)

    def _white(self, stream: str, cal: _Calendar) -> np.ndarray:
        return noise.normal(self.seed, stream, cal.counter)

    def _zone_loads(
        self, cal: _Calendar, regime: dict[str, np.ndarray]
    ) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        """zone -> (actual MW, forecast MW)."""
        swing = np.sin((cal.hour - 8.0) / 24.0 * 2 * np.pi)
        evening = np.exp(-(((cal.hour - 19.5) / 2.0) ** 2))
        daily = 1.0 + regime["daily_amplitude"] * (0.22 * swing + 0.05 * evening)
        weekly = np.select([cal.dow == 5, cal.dow == 6], [0.9, 0.8], 1.0)
        # Two peaks a year: mid-January (heating) and mid-July (air conditioning).
        seasonal = 1.0 + 0.07 * np.cos(4 * np.pi * (cal.doy - 15.0) / _YEAR_DAYS)
        expected_shape = daily * weekly * seasonal * regime["load_level"]

        vol = regime["volatility"]
        national_weather = 0.03 * self._smooth("load.national", cal, 36.0)
        out = {}
        for zone, base in ZONE_BASE_MW.items():
            expected = base * expected_shape
            shock = (
                national_weather
                + 0.02 * self._smooth(f"load.{zone}", cal, 10.0)
                + 0.006 * self._white(f"load.{zone}.white", cal)
            )
            actual = np.clip(expected * (1.0 + vol * shock), 0.0, None)
            # The forecaster sees the expected curve, not the shocks: its error is the shock
            # plus a regime-dependent bias (concept drift) plus its own noise.
            forecast_error = (
                regime["forecast_bias"]
                + 0.012 * self._smooth(f"forecast.{zone}", cal, 8.0)
                + 0.004 * self._white(f"forecast.{zone}.white", cal)
            )
            forecast = np.clip(expected * (1.0 + forecast_error), 0.0, None)
            out[zone] = (actual, forecast)
        return out

    def load(self, idx: pd.DatetimeIndex) -> pd.DataFrame:
        cal = _Calendar(idx)
        zones = self._zone_loads(cal, self.drift.params_at(cal.t))
        total_actual = np.sum([a for a, _ in zones.values()], axis=0)
        total_forecast = np.sum([f for _, f in zones.values()], axis=0)
        zones[TOTAL_ZONE] = (total_actual, total_forecast)
        return pd.concat(
            [
                pd.DataFrame(
                    {
                        "ts": idx,
                        "zone": zone,
                        "total_load_mw": actual.round(3),
                        "forecast_load_mw": forecast.round(3),
                    }
                )
                for zone, (actual, forecast) in zones.items()
            ],
            ignore_index=True,
        )

    def generation(self, idx: pd.DatetimeIndex) -> pd.DataFrame:
        cal = _Calendar(idx)
        regime = self.drift.params_at(cal.t)
        zones = self._zone_loads(cal, regime)
        load_gwh = np.sum([a for a, _ in zones.values()], axis=0) / 1000.0  # 1h at MW

        summer = np.cos(2 * np.pi * (cal.doy - 172.0) / _YEAR_DAYS)  # +1 June, -1 December
        day_length = 12.0 + 3.0 * summer
        sunrise = 13.0 - day_length / 2.0
        daylight = np.clip(np.sin((cal.hour - sunrise) / day_length * np.pi), 0.0, None)
        clouds = np.clip(1.0 - 0.3 * self._smooth("solar.clouds", cal, 20.0), 0.25, 1.2)
        solar = 10.5 * daylight * (1.0 + 0.3 * summer) * clouds * regime["solar"]

        wind = np.clip(2.4 * np.exp(0.45 * self._smooth("wind", cal, 16.0)) * regime["wind"], 0, 9)

        spring_melt = 1.0 + 0.25 * np.cos(2 * np.pi * (cal.doy - 150.0) / _YEAR_DAYS)
        hydro_noise = 1.0 + 0.1 * self._smooth("hydro", cal, 96.0)
        hydro = 4.5 * spring_melt * hydro_noise * regime["hydro"]

        geothermal = 0.62 * (1.0 + 0.01 * self._white("geothermal", cal))
        self_consumption = 0.022 * load_gwh
        imports = load_gwh * 0.13 * (1.0 + 0.1 * self._smooth("imports", cal, 48.0))
        renewables = solar + wind + hydro + geothermal
        thermal = np.clip(load_gwh - imports - renewables + self_consumption, 1.5, None)

        series = {
            "THERMAL": thermal,
            "HYDRO": hydro,
            "WIND": wind,
            "SOLAR": solar,
            "GEOTHERMAL": geothermal,
            "SELF_CONSUMPTION": self_consumption,
        }
        return pd.concat(
            [
                pd.DataFrame({"ts": idx, "source": src, "generation_gwh": np.round(values, 4)})
                for src, values in series.items()
            ],
            ignore_index=True,
        )
