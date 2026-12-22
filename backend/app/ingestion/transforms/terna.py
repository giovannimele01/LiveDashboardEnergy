"""Mapping from Terna response records to the internal schema."""

import pandas as pd

from app.ingestion.transforms.common import terna_ts_to_utc, to_number

TERNA_ZONE_MAP = {
    "North": "NORD",
    "Centre-North": "CNOR",
    "Centre-South": "CSUD",
    "South": "SUD",
    "Calabria": "CALA",
    "Sicily": "SICI",
    "Sardinia": "SARD",
    "Italy": "ITALIA",
}

TERNA_SOURCE_MAP = {
    "Thermal": "THERMAL",
    "Hydro": "HYDRO",
    "Wind": "WIND",
    "Photovoltaic": "SOLAR",
    "Geothermal": "GEOTHERMAL",
    "Self-consumption": "SELF_CONSUMPTION",
}

LOAD_COLUMNS = ["ts", "zone", "total_load_mw", "forecast_load_mw"]
GENERATION_COLUMNS = ["ts", "source", "generation_gwh"]


def _map_codes(series: pd.Series, mapping: dict[str, str]) -> pd.Series:
    # Unknown values are kept as-is so validation can reject and log them.
    return series.astype(str).str.strip().map(lambda v: mapping.get(v, v))


def transform_total_load(raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty:
        return pd.DataFrame(columns=LOAD_COLUMNS)
    return pd.DataFrame(
        {
            "ts": terna_ts_to_utc(raw),
            "zone": _map_codes(raw["bidding_zone"], TERNA_ZONE_MAP),
            "total_load_mw": to_number(raw["total_load_MW"]),
            "forecast_load_mw": to_number(raw["forecast_total_load_MW"])
            if "forecast_total_load_MW" in raw.columns
            else None,
        }
    )[LOAD_COLUMNS]


def transform_actual_generation(raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty:
        return pd.DataFrame(columns=GENERATION_COLUMNS)
    return pd.DataFrame(
        {
            "ts": terna_ts_to_utc(raw),
            "source": _map_codes(raw["primary_source"], TERNA_SOURCE_MAP),
            "generation_gwh": to_number(raw["actual_generation_GWh"]),
        }
    )[GENERATION_COLUMNS]
