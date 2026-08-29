"""Mikrofon-Aufnahme mit energiebasierter Sprachsegmentierung.

Bewusst ohne webrtcvad/torch: eine adaptive Rauschschwelle reicht für einen
Desktop-Assistenten und spart eine Kompilier-Abhängigkeit. Der Noise-Floor
wird laufend nachgeführt, damit Lüfter oder Musik im Hintergrund nicht
dauerhaft als Sprache gelten.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque

import numpy as np

from ..config import AudioConfig

log = logging.getLogger(__name__)


class MicrophoneStream:
    """Liefert fertige Sprachsegmente als float32-Arrays (mono, 16 kHz)."""

    def __init__(self, cfg: AudioConfig, level_cb=None) -> None:
        self.cfg = cfg
        self._level_cb = level_cb
        self._loop: asyncio.AbstractEventLoop | None = None
        self._segments: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=8)
        self._stream = None

        self._block = int(cfg.sample_rate * cfg.block_ms / 1000)
        self._preroll = deque(maxlen=max(1, cfg.preroll_ms // cfg.block_ms))
        self._buffer: list[np.ndarray] = []
        self._speaking = False
        self._silence_blocks = 0
        # Nur echte Sprachblöcke zählen - Vorlauf und Endstille gehören nicht
        # zur Mindestlänge, sonst gilt jedes Türklappen als Äußerung.
        self._speech_blocks = 0
        self._noise_floor = cfg.vad_min_rms
        self._muted = False
        self._speech_detected_cb = None

        self._silence_limit = max(1, cfg.silence_end_ms // cfg.block_ms)
        self._min_blocks = max(1, cfg.min_speech_ms // cfg.block_ms)
        self._max_blocks = max(1, cfg.max_speech_ms // cfg.block_ms)

    # -- Steuerung -----------------------------------------------------

    def set_muted(self, muted: bool) -> None:
        """Während der Sprachausgabe stummschalten (verhindert Selbstgespräche)."""
        if muted and not self._muted:
            self._reset_segment()
        self._muted = muted

    def on_speech_start(self, callback) -> None:
        """Callback für Barge-in: feuert, sobald Sprache erkannt wird."""
        self._speech_detected_cb = callback

    # -- Lebenszyklus --------------------------------------------------

    async def start(self) -> None:
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        self._stream = sd.InputStream(
            samplerate=self.cfg.sample_rate,
            blocksize=self._block,
            channels=1,
            dtype="float32",
            device=self.cfg.input_device,
            callback=self._callback,
        )
        self._stream.start()
        log.info("Mikrofon aktiv (%d Hz, Block %d ms)", self.cfg.sample_rate, self.cfg.block_ms)

    async def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    async def segments(self):
        while True:
            yield await self._segments.get()

    # -- Audio-Thread --------------------------------------------------

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        if status:
            log.debug("Audio-Status: %s", status)
        mono = indata[:, 0].copy()
        rms = float(np.sqrt(np.mean(np.square(mono))) + 1e-9)

        if self._loop is not None and self._level_cb is not None:
            self._loop.call_soon_threadsafe(self._level_cb, min(1.0, rms * 12))

        threshold = max(self.cfg.vad_min_rms, self._noise_floor * self.cfg.vad_factor)
        is_speech = rms > threshold

        if is_speech and self._speech_detected_cb is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self._speech_detected_cb, rms)

        if self._muted:
            # Trotzdem den Noise-Floor pflegen, damit nach der Ausgabe die
            # Schwelle passt.
            self._track_noise(rms, is_speech=False)
            return

        self._track_noise(rms, is_speech)

        if is_speech:
            if not self._speaking:
                self._speaking = True
                self._buffer = list(self._preroll)
                self._speech_blocks = 0
            self._buffer.append(mono)
            self._speech_blocks += 1
            self._silence_blocks = 0
            if self._speech_blocks >= self._max_blocks:
                self._emit()
            return

        self._preroll.append(mono)
        if self._speaking:
            self._buffer.append(mono)
            self._silence_blocks += 1
            if self._silence_blocks >= self._silence_limit:
                self._emit()

    def _track_noise(self, rms: float, is_speech: bool) -> None:
        # Bei Stille schnell nachführen, bei Sprache nur sehr träge.
        alpha = 0.02 if not is_speech else 0.0005
        self._noise_floor = (1 - alpha) * self._noise_floor + alpha * rms

    def _emit(self) -> None:
        blocks, self._buffer = self._buffer, []
        speech_blocks, self._speech_blocks = self._speech_blocks, 0
        self._speaking = False
        self._silence_blocks = 0
        if speech_blocks < self._min_blocks:
            return
        audio = np.concatenate(blocks).astype(np.float32)
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._offer, audio)

    def _offer(self, audio: np.ndarray) -> None:
        try:
            self._segments.put_nowait(audio)
        except asyncio.QueueFull:
            log.warning("Segment verworfen - Verarbeitung hängt hinterher")

    def _reset_segment(self) -> None:
        self._buffer = []
        self._speaking = False
        self._silence_blocks = 0
        self._speech_blocks = 0
