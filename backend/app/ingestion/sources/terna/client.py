"""HTTP client for the Terna public API (developer.terna.it).

- OAuth2 client credentials: POST /public-api/access-token, token valid `expires_in` s.
- Client-side throttling between calls and retry with exponential backoff on 429/5xx.
"""

import logging
import threading
import time
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)

TOKEN_PATH = "/public-api/access-token"
_TOKEN_SAFETY_MARGIN_S = 30.0


class TernaAuthError(RuntimeError):
    """Credentials rejected or token endpoint unusable: not retried."""


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code in (401, 429) or code >= 500
    return False


class TernaClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        base_url: str = "https://api.terna.it",
        auth_scheme: str = "Bearer",
        min_interval_s: float = 1.2,
        timeout_s: float = 60.0,
        http: httpx.Client | None = None,
        max_attempts: int = 5,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._auth_scheme = auth_scheme.strip()
        self._min_interval_s = min_interval_s
        self._http = http or httpx.Client(base_url=base_url, timeout=timeout_s)
        self._token: str | None = None
        self._token_expiry = 0.0
        self._last_call = 0.0
        self._lock = threading.Lock()
        self._max_attempts = max_attempts

    def _throttle(self) -> None:
        wait = self._min_interval_s - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _get_token(self) -> str:
        if self._token and time.monotonic() < self._token_expiry - _TOKEN_SAFETY_MARGIN_S:
            return self._token
        self._throttle()
        resp = self._http.post(
            TOKEN_PATH,
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "client_credentials",
            },
        )
        if resp.status_code in (400, 401, 403):
            raise TernaAuthError(
                f"Terna token request rejected (HTTP {resp.status_code}): "
                "check TERNA_CLIENT_ID / TERNA_CLIENT_SECRET"
            )
        resp.raise_for_status()
        body = resp.json()
        self._token = str(body["access_token"])
        self._token_expiry = time.monotonic() + float(body.get("expires_in", 300))
        logger.debug("Obtained new Terna access token")
        return self._token

    def _auth_header(self, token: str) -> str:
        return f"{self._auth_scheme} {token}" if self._auth_scheme else token

    def get_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        @retry(
            retry=retry_if_exception(_is_retryable),
            wait=wait_exponential(multiplier=2, min=2, max=60),
            stop=stop_after_attempt(self._max_attempts),
            reraise=True,
        )
        def _call() -> dict[str, Any]:
            with self._lock:
                token = self._get_token()
                self._throttle()
                resp = self._http.get(
                    path,
                    params=params,
                    headers={
                        "Authorization": self._auth_header(token),
                        "Accept": "application/json",
                    },
                )
                if resp.status_code == 401:
                    self._token = None  # force a fresh token on retry
                if resp.status_code >= 400:
                    logger.warning("Terna %s returned HTTP %s", path, resp.status_code)
                resp.raise_for_status()
                # The docs state that unknown filter values yield an empty body.
                if not resp.content.strip():
                    return {}
                data: dict[str, Any] = resp.json()
                return data

        return _call()
