#!/usr/bin/env bash
set -euo pipefail

src_dir="${1:-../audio_sample}"
out_dir="${2:-data}"

mkdir -p "$out_dir"

ffmpeg_bin="${FFMPEG_BIN:-}"
if [[ -z "$ffmpeg_bin" ]]; then
  if command -v ffmpeg >/dev/null 2>&1; then
    ffmpeg_bin="$(command -v ffmpeg)"
  elif [[ -x "/home/mytheo/miniconda3/envs/env_isaaclab/lib/python3.11/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v7.0.2" ]]; then
    ffmpeg_bin="/home/mytheo/miniconda3/envs/env_isaaclab/lib/python3.11/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v7.0.2"
  elif [[ -x "/home/mytheo/isaacsim/kit/python/lib/python3.11/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v7.0.2" ]]; then
    ffmpeg_bin="/home/mytheo/isaacsim/kit/python/lib/python3.11/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v7.0.2"
  else
    echo "ffmpeg not found. Install ffmpeg or set FFMPEG_BIN=/path/to/ffmpeg." >&2
    exit 1
  fi
fi

convert_sample() {
  local src_name="$1"
  local dst_name="$2"
  local src="$src_dir/$src_name.m4a"
  local dst="$out_dir/$dst_name.mp3"

  if [[ ! -f "$src" ]]; then
    echo "missing source: $src" >&2
    return 1
  fi

  echo "$src_name.m4a -> $dst_name.mp3"
  "$ffmpeg_bin" -hide_banner -loglevel error -y \
    -i "$src" \
    -vn -ac 2 -ar 44100 -codec:a libmp3lame -b:a 64k \
    "$dst"
}

convert_sample "轻微不悦" "slightly_displeased"
convert_sample "温柔" "gentle"
convert_sample "困" "sleepy"
convert_sample "兴奋" "excited"
convert_sample "友好" "friendly"
convert_sample "惬意" "content"
convert_sample "积极回应" "positive_response"
convert_sample "探索" "exploring"
convert_sample "非常惬意" "very_content"
convert_sample "难过" "sad"
convert_sample "欢呼雀跃" "jubilant"
convert_sample "疑惑" "confused"
convert_sample "搭讪" "chat_up"
convert_sample "得意v2" "proud_v2"
convert_sample "寻求安慰" "seeking_comfort"
convert_sample "撒娇" "acting_cute"
convert_sample "开心" "happy"
convert_sample "鼓励" "encouraging"
convert_sample "沮丧" "discouraged"
convert_sample "反对" "disagree"
convert_sample "ONANA" "onana"
convert_sample "惊吓" "startled"
convert_sample "惊喜" "pleasantly_surprised"
convert_sample "得逞" "triumphant"
convert_sample "强烈好奇" "intensely_curious"
convert_sample "得意" "proud"
convert_sample "雀跃" "elated"
