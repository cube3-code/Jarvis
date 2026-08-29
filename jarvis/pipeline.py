"""Der Regelkreis: Mikrofon → Erkennung → Wake-Word → Claude → Sprachausgabe.

Jeder Zustandswechsel wird auf dem Event-Bus veröffentlicht, damit das HUD
in Echtzeit mitzeichnet.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import anthropic

from .audio.capture import MicrophoneStream
from .audio.stt import SpeechToText
from .audio.tts import TextToSpeech
from .brain.client import Brain
from .brain.tools import LocalTools
from .bus import EventBus
from .config import Config

log = logging.getLogger(__name__)

_PUNCT = re.compile(r"[^\wäöüßÄÖÜ\s]+", re.UNICODE)


class Pipeline:
    def __init__(self, cfg: Config, bus: EventBus) -> None:
        self.cfg = cfg
        self.bus = bus

        self.mic = MicrophoneStream(cfg.audio, level_cb=self._on_level)
        self.stt = SpeechToText(cfg.stt)
        self.tts = TextToSpeech(cfg.tts)
        self.tools = LocalTools(cfg.memory_path, hud_publish=self._publish_panel)
        self.brain = Brain(cfg, self.tools)

        self._busy = asyncio.Lock()
        self._last_reply_at = 0.0
        self._cancelled = False
        self._speech_queue: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()
        self._speaker_task: asyncio.Task | None = None
        self._tasks: list[asyncio.Task] = []

    # -- Lebenszyklus --------------------------------------------------

    async def start(self) -> None:
        self._set_state("boot", "Lade Spracherkennung")
        await asyncio.to_thread(self.stt.load)

        if not self.tts.available():
            log.warning("Sprachausgabe nicht verfügbar - Jarvis antwortet nur im HUD")
            self.bus.publish("notice", text="Sprachausgabe inaktiv: Piper oder Stimme fehlt.")

        await self.mic.start()
        self._speaker_task = asyncio.create_task(self._speaker_loop())
        self._tasks.append(asyncio.create_task(self._listen_loop()))
        self._tasks.append(asyncio.create_task(self._telemetry_loop()))
        self._set_state("idle", self._idle_hint())
        log.info("Jarvis bereit")

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await self.mic.stop()
        await self._speech_queue.put(None)
        if self._speaker_task is not None:
            self._speaker_task.cancel()

    def _idle_hint(self) -> str:
        return 'Sag "Jarvis"' if self.cfg.wake.enabled else "Bereit"

    # -- Bus-Hilfen ----------------------------------------------------

    def _set_state(self, state: str, detail: str = "") -> None:
        self.bus.publish("state", state=state, detail=detail)

    def _on_level(self, level: float) -> None:
        self.bus.publish("level", value=round(level, 3))

    def _publish_panel(self, title: str, body: str, accent: str = "cyan") -> None:
        self.bus.publish("panel", title=title, body=body, accent=accent)

    # -- Eingang -------------------------------------------------------

    async def _listen_loop(self) -> None:
        async for audio in self.mic.segments():
            try:
                await self._handle_audio(audio)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Fehler in der Verarbeitung")
                self._set_state("idle", self._idle_hint())

    async def _handle_audio(self, audio) -> None:
        if self._busy.locked():
            # Während einer laufenden Antwort: nur auf Abbruch prüfen.
            if self.cfg.audio.barge_in:
                self.interrupt()
            return

        self._set_state("recognizing", "Verstehe")
        result = await self.stt.transcribe(audio)
        text = result.text.strip()
        if not text:
            self._set_state("idle", self._idle_hint())
            return

        log.info("Erkannt (%s): %s", result.language, text)
        addressed, stripped = self._check_wake_word(text)

        if not addressed:
            self.bus.publish("heard", text=text, addressed=False)
            self._set_state("idle", self._idle_hint())
            return

        if self._is_stop_command(stripped):
            self.interrupt()
            self._set_state("idle", self._idle_hint())
            return

        self.bus.publish("heard", text=stripped or text, addressed=True)
        await self.handle_text(stripped or text, language=result.language or "de")

    def _check_wake_word(self, text: str) -> tuple[bool, str]:
        """Prüft Ansprache. Gibt (angesprochen, Text ohne Wake-Word) zurück."""
        if not self.cfg.wake.enabled:
            return True, text

        # Kurz nach einer Antwort darf ohne Namen weitergeredet werden.
        in_window = (time.time() - self._last_reply_at) < self.cfg.wake.followup_window_s

        normalized = _PUNCT.sub(" ", text.lower())
        words = normalized.split()
        head = words[:4]
        for index, word in enumerate(head):
            if any(word.startswith(w) or w in word for w in self.cfg.wake.words):
                remainder = " ".join(words[index + 1:])
                # Originaltext bevorzugen, aber ohne den Namen davor.
                return True, self._strip_prefix(text, index + 1) or remainder
        return in_window, text

    @staticmethod
    def _strip_prefix(text: str, word_count: int) -> str:
        parts = text.split()
        return " ".join(parts[word_count:]).lstrip(",.! ").strip()

    def _is_stop_command(self, text: str) -> bool:
        clean = _PUNCT.sub(" ", text.lower()).strip()
        return clean in self.cfg.wake.stop_words or clean in {
            f"{w} mal" for w in self.cfg.wake.stop_words
        }

    # -- Verarbeitung --------------------------------------------------

    def interrupt(self) -> None:
        """Sprachausgabe abbrechen und Warteschlange leeren."""
        self._cancelled = True
        self.tts.cancel()
        while not self._speech_queue.empty():
            try:
                self._speech_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            # Ohne task_done() würde ein späteres join() ewig warten.
            self._speech_queue.task_done()
        self.bus.publish("notice", text="Abgebrochen.")

    async def handle_text(self, text: str, language: str = "de") -> None:
        """Eine Runde: Text an Claude, Antwort sprechen und anzeigen."""
        if self._busy.locked():
            return

        async with self._busy:
            self._cancelled = False
            self.mic.set_muted(not self.cfg.audio.barge_in)
            self._set_state("thinking", "Denke nach")
            self.bus.publish("user", text=text)

            lang = "de" if not language or language.startswith("de") else language

            def on_sentence(sentence: str) -> None:
                if not self._cancelled:
                    self._speech_queue.put_nowait((sentence, lang))

            def on_delta(chunk: str) -> None:
                self.bus.publish("reply_delta", text=chunk)

            def on_status(kind: str, detail: str) -> None:
                self._set_state(kind, detail)

            try:
                reply = await self.brain.respond(
                    text,
                    on_sentence=on_sentence,
                    on_delta=on_delta,
                    on_status=on_status,
                    cancelled=lambda: self._cancelled,
                )
            except anthropic.APIConnectionError:
                reply = "Keine Verbindung zur Claude-Schnittstelle."
                self._speech_queue.put_nowait((reply, "de"))
            except anthropic.RateLimitError:
                reply = "Das Anfragelimit ist erreicht. Versuch es gleich noch einmal."
                self._speech_queue.put_nowait((reply, "de"))
            except anthropic.AuthenticationError:
                reply = "Der API-Schlüssel wird nicht akzeptiert."
                self._speech_queue.put_nowait((reply, "de"))
            except Exception:
                log.exception("Antwort fehlgeschlagen")
                reply = "Da ist etwas schiefgelaufen."
                self._speech_queue.put_nowait((reply, "de"))

            self.bus.publish("reply", text=reply)

            # Warten, bis alles Gesprochene raus ist, bevor das Mikro aufgeht.
            await self._speech_queue.join()
            self._last_reply_at = time.time()
            self.mic.set_muted(False)
            self._set_state("idle", self._idle_hint())

    # -- Ausgabe -------------------------------------------------------

    async def _speaker_loop(self) -> None:
        while True:
            item = await self._speech_queue.get()
            if item is None:
                self._speech_queue.task_done()
                return
            sentence, language = item
            try:
                if not self._cancelled:
                    self._set_state("speaking", "Spreche")
                    self.bus.publish("speaking", text=sentence)
                    await self.tts.speak(sentence, language)
            except Exception:
                log.exception("Sprachausgabe fehlgeschlagen")
            finally:
                self._speech_queue.task_done()

    async def _telemetry_loop(self) -> None:
        """Systemwerte fürs HUD - unabhängig davon, ob gerade gesprochen wird."""
        try:
            import psutil
        except ImportError:
            log.info("psutil fehlt - keine Telemetrie im HUD")
            return

        psutil.cpu_percent(interval=None)  # ersten Aufruf verwerfen (immer 0.0)
        while True:
            await asyncio.sleep(3)
            try:
                mem = psutil.virtual_memory()
                payload: dict[str, Any] = {
                    "cpu": round(psutil.cpu_percent(interval=None)),
                    "ram": round(mem.percent),
                    "ram_gb": round(mem.used / 1024**3, 1),
                    "ram_total_gb": round(mem.total / 1024**3, 1),
                    "disk": round(psutil.disk_usage("/").percent),
                }
                temps = psutil.sensors_temperatures() or {}
                for label in ("k10temp", "coretemp", "zenpower", "acpitz"):
                    if temps.get(label):
                        payload["temp"] = round(temps[label][0].current)
                        break
                battery = psutil.sensors_battery()
                if battery is not None:
                    payload["battery"] = round(battery.percent)
                    payload["plugged"] = battery.power_plugged
                self.bus.publish("telemetry", **payload)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.debug("Telemetrie nicht lesbar", exc_info=True)

    # -- Steuerbefehle vom HUD ----------------------------------------

    async def command(self, action: str, payload: dict[str, Any]) -> None:
        if action == "text":
            text = str(payload.get("text", "")).strip()
            if text:
                self.bus.publish("heard", text=text, addressed=True)
                asyncio.create_task(self.handle_text(text, payload.get("language", "de")))
        elif action == "stop":
            self.interrupt()
        elif action == "reset":
            self.brain.reset()
            self.bus.publish("notice", text="Gesprächsverlauf gelöscht.")
        elif action == "mute":
            muted = bool(payload.get("value", True))
            self.mic.set_muted(muted)
            self.bus.publish("notice", text="Mikrofon aus." if muted else "Mikrofon an.")
