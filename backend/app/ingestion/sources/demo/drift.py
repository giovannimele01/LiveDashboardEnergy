"""Regime-based data drift for the demo simulator.

Time is split in fixed blocks (default one week). In each block, with a given probability,
a *drift event* starts at a random hour: the generator moves to a new regime with new
parameters (load level, daily profile amplitude, renewable output, volatility, bias of
the load forecast). The move is either sudden (one hour) or gradual (one to four days).

This produces the kinds of drift an ML model in production has to deal with:
- covariate shift: load level, daily shape, renewable mix, volatility change;
- concept drift: the relationship between forecast and actual load changes (bias).

Like the noise, everything is a pure function of (seed, timestamp): no state is kept, and
the events in any interval can be listed (`events_between`) as ground truth for drift
detection experiments.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np

from app.ingestion.sources.demo import noise

NEUTRAL: dict[str, float] = {
    "load_level": 1.0,  # multiplies the whole load curve
    "daily_amplitude": 1.0,  # multiplies the day/night swing of the load
    "solar": 1.0,  # multiplies solar output (installed capacity, cloud regime)
    "wind": 1.0,  # multiplies wind output
    "hydro": 1.0,  # multiplies hydro output (drought / wet season)
    "volatility": 1.0,  # multiplies the noise amplitude
    "forecast_bias": 0.0,  # additive relative bias of the load forecast
}

_SUDDEN_PROBABILITY = 0.4
_GRADUAL_RAMP_H = (24.0, 96.0)


@dataclass(frozen=True)
class DriftConfig:
    block_hours: int = 7 * 24
    probability: float = 0.35
    # A regime never lasts more than this many blocks back (keeps the lookup bounded).
    lookback_blocks: int = 104


@dataclass(frozen=True)
class DriftEvent:
    onset: datetime
    kind: str  # "sudden" | "gradual"
    ramp_hours: int
    params: dict[str, float]


@dataclass(frozen=True)
class _Events:
    block: np.ndarray
    onset_h: np.ndarray
    ramp_h: np.ndarray
    params: dict[str, np.ndarray]


class DriftModel:
    def __init__(self, seed: int, config: DriftConfig | None = None) -> None:
        self.seed = seed
        self.config = config or DriftConfig()

    def _u(self, stream: str, blocks: np.ndarray) -> np.ndarray:
        return noise.uniform(self.seed, f"drift.{stream}", blocks)

    def _events(self, first_block: int, last_block: int) -> _Events:
        cfg = self.config
        blocks = np.arange(first_block, last_block + 1, dtype=np.int64)
        blocks = blocks[self._u("event", blocks) < cfg.probability]

        onset = blocks * cfg.block_hours + np.floor(self._u("onset", blocks) * cfg.block_hours)
        lo, hi = _GRADUAL_RAMP_H
        sudden = self._u("kind", blocks) < _SUDDEN_PROBABILITY
        ramp = np.where(sudden, 1.0, np.round(lo + (hi - lo) * self._u("ramp", blocks)))

        def signed(name: str, lo: float, hi: float) -> np.ndarray:
            sign = np.where(self._u(f"{name}.sign", blocks) < 0.5, -1.0, 1.0)
            return np.asarray(sign * (lo + (hi - lo) * self._u(name, blocks)))

        def between(name: str, lo: float, hi: float) -> np.ndarray:
            return np.asarray(lo + (hi - lo) * self._u(name, blocks))

        # Half of the regimes have a well-calibrated forecaster, the others a clear bias.
        biased = self._u("forecast_bias.on", blocks) < 0.5
        params = {
            # Always a significant move, up or down: these are the "important" drifts.
            "load_level": 1.0 + signed("load_level", 0.05, 0.16),
            "forecast_bias": np.where(
                biased,
                signed("forecast_bias", 0.03, 0.08),
                between("forecast_bias.small", -0.01, 0.01),
            ),
            "daily_amplitude": between("daily_amplitude", 0.8, 1.3),
            "solar": between("solar", 0.6, 1.5),
            "wind": between("wind", 0.5, 1.8),
            "hydro": between("hydro", 0.6, 1.3),
            "volatility": between("volatility", 0.8, 2.2),
        }
        return _Events(blocks, onset.astype(np.float64), ramp, params)

    def params_at(self, hours: np.ndarray) -> dict[str, np.ndarray]:
        """Regime parameters at each timestamp, given as hours since the Unix epoch."""
        h = np.asarray(hours, dtype=np.float64)
        if h.size == 0:
            return {k: np.empty(0) for k in NEUTRAL}
        cfg = self.config
        block = np.floor(h / cfg.block_hours).astype(np.int64)
        ev = self._events(int(block.min()) - cfg.lookback_blocks, int(block.max()))

        if ev.block.size == 0:
            return {k: np.full(h.size, v) for k, v in NEUTRAL.items()}

        # Index of the latest event started at each timestamp, and of the one before it.
        cur = np.searchsorted(ev.onset_h, h, side="right") - 1
        prev = cur - 1
        ci, pi = np.clip(cur, 0, None), np.clip(prev, 0, None)
        # An event counts only within the lookback window of each timestamp, so the
        # result does not depend on how wide the requested interval is.
        min_block = block - cfg.lookback_blocks
        cur_ok = (cur >= 0) & (ev.block[ci] >= min_block)
        prev_ok = (prev >= 0) & (ev.block[pi] >= min_block)
        # Transition from the previous regime to the current one over the ramp.
        ramp = np.clip((h - ev.onset_h[ci] + 1.0) / ev.ramp_h[ci], 0.0, 1.0)
        weight = np.where(cur_ok, ramp, 1.0)

        out: dict[str, np.ndarray] = {}
        for name, neutral in NEUTRAL.items():
            values = ev.params[name]
            current = np.where(cur_ok, values[ci], neutral)
            previous = np.where(prev_ok, values[pi], neutral)
            out[name] = previous + weight * (current - previous)
        return out

    def events_between(self, start: datetime, end: datetime) -> list[DriftEvent]:
        """Drift events whose onset falls in [start, end] (ground truth for ML experiments)."""
        start_h = start.timestamp() / 3600.0
        end_h = end.timestamp() / 3600.0
        bh = self.config.block_hours
        ev = self._events(int(start_h // bh), int(end_h // bh))
        result = []
        for i in range(ev.block.size):
            if start_h <= ev.onset_h[i] <= end_h:
                ramp = int(ev.ramp_h[i])
                result.append(
                    DriftEvent(
                        onset=datetime(1970, 1, 1, tzinfo=UTC) + timedelta(hours=ev.onset_h[i]),
                        kind="sudden" if ramp <= 1 else "gradual",
                        ramp_hours=ramp,
                        params={k: round(float(v[i]), 4) for k, v in ev.params.items()},
                    )
                )
        return result
