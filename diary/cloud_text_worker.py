"""云端文字对话适配器：把文字接到 ASR 完成后的同一套 C 线处理。"""
import json
import os
import socket
import tempfile
import time
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import line_c_dev as lc

HOST = "127.0.0.1"
PORT = int(os.environ.get("BOMBU_BROWSER_TEXT_PORT", "6011"))
STATE_PATH = os.environ.get("BOMBU_TEXT_STATE_PATH", "bombu_text_state.json")
INTENT_CACHE = os.environ.get("BOMBU_INTENT_MODEL_DIR", os.path.expanduser("~/.cache/modelscope/hub/models/BAAI/bge-small-zh-v1___5"))
EVENT_KEYS = ("loud_noise", "keyword_just_detected", "command_stop_just_detected", "environmental_play_just_detected")

def _atomic_write(payload):
    directory = os.path.dirname(os.path.abspath(STATE_PATH)) or "."
    fd, temporary = tempfile.mkstemp(dir=directory, prefix=".bombu_text_state_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        os.replace(temporary, STATE_PATH)
    except Exception:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise

def _empty_state():
    return {"speech_detected": False, "speech_directed_to_robot": "yes", "asr_text": "",
            "speech_emotion": "unknown", "keyword": "none", "beat_detected": False,
            "semantic_intent": "unknown", "semantic_intent_confidence": 0.0}

def main():
    if not os.path.isfile(os.path.join(INTENT_CACHE, "model.safetensors")):
        raise FileNotFoundError(f"BGE 本地模型不存在: {INTENT_CACHE}")
    classifier = lc.IntentClassifier(lc.SentenceTransformer(INTENT_CACHE))
    counters = {key: 0 for key in EVENT_KEYS}
    def publish(state):
        _atomic_write({"state": state, "event_counters": counters, "written_at": time.time()})
    state = _empty_state()
    publish(state)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((HOST, PORT))
    sock.settimeout(1.0)
    print(f"[文字进程] 监听 {HOST}:{PORT}", flush=True)
    last_message_at = 0.0
    while True:
        try:
            payload, _address = sock.recvfrom(4096)
        except socket.timeout:
            if state["asr_text"] and time.time() - last_message_at > 5.0:
                state = _empty_state()
                publish(state)
            continue
        try:
            text = payload.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError:
            continue
        if not text:
            continue
        keyword = lc.detect_keyword(text)
        intent, confidence = classifier.classify(text)
        state = _empty_state()
        state.update(asr_text=text, keyword=keyword, semantic_intent=intent, semantic_intent_confidence=confidence)
        if keyword != "none": counters["keyword_just_detected"] += 1
        if intent == "command_stop": counters["command_stop_just_detected"] += 1
        if intent == "environmental_play": counters["environmental_play_just_detected"] += 1
        last_message_at = time.time()
        publish(state)
        print(f'    [文字] "{text}" keyword={keyword} semantic_intent={intent}({confidence:.2f})', flush=True)

if __name__ == "__main__":
    main()
