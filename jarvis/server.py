"""HTTP-Server für das HUD plus WebSocket für Live-Events."""

from __future__ import annotations

import json
import logging
from typing import Any

from aiohttp import WSMsgType, web

from .bus import EventBus
from .config import HUD_DIR, Config
from .pipeline import Pipeline

log = logging.getLogger(__name__)


def build_app(cfg: Config, bus: EventBus, pipeline: Pipeline) -> web.Application:
    app = web.Application()

    async def index(_: web.Request) -> web.StreamResponse:
        return web.FileResponse(HUD_DIR / "index.html")

    async def health(_: web.Request) -> web.StreamResponse:
        return web.json_response({"status": "ok", **bus.state})

    async def websocket(request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        log.info("HUD verbunden von %s", request.remote)

        # Neuer Client bekommt den letzten Zustand plus etwas Verlauf.
        await ws.send_json({"kind": "state", **bus.state})
        for event in bus.history():
            await ws.send_json(event)

        async def pump() -> None:
            async for event in bus.subscribe():
                if ws.closed:
                    return
                await ws.send_json(event)

        import asyncio

        pump_task = asyncio.create_task(pump())
        try:
            async for msg in ws:
                if msg.type is not WSMsgType.TEXT:
                    continue
                try:
                    data: dict[str, Any] = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                action = str(data.get("action", ""))
                if action:
                    await pipeline.command(action, data)
        finally:
            pump_task.cancel()
            log.info("HUD getrennt")
        return ws

    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/ws", websocket)
    app.router.add_static("/static", HUD_DIR, name="static")
    return app


async def run_server(cfg: Config, app: web.Application) -> web.AppRunner:
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, cfg.server.host, cfg.server.port)
    await site.start()
    log.info("HUD läuft auf http://%s:%d", cfg.server.host, cfg.server.port)
    return runner
