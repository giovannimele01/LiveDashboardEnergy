"""Inputs of the load forecast: national and zone load, observed and forecast temperature.

Plain SQL with bound parameters; the point-in-time logic (what was known when) lives in
`app.ml.features`, which receives these rows.
"""

from datetime import datetime

import pandas as pd
from sqlalchemy import Connection, TextClause, text

_LOAD_SQL = text(
    """
    SELECT ts, zone, total_load_mw
    FROM load
    WHERE ts >= :start AND ts < :end AND total_load_mw IS NOT NULL
    ORDER BY ts, zone
    """
)

_WEATHER_OBSERVATION_SQL = text(
    """
    SELECT ts, zone, temperature_c
    FROM weather_observation
    WHERE ts >= :start AND ts < :end AND temperature_c IS NOT NULL
    ORDER BY ts, zone
    """
)

_WEATHER_FORECAST_SQL = text(
    """
    SELECT issued_at, available_at, ts, zone, temperature_c
    FROM weather_forecast
    WHERE ts >= :start AND ts < :end AND temperature_c IS NOT NULL
    ORDER BY available_at, ts, zone
    """
)


def _frame(conn: Connection, sql: TextClause, start: datetime, end: datetime) -> pd.DataFrame:
    result = conn.execute(sql, {"start": start, "end": end})
    return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


def load_by_zone(conn: Connection, start: datetime, end: datetime) -> pd.DataFrame:
    """ts, zone, total_load_mw (every zone, the national total included)."""
    return _frame(conn, _LOAD_SQL, start, end)


def weather_observations(conn: Connection, start: datetime, end: datetime) -> pd.DataFrame:
    """ts, zone, temperature_c."""
    return _frame(conn, _WEATHER_OBSERVATION_SQL, start, end)


def weather_forecasts(conn: Connection, start: datetime, end: datetime) -> pd.DataFrame:
    """issued_at, available_at, ts, zone, temperature_c for target hours in [start, end)."""
    return _frame(conn, _WEATHER_FORECAST_SQL, start, end)
