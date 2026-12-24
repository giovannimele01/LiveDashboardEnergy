"""Run ingestion from the command line.

python -m app.ingestion.cli run all --days 90                      # real data (schema public)
python -m app.ingestion.cli run load --from 2026-09-01 --to 2026-09-30
python -m app.ingestion.cli run all --mode demo --days 30 --seed 7  # demo data (schema demo)
"""

import argparse
from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.core.modes import DATA_MODES, MODE_SCHEMA
from app.ingestion.loader import PostgresLoader
from app.ingestion.pipeline import run_pipeline
from app.ingestion.registry import TABLES, WATERMARK_COLUMNS, build_pipelines
from app.ingestion.tracking import SqlRunTracker


def _parse_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.ingestion.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run ingestion for a dataset")
    run.add_argument("dataset", choices=[*TABLES, "all"])
    run.add_argument("--mode", choices=DATA_MODES, default="real")
    run.add_argument("--seed", type=int, default=None, help="demo mode only")
    run.add_argument("--days", type=int, default=None)
    run.add_argument("--from", dest="date_from", type=_parse_date)
    run.add_argument("--to", dest="date_to", type=_parse_date)
    args = parser.parse_args()

    configure_logging()
    settings = get_settings()
    end = args.date_to or datetime.now(UTC)
    start = args.date_from or end - timedelta(days=args.days or settings.refresh_window_days)

    engine = get_engine(MODE_SCHEMA[args.mode])
    loader = PostgresLoader(engine, TABLES, watermark_columns=WATERMARK_COLUMNS)
    tracker = SqlRunTracker(engine)
    for p in build_pipelines(settings, args.mode, args.seed):
        if args.dataset in ("all", p.dataset):
            res = run_pipeline(
                p.dataset, p.source, p.transform, p.schema, loader, tracker, start, end
            )
            print(
                f"{res.dataset}: extracted={res.rows_extracted} loaded={res.rows_loaded} "
                f"rejected={res.rows_rejected} (run {res.run_id})"
            )


if __name__ == "__main__":
    main()
