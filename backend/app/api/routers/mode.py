from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import ServicesDep, get_current_user
from app.api.schemas.mode import DemoResetIn, DemoSettingsIn, DriftEventOut, ModeIn, ModeOut
from app.services.data_mode import InvalidSettingError, JobRunningError, ModeUnavailableError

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


@router.get("/demo/drift-events", response_model=list[DriftEventOut])
def drift_events(
    services: ServicesDep,
    start: Annotated[datetime, Query(alias="from")],
    end: Annotated[datetime, Query(alias="to")],
) -> object:
    """Drift events of the demo simulator: ground truth for drift detection / retraining."""
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(422, "Date con fuso orario (UTC)")
    if not timedelta(0) <= end - start <= MAX_DRIFT_SPAN:
        raise HTTPException(422, "Intervallo non valido (massimo 366 giorni)")
    return services.modes.drift_events(start, end)
