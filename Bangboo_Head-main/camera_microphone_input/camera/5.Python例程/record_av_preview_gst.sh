#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

VIDEO_DEVICE="${VIDEO_DEVICE:-/dev/video0}"
AUDIO_DEVICE="${AUDIO_DEVICE:-plughw:CARD=HKMIC,DEV=0}"
OUTPUT="${1:-${REPO_ROOT}/recordings/av_$(date +%Y%m%d_%H%M%S).mp4}"

WIDTH="${WIDTH:-1920}"
HEIGHT="${HEIGHT:-1080}"
FPS="${FPS:-30}"
ROTATE="${ROTATE:-180}"
JPEG_QUALITY="${JPEG_QUALITY:-95}"
AUDIO_RATE="${AUDIO_RATE:-48000}"
AUDIO_CHANNELS="${AUDIO_CHANNELS:-2}"
LOG_FILE="${LOG_FILE:-/tmp/wheeltec_av_record.log}"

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

EXT="${OUTPUT##*.}"
EXT="${EXT,,}"
case "${EXT}" in
  mp4|m4v) CONTAINER="mp4" ;;
  mkv|matroska) CONTAINER="mkv" ;;
  *) echo "Unsupported output extension .${EXT}; use .mp4 or .mkv." >&2; exit 1 ;;
esac

mkdir -p "$(dirname "${OUTPUT}")"
if [[ -e "${OUTPUT}" ]]; then
  echo "Output file already exists: ${OUTPUT}" >&2
  exit 1
fi

if [[ "${CONTAINER}" == "mp4" ]]; then
  RAW_OUTPUT="${OUTPUT%.*}.source.mkv"
  if [[ -e "${RAW_OUTPUT}" ]]; then
    echo "Temporary raw file already exists: ${RAW_OUTPUT}" >&2
    exit 1
  fi
else
  RAW_OUTPUT="${OUTPUT}"
fi

GST_PID=""
cleanup() {
  if [[ -n "${GST_PID}" ]] && kill -0 "${GST_PID}" 2>/dev/null; then
    kill -INT "${GST_PID}" 2>/dev/null || true
    wait "${GST_PID}" || true
  fi
}
trap cleanup INT TERM

cat >"${LOG_FILE}" <<LOG
WHEELTEC AV recording
Mode: record highest-quality MKV first, then convert to MP4 if requested
Container requested: ${CONTAINER}
Video: ${VIDEO_DEVICE}, MJPEG input ${WIDTH}x${HEIGHT}@${FPS}fps, rotate=${ROTATE}, jpeg-quality=${JPEG_QUALITY}
Audio: ${AUDIO_DEVICE}, PCM S16LE ${AUDIO_RATE}Hz ${AUDIO_CHANNELS}ch
Raw MKV: ${RAW_OUTPUT}
Final output: ${OUTPUT}
LOG

echo "Recording highest-quality MKV with live preview. Raw file: ${RAW_OUTPUT}"
echo "Final output: ${OUTPUT}"
echo "Log: ${LOG_FILE}"

gst-launch-1.0 -e \
  matroskamux name=mux writing-app="WHEELTEC AV Recorder" ! filesink location="${RAW_OUTPUT}" \
  v4l2src device="${VIDEO_DEVICE}" do-timestamp=true \
    ! "image/jpeg,width=${WIDTH},height=${HEIGHT},framerate=${FPS}/1" \
    ! jpegdec \
    ! videoflip video-direction="${FLIP}" \
    ! videoconvert \
    ! tee name=video_t \
  video_t. ! queue leaky=downstream max-size-buffers=2 \
    ! videoconvert \
    ! autovideosink sync=false \
  video_t. ! queue \
    ! jpegenc quality="${JPEG_QUALITY}" \
    ! jpegparse \
    ! mux. \
  alsasrc device="${AUDIO_DEVICE}" do-timestamp=true \
    ! "audio/x-raw,format=S16LE,layout=interleaved,rate=${AUDIO_RATE},channels=${AUDIO_CHANNELS}" \
    ! audioconvert \
    ! audioresample \
    ! queue \
    ! mux. >>"${LOG_FILE}" 2>&1 &
GST_PID="$!"

if command -v zenity >/dev/null 2>&1 && [[ -n "${DISPLAY:-}" ]]; then
  zenity --info \
    --title="WHEELTEC AV Recording" \
    --width=460 \
    --ok-label="Stop and save" \
    --text="Recording highest-quality MKV now.\n\nRaw:\n${RAW_OUTPUT}\n\nFinal:\n${OUTPUT}\n\nClick 'Stop and save' when you want to finish." || true
else
  echo "Press Enter to stop and save."
  read -r _ || true
fi

cleanup
trap - INT TERM

if [[ ! -s "${RAW_OUTPUT}" ]]; then
  echo "Recording failed or raw output is empty. See log: ${LOG_FILE}" >&2
  if command -v zenity >/dev/null 2>&1 && [[ -n "${DISPLAY:-}" ]]; then
    zenity --error --title="Recording failed" --width=460 --text="Raw output is empty. Log:\n${LOG_FILE}" || true
  fi
  exit 1
fi

if [[ "${CONTAINER}" == "mkv" ]]; then
  echo "Saved MKV: ${OUTPUT}"
  if command -v zenity >/dev/null 2>&1 && [[ -n "${DISPLAY:-}" ]]; then
    zenity --info --title="Recording saved" --width=460 --text="Saved highest-quality MKV:\n${OUTPUT}" || true
  fi
  exit 0
fi

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "ffmpeg/ffprobe not found; keeping raw MKV and not deleting it: ${RAW_OUTPUT}" >&2
  echo "Install with: sudo apt install ffmpeg" >&2
  if command -v zenity >/dev/null 2>&1 && [[ -n "${DISPLAY:-}" ]]; then
    zenity --error --title="MP4 conversion unavailable" --width=520 --text="ffmpeg/ffprobe is not installed.\n\nRaw MKV kept:\n${RAW_OUTPUT}\n\nInstall with:\nsudo apt install ffmpeg" || true
  fi
  exit 1
fi

TMP_MP4="${OUTPUT}.tmp.mp4"
rm -f "${TMP_MP4}"

echo "Converting raw MKV to lossless MP4. This can take longer than recording..."
echo "Conversion started: $(date)" >>"${LOG_FILE}"

ffmpeg -hide_banner -y \
  -i "${RAW_OUTPUT}" \
  -map 0:v:0 -map 0:a:0 \
  -fps_mode passthrough \
  -c:v libx264 -preset ultrafast -qp 0 -pix_fmt yuv444p \
  -c:a alac \
  -movflags +faststart \
  "${TMP_MP4}" >>"${LOG_FILE}" 2>&1

if [[ ! -s "${TMP_MP4}" ]]; then
  echo "MP4 conversion failed; raw MKV kept: ${RAW_OUTPUT}. See log: ${LOG_FILE}" >&2
  exit 1
fi

raw_video="$(ffprobe -v error -select_streams v:0 -show_entries stream=width,height,r_frame_rate -of csv=p=0 "${RAW_OUTPUT}")"
mp4_video="$(ffprobe -v error -select_streams v:0 -show_entries stream=width,height,r_frame_rate -of csv=p=0 "${TMP_MP4}")"
raw_audio="$(ffprobe -v error -select_streams a:0 -show_entries stream=sample_rate,channels -of csv=p=0 "${RAW_OUTPUT}")"
mp4_audio="$(ffprobe -v error -select_streams a:0 -show_entries stream=sample_rate,channels -of csv=p=0 "${TMP_MP4}")"
raw_frames="$(ffprobe -v error -count_frames -select_streams v:0 -show_entries stream=nb_read_frames -of csv=p=0 "${RAW_OUTPUT}" || true)"
mp4_frames="$(ffprobe -v error -count_frames -select_streams v:0 -show_entries stream=nb_read_frames -of csv=p=0 "${TMP_MP4}" || true)"

{
  echo "Validation raw video width,height,r_frame_rate: ${raw_video}"
  echo "Validation mp4 video width,height,r_frame_rate: ${mp4_video}"
  echo "Validation raw audio: ${raw_audio}"
  echo "Validation mp4 audio: ${mp4_audio}"
  echo "Validation raw frames: ${raw_frames}"
  echo "Validation mp4 frames: ${mp4_frames}"
} >>"${LOG_FILE}"

if [[ "${raw_video}" != "${mp4_video}" ]]; then
  echo "MP4 validation failed: video width/height/nominal framerate changed. Raw MKV kept: ${RAW_OUTPUT}" >&2
  echo "Raw: ${raw_video}" >&2
  echo "MP4: ${mp4_video}" >&2
  exit 1
fi

if [[ "${raw_audio}" != "${mp4_audio}" ]]; then
  echo "MP4 validation failed: audio sample rate/channels changed. Raw MKV kept: ${RAW_OUTPUT}" >&2
  echo "Raw: ${raw_audio}" >&2
  echo "MP4: ${mp4_audio}" >&2
  exit 1
fi

if [[ -n "${raw_frames}" && -n "${mp4_frames}" && "${raw_frames}" != "${mp4_frames}" ]]; then
  echo "MP4 validation failed: video frame count changed. Raw MKV kept: ${RAW_OUTPUT}" >&2
  echo "Raw frames: ${raw_frames}" >&2
  echo "MP4 frames: ${mp4_frames}" >&2
  exit 1
fi

mv "${TMP_MP4}" "${OUTPUT}"
rm -f "${RAW_OUTPUT}"

echo "Saved MP4: ${OUTPUT}"
echo "Deleted raw MKV after validation: ${RAW_OUTPUT}"
if command -v zenity >/dev/null 2>&1 && [[ -n "${DISPLAY:-}" ]]; then
  zenity --info --title="MP4 saved" --width=520 --text="Saved lossless MP4 and deleted raw MKV after validation:\n${OUTPUT}" || true
fi
