"""
回放驱动：不需要摄像头/麦克风/硬件，用预设的感知状态序列实时喂 decision_engine，
把决策结果写进 bombu_decision_state.json，驱动Isaac仿真里的机器人。

两种模式：
    1. 剧本模式(默认)：按SCENARIO里的时间轴播放一段"用户来访"完整剧情，
       覆盖 M4->M1->M2->M3->SAFETY_OVERRIDE->COMMAND_STOP->M4 的主要切换路径，
       决策引擎真实参与(EUI平滑/迟滞/切换确认延迟都是真的)，所以看到的切换
       时机和实机联调完全同源。
        python sim/replay_decision_driver.py
        python sim/replay_decision_driver.py --loop        # 播完从头再来
        python sim/replay_decision_driver.py --speed 2.0   # 2倍速

    2. 手动模式：绕过决策引擎，直接指定动作码序列（逗号分隔，每个播N秒），
       用于定点检查任意两个动作之间的切换表现。
        python sim/replay_decision_driver.py --codes M4U0I0E1,M2U1I1E1,M3U0I1E1 --hold 4

配合仿真端使用（另开一个终端）：
    python sim/bangboo_head_sim.py
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from decision_engine import RuleBasedDecisionEngine  # noqa: E402
from sim.decision_command_io import write_decision, DECISION_STATE_PATH  # noqa: E402

TICK_SECONDS = 0.1  # 决策引擎更新周期，和实机~30Hz量级一致即可


def _base_vision():
    return {
        "person_present": False,
        "primary_user_detected": False,
        "face_emotion": "unknown",
        "eye_contact": False,
        "gesture": "none",
        "distance_trend": "unknown",
        "distance_level": "unknown",
    }


def _base_audio():
    return {
        "speech_detected": False,
        "speech_directed_to_robot": "unknown",
        "asr_text": "",
        "speech_emotion": "unknown",
        "keyword": "none",
        "beat_detected": False,
        "semantic_intent": "unknown",
        "semantic_intent_confidence": 0.0,
    }


def _base_touch():
    return {"touch_detected": False, "touch_type": "none", "touch_area": "unknown", "duration_ms": 0}


def _base_physical():
    return {"being_moved": False, "shake_detected": False, "body_posture": "upright",
            "fall_detected": False, "physical_state": "idle"}


# 剧本：每段=(起始秒, 说明, 修改函数)。修改函数往(vision, audio, touch, physical, safety, events)上打补丁。
def _seg_idle(v, a, t, p, s, e):
    pass


def _seg_person_approach(v, a, t, p, s, e):
    v["person_present"] = True
    v["distance_trend"] = "approaching"


def _seg_primary_user_keyword(v, a, t, p, s, e, first_tick=False):
    v["person_present"] = True
    v["primary_user_detected"] = True
    v["eye_contact"] = True
    a["keyword"] = "邦布"
    a["speech_detected"] = True
    a["speech_emotion"] = "happy"
    if first_tick:
        e["keyword_just_detected"] = True


def _seg_praise(v, a, t, p, s, e, first_tick=False):
    v["person_present"] = True
    v["primary_user_detected"] = True
    v["eye_contact"] = True
    v["face_emotion"] = "happy"
    a["semantic_intent"] = "praise"
    a["semantic_intent_confidence"] = 0.9


def _seg_head_pat(v, a, t, p, s, e):
    v["person_present"] = True
    v["primary_user_detected"] = True
    t["touch_detected"] = True
    t["touch_type"] = "pat"
    t["touch_area"] = "head"
    t["duration_ms"] = 900


def _seg_fall(v, a, t, p, s, e):
    p["fall_detected"] = True
    p["body_posture"] = "fallen_or_lying"
    p["physical_state"] = "fallen"
    s["is_triggered"] = True


def _seg_command_stop(v, a, t, p, s, e, first_tick=False):
    v["person_present"] = True
    v["primary_user_detected"] = True
    a["speech_detected"] = True
    a["asr_text"] = "别动了"
    a["semantic_intent"] = "command_stop"
    a["semantic_intent_confidence"] = 0.95
    if first_tick:
        e["command_stop_just_detected"] = True


SCENARIO = [
    (0.0,  "空场待机(应停在M4)", _seg_idle),
    (6.0,  "有人靠近(应切M1环境探索)", _seg_person_approach),
    (14.0, "成为主用户+喊'邦布'(应切M2直接互动)", _seg_primary_user_keyword),
    (22.0, "夸奖互动(保持M2, EUI情绪抬升)", _seg_praise),
    (30.0, "摸头连拍(应切M3接触反馈)", _seg_head_pat),
    (38.0, "跌落!(应立即SAFETY_OVERRIDE)", _seg_fall),
    (44.0, "语音喊停(应切COMMAND_STOP)", _seg_command_stop),
    (50.0, "恢复空场(应回落到M4)", _seg_idle),
    (60.0, None, None),  # 结束哨兵
]


def run_scenario(loop, speed):
    engine = RuleBasedDecisionEngine()
    print(f"[回放] 剧本模式，命令文件: {os.path.abspath(DECISION_STATE_PATH)}  速度x{speed}")
    while True:
        start = time.time()
        seg_idx = 0
        announced = -1
        last_seg_idx = -1
        while True:
            t_script = (time.time() - start) * speed
            if t_script >= SCENARIO[-1][0]:
                break
            while seg_idx + 1 < len(SCENARIO) - 1 and t_script >= SCENARIO[seg_idx + 1][0]:
                seg_idx += 1
            seg_start, desc, patch = SCENARIO[seg_idx]
            if announced != seg_idx:
                announced = seg_idx
                print(f"[回放] t={seg_start:.0f}s  {desc}")

            v, a, t, p = _base_vision(), _base_audio(), _base_touch(), _base_physical()
            s = {"is_triggered": False}
            e = {}
            first_tick = seg_idx != last_seg_idx
            last_seg_idx = seg_idx
            try:
                patch(v, a, t, p, s, e, first_tick=first_tick)
            except TypeError:
                patch(v, a, t, p, s, e)

            decision = engine.update(v, a, touch_state=t, safety_state=s,
                                     physical_state=p, events=e, now=time.time())
            write_decision(decision)
            time.sleep(TICK_SECONDS / speed)

        if not loop:
            break
        print("[回放] 剧本播完，重新开始(--loop)")
        engine = RuleBasedDecisionEngine()
    print("[回放] 剧本结束")


def run_manual(codes, hold):
    """手动模式：直接下发动作码，不经过决策引擎"""
    from decision_engine import ACTION_NAMES
    print(f"[回放] 手动模式，命令文件: {os.path.abspath(DECISION_STATE_PATH)}")
    for code in codes:
        name = ACTION_NAMES.get(code, code)
        print(f"[回放] 下发 {code}({name})，保持{hold}s")
        deadline = time.time() + hold
        while time.time() < deadline:
            write_decision({
                "action_code": code, "action_name": name,
                "M": code[:2] if code.startswith("M") else code,
                "E": 0.0, "U": 0.0, "I": 0.0, "E_bit": 0, "U_bit": 0, "I_bit": 0,
            })
            time.sleep(TICK_SECONDS)
    print("[回放] 手动序列播完")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--loop", action="store_true", help="剧本循环播放")
    parser.add_argument("--speed", type=float, default=1.0, help="剧本播放速度倍率")
    parser.add_argument("--codes", type=str, default=None,
                        help="手动模式：逗号分隔的动作码序列，如 M4U0I0E1,M2U1I1E1")
    parser.add_argument("--hold", type=float, default=5.0, help="手动模式每个动作保持秒数")
    args = parser.parse_args()

    if args.codes:
        run_manual([c.strip() for c in args.codes.split(",") if c.strip()], args.hold)
    else:
        run_scenario(args.loop, args.speed)


if __name__ == "__main__":
    main()
