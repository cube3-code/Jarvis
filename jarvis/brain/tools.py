"""Lokale Werkzeuge, die Claude aufrufen kann.

Bewusst eng gefasst: Systeminfos lesen, Lautstärke setzen, Inhalte aufs HUD
schieben, Notizen führen. Kein freies Ausführen von Shell-Kommandos - das wäre
eine Fernsteuerung des Rechners über den Mikrofonkanal.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "system_status",
        "description": (
            "Aktueller Zustand dieses Rechners: CPU-Last, Arbeitsspeicher, "
            "Festplattenbelegung, Temperaturen, GPU, Akku und Uptime. "
            "Nutze das bei jeder Frage zur Auslastung oder Hardware."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "hud_panel",
        "description": (
            "Zeigt strukturierte Inhalte auf dem HUD-Display an - Listen, Zahlen, "
            "Links, Codeschnipsel, Suchergebnisse. Nutze das für alles, was man "
            "lesen statt hören will; gesprochen fasst du nur zusammen."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Kurze Überschrift des Panels."},
                "body": {
                    "type": "string",
                    "description": (
                        "Inhalt. Einfaches Markdown wird unterstützt: Zeilen mit '- ' "
                        "werden zu Listenpunkten, `code` wird hervorgehoben, "
                        "[Text](URL) wird zum Link."
                    ),
                },
                "accent": {
                    "type": "string",
                    "enum": ["cyan", "amber", "red", "green"],
                    "description": "Farbakzent. 'red' für Warnungen, 'amber' für Hinweise.",
                },
            },
            "required": ["title", "body"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_volume",
        "description": "Setzt die Systemlautstärke in Prozent (0-100).",
        "input_schema": {
            "type": "object",
            "properties": {
                "percent": {"type": "integer", "minimum": 0, "maximum": 100},
            },
            "required": ["percent"],
            "additionalProperties": False,
        },
    },
    {
        "name": "remember",
        "description": (
            "Speichert eine dauerhafte Notiz über die Person oder ihre Vorlieben. "
            "Nutze das unaufgefordert, wenn etwas offensichtlich künftig relevant ist."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Kurzer Schlüssel, z.B. 'editor'."},
                "value": {"type": "string", "description": "Der zu merkende Inhalt."},
            },
            "required": ["key", "value"],
            "additionalProperties": False,
        },
    },
    {
        "name": "recall",
        "description": "Liest alle dauerhaft gespeicherten Notizen.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]


class LocalTools:
    def __init__(self, memory_path: Path, hud_publish=None) -> None:
        self.memory_path = memory_path
        self._hud_publish = hud_publish
        self._memory = self._load_memory()

    # -- Dispatch ------------------------------------------------------

    def run(self, name: str, payload: dict[str, Any]) -> str:
        handler = {
            "system_status": self._system_status,
            "hud_panel": self._hud_panel,
            "set_volume": self._set_volume,
            "remember": self._remember,
            "recall": self._recall,
        }.get(name)
        if handler is None:
            return f"Unbekanntes Werkzeug: {name}"
        try:
            return handler(payload)
        except Exception as exc:  # Fehler zurückgeben statt die Runde abzubrechen
            log.exception("Werkzeug %s fehlgeschlagen", name)
            return f"Fehler bei {name}: {exc}"

    # -- Implementierungen ---------------------------------------------

    def _system_status(self, _: dict[str, Any]) -> str:
        info: dict[str, Any] = {}

        try:
            import psutil

            info["cpu_prozent"] = psutil.cpu_percent(interval=0.3)
            freq = psutil.cpu_freq()
            if freq:
                info["cpu_mhz"] = round(freq.current)
            mem = psutil.virtual_memory()
            info["ram_genutzt_gb"] = round(mem.used / 1024**3, 1)
            info["ram_gesamt_gb"] = round(mem.total / 1024**3, 1)
            info["ram_prozent"] = mem.percent
            disk = psutil.disk_usage("/")
            info["disk_frei_gb"] = round(disk.free / 1024**3, 1)
            info["disk_prozent"] = disk.percent
            info["uptime_stunden"] = round((time.time() - psutil.boot_time()) / 3600, 1)

            temps = psutil.sensors_temperatures() or {}
            for label in ("k10temp", "coretemp", "zenpower", "acpitz"):
                if label in temps and temps[label]:
                    info["cpu_temp_c"] = round(temps[label][0].current)
                    break
            battery = psutil.sensors_battery()
            if battery is not None:
                info["akku_prozent"] = round(battery.percent)
                info["am_netz"] = battery.power_plugged
        except ImportError:
            info["hinweis"] = "psutil nicht installiert"
        except Exception:
            log.debug("Teilweise Systeminfos nicht lesbar", exc_info=True)

        gpu = self._gpu_status()
        if gpu:
            info["gpu"] = gpu

        info["kernel"] = os.uname().release
        return json.dumps(info, ensure_ascii=False)

    def _gpu_status(self) -> dict[str, Any] | None:
        if shutil.which("nvidia-smi"):
            try:
                out = subprocess.run(
                    ["nvidia-smi",
                     "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=5, check=True,
                ).stdout.strip().splitlines()
                if out:
                    name, util, used, total, temp = [f.strip() for f in out[0].split(",")]
                    return {"name": name, "last_prozent": int(util),
                            "vram_genutzt_mb": int(used), "vram_gesamt_mb": int(total),
                            "temp_c": int(temp)}
            except (subprocess.SubprocessError, ValueError, OSError):
                log.debug("nvidia-smi nicht auswertbar", exc_info=True)

        # AMD: Temperatur über hwmon (amdgpu)
        for hwmon in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
            try:
                if (hwmon / "name").read_text().strip() != "amdgpu":
                    continue
                temp_file = hwmon / "temp1_input"
                if temp_file.is_file():
                    return {"name": "amdgpu", "temp_c": round(int(temp_file.read_text()) / 1000)}
            except (OSError, ValueError):
                continue
        return None

    def _hud_panel(self, payload: dict[str, Any]) -> str:
        if self._hud_publish is not None:
            self._hud_publish(
                title=str(payload.get("title", ""))[:120],
                body=str(payload.get("body", ""))[:6000],
                accent=payload.get("accent", "cyan"),
            )
            return "Panel wird angezeigt."
        return "Kein Display verbunden."

    def _set_volume(self, payload: dict[str, Any]) -> str:
        percent = max(0, min(100, int(payload.get("percent", 50))))
        for cmd in (
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{percent}%"],
            ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"],
            ["amixer", "-q", "sset", "Master", f"{percent}%"],
        ):
            if shutil.which(cmd[0]) is None:
                continue
            try:
                subprocess.run(cmd, check=True, capture_output=True, timeout=5)
                return f"Lautstärke auf {percent} Prozent gesetzt."
            except (subprocess.SubprocessError, OSError):
                continue
        return "Lautstärke konnte nicht gesetzt werden - kein passendes Audio-Werkzeug gefunden."

    def _remember(self, payload: dict[str, Any]) -> str:
        key = str(payload.get("key", "")).strip()[:80]
        value = str(payload.get("value", "")).strip()[:1000]
        if not key:
            return "Kein Schlüssel angegeben."
        self._memory[key] = value
        self._save_memory()
        return f"Gemerkt: {key}."

    def _recall(self, _: dict[str, Any]) -> str:
        if not self._memory:
            return "Noch keine Notizen gespeichert."
        return json.dumps(self._memory, ensure_ascii=False)

    # -- Persistenz ----------------------------------------------------

    def memory_summary(self) -> str:
        if not self._memory:
            return ""
        lines = [f"- {k}: {v}" for k, v in self._memory.items()]
        return "Bekanntes über die Person:\n" + "\n".join(lines)

    def _load_memory(self) -> dict[str, str]:
        if self.memory_path.is_file():
            try:
                data = json.loads(self.memory_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items()}
            except (json.JSONDecodeError, OSError):
                log.warning("Notizdatei %s unlesbar - starte leer", self.memory_path)
        return {}

    def _save_memory(self) -> None:
        try:
            self.memory_path.parent.mkdir(parents=True, exist_ok=True)
            self.memory_path.write_text(
                json.dumps(self._memory, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            log.exception("Notizen konnten nicht gespeichert werden")
