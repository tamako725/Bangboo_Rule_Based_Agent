"""
邦布头部 Isaac Sim 仿真主脚本：加载带耳朵脖子结构USD，PD位置控制跟踪动作库目标，
动作指令来自 bombu_decision_state.json（实时模式由bombu_live_demo.py写，
回放模式由sim/replay_decision_driver.py写，本脚本不区分来源）。

运行（需要 env_isaaclab conda环境）：
    source ~/miniconda3/etc/profile.d/conda.sh && conda activate env_isaaclab
    cd /home/mytheo/project/Bangboo_Rule_Based_Agent

    # 可视化运行（主要使用方式）
    python sim/bangboo_head_sim.py

    # 无头冒烟测试（验证环境能起来、关节能跟踪，不开窗口）
    python sim/bangboo_head_sim.py --headless --max_steps 300

    # 不读命令文件，固定播放某个动作码（调姿态/调BVH映射用）
    python sim/bangboo_head_sim.py --fixed_code M2U1I1E1

物理设置：
    - 基座固定(fix_base)，7个revolute关节用隐式PD执行器做位置控制；
    - 刚度/阻尼/力矩上限在下方配置区，初值按小负载舵机关节手调，
      跟踪偏软/偏硬直接改常量；
    - 动作切换的0.4s贝塞尔混合在动作库层做（见action_motion_library.py），
      PD层的动力学滞后会在此之上再叠加一点自然的"跟不上"，这正是想观察的表现。
"""

import argparse
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NO_SENSORS_GUI_EXPERIENCE = os.path.join(REPO_ROOT, "sim", "isaaclab.python.no_sensors.kit")

from isaaclab.app import AppLauncher  # noqa: E402

parser = argparse.ArgumentParser(description="邦布头部动作表现仿真")
parser.add_argument("--max_steps", type=int, default=0, help=">0时跑固定步数后退出(冒烟测试用)")
parser.add_argument("--fixed_code", type=str, default=None,
                    help="固定播放的动作码(不读命令文件)，如 M2U1I1E1 / SAFETY_OVERRIDE")
parser.add_argument("--usd", type=str, default=None, help="USD文件路径(默认用sim/assets下转换产物)")
parser.add_argument("--face_target", type=float, nargs=3, metavar=("X", "Y", "Z"),
                    default=(0.65, 0.0, 0.48), help="仿真人脸Marker世界坐标，单位米")
parser.add_argument("--disable_face_target", action="store_true",
                    help="关闭人脸Marker和动作空间朝向叠加")
AppLauncher.add_app_launcher_args(parser)
args_cli = parser.parse_args()
if not args_cli.headless and not args_cli.experience:
    # This scene does not use camera/RTX/IMU sensors. The stock IsaacLab GUI kit
    # pulls those extensions and may block on NVIDIA registry sync when offline.
    args_cli.experience = NO_SENSORS_GUI_EXPERIENCE

app_launcher = AppLauncher(args_cli)
simulation_app = app_launcher.app

# ---------- AppLauncher之后才能import的部分 ----------
import numpy as np  # noqa: E402
import torch  # noqa: E402

import isaaclab.sim as sim_utils  # noqa: E402
from isaaclab.assets import Articulation, ArticulationCfg  # noqa: E402
from isaaclab.actuators import ImplicitActuatorCfg  # noqa: E402
from isaaclab.markers import VisualizationMarkers, VisualizationMarkersCfg  # noqa: E402
from isaaclab.utils import math as math_utils  # noqa: E402
from pxr import Gf, Sdf, UsdGeom, UsdShade  # noqa: E402

from decision_engine import ACTION_NAMES  # noqa: E402
from sim.bvh_motion import JOINT_NAMES, JOINT_NEUTRAL  # noqa: E402
from sim.action_motion_library import ActionMotionLibrary  # noqa: E402
from sim.decision_command_io import DecisionReader, DECISION_STATE_PATH  # noqa: E402
from sim.spatial_attention import SpatialAttentionController  # noqa: E402

DEFAULT_USD = os.path.join(REPO_ROOT, "sim", "assets", "small_head_ear", "usd", "small_head_ear.usd")
FACE_EMOTION_ROOT = os.path.join(REPO_ROOT, "sim", "assets", "emotion_frames")
DLINE_STATE_PATH = os.environ.get("BOMBU_DLINE_STATE_PATH", "bombu_dline_state.json")
SIM_KEYBOARD_TOUCH_ENABLED = os.environ.get("BOMBU_SIM_KEYBOARD_TOUCH", "0") == "1"
KEYBOARD_TOUCH_HOLD_SECONDS = float(os.environ.get("BOMBU_KEYBOARD_TOUCH_HOLD_SECONDS", "1.0"))
CJK_FONT_CANDIDATES = (
    os.environ.get("BOMBU_HUD_FONT", ""),
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)
CJK_FONT_PATH = next((path for path in CJK_FONT_CANDIDATES if path and os.path.exists(path)), "")
HUD_ENABLED = os.environ.get("BOMBU_DISABLE_HUD", "0") != "1"
HUD_CHINESE_ENABLED = os.environ.get("BOMBU_HUD_CHINESE", "0") == "1"
HUD_CJK_FONT_ENABLED = os.environ.get("BOMBU_HUD_CJK_FONT", "0") == "1"

# Face center in the neutral robot-base frame. It is derived from the URDF
# kinematic chain plus the front center of yaw_link.STL; robot forward is +X.
FACE_CENTER_LOCAL = (0.095, -0.015, 0.161)
FACE_TARGET_STEP = 0.05
FACE_TARGET_BOUNDS = (
    (0.25, 1.50),
    (-0.80, 0.80),
    (0.15, 1.20),
)

# The screen sits just in front of yaw_link's face-center area.  These dimensions
# preserve the supplied Lottie 2200:900 aspect ratio and are expressed in yaw_link
# local coordinates, so the display follows all neck rotations.
FACE_SCREEN_WIDTH = 0.148
FACE_SCREEN_HEIGHT = FACE_SCREEN_WIDTH * 900.0 / 2200.0
# Lower the face plate by half of its own width, then lift it back 6 cm and
# move it 2 cm toward local -X. The mount rotates around the display center.
FACE_SCREEN_CENTER_LOCAL = (0.085, 0.0, 0.050 - FACE_SCREEN_WIDTH / 2.0 + 0.060)
FACE_SCREEN_Y_ROTATION_DEG = -25.0


def face_emotion_for_action(code):
    """Map the 32 decision actions and two overrides to supplied facial assets."""
    if code == "SAFETY_OVERRIDE":
        return "dizzy"
    if code == "COMMAND_STOP":
        return "serious"
    if code == "M4U0I0E0" or code == "M4U1I1E0":
        return "sleepy"
    if str(code).startswith("M4"):
        return "normal"
    if str(code).startswith("M3"):
        if "U0I1E1" in code:
            return "excited"
        return "happy" if "U0" in code else "sad"
    if str(code).startswith("M2"):
        if "U0I1E1" in code:
            return "excited"
        return "happy" if "U0" in code else "serious"
    if str(code).startswith("M1"):
        return "serious" if "U1" in code else "normal"
    return "normal"

NO_TOUCH_STATE = {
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
    "1": ("tap", "head", 120),
    "2": ("tap", "hand", 120),
    "3": ("tap", "belly", 120),
    "4": ("pat", "head", 360),
    "5": ("pat", "hand", 360),
    "6": ("pat", "belly", 360),
    "7": ("hold", "head", 1000),
    "8": ("hold", "hand", 1000),
    "9": ("hold", "belly", 1000),
}

# 特殊通道的中文含义(ACTION_NAMES里只有32种母型)
SPECIAL_ACTION_NAMES = {
    "SAFETY_OVERRIDE": "安全保护（跌落等物理安全事件）",
    "COMMAND_STOP": "语音急停（用户喊停）",
}

ACTION_NAME_ASCII = {
    "M1U0I0E0": "low-energy environment check",
    "M1U0I0E1": "active discovery",
    "M1U0I1E0": "gentle search",
    "M1U0I1E1": "invite attention",
    "M1U1I0E0": "cautious environment check",
    "M1U1I0E1": "tense source check",
    "M1U1I1E0": "shy peek",
    "M1U1I1E1": "shy approach",
    "M2U0I0E0": "low receive",
    "M2U0I0E1": "brief confirm",
    "M2U0I1E0": "gentle response",
    "M2U0I1E1": "positive response",
    "M2U1I0E0": "cautious environment check",
    "M2U1I0E1": "tense source check",
    "M2U1I1E0": "cautious response",
    "M2U1I1E1": "flustered shy cue",
    "M3U0I0E0": "accept touch",
    "M3U0I0E1": "touch confirm",
    "M3U0I1E0": "petting melt",
    "M3U0I1E1": "enjoy interaction",
    "M3U1I0E0": "uncomfortable shrink",
    "M3U1I0E1": "brief avoid",
    "M3U1I1E0": "shy accept",
    "M3U1I1E1": "flustered touch",
    "M4U0I0E0": "sleep",
    "M4U0I0E1": "idle",
    "M4U0I1E0": "half awake",
    "M4U0I1E1": "quiet companion",
    "M4U1I0E0": "bored rest",
    "M4U1I0E1": "uneasy idle",
    "M4U1I1E0": "fake sleep peek",
    "M4U1I1E1": "hesitant companion",
    "SAFETY_OVERRIDE": "safety override",
    "COMMAND_STOP": "command stop",
}

KIND_ASCII = {
    "未开始": "not started",
    "特殊通道": "special",
    "复用三段式动画": "alias three-part BVH",
    "固定姿态": "static pose",
    "连贯动画": "single BVH",
    "三段式动画": "three-part BVH",
}

PHASE_ASCII = {
    "渐入": "entry",
    "连贯动画": "single-play",
    "循环": "loop",
    "渐出": "exit",
    "固定姿态": "static",
    "收束至半梦半醒": "to-half-awake",
}


def action_name_of(code):
    return ACTION_NAMES.get(code) or SPECIAL_ACTION_NAMES.get(code, code)


def _ascii_fallback(value, default=""):
    text = str(value or "")
    ascii_text = text.encode("ascii", "ignore").decode("ascii").strip()
    return ascii_text or default


def action_label(code):
    name_cn = action_name_of(code)
    name_ascii = ACTION_NAME_ASCII.get(code, _ascii_fallback(name_cn, code))
    if not HUD_CHINESE_ENABLED:
        return f"{code} {name_ascii}"
    if name_cn and name_cn != code:
        return f"{code} {name_cn} / {name_ascii}"
    return f"{code} {name_ascii}"


def kind_label(kind_cn):
    label_cn = str(kind_cn or "")
    label_ascii = KIND_ASCII.get(kind_cn, _ascii_fallback(kind_cn, "unknown"))
    if not HUD_CHINESE_ENABLED:
        return label_ascii
    return f"{label_cn} / {label_ascii}" if label_cn else label_ascii


def phase_label(phase_cn):
    label_cn = str(phase_cn or "")
    label_ascii = PHASE_ASCII.get(phase_cn, _ascii_fallback(phase_cn, "unknown"))
    if not HUD_CHINESE_ENABLED:
        return label_ascii
    return f"{label_cn} / {label_ascii}" if label_cn else label_ascii


def _atomic_write_json(path, data):
    dir_name = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, prefix=".bombu_sim_dline_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _short_text(value, limit=76):
    text = str(value or "").replace("\n", " ").strip()
    if len(text) > limit:
        return text[:limit - 3] + "..."
    return text


def _short_ascii(value, limit=76, default=""):
    text = str(value or "").replace("\n", " ").strip()
    text = text.encode("ascii", "ignore").decode("ascii")
    text = " ".join(text.split())
    if len(text) > limit:
        return text[:limit - 3] + "..."
    return text or default


def _hud_text(value, limit=76, default=""):
    if HUD_CHINESE_ENABLED:
        return _short_text(value, limit) or default
    return _short_ascii(value, limit, default)


def _font_style(font_size):
    style = {"font_size": font_size}
    if HUD_CHINESE_ENABLED and HUD_CJK_FONT_ENABLED and CJK_FONT_PATH:
        style["font"] = CJK_FONT_PATH
    return style


class SimTouchStateWriter:
    """Writes keyboard touch events in the same JSON shape as imu_touch_process_worker.py."""

    def __init__(self, path, hold_seconds):
        self._path = path
        self._hold_seconds = hold_seconds
        self._touch_state = dict(NO_TOUCH_STATE)
        self._touch_expires_at = None
        self._flush()

    def trigger(self, key, now):
        touch_type, touch_area, duration_ms = KEYBOARD_TOUCH_MAP[key]
        self._touch_state = {
            "touch_detected": True,
            "touch_type": touch_type,
            "touch_area": touch_area,
            "duration_ms": duration_ms,
        }
        self._touch_expires_at = now + self._hold_seconds
        self._flush()
        print(f"[sim-touch] key={key} -> {touch_type}({touch_area})", flush=True)

    def maybe_decay(self, now):
        if self._touch_expires_at is not None and now >= self._touch_expires_at:
            self._touch_state = dict(NO_TOUCH_STATE)
            self._touch_expires_at = None
            self._flush()

    def _flush(self):
        payload = {
            "touch_state": self._touch_state,
            "physical_state": dict(DEFAULT_PHYSICAL_STATE),
            "safety_state": dict(DEFAULT_SAFETY_STATE),
            "written_at": time.time(),
        }
        _atomic_write_json(self._path, payload)


class IsaacKeyboardTouchBridge:
    """Captures number keys from the IsaacSim window and forwards them as touch events."""

    def __init__(self, writer):
        self._writer = writer
        self._subscription = None
        self._input = None
        try:
            import carb.input
            import omni.appwindow

            app_window = omni.appwindow.get_default_app_window()
            keyboard = app_window.get_keyboard() if app_window is not None else None
            if keyboard is None:
                print("[sim-touch] Isaac keyboard unavailable; touch keys disabled", flush=True)
                return
            self._input = carb.input.acquire_input_interface()
            self._subscription = self._input.subscribe_to_keyboard_events(keyboard, self._on_keyboard_event)
            print("[sim-touch] Isaac window keys enabled: 1/2/3 tap, 4/5/6 pat, 7/8/9 hold", flush=True)
        except Exception as exc:
            print(f"[sim-touch] failed to enable Isaac keyboard touch: {exc}", flush=True)

    def maybe_decay(self, now):
        self._writer.maybe_decay(now)

    def _on_keyboard_event(self, event):
        if not self._is_press_event(event):
            return True
        key = self._event_key(event)
        if key in KEYBOARD_TOUCH_MAP:
            self._writer.trigger(key, time.monotonic())
        return True

    @staticmethod
    def _is_press_event(event):
        event_type = getattr(event, "type", None)
        type_name = str(event_type)
        enum_name = getattr(event_type, "name", "")
        return "KEY_PRESS" in type_name or enum_name == "KEY_PRESS"

    @staticmethod
    def _event_key(event):
        input_value = getattr(event, "input", "")
        candidates = [
            str(input_value),
            getattr(input_value, "name", ""),
            getattr(input_value, "value", ""),
        ]
        for raw in candidates:
            text = str(raw)
            for key in KEYBOARD_TOUCH_MAP:
                if text == key or text.endswith(f"KEY_{key}") or text.endswith(f"NUMPAD_{key}"):
                    return key
        return None


class FaceTargetMarker:
    """Visible, keyboard-movable 3D point representing the user's face center."""

    def __init__(self, position, device, visible=True):
        self._initial_position = tuple(float(value) for value in position)
        self._position = torch.tensor(
            [self._initial_position], dtype=torch.float32, device=device
        )
        self._visualizer = None
        if visible:
            marker_cfg = VisualizationMarkersCfg(
                prim_path="/World/Visuals/FaceTarget",
                markers={
                    "face": sim_utils.SphereCfg(
                        radius=0.05,
                        visual_material=sim_utils.PreviewSurfaceCfg(
                            diffuse_color=(1.0, 0.28, 0.12)
                        ),
                    ),
                },
            )
            self._visualizer = VisualizationMarkers(marker_cfg)

    @property
    def position(self):
        return self._position

    def position_tuple(self):
        return tuple(float(value) for value in self._position[0].tolist())

    def visualize(self):
        if self._visualizer is not None:
            self._visualizer.visualize(self._position)

    def move(self, delta):
        values = list(self.position_tuple())
        for axis, amount in enumerate(delta):
            lo, hi = FACE_TARGET_BOUNDS[axis]
            values[axis] = min(max(values[axis] + float(amount), lo), hi)
        self._set_values(values, source="keyboard")

    def set_position(self, position, source="script"):
        """Set the marker from a replay command while retaining target safety bounds."""
        if len(position) != 3:
            raise ValueError("face_target must contain exactly three coordinates")
        values = []
        for axis, raw_value in enumerate(position):
            lo, hi = FACE_TARGET_BOUNDS[axis]
            values.append(min(max(float(raw_value), lo), hi))
        self._set_values(values, source=source)

    def _set_values(self, values, source):
        current = self.position_tuple()
        if all(abs(value - old_value) < 1e-6 for value, old_value in zip(values, current)):
            return
        self._position[0] = torch.tensor(
            values, dtype=self._position.dtype, device=self._position.device
        )
        self.visualize()
        print(
            "[face-target] %s position=(%.2f, %.2f, %.2f)m" % (source, *values),
            flush=True,
        )

    def reset(self):
        current = self.position_tuple()
        delta = tuple(target - value for target, value in zip(self._initial_position, current))
        self.move(delta)


FACE_TARGET_KEY_DELTAS = {
    # Robot base axes: +X forward, +Y left, +Z up.
    "W": (-FACE_TARGET_STEP, 0.0, 0.0),
    "S": (FACE_TARGET_STEP, 0.0, 0.0),
    "A": (0.0, FACE_TARGET_STEP, 0.0),
    "D": (0.0, -FACE_TARGET_STEP, 0.0),
    "Q": (0.0, 0.0, FACE_TARGET_STEP),
    "E": (0.0, 0.0, -FACE_TARGET_STEP),
}


class IsaacKeyboardFaceTargetBridge:
    """Moves the face target while the Isaac viewer has keyboard focus."""

    def __init__(self, marker):
        self._marker = marker
        self._subscription = None
        self._input = None
        try:
            import carb.input
            import omni.appwindow

            app_window = omni.appwindow.get_default_app_window()
            keyboard = app_window.get_keyboard() if app_window is not None else None
            if keyboard is None:
                print("[face-target] Isaac keyboard unavailable", flush=True)
                return
            self._input = carb.input.acquire_input_interface()
            self._subscription = self._input.subscribe_to_keyboard_events(
                keyboard, self._on_keyboard_event
            )
            print(
                "[face-target] keys: W/S forward/back, A/D left/right, "
                "Q/E up/down, C reset",
                flush=True,
            )
        except Exception as exc:
            print(f"[face-target] failed to enable keyboard: {exc}", flush=True)

    def _on_keyboard_event(self, event):
        if not self._is_press_event(event):
            return True
        key = self._event_key(event)
        if key in FACE_TARGET_KEY_DELTAS:
            self._marker.move(FACE_TARGET_KEY_DELTAS[key])
        elif key == "C":
            self._marker.reset()
        return True

    @staticmethod
    def _is_press_event(event):
        event_type = getattr(event, "type", None)
        type_name = str(event_type)
        enum_name = getattr(event_type, "name", "")
        return "KEY_PRESS" in type_name or enum_name == "KEY_PRESS"

    @staticmethod
    def _event_key(event):
        input_value = getattr(event, "input", "")
        candidates = (
            str(input_value),
            str(getattr(input_value, "name", "")),
            str(getattr(input_value, "value", "")),
        )
        valid_keys = set(FACE_TARGET_KEY_DELTAS) | {"C"}
        for raw in candidates:
            text = raw.upper()
            for key in valid_keys:
                if (
                    text == key
                    or text.endswith(f"KEY_{key}")
                    or text.endswith(f".{key}")
                ):
                    return key
        return None


# ---------- 执行器配置（跟踪偏软/偏硬改这里） ----------
# 注意阻尼不能给大：受惊抗议等快动作峰值角速度~11rad/s，阻尼产生的反向力矩
# 会吃掉effort上限(实测阻尼2.0时跟踪误差18度)，高速动画需要低阻尼+较高刚度
NECK_STIFFNESS = 8.0
NECK_DAMPING = 0.8
NECK_EFFORT_LIMIT = 1.5     # 德晟串口舵机量级(约11kg·cm≈1.1N·m)，URDF里的0.8偏保守
EAR_STIFFNESS = 15.0
EAR_DAMPING = 0.05
EAR_EFFORT_LIMIT = 0.2
      # 耳朵负载只有几克

PHYSICS_DT = 1.0 / 120.0
DECIMATION = 2              # 每2个物理步读一次命令/刷新一次目标(60Hz)



class ActionInfoPanel:
    """
    GUI模式下的动作信息浮窗（headless时不创建）：
    实时显示 正在播放的动作码、动作类型、播放阶段、
    决策目标(过渡期间和正在播放的动作可能不同)、E/U/I数值。
    默认使用ASCII文本，避免Kit缺少CJK字体时标题乱码或内容空白；
    需要中文HUD时设置 BOMBU_HUD_CHINESE=1，可再用 BOMBU_HUD_CJK_FONT=1 试外部字体。
    """

    def __init__(self):
        import omni.ui as ui
        title_style = _font_style(18)
        label_style = _font_style(14)
        dim_style = _font_style(12)
        if HUD_CHINESE_ENABLED:
            self._labels = {
                "action": "当前动作",
                "kind": "动作类型",
                "phase": "播放阶段",
                "target": "目标动作",
                "target_kind": "目标类型",
                "attention": "空间注视",
                "face_target": "人脸目标",
                "source": "数据源",
                "vision": "视觉",
                "audio": "音频",
                "asr": "语音识别",
                "touch": "触摸/姿态",
                "events": "事件",
                "same": "与当前动作一致",
                "fixed": "模式: 固定动作码 fixed_code",
                "played": "已播放",
                "none": "无",
            }
        else:
            self._labels = {
                "action": "Action",
                "kind": "Kind",
                "phase": "Phase",
                "target": "Target",
                "target_kind": "Target kind",
                "attention": "Attention",
                "face_target": "Face target",
                "source": "Source",
                "vision": "Vision",
                "audio": "Audio",
                "asr": "ASR",
                "touch": "Touch",
                "events": "Events",
                "same": "same as current",
                "fixed": "Mode: fixed_code",
                "played": "phase_time",
                "none": "none",
            }

        self._window = ui.Window(
            "Action State",
            width=440 if HUD_CHINESE_ENABLED else 390,
            height=330,
            position_x=int(os.environ.get("BOMBU_HUD_X", "650")),
            position_y=int(os.environ.get("BOMBU_HUD_Y", "60")),
            dockPreference=ui.DockPreference.DISABLED,
            flags=ui.WINDOW_FLAGS_NO_SCROLLBAR | ui.WINDOW_FLAGS_NO_RESIZE,
        )
        self._window.visible = True
        self._window.undock()
        with self._window.frame:
            with ui.VStack(spacing=3):
                self._title = ui.Label(f"{self._labels['action']}: ...", height=24, style=title_style)
                self._kind = ui.Label(f"{self._labels['kind']}: ...", height=20, style=label_style)
                self._phase = ui.Label(f"{self._labels['phase']}: ...", height=20, style=label_style)
                self._target_code = ui.Label(f"{self._labels['target']}: ...", height=20, style=label_style)
                self._target_kind = ui.Label(f"{self._labels['target_kind']}: ...", height=20, style=label_style)
                self._attention = ui.Label(f"{self._labels['attention']}: ...", height=18, style=dim_style)
                self._face_target = ui.Label(f"{self._labels['face_target']}: ...", height=18, style=dim_style)
                self._eui = ui.Label("EUI: ...", height=18, style=dim_style)
                self._source = ui.Label(f"{self._labels['source']}: ...", height=18, style=dim_style)
                self._vision = ui.Label(f"{self._labels['vision']}: ...", height=18, style=dim_style)
                self._audio = ui.Label(f"{self._labels['audio']}: ...", height=18, style=dim_style)
                self._asr = ui.Label(f"{self._labels['asr']}: ...", height=18, style=dim_style)
                self._touch = ui.Label(f"{self._labels['touch']}: ...", height=18, style=dim_style)
                self._events = ui.Label(f"{self._labels['events']}: ...", height=18, style=dim_style)
        font_state = (
            CJK_FONT_PATH
            if HUD_CHINESE_ENABLED and HUD_CJK_FONT_ENABLED and CJK_FONT_PATH
            else "disabled"
        )
        hud_mode = "chinese" if HUD_CHINESE_ENABLED else "ascii"
        print(f"[sim] Action State panel created (HUD mode={hud_mode}, CJK font={font_state})")

    def update(self, playing_code, kind_cn, phase_cn, played_seconds,
               target_code, target_kind_cn, decision, attention_debug=None,
               face_target_position=None):
        self._title.text = f"{self._labels['action']}: {action_label(playing_code)}"
        self._kind.text = f"{self._labels['kind']}: {kind_label(kind_cn)}"
        self._phase.text = (
            f"{self._labels['phase']}: {phase_label(phase_cn)}    "
            f"{self._labels['played']}: {played_seconds:.1f}s"
        )
        if target_code != playing_code:
            self._target_code.text = f"{self._labels['target']}: {action_label(target_code)}"
            self._target_kind.text = f"{self._labels['target_kind']}: {kind_label(target_kind_cn)}"
        else:
            self._target_code.text = f"{self._labels['target']}: {self._labels['same']}"
            self._target_kind.text = f"{self._labels['target_kind']}: {kind_label(target_kind_cn)}"
        attention_debug = attention_debug or {}
        frame = attention_debug.get("frame")
        frame_text = "-" if frame is None else f"{float(frame):.1f}"
        self._attention.text = (
            f"{self._labels['attention']}: mode={attention_debug.get('mode', 'off')}  "
            f"weight={attention_debug.get('weight', 0.0):.2f}  frame={frame_text}  "
            f"look=({attention_debug.get('pitch_deg', 0.0):.1f},"
            f"{attention_debug.get('yaw_deg', 0.0):.1f})deg"
        )
        if face_target_position is None:
            self._face_target.text = f"{self._labels['face_target']}: disabled"
        else:
            x, y, z = face_target_position
            self._face_target.text = (
                f"{self._labels['face_target']}: x={x:.2f} y={y:.2f} z={z:.2f}m"
            )
        if decision is not None:
            self._eui.text = (f"EUI: M={decision.get('M', '?')}   "
                              f"E={decision.get('E', 0):.1f}({decision.get('E_bit', 0)})   "
                              f"U={decision.get('U', 0):.1f}({decision.get('U_bit', 0)})   "
                              f"I={decision.get('I', 0):.1f}({decision.get('I_bit', 0)})")
        else:
            self._eui.text = self._labels["fixed"]
        debug = decision.get("debug", {}) if decision is not None else {}
        if not isinstance(debug, dict):
            debug = {}
        self._source.text = f"{self._labels['source']}: {_hud_text(debug.get('source'), 48)}"
        self._vision.text = f"{self._labels['vision']}: {_hud_text(debug.get('vision'), 100)}"
        self._audio.text = f"{self._labels['audio']}: {_hud_text(debug.get('audio'), 100)}"
        asr = debug.get("asr")
        if isinstance(asr, dict):
            asr_text_len = asr.get("text_len", 0)
            asr_raw = asr.get("text", "")
        else:
            asr_raw = asr
            asr_text_len = len(str(asr or ""))
        asr_text = _hud_text(asr_raw, 72)
        if not asr_text and asr_text_len:
            asr_text = "[non-ascii text in live log]"
        if HUD_CHINESE_ENABLED:
            self._asr.text = f"{self._labels['asr']}: {asr_text or self._labels['none']}  字数={asr_text_len}"
        else:
            self._asr.text = f"{self._labels['asr']}: len={asr_text_len} text={asr_text or self._labels['none']}"
        self._touch.text = f"{self._labels['touch']}: {_hud_text(debug.get('touch'), 100)}"
        self._events.text = f"{self._labels['events']}: {_hud_text(debug.get('events'), 100, self._labels['none'])}"


class FaceDisplay:
    """A non-physical emissive screen rigidly tracked from PhysX yaw_link pose."""

    def __init__(self, stage, robot):
        self._texture_file_attr = None
        self._world_translate = None
        self._world_orient = None
        self._frames_by_emotion = self._load_frames()
        self._fps = self._load_fps()
        self._active_emotion = None
        self._emotion_started_at = 0.0
        self._last_frame_path = None
        if not self._frames_by_emotion:
            print(
                "[face-display] no rendered emotion frames; run: "
                "python sim/prepare_face_emotions.py",
                flush=True,
            )
            return

        try:
            self._yaw_body_index = robot.body_names.index("yaw_link")
        except ValueError:
            print("[face-display] yaw_link body not found; display disabled", flush=True)
            return

        # Do not parent below the imported joint hierarchy.  Those prims are rewritten
        # by PhysX/Fabric during simulation and did not inherit the displayed body pose.
        # Instead, keep an ordinary world Xform and copy yaw_link's measured pose into it.
        root_path = "/World/FaceDisplay"
        root = UsdGeom.Xform.Define(stage, root_path)
        root_xform = UsdGeom.Xformable(root.GetPrim())
        self._world_translate = root_xform.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        self._world_orient = root_xform.AddOrientOp(UsdGeom.XformOp.PrecisionDouble)
        mount_path = root_path + "/Mount"
        mount = UsdGeom.Xform.Define(stage, mount_path)
        mount_xform = UsdGeom.Xformable(mount.GetPrim())
        mount_xform.AddTranslateOp().Set(Gf.Vec3d(*FACE_SCREEN_CENTER_LOCAL))
        mount_xform.AddRotateYOp().Set(FACE_SCREEN_Y_ROTATION_DEG)
        self._create_bezel(stage, mount_path)
        self._texture_file_attr = self._create_screen(stage, mount_path)
        self._sync_pose(robot)
        print(f"[face-display] tracking PhysX yaw_link body index {self._yaw_body_index}", flush=True)

    @staticmethod
    def _load_manifest():
        manifest_path = os.path.join(FACE_EMOTION_ROOT, "manifest.json")
        try:
            with open(manifest_path, encoding="utf-8") as stream:
                return json.load(stream)
        except (OSError, ValueError):
            return {}

    def _load_frames(self):
        manifest = self._load_manifest()
        animations = manifest.get("animations", {})
        frames = {}
        for emotion, relative_paths in animations.items():
            paths = [os.path.join(FACE_EMOTION_ROOT, path) for path in relative_paths]
            if paths and all(os.path.exists(path) for path in paths):
                frames[emotion] = paths
        return frames

    def _load_fps(self):
        fps = self._load_manifest().get("fps", 4.0)
        try:
            return max(float(fps), 0.1)
        except (TypeError, ValueError):
            return 4.0

    @staticmethod
    def _create_black_material(stage, material_path):
        material = UsdShade.Material.Define(stage, material_path)
        shader = UsdShade.Shader.Define(stage, material_path + "/Shader")
        shader.CreateIdAttr("UsdPreviewSurface")
        shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.01, 0.01, 0.01))
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.35)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        return material

    def _create_bezel(self, stage, root_path):
        bezel = UsdGeom.Cube.Define(stage, root_path + "/Bezel")
        bezel.CreateSizeAttr(1.0)
        width = FACE_SCREEN_WIDTH + 0.012
        height = FACE_SCREEN_HEIGHT + 0.012
        xform = UsdGeom.Xformable(bezel.GetPrim())
        xform.AddScaleOp().Set(Gf.Vec3f(0.006, width, height))
        UsdShade.MaterialBindingAPI(bezel.GetPrim()).Bind(
            self._create_black_material(stage, root_path + "/BezelMaterial")
        )

    @staticmethod
    def _create_screen(stage, root_path):
        screen = UsdGeom.Mesh.Define(stage, root_path + "/Screen")
        half_width = FACE_SCREEN_WIDTH / 2.0
        half_height = FACE_SCREEN_HEIGHT / 2.0
        # Winding gives the visible surface a +X normal, the robot's forward direction.
        screen.CreatePointsAttr([
            Gf.Vec3f(0.0035, -half_width, -half_height),
            Gf.Vec3f(0.0035, half_width, -half_height),
            Gf.Vec3f(0.0035, half_width, half_height),
            Gf.Vec3f(0.0035, -half_width, half_height),
        ])
        screen.CreateFaceVertexCountsAttr([4])
        screen.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
        st = UsdGeom.PrimvarsAPI(screen).CreatePrimvar(
            "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying
        )
        st.Set([Gf.Vec2f(0.0, 0.0), Gf.Vec2f(1.0, 0.0), Gf.Vec2f(1.0, 1.0), Gf.Vec2f(0.0, 1.0)])

        material_path = root_path + "/ScreenMaterial"
        material = UsdShade.Material.Define(stage, material_path)
        shader = UsdShade.Shader.Define(stage, material_path + "/PreviewSurface")
        shader.CreateIdAttr("UsdPreviewSurface")
        texture = UsdShade.Shader.Define(stage, material_path + "/EmotionTexture")
        texture.CreateIdAttr("UsdUVTexture")
        texture_file = texture.CreateInput("file", Sdf.ValueTypeNames.Asset)
        texture.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
        texture.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("clamp")
        texture.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("clamp")
        reader = UsdShade.Shader.Define(stage, material_path + "/PrimvarReader")
        reader.CreateIdAttr("UsdPrimvarReader_float2")
        reader.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
        reader.CreateOutput("result", Sdf.ValueTypeNames.Float2)
        texture.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
            reader.ConnectableAPI(), "result"
        )
        texture.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
        shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
            texture.ConnectableAPI(), "rgb"
        )
        shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
            texture.ConnectableAPI(), "rgb"
        )
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.45)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        UsdShade.MaterialBindingAPI(screen.GetPrim()).Bind(material)
        return texture_file

    def _sync_pose(self, robot):
        """Copy the yaw-link world pose so the screen stays on its face."""
        if self._world_translate is None or self._world_orient is None:
            return
        position = robot.data.body_pos_w[0, self._yaw_body_index].detach().cpu().tolist()
        quaternion = robot.data.body_quat_w[0, self._yaw_body_index].detach().cpu().tolist()
        self._world_translate.Set(Gf.Vec3d(*position))
        self._world_orient.Set(
            Gf.Quatd(quaternion[0], Gf.Vec3d(quaternion[1], quaternion[2], quaternion[3]))
        )

    def update(self, robot, action_code, sim_time):
        if self._texture_file_attr is None:
            return
        self._sync_pose(robot)
        emotion = face_emotion_for_action(action_code)
        if emotion not in self._frames_by_emotion:
            emotion = "normal"
        if emotion != self._active_emotion:
            self._active_emotion = emotion
            self._emotion_started_at = sim_time
            self._last_frame_path = None
            print(f"[face-display] emotion -> {emotion} ({action_code})", flush=True)
        frames = self._frames_by_emotion[emotion]
        frame_index = int((sim_time - self._emotion_started_at) * self._fps) % len(frames)
        frame_path = frames[frame_index]
        if frame_path != self._last_frame_path:
            self._texture_file_attr.Set(Sdf.AssetPath(frame_path))
            self._last_frame_path = frame_path


def build_scene(usd_path):
    robot_cfg = ArticulationCfg(
        prim_path="/World/BangbooHead",
        spawn=sim_utils.UsdFileCfg(usd_path=usd_path),
        init_state=ArticulationCfg.InitialStateCfg(
            pos=(0.0, 0.0, 0.25),
            # 新URDF零位已修正，初始姿态直接使用动作零位
            joint_pos=dict(JOINT_NEUTRAL),
        ),
        actuators={
            "neck": ImplicitActuatorCfg(
                joint_names_expr=["pitch_link", "roll_link", "yaw_link"],
                stiffness=NECK_STIFFNESS,
                damping=NECK_DAMPING,
                effort_limit_sim=NECK_EFFORT_LIMIT,
                velocity_limit_sim=30.0,
            ),
            "ears": ImplicitActuatorCfg(
                joint_names_expr=[".*ear.*"],
                stiffness=EAR_STIFFNESS,
                damping=EAR_DAMPING,
                effort_limit_sim=EAR_EFFORT_LIMIT,
                velocity_limit_sim=30.0,
            ),
        },
    )

    ground_cfg = sim_utils.GroundPlaneCfg()
    ground_cfg.func("/World/Ground", ground_cfg)
    light_cfg = sim_utils.DomeLightCfg(intensity=2500.0, color=(0.9, 0.9, 0.9))
    light_cfg.func("/World/Light", light_cfg)

    return Articulation(robot_cfg)


def face_target_vector_in_base(robot, face_target_position):
    """Vector from the neutral face center to the Marker, in robot-base axes."""
    root_pos = robot.data.root_pos_w[0:1]
    root_quat = robot.data.root_quat_w[0:1]
    face_center_local = torch.tensor(
        [FACE_CENTER_LOCAL], dtype=root_pos.dtype, device=root_pos.device
    )
    face_center_w = root_pos + math_utils.quat_apply(root_quat, face_center_local)
    target_vector_w = face_target_position - face_center_w
    return math_utils.quat_apply_inverse(root_quat, target_vector_w)


def hide_simulation_settings_window():
    """Keep Isaac's automatic physics status popup out of the animation viewport."""
    try:
        import omni.ui as ui

        window = ui.Workspace.get_window("Simulation Settings")
        if window is not None:
            window.visible = False
    except Exception as exc:
        print(f"[sim] failed to hide Simulation Settings panel: {exc}", flush=True)


def main():
    usd_path = args_cli.usd or DEFAULT_USD
    if not os.path.exists(usd_path):
        raise FileNotFoundError(
            f"找不到USD: {usd_path}\n先运行: python sim/prepare_urdf.py 和 sim/convert_to_usd.sh")

    sim_cfg = sim_utils.SimulationCfg(dt=PHYSICS_DT, device=args_cli.device)
    sim = sim_utils.SimulationContext(sim_cfg)
    # Frame both the robot at the origin and the default face target in front of it.
    sim.set_camera_view(eye=(1.30, 1.35, 0.72), target=(0.30, 0.0, 0.34))

    robot = build_scene(usd_path)
    face_target_enabled = not args_cli.disable_face_target
    face_target = FaceTargetMarker(
        args_cli.face_target,
        sim.device,
        visible=face_target_enabled and not args_cli.headless,
    )
    sim.reset()
    face_display = FaceDisplay(sim.stage, robot)
    if not args_cli.headless:
        hide_simulation_settings_window()

    # 关节顺序映射：Isaac内部顺序 -> 我们的JOINT_NAMES顺序
    isaac_joint_names = robot.joint_names
    print(f"[sim] Isaac关节顺序: {isaac_joint_names}")
    index_map = [isaac_joint_names.index(name) for name in JOINT_NAMES]

    motion_lib = ActionMotionLibrary()
    attention_controller = SpatialAttentionController(enabled=face_target_enabled)
    reader = DecisionReader()
    if args_cli.fixed_code:
        print(f"[sim] 固定动作码模式: {args_cli.fixed_code}")
    else:
        print(f"[sim] 监听命令文件: {os.path.abspath(DECISION_STATE_PATH)}")

    info_panel = None
    if not args_cli.headless and HUD_ENABLED:
        try:
            info_panel = ActionInfoPanel()
        except Exception as exc:
            print(f"[sim] Action State panel failed, continuing without HUD: {exc}", flush=True)
    elif not args_cli.headless:
        print("[sim] Action State panel disabled by BOMBU_DISABLE_HUD=1", flush=True)
    keyboard_touch_bridge = None
    if not args_cli.headless and SIM_KEYBOARD_TOUCH_ENABLED:
        touch_writer = SimTouchStateWriter(DLINE_STATE_PATH, KEYBOARD_TOUCH_HOLD_SECONDS)
        keyboard_touch_bridge = IsaacKeyboardTouchBridge(touch_writer)
        print(f"[sim-touch] writing touch state to: {os.path.abspath(DLINE_STATE_PATH)}", flush=True)
    face_target_keyboard = None
    if face_target_enabled:
        face_target.visualize()
        print(
            "[face-target] enabled at (%.2f, %.2f, %.2f)m"
            % face_target.position_tuple(),
            flush=True,
        )
        if not args_cli.headless:
            face_target_keyboard = IsaacKeyboardFaceTargetBridge(face_target)
    else:
        print("[face-target] disabled", flush=True)

    joint_targets_isaac = torch.zeros((1, len(isaac_joint_names)), device=sim.device)

    sim_time = 0.0
    step_count = 0
    last_code = None
    last_playing_code = None
    last_playing_phase = None
    phase_since = 0.0
    last_report_time = 0.0
    decision = None
    last_invalid_face_target = None

    while simulation_app.is_running():
        if keyboard_touch_bridge is not None:
            keyboard_touch_bridge.maybe_decay(time.monotonic())

        if step_count % DECIMATION == 0:
            if args_cli.fixed_code:
                code = args_cli.fixed_code
                decision = None
            else:
                decision = reader.read()
                code = decision["action_code"]

            if face_target_enabled and decision is not None:
                scripted_face_target = decision.get("face_target")
                if scripted_face_target is not None:
                    try:
                        face_target.set_position(scripted_face_target)
                        last_invalid_face_target = None
                    except (TypeError, ValueError) as exc:
                        invalid_value = repr(scripted_face_target)
                        if invalid_value != last_invalid_face_target:
                            print(
                                f"[face-target] ignored invalid scripted target "
                                f"{invalid_value}: {exc}",
                                flush=True,
                            )
                            last_invalid_face_target = invalid_value

            if code != last_code:
                print(f"[sim] 动作切换 -> {action_name_of(code)}")
                last_code = code

            pose_modifier = None
            if face_target_enabled:
                face_target.visualize()
                target_vector_b = face_target_vector_in_base(robot, face_target.position)
                attention_controller.update_target_vector(
                    target_vector_b[0].detach().cpu().tolist(), sim_time
                )
                pose_modifier = attention_controller.modify_pose
            targets = motion_lib.get_targets(
                code, sim_time, pose_modifier=pose_modifier
            )  # (7,) JOINT_NAMES顺序
            face_display.update(robot, motion_lib.active_code or code, sim_time)
            for our_idx, isaac_idx in enumerate(index_map):
                joint_targets_isaac[0, isaac_idx] = float(targets[our_idx])

            # 面板显示的是"实际正在播放"的动作和阶段(过渡期间与决策目标可能不同)
            if motion_lib.active_code != last_playing_code or motion_lib.phase != last_playing_phase:
                last_playing_code = motion_lib.active_code
                last_playing_phase = motion_lib.phase
                phase_since = sim_time
            if info_panel is not None and step_count % (DECIMATION * 3) == 0:
                target_code = motion_lib.target_code or code
                info_panel.update(
                    motion_lib.active_code,
                    motion_lib.motion_kind_cn(motion_lib.active_code),
                    motion_lib.phase_cn,
                    sim_time - phase_since,
                    target_code,
                    motion_lib.motion_kind_cn(target_code),
                    decision,
                    attention_controller.debug_state(),
                    face_target.position_tuple() if face_target_enabled else None,
                )

        robot.set_joint_position_target(joint_targets_isaac)
        robot.write_data_to_sim()
        # headless下跳过渲染：sim.step()默认每步都走RTX渲染管线，无头冒烟测试用不上，
        # 不跳过的话每步会慢一个数量级以上
        sim.step(render=not args_cli.headless)
        robot.update(PHYSICS_DT)

        sim_time += PHYSICS_DT
        step_count += 1

        # 每5秒只报告当前动作名称和空间注视状态，避免终端被调试数值淹没。
        if sim_time - last_report_time >= 5.0:
            last_report_time = sim_time
            attention_debug = attention_controller.debug_state()
            print(
                f"[sim] 当前动作={action_name_of(last_code)}  "
                f"注视={attention_debug.get('mode', 'off')}"
            )

        if args_cli.max_steps > 0 and step_count >= args_cli.max_steps:
            print(f"[sim] 仿真结束  当前动作={action_name_of(last_code)}")
            break

    # simulation_app.close()在headless下会挂起不返回(实测sim.stop()后依然卡死，
    # 只能强杀)。用看门狗兜底：给close()最多10秒体面清理的机会，超时直接结束进程。
    print("[sim] 正在退出...", flush=True)
    import threading
    watchdog = threading.Timer(10.0, os._exit, args=(0,))
    watchdog.daemon = True
    watchdog.start()
    sim.stop()
    simulation_app.close()
    os._exit(0)


if __name__ == "__main__":
    main()
