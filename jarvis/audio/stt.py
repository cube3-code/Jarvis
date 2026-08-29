"""Spracherkennung mit faster-whisper - vollständig lokal."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import numpy as np

from ..config import SttConfig

log = logging.getLogger(__name__)


@dataclass
class Transcript:
    text: str
    language: str
    confidence: float


class SpeechToText:
    def __init__(self, cfg: SttConfig) -> None:
        self.cfg = cfg
        self._model = None

    def load(self) -> None:
        """Modell laden (blockierend - beim Start einmal aufrufen)."""
        from faster_whisper import WhisperModel

        device = self.cfg.device
        compute_type = self.cfg.compute_type
        if device == "auto":
            device, compute_type = self._autodetect(compute_type)

        log.info("Lade Whisper '%s' auf %s (%s)", self.cfg.model, device, compute_type)
        self._model = WhisperModel(
            self.cfg.model,
            device=device,
            compute_type=compute_type,
            download_root=self.cfg.download_root,
        )

    def _autodetect(self, compute_type: str) -> tuple[str, str]:
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                return "cuda", ("float16" if compute_type == "auto" else compute_type)
        except Exception:  # pragma: no cover - reine Hardware-Erkennung
            log.debug("Keine CUDA-Unterstützung erkannt", exc_info=True)
        return "cpu", ("int8" if compute_type == "auto" else compute_type)

    async def transcribe(self, audio: np.ndarray) -> Transcript:
        return await asyncio.to_thread(self._transcribe_sync, audio)

    def _transcribe_sync(self, audio: np.ndarray) -> Transcript:
        if self._model is None:
            raise RuntimeError("STT-Modell wurde nicht geladen")

        segments, info = self._model.transcribe(
            audio,
            language=self.cfg.language,
            beam_size=self.cfg.beam_size,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            condition_on_previous_text=False,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return Transcript(
            text=text,
            language=getattr(info, "language", "") or "",
            confidence=float(getattr(info, "language_probability", 0.0) or 0.0),
        )
