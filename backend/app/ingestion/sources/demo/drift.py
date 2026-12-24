"""Data drift for the demo simulator, in independent families.

| family    | what changes                                   | parameters                          |
|-----------|------------------------------------------------|-------------------------------------|
| covariate | the weather: heat waves, cold spells, climate  | temp_shift (°C)                     |
| concept   | how load reacts to the same inputs             | cooling_sensitivity, btm_pv,        |
|           |                                                | load_level, weekday_level           |
| forecast  | quality of the weather forecasts               | wx_error_scale, wx_bias (°C)        |
| supply    | renewable output, noise, load-forecast bias    | solar, wind, hydro, volatility,     |
|           |                                                | forecast_bias                       |

For each family time is split in blocks; in each block an event starts with a given
probability at a random hour. An event moves one or more parameters to a new value, either
suddenly (one hour) or gradually; temporary events (e.g. a heat wave) move back after a
duration. Manual events (triggered from the dashboard) are merged with the random ones.

Everything is a pure function of (seed, manual events): the events are generated from a
fixed epoch, so a parameter at a given hour never depends on the requested window. The
events are the ground truth for drift detection experiments (`events_between`).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import numpy as np

from app.ingestion.sources.demo import noise

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Events are generated from this date on: earlier hours keep the neutral regime.
START_OF_DRIFT = datetime(2015, 1, 1, tzinfo=UTC)
_START_H = int(START_OF_DRIFT.timestamp() // 3600)
_MANUAL_KEY_OFFSET = 1 << 40  # keeps the noise of manual events apart from random ones

FAMILIES = ("covariate", "concept", "forecast", "supply")

NEUTRAL: dict[str, float] = {
    # covariate
    "temp_shift": 0.0,
    # concept
    "cooling_sensitivity": 1.0,
    "btm_pv": 1.0,
    "load_level": 1.0,
    "weekday_level": 1.0,
    # forecast (weather forecasts)
    "wx_error_scale": 1.0,
    "wx_bias": 0.0,
    # supply
    "solar": 1.0,
    "wind": 1.0,
    "hydro": 1.0,
    "volatility": 1.0,
    "forecast_bias": 0.0,
}


def to_hours(value: datetime) -> float:
    return value.timestamp() / 3600.0


def from_hours(hours: float) -> datetime:
    return _EPOCH + timedelta(hours=float(hours))


@dataclass(frozen=True)
class DriftConfig:
    block_hours: int = 7 * 24
    covariate: float = 0.12
    concept: float = 0.06
    forecast: float = 0.08  # on blocks twice as long
    supply: float = 0.25

    def probability(self, family: str) -> float:
        value: float = getattr(self, family)
        return value

    def block_of(self, family: str) -> int:
        return self.block_hours * (2 if family == "forecast" else 1)


@dataclass(frozen=True)
class ManualEvent:
    family: str
    onset: datetime


@dataclass(frozen=True)
class DriftEvent:
    family: str
    subtype: str
    onset: datetime
    kind: str  # "sudden" | "gradual"
    ramp_hours: int
    duration_hours: int | None  # None = permanent
    params: dict[str, float]  # value of the changed parameters once the event is in place
    source: str = "random"  # "random" | "manual"


@dataclass(frozen=True)
class _Change:
    subtype: str
    new_values: dict[str, float]
    ramp_h: float
    duration_h: float | None = None


Uniform = Callable[[str], float]


def _between(u: Uniform, name: str, lo: float, hi: float) -> float:
    return lo + (hi - lo) * u(name)


def _sign(u: Uniform, name: str) -> float:
    return -1.0 if u(f"{name}.sign") < 0.5 else 1.0


def _ramp(u: Uniform, lo: float = 24.0, hi: float = 96.0) -> float:
    return 1.0 if u("sudden") < 0.4 else round(_between(u, "ramp", lo, hi))


def _covariate(u: Uniform, onset_h: float, state: dict[str, float], manual: bool) -> _Change:
    shift = state["temp_shift"]
    if not manual and u("permanent") < 0.2:
        # Bounded walk that leans back towards the normal climate: once the shift is
        # beyond 0.5 °C the next change goes the other way, and it never exceeds 1.5 °C.
        sign = -float(np.sign(shift)) if abs(shift) > 0.5 else _sign(u, "climate")
        value = float(np.clip(shift + sign * _between(u, "climate", 0.5, 1.2), -1.5, 1.5))
        ramp = round(_between(u, "ramp", 240.0, 720.0))
        return _Change("climate_shift", {"temp_shift": value}, ramp)
    month = from_hours(onset_h).month
    if month in (5, 6, 7, 8, 9):
        hot = True
    elif month in (11, 12, 1, 2, 3):
        hot = False
    else:
        hot = u("hot") < 0.5
    delta = _between(u, "heat", 3.0, 8.0) if hot else -_between(u, "cold", 3.0, 7.0)
    ramp = round(_between(u, "ramp", 12.0, 48.0))
    duration = round(_between(u, "duration", 5 * 24.0, 15 * 24.0))
    subtype = "heat_wave" if hot else "cold_spell"
    return _Change(subtype, {"temp_shift": shift + delta}, ramp, duration)


def _concept(u: Uniform, onset_h: float, state: dict[str, float], manual: bool) -> _Change:
    pick = u("type")
    if pick < 0.55 and pick >= 0.3 and state["btm_pv"] >= 1.9:
        pick = 0.6  # rooftop PV already doubled: change the load level instead
    if pick < 0.3:
        # Bounded walk: more air conditioners (up) or more efficient ones (down).
        factor = _between(u, "cooling", 1.2, 1.6)
        up = state["cooling_sensitivity"] < 1.3
        value = state["cooling_sensitivity"] * (factor if up else 1.0 / factor)
        value = float(np.clip(value, 0.8, 1.8))
        return _Change("cooling_sensitivity", {"cooling_sensitivity": value}, _ramp(u))
    if pick < 0.55:
        value = min(state["btm_pv"] * _between(u, "btm", 1.15, 1.4), 2.0)
        return _Change("btm_pv", {"btm_pv": value}, round(_between(u, "ramp", 72.0, 336.0)))
    if pick < 0.85:
        step = _sign(u, "level") * _between(u, "level", 0.05, 0.12)
        value = float(np.clip(state["load_level"] * (1 + step), 0.85, 1.2))
        if abs(value - state["load_level"]) < 0.03:  # bounded: move the other way
            value = float(np.clip(state["load_level"] * (1 - step), 0.85, 1.2))
        return _Change("load_level", {"load_level": value}, _ramp(u))
    step = _sign(u, "weekday") * _between(u, "weekday", 0.03, 0.06)
    value = float(np.clip(state["weekday_level"] * (1 + step), 0.9, 1.05))
    if abs(value - state["weekday_level"]) < 0.015:
        value = float(np.clip(state["weekday_level"] * (1 - step), 0.9, 1.05))
    return _Change("weekday_level", {"weekday_level": value}, _ramp(u))


def _forecast(u: Uniform, onset_h: float, state: dict[str, float], manual: bool) -> _Change:
    ramp = round(_between(u, "ramp", 6.0, 48.0))
    duration = round(_between(u, "duration", 7 * 24.0, 30 * 24.0))
    if u("type") < 0.5:
        value = state["wx_error_scale"] * _between(u, "scale", 1.5, 3.0)
        return _Change("degradation", {"wx_error_scale": value}, ramp, duration)
    value = state["wx_bias"] + _sign(u, "bias") * _between(u, "bias", 1.0, 2.0)
    return _Change("bias", {"wx_bias": value}, ramp, duration)


def _supply(u: Uniform, onset_h: float, state: dict[str, float], manual: bool) -> _Change:
    biased = u("bias.on") < 0.3
    bias = (
        _sign(u, "bias") * _between(u, "bias", 0.01, 0.03)
        if biased
        else _between(u, "bias.small", -0.01, 0.01)
    )
    return _Change(
        "supply",
        {
            "solar": _between(u, "solar", 0.75, 1.3),
            "wind": _between(u, "wind", 0.6, 1.6),
            "hydro": _between(u, "hydro", 0.6, 1.3),
            "volatility": _between(u, "volatility", 0.8, 1.6),
            "forecast_bias": bias,
        },
        _ramp(u),
    )


_SAMPLERS: dict[str, Callable[[Uniform, float, dict[str, float], bool], _Change]] = {
    "covariate": _covariate,
    "concept": _concept,
    "forecast": _forecast,
    "supply": _supply,
}


@dataclass
class _Timeline:
    events: list[DriftEvent] = field(default_factory=list)
    # One row per transition: parameter, onset (hours), ramp (hours), additive delta.
    param: list[str] = field(default_factory=list)
    onset: list[float] = field(default_factory=list)
    ramp: list[float] = field(default_factory=list)
    delta: list[float] = field(default_factory=list)

    def add(self, param: str, onset: float, ramp: float, delta: float) -> None:
        self.param.append(param)
        self.onset.append(onset)
        self.ramp.append(max(ramp, 1.0))
        self.delta.append(delta)


class DriftModel:
    def __init__(
        self,
        seed: int,
        config: DriftConfig | None = None,
        manual: Sequence[ManualEvent] = (),
    ) -> None:
        self.seed = seed
        self.config = config or DriftConfig()
        self.manual = tuple(manual)
        self._cache: dict[int, _Timeline] = {}

    # ---- event generation ------------------------------------------------------------

    def _uniform(self, family: str, key: int) -> Uniform:
        def u(name: str) -> float:
            return float(noise.uniform(self.seed, f"drift.{family}.{name}", np.array([key]))[0])

        return u

    def _random_onsets(self, family: str, until_h: float) -> list[tuple[float, int]]:
        cfg = self.config
        bh = cfg.block_of(family)
        blocks = np.arange(_START_H // bh, int(until_h // bh) + 1, dtype=np.int64)
        prob = cfg.probability(family)
        stream = f"drift.{family}"
        blocks = blocks[noise.uniform(self.seed, f"{stream}.event", blocks) < prob]
        onsets = blocks * bh + np.floor(noise.uniform(self.seed, f"{stream}.onset", blocks) * bh)
        return [(float(o), int(b)) for o, b in zip(onsets, blocks, strict=True) if o >= _START_H]

    def _timeline(self, until_h: float) -> _Timeline:
        key = int(until_h // 24)  # recomputed at most once per simulated day
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        horizon = (key + 1) * 24.0
        timeline = _Timeline()
        state = dict(NEUTRAL)
        triggers: list[tuple[float, str, int, bool]] = []
        for family in FAMILIES:
            if self.config.probability(family) > 0:
                triggers += [(o, family, b, False) for o, b in self._random_onsets(family, horizon)]
        for m in self.manual:
            onset = float(np.floor(to_hours(m.onset)))
            if onset <= horizon:
                triggers.append((onset, m.family, _MANUAL_KEY_OFFSET + int(onset), True))
        for onset, family, key_, manual in sorted(triggers):
            change = _SAMPLERS[family](self._uniform(family, key_), onset, state, manual)
            ramp = min(change.ramp_h, 12.0) if manual else change.ramp_h
            for name, value in change.new_values.items():
                delta = value - state[name]
                timeline.add(name, onset, ramp, delta)
                if change.duration_h is not None:
                    timeline.add(name, onset + change.duration_h, ramp, -delta)
                else:
                    state[name] = value
            timeline.events.append(
                DriftEvent(
                    family=family,
                    subtype=change.subtype,
                    onset=from_hours(onset),
                    kind="sudden" if ramp <= 1 else "gradual",
                    ramp_hours=int(ramp),
                    duration_hours=None if change.duration_h is None else int(change.duration_h),
                    params={k: round(v, 4) for k, v in change.new_values.items()},
                    source="manual" if manual else "random",
                )
            )
        self._cache = {key: timeline}
        return timeline

    # ---- queries -----------------------------------------------------------------------

    def params_at(self, hours: np.ndarray) -> dict[str, np.ndarray]:
        """Parameters at each timestamp, given as hours since the Unix epoch."""
        h = np.asarray(hours, dtype=np.float64)
        out = {name: np.full(h.size, neutral) for name, neutral in NEUTRAL.items()}
        if h.size == 0:
            return out
        tl = self._timeline(float(h.max()))
        params = np.array(tl.param)
        onset, ramp, delta = np.array(tl.onset), np.array(tl.ramp), np.array(tl.delta)
        for name in NEUTRAL:
            sel = params == name
            if not sel.any():
                continue
            # Each transition contributes its delta, ramped linearly from its onset.
            progress = (h[None, :] - onset[sel, None] + 1.0) / ramp[sel, None]
            out[name] = out[name] + (np.clip(progress, 0.0, 1.0) * delta[sel, None]).sum(axis=0)
        return out

    def events_between(self, start: datetime, end: datetime) -> list[DriftEvent]:
        """Drift events whose onset falls in [start, end] (ground truth for ML experiments)."""
        tl = self._timeline(to_hours(end))
        return [e for e in tl.events if start <= e.onset <= end]
