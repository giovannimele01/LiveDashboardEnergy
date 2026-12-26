"""Day-ahead load forecast: forecasts, scores, monitoring, model versions (demo data only)."""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import ServicesDep, get_current_user
from app.api.schemas.forecast import (
    AlertOut,
    CheckOut,
    DailyScoreOut,
    DetectionOut,
    ForecastOut,
    ModelsOut,
)
from app.services.forecast import MlNotAvailableError
from app.services.retraining import UnknownVersionError

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("/forecast", response_model=ForecastOut)
def get_forecast(
    services: ServicesDep,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
    days: Annotated[int | None, Query(ge=1, le=93)] = None,
) -> object:
    """For every hour: actual load, published forecast, benchmark (same hour last week).

    Without `from`/`to`: up to the latest forecast day, `days` back (default two weeks).
    """
    if (start and start.tzinfo is None) or (end and end.tzinfo is None):
        raise HTTPException(422, "Date con fuso orario (UTC)")
    try:
        return services.forecast.series(start, end, days)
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


@router.get("/forecast/scores", response_model=list[DailyScoreOut])
def get_scores(
    services: ServicesDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> object:
    """Evaluated days (local dates): errors of the forecast and of the benchmark, skill, and
    their 7- and 28-day rolling values. Without dates: the last 8 weeks."""
    try:
        return services.forecast.scores(start, end)
    except MlNotAvailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/monitoring/checks", response_model=list[CheckOut])
def get_checks(
    services: ServicesDep,
    name: str | None = None,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> object:
    """Values of the monitoring checks with their thresholds (one check with `name`)."""
    try:
        return services.forecast.checks(start, end, name)
    except MlNotAvailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/monitoring/alerts", response_model=list[AlertOut])
def get_alerts(services: ServicesDep, limit: Annotated[int, Query(ge=1, le=500)] = 50) -> object:
    """Alarms raised by the monitoring, most recent first."""
    try:
        return services.forecast.alerts(limit)
    except MlNotAvailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/models/{version}/promote", response_model=ModelsOut)
def promote_model(version: str, services: ServicesDep) -> object:
    """Manual rollback: make a previous version of the current demo world the champion again.
    Automatic promotions pause for a while (ML_ROLLBACK_PAUSE_DAYS)."""
    try:
        return services.forecast.promote(version)
    except MlNotAvailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except UnknownVersionError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Versione sconosciuta: {version}") from exc


@router.get("/monitoring/detection", response_model=DetectionOut)
def get_detection(
    services: ServicesDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> object:
    """Demo only: alarms raised by the monitoring against the true drifts of the simulator
    (detected drifts, delay, false alarms). The true drifts are never used by the alarms."""
    try:
        return services.forecast.detection(start, end)
    except MlNotAvailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
