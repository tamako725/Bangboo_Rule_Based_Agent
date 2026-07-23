"""
测试脚本：验证C.5语义意图接入decision_engine之后的新行为
（COMMAND_STOP通道、command强信号、environmental_play、_intent_delta）
"""

import sys
sys.path.insert(0, ".")
from decision_engine import RuleBasedDecisionEngine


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
        "semantic_intent": "unknown",
        "semantic_intent_confidence": 0.0,
    }


print("=" * 60)
print("测试C1：command_stop -> 应立即触发COMMAND_STOP，且不受最短播放时长限制")
print("=" * 60)
engine = RuleBasedDecisionEngine()
now = 5000.0
vs = empty_vision_state()
vs["person_present"] = True
vs["primary_user_detected"] = True
as_ = empty_audio_state()

# 先进入M2并confirm下来
for i in range(6):
    now += 0.2
    result = engine.update(vs, as_, now=now)
print(f"confirm后: M={result['M']}  action={result['action_code']}  duration={result['duration_so_far']}")

# 立刻喊停，只过了50ms，远小于任何动作的最短播放时长
now += 0.05
as_["semantic_intent"] = "command_stop"
events = {"command_stop_just_detected": True}
result = engine.update(vs, as_, events=events, now=now)
print(f"喊停后: M={result['M']}  action={result['action_code']}  "
      f"(预期立即变成COMMAND_STOP，不受最短播放时长限制)")
assert result["M"] == "COMMAND_STOP" and result["action_code"] == "COMMAND_STOP", "测试C1失败"
print("测试C1通过\n")


print("=" * 60)
print("测试C2：SAFETY_OVERRIDE优先级高于COMMAND_STOP -> 两者同时触发时物理安全应该赢")
print("=" * 60)
now += 0.1
as_["semantic_intent"] = "command_stop"
events = {"command_stop_just_detected": True}
safety_state = {"is_triggered": True}
result = engine.update(vs, as_, safety_state=safety_state, events=events, now=now)
print(f"同时触发后: M={result['M']}  action={result['action_code']}  (预期SAFETY_OVERRIDE胜出)")
assert result["M"] == "SAFETY_OVERRIDE", "测试C2失败"
print("测试C2通过\n")


print("=" * 60)
print("测试C3：semantic_intent=command -> 触发M2强信号，但2026-07起需要用户说话期间")
print("对视过机器人才算数(SpeechAttentionGate)，不再是'不需要eye_contact'")
print("(现在M2加了0.5秒确认延迟，需要信号连续满足这么久才真正触发)")
print("=" * 60)
engine2 = RuleBasedDecisionEngine()
now2 = 6000.0
vs2 = empty_vision_state()
vs2["person_present"] = True
vs2["primary_user_detected"] = True
vs2["eye_contact"] = True   # 说这句话期间对视过机器人，command才算数
as2 = empty_audio_state()
as2["speech_detected"] = True
as2["semantic_intent"] = "command"
for i in range(6):  # 6*0.2s=1.2s，足够跨过0.5秒确认延迟
    now2 += 0.2
    result = engine2.update(vs2, as2, now=now2)
    print(f"t={now2:.1f}  M={result['M']}  action_code={result['action_code']}")
assert result["M"] == "M2", "测试C3失败：对视过的情况下command应该触发M2强信号"
print("测试C3通过\n")

print("=" * 60)
print("测试C3b：同样的command，但用户说这句话期间从未对视过机器人 -> 不应该触发M2")
print("(SpeechAttentionGate：用户没面对机器人时，speech全部不算数)")
print("=" * 60)
engine2b = RuleBasedDecisionEngine()
now2b = 6100.0
vs2b = empty_vision_state()
vs2b["person_present"] = True
vs2b["primary_user_detected"] = True
vs2b["eye_contact"] = False  # 全程没有对视
as2b = empty_audio_state()
as2b["speech_detected"] = True
as2b["semantic_intent"] = "command"
for i in range(6):
    now2b += 0.2
    result = engine2b.update(vs2b, as2b, now=now2b)
    print(f"t={now2b:.1f}  M={result['M']}  action_code={result['action_code']}")
assert result["M"] != "M2", "测试C3b失败：从未对视过时，command不应该触发M2"
print("测试C3b通过\n")


print("=" * 60)
print("测试C4：environmental_play_just_detected -> 应该在无人时也能触发M1")
print("=" * 60)
engine3 = RuleBasedDecisionEngine()
now3 = 7000.0
vs3 = empty_vision_state()  # 完全没人
as3 = empty_audio_state()
as3["semantic_intent"] = "environmental_play"
events3 = {"environmental_play_just_detected": True}
result = engine3.update(vs3, as3, events=events3, now=now3)
print(f"t={now3:.1f}  M={result['M']}  action_code={result['action_code']}  (预期M1，即使完全没人)")
assert result["M"] == "M1", "测试C4失败：environmental_play应该能在无人时触发M1"
print("测试C4通过\n")


print("=" * 60)
print("测试C5：_intent_delta -> praise应该让I明显上升(相对unknown基线)")
print("(praise是语音信号，需要说话期间对视过机器人才算数，这里给了eye_contact+speech_detected)")
print("=" * 60)
engine4 = RuleBasedDecisionEngine()
engine5 = RuleBasedDecisionEngine()
now4 = 8000.0
vs4 = empty_vision_state()
vs4["eye_contact"] = True  # SpeechAttentionGate需要：说这句话期间对视过，praise才算数
as_unknown = empty_audio_state()
as_praise = empty_audio_state()
as_praise["speech_detected"] = True
as_praise["semantic_intent"] = "praise"

for i in range(10):
    now4 += 0.3
    result_unknown = engine4.update(vs4, as_unknown, now=now4)
    result_praise = engine5.update(vs4, as_praise, now=now4)

print(f"unknown: E={result_unknown['E']} U={result_unknown['U']} I={result_unknown['I']}")
print(f"praise:  E={result_praise['E']} U={result_praise['U']} I={result_praise['I']}")
assert result_praise["I"] > result_unknown["I"], "测试C5失败：praise应该让I比unknown更高"
assert result_praise["E"] > result_unknown["E"], "测试C5失败：praise应该让E比unknown更高"
print("测试C5通过\n")

print("=" * 60)
print("测试C5b：同样的praise，但用户说话期间从未对视过机器人 -> 不应该让I/E上升")
print("(这里用一对vision_state都是eye_contact=False的引擎互相对比，排除氛围层")
print("eye_contact本身对I的贡献干扰，只看praise这个刺激有没有被gate掉)")
print("=" * 60)
engine6a = RuleBasedDecisionEngine()
engine6b = RuleBasedDecisionEngine()
now5b = 8500.0
vs5b_no_eye = empty_vision_state()  # eye_contact全程False，两边共用同一份vision_state
as_unknown_no_eye = empty_audio_state()
as_praise_no_eye = empty_audio_state()
as_praise_no_eye["speech_detected"] = True
as_praise_no_eye["semantic_intent"] = "praise"
for i in range(10):
    now5b += 0.3
    result_unknown_no_eye = engine6a.update(vs5b_no_eye, as_unknown_no_eye, now=now5b)
    result_praise_no_eye = engine6b.update(vs5b_no_eye, as_praise_no_eye, now=now5b)
print(f"unknown(无对视): E={result_unknown_no_eye['E']} U={result_unknown_no_eye['U']} I={result_unknown_no_eye['I']}")
print(f"praise(无对视):  E={result_praise_no_eye['E']} U={result_praise_no_eye['U']} I={result_praise_no_eye['I']}")
assert result_praise_no_eye["I"] == result_unknown_no_eye["I"], "测试C5b失败：没对视过时praise不应该影响I"
assert result_praise_no_eye["E"] == result_unknown_no_eye["E"], "测试C5b失败：没对视过时praise不应该影响E"
print("测试C5b通过\n")

print("=" * 60)
print("测试C6：M2确认延迟机制本身 -> 挥手信号刚出现的瞬间不应立即触发M2")
print("=" * 60)
engine6 = RuleBasedDecisionEngine()
now6 = 9000.0
vs6 = empty_vision_state()
vs6["primary_user_detected"] = True
as6 = empty_audio_state()

# 挥手/伸手信号刚出现的第一帧。B.8的gesture="wave"/"reach"动态检测已移除，
# 现在这个信号改由B.9的hand_gesture=="open_palm"承担，见decision_engine.py
# _is_M2()的注释。
vs6["hand_gesture"] = "open_palm"
result = engine6.update(vs6, as6, now=now6)
print(f"t={now6:.1f}(信号刚出现)  M={result['M']}  (预期不是M2，应该还在确认延迟里)")
assert result["M"] != "M2", "测试C6失败：M2不应该在信号刚出现的瞬间就触发"

# 0.3秒后(还没到0.5秒的确认延迟)
now6 += 0.3
result = engine6.update(vs6, as6, now=now6)
print(f"t={now6:.1f}(+0.3s)  M={result['M']}  (预期依然不是M2)")
assert result["M"] != "M2", "测试C6失败：0.3秒还不该触发M2"

# 再过0.3秒，总共0.6秒，超过0.5秒确认延迟，应该已经触发M2
now6 += 0.3
result = engine6.update(vs6, as6, now=now6)
print(f"t={now6:.1f}(+0.6s)  M={result['M']}  (预期已经是M2)")
assert result["M"] == "M2", "测试C6失败：0.6秒之后应该已经触发M2"
print("测试C6通过\n")

print("=" * 60)
print("测试C7：physical_state为being_carried/shaking -> 应该触发M3，且EUI相应变化")
print("=" * 60)

def empty_physical_state(label="idle"):
    return {
        "being_moved": label == "being_carried",
        "shake_detected": label == "shaking",
        "body_posture": "upright",
        "fall_detected": False,
        "physical_state": label,
    }

engine7 = RuleBasedDecisionEngine()
now7 = 10000.0
vs7 = empty_vision_state()
as7 = empty_audio_state()

result_idle = engine7.update(vs7, as7, physical_state=empty_physical_state("idle"), now=now7)
print(f"idle: M={result_idle['M']}")
assert result_idle["M"] != "M3", "idle不应该触发M3"

now7 += 0.2
result_carried = engine7.update(vs7, as7, physical_state=empty_physical_state("being_carried"), now=now7)
print(f"being_carried: M={result_carried['M']}  E={result_carried['E']} U={result_carried['U']} I={result_carried['I']}")
assert result_carried["M"] == "M3", "being_carried应该触发M3"

engine7b = RuleBasedDecisionEngine()
now7b = 10000.0
result_shaking = engine7b.update(vs7, as7, physical_state=empty_physical_state("shaking"), now=now7b)
for i in range(5):
    now7b += 0.2
    result_shaking = engine7b.update(vs7, as7, physical_state=empty_physical_state("shaking"), now=now7b)
print(f"shaking: M={result_shaking['M']}  E={result_shaking['E']} U={result_shaking['U']} I={result_shaking['I']}")
assert result_shaking["M"] == "M3", "shaking应该触发M3"
# 2026-07更新：physical_edge:shaking(刚开始晃动这一下)不再影响E/U，只影响I
# (原来是E+14/U+26/I+20，现在是E0/U0/I+10)，"持续被晃着"的氛围贡献也整体删除了，
# 所以这里改成断言I比idle更高，不再断言U。剧烈晃动(shake_intensity_active驱动的
# shaking_intense)是另一条独立机制，不在这个测试场景里(这里只设置了physical_state
# 分类标签，没有设置shake_intensity_active)。
assert result_shaking["I"] > result_idle["I"], "shaking应该让I比idle更高"

print("测试C7通过\n")

print("=" * 60)
print("全部C.5集成测试通过")
print("=" * 60)
