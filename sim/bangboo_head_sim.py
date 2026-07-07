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
    - 动作切换的0.4s余弦混合在动作库层做（见action_motion_library.py），
      PD层的动力学滞后会在此之上再叠加一点自然的"跟不上"，这正是想观察的表现。
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from isaaclab.app import AppLauncher  # noqa: E402

parser = argparse.ArgumentParser(description="邦布头部动作表现仿真")
parser.add_argument("--max_steps", type=int, default=0, help=">0时跑固定步数后退出(冒烟测试用)")
parser.add_argument("--fixed_code", type=str, default=None,
                    help="固定播放的动作码(不读命令文件)，如 M2U1I1E1 / SAFETY_OVERRIDE")
parser.add_argument("--usd", type=str, default=None, help="USD文件路径(默认用sim/assets下转换产物)")
AppLauncher.add_app_launcher_args(parser)
args_cli = parser.parse_args()

app_launcher = AppLauncher(args_cli)
simulation_app = app_launcher.app

# ---------- AppLauncher之后才能import的部分 ----------
import numpy as np  # noqa: E402
import torch  # noqa: E402

import isaaclab.sim as sim_utils  # noqa: E402
from isaaclab.assets import Articulation, ArticulationCfg  # noqa: E402
from isaaclab.actuators import ImplicitActuatorCfg  # noqa: E402

from sim.bvh_motion import JOINT_NAMES  # noqa: E402
from sim.action_motion_library import ActionMotionLibrary  # noqa: E402
from sim.decision_command_io import DecisionReader, DECISION_STATE_PATH  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_USD = os.path.join(REPO_ROOT, "sim", "assets", "bangboo_head_ears", "usd", "bangboo_head_ears.usd")

# ---------- 执行器配置（跟踪偏软/偏硬改这里） ----------
NECK_STIFFNESS = 40.0
NECK_DAMPING = 2.0
NECK_EFFORT_LIMIT = 2.0     # 德晟串口舵机量级(约20kg·cm≈2N·m)，URDF里的0.8偏保守
EAR_STIFFNESS = 8.0
EAR_DAMPING = 0.4
EAR_EFFORT_LIMIT = 0.5      # 耳朵负载只有几克

PHYSICS_DT = 1.0 / 120.0
DECIMATION = 2              # 每2个物理步读一次命令/刷新一次目标(60Hz)


def build_scene(usd_path):
    robot_cfg = ArticulationCfg(
        prim_path="/World/BangbooHead",
        spawn=sim_utils.UsdFileCfg(usd_path=usd_path),
        init_state=ArticulationCfg.InitialStateCfg(
            pos=(0.0, 0.0, 0.25),
            joint_pos={name: 0.0 for name in JOINT_NAMES},
        ),
        actuators={
            "neck": ImplicitActuatorCfg(
                joint_names_expr=["base_pitch", "pitch_roll", "roll_yaw"],
                stiffness=NECK_STIFFNESS,
                damping=NECK_DAMPING,
                effort_limit_sim=NECK_EFFORT_LIMIT,
            ),
            "ears": ImplicitActuatorCfg(
                joint_names_expr=[".*Ear.*"],
                stiffness=EAR_STIFFNESS,
                damping=EAR_DAMPING,
                effort_limit_sim=EAR_EFFORT_LIMIT,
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

    joint_targets_isaac = torch.zeros((1, len(isaac_joint_names)), device=sim.device)

    sim_time = 0.0
    step_count = 0
    last_code = None
    last_report_time = 0.0

    while simulation_app.is_running():
        if step_count % DECIMATION == 0:
            if args_cli.fixed_code:
                code, name = args_cli.fixed_code, ""
            else:
                decision = reader.read()
                code, name = decision["action_code"], decision.get("action_name", "")

            if code != last_code:
                print(f"[sim] t={sim_time:7.2f}s  动作切换 -> {code} {name}")
                last_code = code

            targets = motion_lib.get_targets(code, sim_time)  # (7,) JOINT_NAMES顺序
            for our_idx, isaac_idx in enumerate(index_map):
                joint_targets_isaac[0, isaac_idx] = float(targets[our_idx])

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

    simulation_app.close()


if __name__ == "__main__":
    main()
