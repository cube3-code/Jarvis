"""MCP-Server, der Jarvis' eigene Werkzeuge an die Claude-Code-CLI reicht.

Die CLI startet diese Datei als Kindprozess und spricht JSON-RPC über stdin und
stdout. Die Werkzeuge selbst laufen aber im Jarvis-Hauptprozess - der hat das
HUD, den Ereignisbus und die Notizen. Deshalb reicht dieser Server jeden Aufruf
per HTTP an `127.0.0.1` weiter, abgesichert mit einem Token, das beim Start
erzeugt und nur an diesen Kindprozess übergeben wird.

Bewusst ohne zusätzliche Abhängigkeiten: nur die Standardbibliothek, damit der
Server auch dann startet, wenn das Venv der CLI ein anderes ist.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "jarvis", "version": "1.0.0"}


def _endpoint() -> str:
    return os.environ.get("JARVIS_TOOL_URL", "http://127.0.0.1:8765/internal/tool")


def _token() -> str:
    return os.environ.get("JARVIS_TOOL_TOKEN", "")


def call_jarvis(path: str, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    """Ruft den Jarvis-Hauptprozess auf und gibt dessen Antwort zurück."""
    url = _endpoint() if path == "tool" else _endpoint().replace("/tool", f"/{path}")
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Jarvis-Token": _token(),
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _fetch_tool_definitions() -> list[dict[str, Any]]:
    """Holt die Werkzeugliste vom Hauptprozess.

    Fällt auf die im Paket definierte Liste zurück, falls Jarvis nicht
    erreichbar ist - dann meldet erst der Aufruf selbst den Fehler, und die
    CLI startet trotzdem sauber.
    """
    try:
        data = call_jarvis("tools", {}, timeout=5.0)
        tools = data.get("tools")
        if isinstance(tools, list) and tools:
            return tools
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
        pass

    try:
        from .tools import TOOL_DEFINITIONS
    except ImportError:  # als eigenständiges Skript gestartet
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
        from jarvis.brain.tools import TOOL_DEFINITIONS  # type: ignore
    return [dict(t) for t in TOOL_DEFINITIONS]


def _to_mcp_tools(definitions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Übersetzt die Anthropic-Werkzeugform in die MCP-Form."""
    tools = []
    for item in definitions:
        tools.append({
            "name": item["name"],
            "description": item.get("description", ""),
            "inputSchema": item.get("input_schema") or {"type": "object", "properties": {}},
        })
    return tools


def handle(message: dict[str, Any], tools: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Beantwortet eine JSON-RPC-Nachricht. None = keine Antwort nötig."""
    method = message.get("method")
    msg_id = message.get("id")

    # Benachrichtigungen (ohne id) werden bestätigt, aber nicht beantwortet.
    if msg_id is None:
        return None

    if method == "initialize":
        requested = (message.get("params") or {}).get("protocolVersion")
        return _ok(msg_id, {
            "protocolVersion": requested or PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })

    if method == "tools/list":
        return _ok(msg_id, {"tools": tools})

    if method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name", ""))
        arguments = params.get("arguments") or {}
        return _ok(msg_id, _run_tool(name, arguments))

    if method == "ping":
        return _ok(msg_id, {})

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Unbekannte Methode: {method}"},
    }


def _run_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        data = call_jarvis("tool", {"name": name, "input": arguments})
        text = str(data.get("result", ""))
        is_error = bool(data.get("error"))
    except urllib.error.HTTPError as exc:
        text, is_error = f"Jarvis lehnte den Aufruf ab ({exc.code}).", True
    except (urllib.error.URLError, OSError):
        text, is_error = "Jarvis ist gerade nicht erreichbar.", True
    except (json.JSONDecodeError, ValueError):
        text, is_error = "Unlesbare Antwort von Jarvis.", True

    result: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        result["isError"] = True
    return result


def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def main() -> int:
    tools = _to_mcp_tools(_fetch_tool_definitions())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(message, dict):
            continue
        response = handle(message, tools)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
