"""Whitelist of datasets, dimensions and metrics exposed by the dashboard.

Adding a metric = adding one `Metric` here. No source-specific knowledge.
"""

from dataclasses import dataclass

from sqlalchemy import Table

from app.db.models import Generation, Load, WeatherObservation
from app.domain.energy import SOURCE_LABELS, TOTAL_ZONE, ZONE_LABELS


@dataclass(frozen=True)
class Metric:
    id: str
    label: str
    unit: str
    agg: str  # key of repositories.aggregates.AGG_FUNCS
    column: str
    description: str


@dataclass(frozen=True)
class DatasetDef:
    id: str
    label: str
    description: str
    table: Table
    dimension_column: str
    dimension_label: str
    member_labels: dict[str, str]
    total_member: str | None
    metrics: tuple[Metric, ...]

    def metric(self, metric_id: str) -> Metric | None:
        return next((m for m in self.metrics if m.id == metric_id), None)


CATALOG: dict[str, DatasetDef] = {
    "load": DatasetDef(
        id="load",
        label="Total Load",
        description="Carico elettrico totale per zona di mercato",
        table=Load.__table__,  # type: ignore[arg-type]
        dimension_column="zone",
        dimension_label="Zona di mercato",
        member_labels=ZONE_LABELS,
        total_member=TOTAL_ZONE,
        metrics=(
            Metric(
                "avg_load",
                "Carico medio",
                "MW",
                "avg",
                "total_load_mw",
                "Media del carico effettivo nel periodo",
            ),
            Metric(
                "max_load",
                "Carico massimo",
                "MW",
                "max",
                "total_load_mw",
                "Valore massimo del carico effettivo nel periodo",
            ),
            Metric(
                "min_load",
                "Carico minimo",
                "MW",
                "min",
                "total_load_mw",
                "Valore minimo del carico effettivo nel periodo",
            ),
        ),
    ),
    "generation": DatasetDef(
        id="generation",
        label="Actual Generation",
        description="Produzione netta oraria nazionale per fonte primaria",
        table=Generation.__table__,  # type: ignore[arg-type]
        dimension_column="source",
        dimension_label="Fonte primaria",
        member_labels=SOURCE_LABELS,
        total_member=None,
        metrics=(
            Metric(
                "total_generation",
                "Generazione totale",
                "GWh",
                "sum",
                "generation_gwh",
                "Somma della produzione oraria nel periodo",
            ),
            Metric(
                "avg_hourly_generation",
                "Generazione media oraria",
                "GWh",
                "avg",
                "generation_gwh",
                "Media della produzione oraria nel periodo",
            ),
            Metric(
                "max_hourly_generation",
                "Generazione massima oraria",
                "GWh",
                "max",
                "generation_gwh",
                "Ora di massima produzione nel periodo",
            ),
        ),
    ),
    "weather": DatasetDef(
        id="weather",
        label="Temperatura",
        description="Temperatura osservata per zona di mercato (una città per zona)",
        table=WeatherObservation.__table__,  # type: ignore[arg-type]
        dimension_column="zone",
        dimension_label="Zona di mercato",
        member_labels=ZONE_LABELS,
        total_member=None,
        metrics=(
            Metric(
                "avg_temperature",
                "Temperatura media",
                "°C",
                "avg",
                "temperature_c",
                "Media delle temperature orarie nel periodo",
            ),
            Metric(
                "max_temperature",
                "Temperatura massima",
                "°C",
                "max",
                "temperature_c",
                "Valore orario più alto nel periodo",
            ),
            Metric(
                "min_temperature",
                "Temperatura minima",
                "°C",
                "min",
                "temperature_c",
                "Valore orario più basso nel periodo",
            ),
        ),
    ),
}
