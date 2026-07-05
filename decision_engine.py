"""
线路E - 基于规则的动作决策引擎（不用LLM，纯规则版）

输入：线路B的VisionState + 线路C的AudioState（+ 未来线路D的TouchState/SafetyState）
输出：M行为通道(M1-M4) + E/U/I连续值与离散位 + 最终动作编码(如"M2U0I1E1") + 动作中文名

三层设计：
    1. EUIEngine：E/U/I连续数值更新(目标值平滑追赶) + 事件型信号瞬时跳变 + 离散化迟滞
    2. MResolver：M1/M2/M4判断规则(M3依赖线路D触觉数据，暂未接入，恒不触发)
    3. ActionSelector：把M+EUI位组合成最终动作编码，带切换确认延迟+最短播放时长+优先级打断

当前已知限制：
    - M3(接触反馈)恒不触发，等线路D的touch_state接入后补上
    - speech_directed_to_robot 还是C线占位实现，M2判断里用keyword+gesture做强信号，
      speech_detected+eye_contact做弱信号顶替，等C线做好这个字段后应该替换掉弱信号判断
    - 安全反射层(safety_state)是占位参数，等线路D接入后补上真实触发逻辑
"""

import time
import random


# ========== 配置常量 ==========

# EUI基线（无输入时的静息值）
E_BASELINE, U_BASELINE, I_BASELINE = 35.0, 15.0, 40.0

# 持续信号追赶速度(base分量)：E/U/I分别独立，且上升/下降也分别独立，一共6个参数。
# 现在全部先给一样的初始值(跟之前统一的EUI_PURSUIT_ALPHA相同)，
# 后续根据实际测试效果，各维度、各方向都可以单独调，互不影响。
E_PURSUIT_RISE_ALPHA = 0.0075
E_PURSUIT_FALL_ALPHA = 0.0075
U_PURSUIT_RISE_ALPHA = 0.0075
U_PURSUIT_FALL_ALPHA = 0.0075
I_PURSUIT_RISE_ALPHA = 0.0075
I_PURSUIT_FALL_ALPHA = 0.0075

# 事件跳变后的回落速度(excess分量)：E/U/I分别独立，一共3个参数。
# 同样先给一样的初始值(跟之前统一的EUI_EVENT_DECAY_ALPHA相同)。
E_EVENT_DECAY_ALPHA = 0.15
U_EVENT_DECAY_ALPHA = 0.15
I_EVENT_DECAY_ALPHA = 0.15

# 离散化(0/1)的双阈值迟滞，E/U/I分别独立，一共6个参数(3个上升阈值+3个下降阈值)。
# 现在先给一样的初始值(55/45)，后续可以按各维度实际情况分别调，比如I比较容易触发，
# 想让它更"迟钝"一点，就把I的上升阈值调高、下降阈值调低，跟E/U互不影响。
E_HYSTERESIS_UP = 55.0
E_HYSTERESIS_DOWN = 45.0
U_HYSTERESIS_UP = 55.0
U_HYSTERESIS_DOWN = 45.0
I_HYSTERESIS_UP = 55.0
I_HYSTERESIS_DOWN = 45.0

# 事件型信号(只在触发的那一帧为True)对当前值的瞬时跳变幅度，跳完之后靠事件回落速度自然回落
LOUD_NOISE_U_BUMP = 30.0
KEYWORD_I_BUMP = 20.0
GESTURE_I_BUMP = 15.0

# 动作切换保护参数
ACTION_SWITCH_CONFIRM_SECONDS = 0.6   # 同/低优先级动作，duration播完之后，新状态还要再稳定这么久才确认切换
                                       # (在“动作播完”这个大门槛之上，再加一道小防抖，避免刚播完那一刻
                                       #  恰好赶上噪声帧，防止误切)

# 每个动作的执行时长(秒)。现在全部是占位值3秒，后续动画师给出真实时长后，
# 直接改这个字典里对应的数字就行，不用动其他任何代码。
# 同优先级/更低优先级的候选动作，必须等当前动作的这个时长播完，才有资格被切换；
# 更高优先级(比如安全反射层)可以无视这个时长立即打断，见ActionSelector.update()。
ACTION_DURATIONS = {
    "M1U0I0E0": 3.0,  # 低能主动环境确认
    "M1U0I0E1": 3.0,  # 主动发现感
    "M1U0I1E0": 3.0,  # 温和找人
    "M1U0I1E1": 3.0,  # 主动邀请关注
    "M1U1I0E0": 3.0,  # 谨慎环境确认
    "M1U1I0E1": 3.0,  # 紧张确认来源
    "M1U1I1E0": 3.0,  # 害羞偷看
    "M1U1I1E1": 3.0,  # 害羞主动发起
    "M2U0I0E0": 3.0,  # 低强度接收
    "M2U0I0E1": 3.0,  # 短促确认
    "M2U0I1E0": 3.0,  # 温柔回应
    "M2U0I1E1": 3.0,  # 积极回应
    "M2U1I0E0": 3.0,  # 谨慎环境确认
    "M2U1I0E1": 3.0,  # 紧张确认来源
    "M2U1I1E0": 3.0,  # 谨慎但想回应
    "M2U1I1E1": 3.0,  # 被cue到的慌张害羞
    "M3U0I0E0": 3.0,  # 接受触碰
    "M3U0I0E1": 3.0,  # 被碰确认
    "M3U0I1E0": 3.0,  # 抚摸融化
    "M3U0I1E1": 3.0,  # 享受互动
    "M3U1I0E0": 3.0,  # 不舒服收缩
    "M3U1I0E1": 3.0,  # 短促回避
    "M3U1I1E0": 3.0,  # 害羞接受
    "M3U1I1E1": 3.0,  # 慌张被摸
    "M4U0I0E0": 3.0,  # 睡觉
    "M4U0I0E1": 3.0,  # 待机
    "M4U0I1E0": 3.0,  # 半梦半醒
    "M4U0I1E1": 3.0,  # 安静陪伴
    "M4U1I0E0": 3.0,  # 厌倦休息
    "M4U1I0E1": 3.0,  # 不安待机
    "M4U1I1E0": 3.0,  # 装睡偷看
    "M4U1I1E1": 3.0,  # 犹豫陪伴
}
SAFETY_OVERRIDE_DURATION = 0.5   # 安全反射层不是"动画"，给个很短的最短锁定时间，
                                  # 只为避免安全信号本身闪烁导致跳变，不应该卡在这里太久
DEFAULT_ACTION_DURATION = 3.0    # 兜底默认值，理论上不会用到(32个动作都在表里)

# 优先级(数字越小优先级越高)，高优先级可以立即打断低优先级正在播的动作
PRIORITY = {
    "SAFETY_OVERRIDE": 0,
    "M3": 1,
    "M2": 2,
    "M1": 3,
    "M4": 4,
}

# ---------- M4空闲随机切换(展示功能) ----------
# 长时间没有任何输入时，EUI会自然收敛到M4U0I0E0(睡觉)并卡在那里不动(因为没有任何信号
# 再推动它变化)。这个机制专门用来打破这种"永远在睡觉"的状态：
# 一旦系统卡在睡觉状态超过一定循环次数，就开始按给定权重随机在"睡觉/待机/安静陪伴"
# 三者之间切换。每次选中一个动作后，用随机数决定"这个动作要完整循环几次才重新掷骰子"，
# 不是固定等多少秒——这样即使以后动画师给的真实时长跟现在的3秒占位值不一样，
# 等待时间会自动跟着按比例变化，不用手动重新计算。
# 一旦被M1/M2/M3/安全事件打断离开M4，这个机制的状态会重置，下次重新卡够循环次数才会再触发。
M4_IDLE_CYCLE_MIN_LOOPS = 15   # 重新掷骰子前，当前动作至少要完整循环这么多次(随机范围下限)
M4_IDLE_CYCLE_MAX_LOOPS = 25   # 随机范围上限
                                # (按3秒占位时长算，15-25次约等于45-75秒，落在"分钟级"区间；
                                #  等真实时长替换占位值后，实际等待秒数会自动按比例调整)
M4_IDLE_CYCLE_WEIGHTS = {
    "M4U0I0E0": 0.30,  # 睡觉
    "M4U0I0E1": 0.50,  # 待机
    "M4U0I1E1": 0.20,  # 安静陪伴
}

# 32种动作母型的中文名称(来自产品文档)
ACTION_NAMES = {
    "M1U0I0E0": "低能主动环境确认",
    "M1U0I0E1": "主动发现感",
    "M1U0I1E0": "温和找人",
    "M1U0I1E1": "主动邀请关注",
    "M1U1I0E0": "谨慎环境确认",
    "M1U1I0E1": "紧张确认来源",
    "M1U1I1E0": "害羞偷看",
    "M1U1I1E1": "害羞主动发起",
    "M2U0I0E0": "低强度接收",
    "M2U0I0E1": "短促确认",
    "M2U0I1E0": "温柔回应",
    "M2U0I1E1": "积极回应",
    "M2U1I0E0": "谨慎环境确认",
    "M2U1I0E1": "紧张确认来源",
    "M2U1I1E0": "谨慎但想回应",
    "M2U1I1E1": "被cue到的慌张害羞",
    "M3U0I0E0": "接受触碰",
    "M3U0I0E1": "被碰确认",
    "M3U0I1E0": "抚摸融化",
    "M3U0I1E1": "享受互动",
    "M3U1I0E0": "不舒服收缩",
    "M3U1I0E1": "短促回避",
    "M3U1I1E0": "害羞接受",
    "M3U1I1E1": "慌张被摸",
    "M4U0I0E0": "睡觉",
    "M4U0I0E1": "待机",
    "M4U0I1E0": "半梦半醒",
    "M4U0I1E1": "安静陪伴",
    "M4U1I0E0": "厌倦休息",
    "M4U1I0E1": "不安待机",
    "M4U1I1E0": "装睡偷看",
    "M4U1I1E1": "犹豫陪伴",
}


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def _pursue(current, target, rise_alpha, fall_alpha):
    """
    朝目标值追赶：目标比当前值高，用rise_alpha(上升速度)；
    目标比当前值低，用fall_alpha(下降速度)。两个方向速度可以不一样。
    """
    alpha = rise_alpha if target >= current else fall_alpha
    return current + (target - current) * alpha


def _emotion_delta(emotion):
    """
    情绪类别到(E增量, U增量)的映射，语音情绪(线路C)和表情识别(线路B)共用同一套逻辑，
    两个信号源各自独立调用，效果是叠加的(比如语音和表情都判断出高兴，会比只有一个更强)。

    设计依据：
    - happy/surprise：明显的高激活正面情绪，只推E，不推U
    - sad/neutral：低激活，E往下拉
    - angry：既是高激活(推E)，又带负面色彩(推U)——这个原本只在注释里提到过，
      之前的实现只处理了E那一半，这次一并补上U这一半
    - fear/disgust：这两个之前完全没被处理过(既不影响E也不影响U)，
      这次按"不安类情绪"补上，只推U，不推E
    - unknown/其他：不产生任何影响
    """
    if emotion in ("happy", "surprise"):
        return 15, 0
    if emotion in ("sad", "neutral"):
        return -10, 0
    if emotion == "angry":
        return 10, 15
    if emotion in ("fear", "disgust"):
        return 0, 20
    return 0, 0


def _duration_of(code):
    """查表得到某个动作编码的执行时长(秒)，SAFETY_OVERRIDE单独处理"""
    if code == "SAFETY_OVERRIDE":
        return SAFETY_OVERRIDE_DURATION
    return ACTION_DURATIONS.get(code, DEFAULT_ACTION_DURATION)


def _weighted_random_choice(weights_dict):
    codes = list(weights_dict.keys())
    weights = list(weights_dict.values())
    return random.choices(codes, weights=weights, k=1)[0]


def _to_bit(value, prev_bit, threshold_up, threshold_down):
    """双阈值迟滞离散化，避免数值在阈值附近来回抖动导致bit跟着抖"""
    if prev_bit == 0 and value >= threshold_up:
        return 1
    if prev_bit == 1 and value <= threshold_down:
        return 0
    return prev_bit


class EUIEngine:
    """
    E/U/I 连续数值引擎。
    最终数值 = base分量 + excess分量，两者各自独立，速度可以分别调，
    且E/U/I三个维度、上升/下降两个方向，全部是独立参数(现在先给一样的初始值，后续分别调)：
    - base分量：朝目标值(target)追赶，速度由 E/U/I_PURSUIT_RISE_ALPHA(上升) 和
      E/U/I_PURSUIT_FALL_ALPHA(下降) 分别控制，管"整体氛围"变化快慢
      (比如有没有人在场、离得远近这类持续信号)。
    - excess分量：事件跳变(比如巨响)时，多出来的部分记在这里，朝0单独衰减，
      速度由 E/U/I_EVENT_DECAY_ALPHA 分别控制，管"一次性刺激的余韵持续多久"。
    一共9个独立速度参数(3维度 × 上升/下降/事件回落)，互不干扰，
    可以配出"整体氛围变化很慢但被吓一下能很快平静"这类不对称效果。
    最后离散化成0/1，用双阈值迟滞防抖。
    """

    def __init__(self):
        self.E_base = float(E_BASELINE)
        self.U_base = float(U_BASELINE)
        self.I_base = float(I_BASELINE)
        self.E_excess = 0.0
        self.U_excess = 0.0
        self.I_excess = 0.0

        E0, U0, I0 = self._combined()
        self.E_bit = 1 if E0 >= E_HYSTERESIS_UP else 0
        self.U_bit = 1 if U0 >= U_HYSTERESIS_UP else 0
        self.I_bit = 1 if I0 >= I_HYSTERESIS_UP else 0

    def _combined(self):
        """base+excess合成后的当前值，仅在输出时clamp到0-100，不约束内部分量本身"""
        return (
            _clamp(self.E_base + self.E_excess, 0, 100),
            _clamp(self.U_base + self.U_excess, 0, 100),
            _clamp(self.I_base + self.I_excess, 0, 100),
        )

    def _compute_targets(self, vision_state, audio_state):
        target_E, target_U, target_I = float(E_BASELINE), float(U_BASELINE), float(I_BASELINE)

        # --- I：社交互动兴趣 ---
        if vision_state.get("primary_user_detected"):
            target_I += 20
        if vision_state.get("eye_contact"):
            target_I += 15
        if vision_state.get("distance_trend") == "approaching":
            target_I += 10

        # --- U：不安度 ---
        if vision_state.get("distance_level") == "too_close":
            target_U += 25
        if not vision_state.get("person_present"):
            target_U -= 10  # 独处没有社交压力，U应该更低而不是更高

        # --- E/U：情绪来源，语音情绪(线路C)和表情识别(线路B)各自独立贡献，效果叠加 ---
        speech_e_delta, speech_u_delta = _emotion_delta(audio_state.get("speech_emotion"))
        face_e_delta, face_u_delta = _emotion_delta(vision_state.get("face_emotion"))
        target_E += speech_e_delta + face_e_delta
        target_U += speech_u_delta + face_u_delta

        return (
            _clamp(target_E, 0, 100),
            _clamp(target_U, 0, 100),
            _clamp(target_I, 0, 100),
        )

    def update(self, vision_state, audio_state, events):
        """
        vision_state: 线路B的VisionState
        audio_state: 线路C的AudioState
        events: dict，事件型信号，只在触发的那一帧为True，例如：
            {"loud_noise": bool, "keyword_just_detected": bool, "gesture_just_detected": bool}
        返回当前的E/U/I连续值和离散位
        """
        target_E, target_U, target_I = self._compute_targets(vision_state, audio_state)

        # 第一层：base分量朝目标值追赶，E/U/I分别用各自的上升/下降速度
        self.E_base = _pursue(self.E_base, target_E, E_PURSUIT_RISE_ALPHA, E_PURSUIT_FALL_ALPHA)
        self.U_base = _pursue(self.U_base, target_U, U_PURSUIT_RISE_ALPHA, U_PURSUIT_FALL_ALPHA)
        self.I_base = _pursue(self.I_base, target_I, I_PURSUIT_RISE_ALPHA, I_PURSUIT_FALL_ALPHA)

        # 第二层：excess分量朝0单独衰减，E/U/I分别用各自的事件回落速度
        self.E_excess += (0.0 - self.E_excess) * E_EVENT_DECAY_ALPHA
        self.U_excess += (0.0 - self.U_excess) * U_EVENT_DECAY_ALPHA
        self.I_excess += (0.0 - self.I_excess) * I_EVENT_DECAY_ALPHA

        # 第三层：事件型信号，直接加到excess分量上，不等衰减
        if events.get("loud_noise"):
            self.U_excess += LOUD_NOISE_U_BUMP
        if events.get("keyword_just_detected"):
            self.I_excess += KEYWORD_I_BUMP
        if events.get("gesture_just_detected"):
            self.I_excess += GESTURE_I_BUMP

        E, U, I = self._combined()

        # 第四层：离散化，双阈值迟滞
        self.E_bit = _to_bit(E, self.E_bit, E_HYSTERESIS_UP, E_HYSTERESIS_DOWN)
        self.U_bit = _to_bit(U, self.U_bit, U_HYSTERESIS_UP, U_HYSTERESIS_DOWN)
        self.I_bit = _to_bit(I, self.I_bit, I_HYSTERESIS_UP, I_HYSTERESIS_DOWN)

        return {
            "E": round(E, 1), "U": round(U, 1), "I": round(I, 1),
            "E_bit": self.E_bit, "U_bit": self.U_bit, "I_bit": self.I_bit,
        }


class MResolver:
    """
    M行为通道判断。
    优先级：SAFETY_OVERRIDE > M3(接触反馈) > M2(非接触反馈) > M1(主动注意) > M4(休息，默认兜底)
    M3依赖线路D的touch_state，暂未接入，恒不触发。
    """

    def __init__(self):
        self.prev_beat_detected = False

    def resolve(self, vision_state, audio_state, touch_state, safety_state, events):
        if safety_state and safety_state.get("is_triggered"):
            return "SAFETY_OVERRIDE"

        if touch_state and touch_state.get("touch_detected"):
            return "M3"

        if self._is_M2(vision_state, audio_state):
            return "M2"

        beat_detected = audio_state.get("beat_detected", False)
        beat_just_started = beat_detected and not self.prev_beat_detected
        self.prev_beat_detected = beat_detected

        has_target = (
            vision_state.get("primary_user_detected", False)
            or vision_state.get("distance_trend") == "approaching"
            or events.get("loud_noise", False)
            or beat_just_started
        )
        if has_target:
            return "M1"

        return "M4"

    def _is_M2(self, vision_state, audio_state):
        if not vision_state.get("primary_user_detected"):
            return False

        # 强信号：本身已经足够明确，不需要眼神接触佐证
        strong_cue = (
            audio_state.get("keyword", "none") != "none"
            or vision_state.get("gesture") in ("wave", "reach")
        )
        if strong_cue:
            return True

        # 弱信号：speech_detected本身不知道是不是在跟它说话
        # (speech_directed_to_robot还是C线占位实现)，需要eye_contact辅助佐证
        weak_cue = audio_state.get("speech_detected", False) and vision_state.get("eye_contact", False)
        return weak_cue


def build_action_code(m, eui_bits):
    """把 M + (E_bit,U_bit,I_bit) 拼成动作编码字符串，比如"M2U0I1E1" """
    if m == "SAFETY_OVERRIDE":
        return "SAFETY_OVERRIDE"
    return f"{m}U{eui_bits['U_bit']}I{eui_bits['I_bit']}E{eui_bits['E_bit']}"


class M4IdleCycler:
    """
    展示功能：避免机器人长时间卡在M4U0I0E0(睡觉)不动。

    长时间没有任何输入时，EUI会自然收敛到M4U0I0E0并停在那里(没有信号再推动它变化)。
    这个类专门监控这种情况：一旦"EUI位算出来的原始结果"持续是M4U0I0E0超过
    M4_IDLE_CYCLE_MIN_LOOPS个循环，就开始按M4_IDLE_CYCLE_WEIGHTS给定的权重，
    随机在"睡觉/待机/安静陪伴"三者间选一个，用它覆盖掉原本的EUI结果。

    每次选中一个动作后，用随机数(M4_IDLE_CYCLE_MIN_LOOPS到MAX_LOOPS之间)决定
    "这个动作要完整循环几次才重新掷骰子"，不是固定等多少秒——等待的实际秒数
    = 随机次数 × 这个动作自己的时长，动作时长变了(比如以后动画师给了真实数据)，
    等待时间会自动跟着按比例变化。

    只要系统离开M4(被M1/M2/M3/安全事件打断)，这里的计时和随机状态会整体重置，
    下次重新卡回睡觉状态并循环够次数，才会再次触发。

    注意：这里监控的是"EUI原始算出来的状态"，不是"当前实际播放的动作"——
    两者可能不一致，因为ActionSelector还要等动作播完才会真正切换过去，
    这里只关心"系统本该处于睡觉状态"这件事本身持续了多久循环，跟播放进度无关。
    """

    def __init__(self):
        self.sleep_since = None
        self.cycling_active = False
        self.cycle_started_at = None    # 当前选中的动作从什么时候开始算循环次数
        self.current_override_code = None
        self.loops_target = None        # 这一轮需要循环满几次才重新掷骰子(随机数，每次重掷后重新抽一次)

    def reset(self):
        self.sleep_since = None
        self.cycling_active = False
        self.cycle_started_at = None
        self.current_override_code = None
        self.loops_target = None

    def _reroll(self, now):
        self.current_override_code = _weighted_random_choice(M4_IDLE_CYCLE_WEIGHTS)
        self.cycle_started_at = now
        self.loops_target = random.randint(M4_IDLE_CYCLE_MIN_LOOPS, M4_IDLE_CYCLE_MAX_LOOPS)

    def update(self, m, natural_code, now):
        """
        m: 这一刻resolve出来的M
        natural_code: EUI位算出来的原始动作编码(还没被这里覆盖过)
        返回: 最终应该使用的动作编码(可能是原始的，也可能是随机覆盖后的)
        """
        if m != "M4":
            self.reset()
            return natural_code

        if not self.cycling_active:
            if natural_code != "M4U0I0E0":
                # 不在睡觉状态，正常走原始结果，睡觉计时清零
                self.sleep_since = None
                return natural_code

            # 在睡觉状态，开始/继续按"循环了几次"计时
            if self.sleep_since is None:
                self.sleep_since = now
            sleep_duration = _duration_of("M4U0I0E0")
            loops_elapsed = (now - self.sleep_since) / sleep_duration if sleep_duration > 0 else 0
            if loops_elapsed < M4_IDLE_CYCLE_MIN_LOOPS:
                return natural_code

            # 循环够次数了，正式进入随机切换模式，立刻掷第一次骰子
            self.cycling_active = True
            self._reroll(now)
            return self.current_override_code

        # 已经在随机模式中，检查当前选中动作是否已经循环满它自己的随机目标次数
        current_duration = _duration_of(self.current_override_code)
        loops_elapsed = (now - self.cycle_started_at) / current_duration if current_duration > 0 else 0
        if loops_elapsed >= self.loops_target:
            self._reroll(now)

        return self.current_override_code


class ActionSelector:
    """
    接收外部已经算好的目标动作编码(可能是EUI位算出来的，也可能是M4IdleCycler随机覆盖的)，
    做切换确认+循环边界保护，避免状态抖动/动画在循环播放中途被打断，
    同时允许高优先级立即打断低优先级。

    "循环边界保护"具体是：动作是循环播放的，同/低优先级的切换不能只是"过了一轮时长就行"——
    因为切换确认还需要额外等ACTION_SWITCH_CONFIRM_SECONDS，这段等待很可能落在
    第二轮循环播放到一半的位置，如果这时候真的切换，就把第二轮从中间打断了。
    所以真正切换的时机，必须是"已经完整播完了新一轮循环的那一刻"(循环次数发生进位的那一帧)，
    而不是"随便什么时候，只要已经过了至少一轮时长"。
    """

    def __init__(self):
        self.current_action_code = "M4U0I0E1"  # 默认待机
        self.action_started_at = 0.0
        self.pending_code = None
        self.pending_since = None
        self.last_completed_loops = 0  # 当前动作已经完整播完过几轮循环，用于检测"刚跨过一个循环边界"

    def _priority_of(self, code):
        m = "SAFETY_OVERRIDE" if code == "SAFETY_OVERRIDE" else code.split("U")[0]
        return PRIORITY.get(m, PRIORITY["M4"])

    def update(self, code, now):
        if code == self.current_action_code:
            self.pending_code = None
            return self._result(now)

        current_priority = self._priority_of(self.current_action_code)
        new_priority = self._priority_of(code)

        # 更高优先级立即打断，不受循环边界/确认延迟限制
        if new_priority < current_priority:
            self._commit(code, now)
            return self._result(now)

        # 记录/更新候选，判断是否已经稳定(防止候选本身在抖动)
        if self.pending_code != code:
            self.pending_code = code
            self.pending_since = now
        candidate_stable = (now - self.pending_since) >= ACTION_SWITCH_CONFIRM_SECONDS

        # 检测这一帧是不是"刚好跨过一个新的循环边界"：
        # 当前已经完整播完的循环次数(向下取整)比上一次检查时更多了，说明这一刻正好是循环刚播完的时机
        current_duration = _duration_of(self.current_action_code)
        elapsed = now - self.action_started_at
        completed_loops = int(elapsed // current_duration) if current_duration > 0 else 0
        just_crossed_boundary = completed_loops > self.last_completed_loops
        self.last_completed_loops = completed_loops

        # 只有"候选已经稳定" 且 "这一刻正好跨过循环边界"，才真正切换，
        # 保证任何一轮已经开始播放的循环都会被完整播完，不会中途被打断
        if candidate_stable and just_crossed_boundary:
            self._commit(code, now)

        return self._result(now)

    def _commit(self, code, now):
        self.current_action_code = code
        self.action_started_at = now
        self.pending_code = None
        self.pending_since = None
        self.last_completed_loops = 0  # 新动作从第0轮循环重新开始计数

    def _result(self, now):
        name = ACTION_NAMES.get(self.current_action_code, self.current_action_code)
        return {
            "action_code": self.current_action_code,
            "action_name": name,
            "duration_so_far": round(now - self.action_started_at, 2),
        }


class RuleBasedDecisionEngine:
    """
    整合入口：喂入线路B/C(未来D)的state，输出最终动作决策。
    每次线路B/C数据更新就调用一次update()，内部各层按自己的节奏处理频率/防抖问题，
    不需要调用方关心。
    """

    def __init__(self):
        self.eui_engine = EUIEngine()
        self.m_resolver = MResolver()
        self.m4_idle_cycler = M4IdleCycler()
        self.action_selector = ActionSelector()

    def update(self, vision_state, audio_state, touch_state=None, safety_state=None,
               events=None, now=None):
        now = now if now is not None else time.time()
        events = events or {}

        eui_bits = self.eui_engine.update(vision_state, audio_state, events)
        m = self.m_resolver.resolve(vision_state, audio_state, touch_state, safety_state, events)

        natural_code = build_action_code(m, eui_bits)
        final_code = self.m4_idle_cycler.update(m, natural_code, now)

        action = self.action_selector.update(final_code, now)

        return {
            "M": m,
            "E": eui_bits["E"], "U": eui_bits["U"], "I": eui_bits["I"],
            "E_bit": eui_bits["E_bit"], "U_bit": eui_bits["U_bit"], "I_bit": eui_bits["I_bit"],
            **action,
        }
