"""Interner Event-Bus.

Die Pipeline veröffentlicht Zustandsänderungen, der WebSocket-Server verteilt
sie an alle verbundenen HUD-Clients. Bewusst simpel gehalten: ein
Publish/Subscribe über asyncio.Queue, ohne externe Broker.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator


class EventBus:
    def __init__(self, replay_size: int = 40) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._replay: list[dict[str, Any]] = []
        self._replay_size = replay_size
        self._state: dict[str, Any] = {"state": "boot"}

    @property
    def state(self) -> dict[str, Any]:
        return dict(self._state)

    def publish(self, kind: str, **payload: Any) -> None:
        """Feuert ein Event an alle Abonnenten (non-blocking)."""
        event = {"kind": kind, "ts": time.time(), **payload}

        if kind == "state":
            self._state = {"state": payload.get("state"), "detail": payload.get("detail")}

        # Nur inhaltliche Events wiederholen - Pegel und Telemetrie sind Wegwerfware.
        if kind not in {"level", "telemetry", "reply_delta", "quota"}:
            self._replay.append(event)
            del self._replay[: max(0, len(self._replay) - self._replay_size)]

        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Langsamer Client: ältestes Event verwerfen statt zu blockieren.
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    def history(self) -> list[dict[str, Any]]:
        return list(self._replay)

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers.discard(queue)
