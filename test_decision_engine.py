"""
测试脚本：用模拟的B/C线state序列，验证决策引擎的关键行为
"""

import sys
sys.path.insert(0, ".")
from decision_engine import RuleBasedDecisionEngine, ACTION_SWITCH_CONFIRM_SECONDS, SAFETY_OVERRIDE_DURATION


def empty_vision_state():
    return {
        "person_present": False,
        "primary_user_detected": False,
        "face_emotion": "unknown",
        "eye_contact": False,
        "gesture": "none",
        "distance_trend": "unknown",
        "distance_level": "unknown",
    }


def empty_audio_state():
    return {
        "speech_detected": False,
        "speech_directed_to_robot": "unknown",
        "asr_text": "",
        "speech_emotion": "unknown",
        "keyword": "none",
        "beat_detected": False,
    }


print("=" * 60)
print("测试1：无人时应该稳定停在M4")
print("=" * 60)
engine = RuleBasedDecisionEngine()
now = 1000.0
for i in range(5):
    now += 0.2
    result = engine.update(empty_vision_state(), empty_audio_state(), now=now)
    print(f"t={now:.1f}  M={result['M']}  action={result['action_code']}({result['action_name']})  "
          f"E={result['E']} U={result['U']} I={result['I']}")

print()
print("=" * 60)
print("测试2：人靠近但还没成为主用户 -> 应该触发M1")
print("=" * 60)
vs = empty_vision_state()
vs["person_present"] = True
vs["distance_trend"] = "approaching"
for i in range(6):
    now += 0.2
    result = engine.update(vs, empty_audio_state(), now=now)
    print(f"t={now:.1f}  M={result['M']}  action={result['action_code']}({result['action_name']})  "
          f"E={result['E']} U={result['U']} I={result['I']}  duration={result['duration_so_far']}")

print()
print("=" * 60)
print("测试3：成为主用户+喊了关键词 -> 应该触发M2(强信号)")
print("2026-07起：keyword是语音信号，需要说话期间对视过机器人才算数")
print("(SpeechAttentionGate，见decision_engine.py)，这里给了eye_contact+speech_detected")
print("=" * 60)
vs = empty_vision_state()
vs["person_present"] = True
vs["primary_user_detected"] = True
vs["eye_contact"] = True  # 说这句话期间对视过机器人，keyword才算数
as_ = empty_audio_state()
as_["speech_detected"] = True
as_["keyword"] = "邦布"
for i in range(6):
    now += 0.2
    events = {"keyword_just_detected": (i == 0)}
    result = engine.update(vs, as_, events=events, now=now)
    print(f"t={now:.1f}  M={result['M']}  action={result['action_code']}({result['action_name']})  "
          f"E={result['E']} U={result['U']} I={result['I']}  duration={result['duration_so_far']}")

print()
print("=" * 60)
print("测试4：EUI迟滞验证 - I值在阈值附近小幅波动，观察I_bit是否跟着抖")
print("=" * 60)
engine2 = RuleBasedDecisionEngine()
now2 = 2000.0
vs2 = empty_vision_state()
as2 = empty_audio_state()
# 2026-07更新：primary_user_detected/eye_contact不再贡献EUI(纯感知信号，只参与M判定)，
# 这里改用distance_trend=="approaching"(唯一还在贡献I的氛围信号)交替制造I target
# 在阈值附近小幅波动，baseline40 + AMBIENT_I_APPROACHING(10) = 50附近
for i in range(15):
    now2 += 0.3
    vs2["distance_trend"] = "approaching" if (i % 3 == 0) else "unknown"
    result = engine2.update(vs2, as2, now=now2)
    print(f"t={now2:.1f}  I={result['I']:.1f}  I_bit={result['I_bit']}")

print()
print("=" * 60)
print("测试5：动作切换确认延迟 - 状态快速抖动，观察action_code是否跟着乱跳")
print("=" * 60)
engine3 = RuleBasedDecisionEngine()
now3 = 3000.0
for i in range(20):
    now3 += 0.1  # 100ms一帧，比ACTION_SWITCH_CONFIRM_SECONDS(0.6s)短很多
    vs3 = empty_vision_state()
    as3 = empty_audio_state()
    if i % 2 == 0:
        # 偶数帧: 有人靠近(M1候选)
        vs3["person_present"] = True
        vs3["distance_trend"] = "approaching"
    # 奇数帧: 什么都没有(M4候选)
    result = engine3.update(vs3, as3, now=now3)
    print(f"t={now3:.1f}  M={result['M']}  action={result['action_code']}  duration={result['duration_so_far']}")
print(">>> 预期：尽管每帧M的候选值在M1/M4之间跳，action_code应该保持稳定，不应该跟着每帧乱切")

print()
print("=" * 60)
print("测试6：高优先级立即打断 - 模拟SAFETY_OVERRIDE打断正在播的低优先级动作")
print("=" * 60)
engine4 = RuleBasedDecisionEngine()
now4 = 4000.0
vs4 = empty_vision_state()
vs4["person_present"] = True
vs4["primary_user_detected"] = True
as4 = empty_audio_state()

# 先让它进入M2并确认下来(播放一段时间)
for i in range(6):
    now4 += 0.2
    result = engine4.update(vs4, as4, now=now4)
print(f"确认后的状态: M={result['M']}  action={result['action_code']}  duration={result['duration_so_far']}")

# 立刻触发安全事件，即使当前动作还没播满最短时长，也应该被立即打断
now4 += 0.05  # 只过了50ms，远小于当前动作(3秒占位时长)的最短播放时长
safety_state = {"is_triggered": True}
result = engine4.update(vs4, as4, safety_state=safety_state, now=now4)
print(f"触发安全事件后: M={result['M']}  action={result['action_code']}  "
      f"(预期立即变成SAFETY_OVERRIDE，不受最短播放时长限制)")
