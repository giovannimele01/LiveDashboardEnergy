from datetime import date

import numpy as np
import pytest

from app.ml.features import build_features, decision_days
from app.ml.model import DEFAULT_PARAMS, LoadForecaster, ModelConfig
from app.ml.registry import (
    InMemoryRegistry,
    MlflowRegistry,
    ModelRegistry,
    build_registry,
    registry_name,
)
from tests.ml.synthetic import synthetic_inputs

ROWS = build_features(
    synthetic_inputs(date(2026, 1, 5), 50),
    decision_days(date(2026, 1, 20), date(2026, 2, 20)),
    impute=False,
)
FAST = ModelConfig(rounds=20, params={**DEFAULT_PARAMS, "eta": 0.3})


def _model(seed: int = 0) -> LoadForecaster:
    config = ModelConfig(rounds=FAST.rounds, params={**FAST.params, "seed": seed})
    return LoadForecaster.fit(ROWS, {"NORD": 0.7, "SUD": 0.3}, config)


def test_saved_model_predicts_the_same(tmp_path):
    model = _model()
    model.save(tmp_path / "m")
    loaded = LoadForecaster.load(tmp_path / "m")
    np.testing.assert_allclose(loaded.predict(ROWS), model.predict(ROWS), rtol=1e-6)
    assert loaded.weights == model.weights
    assert loaded.trained_on == model.trained_on and loaded.n_rows == model.n_rows
    assert loaded.config == model.config


def test_unknown_model_format_is_refused(tmp_path):
    _model().save(tmp_path)
    meta = tmp_path / "meta.json"
    meta.write_text(meta.read_text().replace('"format_version": 1', '"format_version": 99'))
    with pytest.raises(ValueError, match="format"):
        LoadForecaster.load(tmp_path)


def _exercise(registry: ModelRegistry) -> None:
    assert registry.champion() is None and registry.versions() == []
    first = registry.register(_model(0), metrics={"skill": 0.35}, tags={"reason": "initial"})
    second = registry.register(_model(1), metrics={"skill": 0.38}, params={"window_days": 730})
    assert registry.champion() is None  # registering does not promote

    registry.set_champion(first.version)
    current = registry.champion()
    assert current is not None and current[0].version == first.version
    assert current[0].metrics["skill"] == pytest.approx(0.35)

    registry.set_champion(second.version)  # promotion
    registry.set_champion(first.version)  # rollback
    current = registry.champion()
    assert current is not None and current[0].version == first.version
    np.testing.assert_allclose(current[1].predict(ROWS), _model(0).predict(ROWS), rtol=1e-6)

    versions = registry.versions()
    assert [v.version for v in versions] == [first.version, second.version]
    assert versions[1].params["window_days"] == "730"
    assert versions[1].params["target"] == "relative"
    assert versions[0].tags["reason"] == "initial"


def test_in_memory_registry():
    _exercise(InMemoryRegistry())
    with pytest.raises(KeyError):
        InMemoryRegistry().set_champion("1")


def test_mlflow_registry(tmp_path, monkeypatch):
    pytest.importorskip("mlflow")
    monkeypatch.chdir(tmp_path)  # sqlite store: artifacts go to ./mlruns
    registry = MlflowRegistry(
        f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}", experiment="test", model_name="test"
    )
    _exercise(registry)
    # A fresh client (e.g. after a restart) downloads the champion from the store.
    again = MlflowRegistry(registry._client.tracking_uri, experiment="test", model_name="test")
    current = again.champion()
    assert current is not None and current[0].version == "1"
    np.testing.assert_allclose(current[1].predict(ROWS), _model(0).predict(ROWS), rtol=1e-6)


def test_registry_without_tracking_uri_is_in_memory():
    assert isinstance(build_registry(None, "x"), InMemoryRegistry)
    assert isinstance(build_registry("", "x"), InMemoryRegistry)


def test_registry_names_separate_modes_and_worlds():
    assert registry_name("real") == "load-forecast-real"
    assert registry_name("demo", "ab12") == "load-forecast-demo-ab12"
