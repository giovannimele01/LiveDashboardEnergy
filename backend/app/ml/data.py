"""The inputs of the forecast, in the shape used by the feature engineering."""

from dataclasses import dataclass
from datetime import datetime

import pandas as pd
from sqlalchemy import Engine

from app.db.repositories import ml_inputs
from app.domain.energy import TOTAL_ZONE


def utc_index(values: pd.Series) -> pd.DatetimeIndex:
    """Timestamps as a UTC DatetimeIndex in nanoseconds (sources may use other units)."""
    return pd.DatetimeIndex(pd.to_datetime(values, utc=True)).as_unit("ns")


@dataclass(frozen=True)
class ForecastInputs:
    """Everything the forecast may read, as known at some moment.

    - `load`: national load (MW), hourly UTC index; missing hours are simply absent.
    - `zone_load`: load per zone (MW), index ts, one column per zone (weights of the zones).
    - `weather_obs`: observed temperature (°C), index ts, one column per zone.
    - `weather_fc`: temperature forecasts, columns issued_at, available_at, ts, zone,
      temperature_c. `available_at` decides which forecasts a decision may use.
    """

    load: pd.Series
    zone_load: pd.DataFrame
    weather_obs: pd.DataFrame
    weather_fc: pd.DataFrame

    @property
    def zones(self) -> list[str]:
        return [str(z) for z in self.weather_obs.columns]


def inputs_from_frames(
    load: pd.DataFrame,
    weather_obs: pd.DataFrame,
    weather_fc: pd.DataFrame,
    total_zone: str = TOTAL_ZONE,
) -> ForecastInputs:
    """Build the inputs from long frames (the rows of the `load` and weather tables)."""
    load = load.assign(ts=utc_index(load["ts"]), total_load_mw=load["total_load_mw"].astype(float))
    national = load[load["zone"] == total_zone].set_index("ts")["total_load_mw"].sort_index()
    zones = load[load["zone"] != total_zone].pivot_table(
        index="ts", columns="zone", values="total_load_mw", aggfunc="mean"
    )
    obs = weather_obs.assign(ts=utc_index(weather_obs["ts"])).pivot_table(
        index="ts", columns="zone", values="temperature_c", aggfunc="mean"
    )
    fc = weather_fc.assign(
        issued_at=utc_index(weather_fc["issued_at"]),
        available_at=utc_index(weather_fc["available_at"]),
        ts=utc_index(weather_fc["ts"]),
        temperature_c=weather_fc["temperature_c"].astype(float),
    )
    return ForecastInputs(
        load=national.rename("load_mw"),
        zone_load=zones.sort_index(),
        weather_obs=obs.sort_index(),
        weather_fc=fc[["issued_at", "available_at", "ts", "zone", "temperature_c"]],
    )


def read_inputs(engine: Engine, start: datetime, end: datetime) -> ForecastInputs:
    """Inputs stored in the database for target hours in [start, end)."""
    with engine.connect() as conn:
        return inputs_from_frames(
            ml_inputs.load_by_zone(conn, start, end),
            ml_inputs.weather_observations(conn, start, end),
            ml_inputs.weather_forecasts(conn, start, end),
        )
