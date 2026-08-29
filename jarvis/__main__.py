"""Einstiegspunkt: `python -m jarvis` oder `jarvis`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
import webbrowser

from .bus import EventBus
from .config import Config
from .pipeline import Pipeline
from .server import build_app, run_server


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jarvis", description="Lokaler Jarvis mit Claude")
    parser.add_argument("--no-voice", action="store_true",
                        help="Nur HUD und Texteingabe, kein Mikrofon und keine Sprachausgabe")
    parser.add_argument("--no-wake-word", action="store_true",
                        help="Auf jede Äußerung reagieren, ohne 'Jarvis' davor")
    parser.add_argument("--open", action="store_true", help="HUD im Browser öffnen")
    parser.add_argument("--port", type=int, help="Port für das HUD")
    parser.add_argument("--model", help="Claude-Modell (Standard: claude-opus-5)")
    parser.add_argument("--check", action="store_true",
                        help="Nur die Einrichtung prüfen und beenden")
    parser.add_argument("-v", "--verbose", action="store_true", help="Debug-Ausgaben")
    return parser.parse_args()


def _claude_login_state(binary: str) -> tuple[bool, str]:
    """Fragt die CLI, ob sie angemeldet ist.

    Ein kurzer Lauf ohne Werkzeuge ist der verlässlichste Test - eine reine
    Dateiprüfung würde abgelaufene Anmeldungen nicht bemerken.
    """
    import json
    import subprocess

    try:
        proc = subprocess.run(
            [binary, "-p", "ok", "--output-format", "json", "--restricted"],
            capture_output=True, text=True, timeout=90,
        )
    except FileNotFoundError:
        return False, "CLI nicht ausführbar"
    except subprocess.TimeoutExpired:
        return False, "CLI antwortet nicht (Zeitüberschreitung)"

    if proc.returncode == 0:
        try:
            data = json.loads(proc.stdout or "{}")
            if not data.get("is_error", False):
                return True, ""
        except json.JSONDecodeError:
            return True, ""

    detail = (proc.stderr or proc.stdout or "").strip().splitlines()
    message = detail[-1][:120] if detail else "unbekannter Fehler"
    return False, message


def _check_setup(cfg: Config) -> int:
    """Prüft Abhängigkeiten und Modelle, bevor irgendetwas startet."""
    from pathlib import Path
    import shutil

    ok = True

    def report(label: str, good: bool, hint: str = "") -> None:
        nonlocal ok
        mark = "  ok " if good else "FEHLT"
        print(f"[{mark}] {label}" + (f"  -> {hint}" if not good and hint else ""))
        ok = ok and good

    uses_cli = cfg.brain.backend != "api"

    if uses_cli:
        from .brain.cli import cli_path

        binary = cli_path(cfg.brain.cli.binary)
        report("Claude-Code-CLI", binary is not None,
               "npm install -g @anthropic-ai/claude-code")
        if binary is not None:
            logged_in, detail = _claude_login_state(binary)
            report("Claude-Anmeldung (Abo)", logged_in,
                   detail or "einmal 'claude' im Terminal starten und anmelden")
        print("       Backend: Claude-Abo über die CLI - keine API-Kosten.")
    else:
        has_key = bool(os.environ.get("ANTHROPIC_API_KEY")
                       or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
        report("Anthropic-API-Zugang", has_key,
               "ANTHROPIC_API_KEY in .env setzen oder 'ant auth login' ausführen")
        print("       Backend: API - verbraucht API-Guthaben (kostet Geld).")

    modules = [
        ("aiohttp", "pip install aiohttp"),
        ("numpy", "pip install numpy"),
        ("sounddevice", "pip install sounddevice && sudo pacman -S portaudio"),
        ("faster_whisper", "pip install faster-whisper"),
        ("psutil", "pip install psutil"),
    ]
    if not uses_cli:
        # Nur das API-Backend braucht das Paket.
        modules.insert(0, ("anthropic", "pip install anthropic"))

    for module, hint in modules:
        try:
            __import__(module)
            report(f"Python-Modul {module}", True)
        except ImportError:
            report(f"Python-Modul {module}", False, hint)

    from .audio.tts import find_piper

    piper = find_piper(cfg.tts.binary)
    report("Piper-Binary", piper is not None,
           "scripts/install.sh ausführen oder 'paru -S piper-tts-bin'")
    if piper is not None:
        print(f"       gefunden: {piper}")
    report(f"Stimme Deutsch ({Path(cfg.tts.voice_de).name})",
           Path(cfg.tts.voice_de).is_file(), "scripts/download-models.sh ausführen")
    report(f"Stimme Englisch ({Path(cfg.tts.voice_en).name})",
           Path(cfg.tts.voice_en).is_file(), "scripts/download-models.sh ausführen")

    try:
        import sounddevice as sd

        devices = sd.query_devices()
        inputs = [d for d in devices if d["max_input_channels"] > 0]
        report(f"Mikrofon ({len(inputs)} Eingang/Eingänge)", bool(inputs),
               "Mikrofon anschließen und Rechte prüfen")
    except Exception as exc:  # noqa: BLE001 - reine Diagnose
        report("Mikrofon", False, str(exc))

    print("\nAlles bereit." if ok else "\nEs fehlt noch etwas - siehe oben.")
    return 0 if ok else 1


async def _main_async(args: argparse.Namespace, cfg: Config) -> int:
    bus = EventBus()
    pipeline = Pipeline(cfg, bus)

    app = build_app(cfg, bus, pipeline)
    runner = await run_server(cfg, app)

    url = f"http://{cfg.server.host}:{cfg.server.port}"
    if args.open or cfg.server.open_browser:
        webbrowser.open(url)
    print(f"\n  J.A.R.V.I.S. — HUD unter {url}\n")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with_handler = getattr(loop, "add_signal_handler", None)
        if with_handler is not None:
            loop.add_signal_handler(sig, stop.set)

    try:
        if args.no_voice:
            cfg.tts.enabled = False
            bus.publish("state", state="idle", detail="Nur Texteingabe")
            bus.publish("notice", text="Sprachmodus aus - Eingabe über das Feld unten.")
        else:
            await pipeline.start()
        await stop.wait()
    finally:
        await pipeline.stop()
        await runner.cleanup()
    return 0


def main() -> int:
    args = _parse_args()
    cfg = Config.load()

    if args.port:
        cfg.server.port = args.port
    if args.model:
        cfg.brain.model = args.model
    if args.no_wake_word:
        cfg.wake.enabled = False

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s  %(levelname)-7s %(name)s  %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    if args.check:
        return _check_setup(cfg)

    try:
        return asyncio.run(_main_async(args, cfg))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
