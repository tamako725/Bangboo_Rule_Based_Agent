"""
测试脚本：验证SpeechAttentionGate("用户没面对机器人时，speech全部不算数")本身的
时序逻辑，尤其是"ASR是说完话之后才出结果，那时候eye_contact可能已经变了"这个
关键场景(assert式，失败会抛异常)。
"""

import sys
sys.path.insert(0, ".")
from decision_engine import SpeechAttentionGate, RuleBasedDecisionEngine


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
print("测试1：说话期间全程对视 -> speech_counts为True")
print("=" * 60)
gate = SpeechAttentionGate()
vs = empty_vision_state()
as_ = empty_audio_state()
vs["eye_contact"] = True
as_["speech_detected"] = True
result = None
for i in range(3):
    result = gate.update(vs, as_)
assert result is True, "测试1失败：全程对视时speech_counts应该是True"
print("测试1通过")

print()
print("=" * 60)
print("测试2（关键场景）：说话中途对视过，但说完话+ASR处理期间(speech_detected已经")
print("变回False)用户已经转头(eye_contact=False)，此时才出keyword结果 -> 仍应算数")
print("=" * 60)
gate2 = SpeechAttentionGate()
vs2 = empty_vision_state()
as2 = empty_audio_state()

# 第1帧：开始说话，同时对视
as2["speech_detected"] = True
vs2["eye_contact"] = True
gate2.update(vs2, as2)

# 第2帧：还在说话，但已经转头看别的地方了
vs2["eye_contact"] = False
gate2.update(vs2, as2)

# 第3~5帧：VAD判断话说完了(speech_detected变回False)，ASR还在处理中，用户全程没有
# 再看机器人；这几帧才是keyword/semantic_intent字段真正更新的时刻
as2["speech_detected"] = False
speech_counts_when_asr_lands = None
for i in range(3):
    speech_counts_when_asr_lands = gate2.update(vs2, as2)
assert speech_counts_when_asr_lands is True, (
    "测试2失败：说话期间对视过一次，即使ASR结果落地时用户已经转头，也应该算数"
)
print("测试2通过：ASR结果延迟到达时依然采纳之前说话期间的对视记录")

print()
print("=" * 60)
print("测试3：整段话从头到尾都没有对视过 -> speech_counts为False")
print("=" * 60)
gate3 = SpeechAttentionGate()
vs3 = empty_vision_state()  # eye_contact全程False
as3 = empty_audio_state()
as3["speech_detected"] = True
for i in range(3):
    result3 = gate3.update(vs3, as3)
as3["speech_detected"] = False
for i in range(3):
    result3 = gate3.update(vs3, as3)
assert result3 is False, "测试3失败：全程没对视过，speech_counts应该是False"
print("测试3通过")

print()
print("=" * 60)
print("测试4：上一句话对视过，但新一句话开始后还没对视 -> 应该reset，不沿用上一句的记录")
print("=" * 60)
gate4 = SpeechAttentionGate()
vs4 = empty_vision_state()
as4 = empty_audio_state()

# 第一句话：全程对视，speech_counts应该是True
vs4["eye_contact"] = True
as4["speech_detected"] = True
gate4.update(vs4, as4)
as4["speech_detected"] = False
result_after_first_utterance = gate4.update(vs4, as4)
assert result_after_first_utterance is True, "第一句话对视过，这里应该是True"

# 新一句话开始(speech_detected从False变True)，这次没有对视
vs4["eye_contact"] = False
as4["speech_detected"] = True
result_new_utterance_start = gate4.update(vs4, as4)
assert result_new_utterance_start is False, (
    "测试4失败：新一句话开始时应该reset，不应该沿用上一句'对视过'的记录"
)
print("测试4通过：新一句话开始会重新计算，不会被上一句话的记录污染")

print()
print("=" * 60)
print("测试5：完整引擎联调 - 复现测试2的ASR延迟场景，确认keyword最终仍能触发M2")
print("=" * 60)
engine = RuleBasedDecisionEngine()
now = 1000.0
vs5 = empty_vision_state()
vs5["person_present"] = True
vs5["primary_user_detected"] = True
as5 = empty_audio_state()

# 说话中途对视了一下
as5["speech_detected"] = True
vs5["eye_contact"] = True
now += 0.1
engine.update(vs5, as5, now=now)

# 还在说话，但已经转头
vs5["eye_contact"] = False
now += 0.1
engine.update(vs5, as5, now=now)

# 话说完了，ASR处理中，用户全程没有再看机器人，这时候keyword结果才出来
as5["speech_detected"] = False
as5["keyword"] = "邦布"
result = None
for i in range(6):  # 跨过M2_CONFIRM_SECONDS=0.5秒确认延迟
    now += 0.2
    events = {"keyword_just_detected": (i == 0)}
    result = engine.update(vs5, as5, events=events, now=now)
assert result["M"] == "M2", "测试5失败：说话期间对视过，即使ASR结果延迟到达时已转头，也应该触发M2"
print("测试5通过：完整引擎在ASR延迟场景下依然正确触发M2")

print()
print("=" * 60)
print("测试6：完整引擎联调 - COMMAND_STOP不受这条规则约束，全程没对视也应该立刻生效")
print("=" * 60)
engine2 = RuleBasedDecisionEngine()
now2 = 2000.0
vs6 = empty_vision_state()  # eye_contact全程False，person甚至都不在场
as6 = empty_audio_state()
as6["semantic_intent"] = "command_stop"
events6 = {"command_stop_just_detected": True}
result = engine2.update(vs6, as6, events=events6, now=now2)
assert result["M"] == "COMMAND_STOP", "测试6失败：COMMAND_STOP不应该受SpeechAttentionGate约束"
print("测试6通过：COMMAND_STOP不受影响，全程没对视也能立刻喊停")

print()
print("=" * 60)
print("全部SpeechAttentionGate测试通过")
print("=" * 60)
