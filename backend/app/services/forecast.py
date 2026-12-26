"""Day-ahead load forecast in production (spec 0002, §7): first training, backfill, daily
forecast.

The service follows the clock of the data (the simulated clock in demo mode), not the system
clock: it is triggered after every data job and checks which events have been passed.

- No champion yet for the current demo world: train on the last 2 years with the backfill of
  the last weeks (one model per week, §7.3); the last model is registered and becomes the
  first champion if it beats the benchmark.
- The decision time of day D (10:00 local) is passed and D+1 has no forecast yet: publish it
  (the champion, or the benchmark as a fallback). Days skipped while the system was down are
  not forecast afterwards: only the latest decision day counts.
- Then the monitoring evaluates the complete days (`app.services.monitoring`) and, when due,
  a retraining starts in its own thread (`app.services.retraining`).

The ML runs in the backend process, in its own thread and with its own lock, so it never
blocks data ticks. It only works on demo data for now (spec 0002, §2): the real data has no
weather source yet.
"""

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Engine

from app.core.config import Settings
from app.db.repositories import ml as ml_repo
from app.domain.energy import TOTAL_ZONE
from app.ml.data import read_inputs
from app.ml.detection import PERMANENT_DAYS, summary
from app.ml.features import decision_time, local_midnight
from app.ml.forecasting import (
    BACKFILL,
    BENCHMARK,
    FALLBACK,
    LIVE,
    backfill,
    issue_forecast,
    latest_decision_day,
    live_window,
    training_window,
)
from app.ml.model import LoadForecaster
from app.ml.monitoring import CHECK_FAMILIES
from app.ml.registry import ModelRegistry, build_registry, registry_name
from app.services.ml_jobs import (
    WorldChangedError,
    error_text,
    fail_run,
    finish_run,
    finite,
    start_run,
)
from app.services.monitoring import ForecastMonitor
from app.services.notifier import Notifier
from app.services.retraining import Retrainer

logger = logging.getLogger(__name__)

ACCEPTABLE_SKILL = 0.30  # spec 0002, §3: below it the model is flagged
MAX_SPAN = timedelta(days=93)
DEFAULT_SPAN = timedelta(days=14)
RETRY_TRAINING_S = 60.0  # e.g. the tracking server was still starting


class MlNotAvailableError(RuntimeError):
    pass


RegistryFactory = Callable[[str], ModelRegistry]
DriftEvents = Callable[[datetime, datetime], list[dict[str, Any]]]
DETECTION_SPAN = timedelta(days=90)


class ForecastService:
    def __init__(
        self,
        settings: Settings,
        notifier: Notifier,
        engine: Engine,
        *,
        data_clock: Callable[[], datetime | None],
        world: Callable[[], str | None],
        registry_factory: RegistryFactory | None = None,
        background: bool = True,
        clock: Callable[[], float] = time.monotonic,
        drift_events: DriftEvents | None = None,
    ) -> None:
        """`world()` is the id of the current demo world, None when the forecast does not
        apply (real data, no mode chosen). `data_clock()` is the time of the data.
        `drift_events(start, end)`: the true drifts of the demo, only to verify the monitoring
        (never an input of the alarms or of the retraining)."""
        self._settings = settings
        self._notifier = notifier
        self._engine = engine
        self._data_clock = data_clock
        self._world = world
        self._registry_factory = registry_factory or (
            lambda name: build_registry(settings.mlflow_tracking_uri, name)
        )
        self._background = background
        self._clock = clock
        self.monitor = ForecastMonitor(settings, engine, notifier)
        self.retrainer = Retrainer(settings, engine, notifier, world=world, background=background)
        self._drift_events = drift_events
        self._registries: dict[str, ModelRegistry] = {}
        # World -> clock of the last failed first training (inf once it succeeded).
        self._trained: dict[str, float] = {}
        self._lock = threading.Lock()

    # ---- triggering --------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._settings.ml_enabled

    @property
    def running(self) -> bool:
        return self._lock.locked()

    def trigger(self) -> bool:
        """Run the due steps, in background. False if not applicable or already running."""
        if not self.enabled or self._world() is None:
            return False
        if not self._lock.acquire(blocking=False):
            return False
        if not self._background:
            try:
                self._run()
            finally:
                self._lock.release()
            return True

        def target() -> None:
            try:
                self._run()
            finally:
                self._lock.release()

        threading.Thread(target=target, name="ml-forecast", daemon=True).start()
        return True

    def on_data_job(self, mode: str | None, kind: str | None, status: str) -> None:
        """Listener of the data jobs (see `RefreshService.add_listener`)."""
        if mode == "demo" and status != "failed":
            self.trigger()

    def _run(self) -> None:
        world, now = self._world(), self._data_clock()
        if world is None or now is None:
            return
        hour = self._settings.ml_decision_hour
        try:
            registry = self.registry(world)
            if self._needs_training(world, registry):
                first_day = latest_decision_day(now, hour)
                try:
                    self._first_training(world, registry, now)
                except Exception:
                    self._trained[world] = self._clock()
                    self._retry_later()
                    raise
                self._trained[world] = float("inf")
                # Days passed while training: the new model had not seen them, so they are
                # forecast as part of the honest history.
                now = self._data_clock() or now
                gap = latest_decision_day(now, hour) - first_day
                for i in range(gap.days):
                    self._daily_forecast(world, registry, first_day + timedelta(days=i), BACKFILL)
            day = latest_decision_day(now, hour)
            with self._engine.connect() as conn:
                done = ml_repo.forecast_issued(conn, decision_time(day, hour).to_pydatetime())
            if not done:
                self._daily_forecast(world, registry, day, LIVE)
            self._check_world(world)
            self.monitor.evaluate(now)
            trigger = self.retrainer.due(now)
            if trigger and not self.retrainer.running:
                self.retrainer.start(world, registry, now, trigger)
        except WorldChangedError:
            logger.info("Demo reset during an ML job: results discarded")
        except Exception:
            logger.exception("ML job failed")

    def registry(self, world: str) -> ModelRegistry:
        if world not in self._registries:
            self._registries[world] = self._registry_factory(registry_name("demo", world))
        return self._registries[world]

    def _retry_later(self) -> None:
        """Try again later even if no data job comes (e.g. the demo is paused)."""
        if self._background:
            timer = threading.Timer(RETRY_TRAINING_S, self.trigger)
            timer.daemon = True
            timer.start()

    def _needs_training(self, world: str, registry: ModelRegistry) -> bool:
        """No champion for this world and no first training done (or retry after a failure).

        The registry is asked once per world and process: afterwards retraining is a decision
        of the monitoring (spec 0002, §7.2), not of this check.
        """
        last_failure = self._trained.get(world)
        if last_failure is not None and self._clock() - last_failure < RETRY_TRAINING_S:
            return False
        try:
            champion = registry.champion()
        except Exception:
            logger.exception("Model registry not reachable")
            self._trained[world] = self._clock()
            self._retry_later()
            return False
        if champion is not None:
            self._trained[world] = float("inf")
            return False
        return True

    # ---- jobs --------------------------------------------------------------------------

    def _first_training(self, world: str, registry: ModelRegistry, now: datetime) -> None:
        """Backfill of the last weeks and first champion (spec 0002, §7.3)."""
        settings = self._settings
        weeks, train_days = settings.ml_backfill_weeks, settings.ml_train_window_days
        run_id = self._start_run("training")
        try:
            self._progress("training", 0, weeks)
            day = latest_decision_day(now, settings.ml_decision_hour)
            inputs = read_inputs(self._engine, *training_window(day, train_days, weeks))
            result = backfill(
                inputs,
                day - timedelta(days=1),  # the current day is forecast live
                weeks=weeks,
                train_days=train_days,
                on_fold=lambda done, total: self._progress("training", done, total),
            )
            scores = result.scores
            promoted = bool(np.isfinite(scores.skill) and scores.skill > 0)
            metrics = {k: float(v) for k, v in scores.as_dict().items()}
            self._check_world(world)
            version = registry.register(
                result.model,
                metrics=metrics,
                params={"backfill_weeks": weeks, "window_days": train_days, "world_id": world},
                tags={"reason": "initial", "world_id": world},
            )
            if promoted:
                registry.set_champion(version.version)
            self._progress("backfill", 0, 1)
            self._check_world(world)
            with self._engine.begin() as conn:
                written = ml_repo.upsert_forecasts(conn, result.forecasts)
            self._progress("backfill", 1, 1)
            details = {
                "reason": "initial",
                "data_day": day.isoformat(),
                "promoted": promoted,
                "below_acceptable": bool(scores.skill < ACCEPTABLE_SKILL),
                "scores": finite(metrics),
                "backfill_rows": written,
                "folds": len(result.result.folds),
            }
            self._finish_run(run_id, "success", version.version, details)
        except Exception as exc:
            self._fail_run(run_id, exc)
            raise
        if promoted:
            self._notifier.publish(
                {"type": "model_promoted", "version": version.version, "reason": "initial"}
            )
        if scores.skill < ACCEPTABLE_SKILL:
            logger.warning("First model below the acceptable skill: %.2f", scores.skill)

    def _daily_forecast(self, world: str, registry: ModelRegistry, day: date, kind: str) -> None:
        run_id = self._start_run("forecast" if kind == LIVE else "backfill")
        notes: list[str] = []
        try:
            model, label = None, "none"
            try:
                champion = registry.champion()
            except Exception as exc:
                champion = None
                notes.append(f"registry non raggiungibile: {error_text(exc)}")
            if champion is not None:
                model, label = champion[1], champion[0].version
            elif not notes:
                notes.append("nessun modello champion")
            inputs = read_inputs(self._engine, *live_window(day))
            rows = issue_forecast(
                inputs, day, model, label, kind=kind, decision_hour=self._settings.ml_decision_hour
            )
            if rows.empty:
                raise ValueError(f"No target hours for {day}")
            published = rows[rows["kind"] != BENCHMARK]
            fallback_hours = int((published["kind"] == FALLBACK).sum())
            degraded = bool(published["degraded"].any())
            self._check_world(world)
            with self._engine.begin() as conn:
                ml_repo.upsert_forecasts(conn, rows)
            details = {
                "kind": kind,
                "decision_day": day.isoformat(),
                "hours": len(published),
                "fallback_hours": fallback_hours,
                "degraded": degraded,
                "notes": notes,
            }
            version = None if model is None else label
            self._finish_run(run_id, "success", version, details)
        except Exception as exc:
            self._fail_run(run_id, exc)
            raise
        self._notifier.publish(
            {
                "type": "forecast_issued",
                "kind": kind,
                "decision_day": day.isoformat(),
                "target_day": (day + timedelta(days=1)).isoformat(),
                "model": version,
                "fallback_hours": fallback_hours,
                "degraded": degraded,
            }
        )
        if kind == LIVE:
            self._input_checks(world, day, model, label, published, notes)

    def _input_checks(
        self,
        world: str,
        day: date,
        model: LoadForecaster | None,
        version: str,
        published: pd.DataFrame,
        notes: list[str],
    ) -> None:
        """Monitoring of the inputs of a live forecast; its failure never fails the forecast."""
        fallback_hours = int((published["kind"] == FALLBACK).sum())
        degraded = bool(published["degraded"].any())
        try:
            self._check_world(world)
            self.monitor.input_quality(day, fallback_hours, degraded, notes)
            if model is not None:
                self.monitor.data_drift(day, registry_name("demo", world), version, model)
        except WorldChangedError:
            raise
        except Exception:
            logger.exception("Input monitoring failed for %s", day)

    # ---- reads (API) -------------------------------------------------------------------

    def series(
        self, start: datetime | None, end: datetime | None, days: int | None = None
    ) -> dict[str, Any]:
        """Forecast, actual and benchmark per hour in [start, end).

        Defaults: up to the end of the latest forecast day (D+1), `days` back (two weeks).
        """
        self._require()
        if end is None:
            now = self._data_clock() or datetime.now(UTC)
            day = latest_decision_day(now, self._settings.ml_decision_hour)
            end = local_midnight(day + timedelta(days=2)).to_pydatetime()
        if start is None:
            start = end - (timedelta(days=days) if days else DEFAULT_SPAN)
        if end <= start or end - start > MAX_SPAN:
            raise ValueError(f"Intervallo non valido (massimo {MAX_SPAN.days} giorni)")
        with self._engine.connect() as conn:
            points = ml_repo.forecast_series(conn, start, end, TOTAL_ZONE)
        return {"start": start, "end": end, "points": points}

    def scores(self, start: date | None, end: date | None) -> list[dict[str, Any]]:
        """Daily scores with 7- and 28-day rolling metrics (default: the last 8 weeks)."""
        self._require()
        end = end or latest_decision_day(self._data_clock() or datetime.now(UTC))
        start = start or end - timedelta(days=55)
        if end < start or end - start > MAX_SPAN:
            raise ValueError(f"Intervallo non valido (massimo {MAX_SPAN.days} giorni)")
        return self.monitor.scores(start, end)

    def checks(
        self, start: date | None, end: date | None, name: str | None
    ) -> list[dict[str, Any]]:
        self._require()
        if name is not None and name not in CHECK_FAMILIES:
            raise ValueError(f"Controllo sconosciuto: {name}. Ammessi: {sorted(CHECK_FAMILIES)}")
        end = end or latest_decision_day(self._data_clock() or datetime.now(UTC))
        start = start or end - timedelta(days=55)
        if end < start or end - start > MAX_SPAN:
            raise ValueError(f"Intervallo non valido (massimo {MAX_SPAN.days} giorni)")
        return self.monitor.checks(start, end, name)

    def alerts(self, limit: int = 50) -> list[dict[str, Any]]:
        self._require()
        return self.monitor.alerts(limit)

    def promote(self, version: str) -> dict[str, Any]:
        """Manual rollback: make `version` (of the current world) the champion again."""
        world = self._require()
        now = self._data_clock() or datetime.now(UTC)
        self.retrainer.rollback(self.registry(world), version, now)
        return self.models()

    def detection(self, start: date | None, end: date | None) -> dict[str, Any]:
        """Raised alarms against the true drifts of the demo (default: the last 90 days)."""
        self._require()
        if self._drift_events is None:
            raise MlNotAvailableError("Drift veri non disponibili")
        end = end or latest_decision_day(self._data_clock() or datetime.now(UTC))
        start = start or end - DETECTION_SPAN
        if end < start or end - start > timedelta(days=366):
            raise ValueError("Intervallo non valido (massimo 366 giorni)")
        with self._engine.connect() as conn:
            alarms = ml_repo.raised_alarms(conn, start, end)
        # Drifts that started before the period may still explain its alarms.
        events = self._drift_events(
            local_midnight(start - timedelta(days=PERMANENT_DAYS)).to_pydatetime(),
            local_midnight(end + timedelta(days=1)).to_pydatetime(),
        )
        return summary(alarms, events, start, end)

    def models(self) -> dict[str, Any]:
        world = self._require()
        registry = self.registry(world)
        error = None
        try:
            versions = registry.versions()
            champion = registry.champion()
        except Exception as exc:
            versions, champion, error = [], None, error_text(exc)
        with self._engine.connect() as conn:
            runs = ml_repo.recent_runs(conn)
        return {
            "world_id": world,
            "registry": registry_name("demo", world),
            "champion": champion[0].version if champion else None,
            "versions": [
                {
                    "version": v.version,
                    "created_at": v.created_at,
                    "metrics": finite(dict(v.metrics)),
                    "tags": dict(v.tags),
                }
                for v in versions
            ],
            "runs": runs,
            "running": self.running,
            "retraining": self.retrainer.running,
            "registry_error": error,
        }

    def _require(self) -> str:
        world = self._world()
        if not self.enabled:
            raise MlNotAvailableError("La previsione del carico è disattivata (ML_ENABLED)")
        if world is None:
            raise MlNotAvailableError("La previsione del carico è disponibile solo con i dati demo")
        return world

    # ---- helpers -----------------------------------------------------------------------

    def _check_world(self, world: str) -> None:
        if self._world() != world:
            raise WorldChangedError(world)

    def _progress(self, step: str, done: int, total: int) -> None:
        self._notifier.publish({"type": "ml_progress", "step": step, "done": done, "total": total})

    def _start_run(self, kind: str) -> int:
        return start_run(self._engine, kind)

    def _fail_run(self, run_id: int, exc: Exception) -> None:
        fail_run(self._engine, run_id, exc)

    def _finish_run(
        self,
        run_id: int,
        status: str,
        version: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        finish_run(self._engine, run_id, status, version, details)
