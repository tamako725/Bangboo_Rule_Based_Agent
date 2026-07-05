#!/usr/bin/env bash
set -euo pipefail

DEVICE="${1:-/dev/video0}"
WIDTH="${WIDTH:-1920}"
HEIGHT="${HEIGHT:-1080}"
FPS="${FPS:-30}"
ROTATE="${ROTATE:-180}"

if ! command -v gst-launch-1.0 >/dev/null 2>&1; then
  echo "gst-launch-1.0 not found. Install GStreamer first." >&2
  exit 1
fi

case "${ROTATE}" in
  0|none) FLIP="identity" ;;
  180) FLIP="180" ;;
  90|90r|right) FLIP="90r" ;;
  270|90l|left) FLIP="90l" ;;
  *) echo "Unsupported ROTATE=${ROTATE}; use 0, 90, 180, or 270." >&2; exit 1 ;;
esac

echo "Previewing ${DEVICE}: MJPEG ${WIDTH}x${HEIGHT}@${FPS}fps, rotate=${ROTATE}. Close the video window or press Ctrl+C to stop."

gst-launch-1.0 -e \
  v4l2src device="${DEVICE}" do-timestamp=true \
  ! "image/jpeg,width=${WIDTH},height=${HEIGHT},framerate=${FPS}/1" \
  ! jpegdec \
  ! videoflip video-direction="${FLIP}" \
  ! videoconvert \
  ! autovideosink sync=false
