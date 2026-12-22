from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Connection

from app.api.deps import get_current_user, refresh_service
from app.api.schemas.dashboard import (
    AggregateOut,
    DatasetsOut,
    RefreshAcceptedOut,
    StatusOut,
)
from app.core.config import get_settings
from app.core.db import connection_scope
from app.services.catalog import CATALOG
from app.services.kpi.aggregate import UnknownDatasetError, UnknownMetricError, get_aggregate
from app.services.refresh import RefreshService
from app.services.status import get_status

router = APIRouter(dependencies=[Depends(get_current_user)])

MAX_DAYS = get_settings().refresh_window_days
Conn = Annotated[Connection, Depends(connection_scope)]
Refresh = Annotated[RefreshService, Depends(refresh_service)]


@router.get("/datasets", response_model=DatasetsOut)
def list_datasets() -> dict[str, object]:
    return {
        "max_days": MAX_DAYS,
        "datasets": [
            {
                "id": ds.id,
                "label": ds.label,
                "description": ds.description,
                "dimension_label": ds.dimension_label,
                "metrics": [asdict(m) for m in ds.metrics],
            }
            for ds in CATALOG.values()
        ],
    }


@router.get("/data/{dataset}/aggregate", response_model=AggregateOut)
def aggregate(
    dataset: str,
    conn: Conn,
    metric: str,
    days: Annotated[int, Query(ge=1, le=MAX_DAYS)] = 30,
) -> object:
    try:
        return asdict(get_aggregate(conn, dataset, metric, days))
    except UnknownDatasetError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Dataset sconosciuto: {exc}") from exc
    except UnknownMetricError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Metrica sconosciuta: {exc}") from exc


@router.get("/status", response_model=StatusOut)
def get_status_endpoint(conn: Conn, refresh: Refresh) -> object:
    return get_status(conn, refresh)


@router.post("/refresh", response_model=RefreshAcceptedOut, status_code=status.HTTP_202_ACCEPTED)
def start_refresh(refresh: Refresh) -> object:
    if not refresh.start():
        raise HTTPException(status.HTTP_409_CONFLICT, "Aggiornamento già in corso")
    return {"started": True, "refresh": refresh.snapshot()}
