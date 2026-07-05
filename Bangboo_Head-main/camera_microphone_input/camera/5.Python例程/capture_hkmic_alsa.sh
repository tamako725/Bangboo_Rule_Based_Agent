#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

DEVICE="${AUDIO_DEVICE:-plughw:CARD=HKMIC,DEV=0}"
DURATION_SEC="${1:-0}"
OUTPUT="${2:-${REPO_ROOT}/recordings/hkmic_$(date +%Y%m%d_%H%M%S).wav}"
RATE="${RATE:-48000}"
CHANNELS="${CHANNELS:-2}"
FORMAT="${FORMAT:-S16_LE}"

if ! command -v arecord >/dev/null 2>&1; then
  echo "arecord not found. Install alsa-utils first." >&2
  exit 1
fi

if [[ ! "${DURATION_SEC}" =~ ^[0-9]+$ ]]; then
  echo "Duration must be an integer number of seconds. Use 0 for continuous capture." >&2
  exit 1
fi

mkdir -p "$(dirname "${OUTPUT}")"

if [[ "${DURATION_SEC}" == "0" ]]; then
  echo "Capturing ${DEVICE} continuously to ${OUTPUT}; press Ctrl+C to stop."
  DURATION_ARGS=()
else
  echo "Capturing ${DEVICE} to ${OUTPUT} for ${DURATION_SEC}s."
  DURATION_ARGS=(-d "${DURATION_SEC}")
fi

echo "Format: ${FORMAT}, ${RATE} Hz, ${CHANNELS} channels"

arecord -D "${DEVICE}" -f "${FORMAT}" -c "${CHANNELS}" -r "${RATE}" -t wav -V stereo "${DURATION_ARGS[@]}" "${OUTPUT}"
