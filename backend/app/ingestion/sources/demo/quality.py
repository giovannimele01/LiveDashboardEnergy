"""Data quality incidents of the demo load feed: real feeds are never perfect.

| kind    | what happens                                             | scope            |
|---------|----------------------------------------------------------|------------------|
| delay   | 1-6 consecutive hours are published 2-24 hours late       | all zones        |
| gap     | 1-3 hours of a zone are never published                  | one zone         |
| outlier | a value is multiplied by 1.3-2, or published as zero     | one zone, 1 hour |
| stuck   | the same value is repeated for 3-12 hours                | one zone         |

Incidents only affect the published actual load (`total_load_mw`) of the market zones; the
national total is the sum of the zones that were published, as a real aggregator would do.
Like the rest of the simulator, incidents are a pure function of (seed, time); whether a
delayed hour is visible depends on the extraction time (`now`).
"""

from dataclasses import dataclass
from datetime import datetime

import numpy as np

from app.ingestion.sources.demo import noise
from app.ingestion.sources.demo.drift import from_hours

INCIDENT_KINDS = ("delay", "gap", "outlier", "stuck")
MAX_DELAY_H = 24
MAX_STUCK_H = 12


@dataclass(frozen=True)
class IncidentConfig:
    enabled: bool = True
    delay_day_probability: float = 0.02
    gap_day_probability: float = 0.005  # per zone
    outlier_hour_probability: float = 0.0005  # per zone
    stuck_day_probability: float = 0.002  # per zone


@dataclass(frozen=True)
class DataIncident:
    kind: str
    zone: str | None  # None = all zones
    start: datetime
    hours: int
    detail: dict[str, float]


@dataclass
class _Runs:
    """Runs of consecutive hours, at most one starting per day (UTC)."""

    start: np.ndarray
    length: np.ndarray
    value: np.ndarray  # delay hours for "delay", unused otherwise


class IncidentModel:
    def __init__(self, seed: int, config: IncidentConfig | None = None) -> None:
        self.seed = seed
        self.config = config or IncidentConfig()

    def _u(self, stream: str, counter: np.ndarray) -> np.ndarray:
        return noise.uniform(self.seed, f"incident.{stream}", counter)

    def _runs(
        self, stream: str, days: np.ndarray, probability: float, min_len: int, max_len: int
    ) -> _Runs:
        days = days[self._u(f"{stream}.on", days) < probability]
        start = days * 24 + np.floor(self._u(f"{stream}.start", days) * 24).astype(np.int64)
        span = max_len - min_len + 1
        length = min_len + np.floor(self._u(f"{stream}.length", days) * span).astype(np.int64)
        delay = 2 + np.floor(self._u(f"{stream}.delay", days) * (MAX_DELAY_H - 1)).astype(np.int64)
        return _Runs(start, length, delay)

    @staticmethod
    def _days(first_h: int, last_h: int, spill_h: int) -> np.ndarray:
        return np.arange((first_h - spill_h) // 24, last_h // 24 + 1, dtype=np.int64)

    @staticmethod
    def _mask(hours: np.ndarray, runs: _Runs) -> tuple[np.ndarray, np.ndarray]:
        """Whether each hour falls in a run, and the value of that run."""
        hit = np.zeros(hours.size, dtype=bool)
        value = np.zeros(hours.size, dtype=np.int64)
        for s, n, v in zip(runs.start, runs.length, runs.value, strict=True):
            inside = (hours >= s) & (hours < s + n)
            hit |= inside
            value = np.where(inside, v, value)
        return hit, value

    def apply(
        self, hours: np.ndarray, zones: dict[str, np.ndarray], now_h: int | None
    ) -> tuple[dict[str, np.ndarray], np.ndarray]:
        """Published values per zone (NaN = not published) and the hours visible at `now_h`.

        `hours` must start at least MAX_STUCK_H hours before the first hour of interest, so
        that a stuck value started earlier is known.
        """
        if not self.config.enabled or hours.size == 0:
            return dict(zones), np.ones(hours.size, dtype=bool)
        cfg = self.config
        first, last = int(hours.min()), int(hours.max())
        out = {}
        for zone, values in zones.items():
            v = values.astype(np.float64).copy()
            days = self._days(first, last, MAX_STUCK_H)
            stuck = self._runs(f"stuck.{zone}", days, cfg.stuck_day_probability, 3, MAX_STUCK_H)
            for s, n in zip(stuck.start, stuck.length, strict=True):
                inside = (hours >= s) & (hours < s + n)
                if inside.any() and (hours == s).any():
                    v[inside] = v[hours == s][0]
            draw = self._u(f"outlier.{zone}", hours)
            outlier = draw < cfg.outlier_hour_probability
            factor = np.where(
                self._u(f"outlier.{zone}.zero", hours) < 0.25,
                0.0,
                1.3 + 0.7 * self._u(f"outlier.{zone}.factor", hours),
            )
            v = np.where(outlier, v * factor, v)
            gap = self._runs(
                f"gap.{zone}", self._days(first, last, 3), cfg.gap_day_probability, 1, 3
            )
            missing, _ = self._mask(hours, gap)
            out[zone] = np.where(missing, np.nan, v)
        delays = self._runs("delay", self._days(first, last, 6), cfg.delay_day_probability, 1, 6)
        delayed, delay_h = self._mask(hours, delays)
        visible = (
            np.ones(hours.size, dtype=bool)
            if now_h is None
            else ~(delayed & (hours + delay_h > now_h))
        )
        return out, visible

    def incidents_between(
        self, start: datetime, end: datetime, zones: list[str]
    ) -> list[DataIncident]:
        """Incidents starting in [start, end] (ground truth for data quality checks)."""
        if not self.config.enabled:
            return []
        cfg = self.config
        first, last = int(start.timestamp() // 3600), int(end.timestamp() // 3600)
        days = self._days(first, last, 0)
        found: list[DataIncident] = []

        def collect(kind: str, zone: str | None, runs: _Runs, with_delay: bool = False) -> None:
            for s, n, d in zip(runs.start, runs.length, runs.value, strict=True):
                if first <= s <= last:
                    detail = {"delay_hours": float(d)} if with_delay else {}
                    found.append(DataIncident(kind, zone, from_hours(s), int(n), detail))

        collect("delay", None, self._runs("delay", days, cfg.delay_day_probability, 1, 6), True)
        hours = np.arange(first, last + 1, dtype=np.int64)
        for zone in zones:
            collect("gap", zone, self._runs(f"gap.{zone}", days, cfg.gap_day_probability, 1, 3))
            stuck = self._runs(f"stuck.{zone}", days, cfg.stuck_day_probability, 3, MAX_STUCK_H)
            collect("stuck", zone, stuck)
            hit = hours[self._u(f"outlier.{zone}", hours) < cfg.outlier_hour_probability]
            for h in hit:
                zero = self._u(f"outlier.{zone}.zero", np.array([h]))[0] < 0.25
                factor = (
                    0.0 if zero else 1.3 + 0.7 * self._u(f"outlier.{zone}.factor", np.array([h]))[0]
                )
                found.append(
                    DataIncident(
                        "outlier", zone, from_hours(h), 1, {"factor": round(float(factor), 3)}
                    )
                )
        return sorted(found, key=lambda i: (i.start, i.kind, i.zone or ""))
