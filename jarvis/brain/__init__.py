"""Auswahl des Claude-Backends.

Standard ist `claude_cli`: Jarvis spricht über die Claude-Code-CLI und nutzt
damit das vorhandene Abo, ohne API-Guthaben zu verbrauchen. `api` bleibt als
Alternative für alle, die einen API-Schlüssel einsetzen wollen.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sys
import tempfile
from pathlib import Path
from typing import Any

from ..config import Config
from .tools import LocalTools

log = logging.getLogger(__name__)

CLI_BACKEND = "claude_cli"
API_BACKEND = "api"


def make_brain(cfg: Config, tools: LocalTools, tool_token: str = "") -> Any:
    """Baut das konfigurierte Backend. Beide bieten dieselbe `respond`-Methode."""
    backend = (cfg.brain.backend or CLI_BACKEND).strip().lower()

    if backend == API_BACKEND:
        from .client import Brain
        log.info("Backend: Anthropic-API (verbraucht API-Guthaben)")
        return Brain(cfg, tools)

    if backend != CLI_BACKEND:
        log.warning("Unbekanntes Backend %r - nutze %s", backend, CLI_BACKEND)

    from .cli import CliBrain
    mcp_path = write_mcp_config(cfg, tool_token) if tool_token else None
    log.info("Backend: Claude-Code-CLI (läuft über das Abo)")
    return CliBrain(cfg, tools, mcp_config_path=mcp_path)


def write_mcp_config(cfg: Config, tool_token: str) -> str:
    """Schreibt die MCP-Konfiguration, mit der die CLI Jarvis' Werkzeuge sieht.

    Die Datei enthält das Zugriffstoken und wird deshalb nur für den eigenen
    Nutzer lesbar angelegt.
    """
    url = f"http://{cfg.server.host}:{cfg.server.port}/internal/tool"
    config = {
        "mcpServers": {
            "jarvis": {
                "command": sys.executable,
                "args": ["-m", "jarvis.brain.mcp_server"],
                "cwd": str(Path(__file__).resolve().parents[2]),
                "env": {
                    "JARVIS_TOOL_URL": url,
                    "JARVIS_TOOL_TOKEN": tool_token,
                    "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
                },
            }
        }
    }

    directory = Path(tempfile.gettempdir()) / "jarvis"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / f"mcp-{os.getpid()}.json"
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    path.chmod(0o600)
    return str(path)


def new_tool_token() -> str:
    """Frisches Token pro Start - nur der eigene MCP-Kindprozess kennt es."""
    return secrets.token_urlsafe(32)
