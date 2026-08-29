"""Sprachausgabe über Piper - lokal, offline, satzweise gestreamt.

Piper wird als Subprozess betrieben und liefert rohes PCM auf stdout. Dadurch
kann die Wiedergabe jederzeit abgebrochen werden (Barge-in), ohne auf eine
fertige WAV-Datei zu warten.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

from ..config import TtsConfig

log = logging.getLogger(__name__)

_SENTENCE_END = re.compile(r"(?<=[.!?…:])\s+|\n{2,}")


def split_sentences(text: str, min_len: int = 25) -> list[str]:
    """Teilt Text in sprechbare Häppchen, ohne Ein-Wort-Fragmente zu erzeugen.

    Kurze Bruchstücke ("Ja.") werden an den nächsten Satz angehängt - einzeln
    gesprochen klingen sie abgehackt, weil Piper pro Aufruf neu ansetzt.
    """
    parts = [p.strip() for p in _SENTENCE_END.split(text) if p and p.strip()]
    merged: list[str] = []
    for part in parts:
        if merged and len(merged[-1]) < min_len:
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


class TextToSpeech:
    def __init__(self, cfg: TtsConfig) -> None:
        self.cfg = cfg
        self._cancel = asyncio.Event()
        self._output_flag: str | None = None
        self._rates: dict[str, int] = {}
        self._lock = asyncio.Lock()

    # -- Verfügbarkeit -------------------------------------------------

    def resolve_binary(self) -> str | None:
        """Findet das Piper-Programm."""
        return find_piper(self.cfg.binary)

    def available(self) -> bool:
        if not self.cfg.enabled:
            return False
        if self.resolve_binary() is None:
            log.warning("Piper-Binary '%s' nicht gefunden - TTS deaktiviert", self.cfg.binary)
            return False
        if not Path(self.voice_for("de")).is_file():
            log.warning("Piper-Stimme fehlt: %s", self.cfg.voice_de)
            return False
        return True

    def voice_for(self, language: str) -> str:
        if language.lower().startswith("de"):
            return self.cfg.voice_de
        if Path(self.cfg.voice_en).is_file():
            return self.cfg.voice_en
        return self.cfg.voice_de

    def sample_rate_for(self, voice: str) -> int:
        """Abtastrate aus der Modell-Metadatei lesen (Voices unterscheiden sich)."""
        if voice in self._rates:
            return self._rates[voice]
        rate = self.cfg.sample_rate
        meta = Path(f"{voice}.json")
        if meta.is_file():
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
                rate = int(data.get("audio", {}).get("sample_rate", rate))
            except (json.JSONDecodeError, OSError, TypeError, ValueError):
                log.debug("Konnte Sample-Rate aus %s nicht lesen", meta, exc_info=True)
        self._rates[voice] = rate
        return rate

    def _raw_flag(self) -> str:
        """`--output_raw` (piper 1.2) vs. `--output-raw` (piper1-gpl)."""
        if self._output_flag is None:
            self._output_flag = "--output_raw"
            try:
                help_text = subprocess.run(
                    [self.resolve_binary() or self.cfg.binary, "--help"],
                    capture_output=True, text=True, timeout=15, check=False,
                ).stdout
                if "--output-raw" in help_text and "--output_raw" not in help_text:
                    self._output_flag = "--output-raw"
            except (OSError, subprocess.SubprocessError):
                log.debug("Piper --help nicht auswertbar, nutze Standardflag", exc_info=True)
        return self._output_flag

    # -- Wiedergabe ----------------------------------------------------

    def cancel(self) -> None:
        """Laufende Ausgabe abbrechen (Barge-in)."""
        self._cancel.set()

    async def speak(self, text: str, language: str = "de", on_chunk=None) -> bool:
        """Spricht `text`. Gibt False zurück, wenn abgebrochen wurde."""
        text = text.strip()
        if not text or not self.available():
            return True

        async with self._lock:
            self._cancel.clear()
            voice = self.voice_for(language)
            rate = self.sample_rate_for(voice)
            for sentence in split_sentences(text):
                if self._cancel.is_set():
                    return False
                if on_chunk is not None:
                    on_chunk(sentence)
                ok = await self._speak_chunk(sentence, voice, rate)
                if not ok:
                    return False
        return True

    async def _speak_chunk(self, text: str, voice: str, rate: int) -> bool:
        import sounddevice as sd

        cmd = [
            self.resolve_binary() or self.cfg.binary,
            "--model", voice,
            self._raw_flag(),
            "--length_scale", str(self.cfg.length_scale),
            "--noise_scale", str(self.cfg.noise_scale),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError:
            log.exception("Piper konnte nicht gestartet werden")
            return True

        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(text.encode("utf-8") + b"\n")
        await proc.stdin.drain()
        proc.stdin.close()

        stream = sd.OutputStream(
            samplerate=rate, channels=1, dtype="int16", device=self.cfg.output_device,
        )
        stream.start()
        completed = True
        try:
            while True:
                if self._cancel.is_set():
                    completed = False
                    break
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                samples = np.frombuffer(chunk, dtype=np.int16)
                await asyncio.to_thread(stream.write, samples)
        finally:
            stream.stop()
            stream.close()
            if proc.returncode is None:
                proc.kill()
            stderr = await proc.stderr.read() if proc.stderr else b""
            await proc.wait()
            if proc.returncode not in (0, None) and completed:
                log.warning("Piper endete mit %s: %s", proc.returncode, stderr.decode()[:200])
        return completed


def find_piper(configured: str) -> str | None:
    """Sucht das Piper-Programm an den Stellen, an denen es landen kann.

    `pip install piper-tts` legt es neben den laufenden Interpreter (also ins
    Venv), nicht in den PATH. Wer Jarvis mit `.venv/bin/python` startet, ohne
    das Venv zu aktivieren, findet es dort deshalb nicht über den PATH - und
    genau so steht es in der Anleitung. Reihenfolge: ausdrücklicher Pfad,
    Venv des laufenden Interpreters, PATH.
    """
    if configured and os.path.sep in configured:
        return configured if os.access(configured, os.X_OK) else None

    name = configured or "piper"
    beside = Path(sys.executable).parent / name
    if os.access(beside, os.X_OK):
        return str(beside)

    return shutil.which(name)
