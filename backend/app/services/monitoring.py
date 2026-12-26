"""Evaluation and monitoring of the published forecast (spec 0002, §8).

Called by `ForecastService` in its own job, on the clock of the data:

- evaluation: once the actual load of a target day is in (24 hours after its end, for late
  data), the day is scored against the actual load and the benchmark;
- performance and concept checks on every evaluated day: 28-day skill, Page-Hinkley on the
  daily MAPE;
- input checks at every live forecast: input quality (degraded or fallback forecast) and data
  drift (Kolmogorov-Smirnov on the deseasonalized inputs of the last 7 decisions against the
  training window of the champion).

Every check is stored in `ml_checks`; a check whose condition starts (it did not hold in the
previous quiet period) raises an alarm, notified with an `ml_alert` event. Data drift and input
alarms are informative; performance and concept alarms will start a retraining (phase D2).
"""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

import numpy as np
import pandas as pd
from sqlalchemy import Connection, Engine

from app.core.config import Settings
from app.db.repositories import ml as ml_repo
from app.domain.calendar_it import LOCAL_TZ
from app.domain.energy import TOTAL_ZONE
from app.ml.data import read_inputs
from app.ml.features import build_features, decision_days, decision_time, local_midnight
from app.ml.forecasting import LIVE_HISTORY_DAYS
from app.ml.model import LoadForecaster
from app.ml.monitoring import (
    CHECK_FAMILIES,
    INPUT_CHECK,
    KS_CHECKS,
    PAGE_HINKLEY_CHECK,
    SKILL_CHECK,
    MonitoringConfig,
    daily_scores,
    drift_frame,
    ks_values,
    page_hinkley,
    rolling,
)
from app.services.notifier import Notifier

logger = logging.getLogger(__name__)

EVALUATION_DELAY = timedelta(hours=24)  # time for late data after the end of a target day


def monitoring_config(settings: Settings) -> MonitoringConfig:
    return MonitoringConfig(
        skill_threshold=settings.ml_skill_alert,
        ph_delta=settings.ml_ph_delta,
        ph_threshold=settings.ml_ph_threshold,
        quiet_days=settings.ml_alert_quiet_days,
    )


def _local_date(value: datetime) -> date:
    return pd.Timestamp(value).tz_convert(LOCAL_TZ).date()


def _finite(value: float | None) -> float | None:
    return float(value) if value is not None and np.isfinite(value) else None


class ForecastMonitor:
    def __init__(self, settings: Settings, engine: Engine, notifier: Notifier) -> None:
        self._engine = engine
        self._notifier = notifier
        self.config = monitoring_config(settings)
        self._decision_hour = settings.ml_decision_hour
        # (registry name, version) -> monitored inputs of the champion's training window.
        self._references: dict[tuple[str, str], pd.DataFrame] = {}

    # ---- evaluation ----------------------------------------------------------------------

    def evaluate(self, now: datetime) -> int:
        """Score the target days whose actual load is complete; run the checks on them.

        Returns the number of days evaluated.
        """
        until = _local_date(now - EVALUATION_DELAY)  # days before this one can be scored
        with self._engine.connect() as conn:
            last = ml_repo.last_evaluated_day(conn)
            if last is not None:
                first = last + timedelta(days=1)
            else:
                first_ts = ml_repo.first_forecast_ts(conn)
                if first_ts is None:
                    return 0
                first = _local_date(first_ts)
            if first >= until:
                return 0
            series = ml_repo.forecast_series(
                conn,
                local_midnight(first).to_pydatetime(),
                local_midnight(until).to_pydatetime(),
                TOTAL_ZONE,
            )
        if not series:
            return 0
        frame = pd.DataFrame(series)
        hourly = pd.DataFrame(
            {
                "ts": pd.to_datetime(frame["ts"], utc=True),
                "y": pd.to_numeric(frame["actual_mw"], errors="coerce"),
                "forecast": pd.to_numeric(frame["forecast_mw"], errors="coerce"),
                "naive": pd.to_numeric(frame["naive_mw"], errors="coerce"),
            }
        )
        scores = daily_scores(hourly)
        models = frame.assign(day=[_local_date(t) for t in frame["ts"]]).groupby("day")["model"]
        top_model = models.agg(lambda m: m.value_counts().index[0])
        evaluated_at = datetime.now(UTC)
        records = cast(list[dict[str, Any]], scores.to_dict("records"))
        rows: list[dict[str, Any]] = [
            {
                "target_day": r["target_day"],
                "model": str(top_model.get(r["target_day"], "")),
                "hours": int(r["hours"]),
                "mape": float(r["mape"]),
                "naive_mape": float(r["naive_mape"]),
                "mae_mw": float(r["mae_mw"]),
                "peak_error": float(r["peak_error"]),
                "skill": _finite(float(r["skill"])),
                "evaluated_at": evaluated_at,
            }
            for r in records
        ]
        with self._engine.begin() as conn:
            ml_repo.insert_daily_scores(conn, rows)
            history = ml_repo.all_daily_scores(conn)
            for row in rows:
                self._performance_checks(conn, history, row["target_day"])
        return len(rows)

    def _performance_checks(self, conn: Connection, history: pd.DataFrame, day: date) -> None:
        config = self.config
        roll = rolling(history, day, config.skill_window_days)
        enough = roll.days >= config.min_days
        self._record(
            conn,
            day,
            SKILL_CHECK,
            value=_finite(roll.skill) if enough else None,
            threshold=config.skill_threshold,
            alert=bool(enough and roll.skill < config.skill_threshold),
            details={
                "days": roll.days,
                "mape": _finite(roll.mape),
                "naive_mape": _finite(roll.naive_mape),
            },
        )
        # Page-Hinkley over the whole series up to this day: deterministic, so recomputing it
        # every day gives the same values as keeping its state.
        upto = history[pd.to_datetime(history["target_day"]).dt.date <= day]
        ph = page_hinkley(list(upto["mape"]), config.ph_delta, config.ph_threshold)
        last = len(upto) - 1
        self._record(
            conn,
            day,
            PAGE_HINKLEY_CHECK,
            value=ph.statistic[last] if last >= 0 else None,
            threshold=config.ph_threshold,
            alert=last in ph.alarms,
            details={"mape": float(upto["mape"].iloc[-1]), "delta": config.ph_delta},
        )

    # ---- input checks at each forecast ---------------------------------------------------

    def input_quality(
        self, day: date, fallback_hours: int, degraded: bool, notes: list[str]
    ) -> None:
        with self._engine.begin() as conn:
            self._record(
                conn,
                day,
                INPUT_CHECK,
                value=float(fallback_hours),
                threshold=0.0,
                alert=degraded or fallback_hours > 0,
                details={"degraded": degraded, "fallback_hours": fallback_hours, "notes": notes},
            )

    def data_drift(self, day: date, registry: str, version: str, model: LoadForecaster) -> None:
        """KS of the inputs of the last decisions against the champion's training window."""
        reference = self._reference(registry, version, model)
        window = self.config.ks_window_days
        days = decision_days(day - timedelta(days=window - 1), day)
        inputs = read_inputs(
            self._engine,
            local_midnight(days[0] - timedelta(days=LIVE_HISTORY_DAYS)).to_pydatetime(),
            local_midnight(day + timedelta(days=2)).to_pydatetime(),
        )
        rows = build_features(inputs, days, impute=False, decision_hour=self._decision_hour)
        if rows.empty:
            return
        recent = drift_frame(rows, inputs, model.weights)
        # The weather forecast error is known only for the hours observed at the decision.
        unknown = pd.DatetimeIndex(recent["ts"]) >= decision_time(day, self._decision_hour)
        recent.loc[unknown, "temp_err"] = np.nan
        values = ks_values(reference, recent)
        with self._engine.begin() as conn:
            for check, feature in KS_CHECKS.items():
                value = _finite(values[check])
                threshold = self.config.ks_thresholds[feature]
                self._record(
                    conn,
                    day,
                    check,
                    value=value,
                    threshold=threshold,
                    alert=value is not None and value > threshold,
                    details={"model": version, "window_days": window},
                )

    def _reference(self, registry: str, version: str, model: LoadForecaster) -> pd.DataFrame:
        key = (registry, version)
        if key not in self._references:
            first, last = model.trained_on  # target days of the training rows
            days = decision_days(first - timedelta(days=1), last - timedelta(days=1))
            inputs = read_inputs(
                self._engine,
                local_midnight(days[0] - timedelta(days=LIVE_HISTORY_DAYS)).to_pydatetime(),
                local_midnight(last + timedelta(days=1)).to_pydatetime(),
            )
            rows = build_features(inputs, days, impute=False, decision_hour=self._decision_hour)
            self._references = {key: drift_frame(rows, inputs, model.weights)}  # keep one
        return self._references[key]

    # ---- alarms --------------------------------------------------------------------------

    def _record(
        self,
        conn: Connection,
        day: date,
        name: str,
        *,
        value: float | None,
        threshold: float | None,
        alert: bool,
        details: dict[str, Any],
    ) -> None:
        raised = False
        if alert:
            last = ml_repo.last_alert_day(conn, name, day)
            raised = last is None or (day - last).days > self.config.quiet_days
        row = {
            "day": day,
            "name": name,
            "family": CHECK_FAMILIES[name],
            "value": value,
            "threshold": threshold,
            "alert": alert,
            "raised": raised,
            "details": details,
            "created_at": datetime.now(UTC),
        }
        if ml_repo.insert_check(conn, row) and raised:
            logger.warning("ML alarm %s on %s: %s (threshold %s)", name, day, value, threshold)
            self._notifier.publish(
                {
                    "type": "ml_alert",
                    "day": day.isoformat(),
                    "name": name,
                    "family": row["family"],
                    "value": value,
                    "threshold": threshold,
                }
            )

    # ---- reads (API) ---------------------------------------------------------------------

    def scores(self, start: date, end: date) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return [
                {k: _finite(v) if isinstance(v, float) else v for k, v in row.items()}
                for row in ml_repo.daily_scores(conn, start, end)
            ]

    def checks(self, start: date, end: date, name: str | None) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return ml_repo.checks(conn, start, end, name)

    def alerts(self, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return ml_repo.alerts(conn, limit)
