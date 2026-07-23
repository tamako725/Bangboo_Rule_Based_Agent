"""
测试脚本：验证B.9手势识别(HandGestureRecognizer) 2026-07新增的降频逻辑
(HAND_GESTURE_INFER_INTERVAL_SECONDS)，以及原有的置信度过滤/多数投票平滑/reset()/
无画面兜底逻辑没有被这次改动破坏(assert式，失败会抛异常)。

跟其他B线测试一样，对mediapipe/deepface/ultralytics/hsemotion_onnx这几个重依赖
打桩。这里额外需要给mediapipe补上Image/ImageFormat这两个HandGestureRecognizer.
update()内部会用到的东西(其他现有测试没碰到这个路径，所以之前没打过这个桩)。
"""

import sys
import types

import cv2
import numpy as np


class _FakeCategory:
    def __init__(self, category_name, score):
        self.category_name = category_name
        self.score = score


class _FakeGestureResult:
    def __init__(self, gestures):
        self.gestures = gestures  # 形如[[_FakeCategory(...)]]，或者[]代表没检测到手


class _FakeGestureRecognizer:
    """
    可控的GestureRecognizer桩：result_fn由每个测试用例按需替换，call_count记录
    recognize_for_video()被调用次数，用来验证降频是否真的减少了推理调用。
    """

    def __init__(self):
        self.result_fn = lambda: _FakeGestureResult([])
        self.call_count = 0

    def recognize_for_video(self, mp_image, timestamp_ms):
        self.call_count += 1
        return self.result_fn()


for _name in ("mediapipe", "mediapipe.tasks", "mediapipe.tasks.python",
              "mediapipe.tasks.python.vision", "deepface", "ultralytics",
              "hsemotion_onnx", "hsemotion_onnx.facial_emotions"):
    if _name not in sys.modules:
        sys.modules[_name] = types.ModuleType(_name)

sys.modules["deepface"].DeepFace = object()
sys.modules["ultralytics"].YOLO = object()
sys.modules["hsemotion_onnx.facial_emotions"].HSEmotionRecognizer = object()
# HandGestureRecognizer.update()内部会构造mp.Image(image_format=mp.ImageFormat.SRGB, ...)，
# 桩只需要能被构造、内容不重要(真正被消费的是_FakeGestureRecognizer.result_fn()的返回值)。
sys.modules["mediapipe"].Image = lambda image_format, data: data
sys.modules["mediapipe"].ImageFormat = types.SimpleNamespace(SRGB="SRGB")

sys.path.insert(0, ".")
from line_b_dev import (
    HandGestureRecognizer, HAND_GESTURE_INFER_INTERVAL_SECONDS,
    HAND_GESTURE_SMOOTHING_WINDOW_SECONDS, HAND_GESTURE_MIN_SCORE,
)

FAKE_CROP = np.zeros((32, 32, 3), dtype=np.uint8)


print("=" * 60)
print("测试1：高置信度Open_Palm -> 映射成open_palm")
print("=" * 60)
fake_rec = _FakeGestureRecognizer()
fake_rec.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Open_Palm", 0.95)]])
hg = HandGestureRecognizer(fake_rec)
now = 1000.0
label, score = hg.update(FAKE_CROP, now, timestamp_ms=1)
assert label == "open_palm", f"测试1失败：期望open_palm，实际{label}"
assert fake_rec.call_count == 1, "测试1失败：应该恰好调用了一次recognize_for_video()"
print("测试1通过：识别到open_palm")

print()
print("=" * 60)
print("测试2：低置信度(<HAND_GESTURE_MIN_SCORE) -> 当成none，不采信模型犹豫不决的类别")
print("=" * 60)
fake_rec2 = _FakeGestureRecognizer()
fake_rec2.result_fn = lambda: _FakeGestureResult(
    [[_FakeCategory("Thumb_Up", HAND_GESTURE_MIN_SCORE - 0.1)]]
)
hg2 = HandGestureRecognizer(fake_rec2)
now2 = 2000.0
label2, _ = hg2.update(FAKE_CROP, now2, timestamp_ms=1)
assert label2 == "none", f"测试2失败：低置信度应该是none，实际{label2}"
print("测试2通过：低置信度被正确拒绝")

print()
print("=" * 60)
print("测试3(2026-07新增)：降频 —— 还没到HAND_GESTURE_INFER_INTERVAL_SECONDS时，"
      "不应该重新调用模型，直接沿用上次结果")
print("=" * 60)
fake_rec3 = _FakeGestureRecognizer()
fake_rec3.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Open_Palm", 0.95)]])
hg3 = HandGestureRecognizer(fake_rec3)
now3 = 3000.0
label3a, _ = hg3.update(FAKE_CROP, now3, timestamp_ms=1)
assert label3a == "open_palm", "前置条件：第一次推理应该是open_palm"
call_count_after_first = fake_rec3.call_count

# 换一个会返回不同结果的桩，但因为还没到降频间隔，不应该被调用
fake_rec3.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Closed_Fist", 0.95)]])
label3b, _ = hg3.update(FAKE_CROP, now3 + HAND_GESTURE_INFER_INTERVAL_SECONDS * 0.5, timestamp_ms=2)
assert label3b == "open_palm", f"测试3失败：还没到推理间隔不应该切换结果，实际{label3b}"
assert fake_rec3.call_count == call_count_after_first, (
    "测试3失败：还没到推理间隔时不应该调用recognize_for_video()，没有真正省下推理开销"
)
print("测试3通过：降频逻辑正确，未到推理间隔时既不重新推理也不切换结果")

print()
print("=" * 60)
print("测试4：降频间隔过了之后，应该重新推理并采纳新结果"
      "(等足够久让旧样本滑出HAND_GESTURE_SMOOTHING_WINDOW_SECONDS平滑窗口，"
      "避免新旧样本各一次打平手，多数投票靠插入顺序偶然选中旧结果)")
print("=" * 60)
now3_after_window = now3 + HAND_GESTURE_SMOOTHING_WINDOW_SECONDS + 0.05
label4, _ = hg3.update(FAKE_CROP, now3_after_window, timestamp_ms=3)
assert label4 == "fist", f"测试4失败：过了推理间隔应该重新推理出fist，实际{label4}"
assert fake_rec3.call_count == call_count_after_first + 1, "测试4失败：应该恰好多调用了一次recognize_for_video()"
print("测试4通过：推理间隔过后正确重新推理并采纳新结果")

print()
print("=" * 60)
print("测试5：多数投票平滑 —— 窗口内多次open_palm、一次fist，应该以open_palm为准")
print("=" * 60)
fake_rec5 = _FakeGestureRecognizer()
fake_rec5.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Open_Palm", 0.95)]])
hg5 = HandGestureRecognizer(fake_rec5)
now5 = 4000.0
for i in range(3):
    now5 += HAND_GESTURE_INFER_INTERVAL_SECONDS + 0.01
    hg5.update(FAKE_CROP, now5, timestamp_ms=i + 1)
fake_rec5.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Closed_Fist", 0.95)]])
now5 += HAND_GESTURE_INFER_INTERVAL_SECONDS + 0.01
label5, _ = hg5.update(FAKE_CROP, now5, timestamp_ms=99)
assert label5 == "open_palm", f"测试5失败：窗口内open_palm样本更多，多数投票应该是open_palm，实际{label5}"
print("测试5通过：多数投票平滑正确，单次fist没有打断open_palm的主导地位")

print()
print("=" * 60)
print("测试6：reset() —— 清空投票历史和推理节流计时器，避免上一个人的手势污染新主用户"
      "的判断，且reset()后下一帧立刻重新推理(不用等满推理间隔)")
print("=" * 60)
fake_rec6 = _FakeGestureRecognizer()
fake_rec6.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Victory", 0.95)]])
hg6 = HandGestureRecognizer(fake_rec6)
now6 = 5000.0
hg6.update(FAKE_CROP, now6, timestamp_ms=1)
assert hg6.current_gesture == "victory", "前置条件：reset前应该已经是victory"
hg6.reset()
assert hg6.current_gesture == "none", "测试6失败：reset()后应该回到none"
assert len(hg6.vote_history) == 0, "测试6失败：reset()后投票历史应该清空"
assert hg6.last_infer_time == 0.0, "测试6失败：reset()应该把推理节流计时器清零"

call_count_before_reset_check = fake_rec6.call_count
fake_rec6.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Thumb_Up", 0.95)]])
label6, _ = hg6.update(FAKE_CROP, now6 + 0.001, timestamp_ms=2)  # 离上次时间很近
assert label6 == "thumbs_up", f"测试6失败：reset()后下一帧应该立刻重新推理，实际{label6}"
assert fake_rec6.call_count == call_count_before_reset_check + 1, "测试6失败：reset()后应该立刻触发一次新推理"
print("测试6通过：reset()正确清空状态，且之后立刻重新推理")

print()
print("=" * 60)
print("测试7：cropped_bgr=None时不崩溃、不调用模型、也不受降频限制(这个分支跟"
      "推理降频是两件独立的事，见update()文档说明)")
print("=" * 60)
fake_rec7 = _FakeGestureRecognizer()
fake_rec7.result_fn = lambda: _FakeGestureResult([[_FakeCategory("Open_Palm", 0.95)]])
hg7 = HandGestureRecognizer(fake_rec7)
now7 = 6000.0
hg7.update(FAKE_CROP, now7, timestamp_ms=1)
assert hg7.current_gesture == "open_palm", "前置条件：应该先识别到open_palm"
call_count_before_none = fake_rec7.call_count
label7, score7 = hg7.update(None, now7 + 0.001, timestamp_ms=2)  # 紧接着下一帧，远没到推理间隔
assert fake_rec7.call_count == call_count_before_none, "测试7失败：没有画面时不应该调用recognize_for_video()"
assert score7 == 0.0, "测试7失败：没有画面时这一帧的分数应该是0.0"
print(f"测试7通过：没有画面时安全处理，不调用模型(手势逐渐被'none'样本稀释，"
      f"当前平滑结果={label7})")

print()
print("=" * 60)
print(f"全部HandGestureRecognizer测试通过(HAND_GESTURE_INFER_INTERVAL_SECONDS="
      f"{HAND_GESTURE_INFER_INTERVAL_SECONDS}, HAND_GESTURE_SMOOTHING_WINDOW_SECONDS="
      f"{HAND_GESTURE_SMOOTHING_WINDOW_SECONDS}，供参考)")
print("=" * 60)
