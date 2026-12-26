"""Small synthetic inputs for the ML tests: not the demo simulator, to show that the forecast
works on any data with the right shape."""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.ml.data import ForecastInputs, inputs_from_frames
from app.ml.features import local_midnight

ZONES = {"NORD": 20000.0, "SUD": 8000.0}


def hours(start: date, days: int) -> pd.DatetimeIndex:
    return pd.date_range(
        local_midnight(start),
        local_midnight(start + timedelta(days=days)),
        freq="h",
        inclusive="left",
    ).as_unit("ns")


def temperature(idx: pd.DatetimeIndex, zone: str) -> np.ndarray:
    t = np.asarray(idx.asi8 // 3_600_000_000_000, dtype=float)
    local_hour = np.asarray(idx.tz_convert("Europe/Rome").hour, dtype=float)
    offset = 0.0 if zone == "NORD" else 4.0
    slow = 6.0 * np.sin(2 * np.pi * t / (24 * 23.0))
    return 14.0 + offset + slow + 5.0 * np.cos(2 * np.pi * (local_hour - 15) / 24)


def zone_load(idx: pd.DatetimeIndex, zone: str) -> np.ndarray:
    local = idx.tz_convert("Europe/Rome")
    hour = np.asarray(local.hour, dtype=float)
    weekend = np.isin(np.asarray(local.day_of_week), [5, 6])
    shape = 1.0 + 0.25 * np.sin(2 * np.pi * (hour - 6) / 24)
    temp = temperature(idx, zone)
    thermal = 1.0 + 0.03 * np.maximum(temp - 21, 0) + 0.01 * np.maximum(16 - temp, 0)
    return ZONES[zone] * shape * thermal * np.where(weekend, 0.93, 1.0)  # mild: no step at midnight


def frames(start: date, days: int) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Long frames like the database tables: load, weather observations, weather forecasts."""
    idx = hours(start, days)
    zone_frames = [
        pd.DataFrame({"ts": idx, "zone": z, "total_load_mw": zone_load(idx, z)}) for z in ZONES
    ]
    load = pd.concat(zone_frames, ignore_index=True)
    total = load.groupby("ts", as_index=False)["total_load_mw"].sum().assign(zone="ITALIA")
    load = pd.concat([load, total], ignore_index=True)
    obs = pd.concat(
        [pd.DataFrame({"ts": idx, "zone": z, "temperature_c": temperature(idx, z)}) for z in ZONES],
        ignore_index=True,
    )
    runs = idx[(idx.hour % 12) == 0]
    fc_rows = []
    for run in runs:
        target = pd.date_range(run + pd.Timedelta(hours=1), periods=60, freq="h")
        error = (run.value // 3_600_000_000_000 % 7) * 0.1  # each run has its own error
        for z in ZONES:
            fc_rows.append(
                pd.DataFrame(
                    {
                        "issued_at": run,
                        "available_at": run + pd.Timedelta(hours=5),
                        "ts": target,
                        "zone": z,
                        "temperature_c": temperature(target, z) + error,
                    }
                )
            )
    return load, obs, pd.concat(fc_rows, ignore_index=True)


def synthetic_inputs(start: date = date(2026, 1, 5), days: int = 120) -> ForecastInputs:
    return inputs_from_frames(*frames(start, days))
