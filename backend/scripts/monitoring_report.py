"""Tuning of the forecast monitoring on the demo simulator (spec 0002, §8, §8.5, §10).

Development tool, not used by the application. For each seed it replays the last weeks with
weekly refits (as in production), computes the checks day by day and compares the alarms with
the true drift events of the simulator:

- distribution of the KS statistic D on days without drift (to choose the thresholds) and
  during the drift it should detect;
- Page-Hinkley on the daily MAPE for a grid of parameters: detected concept drifts, delay,
  alarms explained by other drifts, false alarms;
- alarms of the 28-day skill.

    python scripts/monitoring_report.py --seeds 42 7 123 --weeks 48
"""

import argparse
import pickle
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from forecast_report import simulate  # noqa: E402

from app.ingestion.sources.demo.drift import DriftEvent  # noqa: E402
from app.ingestion.sources.demo.simulator import EnergySimulator  # noqa: E402
from app.ml.backtest import BacktestConfig, first_decision_day, walk_forward  # noqa: E402
from app.ml.features import build_features, decision_days, decision_time  # noqa: E402
from app.ml.model import zone_weights  # noqa: E402
from app.ml.monitoring import (  # noqa: E402
    KS_CHECKS,
    MonitoringConfig,
    daily_scores,
    drift_frame,
    ks_values,
    page_hinkley,
    raised_alarms,
    rolling,
)

DETECTION_DAYS = 14  # an alarm within this many days of the onset counts as a detection
PERMANENT_DAYS = 28  # a permanent drift is "active" for this long after its onset
EXPECTED = {  # check -> drift family it should detect (spec 0002, §8.5)
    "page_hinkley": "concept",
    "skill_28d": "concept",
    "ks_temp_fc": "covariate",
    "ks_temp_err": "forecast",
    "ks_load_rel_d1": "concept",
}


@dataclass(frozen=True)
class Window:
    family: str
    subtype: str
    start: date
    end: date


def windows(events: Iterable[DriftEvent]) -> list[Window]:
    out = []
    for e in events:
        hours = e.ramp_hours + (e.duration_hours or PERMANENT_DAYS * 24)
        start = e.onset.date()
        out.append(Window(e.family, e.subtype, start, (e.onset + timedelta(hours=hours)).date()))
    return out


def episodes(alarm_days: list[date], quiet_days: int) -> list[date]:
    """First day of each alarm episode, as raised in production (`raised_alarms`): a condition
    that lasts is one alarm; it is raised again only after `quiet_days` without it."""
    return raised_alarms(sorted(alarm_days), quiet_days)


def explain(day: date, truth: list[Window]) -> str | None:
    """Family of a drift that started shortly before `day` (or is still in place)."""
    for w in truth:
        if w.family == "supply":
            continue  # never affects the load: alarms during it are false alarms
        if w.start - timedelta(days=1) <= day <= max(w.end, w.start + timedelta(DETECTION_DAYS)):
            return w.family
    return None


def detection(
    alarms: list[date], truth: list[Window], family: str, first: date, last: date
) -> tuple[int, int, list[int]]:
    """(events of the family in the period, detected, delays in days)."""
    events = [w for w in truth if w.family == family and first <= w.start <= last]
    delays = []
    for w in events:
        hits = [(a - w.start).days for a in alarms if 0 <= (a - w.start).days <= DETECTION_DAYS]
        if hits:
            delays.append(min(hits))
    return len(events), len(delays), delays


def clean_days(days: list[date], truth: list[Window], margin: int = 7) -> list[date]:
    def busy(d: date) -> bool:
        return any(
            w.family != "supply"
            and w.start - timedelta(days=margin) <= d <= w.end + timedelta(days=margin)
            for w in truth
        )

    return [d for d in days if not busy(d)]


def replay(seed: int, weeks: int, years: int, cache: Path | None) -> dict[str, object]:
    """Walk-forward and monitored inputs of a seed (cached: the slow part)."""
    path = cache / f"monitoring-{seed}-{weeks}-{years}.pkl" if cache else None
    if path and path.exists():
        with path.open("rb") as f:
            data: dict[str, object] = pickle.load(f)
        return data
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=round(365.25 * years))
    inputs, _ = simulate(seed, start, end)
    truth = windows(EnergySimulator(seed).drift.events_between(start, end))

    result = walk_forward(inputs, BacktestConfig(weeks=weeks))
    p = result.predictions
    daily = daily_scores(p.assign(forecast=p["published"]))
    daily = daily.sort_values("target_day").reset_index(drop=True)
    first_test, last_test = result.folds[0].first_day, result.folds[-1].last_day

    # Inputs of every decision day, for the reference windows of the KS test.
    all_days = decision_days(first_decision_day(inputs), last_test)
    rows = build_features(inputs, all_days, impute=False)
    weights = zone_weights(inputs.zone_load, inputs.zone_load.index[0], inputs.zone_load.index[-1])
    frame = drift_frame(rows, inputs, weights)
    frame["decision_day"] = pd.DatetimeIndex(frame["decision_day"]).date
    data = {
        "daily": daily,
        "frame": frame,
        "truth": truth,
        "first": first_test,
        "last": last_test,
        "test_days": decision_days(first_test, last_test),
    }
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as f:
            pickle.dump(data, f)
    return data


def run_seed(
    seed: int, weeks: int, years: int, config: MonitoringConfig, cache: Path | None
) -> dict[str, object]:
    data = replay(seed, weeks, years, cache)
    frame: pd.DataFrame = data["frame"]  # type: ignore[assignment]
    test_days: list[date] = data["test_days"]  # type: ignore[assignment]
    ks_rows = []
    for i, day in enumerate(test_days):
        block_start = test_days[i - i % 7]
        ref = frame[
            (frame["decision_day"] >= block_start - timedelta(days=730))
            & (frame["decision_day"] < block_start)
        ]
        recent = frame[
            (frame["decision_day"] > day - timedelta(days=config.ks_window_days))
            & (frame["decision_day"] <= day)
        ].copy()
        # The forecast error is known only for hours already observed at the decision.
        known = pd.DatetimeIndex(recent["ts"]) < decision_time(day)
        recent.loc[~known, "temp_err"] = np.nan
        ks_rows.append({"day": day, **ks_values(ref, recent)})
    return {**data, "ks": pd.DataFrame(ks_rows)}


def ks_lines(results: list[dict[str, object]], config: MonitoringConfig) -> list[str]:
    lines = ["KS (statistica D): giorni senza drift contro giorni del drift atteso"]
    lines.append(
        f"{'controllo':>16} {'giorni puliti':>14} {'mediana':>8} {'q95':>6} {'q99':>6} "
        f"{'max':>6} {'mediana drift':>14}"
    )
    for check, feature in KS_CHECKS.items():
        clean, during = [], []
        for r in results:
            ks = r["ks"]  # type: ignore[index]
            truth = r["truth"]  # type: ignore[index]
            ok = set(clean_days(list(ks["day"]), truth))
            clean += list(ks.loc[ks["day"].isin(ok), check].dropna())
            family = EXPECTED[check]
            for w in truth:
                if w.family == family:
                    sel = (ks["day"] >= w.start) & (ks["day"] <= w.end)
                    during += list(ks.loc[sel, check].dropna())
        c = np.array(clean)
        lines.append(
            f"{check:>16} {len(c):>14} {np.median(c):>8.3f} {np.quantile(c, 0.95):>6.3f} "
            f"{np.quantile(c, 0.99):>6.3f} {c.max():>6.3f} "
            f"{np.median(during) if during else float('nan'):>14.3f}"
        )
        del feature
    return lines


def alarm_lines(name: str, per_seed: list[tuple[dict[str, object], list[date]]], quiet: int) -> str:
    events = detected = false = explained = 0
    delays: list[int] = []
    family = EXPECTED[name]
    for r, alarm_days in per_seed:
        truth = r["truth"]  # type: ignore[assignment]
        eps = episodes(alarm_days, quiet)
        n, d, dl = detection(eps, truth, family, r["first"], r["last"])  # type: ignore[arg-type]
        events, detected, delays = events + n, detected + d, delays + dl
        for day in eps:
            fam = explain(day, truth)  # type: ignore[arg-type]
            if fam is None:
                false += 1
            elif fam != family:
                explained += 1
    delay = f"{np.median(delays):.0f}" if delays else "-"
    return (
        f"{name:>28}: {family} rilevati {detected}/{events}, ritardo mediano {delay} g, "
        f"altri drift {explained}, falsi allarmi {false}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, nargs="+", default=[42, 7, 123])
    parser.add_argument("--weeks", type=int, default=48)
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--deltas", type=float, nargs="+", default=[0.25, 0.5, 1.0])
    parser.add_argument("--thresholds", type=float, nargs="+", default=[6, 9, 12, 18, 25])
    parser.add_argument("--skill-thresholds", type=float, nargs="+", default=[])
    parser.add_argument("--ks-thresholds", type=float, nargs="+", default=[])
    parser.add_argument("--cache", type=Path, default=None, help="folder for the replays")
    args = parser.parse_args()
    config = MonitoringConfig()

    results = []
    for seed in args.seeds:
        print(f"Seed {seed}...", flush=True)
        results.append(run_seed(seed, args.weeks, args.years, config, args.cache))
    total_days = sum(len(r["test_days"]) for r in results)  # type: ignore[arg-type]
    print(f"\n{len(results)} seed, {total_days} giorni simulati\n")

    for line in ks_lines(results, config):
        print(line)

    print("\nAllarmi KS (soglia attuale, poi altre soglie):")
    for check in KS_CHECKS:
        current = config.ks_thresholds[KS_CHECKS[check]]
        for threshold in [current, *args.ks_thresholds]:
            per_seed = []
            for r in results:
                ks = r["ks"]  # type: ignore[index]
                days = [d for d, v in zip(ks["day"], ks[check], strict=True) if v > threshold]
                per_seed.append((r, days))
            print(alarm_lines(check, per_seed, config.quiet_days) + f" (soglia {threshold})")

    print("\nPage-Hinkley sul MAPE giornaliero (delta, soglia):")
    for delta in args.deltas:
        for threshold in args.thresholds:
            per_seed = []
            for r in results:
                daily = r["daily"]  # type: ignore[index]
                ph = page_hinkley(list(daily["mape"]), delta, threshold)
                per_seed.append((r, [daily["target_day"].iloc[i] for i in ph.alarms]))
            label = f"page_hinkley d={delta} h={threshold}"
            print(
                alarm_lines("page_hinkley", per_seed, config.quiet_days).replace(
                    "page_hinkley", label, 1
                )
            )

    window, least = config.skill_window_days, config.min_days
    print(f"\nSkill a {window} giorni (almeno {least} giorni valutati):")
    rolls = []
    for r in results:
        daily = r["daily"]  # type: ignore[index]
        roll = [rolling(daily, d, config.skill_window_days) for d in daily["target_day"]]
        rolls.append((r, list(daily["target_day"]), roll))
        skills = [x.skill for x in roll if x.days >= config.min_days]
        print(
            f"  skill mobile: mediana {np.nanmedian(skills):.0%}, "
            f"10° percentile {np.nanquantile(skills, 0.1):.0%}, minima {np.nanmin(skills):.0%}"
        )
    for threshold in sorted({config.skill_threshold, *args.skill_thresholds}, reverse=True):
        per_seed = []
        for r, days, roll in rolls:
            alarm_days = [
                d
                for d, x in zip(days, roll, strict=True)
                if x.days >= config.min_days and x.skill < threshold
            ]
            per_seed.append((r, alarm_days))
        print(alarm_lines("skill_28d", per_seed, config.quiet_days) + f" (soglia {threshold:.0%})")


if __name__ == "__main__":
    main()
