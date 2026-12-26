"""Day-ahead load forecast: published forecasts and model versions (demo data only)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import ServicesDep, get_current_user
from app.api.schemas.forecast import ForecastOut, ModelsOut
from app.services.forecast import MlNotAvailableError

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("/forecast", response_model=ForecastOut)
def get_forecast(
    services: ServicesDep,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
) -> object:
    """For every hour: actual load, published forecast, benchmark (same hour last week).

    Without `from`/`to`: the last two weeks up to the latest forecast day.
    """
    if (start and start.tzinfo is None) or (end and end.tzinfo is None):
        raise HTTPException(422, "Date con fuso orario (UTC)")
    try:
        return services.forecast.series(start, end)
    except MlNotAvailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/models", response_model=ModelsOut)
def get_models(services: ServicesDep) -> object:
    """Registered versions of the current demo world, the champion, the latest ML jobs."""
    try:
        return services.forecast.models()
    except MlNotAvailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
