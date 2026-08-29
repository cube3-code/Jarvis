"""Anbindung an Claude: gestreamte Antworten, Websuche, lokale Werkzeuge."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Callable

import anthropic

from ..config import BrainConfig, Config
from .tools import TOOL_DEFINITIONS, LocalTools

log = logging.getLogger(__name__)

# Satzende für die stückweise Übergabe an die Sprachausgabe.
_FLUSH_AT = re.compile(r"[.!?…:]\s|\n")


class Brain:
    """Hält den Gesprächsverlauf und führt die Werkzeug-Schleife aus."""

    def __init__(self, cfg: Config, tools: LocalTools) -> None:
        self.cfg: BrainConfig = cfg.brain
        self.tools = tools
        self.client = anthropic.AsyncAnthropic()
        self._messages: list[dict[str, Any]] = []
        self._persona = self._read_persona(cfg)
        self._lock = asyncio.Lock()

    @staticmethod
    def _read_persona(cfg: Config) -> str:
        try:
            return cfg.persona_path.read_text(encoding="utf-8").strip()
        except OSError:
            log.warning("persona.md nicht lesbar - nutze Minimal-Persona")
            return "Du bist J.A.R.V.I.S., ein knapper, präziser Sprachassistent."

    # -- Zustand -------------------------------------------------------

    def reset(self) -> None:
        self._messages.clear()

    def _system_blocks(self) -> list[dict[str, Any]]:
        """Stabiler Präfix zuerst, veränderliches Wissen danach - für den Cache."""
        blocks: list[dict[str, Any]] = [{
            "type": "text",
            "text": self._persona,
            "cache_control": {"type": "ephemeral"},
        }]
        memory = self.tools.memory_summary()
        if memory:
            blocks.append({"type": "text", "text": memory})
        return blocks

    def _tool_defs(self) -> list[dict[str, Any]]:
        defs: list[dict[str, Any]] = list(TOOL_DEFINITIONS)
        if self.cfg.web_search:
            defs.append({
                "type": self.cfg.web_search_type,
                "name": "web_search",
                "max_uses": self.cfg.web_search_max_uses,
            })
        return defs

    def _trim(self) -> None:
        """Verlauf begrenzen, aber nie mitten in einer Werkzeug-Runde schneiden."""
        limit = self.cfg.history_turns
        if len(self._messages) <= limit:
            return
        cut = len(self._messages) - limit
        # Nach vorne bis zu einer User-Nachricht ohne tool_result laufen.
        while cut < len(self._messages):
            msg = self._messages[cut]
            content = msg.get("content")
            has_tool_result = isinstance(content, list) and any(
                getattr(b, "type", None) == "tool_result"
                or (isinstance(b, dict) and b.get("type") == "tool_result")
                for b in content
            )
            if msg["role"] == "user" and not has_tool_result:
                break
            cut += 1
        if cut < len(self._messages):
            del self._messages[:cut]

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
            self._messages.append({"role": "user", "content": user_text})
            self._trim()

            spoken_parts: list[str] = []
            pending = ""

            def emit(text: str, force: bool = False) -> None:
                nonlocal pending
                pending += text
                if on_delta is not None:
                    on_delta(text)
                while True:
                    match = _FLUSH_AT.search(pending)
                    if not match:
                        break
                    sentence, pending = pending[: match.end()].strip(), pending[match.end():]
                    if sentence and on_sentence is not None:
                        on_sentence(sentence)
                if force and pending.strip():
                    if on_sentence is not None:
                        on_sentence(pending.strip())
                    pending = ""

            for _ in range(8):  # Sicherheitsnetz gegen endlose Werkzeug-Ketten
                if cancelled is not None and cancelled():
                    break

                response = await self._stream_turn(emit, on_status)
                self._messages.append({"role": "assistant", "content": response.content})

                for block in response.content:
                    if block.type == "text":
                        spoken_parts.append(block.text)

                if response.stop_reason == "refusal":
                    detail = getattr(response, "stop_details", None)
                    log.info("Anfrage abgelehnt: %s", getattr(detail, "category", "unbekannt"))
                    fallback = "Diese Anfrage kann ich nicht beantworten."
                    emit(fallback, force=True)
                    return "".join(spoken_parts) or fallback

                if response.stop_reason == "pause_turn":
                    # Server-Werkzeug pausiert - unverändert fortsetzen.
                    continue

                if response.stop_reason != "tool_use":
                    break

                results = await self._run_tools(response.content, on_status)
                if not results:
                    break
                self._messages.append({"role": "user", "content": results})

            emit("", force=True)
            return "".join(spoken_parts).strip()

    async def _stream_turn(self, emit, on_status) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.cfg.model,
            "max_tokens": self.cfg.max_tokens,
            "system": self._system_blocks(),
            "messages": self._messages,
            "tools": self._tool_defs(),
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.cfg.effort},
        }
        try:
            async with self.client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    if event.type == "content_block_start":
                        block = event.content_block
                        if block.type == "thinking" and on_status is not None:
                            on_status("thinking", "Überlege")
                        elif block.type == "server_tool_use" and on_status is not None:
                            on_status("searching", "Recherchiere")
                    elif event.type == "content_block_delta":
                        if event.delta.type == "text_delta":
                            emit(event.delta.text)
                return await stream.get_final_message()
        except anthropic.RateLimitError:
            log.warning("Rate limit erreicht")
            raise
        except anthropic.APIConnectionError:
            log.warning("Keine Verbindung zur Claude-API")
            raise

    async def _run_tools(self, content, on_status) -> list[dict[str, Any]]:
        calls = [b for b in content if b.type == "tool_use"]
        if not calls:
            return []

        async def execute(call) -> dict[str, Any]:
            if on_status is not None:
                on_status("tool", call.name)
            result = await asyncio.to_thread(self.tools.run, call.name, dict(call.input))
            return {"type": "tool_result", "tool_use_id": call.id, "content": result}

        # Parallele Aufrufe parallel ausführen, Ergebnisse in einer Nachricht.
        return list(await asyncio.gather(*(execute(c) for c in calls)))
