"""
邦布完整链路联调：line_b_dev(视觉) + line_c_dev(听觉) + line_d_dev(触觉/姿态)
                  + decision_engine(决策)

不修改 line_b_dev.py / line_c_dev.py / line_d_dev.py / decision_engine.py，
全部以模块方式导入，复用它们已有的类和函数。这个文件本身只 import line_b_dev
+ decision_engine，完全不碰 line_c_dev/torch/funasr、也不碰 line_d_dev/pyserial——
C线和D线各自是用subprocess拉起的独立操作系统进程(audio_process_worker.py和
imu_touch_process_worker.py)，靠本地JSON文件交换数据。

为什么C线/D线都要用独立进程而不是同进程的线程/直接import：
    mediapipe(B线用)和torch/funasr(C线用)这两个库各自静态链接了自己的一套
    C++基础库实现，同一个进程里共存会导致底层mutex状态冲突，报
    "mutex lock failed: Invalid argument"直接abort整个进程——这是原生库
    ABI层面的冲突，不是Python代码能规避的问题，唯一可靠的解法是让它们分别
    跑在独立的操作系统进程里，进程各自有独立的地址空间，不会发生符号冲突。
    (这个结论是实测验证过的：单独跑line_c_dev.py正常，只有B+C同进程时才崩。)
    D线用到的pyserial理论上风险比torch/funasr小得多，但为了架构一致、
    也为了避免串口I/O阻塞主线程的视频循环，同样做成独立进程。

架构：
    - 主进程(这个文件)：摄像头视频循环 + decision_engine，只用到line_b_dev。
    - 子进程1(audio_process_worker.py)：完整的C线检测流程，只用到line_c_dev，
      结果写进本地JSON文件(BOMBU_AUDIO_STATE_PATH，默认bombu_audio_state.json)。
    - 子进程2(imu_touch_process_worker.py)：完整的D线检测流程(触觉+姿态)，
      只用到line_d_dev，结果写进本地JSON文件(BOMBU_DLINE_STATE_PATH，
      默认bombu_dline_state.json)。
    - 主进程每帧分别读一次这两个JSON文件：
        C线的一次性事件(keyword_just_detected等)用"计数器差值"方式还原
        (子进程只增不减地计数，主进程记"上次看到的计数器值"，变大了就代表
        这次读取间隔里发生过)。
        D线的touch_state/safety_state不需要计数器——子进程自己维护"事件发生后
        维持一段展示时长，然后自动衰减回中性值"，主进程直接读当前值即可，
        因为decision_engine对这两个字段本身就是按"当前是不是True"直接判断，
        不需要"只触发一次"的精确语义(不像C线的command_stop需要靠一次性事件
        触发M判断的切换)。

已知限制：
    C线的speech_directed_to_robot还是占位实现(见line_c_dev.py)，M2判断里
    继续靠keyword/gesture/command意图做强信号，speech_detected+eye_contact
    做弱信号顶替。
    D线的D.3(IMU姿态/跌落检测)里所有阈值都是占位值，没有拿真实摔落/搬动数据
    校准过，body_posture的"直立姿态基准"假设也还没有拿真实硬件确认过。
    D线串口如果连不上(硬件没接/端口不对)，子进程会打印错误但不会崩溃退出，
    touch_state/safety_state会一直是默认占位值，不影响B+C线正常联调。
    两个子进程刚启动、还没写出第一份状态文件之前，主进程读文件会用初始占位值，
    不会报错崩溃。

运行方式：
    确保 line_b_dev.py / line_c_dev.py / line_d_dev.py / decision_engine.py /
    audio_process_worker.py / imu_touch_process_worker.py
    跟这个文件在同一目录下，依赖装好(参考各自文件开头的"运行方式"说明，
    D线额外需要 pip install pyserial)。

    python bombu_live_demo.py

    如果D线串口自动检测不对，可以用环境变量指定：
    BOMBU_D_LINE_PORT=/dev/cu.usbmodem1101 python bombu_live_demo.py

启动后会看到两个子进程(音频、触觉/姿态)在后台加载/连接的打印，跟主进程B线的
初始化打印穿插在一起，属于正常现象(几个进程各自往同一个终端打印，顺序不完全确定)。
摄像头窗口会在B线自己的初始化完成后就弹出，不需要等C线/D线都就绪。

按 q 退出（先点一下摄像头画面窗口再按），会自动把两个子进程一并关掉。
"""

import json
import os
import pickle
import queue
import select
import struct
import subprocess
import sys
import threading
import time

try:
    import termios
    import tty
except ImportError:
    termios = None
    tty = None

import cv2
import numpy as np

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = ImageDraw = ImageFont = None

import line_b_dev as lb
from decision_engine import ACTION_NAMES, RuleBasedDecisionEngine
from sim.decision_command_io import write_decision

AUDIO_STATE_FILE_PATH = os.environ.get("BOMBU_AUDIO_STATE_PATH", "bombu_audio_state.json")
DLINE_STATE_FILE_PATH = os.environ.get("BOMBU_DLINE_STATE_PATH", "bombu_dline_state.json")
KEYBOARD_TOUCH_ENABLED = os.environ.get("BOMBU_KEYBOARD_TOUCH", "1") != "0"
KEYBOARD_TOUCH_HOLD_SECONDS = float(os.environ.get("BOMBU_KEYBOARD_TOUCH_HOLD_SECONDS", "1.0"))
TERMINAL_KEYS_ENABLED = os.environ.get("BOMBU_TERMINAL_KEYS", "1") != "0"
STARTUP_IDLE_SECONDS = float(os.environ.get("BOMBU_STARTUP_IDLE_SECONDS", "0"))
CJK_FONT_PATH = os.environ.get(
    "BOMBU_CJK_FONT_PATH", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
)
_cjk_fonts = {}

DEFAULT_AUDIO_STATE = {
    "speech_detected": False,
    "speech_directed_to_robot": "unknown",
    "asr_text": "",
    "speech_emotion": "unknown",
    "keyword": "none",
    "beat_detected": False,
    "semantic_intent": "unknown",
    "semantic_intent_confidence": 0.0,
}

EVENT_COUNTER_KEYS = (
    "loud_noise",
    "keyword_just_detected",
    "command_stop_just_detected",
    "environmental_play_just_detected",
)

DEFAULT_TOUCH_STATE = {
    "touch_detected": False,
    "touch_type": "none",
    "touch_area": "unknown",
    "duration_ms": 0,
}

DEFAULT_PHYSICAL_STATE = {
    "being_moved": False,
    "shake_detected": False,
    "body_posture": "unknown",
    "fall_detected": False,
    "physical_state": "idle",
}

DEFAULT_SAFETY_STATE = {"is_triggered": False}

KEYBOARD_TOUCH_MAP = {
    "1": ("head", "tap", 120),
    "2": ("hand", "tap", 120),
    "3": ("belly", "tap", 120),
    "4": ("head", "pat", 360),
    "5": ("hand", "pat", 360),
    "6": ("belly", "pat", 360),
    "7": ("head", "hold", 1000),
    "8": ("hand", "hold", 1000),
    "9": ("belly", "hold", 1000),
}


def draw_unicode_text(frame, text, origin, font_size, color):
    """Draw Unicode text on an OpenCV BGR frame, falling back to Hershey if needed."""
    if Image is None:
        cv2.putText(frame, text, origin, cv2.FONT_HERSHEY_SIMPLEX, font_size / 30.0, color, 1)
        return

    try:
        font = _cjk_fonts.get(font_size)
        if font is None:
            font = ImageFont.truetype(CJK_FONT_PATH, font_size)
            _cjk_fonts[font_size] = font
    except OSError:
        cv2.putText(frame, text, origin, cv2.FONT_HERSHEY_SIMPLEX, font_size / 30.0, color, 1)
        return

    image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    ImageDraw.Draw(image).text(origin, text, font=font, fill=tuple(reversed(color)))
    frame[:] = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


class AudioStateReader:
    """
    读取audio_process_worker.py写的JSON状态文件，维护"上次读到的事件计数器"，
    把计数器变化换算成一次性事件的events字典，语义等价于之前线程版本里
    "读了就清零"的共享对象，只是通过跨进程安全的计数器差值方式实现。
    """

    def __init__(self, path):
        self._path = path
        self._last_state = dict(DEFAULT_AUDIO_STATE)
        self._last_seen_counters = {key: 0 for key in EVENT_COUNTER_KEYS}

    def read(self):
        """
        返回 (audio_state, events)。
        文件不存在/读取失败/内容不完整时，直接沿用上一次成功读到的audio_state，
        events全部为False——不因为子进程还没启动完/文件被覆盖写的一瞬间而报错。
        """
        events = {key: False for key in EVENT_COUNTER_KEYS}

        try:
            with open(self._path, "r") as f:
                payload = json.load(f)
            state = payload["state"]
            counters = payload["event_counters"]
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            return dict(self._last_state), events

        for key in EVENT_COUNTER_KEYS:
            current_count = counters.get(key, 0)
            if current_count > self._last_seen_counters[key]:
                events[key] = True
            self._last_seen_counters[key] = current_count

        self._last_state = state
        return dict(state), events


class DLineStateReader:
    """
    读取imu_touch_process_worker.py写的JSON状态文件。
    跟AudioStateReader不同，这里不需要维护计数器——touch_state/safety_state
    本身就是"当前是不是True"的持续状态(子进程自己维护了"事件后维持一段时间，
    然后自动衰减"的逻辑)，直接读当前值给decision_engine用即可。
    """

    def __init__(self, path):
        self._path = path
        self._last_touch_state = dict(DEFAULT_TOUCH_STATE)
        self._last_physical_state = dict(DEFAULT_PHYSICAL_STATE)
        self._last_safety_state = dict(DEFAULT_SAFETY_STATE)

    def read(self):
        """
        返回 (touch_state, safety_state, physical_state)。
        文件不存在/读取失败/内容不完整时，直接沿用上一次成功读到的状态，
        不因为子进程还没启动完/串口没连上/文件被覆盖写的一瞬间而报错。
        """
        try:
            with open(self._path, "r") as f:
                payload = json.load(f)
            touch_state = payload["touch_state"]
            safety_state = payload["safety_state"]
            physical_state = payload["physical_state"]
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            return dict(self._last_touch_state), dict(self._last_safety_state), dict(self._last_physical_state)

        self._last_touch_state = touch_state
        self._last_safety_state = safety_state
        self._last_physical_state = physical_state
        return dict(touch_state), dict(safety_state), dict(physical_state)


class YoloInferenceWorker:
    """Run PyTorch inference outside the MediaPipe process.

    The queues intentionally hold only one item.  This keeps the live loop
    responsive when YOLO is slower than the camera and always uses the newest
    available detection result.
    """

    def __init__(self, model_name, confidence):
        worker_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "yolo_process_worker.py")
        self._process = subprocess.Popen(
            [sys.executable, worker_path, model_name, str(confidence)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        self._requests = queue.Queue(maxsize=1)
        self._latest_persons = []
        self._io_error = None
        self._io_thread = threading.Thread(target=self._run_io, name="bombu-yolo-io", daemon=True)
        self._io_thread.start()

    def submit(self, frame):
        if self._io_error is not None:
            raise RuntimeError(f"YOLO worker failed: {self._io_error}")
        if self._process.poll() is not None:
            raise RuntimeError(f"YOLO worker exited with code {self._process.returncode}")
        try:
            self._requests.put_nowait(frame.copy())
        except queue.Full:
            pass

    def latest_persons(self):
        return self._latest_persons

    def _run_io(self):
        try:
            while True:
                frame = self._requests.get()
                if frame is None:
                    return
                payload = pickle.dumps(frame, protocol=pickle.HIGHEST_PROTOCOL)
                self._process.stdin.write(struct.pack("!I", len(payload)))
                self._process.stdin.write(payload)
                self._process.stdin.flush()
                header = self._read_exact(self._process.stdout, 4)
                if header is None:
                    raise RuntimeError("worker closed its response pipe")
                (size,) = struct.unpack("!I", header)
                response = self._read_exact(self._process.stdout, size)
                if response is None:
                    raise RuntimeError("worker response ended early")
                self._latest_persons = pickle.loads(response)
        except (BrokenPipeError, EOFError, OSError, pickle.PickleError, RuntimeError) as exc:
            self._io_error = exc

    @staticmethod
    def _read_exact(stream, size):
        data = bytearray()
        while len(data) < size:
            chunk = stream.read(size - len(data))
            if not chunk:
                return None
            data.extend(chunk)
        return bytes(data)

    def close(self):
        if self._process is None:
            return
        try:
            self._requests.put_nowait(None)
        except queue.Full:
            pass
        self._io_thread.join(timeout=3.0)
        if self._process.poll() is None:
            try:
                self._process.stdin.close()
            except OSError:
                pass
            try:
                self._process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self._process.terminate()
        if self._process.poll() is None:
            self._process.terminate()
        self._process = None


class TerminalKeyReader:
    """从终端非阻塞读取单键输入；没有TTY时自动退化为空输入。"""

    def __init__(self):
        self._enabled = False
        self._old_settings = None

    def __enter__(self):
        if termios is None or tty is None or not sys.stdin.isatty():
            return self
        self._old_settings = termios.tcgetattr(sys.stdin)
        tty.setcbreak(sys.stdin.fileno())
        self._enabled = True
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._enabled and self._old_settings is not None:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self._old_settings)
        self._enabled = False

    def read_available(self):
        if not self._enabled:
            return []
        keys = []
        while True:
            readable, _, _ = select.select([sys.stdin], [], [], 0)
            if not readable:
                return keys
            key = sys.stdin.read(1)
            if not key:
                return keys
            keys.append(key)


class KeyboardTouchEmulator:
    """把数字键转换成和D线硬件一致的touch_state结构。"""

    def __init__(self, hold_seconds):
        self._hold_seconds = hold_seconds
        self._active_touch = dict(DEFAULT_TOUCH_STATE)
        self._expires_at = 0.0

    def handle_key(self, key, now):
        mapping = KEYBOARD_TOUCH_MAP.get(key)
        if mapping is None:
            return False

        touch_area, touch_type, duration_ms = mapping
        self._active_touch = {
            "touch_detected": True,
            "touch_type": touch_type,
            "touch_area": touch_area,
            "duration_ms": duration_ms,
        }
        self._expires_at = now + self._hold_seconds
        print(f"[键盘触摸] {touch_type}({touch_area}) duration_ms={duration_ms}")
        return True

    def read(self, now):
        if self._expires_at and now < self._expires_at:
            return dict(self._active_touch)
        self._active_touch = dict(DEFAULT_TOUCH_STATE)
        self._expires_at = 0.0
        return dict(DEFAULT_TOUCH_STATE)


def merge_touch_state(dline_touch_state, keyboard_touch_state):
    if keyboard_touch_state.get("touch_detected"):
        return keyboard_touch_state
    return dline_touch_state


def _bit(value):
    return "1" if value else "0"


def _short_text(text, limit=36):
    text = str(text or "").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 3] + "..."


def build_decision_debug(vision_state, audio_state, touch_state, physical_state, events):
    keyword = audio_state.get("keyword", "none")
    keyword_debug = keyword if keyword != "none" else "无/none"
    asr_text = audio_state.get("asr_text", "")
    event_names = [name for name, active in events.items() if active]
    person = _bit(vision_state.get("person_present"))
    primary = _bit(vision_state.get("primary_user_detected"))
    eye_contact = _bit(vision_state.get("eye_contact"))
    gesture = vision_state.get("gesture", "unknown")
    distance = f"{vision_state.get('distance_level', 'unknown')}/{vision_state.get('distance_trend', 'unknown')}"
    speech = _bit(audio_state.get("speech_detected"))
    beat = _bit(audio_state.get("beat_detected"))
    intent = audio_state.get("semantic_intent", "unknown")
    touch_detected = _bit(touch_state.get("touch_detected"))
    touch_type = touch_state.get("touch_type", "none")
    touch_area = touch_state.get("touch_area", "unknown")
    physical = physical_state.get("physical_state", "idle")
    return {
        "source": "实时交互 live realtime",
        "vision": (
            f"视觉: 有人={person} 主用户={primary} 对视={eye_contact} 手势={gesture} 距离={distance} | "
            f"vision: person={person} primary={primary} eye={eye_contact} gesture={gesture} distance={distance}"
        ),
        "audio": (
            f"音频: 说话={speech} 节拍={beat} 关键词={keyword_debug} 意图={intent} | "
            f"audio: speech={speech} beat={beat} keyword={keyword} intent={intent}"
        ),
        "asr": {
            "text_len": len(asr_text),
            "text": _short_text(asr_text),
        },
        "touch": (
            f"触摸: 触发={touch_detected} {touch_type}({touch_area}) 姿态={physical} | "
            f"touch: detected={touch_detected} {touch_type}({touch_area}) physical={physical}"
        ),
        "events": ",".join(event_names) if event_names else "无/none",
    }


def _has_startup_interaction(vision_state, audio_state, touch_state, safety_state, physical_state, events):
    if safety_state and safety_state.get("is_triggered"):
        return True
    if touch_state and touch_state.get("touch_detected"):
        return True
    if physical_state and physical_state.get("physical_state") in ("being_carried", "shaking", "fallen"):
        return True
    if vision_state and vision_state.get("person_present"):
        return True
    if audio_state and (
        audio_state.get("speech_detected")
        or audio_state.get("beat_detected")
        or audio_state.get("keyword", "none") != "none"
        or audio_state.get("semantic_intent") in ("command", "command_stop", "environmental_play")
    ):
        return True
    return any(bool(value) for value in events.values())


def apply_startup_idle_hold(decision, start_time, now, vision_state, audio_state,
                            touch_state, safety_state, physical_state, events):
    if STARTUP_IDLE_SECONDS <= 0 or now - start_time >= STARTUP_IDLE_SECONDS:
        return decision
    if _has_startup_interaction(vision_state, audio_state, touch_state, safety_state,
                                physical_state, events):
        return decision

    held = dict(decision)
    held.update({
        "M": "M4",
        "action_code": "M4U0I0E1",
        "action_name": ACTION_NAMES.get("M4U0I0E1", "待机"),
        "E": 36.0,
        "U": 15.0,
        "I": 40.0,
        "E_bit": 1,
        "U_bit": 0,
        "I_bit": 0,
    })
    debug = dict(held.get("debug", {}))
    debug["source"] = "启动待机保持 startup-idle"
    held["debug"] = debug
    return held


def start_audio_subprocess():
    """
    用subprocess启动audio_process_worker.py，作为完全独立的操作系统进程运行。
    用同一个Python解释器(sys.executable)，确保跟当前venv环境一致。
    """
    env = dict(os.environ)
    env["BOMBU_AUDIO_STATE_PATH"] = AUDIO_STATE_FILE_PATH
    worker_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio_process_worker.py")
    return subprocess.Popen([sys.executable, worker_path], env=env)


def start_dline_subprocess():
    """
    用subprocess启动imu_touch_process_worker.py，作为完全独立的操作系统进程运行。
    BOMBU_D_LINE_PORT环境变量(如果外部设置了)会原样透传给子进程，用于手动指定
    D线的串口，不设置就走子进程内部的自动检测逻辑。
    """
    env = dict(os.environ)
    env["BOMBU_DLINE_STATE_PATH"] = DLINE_STATE_FILE_PATH
    worker_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "imu_touch_process_worker.py")
    return subprocess.Popen([sys.executable, worker_path], env=env)


def main():
    display_enabled = os.environ.get("BOMBU_LIVE_HEADLESS", "0") != "1"
    audio_enabled = os.environ.get("BOMBU_DISABLE_AUDIO", "0") != "1"
    dline_enabled = os.environ.get("BOMBU_DISABLE_DLINE", "0") != "1"

    # 启动前清掉可能残留的旧状态文件，避免读到上一次运行遗留的过期数据
    for path in (AUDIO_STATE_FILE_PATH, DLINE_STATE_FILE_PATH):
        if os.path.exists(path):
            os.remove(path)

    if audio_enabled:
        print("启动C线音频子进程...")
        audio_process = start_audio_subprocess()
    else:
        print("跳过C线音频子进程(BOMBU_DISABLE_AUDIO=1)")
        audio_process = None
    if dline_enabled:
        print("启动D线触觉/姿态子进程...")
        dline_process = start_dline_subprocess()
    else:
        print("跳过D线硬件子进程(BOMBU_DISABLE_DLINE=1)，触摸可由键盘/外部状态文件提供")
        dline_process = None

    # ---------- B线初始化(跟之前完全一致) ----------
    lb.ensure_face_landmarker_model()
    lb.ensure_pose_landmarker_model()

    yolo_worker = YoloInferenceWorker(lb.MODEL_NAME, lb.CONF_THRESHOLD)

    face_base_options = lb.mp_tasks.BaseOptions(
        model_asset_path=lb.FACE_LANDMARKER_MODEL_PATH,
        delegate=lb.mp_tasks.BaseOptions.Delegate.CPU,
    )
    face_landmarker_options = lb.mp_vision.FaceLandmarkerOptions(
        base_options=face_base_options,
        running_mode=lb.mp_vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=lb.FACE_MIN_DETECTION_CONFIDENCE,
        min_face_presence_confidence=lb.FACE_MIN_PRESENCE_CONFIDENCE,
        min_tracking_confidence=lb.FACE_MIN_TRACKING_CONFIDENCE,
    )
    face_landmarker = lb.mp_vision.FaceLandmarker.create_from_options(face_landmarker_options)

    pose_base_options = lb.mp_tasks.BaseOptions(
        model_asset_path=lb.POSE_LANDMARKER_MODEL_PATH,
        delegate=lb.mp_tasks.BaseOptions.Delegate.CPU,
    )
    pose_landmarker_options = lb.mp_vision.PoseLandmarkerOptions(
        base_options=pose_base_options,
        running_mode=lb.mp_vision.RunningMode.VIDEO,
        num_poses=1,
        min_pose_detection_confidence=lb.POSE_MIN_DETECTION_CONFIDENCE,
        min_pose_presence_confidence=lb.POSE_MIN_PRESENCE_CONFIDENCE,
        min_tracking_confidence=lb.POSE_MIN_TRACKING_CONFIDENCE,
    )
    pose_landmarker = lb.mp_vision.PoseLandmarker.create_from_options(pose_landmarker_options)

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("摄像头打不开，检查设备连接或索引号")
        for proc in (audio_process, dline_process):
            if proc is not None:
                proc.terminate()
        yolo_worker.close()
        return

    tracker = lb.PrimaryUserTracker()
    emotion_recognizer = lb.EmotionRecognizer()
    eye_contact_detector = lb.EyeContactDetector()
    gesture_detector = lb.GestureDetector()
    occlusion_detector = lb.CameraOcclusionDetector()

    decision_engine = RuleBasedDecisionEngine()
    audio_reader = AudioStateReader(AUDIO_STATE_FILE_PATH)
    dline_reader = DLineStateReader(DLINE_STATE_FILE_PATH)

    start_time = time.time()
    if display_enabled:
        cv2.namedWindow("Bombu Live Demo", cv2.WINDOW_NORMAL)

    if display_enabled:
        print("按 q 退出（先点一下摄像头画面窗口，确保它拿到键盘焦点，再按q）")
        print("如果q没反应，可以在终端按 Ctrl+C 强制退出")
    else:
        print("无预览窗口模式(BOMBU_LIVE_HEADLESS=1)，按 Ctrl+C 退出")
    if KEYBOARD_TOUCH_ENABLED:
        print("键盘触摸: 1=head tap, 2=hand tap, 3=belly tap, "
              "4=head pat, 5=hand pat, 6=belly pat, "
              "7=head hold, 8=hand hold, 9=belly hold")
    print("C线/D线的子进程还没就绪时，对应字段会是初始占位值，就绪后才会有真实数据\n")

    try:
        key_reader_context = TerminalKeyReader() if TERMINAL_KEYS_ENABLED else None
        if key_reader_context is None:
            _run_loop(cap, yolo_worker, tracker, emotion_recognizer, eye_contact_detector,
                      gesture_detector, occlusion_detector, face_landmarker, pose_landmarker,
                      decision_engine, audio_reader, dline_reader, start_time, display_enabled,
                      None)
        else:
            with key_reader_context as terminal_key_reader:
                _run_loop(cap, yolo_worker, tracker, emotion_recognizer, eye_contact_detector,
                          gesture_detector, occlusion_detector, face_landmarker, pose_landmarker,
                          decision_engine, audio_reader, dline_reader, start_time, display_enabled,
                          terminal_key_reader)
    except KeyboardInterrupt:
        print("\n检测到 Ctrl+C，正在退出...")
    finally:
        print("正在关闭音频/触觉子进程...")
        for proc in (audio_process, dline_process):
            if proc is None:
                continue
            proc.terminate()
        for proc in (audio_process, dline_process):
            if proc is None:
                continue
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        for path in (AUDIO_STATE_FILE_PATH, DLINE_STATE_FILE_PATH):
            if os.path.exists(path):
                os.remove(path)
        cap.release()
        yolo_worker.close()
        if display_enabled:
            cv2.destroyAllWindows()
        face_landmarker.close()
        pose_landmarker.close()


def _run_loop(cap, yolo_worker, tracker, emotion_recognizer, eye_contact_detector,
              gesture_detector, occlusion_detector, face_landmarker, pose_landmarker,
              decision_engine, audio_reader, dline_reader, start_time, display_enabled=True,
              terminal_key_reader=None):
    prev_identity_version = tracker.identity_version
    last_timestamp_ms = -1
    last_state_print_time = 0.0
    prev_gesture = "none"  # 用于判断gesture是不是刚变成wave/reach(边沿触发，喂给决策引擎的events)
    keyboard_touch = KeyboardTouchEmulator(KEYBOARD_TOUCH_HOLD_SECONDS)

    while True:
        ret, frame = cap.read()
        if not ret:
            print("读取画面失败")
            break

        frame_height, frame_width = frame.shape[:2]
        now = time.time()
        terminal_keys = terminal_key_reader.read_available() if terminal_key_reader is not None else []
        if any(key in ("q", "\x1b") for key in terminal_keys):
            break
        if KEYBOARD_TOUCH_ENABLED:
            for key in terminal_keys:
                keyboard_touch.handle_key(key, now)

        raw_timestamp_ms = int((now - start_time) * 1000)
        timestamp_ms = max(raw_timestamp_ms, last_timestamp_ms + 1)
        last_timestamp_ms = timestamp_ms

        # ---------- B.2: 人体检测 + 主用户选择/追踪(直接复用line_b_dev的类) ----------
        persons = []
        yolo_worker.submit(frame)
        for detection in yolo_worker.latest_persons():
            bbox = detection["bbox"]
            area_ratio = lb.compute_area_ratio(bbox, frame_width, frame_height)
            persons.append({
                "bbox": bbox,
                "area_ratio": area_ratio,
                "conf": detection["conf"],
            })

        primary_user = tracker.update(persons, lb.AREA_THRESHOLD, now)
        distance_trend = tracker.get_distance_trend()
        distance_level = tracker.get_distance_level(frame_height)

        # ---------- B.8 遮挡检测：全画面，独立于primary_user ----------
        person_present = len(persons) > 0
        is_occluded, occlusion_debug = occlusion_detector.update(frame, person_present, now)

        if tracker.identity_version != prev_identity_version:
            emotion_recognizer.reset()
            eye_contact_detector.reset()
            gesture_detector.reset()
            prev_identity_version = tracker.identity_version

        # ---------- B.5/B.6/B.7/B.8：只有主用户存在时才跑 ----------
        face_detected = False
        cropped_display = None
        face_emotion = "unknown"
        eye_contact = False
        head_pose = None
        gesture = "none"

        if primary_user is not None:
            crop_box = lb.crop_primary_user_region(frame, primary_user["bbox"])
            cropped_bgr, landmarks = lb.detect_face_landmarks(
                frame, crop_box, face_landmarker, timestamp_ms
            )
            cropped_display = cropped_bgr

            if landmarks is not None:
                face_detected = True
                lb.draw_face_landmarks_manual(cropped_display, landmarks)

                crop_h, crop_w = cropped_display.shape[:2]

                face_x1, face_y1, face_x2, face_y2 = lb.compute_face_bbox_from_landmarks(
                    landmarks, crop_w, crop_h
                )
                face_only_crop = cropped_bgr[face_y1:face_y2, face_x1:face_x2]
                face_emotion = emotion_recognizer.maybe_update(face_only_crop, now)

                eye_contact, head_pose = eye_contact_detector.update(
                    landmarks, crop_w, crop_h, now
                )
                if head_pose is not None:
                    cv2.line(cropped_display, head_pose["nose_2d"],
                             head_pose["direction_end_2d"], (0, 220, 255), 2)
            else:
                face_emotion = emotion_recognizer.maybe_update(None, now)
                eye_contact, head_pose = eye_contact_detector.update(None, 0, 0, now)

            if is_occluded:
                gesture = "cover_camera"
            else:
                crop_h, crop_w = cropped_display.shape[:2]
                pose_landmarks = lb.detect_pose_landmarks(cropped_display, pose_landmarker, timestamp_ms)
                if pose_landmarks is not None:
                    lb.draw_wrist_and_shoulder_manual(cropped_display, pose_landmarks)
                gesture, _ = gesture_detector.update(pose_landmarks, crop_w, crop_h, now)
        else:
            if is_occluded:
                gesture = "cover_camera"
            else:
                gesture, _ = gesture_detector.update(None, 0, 0, now)

        # ---------- B.10：汇总VisionState(直接复用line_b_dev的build_vision_state) ----------
        vision_state = lb.build_vision_state(
            person_present, primary_user, tracker, distance_trend, distance_level,
            face_detected, face_emotion, eye_contact, gesture,
        )

        # ---------- 决策引擎：喂入VisionState + 真实的AudioState(C线) + TouchState/SafetyState(D线) ----------
        audio_state, audio_events = audio_reader.read()
        dline_touch_state, safety_state, physical_state = dline_reader.read()
        keyboard_touch_state = keyboard_touch.read(now)
        touch_state = merge_touch_state(dline_touch_state, keyboard_touch_state)

        gesture_just_detected = gesture in ("wave", "reach") and prev_gesture not in ("wave", "reach")
        prev_gesture = gesture

        events = dict(audio_events)  # loud_noise/keyword_just_detected/command_stop_just_detected/environmental_play_just_detected
        events["gesture_just_detected"] = gesture_just_detected

        decision = decision_engine.update(vision_state, audio_state, touch_state=touch_state,
                                           safety_state=safety_state, physical_state=physical_state,
                                           events=events, now=now)
        decision["debug"] = build_decision_debug(
            vision_state, audio_state, touch_state, physical_state, events
        )
        decision = apply_startup_idle_hold(
            decision, start_time, now, vision_state, audio_state, touch_state,
            safety_state, physical_state, events
        )

        # 把决策结果写给Isaac仿真进程(sim/bangboo_head_sim.py)消费；
        # 没有仿真进程在跑时这个写入也无害(只是一个小JSON文件被反复覆盖)
        try:
            write_decision(decision)
        except OSError:
            pass

        if now - last_state_print_time >= 1.0:
            last_state_print_time = now
            print(f"[VisionState] {vision_state}")
            print(f"[AudioState]  {audio_state}")
            print(f"[TouchState]  {touch_state}")
            print(f"[PhysicalState] {physical_state}")
            print(f"[Decision] M={decision['M']}  action={decision['action_code']}"
                  f"({decision['action_name']})  E={decision['E']} U={decision['U']} I={decision['I']}")

        # ---------- 可视化 ----------
        for person in persons:
            x1, y1, x2, y2 = [int(v) for v in person["bbox"]]
            is_primary = primary_user is not None and person["bbox"] == primary_user["bbox"]
            color = (0, 0, 255) if is_primary else (0, 255, 0)
            thickness = 3 if is_primary else 1
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)

        primary_user_detected = primary_user is not None
        lost_status = ""
        if tracker.lost_since is not None:
            lost_status = f"  lost_for={now - tracker.lost_since:.1f}s"

        line1 = (f"person_present={person_present}  "
                 f"primary_user_detected={primary_user_detected}{lost_status}")
        line2 = f"distance_trend={distance_trend}  distance_level={distance_level}  gesture={gesture}"
        line3 = f"face_emotion={face_emotion}  eye_contact={eye_contact}"
        line4 = (f"speech_detected={audio_state['speech_detected']}  "
                 f"keyword={audio_state['keyword']}  "
                 f"semantic_intent={audio_state['semantic_intent']}")
        line5 = (f"touch={touch_state['touch_type']}({touch_state['touch_area']})  "
                 f"posture={physical_state['body_posture']}  "
                 f"physical_state={physical_state['physical_state']}")
        line6 = f">>> M={decision['M']}   action={decision['action_code']} ({decision['action_name']})"
        line7 = (f">>> E={decision['E']:5.1f}(bit={decision['E_bit']})   "
                 f"U={decision['U']:5.1f}(bit={decision['U_bit']})   "
                 f"I={decision['I']:5.1f}(bit={decision['I_bit']})")
        line8 = f">>> 已播放 {decision['duration_so_far']:.1f}s"

        overlay = frame.copy()
        cv2.rectangle(overlay, (0, 0), (900, 300), (0, 0, 0), -1)
        cv2.addWeighted(overlay, 0.5, frame, 0.5, 0, frame)

        cv2.putText(frame, line1, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
        cv2.putText(frame, line2, (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1)
        cv2.putText(frame, line3, (10, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 255), 1)
        cv2.putText(frame, line4, (10, 100), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 0), 1)
        cv2.putText(frame, line5, (10, 125), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 150, 255), 1)
        # 决策结果用更大字号、更显眼的颜色，跟上面的原始感知信号区分开
        draw_unicode_text(frame, line6, (10, 140), 24, (0, 255, 0))
        cv2.putText(frame, line7, (10, 200), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2)
        draw_unicode_text(frame, line8, (10, 210), 18, (150, 255, 150))

        if safety_state.get("is_triggered"):
            draw_unicode_text(frame, "!! SAFETY_OVERRIDE (跌落/安全事件) !!", (10, 240), 22, (0, 0, 255))

        if not display_enabled:
            continue

        cv2.imshow("Bombu Live Demo", frame)

        if cropped_display is not None and cropped_display.size > 0:
            cv2.imshow("Primary User Crop (from line_b_dev)", cropped_display)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or key == 27:
            break
        if KEYBOARD_TOUCH_ENABLED and key != 255:
            keyboard_touch.handle_key(chr(key), now)
        try:
            if cv2.getWindowProperty("Bombu Live Demo", cv2.WND_PROP_VISIBLE) < 1:
                break
        except cv2.error:
            break


if __name__ == "__main__":
    main()
