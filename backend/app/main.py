import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import Services
from app.api.routers import dashboard, forecast, health, mode, ws
from app.api.websocket import ConnectionManager
from app.core.config import get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.core.modes import GLOBAL_SCHEMA, MODE_SCHEMA
from app.scheduler import IntervalTicker
from app.services.data_mode import DataModeService, SqlSettingsStore
from app.services.forecast import ForecastService
from app.services.ingestion_jobs import IngestionJobs
from app.services.refresh import RefreshService

configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    notifier = ConnectionManager()
    notifier.bind_loop(asyncio.get_running_loop())
    refresh = RefreshService(notifier)
    ticker = IntervalTicker()
    ticker.start()
    jobs = IngestionJobs(settings, notifier)
    modes = DataModeService(
        settings,
        SqlSettingsStore(get_engine(GLOBAL_SCHEMA)),
        refresh,
        ticker,
        notifier,
        jobs,
    )
    forecast_service = ForecastService(
        settings,
        notifier,
        get_engine(MODE_SCHEMA["demo"]),
        data_clock=jobs.sim_now,
        world=modes.world_id,
        drift_events=modes.drift_events,
    )
    refresh.add_listener(forecast_service.on_data_job)
    modes.load()
    forecast_service.trigger()  # e.g. demo data without a model yet: first training
    app.state.services = Services(
        modes=modes, refresh=refresh, notifier=notifier, forecast=forecast_service
    )
    try:
        yield
    finally:
        ticker.shutdown()


def create_app(
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] = lifespan,
) -> FastAPI:
    app = FastAPI(title="Terna Energy Dashboard API", version="0.2.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router, prefix="/api", tags=["health"])
    app.include_router(mode.router, prefix="/api", tags=["mode"])
    app.include_router(dashboard.router, prefix="/api", tags=["dashboard"])
    app.include_router(forecast.router, prefix="/api", tags=["forecast"])
    app.include_router(ws.router, prefix="/api", tags=["live"])
    return app


app = create_app()
