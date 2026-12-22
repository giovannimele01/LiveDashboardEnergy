"""Application configuration, read only from environment variables / .env."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Storage
    database_url: str = "postgresql+psycopg://energy:energy@localhost:5433/energy"

    # Which source feeds the ingestion: the real Terna API or synthetic demo data.
    data_source: Literal["terna", "demo"] = "terna"

    # Terna public API (developer.terna.it)
    terna_client_id: SecretStr | None = None
    terna_client_secret: SecretStr | None = None
    terna_base_url: str = "https://api.terna.it"
    # The docs show both "Authorization: Bearer <token>" and "Authorization: <token>".
    # Set to an empty string to send the bare token.
    terna_auth_scheme: str = "Bearer"
    terna_max_days_per_call: int = 7
    terna_min_interval_s: float = 1.2
    terna_timeout_s: float = 60.0

    # Refresh: every refresh re-downloads this rolling window (days).
    refresh_window_days: int = 90

    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:8080"]
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
