"""Anbindung an Claude über die Claude-Code-CLI statt über die API.

Damit läuft Jarvis auf dem vorhandenen Claude-Abo: die CLI ist bereits
angemeldet, es wird kein API-Schlüssel gebraucht und es entstehen keine
zusätzlichen Kosten pro Anfrage. Bezahlt wird mit dem Nutzungskontingent des
Abos, dessen Auslastung die CLI in `rate_limit_event` mitschickt.

Gesprochen wird satzweise, während die Antwort noch entsteht - dafür wird der
Zeilenstrom von `--output-format stream-json` gelesen.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import uuid
from typing import Any, Callable

from ..config import Config
from .sentences import SentenceEmitter
from .tools import LocalTools

log = logging.getLogger(__name__)

# Werkzeuge, die Claude Code in diesem Modus benutzen darf. Alles andere - vor
# allem Bash, Dateizugriff und Code-Ausführung - bleibt aus: ein Assistent am
# offenen Mikrofon darf keine beliebigen Befehle auf dem Rechner ausführen.
BASE_ALLOWED_TOOLS = ("WebSearch", "WebFetch")

# Schreibende Werkzeuge, die im Sprachbetrieb nichts zu suchen haben.
BLOCKED_TOOLS = ("Write", "Edit", "NotebookEdit", "Task")

MCP_SERVER_NAME = "jarvis"


def _tool_names() -> list[str]:
    from .tools import TOOL_DEFINITIONS
    return [str(item["name"]) for item in TOOL_DEFINITIONS]


class CliUnavailable(RuntimeError):
    """Die Claude-Code-CLI fehlt oder ist nicht angemeldet."""


def cli_path(configured: str) -> str | None:
    """Findet die ausführbare CLI - konfigurierter Pfad oder aus dem PATH."""
    if configured and os.path.sep in configured:
        return configured if os.access(configured, os.X_OK) else None
    return shutil.which(configured or "claude")


class CliBrain:
    """Führt Gespräche über `claude -p` und hält die Sitzung offen.

    Gleiche Schnittstelle wie `Brain` (die API-Variante), damit die Pipeline
    nicht wissen muss, welches Backend gerade läuft.
    """

    def __init__(self, cfg: Config, tools: LocalTools, mcp_config_path: str | None = None) -> None:
        self.cfg = cfg
        self.cli = cfg.brain.cli
        self.tools = tools
        self._mcp_config_path = mcp_config_path
        self._lock = asyncio.Lock()
        self._session_id: str | None = None
        self._confirmed_session = False
        self._proc: asyncio.subprocess.Process | None = None
        self._error_text: str | None = None
        # Zuletzt gemeldete Abo-Auslastung, für die Anzeige im HUD.
        self.limits: dict[str, Any] = {}

    # -- Sitzung -------------------------------------------------------

    def reset(self) -> None:
        """Neues Gespräch - die nächste Anfrage startet eine frische Sitzung."""
        self._session_id = None
        self._confirmed_session = False

    def _build_command(self, prompt: str) -> list[str]:
        binary = cli_path(self.cli.binary)
        if binary is None:
            raise CliUnavailable(
                f"Claude-Code-CLI nicht gefunden ({self.cli.binary!r}). "
                "Installation: npm install -g @anthropic-ai/claude-code"
            )

        cmd = [
            binary,
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--include-partial-messages",
            "--verbose",
            # Entfernt Bash, REPL und andere Befehls-/Code-Werkzeuge.
            "--restricted",
        ]

        if self._session_id:
            cmd += ["--resume", self._session_id]
        else:
            self._session_id = str(uuid.uuid4())
            cmd += ["--session-id", self._session_id]

        persona = _read_persona(self.cfg)
        if persona:
            cmd += ["--append-system-prompt", persona]

        if self.cli.model:
            cmd += ["--model", self.cli.model]

        allowed = list(BASE_ALLOWED_TOOLS) if self.cfg.brain.web_search else []
        if self._mcp_config_path:
            cmd += ["--mcp-config", self._mcp_config_path]
            allowed += [f"mcp__{MCP_SERVER_NAME}__{name}" for name in _tool_names()]
        if allowed:
            cmd += ["--allowed-tools", *allowed]
        # Doppelt gesichert: --restricted nimmt Bash und Code-Ausführung, hier
        # kommen die schreibenden Dateiwerkzeuge dazu. Jarvis soll recherchieren
        # und anzeigen, nicht am Dateisystem arbeiten.
        cmd += ["--disallowed-tools", *BLOCKED_TOOLS]

        # Projekt-Einstellungen des Arbeitsverzeichnisses sollen Jarvis nicht
        # umkonfigurieren; nur die Nutzer-Anmeldung wird gebraucht.
        cmd += ["--setting-sources", "user"]
        return cmd

    # -- Hauptschleife -------------------------------------------------

    async def respond(
        self,
        user_text: str,
        on_sentence: Callable[[str], Any] | None = None,
        on_delta: Callable[[str], Any] | None = None,
        on_status: Callable[[str, str], Any] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> str:
        """Eine Gesprächsrunde. Gibt den vollständigen Antworttext zurück."""
        async with self._lock:
            emitter = SentenceEmitter(on_sentence, on_delta)
            cmd = self._build_command(user_text)

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.cli.working_dir or None,
            )
            self._proc = proc
            error_text: str | None = None

            try:
                await asyncio.wait_for(
                    self._pump(proc, emitter, on_status, cancelled),
                    timeout=self.cli.timeout_s,
                )
            except asyncio.TimeoutError:
                log.warning("Antwort überschritt %.0f s - abgebrochen", self.cli.timeout_s)
                error_text = "Die Antwort hat zu lange gedauert."
            finally:
                self._proc = None
                await _shutdown(proc)

            error_text = self._error_text or error_text
            self._error_text = None

            if error_text:
                # Eine gescheiterte Runde hinterlässt möglicherweise keine
                # fortsetzbare Sitzung. Ohne Reset würde jedes weitere --resume
                # auf dieselbe kaputte Sitzung zeigen.
                self.reset()
                emitter.drop_pending()
                emitter.feed(error_text, force=True)
                return error_text

            if not self._confirmed_session:
                # Die Sitzung existiert erst, nachdem ein Lauf sie erzeugt hat.
                self.reset()

            emitter.flush()
            return emitter.text

    async def _pump(
        self,
        proc: asyncio.subprocess.Process,
        emitter: SentenceEmitter,
        on_status: Callable[[str, str], Any] | None,
        cancelled: Callable[[], bool] | None,
    ) -> None:
        """Liest den Ereignisstrom der CLI, bis die Antwort steht."""
        assert proc.stdout is not None
        async for line in proc.stdout:
            if cancelled is not None and cancelled():
                emitter.drop_pending()
                proc.terminate()
                return
            event = _parse_line(line)
            if event is None:
                continue
            failure = self._handle_event(event, emitter, on_status)
            if failure:
                self._error_text = failure

    def _handle_event(
        self,
        event: dict[str, Any],
        emitter: SentenceEmitter,
        on_status: Callable[[str, str], Any] | None,
    ) -> str | None:
        """Verarbeitet ein Ereignis des stream-json-Protokolls."""
        kind = event.get("type")

        if kind == "stream_event":
            inner = event.get("event") or {}
            if inner.get("type") == "content_block_delta":
                delta = inner.get("delta") or {}
                if delta.get("type") == "text_delta":
                    emitter.feed(delta.get("text", ""))
            return None

        if kind == "rate_limit_event":
            self.limits = _limit_summary(event.get("rate_limit_info") or {})
            if on_status is not None and self.limits.get("warn"):
                on_status("limit", self.limits.get("label", ""))
            return None

        if kind == "assistant":
            # Werkzeugaufrufe sichtbar machen, solange sie laufen.
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use" and on_status is not None:
                    on_status("tool", _tool_label(str(block.get("name", ""))))
            return None

        if kind == "result":
            self._session_id = event.get("session_id") or self._session_id
            self._confirmed_session = bool(self._session_id)
            if event.get("is_error"):
                detail = str(event.get("result") or event.get("subtype") or "unbekannt")
                log.warning("Claude-CLI meldet Fehler: %s", detail)
                return _friendly_error(detail)
        return None

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            await _shutdown(proc)


# -- Hilfen ------------------------------------------------------------


def _parse_line(line: bytes) -> dict[str, Any] | None:
    text = line.decode("utf-8", "replace").strip()
    if not text or not text.startswith("{"):
        return None
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


async def _shutdown(proc: asyncio.subprocess.Process) -> None:
    """Beendet den Subprozess, notfalls hart."""
    if proc.returncode is not None:
        return
    proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()


def _limit_summary(info: dict[str, Any]) -> dict[str, Any]:
    """Zieht die Abo-Auslastung heraus, wie sie das HUD anzeigt."""
    windows = info.get("unifiedWindows") or {}

    def pct(key: str) -> float:
        window = windows.get(key) or {}
        try:
            return round(float(window.get("utilization", 0.0)) * 100, 1)
        except (TypeError, ValueError):
            return 0.0

    five, seven = pct("five_hour"), pct("seven_day")
    highest = max(five, seven)
    return {
        "five_hour": five,
        "seven_day": seven,
        "status": str(info.get("status", "")),
        "resets_at": (windows.get("five_hour") or {}).get("resetsAt"),
        "warn": highest >= 80.0,
        "label": f"Kontingent {highest:.0f} Prozent",
    }


def _tool_label(name: str) -> str:
    """Übersetzt Werkzeugnamen in etwas, das im HUD lesbar ist."""
    plain = name.split("__")[-1]
    return {
        "WebSearch": "Recherche",
        "WebFetch": "Seite wird gelesen",
        "system_status": "Systemstatus",
        "hud_panel": "Anzeige",
        "remember": "Notiz",
        "recall": "Notizen",
        "set_volume": "Lautstärke",
    }.get(plain, plain)


def _friendly_error(detail: str) -> str:
    """Macht aus einem CLI-Fehler einen Satz, den Jarvis sprechen kann."""
    low = detail.lower()
    if "rate limit" in low or "usage limit" in low or "limit reached" in low:
        return (
            "Das Nutzungskontingent des Abos ist aufgebraucht. "
            "Sobald das Zeitfenster zurückgesetzt ist, geht es weiter."
        )
    if "not logged in" in low or "authentication" in low or "unauthorized" in low:
        return (
            "Die Claude-Anmeldung fehlt. Bitte einmal claude im Terminal starten "
            "und anmelden."
        )
    return "Da ist etwas schiefgelaufen bei der Anfrage."


def _read_persona(cfg: Config) -> str:
    path = cfg.persona_path
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
