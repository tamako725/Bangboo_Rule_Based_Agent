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

from decision_engine import ACTION_NAMES  # noqa: E402
from sim.bvh_motion import JOINT_NAMES, JOINT_NEUTRAL  # noqa: E402
from sim.action_motion_library import ActionMotionLibrary  # noqa: E402
from sim.decision_command_io import DecisionReader, DECISION_STATE_PATH  # noqa: E402

DEFAULT_USD = os.path.join(REPO_ROOT, "sim", "assets", "small_head_ear", "usd", "small_head_ear.usd")
DLINE_STATE_PATH = os.environ.get("BOMBU_DLINE_STATE_PATH", "bombu_dline_state.json")
SIM_KEYBOARD_TOUCH_ENABLED = os.environ.get("BOMBU_SIM_KEYBOARD_TOUCH", "0") == "1"
KEYBOARD_TOUCH_HOLD_SECONDS = float(os.environ.get("BOMBU_KEYBOARD_TOUCH_HOLD_SECONDS", "1.0"))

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
    "M4U0I0E1": "idle",
    "M4U0I1E1": "quiet companion",
    "M4U0I0E0": "sleepy",
    "M2U0I1E1": "happy welcome",
    "M2U1I0E1": "startled protest",
    "M2U1I1E0": "guarded peek",
    "M1U0I1E1": "invite attention",
    "M2U0I0E0": "low receive",
    "M2U0I0E1": "brief confirm",
    "M2U0I1E0": "gentle response",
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
    "入睡过渡": "idle-to-sleep",
}


def action_name_of(code):
    return ACTION_NAMES.get(code) or SPECIAL_ACTION_NAMES.get(code, code)


def _ascii_fallback(value, default=""):
    text = str(value or "")
    ascii_text = text.encode("ascii", "ignore").decode("ascii").strip()
    return ascii_text or default


def action_label_ascii(code):
    name = ACTION_NAME_ASCII.get(code)
    if name is None:
        name = _ascii_fallback(action_name_of(code), code)
    return f"{code} {name}"


def kind_ascii(kind_cn):
    return KIND_ASCII.get(kind_cn, _ascii_fallback(kind_cn, "unknown"))


def phase_ascii(phase_cn):
    return PHASE_ASCII.get(phase_cn, _ascii_fallback(phase_cn, "unknown"))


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


def _short_ascii(value, limit=76):
    text = str(value or "")
    text = text.encode("ascii", "ignore").decode("ascii").strip()
    if len(text) > limit:
        return text[:limit - 3] + "..."
    return text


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

# ---------- 执行器配置（跟踪偏软/偏硬改这里） ----------
# 注意阻尼不能给大：受惊抗议等快动作峰值角速度~11rad/s，阻尼产生的反向力矩
# 会吃掉effort上限(实测阻尼2.0时跟踪误差18度)，高速动画需要低阻尼+较高刚度
NECK_STIFFNESS = 80.0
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
    面板文本使用ASCII，避免不同Isaac Kit环境里CJK标题/Label渲染成问号或空白。
    """

    def __init__(self):
        import omni.ui as ui
        title_style = {"font_size": 24}
        label_style = {"font_size": 18}
        dim_style = {"font_size": 16}

        self._window = ui.Window(
            "Action State",
            width=620,
            height=455,
            position_x=16,
            position_y=64,
            dockPreference=ui.DockPreference.DISABLED,
            flags=ui.WINDOW_FLAGS_NO_SCROLLBAR | ui.WINDOW_FLAGS_NO_RESIZE,
        )
        self._window.visible = True
        self._window.undock()
        with self._window.frame:
            with ui.VStack(spacing=7):
                self._title = ui.Label("Action: ...", height=30, style=title_style)
                self._kind = ui.Label("Kind: ...", height=25, style=label_style)
                self._phase = ui.Label("Phase: ...", height=25, style=label_style)
                self._target_code = ui.Label("Target: ...", height=25, style=label_style)
                self._target_kind = ui.Label("Target kind: ...", height=25, style=label_style)
                self._eui = ui.Label("EUI: ...", height=23, style=dim_style)
                self._source = ui.Label("Source: ...", height=22, style=dim_style)
                self._vision = ui.Label("Vision: ...", height=22, style=dim_style)
                self._audio = ui.Label("Audio: ...", height=22, style=dim_style)
                self._asr = ui.Label("ASR: ...", height=22, style=dim_style)
                self._touch = ui.Label("Touch: ...", height=22, style=dim_style)
                self._events = ui.Label("Events: ...", height=22, style=dim_style)
        print("[sim] Action State panel created (ASCII HUD)")

    def update(self, playing_code, kind_cn, phase_cn, played_seconds,
               target_code, target_kind_cn, decision):
        self._title.text = f"Action: {action_label_ascii(playing_code)}"
        self._kind.text = f"Kind: {kind_ascii(kind_cn)}"
        self._phase.text = f"Phase: {phase_ascii(phase_cn)}    phase_time: {played_seconds:.1f}s"
        if target_code != playing_code:
            self._target_code.text = f"Target: {action_label_ascii(target_code)}"
            self._target_kind.text = f"Target kind: {kind_ascii(target_kind_cn)}"
        else:
            self._target_code.text = "Target: same as current"
            self._target_kind.text = f"Target kind: {kind_ascii(target_kind_cn)}"
        if decision is not None:
            self._eui.text = (f"EUI: M={decision.get('M', '?')}   "
                              f"E={decision.get('E', 0):.1f}({decision.get('E_bit', 0)})   "
                              f"U={decision.get('U', 0):.1f}({decision.get('U_bit', 0)})   "
                              f"I={decision.get('I', 0):.1f}({decision.get('I_bit', 0)})")
        else:
            self._eui.text = "Mode: fixed_code"
        debug = decision.get("debug", {}) if decision is not None else {}
        if not isinstance(debug, dict):
            debug = {}
        self._source.text = f"Source: {_short_ascii(debug.get('source'), 48)}"
        self._vision.text = f"Vision: {_short_ascii(debug.get('vision'), 86)}"
        self._audio.text = f"Audio: {_short_ascii(debug.get('audio'), 86)}"
        asr = debug.get("asr") if isinstance(debug.get("asr"), dict) else {}
        asr_text_len = asr.get("text_len", 0) if asr else 0
        asr_text = _short_ascii(asr.get("text", ""), 54) if asr else ""
        self._asr.text = f"ASR: len={asr_text_len} text={asr_text}"
        self._touch.text = f"Touch: {_short_ascii(debug.get('touch'), 86)}"
        self._events.text = f"Events: {_short_ascii(debug.get('events'), 86)}"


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


def main():
    usd_path = args_cli.usd or DEFAULT_USD
    if not os.path.exists(usd_path):
        raise FileNotFoundError(
            f"找不到USD: {usd_path}\n先运行: python sim/prepare_urdf.py 和 sim/convert_to_usd.sh")

    sim_cfg = sim_utils.SimulationCfg(dt=PHYSICS_DT, device=args_cli.device)
    sim = sim_utils.SimulationContext(sim_cfg)
    sim.set_camera_view(eye=(0.7, 0.7, 0.45), target=(0.0, 0.0, 0.2))

    robot = build_scene(usd_path)
    sim.reset()

    # 关节顺序映射：Isaac内部顺序 -> 我们的JOINT_NAMES顺序
    isaac_joint_names = robot.joint_names
    print(f"[sim] Isaac关节顺序: {isaac_joint_names}")
    index_map = [isaac_joint_names.index(name) for name in JOINT_NAMES]

    motion_lib = ActionMotionLibrary()
    reader = DecisionReader()
    if args_cli.fixed_code:
        print(f"[sim] 固定动作码模式: {args_cli.fixed_code}")
    else:
        print(f"[sim] 监听命令文件: {os.path.abspath(DECISION_STATE_PATH)}")

    info_panel = None if args_cli.headless else ActionInfoPanel()
    keyboard_touch_bridge = None
    if not args_cli.headless and SIM_KEYBOARD_TOUCH_ENABLED:
        touch_writer = SimTouchStateWriter(DLINE_STATE_PATH, KEYBOARD_TOUCH_HOLD_SECONDS)
        keyboard_touch_bridge = IsaacKeyboardTouchBridge(touch_writer)
        print(f"[sim-touch] writing touch state to: {os.path.abspath(DLINE_STATE_PATH)}", flush=True)

    joint_targets_isaac = torch.zeros((1, len(isaac_joint_names)), device=sim.device)

    sim_time = 0.0
    step_count = 0
    last_code = None
    last_playing_code = None
    last_playing_phase = None
    phase_since = 0.0
    last_report_time = 0.0
    decision = None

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

            if code != last_code:
                print(f"[sim] t={sim_time:7.2f}s  动作切换 -> {code} {action_name_of(code)}")
                last_code = code

            targets = motion_lib.get_targets(code, sim_time)  # (7,) JOINT_NAMES顺序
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
                )

        robot.set_joint_position_target(joint_targets_isaac)
        robot.write_data_to_sim()
        # headless下跳过渲染：sim.step()默认每步都走RTX渲染管线，无头冒烟测试用不上，
        # 不跳过的话每步会慢一个数量级以上
        sim.step(render=not args_cli.headless)
        robot.update(PHYSICS_DT)

        sim_time += PHYSICS_DT
        step_count += 1

        # 每5秒报告一次跟踪误差（验证PD参数是否合理）
        if sim_time - last_report_time >= 5.0:
            last_report_time = sim_time
            pos = robot.data.joint_pos[0]
            err = (joint_targets_isaac[0] - pos).abs().max().item()
            print(f"[sim] t={sim_time:7.2f}s  当前动作={last_code}  最大跟踪误差={np.rad2deg(err):.2f}度")

        if args_cli.max_steps > 0 and step_count >= args_cli.max_steps:
            pos = robot.data.joint_pos[0]
            err = (joint_targets_isaac[0] - pos).abs().max().item()
            print(f"[sim] 冒烟测试完成: {step_count}步  最终最大跟踪误差={np.rad2deg(err):.2f}度")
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
