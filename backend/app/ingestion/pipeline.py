"""extract -> transform -> validate -> load, independent of the data source."""

import logging
from dataclasses import dataclass
from datetime import datetime

from app.ingestion.base import DataSource, Loader, RunTracker, Transformer
from app.ingestion.validation.schema import TableSchema, validate

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PipelineResult:
    run_id: int
    dataset: str
    rows_extracted: int
    rows_loaded: int
    rows_rejected: int


def run_pipeline(
    dataset: str,
    source: DataSource,
    transform: Transformer,
    schema: TableSchema,
    loader: Loader,
    tracker: RunTracker,
    start: datetime,
    end: datetime,
) -> PipelineResult:
    run_id = tracker.start(dataset, source.name, start, end)
    log = logging.LoggerAdapter(logger, {"run_id": run_id})
    log.info("[run=%s] %s from %s: %s -> %s", run_id, dataset, source.name, start, end)
    extracted = 0
    try:
        raw = source.extract(start, end)
        extracted = len(raw)
        result = validate(transform(raw), schema)
        rejected = len(result.rejected)
        if rejected:
            log.warning("[run=%s] rejected %d rows: %s", run_id, rejected, result.reasons_summary())
        loaded = loader.upsert(dataset, result.valid)
    except Exception as exc:
        tracker.finish(run_id, "failed", rows_extracted=extracted, error=str(exc)[:2000])
        log.exception("[run=%s] failed", run_id)
        raise
    tracker.finish(
        run_id, "success", rows_extracted=extracted, rows_loaded=loaded, rows_rejected=rejected
    )
    log.info(
        "[run=%s] done: extracted=%d loaded=%d rejected=%d", run_id, extracted, loaded, rejected
    )
    return PipelineResult(run_id, dataset, extracted, loaded, rejected)
