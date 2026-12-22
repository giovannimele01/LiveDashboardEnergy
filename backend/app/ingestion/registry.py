"""Dataset -> (source, transform, validation schema, destination table).

The only place where a concrete source is chosen. Add new datasets here.
"""

from dataclasses import dataclass

from sqlalchemy import Table

from app.core.config import Settings
from app.db.models import Generation, Load
from app.ingestion.base import DataSource, Transformer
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


def _terna_client(settings: Settings) -> TernaClient:
    if not settings.terna_client_id or not settings.terna_client_secret:
        raise ConfigurationError(
            "Credenziali Terna mancanti: imposta TERNA_CLIENT_ID e TERNA_CLIENT_SECRET nel "
            "file .env, oppure usa DATA_SOURCE=demo."
        )
    return TernaClient(
        client_id=settings.terna_client_id.get_secret_value(),
        client_secret=settings.terna_client_secret.get_secret_value(),
        base_url=settings.terna_base_url,
        auth_scheme=settings.terna_auth_scheme,
        min_interval_s=settings.terna_min_interval_s,
        timeout_s=settings.terna_timeout_s,
    )


def build_pipelines(settings: Settings) -> list[DatasetPipeline]:
    if settings.data_source == "demo":
        return [
            DatasetPipeline("load", DemoTotalLoadSource(), identity, LOAD_SCHEMA, TABLES["load"]),
            DatasetPipeline(
                "generation",
                DemoActualGenerationSource(),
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
