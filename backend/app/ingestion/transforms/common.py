import pandas as pd


def to_number(series: pd.Series) -> pd.Series:
    """Terna returns numbers as strings; accept both '.' and ',' as decimal separator."""
    return pd.to_numeric(
        series.astype(str).str.strip().str.replace(",", ".", regex=False), errors="coerce"
    )


def terna_ts_to_utc(raw: pd.DataFrame) -> pd.Series:
    """Combine Terna's local `date` and `date_offset` (+hh:mm) into a UTC timestamp."""
    local = raw["date"].astype(str).str.strip()
    if "date_offset" in raw.columns:
        with_offset = local + raw["date_offset"].astype(str).str.strip()
        return pd.to_datetime(with_offset, format="%Y-%m-%d %H:%M:%S%z", utc=True, errors="coerce")
    naive = pd.to_datetime(local, format="%Y-%m-%d %H:%M:%S", errors="coerce")
    return naive.dt.tz_localize("Europe/Rome", ambiguous="NaT", nonexistent="NaT").dt.tz_convert(
        "UTC"
    )


def identity(raw: pd.DataFrame) -> pd.DataFrame:
    return raw
