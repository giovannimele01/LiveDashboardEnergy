from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from fastapi.requests import HTTPConnection
from sqlalchemy import Connection

from app.api.websocket import ConnectionManager
from app.core.db import get_engine
from app.services.data_mode import DataModeService
from app.services.forecast import ForecastService
from app.services.refresh import RefreshService


@dataclass(frozen=True)
class Services:
    """Application services, built once at startup (see `app.main.lifespan`)."""

    modes: DataModeService
    refresh: RefreshService
    notifier: ConnectionManager
    forecast: ForecastService


def get_current_user() -> None:
    """Extension point for authentication (JWT / roles in a corporate setting). No-op for now."""
    return None


def get_services(connection: HTTPConnection) -> Services:
    services: Services = connection.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


def data_connection(services: ServicesDep) -> Iterator[Connection]:
    """Read-only connection to the schema of the current data mode (demo or real)."""
    with get_engine(services.modes.schema()).connect() as conn:
        yield conn


DataConn = Annotated[Connection, Depends(data_connection)]
