"""The load forecaster: one XGBoost model for all the hours of the day (spec 0002, §4.2, §6).

The target is relative to a recent level (mean load of the last 7 days by default, or of
D-1): trees do not extrapolate, and a relative target absorbs a permanent change of the load
level at once. Load lags enter relative to the same level. The prediction goes back to MW by
multiplying by the level. The backtest on three seeds (spec 0002, §15) found the two levels
equivalent and both better than the target in MW; the weekly level is the steadier one when
D-1 is a holiday.

The zone temperatures are weighed with the load share of each zone in the training window;
the weights are stored with the model, so that training and production use the same ones.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np
import pandas as pd
import xgboost as xgb

from app.ml.features import WEATHER_FEATURES

Target = Literal["relative", "raw"]
Level = Literal["week", "d1"]

CALENDAR_FEATURES = (
    "hour",
    "dow",
    "doy",
    "day_type",
    "day_type_d1",
    "day_type_d6",
    "august",
    "christmas",
)
LOAD_FEATURES = ("lag48", "lag168", "d1_mean", "d1_max", "d1_min", "level_week")
# Rows without these cannot be predicted by the model (the benchmark is used instead).
REQUIRED_INPUTS = ("lag48", "lag168", "d1_mean", "level_week", "temp_*")

# Native XGBoost parameters (no scikit-learn wrapper: one dependency less).
DEFAULT_PARAMS: dict[str, Any] = {
    "objective": "reg:squarederror",
    "eta": 0.05,
    "max_depth": 6,
    "min_child_weight": 5,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "tree_method": "hist",
    "seed": 0,
}
DEFAULT_ROUNDS = 500

# Files of a saved model (see LoadForecaster.save): the booster in the portable XGBoost JSON
# format and the metadata needed to rebuild the same inputs.
BOOSTER_FILE = "model.json"
META_FILE = "meta.json"
FORMAT_VERSION = 1


@dataclass(frozen=True)
class ModelConfig:
    target: Target = "relative"
    level: Level = "week"
    params: Mapping[str, Any] = field(default_factory=lambda: dict(DEFAULT_PARAMS))
    rounds: int = DEFAULT_ROUNDS


def zone_weights(
    zone_load: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp
) -> dict[str, float]:
    """Share of each zone in the total load of [start, end)."""
    window = zone_load[(zone_load.index >= start) & (zone_load.index < end)]
    means = window.mean().fillna(0.0)
    total = float(means.sum())
    if total <= 0:
        return {str(z): 1.0 / len(means) for z in means.index} if len(means) else {}
    return {str(z): float(v) / total for z, v in means.items()}


def level_of(rows: pd.DataFrame, config: ModelConfig) -> np.ndarray:
    column = "level_week" if config.level == "week" else "d1_mean"
    return rows[column].to_numpy(dtype=float)


def design(rows: pd.DataFrame, weights: Mapping[str, float], config: ModelConfig) -> pd.DataFrame:
    """Model inputs: calendar, load (relative to the level, or raw), weighted temperatures."""
    x = pd.DataFrame({name: rows[name].to_numpy(dtype=float) for name in CALENDAR_FEATURES})
    level = level_of(rows, config)
    for name in LOAD_FEATURES:
        values = rows[name].to_numpy(dtype=float)
        x[name] = values / level if config.target == "relative" else values
    for name in WEATHER_FEATURES:
        total = np.zeros(len(rows))
        for zone, weight in weights.items():
            total = total + weight * rows[f"{name}_{zone}"].to_numpy(dtype=float)
        x[name] = total
    return x


def usable(rows: pd.DataFrame) -> np.ndarray:
    """Rows with every input the model needs."""
    ok = np.ones(len(rows), dtype=bool)
    for name in REQUIRED_INPUTS:
        columns = (
            [c for c in rows.columns if c.startswith(name[:-1])] if name.endswith("*") else [name]
        )
        for column in columns:
            ok &= ~np.isnan(rows[column].to_numpy(dtype=float))
    return ok


class LoadForecaster:
    def __init__(
        self,
        config: ModelConfig,
        weights: dict[str, float],
        booster: xgb.Booster,
        trained_on: tuple[date, date],
        n_rows: int,
    ) -> None:
        self.config = config
        self.weights = weights
        self.booster = booster
        self.trained_on = trained_on  # first and last target day of the training rows
        self.n_rows = n_rows

    @classmethod
    def fit(
        cls, rows: pd.DataFrame, weights: dict[str, float], config: ModelConfig | None = None
    ) -> "LoadForecaster":
        """Train on rows with a known target and every input (see `usable`)."""
        config = config or ModelConfig()
        rows = rows[usable(rows) & ~np.isnan(rows["y"].to_numpy(dtype=float))]
        if rows.empty:
            raise ValueError("No usable training rows")
        x = design(rows, weights, config)
        y = rows["y"].to_numpy(dtype=float)
        target = y / level_of(rows, config) if config.target == "relative" else y
        booster = xgb.train(
            dict(config.params), xgb.DMatrix(x, label=target), num_boost_round=config.rounds
        )
        days = pd.DatetimeIndex(rows["decision_day"]) + pd.Timedelta(days=1)
        return cls(config, weights, booster, (days.min().date(), days.max().date()), len(rows))

    def predict(self, rows: pd.DataFrame) -> np.ndarray:
        """MW for each row; NaN where an input is missing (the caller falls back)."""
        out = np.full(len(rows), np.nan)
        ok = usable(rows)
        if ok.any():
            subset = rows[ok]
            raw = self.booster.predict(xgb.DMatrix(design(subset, self.weights, self.config)))
            if self.config.target == "relative":
                raw = raw * level_of(subset, self.config)
            out[ok] = raw
        return out

    def save(self, directory: Path) -> None:
        """Write the model to `directory` (created if missing): booster and metadata."""
        directory.mkdir(parents=True, exist_ok=True)
        self.booster.save_model(directory / BOOSTER_FILE)
        meta = {
            "format_version": FORMAT_VERSION,
            "config": {
                "target": self.config.target,
                "level": self.config.level,
                "params": dict(self.config.params),
                "rounds": self.config.rounds,
            },
            "weights": self.weights,
            "trained_on": [d.isoformat() for d in self.trained_on],
            "n_rows": self.n_rows,
        }
        (directory / META_FILE).write_text(json.dumps(meta, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, directory: Path) -> "LoadForecaster":
        meta = json.loads((directory / META_FILE).read_text(encoding="utf-8"))
        if meta.get("format_version") != FORMAT_VERSION:
            raise ValueError(f"Unsupported model format: {meta.get('format_version')}")
        raw = meta["config"]
        config = ModelConfig(
            target=cast(Target, raw["target"]),
            level=cast(Level, raw["level"]),
            params=raw["params"],
            rounds=int(raw["rounds"]),
        )
        booster = xgb.Booster()
        booster.load_model(directory / BOOSTER_FILE)
        first, last = (date.fromisoformat(d) for d in meta["trained_on"])
        weights = {str(z): float(w) for z, w in meta["weights"].items()}
        return cls(config, weights, booster, (first, last), int(meta["n_rows"]))
