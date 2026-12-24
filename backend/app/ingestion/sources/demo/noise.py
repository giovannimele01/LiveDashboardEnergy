"""Seeded, stateless noise: every value is a pure function of (seed, stream, counter).

A counter-based generator (a splitmix64 hash) instead of a sequential RNG means that the
value for a given hour is the same whether it is generated in a 30-day backfill or in a
single live tick. This keeps the loads idempotent and the demo reproducible for a seed.
"""

import zlib

import numpy as np

_U64 = np.uint64
_GOLDEN = _U64(0x9E3779B97F4A7C15)
_MIX1 = _U64(0xBF58476D1CE4E5B9)
_MIX2 = _U64(0x94D049BB133111EB)
_TWO_53 = float(2**53)


def _splitmix64(x: np.ndarray) -> np.ndarray:
    # uint64 arithmetic on arrays wraps around silently, which is what the hash needs.
    z = x + _GOLDEN
    z = (z ^ (z >> _U64(30))) * _MIX1
    z = (z ^ (z >> _U64(27))) * _MIX2
    return z ^ (z >> _U64(31))


def _key(seed: int, stream: str) -> np.ndarray:
    raw = (seed & 0xFFFFFFFF) << 32 | zlib.crc32(stream.encode())
    return _splitmix64(np.array([raw], dtype=_U64))


def uniform(seed: int, stream: str, counter: np.ndarray) -> np.ndarray:
    """Uniform values in (0, 1), one per counter."""
    c = np.asarray(counter, dtype=np.int64).astype(_U64)
    h = _splitmix64(c ^ _key(seed, stream))
    return ((h >> _U64(11)).astype(np.float64) + 0.5) / _TWO_53


def normal(seed: int, stream: str, counter: np.ndarray) -> np.ndarray:
    """Standard normal values (Box-Muller), one per counter."""
    u1 = uniform(seed, stream + "#u1", counter)
    u2 = uniform(seed, stream + "#u2", counter)
    return np.asarray(np.sqrt(-2.0 * np.log(u1)) * np.cos(2.0 * np.pi * u2))


def smooth(seed: int, stream: str, hours: np.ndarray, period_h: float) -> np.ndarray:
    """Autocorrelated noise: normal values on knots every `period_h`, smoothly interpolated.

    Approximately zero mean and unit variance at the knots; correlation lasts ~period_h.
    """
    pos = np.asarray(hours, dtype=np.float64) / period_h
    knot = np.floor(pos).astype(np.int64)
    frac = pos - knot
    w = (1.0 - np.cos(np.pi * frac)) / 2.0  # cosine easing
    a = normal(seed, stream, knot)
    b = normal(seed, stream, knot + 1)
    return np.asarray(a * (1.0 - w) + b * w)


def smooth_keyed(
    seed: int, stream: str, keys: np.ndarray, x: np.ndarray, period: float
) -> np.ndarray:
    """Like `smooth`, but one independent smooth curve per key (e.g. one per forecast run),
    with unit variance at every point.

    `keys` and `x` are broadcast together; values along `x` are correlated within a key.
    """
    k = np.asarray(keys, dtype=np.int64)
    pos = np.asarray(x, dtype=np.float64) / period
    knot = np.floor(pos).astype(np.int64)
    frac = pos - knot
    w = (1.0 - np.cos(np.pi * frac)) / 2.0
    base = k << 20  # up to ~1M knots per key
    a = normal(seed, stream, base + knot)
    b = normal(seed, stream, base + knot + 1)
    # Unit variance everywhere, not only on the knots (no artificial dips between them).
    return np.asarray((a * (1.0 - w) + b * w) / np.sqrt((1.0 - w) ** 2 + w**2))
