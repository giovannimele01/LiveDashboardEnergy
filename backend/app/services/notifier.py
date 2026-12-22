"""Push notifications to connected clients.

Services publish events through this interface without knowing the transport. Today it
is an in-memory WebSocket broadcaster (single instance); with several backend instances
it can be swapped for Redis pub/sub or Postgres LISTEN/NOTIFY without touching services.
"""

from typing import Any, Protocol


class Notifier(Protocol):
    def publish(self, event: dict[str, Any]) -> None:
        """Send an event to every client. Must be safe to call from any thread."""


class NullNotifier:
    def publish(self, event: dict[str, Any]) -> None:
        return None
