"""Model registry: versions of the load forecaster and which one is the champion (spec 0002, §9).

The rest of the ML code sees only the `ModelRegistry` protocol, so the backing store can
change without touching training or forecasting:

- `MlflowRegistry`: MLflow tracking server (runs with parameters, metrics and the model as an
  artifact; registered model versions; the champion is the "champion" alias). Uses only the
  `MlflowClient` API, no global state of the fluent API (`mlflow.start_run`...), so several
  registries (one per data mode) can live in the same process.
- `InMemoryRegistry`: for tests, and as the fallback when no tracking server is configured.

Promotion (champion/challenger) and rollback are decisions of the caller: the registry only
records versions and moves the champion.
"""

import tempfile
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from app.ml.model import LoadForecaster

CHAMPION_ALIAS = "champion"
MODEL_ARTIFACT_PATH = "model"


@dataclass(frozen=True)
class ModelVersion:
    version: str
    created_at: datetime
    run_id: str | None = None
    metrics: Mapping[str, float] = field(default_factory=dict)
    params: Mapping[str, str] = field(default_factory=dict)
    tags: Mapping[str, str] = field(default_factory=dict)


class ModelRegistry(Protocol):
    def register(
        self,
        model: LoadForecaster,
        *,
        metrics: Mapping[str, float] | None = None,
        params: Mapping[str, Any] | None = None,
        tags: Mapping[str, str] | None = None,
    ) -> ModelVersion:
        """Store a trained model as a new version (not yet champion)."""
        ...

    def set_champion(self, version: str) -> None: ...

    def champion(self) -> tuple[ModelVersion, LoadForecaster] | None:
        """The current champion and its model, or None if there is none yet."""
        ...

    def load(self, version: str) -> LoadForecaster: ...

    def versions(self) -> list[ModelVersion]:
        """All versions, oldest first."""
        ...


def model_params(model: LoadForecaster) -> dict[str, str]:
    """Parameters that describe a trained model, as strings (MLflow stores them so)."""
    params: dict[str, Any] = {
        "target": model.config.target,
        "level": model.config.level,
        "rounds": model.config.rounds,
        "train_first_day": model.trained_on[0].isoformat(),
        "train_last_day": model.trained_on[1].isoformat(),
        "train_rows": model.n_rows,
    }
    params.update({f"xgb_{k}": v for k, v in model.config.params.items()})
    return {k: str(v) for k, v in params.items()}


def _all_params(model: LoadForecaster, extra: Mapping[str, Any] | None) -> dict[str, str]:
    params = model_params(model)
    params.update({k: str(v) for k, v in (extra or {}).items()})
    return params


class InMemoryRegistry:
    def __init__(self) -> None:
        self._versions: dict[str, tuple[ModelVersion, LoadForecaster]] = {}
        self._champion: str | None = None
        self._lock = threading.Lock()

    def register(
        self,
        model: LoadForecaster,
        *,
        metrics: Mapping[str, float] | None = None,
        params: Mapping[str, Any] | None = None,
        tags: Mapping[str, str] | None = None,
    ) -> ModelVersion:
        with self._lock:
            version = ModelVersion(
                version=str(len(self._versions) + 1),
                created_at=datetime.now(UTC),
                metrics=dict(metrics or {}),
                params=_all_params(model, params),
                tags=dict(tags or {}),
            )
            self._versions[version.version] = (version, model)
            return version

    def set_champion(self, version: str) -> None:
        with self._lock:
            if version not in self._versions:
                raise KeyError(f"Unknown model version: {version}")
            self._champion = version

    def champion(self) -> tuple[ModelVersion, LoadForecaster] | None:
        with self._lock:
            return self._versions[self._champion] if self._champion else None

    def load(self, version: str) -> LoadForecaster:
        return self._versions[version][1]

    def versions(self) -> list[ModelVersion]:
        with self._lock:
            return [v for v, _ in self._versions.values()]


class MlflowRegistry:
    """Registry on an MLflow tracking server (or any MLflow tracking URI, e.g. sqlite)."""

    def __init__(self, tracking_uri: str, *, experiment: str, model_name: str) -> None:
        from mlflow.tracking import MlflowClient  # imported lazily: heavy, optional at runtime

        self.model_name = model_name
        self._client = MlflowClient(tracking_uri=tracking_uri, registry_uri=tracking_uri)
        self._experiment = experiment
        self._experiment_id: str | None = None
        self._cache: dict[str, LoadForecaster] = {}  # version -> model (versions are immutable)
        self._lock = threading.Lock()

    def _experiment_ref(self) -> str:
        if self._experiment_id is None:
            found = self._client.get_experiment_by_name(self._experiment)
            self._experiment_id = (
                found.experiment_id if found else self._client.create_experiment(self._experiment)
            )
        return self._experiment_id

    def _ensure_registered_model(self) -> None:
        from mlflow.exceptions import MlflowException

        try:
            self._client.get_registered_model(self.model_name)
        except MlflowException:
            self._client.create_registered_model(self.model_name)

    def register(
        self,
        model: LoadForecaster,
        *,
        metrics: Mapping[str, float] | None = None,
        params: Mapping[str, Any] | None = None,
        tags: Mapping[str, str] | None = None,
    ) -> ModelVersion:
        with self._lock:
            run = self._client.create_run(self._experiment_ref(), tags=dict(tags or {}))
            run_id = run.info.run_id
            try:
                for key, value in _all_params(model, params).items():
                    self._client.log_param(run_id, key, value)
                for key, number in (metrics or {}).items():
                    self._client.log_metric(run_id, key, float(number))
                with tempfile.TemporaryDirectory() as tmp:
                    model.save(Path(tmp))
                    self._client.log_artifacts(run_id, tmp, MODEL_ARTIFACT_PATH)
                self._ensure_registered_model()
                created = self._client.create_model_version(
                    self.model_name,
                    source=f"{run.info.artifact_uri}/{MODEL_ARTIFACT_PATH}",
                    run_id=run_id,
                    tags=dict(tags or {}),
                )
            except Exception:
                self._client.set_terminated(run_id, status="FAILED")
                raise
            self._client.set_terminated(run_id)
            self._cache[str(created.version)] = model
            return self._describe(created)

    def set_champion(self, version: str) -> None:
        self._client.set_registered_model_alias(self.model_name, CHAMPION_ALIAS, version)

    def champion(self) -> tuple[ModelVersion, LoadForecaster] | None:
        from mlflow.exceptions import MlflowException

        try:
            found = self._client.get_model_version_by_alias(self.model_name, CHAMPION_ALIAS)
        except MlflowException:
            return None  # no registered model, or no champion yet
        version = self._describe(found)
        return version, self.load(version.version)

    def load(self, version: str) -> LoadForecaster:
        with self._lock:
            if version not in self._cache:
                found = self._client.get_model_version(self.model_name, version)
                if not found.run_id:
                    raise ValueError(f"Model version {version} has no run")
                with tempfile.TemporaryDirectory() as tmp:
                    path = self._client.download_artifacts(found.run_id, MODEL_ARTIFACT_PATH, tmp)
                    self._cache[version] = LoadForecaster.load(Path(path))
            return self._cache[version]

    def versions(self) -> list[ModelVersion]:
        from mlflow.exceptions import MlflowException

        try:
            # The model name comes from the configuration, never from a request.
            found = self._client.search_model_versions(f"name='{self.model_name}'")
        except MlflowException:
            return []
        return sorted((self._describe(v) for v in found), key=lambda v: int(v.version))

    def _describe(self, found: Any) -> ModelVersion:
        metrics: dict[str, float] = {}
        params: dict[str, str] = {}
        if found.run_id:
            data = self._client.get_run(found.run_id).data
            metrics, params = dict(data.metrics), dict(data.params)
        return ModelVersion(
            version=str(found.version),
            created_at=datetime.fromtimestamp(found.creation_timestamp / 1000, tz=UTC),
            run_id=found.run_id,
            metrics=metrics,
            params=params,
            tags=dict(found.tags or {}),
        )


def registry_name(mode: str, world_id: str | None = None) -> str:
    """Name of the experiment and of the registered model.

    One per data mode, so that demo models never become champions of real data; in demo mode
    one per "world" (spec 0002, §7.4), because a reset generates different data.
    """
    return f"load-forecast-{mode}-{world_id}" if world_id else f"load-forecast-{mode}"


def build_registry(tracking_uri: str | None, name: str) -> ModelRegistry:
    """MLflow if a tracking URI is configured, else in memory (lost at restart)."""
    if not tracking_uri:
        return InMemoryRegistry()
    return MlflowRegistry(tracking_uri, experiment=name, model_name=name)
