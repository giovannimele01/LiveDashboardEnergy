"""Offline tools of the load forecast, on the data stored in the database.

python -m app.ml.cli backtest                      # demo data, last 48 weeks
python -m app.ml.cli backtest --weeks 8 --level week --target raw
"""

import argparse
import logging
from datetime import UTC, datetime

from app.core.db import get_engine
from app.core.logging import configure_logging
from app.core.modes import DATA_MODES, MODE_SCHEMA
from app.ml.backtest import BacktestConfig, walk_forward
from app.ml.data import read_inputs
from app.ml.metrics import score
from app.ml.model import ModelConfig

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.ml.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    bt = sub.add_parser("backtest", help="walk-forward backtest with weekly refits")
    bt.add_argument("--mode", choices=DATA_MODES, default="demo")
    bt.add_argument("--weeks", type=int, default=48)
    bt.add_argument("--train-days", type=int, default=730)
    bt.add_argument("--target", choices=["relative", "raw"], default="relative")
    bt.add_argument("--level", choices=["week", "d1"], default="week")
    args = parser.parse_args()

    configure_logging()
    engine = get_engine(MODE_SCHEMA[args.mode])
    inputs = read_inputs(engine, datetime(1970, 1, 1, tzinfo=UTC), datetime.now(UTC))
    if inputs.load.empty or inputs.weather_fc.empty:
        raise SystemExit("No load or weather forecast data: generate the demo data first")
    config = BacktestConfig(
        weeks=args.weeks,
        train_days=args.train_days,
        model=ModelConfig(target=args.target, level=args.level),
    )
    result = walk_forward(inputs, config)
    model = score(result.predictions)
    for name, value in model.as_dict().items():
        print(f"{name:>15}: {value:.4g}" if isinstance(value, float) else f"{name:>15}: {value}")
    print(f"{'fallback hours':>15}: {int(result.predictions['fallback'].sum())}")
    print(f"{'folds':>15}: {len(result.folds)}")


if __name__ == "__main__":
    main()
