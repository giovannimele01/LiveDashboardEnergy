"""In-memory WebSocket broadcaster (single backend instance). Implements `Notifier`."""

import asyncio
import logging
from typing import Any

from fastapi import WebSocket
from fastapi.encoders import jsonable_encoder

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """The event loop serving the WebSockets; events from other threads are sent there."""
        self._loop = loop

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._clients.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._clients.discard(websocket)

    def publish(self, event: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(self.broadcast(event), loop)

    async def broadcast(self, event: dict[str, Any]) -> None:
        payload = jsonable_encoder(event)
        for websocket in list(self._clients):
            try:
                await websocket.send_json(payload)
            except Exception:  # client gone: drop it, keep serving the others
                logger.debug("Dropping WebSocket client", exc_info=True)
                self.disconnect(websocket)
