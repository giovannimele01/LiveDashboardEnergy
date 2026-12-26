"""Offline report of the load forecast on the demo simulator (spec 0002, §10).

Development tool, not used by the application. For each seed it generates the simulated
history (with data incidents), then measures:

- the quality rules against the true incidents (the simulator without incidents is the truth);
- the walk-forward backtest of the model against the benchmark (same hour last week).

    python scripts/forecast_report.py --seeds 42 7 123 --weeks 48
    python scripts/forecast_report.py --seeds 42 --variants relative:d1 relative:week raw:week \
        --out ../forecast-report

Charts (optional, needs the `report` extra) are written to --out, outside the repository.
"""

import argparse
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from app.domain.energy import TOTAL_ZONE
from app.ingestion.sources.demo.quality import IncidentConfig
from app.ingestion.sources.demo.simulator import EnergySimulator, hourly_index
from app.ml.backtest import BacktestConfig, walk_forward
from app.ml.data import ForecastInputs, inputs_from_frames
from app.ml.metrics import score
from app.ml.model import ModelConfig
from app.ml.quality import QualityRules, hourly, suspect_hours


def simulate(seed: int, start: datetime, end: datetime) -> tuple[ForecastInputs, pd.Series]:
    """Published inputs (with incidents) and the true national load (without)."""
    sim = EnergySimulator(seed, incidents=IncidentConfig(enabled=True))
    truth = EnergySimulator(seed)
    loads, obs, true_load = [], [], []
    cursor = start
    while cursor < end:
        idx = hourly_index(cursor, min(cursor + timedelta(days=30), end) - timedelta(hours=1))
        loads.append(sim.load(idx))
        obs.append(sim.weather_observations(idx))
        t = truth.load(idx)
        true_load.append(t[t.zone == TOTAL_ZONE].set_index("ts")["total_load_mw"])
        cursor += timedelta(days=30)
    inputs = inputs_from_frames(pd.concat(loads), pd.concat(obs), sim.weather_forecasts(start, end))
    true_series = pd.concat(true_load)
    true_series.index = pd.DatetimeIndex(true_series.index).as_unit("ns")
    return inputs, true_series


def quality_lines(inputs: ForecastInputs, truth: pd.Series, ratios: list[float]) -> list[str]:
    published = hourly(inputs.load)
    impact = (published - truth.reindex(published.index)).abs() / truth.reindex(published.index)
    lines = []
    for ratio in ratios:
        flagged = (suspect_hours(inputs.load, QualityRules(spike_ratio=ratio)) != "").to_numpy()
        parts = [f"  soglia picchi {ratio:.0%}: ore segnalate {flagged.sum()}"]
        for threshold in (0.02, 0.05, 0.10):
            corrupted = (impact > threshold).to_numpy() | published.isna().to_numpy()
            hit = flagged & corrupted
            precision = hit.sum() / max(flagged.sum(), 1)
            recall = hit.sum() / max(corrupted.sum(), 1)
            parts.append(
                f"impatto>{threshold:.0%}: {corrupted.sum()} ore, "
                f"precisione {precision:.0%} richiamo {recall:.0%}"
            )
        lines.append(" | ".join(parts))
    return lines


def backtest_lines(
    inputs: ForecastInputs, weeks: int, variants: list[str], out: Path | None, seed: int
) -> list[str]:
    lines = []
    for variant in variants:
        target, level = variant.split(":")
        started = time.time()
        config = BacktestConfig(weeks=weeks, model=ModelConfig(target=target, level=level))  # type: ignore[arg-type]
        result = walk_forward(inputs, config)
        p = result.predictions
        s = score(p)
        months = p.assign(month=pd.DatetimeIndex(p["ts"]).month)
        by_month = {m: score(g).mape for m, g in months.groupby("month")}
        worst = max(by_month, key=lambda m: by_month[m])
        degraded = score(p[p["degraded"]]) if p["degraded"].any() else None
        lines.append(
            f"  {variant:<14} MAPE {s.mape:.2f}% | settimana precedente {s.naive_mape:.2f}% | "
            f"skill {s.skill:.0%} | picco {s.peak_error:.2f}% | giorno peggiore "
            f"{s.worst_day_mape:.1f}% | mese peggiore {worst} ({by_month[worst]:.2f}%) | "
            f"ripieghi {int(p['fallback'].sum())} ore | degradate "
            f"{int(p['degraded'].sum())} ore"
            + (f" (MAPE {degraded.mape:.2f}%)" if degraded else "")
            + f" | {time.time() - started:.0f} s"
        )
        if out:
            charts(p, out, f"{seed}-{variant.replace(':', '-')}")
    return lines


def charts(p: pd.DataFrame, out: Path, name: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.mkdir(parents=True, exist_ok=True)
    days = (
        p.assign(
            ape=(p["forecast"] - p["y"]).abs() / p["y"], nape=(p["naive"] - p["y"]).abs() / p["y"]
        )
        .groupby("decision_day")[["ape", "nape"]]
        .mean()
    )
    rolling = days.rolling(28, min_periods=14).mean()
    fig, ax = plt.subplots(figsize=(12, 4))
    ax.plot(rolling.index, 100 * rolling["ape"], label="modello")
    ax.plot(rolling.index, 100 * rolling["nape"], label="settimana precedente")
    ax.set_ylabel("MAPE mobile a 28 giorni (%)")
    ax.legend()
    fig.tight_layout()
    fig.savefig(out / f"{name}-mape.png", dpi=110)
    plt.close("all")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, nargs="+", default=[42])
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--weeks", type=int, default=48)
    parser.add_argument("--variants", nargs="+", default=["relative:week"])
    parser.add_argument("--ratios", type=float, nargs="+", default=[0.06, 0.08, 0.10])
    parser.add_argument("--out", type=Path, default=None, help="folder for the charts")
    args = parser.parse_args()

    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=round(365.25 * args.years))
    for seed in args.seeds:
        print(f"Seed {seed}")
        inputs, truth = simulate(seed, start, end)
        print("Regole di qualità contro gli incidenti veri:")
        for line in quality_lines(inputs, truth, args.ratios):
            print(line)
        print(f"Backtest walk-forward, ultime {args.weeks} settimane:")
        for line in backtest_lines(inputs, args.weeks, args.variants, args.out, seed):
            print(line, flush=True)


if __name__ == "__main__":
    main()
