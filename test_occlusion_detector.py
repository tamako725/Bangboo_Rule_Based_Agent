"""
测试脚本：验证B.8摄像头遮挡检测新增的"人脸够格覆盖判定"——如果这一帧已经确认
检测到一张够大的人脸(primary_user_face_area_ratio超过FACE_AREA_THRESHOLD)，
应该直接判定为未遮挡，不再被skin_ratio/blur_variance这两个间接信号误判成
cover_camera(近距离人脸天然肤色占比高、又容易近焦失焦，这两个信号本来就无法
区分"近距离真实人脸"和"镜头被手挡住")(assert式，失败会抛异常)。

跟test_primary_user_tracker.py一样，对mediapipe/deepface/ultralytics/hsemotion_onnx
这几个重依赖打桩，让line_b_dev.py能被import，不需要真的装这些库。
"""

import sys
import types

import cv2
import numpy as np

for _name in ("mediapipe", "mediapipe.tasks", "mediapipe.tasks.python",
              "mediapipe.tasks.python.vision", "deepface", "ultralytics",
              "hsemotion_onnx", "hsemotion_onnx.facial_emotions"):
    if _name not in sys.modules:
        sys.modules[_name] = types.ModuleType(_name)

sys.modules["deepface"].DeepFace = object()
sys.modules["ultralytics"].YOLO = object()
sys.modules["hsemotion_onnx.facial_emotions"].HSEmotionRecognizer = object()

sys.path.insert(0, ".")
from line_b_dev import (
    CameraOcclusionDetector, FACE_AREA_THRESHOLD, OCCLUSION_MIN_SIGNALS,
)


def make_flat_hsv_frame(h, s, v, size=64):
    """
    构造一张纯色合成帧，颜色由HSV直接指定(比在BGR空间猜容易得多)。
    纯色图天然Laplacian方差=0(没有任何边缘/纹理)，用来同时触发
    skin_ratio(选肤色范围内的HSV)和blur_variance(纯色天然模糊)这两个信号，
    刚好命中OCCLUSION_MIN_SIGNALS=2，不需要再费劲构造亮度骤降信号。
    """
    hsv = np.full((size, size, 3), (h, s, v), dtype=np.uint8)
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


def make_textured_frame(size=64, seed=0):
    """构造一张随机噪声帧，模拟"正常有纹理的房间画面"，不该触发任何遮挡信号。"""
    rng = np.random.RandomState(seed)
    return rng.randint(0, 255, size=(size, size, 3), dtype=np.uint8)


# 肤色HSV范围是H∈[0,20] S∈[60,180] V∈[60,255](见compute_skin_ratio)，取中间值
SKIN_LIKE_FLAT_FRAME = make_flat_hsv_frame(h=10, s=120, v=150)


print("=" * 60)
print("测试1：近距离人脸天然的高肤色占比+低清晰度合成帧，不传primary_user_face_area_ratio"
      "(默认0.0，等价于旧版行为) -> 应该被判定为遮挡")
print("=" * 60)
detector1 = CameraOcclusionDetector()
now = 1000.0
is_occluded, debug_info = detector1.update(SKIN_LIKE_FLAT_FRAME, person_present=True, now=now)
assert is_occluded is True, f"测试1失败：预期判定为遮挡，实际debug_info={debug_info}"
assert debug_info["signals_hit"] >= OCCLUSION_MIN_SIGNALS, "测试1失败：signals_hit应该达到MIN_SIGNALS"
assert debug_info["face_clearly_visible"] is False, "测试1失败：没传face_area_ratio，不应该判定为看到了脸"
print(f"测试1通过：signals_hit={debug_info['signals_hit']}，正确判定为遮挡")

print()
print("=" * 60)
print("测试2：同一张合成帧，但传入primary_user_face_area_ratio超过FACE_AREA_THRESHOLD"
      " -> 应该被'人脸够格覆盖判定'否决，判定为未遮挡")
print("=" * 60)
detector2 = CameraOcclusionDetector()
now2 = 2000.0
face_area_ratio = FACE_AREA_THRESHOLD * 2  # 明确超过阈值
is_occluded2, debug_info2 = detector2.update(
    SKIN_LIKE_FLAT_FRAME, person_present=True, now=now2,
    primary_user_face_area_ratio=face_area_ratio,
)
assert is_occluded2 is False, f"测试2失败：已经确认看到够大的人脸，不应该判定为遮挡，实际debug_info={debug_info2}"
assert debug_info2["face_clearly_visible"] is True, "测试2失败：face_clearly_visible应该是True"
assert debug_info2["signals_hit"] >= OCCLUSION_MIN_SIGNALS, (
    "测试2失败：3个间接信号本身还是应该照常命中(只是被face_clearly_visible否决了最终结论)，"
    "signals_hit字段要如实反映，方便调试"
)
print(f"测试2通过：即使signals_hit={debug_info2['signals_hit']}命中了阈值，"
      f"人脸够格覆盖判定正确否决了遮挡结论")

print()
print("=" * 60)
print("测试3：face_area_ratio刚好等于FACE_AREA_THRESHOLD(不是超过)，不应该触发覆盖判定")
print("=" * 60)
detector3 = CameraOcclusionDetector()
now3 = 3000.0
is_occluded3, debug_info3 = detector3.update(
    SKIN_LIKE_FLAT_FRAME, person_present=True, now=now3,
    primary_user_face_area_ratio=FACE_AREA_THRESHOLD,  # 严格等于，不是超过
)
assert is_occluded3 is True, "测试3失败：face_area_ratio只是等于阈值，不算'超过'，不应该否决遮挡判定"
assert debug_info3["face_clearly_visible"] is False, "测试3失败：等于阈值不算face_clearly_visible"
print("测试3通过：边界值正确处理(必须严格超过阈值才算数)")

print()
print("=" * 60)
print("测试4：正常有纹理的画面，不管传不传face_area_ratio，都不应该被判定为遮挡")
print("=" * 60)
detector4 = CameraOcclusionDetector()
now4 = 4000.0
textured_frame = make_textured_frame(seed=42)
is_occluded4, debug_info4 = detector4.update(textured_frame, person_present=True, now=now4)
assert is_occluded4 is False, f"测试4失败：正常有纹理的画面不应该被判定为遮挡，debug_info={debug_info4}"
print(f"测试4通过：正常画面signals_hit={debug_info4['signals_hit']}，未误判")

print()
print("=" * 60)
print("全部CameraOcclusionDetector测试通过")
print("=" * 60)
