"""Calibration report of the demo simulator: statistics and charts on years of data.

Development tool, not used by the application. Needs the optional dependencies:

    pip install -e ".[report]"
    python scripts/simulator_report.py --seed 42 --years 3 --out ../simulator-report

Charts are written to --out (keep it outside the repository: they are generated data).
"""

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from app.domain.energy import TOTAL_ZONE
from app.ingestion.sources.demo.simulator import EnergySimulator, hourly_index
from app.ingestion.sources.demo.weather import HORIZON_H, WeatherModel


def generate(sim: EnergySimulator, start: datetime, end: datetime) -> pd.DataFrame:
    """National load (actual, forecast) and NORD temperature, hourly, in 30-day chunks."""
    frames = []
    cursor = start
    while cursor < end:
        idx = hourly_index(cursor, min(cursor + timedelta(days=30), end) - timedelta(hours=1))
        load = sim.load(idx)
        italy = load[load.zone == TOTAL_ZONE].set_index("ts")
        temps = sim.weather.observed(idx)
        frames.append(
            pd.DataFrame(
                {
                    "actual": italy.total_load_mw / 1000,
                    "forecast": italy.forecast_load_mw / 1000,
                    "temp_nord": temps["NORD"],
                    "temp_csud": temps["CSUD"],
                },
                index=idx,
            )
        )
        cursor += timedelta(days=30)
    return pd.concat(frames)


def statistics(df: pd.DataFrame) -> list[str]:
    ape = (df.forecast - df.actual).abs() / df.actual
    local = df.index.tz_convert("Europe/Rome")
    monthly = df.actual.groupby(local.month).mean()
    return [
        f"Carico Italia: media {df.actual.mean():.1f} GW, massimo {df.actual.max():.1f} GW, "
        f"minimo {df.actual.min():.1f} GW",
        "Media mensile (GW): " + ", ".join(f"{m}: {v:.1f}" for m, v in monthly.items()),
        f"Errore della previsione day-ahead (MAPE): {100 * ape.mean():.2f}%",
        f"Temperatura Milano: {df.temp_nord.min():.1f} .. {df.temp_nord.max():.1f} °C",
    ]


def charts(
    sim: EnergySimulator, df: pd.DataFrame, start: datetime, end: datetime, out: Path
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.mkdir(parents=True, exist_ok=True)
    events = sim.drift.events_between(start, end)

    fig, ax = plt.subplots(figsize=(14, 5))
    daily = df.actual.resample("D").mean()
    ax.plot(daily.index, daily.values, lw=0.8, color="#1f6feb", label="Carico medio giornaliero")
    colors = {"covariate": "#d9480f", "concept": "#7048e8", "forecast": "#2b8a3e"}
    for e in events:
        if e.family in colors:
            ax.axvline(e.onset, color=colors[e.family], alpha=0.5, lw=1)
    ax.set_ylabel("GW")
    ax.set_title("Carico Italia e drift (arancio covariate, viola concept, verde forecast)")
    fig.tight_layout()
    fig.savefig(out / "1-anni-e-drift.png", dpi=110)

    fig, axes = plt.subplots(1, 2, figsize=(14, 4), sharey=True)
    for ax, (label, month) in zip(
        axes, (("Settimana estiva", 7), ("Settimana invernale", 1)), strict=True
    ):
        week = df[df.index.month == month].iloc[24 * 7 : 24 * 14]
        ax.plot(week.index, week.actual, label="effettivo")
        ax.plot(week.index, week.forecast, label="previsto (day-ahead)", alpha=0.8)
        ax.set_title(label)
        ax.legend()
        ax.tick_params(axis="x", rotation=30)
    axes[0].set_ylabel("GW")
    fig.tight_layout()
    fig.savefig(out / "2-settimane.png", dpi=110)

    fig, ax = plt.subplots(figsize=(7, 5))
    day = df.resample("D").mean()
    ax.scatter(day.temp_nord, day.actual, s=6, alpha=0.5)
    ax.set_xlabel("Temperatura media giornaliera Milano (°C)")
    ax.set_ylabel("Carico medio giornaliero (GW)")
    ax.set_title("Carico rispetto alla temperatura")
    fig.tight_layout()
    fig.savefig(out / "3-carico-temperatura.png", dpi=110)

    weather = WeatherModel(sim.seed, sim.drift)
    runs = np.arange(int(start.timestamp() // 3600) // 12 * 12, int(end.timestamp() // 3600), 12)
    leads = np.arange(1, HORIZON_H + 1)
    mae = [np.abs(weather.forecast_error("CSUD", runs, runs + lead)).mean() for lead in leads]
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.plot(leads, mae)
    ax.axvspan(14, 38, color="#1f6feb", alpha=0.1, label="orizzonte del modello (14-38 h)")
    ax.set_xlabel("Anticipo della previsione (ore)")
    ax.set_ylabel("Errore medio assoluto (°C)")
    ax.set_title("Errore della previsione meteo, Roma")
    ax.legend()
    fig.tight_layout()
    fig.savefig(out / "4-errore-meteo.png", dpi=110)
    plt.close("all")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--out", type=Path, default=None, help="folder for the charts")
    args = parser.parse_args()

    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=round(365.25 * args.years))
    sim = EnergySimulator(args.seed)
    df = generate(sim, start, end)
    for line in statistics(df):
        print(line)
    families: dict[str, int] = {}
    for e in sim.drift.events_between(start, end):
        families[e.family] = families.get(e.family, 0) + 1
    print("Eventi di drift:", families)
    if args.out:
        charts(sim, df, start, end, args.out)
        print(f"Grafici salvati in {args.out}")


if __name__ == "__main__":
    main()
