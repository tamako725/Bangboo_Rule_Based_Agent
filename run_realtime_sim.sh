#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

BASE_PY="${BOMBU_BASE_PYTHON:-/home/mytheo/miniconda3/bin/python}"
CONDA_SH="${BOMBU_CONDA_SH:-/home/mytheo/miniconda3/etc/profile.d/conda.sh}"
ISAAC_ENV="${BOMBU_ISAAC_CONDA_ENV:-env_isaaclab}"
TRITON_SHIM_DIR="${BOMBU_TRITON_SHIM_DIR:-/tmp/bombu_disable_triton}"
LOG_DIR="$REPO_ROOT/logs"
STAMP="$(date +%Y%m%d_%H%M%S)"
LIVE_LOG="$LOG_DIR/bombu_live_demo_${STAMP}.log"

export BOMBU_DECISION_STATE_PATH="${BOMBU_DECISION_STATE_PATH:-$REPO_ROOT/bombu_decision_state.json}"
export BOMBU_AUDIO_STATE_PATH="${BOMBU_AUDIO_STATE_PATH:-$REPO_ROOT/bombu_audio_state.json}"
export BOMBU_DLINE_STATE_PATH="${BOMBU_DLINE_STATE_PATH:-$REPO_ROOT/bombu_dline_state.json}"

LIVE_PID=""

cleanup() {
    if [[ -n "$LIVE_PID" ]] && kill -0 "$LIVE_PID" 2>/dev/null; then
        echo "[launcher] stopping live background process group: $LIVE_PID"
        kill -TERM "-$LIVE_PID" 2>/dev/null || kill -TERM "$LIVE_PID" 2>/dev/null || true
        for _ in $(seq 1 25); do
            if ! kill -0 "$LIVE_PID" 2>/dev/null; then
                break
            fi
            sleep 0.2
        done
        if kill -0 "$LIVE_PID" 2>/dev/null; then
            kill -KILL "-$LIVE_PID" 2>/dev/null || kill -KILL "$LIVE_PID" 2>/dev/null || true
        fi
    fi
}
trap cleanup EXIT INT TERM

mkdir -p "$LOG_DIR" "$TRITON_SHIM_DIR/triton"
if [[ ! -f "$TRITON_SHIM_DIR/triton/__init__.py" ]]; then
    printf '%s\n' 'raise ImportError("triton disabled for Bombu live demo")' > "$TRITON_SHIM_DIR/triton/__init__.py"
fi

"$BASE_PY" - <<'PY'
from sim.decision_command_io import write_decision

write_decision({
    "action_code": "M4U0I0E1",
    "action_name": "待机",
    "M": "M4",
    "E": 36.0,
    "U": 15.0,
    "I": 40.0,
    "E_bit": 1,
    "U_bit": 0,
    "I_bit": 0,
    "debug": {
        "source": "启动器 launcher startup",
        "vision": "等待实时摄像头 | waiting for live camera",
        "audio": "等待实时音频 | waiting for live audio",
        "asr": {"text_len": 0, "text": ""},
        "touch": "触摸=0 none(unknown) 姿态=idle | touch=0 none(unknown) phys=idle",
        "events": "无/none",
    },
})
PY

cat > "$BOMBU_DLINE_STATE_PATH" <<'JSON'
{"touch_state":{"touch_detected":false,"touch_type":"none","touch_area":"unknown","duration_ms":0},"physical_state":{"being_moved":false,"shake_detected":false,"body_posture":"unknown","fall_detected":false,"physical_state":"idle"},"safety_state":{"is_triggered":false},"written_at":0}
JSON

echo "[launcher] live process is headless; the only visible runtime window should be IsaacSim."
echo "[launcher] live log: $LIVE_LOG"
echo "[launcher] Isaac window touch keys: 1/2/3 tap, 4/5/6 pat, 7/8/9 hold"
echo "[launcher] ASR enabled; semantic intent defaults to disabled via BOMBU_DISABLE_INTENT=1"
echo "[launcher] startup idle hold: ${BOMBU_STARTUP_IDLE_SECONDS:-60}s when there is no live input"
echo "[launcher] HUD mode: ${BOMBU_HUD_CHINESE:-0} (0=stable ASCII, 1=Chinese text; CJK font opt-in via BOMBU_HUD_CJK_FONT=1)"

setsid env \
    PYTHONPATH="$TRITON_SHIM_DIR${PYTHONPATH:+:$PYTHONPATH}" \
    BOMBU_LIVE_HEADLESS="${BOMBU_LIVE_HEADLESS:-1}" \
    BOMBU_DISABLE_DEEPFACE="${BOMBU_DISABLE_DEEPFACE:-1}" \
    BOMBU_AUDIO_DEVICE="${BOMBU_AUDIO_DEVICE:-10}" \
    BOMBU_DISABLE_INTENT="${BOMBU_DISABLE_INTENT:-1}" \
    BOMBU_STARTUP_IDLE_SECONDS="${BOMBU_STARTUP_IDLE_SECONDS:-60}" \
    BOMBU_DISABLE_DLINE=1 \
    BOMBU_TERMINAL_KEYS=0 \
    BOMBU_KEYBOARD_TOUCH=0 \
    BOMBU_DECISION_STATE_PATH="$BOMBU_DECISION_STATE_PATH" \
    BOMBU_AUDIO_STATE_PATH="$BOMBU_AUDIO_STATE_PATH" \
    BOMBU_DLINE_STATE_PATH="$BOMBU_DLINE_STATE_PATH" \
    "$BASE_PY" "$REPO_ROOT/bombu_live_demo.py" \
    </dev/null >"$LIVE_LOG" 2>&1 &
LIVE_PID=$!

sleep 2
if ! kill -0 "$LIVE_PID" 2>/dev/null; then
    echo "[launcher] live process exited early. Last log lines:"
    tail -80 "$LIVE_LOG" || true
    exit 1
fi

set +u
source "$CONDA_SH"
conda activate "$ISAAC_ENV"
set -u

export BOMBU_SIM_KEYBOARD_TOUCH="${BOMBU_SIM_KEYBOARD_TOUCH:-1}"
python sim/bangboo_head_sim.py "$@"
