"""让原 audio_process_worker 从浏览器 UDP 音频流读取数据，不修改原文件。"""

import os
import runpy
import socket
import sys
import threading
import types

import numpy as np
import browser_adaptive_vad as adaptive_vad


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UDP_HOST = "127.0.0.1"
UDP_PORT = int(os.environ.get("BOMBU_BROWSER_AUDIO_PORT", "6009"))


class BrowserInputStream:
    def __init__(self, samplerate, channels, dtype, blocksize, callback, **_kwargs):
        self.callback = callback
        self.blocksize = blocksize
        self.pending = bytearray()
        self.sock = None
        self.thread = None
        self.running = False

    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((UDP_HOST, UDP_PORT))
        self.sock.settimeout(1.0)
        self.running = True
        self.thread = threading.Thread(target=self._receive, daemon=True)
        self.thread.start()
        return self

    def _receive(self):
        while self.running:
            try:
                payload, _ = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            # WebAudio 每次回调的长度取决于浏览器/声卡采样率，UDP 数据报边界
            # 因而不等于旧 C 线要求的 512 个采样。把 UDP 当连续字节流缓冲，
            # 固定切成 sounddevice 的 blocksize，再交给原回调。
            self.pending.extend(payload)
            block_bytes = self.blocksize * np.dtype("<f4").itemsize
            while len(self.pending) >= block_bytes:
                block = bytes(self.pending[:block_bytes])
                del self.pending[:block_bytes]
                samples = np.frombuffer(block, dtype="<f4")
                if adaptive_vad.accept_calibration_block(samples):
                    self.callback(samples.reshape(-1, 1), self.blocksize, None, None)

    def stop(self):
        self.running = False
        if self.sock:
            self.sock.close()

    def close(self):
        self.stop()


fake_sounddevice = types.ModuleType("sounddevice")
fake_sounddevice.InputStream = BrowserInputStream
sys.modules["sounddevice"] = fake_sounddevice
sys.path.insert(0, ROOT)

# 公网桥接应可完全使用已有缓存启动，避免每次启动都访问 ModelScope 元数据。
# 这里只在本适配进程里替换 line_c_dev 的两个加载函数，原文件保持不变。
import line_c_dev as lc

ASR_CACHE = os.environ.get(
    "BOMBU_ASR_MODEL_DIR",
    os.path.expanduser("~/.cache/modelscope/hub/models/iic/SenseVoiceSmall"),
)
INTENT_CACHE = os.environ.get(
    "BOMBU_INTENT_MODEL_DIR",
    os.path.expanduser("~/.cache/modelscope/hub/models/BAAI/bge-small-zh-v1___5"),
)


def _load_cached_asr_model():
    if not os.path.isfile(os.path.join(ASR_CACHE, "model.pt")):
        raise FileNotFoundError(f"SenseVoice 本地模型不存在: {ASR_CACHE}")
    return lc.AutoModel(model=ASR_CACHE, device=lc.ASR_DEVICE, disable_update=True)


def _load_cached_intent_model():
    if not os.path.isfile(os.path.join(INTENT_CACHE, "model.safetensors")):
        raise FileNotFoundError(f"BGE 本地模型不存在: {INTENT_CACHE}")
    return lc.SentenceTransformer(INTENT_CACHE)


lc.load_asr_model = _load_cached_asr_model
lc.load_intent_model = _load_cached_intent_model

# 浏览器WebAudio经过系统降噪/自动增益和重采样后，RMS通常明显低于本机sounddevice。
# 只在浏览器适配进程降低起点门槛，不改变Mac/本机麦克风默认参数。两帧(约64ms)
# 确认仍可过滤单帧脉冲噪声，同时比原96ms更不容易漏掉短句开头。
lc.VAD_THRESHOLD = float(os.environ.get("BOMBU_BROWSER_VAD_THRESHOLD", "0.35"))
lc.NEAR_FIELD_MIN_RMS = float(os.environ.get("BOMBU_BROWSER_NEAR_FIELD_MIN_RMS", "0.006"))
lc.SPEECH_START_CONFIRM_FRAMES = int(os.environ.get("BOMBU_BROWSER_SPEECH_START_FRAMES", "2"))
lc.MIN_ASR_AUDIO_SECONDS = float(os.environ.get("BOMBU_BROWSER_MIN_ASR_SECONDS", "0.20"))

CALIBRATION_CONFIG = os.environ.get(
    "BOMBU_VAD_CALIBRATION_CONFIG",
    os.path.join(ROOT, "diary", "vad_asr_calibration", "approved_config.json"),
)
try:
    import json
    with open(CALIBRATION_CONFIG, "r", encoding="utf-8") as _stream:
        _approved = json.load(_stream)
    lc.VAD_THRESHOLD = float(_approved.get("vad_threshold", lc.VAD_THRESHOLD))
    lc.NEAR_FIELD_MIN_RMS = float(
        _approved.get("rms_threshold", lc.NEAR_FIELD_MIN_RMS))
except (OSError, ValueError, TypeError, json.JSONDecodeError):
    pass
os.environ["BOMBU_BROWSER_ADAPTIVE_VAD"] = "1"
os.environ["BOMBU_VAD_CALIBRATION_CONFIG"] = CALIBRATION_CONFIG
adaptive_vad.install(lc, CALIBRATION_CONFIG)

if __name__ == "__main__":
    runpy.run_path(os.path.join(ROOT, "audio_process_worker.py"), run_name="__main__")
