"""Dataset -> (source, transform, validation schema, destination table), per data mode.

The only place where a concrete source is chosen. Add new datasets here.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Table

from app.core.config import Settings
from app.core.modes import DataMode
from app.db.models import Generation, IngestionRun, Load
from app.ingestion.base import DataSource, Transformer
from app.ingestion.sources.demo.drift import DriftConfig, ManualEvent
from app.ingestion.sources.demo.quality import IncidentConfig
from app.ingestion.sources.demo.simulator import EnergySimulator
from app.ingestion.sources.demo.sources import (
    DemoActualGenerationSource,
    DemoTotalLoadSource,
)
from app.ingestion.sources.terna.client import TernaClient
from app.ingestion.sources.terna.sources import (
    TernaActualGenerationSource,
    TernaTotalLoadSource,
)
from app.ingestion.transforms.common import identity
from app.ingestion.transforms.terna import transform_actual_generation, transform_total_load
from app.ingestion.validation.schema import GENERATION_SCHEMA, LOAD_SCHEMA, TableSchema


class ConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True)
class DatasetPipeline:
    dataset: str
    source: DataSource
    transform: Transformer
    schema: TableSchema
    table: Table


TABLES: dict[str, Table] = {
    "load": Load.__table__,  # type: ignore[dict-item]
    "generation": Generation.__table__,  # type: ignore[dict-item]
}
# Every table filled by the ingestion, including run tracking (used by the demo reset).
INGESTION_TABLES: tuple[Table, ...] = (*TABLES.values(), IngestionRun.__table__)  # type: ignore[arg-type]


def real_source_unavailable_reason(settings: Settings) -> str | None:
    """Why the real data source cannot be used right now, or None if it can."""
    if not settings.terna_client_id or not settings.terna_client_secret:
        return (
            "In attesa delle credenziali Terna: imposta TERNA_CLIENT_ID e "
            "TERNA_CLIENT_SECRET nel file .env e riavvia il backend."
        )
    return None


def _terna_client(settings: Settings) -> TernaClient:
    if not settings.terna_client_id or not settings.terna_client_secret:
        raise ConfigurationError(real_source_unavailable_reason(settings))
    return TernaClient(
        client_id=settings.terna_client_id.get_secret_value(),
        client_secret=settings.terna_client_secret.get_secret_value(),
        base_url=settings.terna_base_url,
        auth_scheme=settings.terna_auth_scheme,
        min_interval_s=settings.terna_min_interval_s,
        timeout_s=settings.terna_timeout_s,
    )


def demo_simulator(
    settings: Settings, seed: int, manual_events: Sequence[ManualEvent] = ()
) -> EnergySimulator:
    drift = DriftConfig(
        block_hours=settings.demo_drift_block_days * 24,
        covariate=settings.demo_drift_covariate,
        concept=settings.demo_drift_concept,
        forecast=settings.demo_drift_forecast,
        supply=settings.demo_drift_supply,
    )
    incidents = IncidentConfig(enabled=settings.demo_data_incidents)
    return EnergySimulator(seed, drift, manual_events, incidents)


def build_pipelines(
    settings: Settings, mode: DataMode, demo_seed: int | None = None
) -> list[DatasetPipeline]:
    if mode == "demo":
        sim = demo_simulator(
            settings, settings.demo_default_seed if demo_seed is None else demo_seed
        )
        return [
            DatasetPipeline(
                "load", DemoTotalLoadSource(sim), identity, LOAD_SCHEMA, TABLES["load"]
            ),
            DatasetPipeline(
                "generation",
                DemoActualGenerationSource(sim),
                identity,
                GENERATION_SCHEMA,
                TABLES["generation"],
            ),
        ]
    client = _terna_client(settings)  # shared: one token cache, one throttle
    max_days = settings.terna_max_days_per_call
    return [
        DatasetPipeline(
            "load",
            TernaTotalLoadSource(client, max_days),
            transform_total_load,
            LOAD_SCHEMA,
            TABLES["load"],
        ),
        DatasetPipeline(
            "generation",
            TernaActualGenerationSource(client, max_days),
            transform_actual_generation,
            GENERATION_SCHEMA,
            TABLES["generation"],
        ),
    ]
