import pandas as pd

from app.ingestion.transforms.terna import transform_actual_generation, transform_total_load
from app.ingestion.validation.schema import GENERATION_SCHEMA, LOAD_SCHEMA, validate


def test_total_load_transform_maps_zones_and_converts_to_utc(load_fixture):
    raw = pd.DataFrame(load_fixture("total_load.json")["total_load"])
    df = transform_total_load(raw)

    assert list(df.columns) == ["ts", "zone", "total_load_mw", "forecast_load_mw"]
    # 23:45 at +02:00 is 21:45 UTC
    assert (df["ts"] == pd.Timestamp("2026-06-10 21:45:00", tz="UTC")).all()
    assert set(df["zone"]) == {"CALA", "CNOR", "CSUD", "NORD", "Atlantis"}
    assert df.loc[df["zone"] == "CSUD", "total_load_mw"].item() == 5033.597


def test_total_load_validation_rejects_unknown_zone(load_fixture):
    raw = pd.DataFrame(load_fixture("total_load.json")["total_load"])
    result = validate(transform_total_load(raw), LOAD_SCHEMA)

    assert len(result.valid) == 4
    assert result.reasons_summary() == {"value not allowed in zone": 1}


def test_actual_generation_transform(load_fixture):
    raw = pd.DataFrame(load_fixture("actual_generation.json")["actual_generation"])
    df = transform_actual_generation(raw)
    result = validate(df, GENERATION_SCHEMA)

    assert result.rejected.empty
    assert set(df["source"]) == {"THERMAL", "HYDRO", "GEOTHERMAL", "SOLAR"}
    assert df.loc[df["source"] == "GEOTHERMAL", "generation_gwh"].item() == 0.61  # comma decimal
    assert (df["ts"] == pd.Timestamp("2026-02-12 22:00:00", tz="UTC")).all()


def test_empty_raw_gives_empty_frame_with_schema_columns():
    df = transform_total_load(pd.DataFrame())
    assert df.empty
    assert validate(df, LOAD_SCHEMA).valid.empty


def test_validation_drops_duplicate_keys():
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    df = pd.DataFrame({"ts": [ts, ts], "source": ["WIND", "WIND"], "generation_gwh": [1.0, 2.0]})
    result = validate(df, GENERATION_SCHEMA)
    assert len(result.valid) == 1
    assert result.valid["generation_gwh"].item() == 2.0
    assert result.reasons_summary() == {"duplicate key": 1}
