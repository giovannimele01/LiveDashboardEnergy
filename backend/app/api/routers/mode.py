from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import ServicesDep, get_current_user
from app.api.schemas.mode import (
    DataIncidentOut,
    DemoResetIn,
    DemoSettingsIn,
    DriftEventOut,
    DriftTriggerIn,
    ModeIn,
    ModeOut,
)
from app.services.data_mode import (
    DemoNotActiveError,
    InvalidSettingError,
    JobRunningError,
    ModeUnavailableError,
)

router = APIRouter(dependencies=[Depends(get_current_user)])

MAX_DRIFT_SPAN = timedelta(days=366)


@router.get("/mode", response_model=ModeOut)
def get_mode(services: ServicesDep) -> object:
    return services.modes.describe()


@router.put("/mode", response_model=ModeOut)
def set_mode(body: ModeIn, services: ServicesDep) -> object:
    try:
        services.modes.set_mode(body.mode)
    except ModeUnavailableError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return services.modes.describe()


@router.patch("/demo", response_model=ModeOut)
def update_demo(body: DemoSettingsIn, services: ServicesDep) -> object:
    try:
        services.modes.update_demo(cadence_s=body.cadence_s, paused=body.paused)
    except InvalidSettingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return services.modes.describe()


@router.post("/demo/reset", response_model=ModeOut, status_code=status.HTTP_202_ACCEPTED)
def reset_demo(body: DemoResetIn, services: ServicesDep) -> object:
    """Delete the demo data and regenerate the history (with a new seed if none is given)."""
    try:
        services.modes.reset_demo(body.seed)
    except InvalidSettingError as exc:
        raise HTTPException(422, str(exc)) from exc
    except JobRunningError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return services.modes.describe()


def _check_interval(start: datetime, end: datetime) -> None:
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(422, "Date con fuso orario (UTC)")
    if not timedelta(0) <= end - start <= MAX_DRIFT_SPAN:
        raise HTTPException(422, "Intervallo non valido (massimo 366 giorni)")


@router.get("/demo/drift-events", response_model=list[DriftEventOut])
def drift_events(
    services: ServicesDep,
    start: Annotated[datetime, Query(alias="from")],
    end: Annotated[datetime, Query(alias="to")],
) -> object:
    """Drift events of the demo simulator: ground truth for drift detection / retraining."""
    _check_interval(start, end)
    return services.modes.drift_events(start, end)


@router.post(
    "/demo/drift-events", response_model=DriftEventOut, status_code=status.HTTP_201_CREATED
)
def trigger_drift(body: DriftTriggerIn, services: ServicesDep) -> object:
    """Start a drift event of the given family at the current simulated hour."""
    try:
        return services.modes.trigger_drift(body.family)
    except InvalidSettingError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (DemoNotActiveError, JobRunningError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except RuntimeError as exc:  # e.g. no demo data yet
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.get("/demo/data-incidents", response_model=list[DataIncidentOut])
def data_incidents(
    services: ServicesDep,
    start: Annotated[datetime, Query(alias="from")],
    end: Annotated[datetime, Query(alias="to")],
) -> object:
    """Data quality incidents of the demo load feed: ground truth for data checks."""
    _check_interval(start, end)
    return services.modes.data_incidents(start, end)
