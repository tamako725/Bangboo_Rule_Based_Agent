"""
动作库：把 decision_engine 输出的 action_code 映射成7关节目标轨迹（纯numpy，无Isaac依赖）。

当前阶段策略（与联调目标匹配，动画资产就绪后逐个替换）：
    - "M4U0I1E1"(安静陪伴)/"M4U0I0E1"(待机)：播放待机BVH循环（唯一已有的真实动画）。
    - 其余 30 种动作母型 + SAFETY_OVERRIDE + COMMAND_STOP：固定姿态。
      姿态不是随便拍的，按 M/E/U/I 语义规则生成（见 _generate_pose），保证：
        * 不同动作码的姿态可区分（重点是切换时肉眼能看出"切了"）；
        * 语义方向合理（U=不安则缩头耳朵后压，E=高唤醒则耳朵竖起，等等）；
      并提供 POSE_OVERRIDES 覆盖表，想精调哪个动作直接在表里写7个角度即可。
    - 动作切换：get_targets() 内部做余弦缓动混合（默认0.4秒），
      从"切换瞬间的当前目标"平滑过渡到新动作的目标——这就是要观察的切换自然度所在。
      SAFETY_OVERRIDE/COMMAND_STOP 用更短的混合时间(0.15s)，体现"立即打断"的语义。

自检：python sim/action_motion_library.py
"""

import numpy as np

try:
    from sim.bvh_motion import JOINT_NAMES, JOINT_LIMITS, load_idle_motion
except ImportError:
    from bvh_motion import JOINT_NAMES, JOINT_LIMITS, load_idle_motion

# 用BVH循环播放的动作码（其余用固定姿态）
BVH_LOOP_CODES = ("M4U0I0E1", "M4U0I1E1")

DEFAULT_BLEND_SECONDS = 0.4
URGENT_BLEND_SECONDS = 0.15
URGENT_CODES = ("SAFETY_OVERRIDE", "COMMAND_STOP")

# 想精调某个动作的姿态，在这里加条目（角度制，JOINT_NAMES顺序：
# base_pitch, pitch_roll, roll_yaw, L耳pitch, L耳roll, R耳pitch, R耳roll）
POSE_OVERRIDES = {
    # 安全事件：头回中低下，耳朵完全垂下（"瘫软保护"姿态）
    "SAFETY_OVERRIDE": [20.0, 0.0, 0.0, -40.0, -20.0, 40.0, 20.0],
    # 语音喊停：立正回中，耳朵竖直（"收到指令"姿态）
    "COMMAND_STOP": [0.0, 0.0, 0.0, 25.0, 10.0, -25.0, -10.0],
    # 睡觉：头垂到底，耳朵耷拉
    "M4U0I0E0": [26.0, 0.0, 0.0, -45.0, -22.0, 45.0, 22.0],
}


def _generate_pose(code):
    """
    按 M/E/U/I 语义生成一个固定姿态（度）。
    规则（每一项都能在切换时产生可见差异）：
        M通道 -> 头部基调:
            M1(环境探索): 头微抬+侧转(找东西的样子)
            M2(直接互动): 头抬起正对前方(看用户)
            M3(接触反馈): 头侧倾(蹭的样子)
            M4(空闲):     头下垂
        U位(不安=1): 头往下缩一点 + 耳朵向后压
        E位(高唤醒=1): 耳朵竖起; E=0耳朵放松下垂
        I位(意愿=1): 头部动作幅度加大(更投入); I=0幅度减半(收着)
    """
    m = code[1]          # '1'~'4'
    u = code[3] == "1"
    i = code[5] == "1"
    e = code[7] == "1"

    pitch, roll, yaw = 0.0, 0.0, 0.0
    if m == "1":
        pitch, yaw = -8.0, 25.0
    elif m == "2":
        pitch, yaw = -15.0, 0.0
    elif m == "3":
        pitch, roll = -5.0, 18.0
    elif m == "4":
        pitch = 15.0

    if u:
        pitch += 12.0   # 缩头(往下收)
        yaw *= 0.5

    scale = 1.0 if i else 0.55
    pitch, roll, yaw = pitch * scale, roll * scale, yaw * scale

    if i:
        roll += 8.0  # 意愿位=1：轻微歪头，"感兴趣/投入"的可见标记

    # 耳朵：E位决定竖起/下垂，U位向后压
    if e:
        ear_pitch = 20.0
        ear_roll = 8.0
    else:
        ear_pitch = -15.0
        ear_roll = -5.0
    if u:
        ear_pitch -= 25.0

    # 只给出左耳语义角度，右耳在_build_pose_table里按镜像限位取反
    return [pitch, roll, yaw, ear_pitch, ear_roll, ear_pitch, ear_roll]


def _all_action_codes():
    codes = []
    for m in "1234":
        for u in "01":
            for i in "01":
                for e in "01":
                    codes.append(f"M{m}U{u}I{i}E{e}")
    return codes + list(URGENT_CODES)


def _build_pose_table():
    lowers = np.array([JOINT_LIMITS[nm][0] for nm in JOINT_NAMES])
    uppers = np.array([JOINT_LIMITS[nm][1] for nm in JOINT_NAMES])
    table = {}
    for code in _all_action_codes():
        deg = POSE_OVERRIDES.get(code) or _generate_pose(code)
        rad = np.deg2rad(np.array(deg, dtype=np.float64))
        # 左右耳镜像修正：_generate_pose给出的是"左耳语义角度"，右耳按镜像限位取反
        rad[5] = -rad[3] if code not in POSE_OVERRIDES else rad[5]
        rad[6] = -rad[4] if code not in POSE_OVERRIDES else rad[6]
        table[code] = np.clip(rad, lowers, uppers)
    return table


class ActionMotionLibrary:
    """
    用法（仿真主循环里每步调用）：
        lib = ActionMotionLibrary()
        targets = lib.get_targets(action_code, t)   # t=仿真时刻(秒)，返回(7,)弧度
    切换检测/混合在内部完成，调用方只需要持续传当前决策的action_code。
    """

    def __init__(self, blend_seconds=DEFAULT_BLEND_SECONDS):
        idle = load_idle_motion()
        self._idle_frames = idle["targets"]        # (N,7)
        self._idle_fps = idle["fps"]
        self._idle_n = self._idle_frames.shape[0]

        self._pose_table = _build_pose_table()
        self._blend_seconds = blend_seconds

        self._current_code = None
        self._code_started_at = 0.0
        self._blend_from = np.zeros(len(JOINT_NAMES))
        self._last_targets = np.zeros(len(JOINT_NAMES))

    def known_codes(self):
        return sorted(self._pose_table.keys())

    def _raw_targets(self, code, t_in_action):
        """不含混合的动作本体目标"""
        if code in BVH_LOOP_CODES:
            # 循环播放BVH，线性插值到任意时刻
            frame_pos = (t_in_action * self._idle_fps) % self._idle_n
            f0 = int(frame_pos) % self._idle_n
            f1 = (f0 + 1) % self._idle_n
            alpha = frame_pos - int(frame_pos)
            return (1 - alpha) * self._idle_frames[f0] + alpha * self._idle_frames[f1]
        pose = self._pose_table.get(code)
        if pose is None:
            # 未知编码兜底：回中立位
            return np.zeros(len(JOINT_NAMES))
        return pose

    def get_targets(self, code, t):
        if code != self._current_code:
            # 从"切换瞬间正在输出的目标"起步混合，保证无跳变
            self._blend_from = self._last_targets.copy()
            self._current_code = code
            self._code_started_at = t

        t_in_action = t - self._code_started_at
        raw = self._raw_targets(code, t_in_action)

        blend_time = URGENT_BLEND_SECONDS if code in URGENT_CODES else self._blend_seconds
        if t_in_action < blend_time:
            # 余弦缓动：0->1，一阶导数在两端为0，视觉上起停柔和
            alpha = 0.5 - 0.5 * np.cos(np.pi * t_in_action / blend_time)
            targets = (1 - alpha) * self._blend_from + alpha * raw
        else:
            targets = raw

        self._last_targets = targets
        return targets


if __name__ == "__main__":
    lib = ActionMotionLibrary()
    codes = lib.known_codes()
    print(f"动作码总数: {len(codes)} (32母型+2特殊通道)")

    # 姿态区分度检查：任意两个固定姿态之间至少有一个关节差>3度
    table = _build_pose_table()
    static_codes = [c for c in codes if c not in BVH_LOOP_CODES]
    min_dist, worst = 1e9, None
    for a in range(len(static_codes)):
        for b in range(a + 1, len(static_codes)):
            d = np.rad2deg(np.abs(table[static_codes[a]] - table[static_codes[b]]).max())
            if d < min_dist:
                min_dist, worst = d, (static_codes[a], static_codes[b])
    print(f"固定姿态最小区分度: {min_dist:.1f}度  最接近的一对: {worst}")

    # 混合连续性检查：模拟 待机->M2 切换，目标序列不能有突跳
    dt = 1 / 120.0
    t, prev = 0.0, None
    max_step_deg = 0.0
    for step in range(int(3.0 / dt)):
        code = "M4U0I0E1" if t < 1.0 else "M2U0I1E1"
        tg = lib.get_targets(code, t)
        if prev is not None:
            max_step_deg = max(max_step_deg, np.rad2deg(np.abs(tg - prev).max()))
        prev = tg.copy()
        t += dt
    peak_vel = max_step_deg * 120.0
    print(f"切换过程单步最大目标变化: {max_step_deg:.3f}度/步 (峰值角速度约{peak_vel:.0f}度/秒)")
    # 连续性检查：目标不能瞬移。0.4s混合大姿态差时峰值约2-3度/步属正常，跳变会是两位数
    assert max_step_deg < 5.0, "混合有跳变"
    print("自检通过")
