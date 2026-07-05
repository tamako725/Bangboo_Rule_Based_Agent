#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

DEVICE="${1:-/dev/video0}"
DURATION_SEC="${2:-10}"
OUTPUT="${3:-${REPO_ROOT}/recordings/camera_$(date +%Y%m%d_%H%M%S).avi}"

WIDTH="${WIDTH:-1920}"
HEIGHT="${HEIGHT:-1080}"
FPS="${FPS:-30}"
ROTATE="${ROTATE:-180}"
JPEG_QUALITY="${JPEG_QUALITY:-95}"

if ! command -v gst-launch-1.0 >/dev/null 2>&1; then
  echo "gst-launch-1.0 not found. Install GStreamer first." >&2
  exit 1
fi

if [[ ! "${DURATION_SEC}" =~ ^[0-9]+$ ]]; then
  echo "Duration must be an integer number of seconds." >&2
  exit 1
fi

if [[ -e "${OUTPUT}" ]]; then
  echo "Output file already exists: ${OUTPUT}" >&2
  exit 1
fi

case "${ROTATE}" in
  0|none) FLIP="identity" ;;
  180) FLIP="180" ;;
  90|90r|right) FLIP="90r" ;;
  270|90l|left) FLIP="90l" ;;
  *) echo "Unsupported ROTATE=${ROTATE}; use 0, 90, 180, or 270." >&2; exit 1 ;;
esac

mkdir -p "$(dirname "${OUTPUT}")"

if [[ "${DURATION_SEC}" == "0" ]]; then
  NUM_BUFFERS="-1"
  echo "Recording ${DEVICE} continuously to ${OUTPUT}; press Ctrl+C to stop."
else
  NUM_BUFFERS="$((DURATION_SEC * FPS))"
  echo "Recording ${DEVICE} to ${OUTPUT} for about ${DURATION_SEC}s."
fi

echo "Format: corrected MJPEG AVI ${WIDTH}x${HEIGHT}@${FPS}fps, rotate=${ROTATE}, jpeg-quality=${JPEG_QUALITY}"

gst-launch-1.0 -e \
  v4l2src device="${DEVICE}" num-buffers="${NUM_BUFFERS}" do-timestamp=true \
  ! "image/jpeg,width=${WIDTH},height=${HEIGHT},framerate=${FPS}/1" \
  ! jpegdec \
  ! videoflip video-direction="${FLIP}" \
  ! videoconvert \
  ! jpegenc quality="${JPEG_QUALITY}" \
  ! jpegparse \
  ! avimux \
  ! filesink location="${OUTPUT}"
