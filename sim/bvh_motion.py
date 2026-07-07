"""
BVH -> 机器人关节目标 转换模块（纯numpy，不依赖Isaac，可单独运行自检）。

输入：Blender导出的BVH（默认约定 +Y forward, +Z up）。
输出：按 JOINT_NAMES 顺序排列的关节目标序列 (frames, 7)，弧度，已裁剪到URDF限位。

坐标转换沿用本机之前在旧3自由度脖子上视觉验证过的一套参数：
    1. Blender->Isaac 基变换 C = [[0,1,0],[-1,0,0],[0,0,1]]，R_isaac = C @ R_blender @ C.T
    2. 相对参考帧(第0帧)：R_rel = R_frame_isaac @ R_ref_isaac^T
    3. 额外绕Isaac Z轴+90度共轭：R_rot = Rz(+90) @ R_rel @ Rz(-90)
    4. 取旋转向量的 X/Y/Z 分量作为 roll/pitch/yaw
    5. 脖子符号映射：base_pitch <- -pitch, pitch_roll <- -roll, roll_yaw <- +yaw

耳朵映射(本仓库新增，`邦布脑袋待机动画.bvh`里 Bone.002/Bone.003 是左右耳骨骼，
各自还有一个带旋转通道的 *_end 子骨骼，两级旋转先合成再转换)：
    ear_pitch <- EAR_PITCH_SIGN * pitch分量, ear_roll <- EAR_ROLL_SIGN * roll分量
    符号常量在下方配置区，如果仿真里耳朵动向反了，直接改常量即可，不用动逻辑。

自检：python sim/bvh_motion.py   （打印各关节的运动范围，应无NaN且在限位内）
"""

import os
import re

import numpy as np

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_BVH = os.path.join(REPO_ROOT, "Bangboo_Head-main", "assets", "motion", "邦布脑袋待机动画.bvh")

# 全部下游代码统一使用这个关节顺序（与URDF关节名一致）
JOINT_NAMES = [
    "base_pitch",
    "pitch_roll",
    "roll_yaw",
    "LeftEarPitch_yaw",
    "LeftEarPitch_LeftEarRoll",
    "RightEarPitch_yaw",
    "RightEarRoll_RightEarPitch",
]

# URDF限位 (lower, upper)，与 bangboo_head_ears.urdf 保持一致
JOINT_LIMITS = {
    "base_pitch": (-0.52, 0.785),
    "pitch_roll": (-0.52, 0.52),
    "roll_yaw": (-0.785, 0.785),
    "LeftEarPitch_yaw": (-0.87, 0.61),
    "LeftEarPitch_LeftEarRoll": (-0.43, 1.22),
    "RightEarPitch_yaw": (-0.61, 0.87),
    "RightEarRoll_RightEarPitch": (-1.22, 0.43),
}

# ---------- 已验证的脖子映射参数 ----------
NECK_MOTION_Z_ROTATION_DEG = 90.0
NECK_PITCH_SIGN = -1.0
NECK_ROLL_SIGN = -1.0
NECK_YAW_SIGN = 1.0

# ---------- 耳朵映射参数（未经视觉标定的初值，方向反了改这里） ----------
# 左右耳的URDF关节轴是镜像装配的(限位也是镜像的)，所以左右符号分开配。
# 初值依据：URDF限位镜像关系 + BVH数据对称性反推，让两只耳朵的运动都落在限位内。
LEFT_EAR_BONE = "Bone.002"
RIGHT_EAR_BONE = "Bone.003"
LEFT_EAR_PITCH_SIGN = -1.0
LEFT_EAR_ROLL_SIGN = 1.0
RIGHT_EAR_PITCH_SIGN = -1.0
RIGHT_EAR_ROLL_SIGN = -1.0
# BVH里耳朵待机摆动幅度可按需放大，让表现更明显（1.0=原始幅度）
EAR_AMPLITUDE_SCALE = 1.0
NECK_AMPLITUDE_SCALE = 1.0

_C = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])


def _rot_x(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def _rot_y(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _rot_z(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


_ROT_FUNCS = {"Xrotation": _rot_x, "Yrotation": _rot_y, "Zrotation": _rot_z}


def _rotvec_from_matrix(R):
    """旋转矩阵 -> 旋转向量(axis*angle)，小角度安全"""
    cos_angle = np.clip((np.trace(R) - 1.0) / 2.0, -1.0, 1.0)
    angle = np.arccos(cos_angle)
    if angle < 1e-9:
        return np.zeros(3)
    axis = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    norm = np.linalg.norm(axis)
    if norm < 1e-12:
        # 180度附近的退化情况，取对角线方案
        diag = np.clip((np.diag(R) + 1.0) / 2.0, 0.0, 1.0)
        axis = np.sqrt(diag)
        return axis / max(np.linalg.norm(axis), 1e-12) * angle
    return axis / norm * angle


class _BvhJoint:
    def __init__(self, name):
        self.name = name
        self.channels = []       # 通道名列表，按文件顺序
        self.channel_offset = 0  # 在每帧数据里的起始下标
        self.children = []
        self.parent = None


def _parse_bvh(path):
    """极简BVH解析：返回 (joints字典, frames数组(N,通道总数), frame_time)"""
    with open(path, encoding="utf-8", errors="replace") as f:
        tokens = f.read().split()

    joints = {}
    stack = []
    channel_count = 0
    i = 0
    frames = None
    frame_time = 1.0 / 30.0

    while i < len(tokens):
        tok = tokens[i]
        if tok in ("ROOT", "JOINT"):
            joint = _BvhJoint(tokens[i + 1])
            if stack:
                joint.parent = stack[-1]
                stack[-1].children.append(joint)
            joints[joint.name] = joint
            stack.append(joint)
            i += 2
        elif tok == "End":
            stack.append(_BvhJoint(stack[-1].name + "__EndSite"))
            i += 2
        elif tok == "CHANNELS":
            n = int(tokens[i + 1])
            joint = stack[-1]
            joint.channels = tokens[i + 2 : i + 2 + n]
            joint.channel_offset = channel_count
            channel_count += n
            i += 2 + n
        elif tok == "}":
            stack.pop()
            i += 1
        elif tok == "Frames:":
            n_frames = int(tokens[i + 1])
            i += 2
        elif tok == "Frame" and tokens[i + 1] == "Time:":
            frame_time = float(tokens[i + 2])
            i += 3
            data = np.array([float(t) for t in tokens[i:]], dtype=np.float64)
            frames = data.reshape(n_frames, channel_count)
            break
        else:
            i += 1

    return joints, frames, frame_time


def _local_rotation(joint, frame_values):
    """按BVH通道顺序合成该关节这一帧的局部旋转矩阵（旋转按通道出现顺序依次右乘）"""
    R = np.eye(3)
    for k, ch in enumerate(joint.channels):
        if ch.endswith("rotation"):
            angle = np.deg2rad(frame_values[joint.channel_offset + k])
            R = R @ _ROT_FUNCS[ch](angle)
    return R


def _chain_rotation(joint, frame_values, joints):
    """该关节及其所有带旋转通道的后代(单链)合成的旋转（耳朵是 joint -> *_end 两级）"""
    R = _local_rotation(joint, frame_values)
    child = joint.children[0] if joint.children else None
    while child is not None:
        if child.channels:
            R = R @ _local_rotation(child, frame_values)
        child = child.children[0] if child.children else None
    return R


def _to_isaac_components(R_frame, R_ref, z_rotation_deg=NECK_MOTION_Z_ROTATION_DEG):
    """Blender局部旋转 -> Isaac相对旋转 -> (roll, pitch, yaw)分量"""
    Ri_frame = _C @ R_frame @ _C.T
    Ri_ref = _C @ R_ref @ _C.T
    R_rel = Ri_frame @ Ri_ref.T
    Rz = _rot_z(np.deg2rad(z_rotation_deg))
    R_rot = Rz @ R_rel @ Rz.T
    vec = _rotvec_from_matrix(R_rot)
    return vec[0], vec[1], vec[2]  # roll(X), pitch(Y), yaw(Z)


def load_idle_motion(path=DEFAULT_BVH):
    """
    读取待机BVH，返回 dict:
        targets: (frames, 7) 关节目标(弧度，JOINT_NAMES顺序，已裁剪限位)
        fps: 帧率
        duration: 单次循环时长(秒)
    """
    joints, frames, frame_time = _parse_bvh(path)

    root_name = next(name for name, j in joints.items() if j.parent is None)
    root = joints[root_name]
    left_ear = joints.get(LEFT_EAR_BONE)
    right_ear = joints.get(RIGHT_EAR_BONE)

    n = frames.shape[0]
    targets = np.zeros((n, len(JOINT_NAMES)))

    ref_root = _local_rotation(root, frames[0])
    ref_left = _chain_rotation(left_ear, frames[0], joints) if left_ear else None
    ref_right = _chain_rotation(right_ear, frames[0], joints) if right_ear else None

    for f in range(n):
        # 脖子：验证过的映射
        roll, pitch, yaw = _to_isaac_components(_local_rotation(root, frames[f]), ref_root)
        targets[f, 0] = NECK_PITCH_SIGN * pitch * NECK_AMPLITUDE_SCALE   # base_pitch
        targets[f, 1] = NECK_ROLL_SIGN * roll * NECK_AMPLITUDE_SCALE     # pitch_roll
        targets[f, 2] = NECK_YAW_SIGN * yaw * NECK_AMPLITUDE_SCALE       # roll_yaw

        if left_ear is not None:
            roll, pitch, _ = _to_isaac_components(_chain_rotation(left_ear, frames[f], joints), ref_left)
            targets[f, 3] = LEFT_EAR_PITCH_SIGN * pitch * EAR_AMPLITUDE_SCALE  # LeftEarPitch_yaw
            targets[f, 4] = LEFT_EAR_ROLL_SIGN * roll * EAR_AMPLITUDE_SCALE    # LeftEarPitch_LeftEarRoll
        if right_ear is not None:
            roll, pitch, _ = _to_isaac_components(_chain_rotation(right_ear, frames[f], joints), ref_right)
            targets[f, 5] = RIGHT_EAR_PITCH_SIGN * pitch * EAR_AMPLITUDE_SCALE  # RightEarPitch_yaw
            targets[f, 6] = RIGHT_EAR_ROLL_SIGN * roll * EAR_AMPLITUDE_SCALE    # RightEarRoll_RightEarPitch

    lowers = np.array([JOINT_LIMITS[name][0] for name in JOINT_NAMES])
    uppers = np.array([JOINT_LIMITS[name][1] for name in JOINT_NAMES])
    clipped = np.clip(targets, lowers, uppers)
    n_clipped_frames = int(np.any(clipped != targets, axis=1).sum())

    return {
        "targets": clipped,
        "fps": 1.0 / frame_time,
        "duration": n * frame_time,
        "clipped_frames": n_clipped_frames,
    }


if __name__ == "__main__":
    motion = load_idle_motion()
    t = motion["targets"]
    print(f"帧数: {t.shape[0]}  fps: {motion['fps']:.2f}  时长: {motion['duration']:.2f}s"
          f"  Clipped frames: {motion['clipped_frames']}")
    print(f"{'关节':<28}{'min(deg)':>10}{'max(deg)':>10}{'range(deg)':>12}")
    for i, name in enumerate(JOINT_NAMES):
        lo, hi = np.rad2deg(t[:, i].min()), np.rad2deg(t[:, i].max())
        print(f"{name:<28}{lo:>10.2f}{hi:>10.2f}{hi - lo:>12.2f}")
    assert not np.isnan(t).any(), "存在NaN"
    print("自检通过")
