#!/usr/bin/env bash
# Einrichtung von J.A.R.V.I.S. auf CachyOS / Arch Linux.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${ROOT}/.venv"

blue()  { printf '\033[36m%s\033[0m\n' "$*"; }
green() { printf '\033[32m%s\033[0m\n' "$*"; }
warn()  { printf '\033[33m%s\033[0m\n' "$*"; }

blue "== J.A.R.V.I.S. Einrichtung =="

# --- Systempakete ---------------------------------------------------------

if command -v pacman >/dev/null 2>&1; then
  blue "[1/5] Systempakete (sudo pacman)"
  # portaudio: Mikrofonzugriff über sounddevice
  # ffmpeg:    Audio-Dekodierung für faster-whisper
  # espeak-ng: Phonemisierung für Piper
  # nodejs/npm: für die Claude-Code-CLI, über die Jarvis dein Abo nutzt
  if ! sudo pacman -S --needed --noconfirm \
      python python-pip base-devel portaudio ffmpeg espeak-ng nodejs npm; then
    echo
    warn "Die Paketinstallation ist fehlgeschlagen."
    warn ""
    warn "Wenn oben viele 404-Fehler von den Mirrors stehen, ist die lokale"
    warn "Paketdatenbank veraltet: die dort eingetragenen Versionen liegen nicht"
    warn "mehr auf den Servern. Arch und CachyOS brauchen dann eine vollständige"
    warn "Systemaktualisierung - Teilaktualisierungen werden nicht unterstützt:"
    warn ""
    warn "    sudo pacman -Syu"
    warn ""
    warn "Danach dieses Skript erneut starten:  ./scripts/install.sh"
    exit 1
  fi
else
  warn "[1/5] Kein pacman gefunden - Systempakete bitte manuell installieren:"
  warn "      python, portaudio, ffmpeg, espeak-ng, nodejs, npm"
fi

# --- Virtuelle Umgebung ---------------------------------------------------

blue "[2/5] Python-Umgebung unter ${VENV}"
if [[ ! -d "${VENV}" ]]; then
  python -m venv "${VENV}"
fi
# shellcheck source=/dev/null
source "${VENV}/bin/activate"
python -m pip install --upgrade pip wheel >/dev/null

blue "[3/5] Python-Abhängigkeiten"
pip install -r "${ROOT}/requirements.txt"

# NVIDIA erkannt? Dann den CUDA-Pfad für faster-whisper ergänzen.
if command -v nvidia-smi >/dev/null 2>&1; then
  green "      NVIDIA-GPU erkannt - Whisper läuft auf CUDA."
  warn  "      Falls cuDNN fehlt: sudo pacman -S cudnn"
fi

# --- Claude-Code-CLI ------------------------------------------------------
# Über sie läuft Jarvis' Denken auf dem vorhandenen Abo, ohne API-Kosten.

blue "[5/5] Claude-Code-CLI"
if command -v claude >/dev/null 2>&1; then
  green "      schon vorhanden ($(claude --version 2>/dev/null | head -1))"
elif command -v npm >/dev/null 2>&1; then
  # Globale npm-Installationen landen unter dem npm-Prefix (auf Arch /usr) und
  # brauchen dort Schreibrechte. Ohne sudo scheitert das mit EACCES.
  NPM_PREFIX="$(npm config get prefix 2>/dev/null || echo /usr)"
  if [[ -w "${NPM_PREFIX}/lib" ]]; then
    NPM_INSTALL=(npm install -g @anthropic-ai/claude-code)
  else
    warn "      ${NPM_PREFIX} gehört root - Installation mit sudo"
    NPM_INSTALL=(sudo npm install -g @anthropic-ai/claude-code)
  fi
  if ! "${NPM_INSTALL[@]}"; then
    warn "      Installation fehlgeschlagen."
    warn "      Von Hand:  sudo npm install -g @anthropic-ai/claude-code"
  fi
else
  warn "      npm fehlt - CLI bitte manuell installieren:"
  warn "      npm install -g @anthropic-ai/claude-code"
fi

# --- Sprachmodelle --------------------------------------------------------

blue "[4/5] Sprachmodelle"
bash "${ROOT}/scripts/download-models.sh"

# --- Konfiguration --------------------------------------------------------

# Eine .env ist im Abo-Betrieb nicht nötig - nur für eigene Einstellungen.

green "\nFertig."
echo
if ! claude -p ok --output-format json >/dev/null 2>&1; then
  warn "  Noch nicht angemeldet. Einmal 'claude' starten, anmelden, dann /exit."
  echo
fi
echo "  Prüfen:  ${VENV}/bin/python -m jarvis --check"
echo "  Starten: ${VENV}/bin/python -m jarvis --open"
echo
