"""Keep the legacy subprocess lifetime without becoming an audio-state writer.

The independent 6006 service is the sole owner of bombu_audio_state.json.
"""
import os
import signal
import time

STATE_PATH = os.environ.get("BOMBU_AUDIO_STATE_PATH", "bombu_audio_state.json")
RUNNING = True

def stop(*_args):
    global RUNNING
    RUNNING = False

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(f"[引导音频状态] 6006 独占写入 {os.path.abspath(STATE_PATH)}；本进程只维持生命周期",
          flush=True)
    while RUNNING:
        time.sleep(1)
