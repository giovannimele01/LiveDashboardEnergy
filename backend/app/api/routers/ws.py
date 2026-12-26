"""Live updates over WebSocket.

Server -> client events: refresh_started, data_updated, refresh_failed, config_changed,
bootstrap_progress, drift_triggered; from the forecast: ml_progress, model_promoted,
forecast_issued, ml_alert,
model_trained.
Client -> server messages: {"type": "refresh"} starts a refresh (same as POST /refresh).
"""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import ServicesDep
from app.services.data_mode import ModeNotSelectedError

router = APIRouter()
logger = logging.getLogger(__name__)


@router.websocket("/ws")
async def live_updates(websocket: WebSocket, services: ServicesDep) -> None:
    manager = services.notifier
    await manager.connect(websocket)
    try:
        await websocket.send_json({"type": "connected"})
        while True:
            try:
                message = json.loads(await websocket.receive_text())
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and message.get("type") == "refresh":
                try:
                    started = services.modes.refresh_now()
                    error = None if started else "Aggiornamento già in corso"
                except ModeNotSelectedError as exc:
                    error = str(exc)
                if error:
                    await websocket.send_json({"type": "refresh_rejected", "error": error})
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(websocket)
