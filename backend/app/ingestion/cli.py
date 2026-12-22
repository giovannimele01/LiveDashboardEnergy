"""Run ingestion from the command line.

python -m app.ingestion.cli run all --days 90
python -m app.ingestion.cli run load --from 2026-09-01 --to 2026-09-30
"""

import argparse
from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.ingestion.loader import PostgresLoader
from app.ingestion.pipeline import run_pipeline
from app.ingestion.registry import TABLES, build_pipelines
from app.ingestion.tracking import SqlRunTracker


def _parse_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.ingestion.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run ingestion for a dataset")
    run.add_argument("dataset", choices=[*TABLES, "all"])
    run.add_argument("--days", type=int, default=None)
    run.add_argument("--from", dest="date_from", type=_parse_date)
    run.add_argument("--to", dest="date_to", type=_parse_date)
    args = parser.parse_args()

    configure_logging()
    settings = get_settings()
    end = args.date_to or datetime.now(UTC)
    start = args.date_from or end - timedelta(days=args.days or settings.refresh_window_days)

    engine = get_engine()
    loader = PostgresLoader(engine, TABLES)
    tracker = SqlRunTracker(engine)
    for p in build_pipelines(settings):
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
