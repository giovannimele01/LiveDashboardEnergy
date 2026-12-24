"""Synthetic hourly energy data: load per zone (actual + day-ahead forecast), generation per
source and weather (observed and forecast).

Load of each zone, hour by hour:

    base × level × calendar profile × (1 + thermal effect) − rooftop PV, × (1 + noise)

- calendar profile: daily shape by day type (workday, bridge, Saturday, Sunday/holiday),
  mid-August shutdown, Christmas period, winter evening lighting (`app.domain.calendar_it`);
- thermal effect: cooling above 22 °C and heating below 15 °C, on a temperature smoothed
  over the previous hours (buildings take time to heat up and cool down);
- rooftop PV ("behind the meter"): reduces the load measured on the grid on sunny hours;
  the installed capacity grows over time;
- drift: every parameter can move (see `drift.py`).

The day-ahead forecast (`forecast_load_mw`, Terna-style) is made on day D−1 with the
weather forecast available at 10:00 of D−1 and with concept parameters lagging two weeks
behind (a real forecaster adapts slowly): its error follows the weather forecast error.

Everything is a pure function of (seed, timestamp, manual drift events).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from app.domain.calendar_it import BRIDGE, HOLIDAY, LOCAL_TZ, SATURDAY, CalendarFrame
from app.domain.energy import TOTAL_ZONE
from app.ingestion.sources.demo import noise
from app.ingestion.sources.demo.drift import DriftConfig, DriftModel, ManualEvent
from app.ingestion.sources.demo.quality import MAX_STUCK_H, IncidentConfig, IncidentModel
from app.ingestion.sources.demo.weather import WeatherModel, hours_of, index_of

SIMULATOR_VERSION = 2

ZONE_BASE_MW: dict[str, float] = {
    "NORD": 21500.0,
    "CNOR": 3750.0,
    "CSUD": 5950.0,
    "SUD": 2830.0,
    "CALA": 770.0,
    "SICI": 2370.0,
    "SARD": 1100.0,
}
_BASE_TOTAL = sum(ZONE_BASE_MW.values())
# How much the mid-August shutdown hits each zone (industry is concentrated in the north).
_AUGUST_WEIGHT = {"NORD": 1.0, "CNOR": 0.8}
_DAY_LEVEL = {HOLIDAY: 0.8, SATURDAY: 0.9, BRIDGE: 0.93}
_DAY_AMPLITUDE = {HOLIDAY: 0.6, SATURDAY: 0.8}

# Rooftop PV at its peak, nationally, on a clear summer day of mid-2026; grows 8% a year.
_BTM_PEAK_MW = 3500.0
_BTM_REFERENCE = datetime(2026, 7, 1, tzinfo=UTC).timestamp() / 3600
_BTM_GROWTH = 0.08

_COOLING_THRESHOLD_C, _COOLING_PER_C = 22.0, 0.03
_HEATING_THRESHOLD_C, _HEATING_PER_C = 15.0, 0.008
_INERTIA_H, _WARMUP_H = 24.0, 96  # exponential smoothing of temperature, fixed window

# Concept parameters, as known by the day-ahead forecaster (two weeks of delay).
_CONCEPT = ("cooling_sensitivity", "btm_pv", "load_level", "weekday_level")
_FORECASTER_LAG_H = 14 * 24
_FORECAST_MADE_AT_LOCAL_H = 10  # on D−1, before the day-ahead auction closes at 12:00

_YEAR_DAYS = 365.25


def hourly_index(start: datetime, end: datetime) -> pd.DatetimeIndex:
    """Whole UTC hours within [start, end]."""
    first = pd.Timestamp(start).tz_convert("UTC").ceil("h")
    last = pd.Timestamp(end).tz_convert("UTC").floor("h")
    return pd.date_range(first, last, freq="h")


@dataclass
class _Inputs:
    """Everything the load model needs for an hourly index."""

    cal: CalendarFrame
    t: np.ndarray  # hours since the epoch (float)
    counter: np.ndarray  # same, as integers (noise counters)
    temp_mix: dict[str, np.ndarray]  # smoothed + instantaneous observed temperature
    solar_shape: np.ndarray  # 0..~1: daylight x season x clouds
    params: dict[str, np.ndarray]


class EnergySimulator:
    def __init__(
        self,
        seed: int,
        drift: DriftConfig | None = None,
        manual_events: Sequence[ManualEvent] = (),
        incidents: IncidentConfig | None = None,
    ) -> None:
        self.seed = seed
        self.drift = DriftModel(seed, drift, manual_events)
        self.weather = WeatherModel(seed, self.drift)
        # Without an explicit configuration the data is clean (tests, analysis).
        self.incidents = IncidentModel(seed, incidents or IncidentConfig(enabled=False))
        # Load and generation of the same interval share the zone loads (computed once).
        self._last: tuple[tuple[int, int], tuple[_Inputs, dict[str, Any]]] | None = None

    # ---- shared inputs ---------------------------------------------------------------

    def _inputs(self, idx: pd.DatetimeIndex) -> _Inputs:
        counter = hours_of(idx)
        t = counter.astype(np.float64)
        cal = CalendarFrame(idx)
        # Temperature smoothed over a fixed window before each hour (pure function).
        span = np.arange(counter.min() - _WARMUP_H, counter.max() + 1, dtype=np.int64)
        observed = self.weather.observed(index_of(span))
        lags = np.arange(_WARMUP_H + 1)
        kernel = np.exp(-lags / _INERTIA_H)
        kernel /= kernel.sum()
        pos = counter - span[0]
        temp_mix = {}
        for zone, temps in observed.items():
            smoothed = np.convolve(temps, kernel)[: temps.size]  # causal: past hours only
            temp_mix[zone] = 0.7 * smoothed[pos] + 0.3 * temps[pos]
        return _Inputs(
            cal=cal,
            t=t,
            counter=counter,
            temp_mix=temp_mix,
            solar_shape=self._solar_shape(cal, t),
            params=self.drift.params_at(t),
        )

    def _solar_shape(self, cal: CalendarFrame, t: np.ndarray) -> np.ndarray:
        summer = np.cos(2 * np.pi * (cal.doy - 172.0) / _YEAR_DAYS)  # +1 June, -1 December
        day_length = 12.0 + 3.0 * summer
        sunrise = 13.0 - day_length / 2.0
        daylight = np.clip(np.sin((cal.hour - sunrise) / day_length * np.pi), 0.0, None)
        clouds = np.clip(1.0 - 0.3 * noise.smooth(self.seed, "solar.clouds", t, 20.0), 0.25, 1.2)
        return np.asarray(daylight * (1.0 + 0.3 * summer) / 1.3 * clouds)

    # ---- load model ------------------------------------------------------------------

    def _calendar_factor(
        self, cal: CalendarFrame, zone: str, weekday_level: np.ndarray
    ) -> np.ndarray:
        swing = np.sin((cal.hour - 8.0) / 24.0 * 2 * np.pi)
        evening = np.exp(-(((cal.hour - 19.5) / 2.0) ** 2))
        amplitude = np.ones_like(cal.hour)
        level = np.where(np.isin(cal.day_type, (HOLIDAY, SATURDAY)), 1.0, weekday_level)
        for day_type, value in _DAY_AMPLITUDE.items():
            amplitude = np.where(cal.day_type == day_type, value, amplitude)
        for day_type, value in _DAY_LEVEL.items():
            level = np.where(cal.day_type == day_type, level * value, level)
        winter = (1.0 + np.cos(2 * np.pi * (cal.doy - 15.0) / _YEAR_DAYS)) / 2.0
        daily = 1.0 + amplitude * (0.22 * swing + 0.05 * evening) + 0.04 * winter * evening
        august = 1.0 - 0.15 * cal.august * _AUGUST_WEIGHT.get(zone, 0.6)
        christmas = np.where(cal.christmas & (cal.day_type != HOLIDAY), 0.9, 1.0)
        return np.asarray(daily * level * august * christmas)

    @staticmethod
    def _thermal_factor(
        temp: np.ndarray, hour: np.ndarray, cooling_sensitivity: np.ndarray
    ) -> np.ndarray:
        daytime = np.clip(np.sin((hour - 6.0) / 16.0 * np.pi), 0.0, None)
        cooling = (
            _COOLING_PER_C
            * cooling_sensitivity
            * np.maximum(0.0, temp - _COOLING_THRESHOLD_C)
            * (0.7 + 0.3 * daytime)
        )
        heating = _HEATING_PER_C * np.maximum(0.0, _HEATING_THRESHOLD_C - temp)
        return np.asarray(1.0 + cooling + heating)

    @staticmethod
    def _btm_mw(
        zone: str, t: np.ndarray, solar_shape: np.ndarray, btm_pv: np.ndarray
    ) -> np.ndarray:
        growth = np.exp(_BTM_GROWTH * (t - _BTM_REFERENCE) / (_YEAR_DAYS * 24))
        share = ZONE_BASE_MW[zone] / _BASE_TOTAL
        return np.asarray(_BTM_PEAK_MW * share * growth * btm_pv * solar_shape)

    def _expected(
        self, x: _Inputs, zone: str, temp: np.ndarray, params: dict[str, np.ndarray]
    ) -> np.ndarray:
        """Load without random shocks, for given temperatures and concept parameters."""
        demand = (
            ZONE_BASE_MW[zone]
            * params["load_level"]
            * self._calendar_factor(x.cal, zone, params["weekday_level"])
            * self._thermal_factor(temp, x.cal.hour, params["cooling_sensitivity"])
        )
        return np.asarray(demand - self._btm_mw(zone, x.t, x.solar_shape, params["btm_pv"]))

    def _forecast_runs(self, idx: pd.DatetimeIndex) -> np.ndarray:
        """Weather run used by the day-ahead forecast of each hour (10:00 local of D−1)."""
        local_days = idx.tz_convert(LOCAL_TZ).normalize()
        made_at = local_days - pd.Timedelta(days=1) + pd.Timedelta(hours=_FORECAST_MADE_AT_LOCAL_H)
        made_at = made_at.tz_convert("UTC")
        return self.weather.latest_run_available_at(hours_of(pd.DatetimeIndex(made_at)))

    def _zone_loads(
        self, idx: pd.DatetimeIndex
    ) -> tuple[_Inputs, dict[str, tuple[np.ndarray, np.ndarray]]]:
        key = (int(hours_of(idx[:1])[0]), int(hours_of(idx[-1:])[0]))
        if self._last is not None and self._last[0] == key and len(idx) == key[1] - key[0] + 1:
            return self._last[1]
        result = self._compute_zone_loads(idx)
        self._last = (key, result)
        return result

    def _compute_zone_loads(
        self, idx: pd.DatetimeIndex
    ) -> tuple[_Inputs, dict[str, tuple[np.ndarray, np.ndarray]]]:
        """zone -> (actual MW, day-ahead forecast MW)."""
        x = self._inputs(idx)
        p = x.params
        lagged = self.drift.params_at(x.t - _FORECASTER_LAG_H)
        forecaster = {**p, **{k: lagged[k] for k in _CONCEPT}}
        runs = self._forecast_runs(idx)
        vol = p["volatility"]
        national = 0.012 * noise.smooth(self.seed, "load.national", x.t, 36.0)
        out = {}
        for zone in ZONE_BASE_MW:
            shock = (
                national
                + 0.012 * noise.smooth(self.seed, f"load.{zone}", x.t, 10.0)
                + 0.005 * noise.normal(self.seed, f"load.{zone}.white", x.counter)
            )
            actual = self._expected(x, zone, x.temp_mix[zone], p) * (1.0 + vol * shock)
            # The forecaster sees the forecast temperature, not the observed one.
            temp_error = self.weather.forecast_error(zone, runs, x.counter)
            forecast_temp = x.temp_mix[zone] + 0.85 * temp_error
            forecast_error = (
                p["forecast_bias"]
                + 0.006 * noise.smooth(self.seed, f"forecast.{zone}", x.t, 8.0)
                + 0.003 * noise.normal(self.seed, f"forecast.{zone}.white", x.counter)
            )
            forecast = self._expected(x, zone, forecast_temp, forecaster) * (1.0 + forecast_error)
            out[zone] = (np.clip(actual, 0.0, None), np.clip(forecast, 0.0, None))
        return x, out

    # ---- public datasets ---------------------------------------------------------------

    def load(self, idx: pd.DatetimeIndex, now: datetime | None = None) -> pd.DataFrame:
        """Actual and day-ahead forecast load per zone, as published at `now`.

        With incidents enabled some zone values are missing, wrong or not yet published at
        `now` (None = everything published); the national total sums the published zones.
        """
        columns = ["ts", "zone", "total_load_mw", "forecast_load_mw"]
        if idx.empty:
            return pd.DataFrame(columns=columns)
        # A few hours earlier too, so that a stuck value started before `idx` is known.
        ext = pd.date_range(idx[0] - timedelta(hours=MAX_STUCK_H), idx[-1], freq="h")
        _, zones = self._zone_loads(ext)
        now_h = None if now is None else int(now.timestamp() // 3600)
        published, visible = self.incidents.apply(
            hours_of(ext), {z: a for z, (a, _) in zones.items()}, now_h
        )
        keep = ext.isin(idx) & visible
        total_actual = np.nansum(np.vstack(list(published.values())), axis=0)
        total_forecast = np.sum([f for _, f in zones.values()], axis=0)
        series = {z: (published[z], zones[z][1]) for z in zones}
        series[TOTAL_ZONE] = (total_actual, total_forecast)
        frames = []
        for zone, (actual, forecast) in series.items():
            rows = keep & ~np.isnan(actual)
            frames.append(
                pd.DataFrame(
                    {
                        "ts": ext[rows],
                        "zone": zone,
                        "total_load_mw": actual[rows].round(3),
                        "forecast_load_mw": forecast[rows].round(3),
                    }
                )
            )
        return pd.concat(frames, ignore_index=True)[columns]

    def generation(self, idx: pd.DatetimeIndex) -> pd.DataFrame:
        if idx.empty:
            return pd.DataFrame(columns=["ts", "source", "generation_gwh"])
        # Same extended interval as `load`, so that the zone loads are computed only once.
        ext = pd.date_range(idx[0] - timedelta(hours=MAX_STUCK_H), idx[-1], freq="h")
        x_ext, zones_ext = self._zone_loads(ext)
        keep = ext.isin(idx)
        x = _Inputs(
            cal=CalendarFrame(idx),
            t=x_ext.t[keep],
            counter=x_ext.counter[keep],
            temp_mix={z: v[keep] for z, v in x_ext.temp_mix.items()},
            solar_shape=x_ext.solar_shape[keep],
            params={k: v[keep] for k, v in x_ext.params.items()},
        )
        regime = x.params
        load_gwh = np.sum([a[keep] for a, _ in zones_ext.values()], axis=0) / 1000.0  # MWh->GWh

        solar = 10.5 * x.solar_shape * 1.3 * regime["solar"]
        wind_noise = np.exp(0.45 * noise.smooth(self.seed, "wind", x.t, 16.0))
        wind = np.clip(2.4 * wind_noise * regime["wind"], 0, 9)
        spring_melt = 1.0 + 0.25 * np.cos(2 * np.pi * (x.cal.doy - 150.0) / _YEAR_DAYS)
        hydro_noise = 1.0 + 0.1 * noise.smooth(self.seed, "hydro", x.t, 96.0)
        hydro = 4.5 * spring_melt * hydro_noise * regime["hydro"]
        geothermal = 0.62 * (1.0 + 0.01 * noise.normal(self.seed, "geothermal", x.counter))
        self_consumption = 0.022 * load_gwh
        imports = load_gwh * 0.13 * (1.0 + 0.1 * noise.smooth(self.seed, "imports", x.t, 48.0))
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

    def weather_observations(self, idx: pd.DatetimeIndex) -> pd.DataFrame:
        if idx.empty:
            return pd.DataFrame(columns=["ts", "zone", "temperature_c"])
        return self.weather.observed_frame(idx)

    def weather_forecasts(self, start: datetime, end: datetime) -> pd.DataFrame:
        """Forecast runs that became available in [start, end]."""
        return self.weather.forecast_frame(self.weather.runs_available_between(start, end))


def simulated_now(last_hour: datetime) -> datetime:
    """The simulated clock: the hour after the last generated one."""
    return last_hour + timedelta(hours=1)
