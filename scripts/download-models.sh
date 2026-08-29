#!/usr/bin/env bash
# Lädt die Piper-Stimmen (Deutsch + Englisch) herunter.
# Das Whisper-Modell holt faster-whisper beim ersten Start selbst.
set -euo pipefail

DATA_DIR="${JARVIS_DATA_DIR:-${HOME}/.local/share/jarvis}"
VOICE_DIR="${DATA_DIR}/models/piper"
BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main"

mkdir -p "${VOICE_DIR}"

fetch() {
  local url="$1" target="$2"
  if [[ -s "${target}" ]]; then
    echo "      vorhanden: $(basename "${target}")"
    return
  fi
  echo "      lade:      $(basename "${target}")"
  curl -fL --retry 3 --retry-delay 2 -o "${target}.part" "${url}"
  mv "${target}.part" "${target}"
}

# Deutsch: Thorsten (high) - kräftige, neutrale Männerstimme
fetch "${BASE}/de/de_DE/thorsten/high/de_DE-thorsten-high.onnx" \
      "${VOICE_DIR}/de_DE-thorsten-high.onnx"
fetch "${BASE}/de/de_DE/thorsten/high/de_DE-thorsten-high.onnx.json" \
      "${VOICE_DIR}/de_DE-thorsten-high.onnx.json"

# Englisch: Alan (medium) - britisch, kommt dem Original am nächsten
fetch "${BASE}/en/en_GB/alan/medium/en_GB-alan-medium.onnx" \
      "${VOICE_DIR}/en_GB-alan-medium.onnx"
fetch "${BASE}/en/en_GB/alan/medium/en_GB-alan-medium.onnx.json" \
      "${VOICE_DIR}/en_GB-alan-medium.onnx.json"

echo "      Stimmen liegen in ${VOICE_DIR}"
