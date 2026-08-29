"""Zentrale Konfiguration für J.A.R.V.I.S.

Alle Werte lassen sich per Umgebungsvariable (bzw. .env) überschreiben.
Vorrang: .env-Datei < echte Umgebungsvariablen.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HUD_DIR = PROJECT_ROOT / "hud"
DATA_DIR = Path(os.environ.get("JARVIS_DATA_DIR", Path.home() / ".local/share/jarvis"))
MODEL_DIR = DATA_DIR / "models"


def _load_dotenv() -> None:
    """Minimaler .env-Loader ohne Fremdabhängigkeit."""
    for candidate in (PROJECT_ROOT / ".env", DATA_DIR / "env"):
        if not candidate.is_file():
            continue
        for raw in candidate.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            # Echte Umgebungsvariablen gewinnen.
            os.environ.setdefault(key, value)


_load_dotenv()


def _env(key: str, default: str) -> str:
    return os.environ.get(key, default)


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "ja"}


@dataclass
class AudioConfig:
    """Mikrofon-Aufnahme und Sprachsegmentierung."""

    sample_rate: int = 16_000
    block_ms: int = 30
    input_device: str | None = None
    output_device: str | None = None
    # Adaptive Schwelle: Sprache ab noise_floor * factor
    vad_factor: float = 3.0
    vad_min_rms: float = 0.006
    # Segment gilt als beendet nach dieser Stille
    silence_end_ms: int = 700
    # Kürzere Segmente werden als Störgeräusch verworfen
    min_speech_ms: int = 300
    max_speech_ms: int = 20_000
    # Vorlauf, damit der Wortanfang nicht abgeschnitten wird
    preroll_ms: int = 400
    # Mithören während der Sprachausgabe. Nur mit Kopfhörern sinnvoll -
    # über Lautsprecher hört sich Jarvis sonst selbst zu.
    barge_in: bool = False


@dataclass
class SttConfig:
    """faster-whisper (lokal, offline)."""

    model: str = "medium"
    device: str = "auto"          # auto | cpu | cuda
    compute_type: str = "auto"    # auto | int8 | int8_float16 | float16
    # None => automatische Spracherkennung (Deutsch + Englisch)
    language: str | None = None
    beam_size: int = 1
    download_root: str = str(MODEL_DIR / "whisper")


@dataclass
class TtsConfig:
    """Piper (lokal, offline)."""

    binary: str = "piper"
    voice_de: str = str(MODEL_DIR / "piper/de_DE-thorsten-high.onnx")
    voice_en: str = str(MODEL_DIR / "piper/en_GB-alan-medium.onnx")
    output_device: str | None = None
    sample_rate: int = 22_050
    length_scale: float = 1.0
    noise_scale: float = 0.667
    enabled: bool = True


@dataclass
class CliConfig:
    """Claude-Code-CLI als Backend - läuft über das Abo, nicht über die API."""

    binary: str = "claude"
    # Leer = die CLI entscheidet (Standardmodell des Abos).
    model: str = ""
    # Arbeitsverzeichnis des CLI-Prozesses. Leer = aktuelles Verzeichnis.
    working_dir: str = ""
    # Sekunden, die eine Antwort höchstens dauern darf.
    timeout_s: float = 180.0


@dataclass
class BrainConfig:
    """Anbindung an Claude."""

    # claude_cli = vorhandenes Abo über die Claude-Code-CLI (keine API-Kosten)
    # api       = direkter API-Zugriff, verbraucht API-Guthaben
    backend: str = "claude_cli"
    cli: CliConfig = field(default_factory=CliConfig)
    model: str = "claude-opus-5"
    max_tokens: int = 8_000
    effort: str = "medium"        # low | medium | high | xhigh | max
    history_turns: int = 24
    web_search: bool = True
    web_search_max_uses: int = 6
    # Server-Tool-Variante mit dynamischer Filterung (Opus 4.6+/5, Sonnet 4.6+)
    web_search_type: str = "web_search_20260209"


@dataclass
class ServerConfig:
    """HUD-Webserver und WebSocket."""

    host: str = "127.0.0.1"
    port: int = 8765
    open_browser: bool = False


@dataclass
class WakeConfig:
    """Wake-Word-Erkennung auf Transkript-Ebene."""

    enabled: bool = True
    # Whisper schreibt den Namen unterschiedlich - alle Varianten zählen.
    words: tuple[str, ...] = (
        "jarvis", "jarvez", "jervis", "dscharvis", "charvis",
        "yarvis", "jaris", "jarwis", "jaervis",
    )
    stop_words: tuple[str, ...] = (
        "stop", "stopp", "ruhe", "schweig", "silence", "be quiet", "halt",
    )
    # Sekunden, in denen nach einer Antwort ohne Wake-Word weitergeredet werden darf
    followup_window_s: float = 25.0


@dataclass
class Config:
    audio: AudioConfig = field(default_factory=AudioConfig)
    stt: SttConfig = field(default_factory=SttConfig)
    tts: TtsConfig = field(default_factory=TtsConfig)
    brain: BrainConfig = field(default_factory=BrainConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    wake: WakeConfig = field(default_factory=WakeConfig)
    persona_path: Path = PROJECT_ROOT / "jarvis" / "persona.md"
    memory_path: Path = DATA_DIR / "memory.json"
    log_level: str = "INFO"

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()

        cfg.audio.sample_rate = _env_int("JARVIS_SAMPLE_RATE", cfg.audio.sample_rate)
        cfg.audio.input_device = os.environ.get("JARVIS_INPUT_DEVICE") or None
        cfg.audio.output_device = os.environ.get("JARVIS_OUTPUT_DEVICE") or None
        cfg.audio.vad_factor = _env_float("JARVIS_VAD_FACTOR", cfg.audio.vad_factor)
        cfg.audio.vad_min_rms = _env_float("JARVIS_VAD_MIN_RMS", cfg.audio.vad_min_rms)
        cfg.audio.silence_end_ms = _env_int("JARVIS_SILENCE_MS", cfg.audio.silence_end_ms)
        cfg.audio.barge_in = _env_bool("JARVIS_BARGE_IN", cfg.audio.barge_in)

        cfg.stt.model = _env("JARVIS_STT_MODEL", cfg.stt.model)
        cfg.stt.device = _env("JARVIS_STT_DEVICE", cfg.stt.device)
        cfg.stt.compute_type = _env("JARVIS_STT_COMPUTE", cfg.stt.compute_type)
        cfg.stt.language = os.environ.get("JARVIS_STT_LANGUAGE") or None
        cfg.stt.download_root = _env("JARVIS_STT_CACHE", cfg.stt.download_root)

        cfg.tts.enabled = _env_bool("JARVIS_TTS_ENABLED", cfg.tts.enabled)
        cfg.tts.binary = _env("JARVIS_PIPER_BIN", cfg.tts.binary)
        cfg.tts.voice_de = _env("JARVIS_VOICE_DE", cfg.tts.voice_de)
        cfg.tts.voice_en = _env("JARVIS_VOICE_EN", cfg.tts.voice_en)
        cfg.tts.length_scale = _env_float("JARVIS_TTS_SPEED", cfg.tts.length_scale)
        cfg.tts.output_device = cfg.audio.output_device

        cfg.brain.backend = _env("JARVIS_BACKEND", cfg.brain.backend).strip().lower()
        cfg.brain.cli.binary = _env("JARVIS_CLAUDE_BIN", cfg.brain.cli.binary)
        cfg.brain.cli.model = _env("JARVIS_CLI_MODEL", cfg.brain.cli.model)
        cfg.brain.cli.working_dir = _env("JARVIS_CLI_CWD", cfg.brain.cli.working_dir)
        cfg.brain.cli.timeout_s = _env_float("JARVIS_CLI_TIMEOUT", cfg.brain.cli.timeout_s)
        cfg.brain.model = _env("JARVIS_MODEL", cfg.brain.model)
        cfg.brain.max_tokens = _env_int("JARVIS_MAX_TOKENS", cfg.brain.max_tokens)
        cfg.brain.effort = _env("JARVIS_EFFORT", cfg.brain.effort)
        cfg.brain.web_search = _env_bool("JARVIS_WEB_SEARCH", cfg.brain.web_search)

        cfg.server.host = _env("JARVIS_HOST", cfg.server.host)
        cfg.server.port = _env_int("JARVIS_PORT", cfg.server.port)
        cfg.server.open_browser = _env_bool("JARVIS_OPEN_BROWSER", cfg.server.open_browser)

        cfg.wake.enabled = _env_bool("JARVIS_WAKE_WORD", cfg.wake.enabled)

        cfg.log_level = _env("JARVIS_LOG_LEVEL", cfg.log_level)

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        return cfg
