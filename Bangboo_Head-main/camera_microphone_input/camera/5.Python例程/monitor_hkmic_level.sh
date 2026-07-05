#!/usr/bin/env bash
set -euo pipefail

DEVICE="${AUDIO_DEVICE:-plughw:CARD=HKMIC,DEV=0}"
RATE="${RATE:-48000}"
CHANNELS="${CHANNELS:-2}"
FORMAT="${FORMAT:-S16_LE}"

if ! command -v arecord >/dev/null 2>&1; then
  echo "arecord not found. Install alsa-utils first." >&2
  exit 1
fi

echo "Monitoring ${DEVICE}: ${FORMAT}, ${RATE} Hz, ${CHANNELS} channels. Press Ctrl+C to stop."
arecord -D "${DEVICE}" -f "${FORMAT}" -c "${CHANNELS}" -r "${RATE}" -t raw -V stereo /dev/null
