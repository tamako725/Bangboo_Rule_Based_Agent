"""
测试脚本：验证B.6表情识别从DeepFace换成HSEmotion(enet_b2_7)之后，EmotionRecognizer
的标签映射(Happiness->happy等)/逐类置信度阈值/多数投票平滑/reset()逻辑是否符合预期
(assert式，失败会抛异常)。

跟test_primary_user_tracker.py一样，对mediapipe/deepface/ultralytics/hsemotion_onnx
这几个重依赖打桩，让line_b_dev.py能被import，不需要真的装这些库、也不需要真的跑
ONNX推理——这里关心的是EmotionRecognizer自己的降频/映射/阈值/平滑逻辑，不是
HSEmotion模型本身准不准(模型准确率是另一个问题，见对话记录里的横向对比)。
"""

import sys
import types

import numpy as np


class _DummyHSEmotionRecognizer:
    """
    占位版HSEmotionRecognizer：构造时不做任何事(不下载/不加载真实ONNX模型)，
    predict_emotions()默认返回Neutral，测试里会直接替换掉这个方法本身来控制
    每次返回值，构造函数只是让EmotionRecognizer.__init__()里的
    HSEmotionRecognizer(model_name=...)调用不报错。
    """

    def __init__(self, model_name=None):
        self.model_name = model_name

    def predict_emotions(self, face_img_rgb, logits=False):
        return "Neutral", np.array([0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0])


for _name in ("mediapipe", "mediapipe.tasks", "mediapipe.tasks.python",
              "mediapipe.tasks.python.vision", "deepface", "ultralytics",
              "hsemotion_onnx", "hsemotion_onnx.facial_emotions"):
    if _name not in sys.modules:
        sys.modules[_name] = types.ModuleType(_name)

sys.modules["deepface"].DeepFace = object()
sys.modules["ultralytics"].YOLO = object()
sys.modules["hsemotion_onnx.facial_emotions"].HSEmotionRecognizer = _DummyHSEmotionRecognizer

sys.path.insert(0, ".")
from line_b_dev import (
    EmotionRecognizer, _HSEMOTION_LABEL_MAP,
    EMOTION_INFER_INTERVAL_SECONDS, EMOTION_SMOOTHING_WINDOW_SECONDS,
    EMOTION_CONFIDENCE_THRESHOLD_HAPPY, EMOTION_CONFIDENCE_THRESHOLD_NEGATIVE,
)

FAKE_FACE_CROP = np.zeros((32, 32, 3), dtype=np.uint8)  # 内容不重要，predict_emotions被替换掉了


def make_scores(dominant_idx, confidence, num_classes=7):
    """构造一份softmax后的分数数组，dominant_idx位置是confidence，其余均分剩余概率。"""
    scores = np.full(num_classes, (1.0 - confidence) / (num_classes - 1))
    scores[dominant_idx] = confidence
    return scores


print("=" * 60)
print("测试1：_HSEMOTION_LABEL_MAP完整覆盖HSEmotion的7类标签，映射到项目自己的小写taxonomy")
print("=" * 60)
expected = {
    "Anger": "angry", "Disgust": "disgust", "Fear": "fear", "Happiness": "happy",
    "Neutral": "neutral", "Sadness": "sad", "Surprise": "surprise",
}
assert _HSEMOTION_LABEL_MAP == expected, f"测试1失败：映射表不完整或有误，实际={_HSEMOTION_LABEL_MAP}"
print("测试1通过：7类标签映射完整且正确")

print()
print("=" * 60)
print("测试2：高置信度Happiness -> 映射成happy且过了阈值，应该输出happy")
print("=" * 60)
er = EmotionRecognizer()
er._hse.predict_emotions = lambda img, logits=False: (
    "Happiness", make_scores(3, EMOTION_CONFIDENCE_THRESHOLD_HAPPY + 0.1)
)
now = 1000.0
label = er.maybe_update(FAKE_FACE_CROP, now)
assert label == "happy", f"测试2失败：期望happy，实际{label}"
print(f"测试2通过：识别到happy(置信度足够)")

print()
print("=" * 60)
print("测试3：Anger置信度不够EMOTION_CONFIDENCE_THRESHOLD_NEGATIVE(0.9，负面情绪最谨慎)"
      " -> 应该输出unknown，不能因为分数最高就直接采信")
print("=" * 60)
er2 = EmotionRecognizer()
now2 = 2000.0
low_confidence = EMOTION_CONFIDENCE_THRESHOLD_NEGATIVE - 0.2  # 明显达不到负面情绪的高阈值
er2._hse.predict_emotions = lambda img, logits=False: ("Anger", make_scores(0, low_confidence))
label2 = er2.maybe_update(FAKE_FACE_CROP, now2)
assert label2 == "unknown", f"测试3失败：置信度不够负面情绪阈值时应该输出unknown，实际{label2}"
print(f"测试3通过：低置信度的Anger被正确拒绝，输出unknown")

print()
print("=" * 60)
print("测试4：降频 —— 还没到EMOTION_INFER_INTERVAL_SECONDS时，不应该重新推理，直接沿用上次结果")
print("=" * 60)
er3 = EmotionRecognizer()
now3 = 3000.0
er3._hse.predict_emotions = lambda img, logits=False: ("Happiness", make_scores(3, 0.99))
label3a = er3.maybe_update(FAKE_FACE_CROP, now3)
assert label3a == "happy", "前置条件：第一次推理应该是happy"

# 换一个会返回不同结果的桩，但因为还没到降频间隔，不应该被触发
er3._hse.predict_emotions = lambda img, logits=False: ("Sadness", make_scores(5, 0.99))
label3b = er3.maybe_update(FAKE_FACE_CROP, now3 + EMOTION_INFER_INTERVAL_SECONDS * 0.5)
assert label3b == "happy", f"测试4失败：还没到推理间隔不应该切换结果，实际{label3b}"
print("测试4通过：降频逻辑正确，未到推理间隔时沿用上次结果")

print()
print("=" * 60)
print("测试5：多数投票平滑 —— 窗口内多次happy、一次sad，应该以happy为准")
print("=" * 60)
er4 = EmotionRecognizer()
now4 = 4000.0
er4._hse.predict_emotions = lambda img, logits=False: ("Happiness", make_scores(3, 0.99))
for i in range(3):
    now4 += EMOTION_INFER_INTERVAL_SECONDS + 0.01
    er4.maybe_update(FAKE_FACE_CROP, now4)
# 插入一次sad，但窗口内happy样本更多，多数投票应该仍然是happy
er4._hse.predict_emotions = lambda img, logits=False: ("Sadness", make_scores(5, 0.99))
now4 += EMOTION_INFER_INTERVAL_SECONDS + 0.01
label4 = er4.maybe_update(FAKE_FACE_CROP, now4)
assert label4 == "happy", f"测试5失败：窗口内happy样本更多，多数投票应该是happy，实际{label4}"
print("测试5通过：多数投票平滑正确，单次sad没有打断happy的主导地位")

print()
print("=" * 60)
print("测试6：reset() —— 清空投票历史，避免上一个人的表情污染新主用户的判断")
print("=" * 60)
er5 = EmotionRecognizer()
now5 = 5000.0
er5._hse.predict_emotions = lambda img, logits=False: ("Happiness", make_scores(3, 0.99))
er5.maybe_update(FAKE_FACE_CROP, now5)
assert er5.current_emotion == "happy", "前置条件：reset前应该已经是happy"
er5.reset()
assert er5.current_emotion == "unknown", "测试6失败：reset()后应该回到unknown"
assert len(er5.vote_history) == 0, "测试6失败：reset()后投票历史应该清空"
print("测试6通过：reset()正确清空了表情识别状态")

print()
print("=" * 60)
print("测试7：face_crop_bgr=None时不崩溃，且不产生新投票样本(直接复用现有窗口的多数投票结果)")
print("=" * 60)
er6 = EmotionRecognizer()
now6 = 6000.0
er6._hse.predict_emotions = lambda img, logits=False: ("Happiness", make_scores(3, 0.99))
er6.maybe_update(FAKE_FACE_CROP, now6)
history_len_before = len(er6.vote_history)
label6 = er6.maybe_update(None, now6 + 0.1)
assert label6 == "happy", f"测试7失败：没检测到脸时应该沿用已有的多数投票结果，实际{label6}"
assert len(er6.vote_history) == history_len_before, "测试7失败：没检测到脸不应该产生新的投票样本"
print("测试7通过：face_crop_bgr=None时正确降级，不崩溃也不污染投票历史")

print()
print("=" * 60)
print("全部EmotionRecognizer测试通过")
print("=" * 60)
