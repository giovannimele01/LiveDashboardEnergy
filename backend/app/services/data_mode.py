"""Data mode chosen from the UI (demo / real) and demo playback settings.

The choice is persisted in `app_settings`, so it survives restarts, and can be changed at
runtime. In demo mode a ticker generates one simulated hour every `cadence_s` seconds.
"""

import logging
import random
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import Engine

from app.core.config import Settings
from app.core.modes import DATA_MODES, MODE_SCHEMA, DataMode
from app.db.repositories.app_settings import get_setting, put_setting
from app.ingestion.registry import real_source_unavailable_reason
from app.services.notifier import Notifier
from app.services.refresh import JobResult, RefreshService

logger = logging.getLogger(__name__)

# Real seconds between two simulated hours: 10 s, 1 min, 1 h (real time), 1 day.
CADENCE_OPTIONS_S: tuple[int, ...] = (10, 60, 3600, 86400)
MODE_LABELS: dict[DataMode, str] = {"demo": "Dati demo", "real": "Dati reali (Terna)"}
MAX_SEED = 2**31 - 1

_MODE_KEY = "data_mode"
_DEMO_KEY = "demo"


class ModeUnavailableError(RuntimeError):
    pass


class ModeNotSelectedError(RuntimeError):
    pass


class InvalidSettingError(ValueError):
    pass


class JobRunningError(RuntimeError):
    pass


@dataclass(frozen=True)
class DemoConfig:
    cadence_s: int
    seed: int
    paused: bool = False


class SettingsStore(Protocol):
    def get(self, key: str) -> dict[str, Any] | None: ...

    def put(self, key: str, value: dict[str, Any]) -> None: ...


class SqlSettingsStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return get_setting(conn, key)

    def put(self, key: str, value: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            put_setting(conn, key, value)


class Ticker(Protocol):
    def schedule(self, interval_s: int, fn: Callable[[], None]) -> None: ...

    def cancel(self) -> None: ...


class Jobs(Protocol):
    def real_refresh(self) -> JobResult: ...

    def demo_advance(self, seed: int) -> JobResult: ...

    def demo_reset(self, seed: int) -> JobResult: ...

    def drift_events(self, seed: int, start: datetime, end: datetime) -> list[dict[str, Any]]: ...


class DataModeService:
    def __init__(
        self,
        settings: Settings,
        store: SettingsStore,
        refresh: RefreshService,
        ticker: Ticker,
        notifier: Notifier,
        jobs: Jobs,
    ) -> None:
        self._settings = settings
        self._store = store
        self._refresh = refresh
        self._ticker = ticker
        self._notifier = notifier
        self._jobs = jobs
        self._lock = threading.RLock()
        self._mode: DataMode | None = None
        self._demo = DemoConfig(
            cadence_s=self._valid_cadence(settings.demo_default_cadence_s),
            seed=settings.demo_default_seed,
        )

    # ---- state -------------------------------------------------------------------------

    def load(self) -> None:
        """Read the persisted choice and start the demo ticker if needed."""
        with self._lock:
            stored_demo = self._store.get(_DEMO_KEY) or {}
            cadence = stored_demo.get("cadence_s")
            self._demo = DemoConfig(
                cadence_s=cadence if cadence in CADENCE_OPTIONS_S else self._demo.cadence_s,
                seed=int(stored_demo.get("seed", self._demo.seed)),
                paused=bool(stored_demo.get("paused", False)),
            )
            mode = (self._store.get(_MODE_KEY) or {}).get("mode")
            self._mode = (
                mode if mode in DATA_MODES and self.unavailable_reason(mode) is None else None
            )
            self._apply_schedule()
        logger.info("Data mode: %s, demo: %s", self._mode, self._demo)

    @property
    def mode(self) -> DataMode | None:
        return self._mode

    @property
    def demo(self) -> DemoConfig:
        return self._demo

    def schema(self) -> str:
        """Schema the dashboard reads from (real data until a mode is chosen)."""
        return MODE_SCHEMA[self._mode or "real"]

    def unavailable_reason(self, mode: str) -> str | None:
        if mode == "real":
            return real_source_unavailable_reason(self._settings)
        return None

    def describe(self) -> dict[str, Any]:
        return {
            "mode": self._mode,
            "options": [
                {
                    "id": m,
                    "label": MODE_LABELS[m],
                    "available": self.unavailable_reason(m) is None,
                    "reason": self.unavailable_reason(m),
                }
                for m in DATA_MODES
            ],
            "demo": {
                **asdict(self._demo),
                "cadence_options_s": list(CADENCE_OPTIONS_S),
                "history_days": self._settings.demo_history_days,
                "step_hours": 1,
            },
        }

    # ---- commands ----------------------------------------------------------------------

    def set_mode(self, mode: DataMode) -> None:
        reason = self.unavailable_reason(mode)
        if reason:
            raise ModeUnavailableError(reason)
        with self._lock:
            self._mode = mode
            self._store.put(_MODE_KEY, {"mode": mode})
            self._apply_schedule()
        self._publish_config()
        if mode == "demo":
            # Generates the initial history on first use, otherwise one more hour.
            self.refresh_now()

    def update_demo(self, cadence_s: int | None = None, paused: bool | None = None) -> None:
        with self._lock:
            demo = self._demo
            if cadence_s is not None:
                demo = replace(demo, cadence_s=self._valid_cadence(cadence_s))
            if paused is not None:
                demo = replace(demo, paused=paused)
            self._set_demo(demo)
            self._apply_schedule()
        self._publish_config()

    def reset_demo(self, seed: int | None = None) -> int:
        """Delete the demo data and regenerate the history. Returns the seed used."""
        if seed is not None and not 0 <= seed <= MAX_SEED:
            raise InvalidSettingError(f"Il seed deve essere compreso tra 0 e {MAX_SEED}")
        if self._refresh.running:
            raise JobRunningError("Un aggiornamento è in corso, riprova tra qualche secondo")
        with self._lock:
            new_seed = random.randint(0, MAX_SEED) if seed is None else seed
            self._set_demo(replace(self._demo, seed=new_seed))
        self._publish_config()
        if not self._refresh.start(
            lambda: self._jobs.demo_reset(new_seed), mode="demo", kind="demo_reset"
        ):
            raise JobRunningError("Un aggiornamento è in corso, riprova tra qualche secondo")
        return new_seed

    def refresh_now(self) -> bool:
        """Real mode: re-download the rolling window. Demo mode: advance one simulated hour.

        False if a job is already running.
        """
        mode = self._mode
        if mode is None:
            raise ModeNotSelectedError("Seleziona prima la modalità dei dati")
        if mode == "demo":
            seed = self._demo.seed
            return self._refresh.start(
                lambda: self._jobs.demo_advance(seed), mode="demo", kind="demo_tick"
            )
        return self._refresh.start(self._jobs.real_refresh, mode="real", kind="refresh")

    def drift_events(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return self._jobs.drift_events(self._demo.seed, start, end)

    # ---- internals ---------------------------------------------------------------------

    def _tick(self) -> None:
        if self._mode == "demo" and not self._demo.paused:
            if not self.refresh_now():
                logger.debug("Demo tick skipped: previous job still running")

    def _apply_schedule(self) -> None:
        if self._mode == "demo" and not self._demo.paused:
            self._ticker.schedule(self._demo.cadence_s, self._tick)
        else:
            self._ticker.cancel()

    def _set_demo(self, demo: DemoConfig) -> None:
        self._store.put(_DEMO_KEY, asdict(demo))
        self._demo = demo

    def _publish_config(self) -> None:
        self._notifier.publish({"type": "config_changed", **self.describe()})

    @staticmethod
    def _valid_cadence(value: Any) -> int:
        try:
            cadence = int(value)
        except (TypeError, ValueError):
            cadence = -1
        if cadence not in CADENCE_OPTIONS_S:
            raise InvalidSettingError(
                f"Cadenza non ammessa: {value}. Valori ammessi (secondi): {CADENCE_OPTIONS_S}"
            )
        return cadence
