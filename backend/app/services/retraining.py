"""Retraining, promotion and manual rollback of the load forecast (spec 0002, §7.2).

- When: every `ml_retrain_every_days` days of data since the last training, or at a new
  concept or performance alarm (Page-Hinkley, 28-day skill) after it, at most once every
  `ml_retrain_cooldown_days`. Data drift and input alarms do not start a retraining.
- How: the same recipe is evaluated with a walk-forward on the last `ml_eval_weeks` weeks (one
  model per week, trained only on earlier data) and compared with the forecasts really
  published on the same evaluated days. If it is better and beats the benchmark, the recipe
  trained on the full window up to today becomes the champion.
- Every challenger is registered, also when rejected (tag `status`), so the registry keeps the
  history of the attempts.
- A manual rollback makes a previous version champion again and suspends automatic promotions
  for `ml_rollback_pause_days` days (retrainings still run and are recorded).

Retraining runs in its own thread: it takes longer than a simulated day at the fastest demo
speed, and must never delay the daily forecast, which keeps using the current champion.
"""

import logging
import threading
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine

from app.core.config import Settings
from app.db.repositories import ml as ml_repo
from app.ml.data import read_inputs
from app.ml.forecasting import challenge, latest_decision_day, promotion_decision, training_window
from app.ml.monitoring import PAGE_HINKLEY_CHECK, SKILL_CHECK
from app.ml.registry import ModelRegistry
from app.services.ml_jobs import WorldChangedError, fail_run, finish_run, finite, start_run
from app.services.notifier import Notifier

logger = logging.getLogger(__name__)

TRAINING_KINDS = ("training", "retraining")
RETRAINING_ALARMS = (PAGE_HINKLEY_CHECK, SKILL_CHECK)


class UnknownVersionError(KeyError):
    pass


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


class Retrainer:
    def __init__(
        self,
        settings: Settings,
        engine: Engine,
        notifier: Notifier,
        *,
        world: Callable[[], str | None],
        background: bool = True,
    ) -> None:
        self._settings = settings
        self._engine = engine
        self._notifier = notifier
        self._world = world
        self._background = background
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._lock.locked()

    # ---- scheduling ----------------------------------------------------------------------

    def due(self, now: datetime) -> str | None:
        """Why a retraining is due at `now` ("weekly" or the alarm), or None."""
        settings = self._settings
        today = latest_decision_day(now, settings.ml_decision_hour)
        with self._engine.connect() as conn:
            if ml_repo.last_run(conn, ["training"], status="success") is None:
                return None  # the first training comes first (and may still be running)
            last = ml_repo.last_run(conn, TRAINING_KINDS)
            details = (last or {}).get("details") or {}
            trained_day = _day(details.get("data_day"))
            if trained_day is None:
                return "weekly"  # trained before the data day was recorded
            age = (today - trained_day).days
            if age >= settings.ml_retrain_every_days:
                return "weekly"
            if age < settings.ml_retrain_cooldown_days:
                return None
            alarms = ml_repo.raised_alarms(conn, trained_day, today, RETRAINING_ALARMS)
        return alarms[0][1] if alarms else None

    def start(self, world: str, registry: ModelRegistry, now: datetime, trigger: str) -> bool:
        """Run a retraining in background. False if one is already running."""
        if not self._lock.acquire(blocking=False):
            return False

        def target() -> None:
            try:
                self.run(world, registry, now, trigger)
            except WorldChangedError:
                logger.info("Demo reset during a retraining: results discarded")
            except Exception:
                logger.exception("Retraining failed")
            finally:
                self._lock.release()

        if self._background:
            threading.Thread(target=target, name="ml-retraining", daemon=True).start()
        else:
            target()
        return True

    # ---- the job -------------------------------------------------------------------------

    def run(self, world: str, registry: ModelRegistry, now: datetime, trigger: str) -> None:
        settings = self._settings
        weeks, train_days = settings.ml_eval_weeks, settings.ml_train_window_days
        day = latest_decision_day(now, settings.ml_decision_hour)
        base = {"trigger": trigger, "data_day": day.isoformat()}
        run_id = start_run(self._engine, "retraining")
        try:
            self._progress(0, weeks)
            inputs = read_inputs(self._engine, *training_window(day, train_days, weeks))
            result = challenge(
                inputs,
                day,
                weeks=weeks,
                train_days=train_days,
                on_fold=lambda done, total: self._progress(done, total),
            )
            with self._engine.connect() as conn:
                published = ml_repo.all_daily_scores(conn)
                paused = self._paused(conn, day)
            decision = promotion_decision(result.daily, published, paused=paused)
            metrics = finite(
                {
                    "challenger_mape": decision.challenger_mape,
                    "published_mape": decision.champion_mape,
                    "naive_mape": decision.naive_mape,
                    "challenger_skill": decision.challenger_skill,
                    "days_compared": float(decision.days),
                }
            )
            self._check_world(world)
            version = registry.register(
                result.model,
                metrics={k: v for k, v in metrics.items() if v is not None},
                params={"eval_weeks": weeks, "window_days": train_days, "world_id": world},
                tags={
                    "reason": trigger,
                    "status": "promoted" if decision.promote else "rejected",
                    "world_id": world,
                },
            )
            if decision.promote:
                registry.set_champion(version.version)
            details = {
                **base,
                "promoted": decision.promote,
                "decision": decision.reason,
                **metrics,
            }
            finish_run(self._engine, run_id, "success", version.version, details)
        except Exception as exc:
            fail_run(self._engine, run_id, exc, details=base)
            raise
        finally:
            self._progress(weeks, weeks)
        self._notifier.publish(
            {
                "type": "model_trained",
                "version": version.version,
                "trigger": trigger,
                "promoted": decision.promote,
                "decision": decision.reason,
            }
        )
        if decision.promote:
            self._notifier.publish(
                {"type": "model_promoted", "version": version.version, "reason": trigger}
            )
        logger.info("Retraining (%s): version %s, %s", trigger, version.version, decision.reason)

    def _paused(self, conn: Any, day: date) -> bool:
        rollback = ml_repo.last_run(conn, ["rollback"], status="success")
        until = _day(((rollback or {}).get("details") or {}).get("pause_until"))
        return until is not None and day <= until

    # ---- manual rollback -----------------------------------------------------------------

    def rollback(self, registry: ModelRegistry, version: str, now: datetime) -> dict[str, Any]:
        """Make `version` the champion again; automatic promotions pause for a while."""
        versions = {v.version for v in registry.versions()}
        if version not in versions:
            raise UnknownVersionError(version)
        current = registry.champion()
        previous = current[0].version if current else None
        day = latest_decision_day(now, self._settings.ml_decision_hour)
        pause_until = day + timedelta(days=self._settings.ml_rollback_pause_days)
        run_id = start_run(self._engine, "rollback")
        registry.set_champion(version)
        details = {
            "previous": previous,
            "data_day": day.isoformat(),
            "pause_until": pause_until.isoformat(),
        }
        finish_run(self._engine, run_id, "success", version, details)
        self._notifier.publish({"type": "model_promoted", "version": version, "reason": "manual"})
        return details

    # ---- helpers -------------------------------------------------------------------------

    def _check_world(self, world: str) -> None:
        if self._world() != world:
            raise WorldChangedError(world)

    def _progress(self, done: int, total: int) -> None:
        self._notifier.publish(
            {"type": "ml_progress", "step": "retraining", "done": done, "total": total}
        )
