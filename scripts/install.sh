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
  blue "[1/4] Systempakete (sudo pacman)"
  # portaudio: Mikrofonzugriff über sounddevice
  # ffmpeg:    Audio-Dekodierung für faster-whisper
  # espeak-ng: Phonemisierung für Piper
  sudo pacman -S --needed --noconfirm \
    python python-pip base-devel portaudio ffmpeg espeak-ng
else
  warn "[1/4] Kein pacman gefunden - Systempakete bitte manuell installieren:"
  warn "      python, portaudio, ffmpeg, espeak-ng"
fi

# --- Virtuelle Umgebung ---------------------------------------------------

blue "[2/4] Python-Umgebung unter ${VENV}"
if [[ ! -d "${VENV}" ]]; then
  python -m venv "${VENV}"
fi
# shellcheck source=/dev/null
source "${VENV}/bin/activate"
python -m pip install --upgrade pip wheel >/dev/null

blue "[3/4] Python-Abhängigkeiten"
pip install -r "${ROOT}/requirements.txt"

# NVIDIA erkannt? Dann den CUDA-Pfad für faster-whisper ergänzen.
if command -v nvidia-smi >/dev/null 2>&1; then
  green "      NVIDIA-GPU erkannt - Whisper läuft auf CUDA."
  warn  "      Falls cuDNN fehlt: sudo pacman -S cudnn"
fi

# --- Sprachmodelle --------------------------------------------------------

blue "[4/4] Sprachmodelle"
bash "${ROOT}/scripts/download-models.sh"

# --- Konfiguration --------------------------------------------------------

if [[ ! -f "${ROOT}/.env" ]]; then
  cp "${ROOT}/.env.example" "${ROOT}/.env"
  warn "\n.env wurde angelegt - trag dort deinen ANTHROPIC_API_KEY ein."
fi

green "\nFertig."
echo
echo "  Prüfen:  ${VENV}/bin/python -m jarvis --check"
echo "  Starten: ${VENV}/bin/python -m jarvis --open"
echo
