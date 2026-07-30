"""
测试脚本：验证FaceIdentifier采用即时身份切换策略。主用户轨迹变化、陌生人出现或
识别失败时立即清空旧ID；命中另一个已知用户时立即切换，不让上一人的身份、
embedding和外观记录污染当前人物(assert式，失败会抛异常)。

对mediapipe/ultralytics/hsemotion_onnx打桩(不需要真的装这些重依赖)，但deepface
这里用一个可控的桩类替换掉(而不是简单的object())，因为要验证maybe_update()
真正调用DeepFace.represent()的次数/参数，纯object()桩做不到这件事。
"""

import sys
import types

import cv2
import numpy as np


class _FakeDeepFace:
    """
    可控的DeepFace桩：represent_fn由每个测试用例按需替换，控制这次"推理"应该
    返回什么embedding；call_count记录被调用次数，用来验证"降频"/"reset()后立刻
    重新推理"这些时序行为；last_detector_backend记录最近一次调用实际传的
    detector_backend参数，用来防止"detector_backend='skip'导致同一个人被识别成
    两个不同用户"这个bug再犯(2026-07修复，见user_library.py
    RECOGNITION_DETECTOR_BACKEND上面的说明)。
    """
    represent_fn = staticmethod(lambda img: [{"embedding": [0.0]}])
    call_count = 0
    last_detector_backend = None
    last_extract_backend = None

    @classmethod
    def extract_faces(cls, img_path, detector_backend=None, enforce_detection=None, align=None,
                      expand_percentage=None, color_face=None, normalize_face=None):
        cls.last_extract_backend = detector_backend
        h, w = img_path.shape[:2]
        return [{"face": img_path.copy(),
                 "facial_area": {"x": 0, "y": 0, "w": w, "h": h},
                 "confidence": 1.0}]

    @classmethod
    def represent(cls, img_path, model_name=None, detector_backend=None, enforce_detection=None):
        cls.call_count += 1
        cls.last_detector_backend = detector_backend
        return cls.represent_fn(img_path)


class FakeLibrary:
    """
    可控的UserLibrary桩：FaceIdentifier只用到.enabled和.match()，不需要真的
    构造UserLibrary(不需要磁盘IO)。match_fn由测试用例按需替换。
    """

    def __init__(self, enabled=True):
        self.enabled = enabled
        self.match_fn = lambda embedding: (None, None)

    def match(self, embedding):
        return self.match_fn(embedding)


for _name in ("mediapipe", "mediapipe.tasks", "mediapipe.tasks.python",
              "mediapipe.tasks.python.vision", "deepface", "ultralytics",
              "hsemotion_onnx", "hsemotion_onnx.facial_emotions"):
    if _name not in sys.modules:
        sys.modules[_name] = types.ModuleType(_name)

sys.modules["deepface"].DeepFace = _FakeDeepFace
sys.modules["ultralytics"].YOLO = object()
sys.modules["hsemotion_onnx.facial_emotions"].HSEmotionRecognizer = object()

sys.path.insert(0, ".")
import user_library
from line_b_dev import (
    FaceIdentifier,
    FACE_ID_INFER_INTERVAL_SECONDS,
    align_face_by_eyes,
    estimate_eye_centers_from_landmarks,
    FACE_LANDMARK_INDEX_LEFT_EYE_LEFT_CORNER,
    FACE_LANDMARK_INDEX_LEFT_EYE_INNER_CORNER,
    FACE_LANDMARK_INDEX_RIGHT_EYE_INNER_CORNER,
    FACE_LANDMARK_INDEX_RIGHT_EYE_RIGHT_CORNER,
)

FAKE_FACE_CROP = np.zeros((16, 16, 3), dtype=np.uint8)


print("=" * 60)
print("测试1：正常匹配 —— library.match()命中时，maybe_update()应该返回对应user_id")
print("=" * 60)
_FakeDeepFace.call_count = 0
lib1 = FakeLibrary()
lib1.match_fn = lambda embedding: ("user_a", 0.1)
fi1 = FaceIdentifier(lib1)
now = 1000.0
result1 = fi1.maybe_update(FAKE_FACE_CROP, now)
assert result1 == "user_a", f"测试1失败：期望user_a，实际{result1}"
assert fi1.recognized_user_id == "user_a"
assert fi1.last_embedding is not None
assert _FakeDeepFace.call_count == 1, "测试1失败：应该恰好调用了一次DeepFace.represent()"
print("测试1通过：正常匹配到user_a")

print()
print("=" * 60)
print("测试1b：必须先用YuNet检测对齐，再以skip把对齐脸送入ArcFace")
print("=" * 60)
assert _FakeDeepFace.last_extract_backend == user_library.RECOGNITION_DETECTOR_BACKEND
assert _FakeDeepFace.last_detector_backend == "skip"
print("测试1b通过：YuNet负责检测对齐，ArcFace只接收对齐脸")

print()
print("=" * 60)
print("测试2：reset()立即清空旧身份，并重置推理节流计时器")
print("=" * 60)
fi1.reset()
assert fi1.recognized_user_id is None
assert fi1.last_embedding is None
assert fi1.last_face_crop is None
assert fi1.identity_locked is False
assert fi1.last_infer_time == 0.0
print("测试2通过：reset()没有保留旧身份")

print()
print("=" * 60)
print("测试3：reset()之后即使离上次推理时间很近，下一帧也应该立刻触发重新推理"
      "(不用等满FACE_ID_INFER_INTERVAL_SECONDS)")
print("=" * 60)
call_count_before = _FakeDeepFace.call_count
now_soon_after = now + 0.01  # 远小于FACE_ID_INFER_INTERVAL_SECONDS
result3 = fi1.maybe_update(FAKE_FACE_CROP, now_soon_after)
assert _FakeDeepFace.call_count == call_count_before + 1, (
    "测试3失败：reset()后应该立刻重新推理一次，不受推理间隔限制"
)
assert result3 == "user_a", f"测试3失败：重新推理后应该还是匹配到user_a，实际{result3}"
print("测试3通过：reset()后下一帧立刻重新推理确认身份")

print()
print("=" * 60)
print("测试4：换人场景的自然纠正 —— reset()后如果这次的人脸其实匹配到了另一个用户，"
      "应该正确更新成新的user_id，不需要额外清空动作")
print("=" * 60)
fi1.reset()
lib1.match_fn = lambda embedding: ("user_b", 0.05)  # 这次实际上是另一个人
now4 = now_soon_after + FACE_ID_INFER_INTERVAL_SECONDS + 0.1
result4 = fi1.maybe_update(FAKE_FACE_CROP, now4)
assert result4 == "user_b", f"测试4失败：应该被match()的结果自然纠正成user_b，实际{result4}"
assert fi1.recognized_user_id == "user_b"
print("测试4通过：换人后被下一次match()自然纠正，不需要reset()提前清空")

print()
print("=" * 60)
print("测试5：陌生人场景 —— match()没命中任何库内用户时，recognized_user_id应该正确变回None"
      "(2026-07新增会话内锁定后，这类纠正只在reset()之后才会发生，见下面测试13/14，"
      "这里先reset()模拟一次新的主用户会话)")
print("=" * 60)
fi1.reset()
lib1.match_fn = lambda embedding: (None, 0.9)  # 距离太远，没匹配上任何人
now5 = now4 + FACE_ID_INFER_INTERVAL_SECONDS + 0.1
result5 = fi1.maybe_update(FAKE_FACE_CROP, now5)
assert result5 is None, f"测试5失败：没匹配上任何人时应该是None，实际{result5}"
assert fi1.recognized_user_id is None
print("测试5通过：陌生人正确识别为None，没有沿用上一次的user_b")

print()
print("=" * 60)
print("测试6：库禁用(enabled=False)时，maybe_update()直接返回None，不调用DeepFace.represent()")
print("=" * 60)
_FakeDeepFace.call_count = 0
lib_disabled = FakeLibrary(enabled=False)
fi2 = FaceIdentifier(lib_disabled)
result6 = fi2.maybe_update(FAKE_FACE_CROP, 9000.0)
assert result6 is None, "测试6失败：库禁用时应该直接返回None"
assert _FakeDeepFace.call_count == 0, "测试6失败：库禁用时不应该调用DeepFace.represent()，不该有任何推理开销"
print("测试6通过：库禁用时完全短路，没有产生任何推理开销")

print()
print("=" * 60)
print("测试7：DeepFace centerface后端'这一帧没检测到人脸'的已知bug"
      "(UnboundLocalError: boxes_np)不应该当成异常打印/传播，安静地沿用上次结果")
print("=" * 60)
lib7 = FakeLibrary()
lib7.match_fn = lambda embedding: ("user_known", 0.1)
fi7 = FaceIdentifier(lib7)


def _raise_boxes_np_bug(img):
    raise UnboundLocalError("cannot access local variable 'boxes_np' where it is not associated with a value")


_FakeDeepFace.represent_fn = staticmethod(_raise_boxes_np_bug)
result7 = fi7.maybe_update(FAKE_FACE_CROP, 10000.0)  # 不应该抛异常传播出来
assert result7 is None, f"测试7失败：这次识别失败，应该沿用初始的None，实际{result7}"
assert fi7.recognized_user_id is None
print("测试7通过：已知的centerface零检测bug被安静吞掉，不影响后续调用")

print()
print("=" * 60)
print("测试8：传入eye_points时(2026-07降低卡顿改动) —— maybe_update()应该走"
      "自己对齐+detector_backend='skip'的路径，不再调用centerface")
print("=" * 60)
_FakeDeepFace.represent_fn = staticmethod(lambda img: [{"embedding": [0.5]}])
_FakeDeepFace.call_count = 0
lib8 = FakeLibrary()
lib8.match_fn = lambda embedding: ("user_c", 0.05)
fi8 = FaceIdentifier(lib8)
fake_eye_points = ((4.0, 8.0), (12.0, 8.0))  # 双眼已经水平(左右y相同)，方便验证
result8 = fi8.maybe_update(FAKE_FACE_CROP, 20000.0, eye_points=fake_eye_points)
assert result8 == "user_c", f"测试8失败：期望user_c，实际{result8}"
assert _FakeDeepFace.last_extract_backend == user_library.RECOGNITION_DETECTOR_BACKEND
assert _FakeDeepFace.last_detector_backend == "skip"
assert _FakeDeepFace.call_count == 1, "测试8失败：应该恰好调用了一次DeepFace.represent()"
print("测试8通过：有无eye_points都统一走YuNet检测对齐后再送ArcFace")

print()
print("=" * 60)
print("测试9：eye_points缺失时(兜底路径) —— 应该退回RECOGNITION_DETECTOR_BACKEND"
      "(centerface)重新检测+对齐，行为等价于2026-07第一版修复")
print("=" * 60)
_FakeDeepFace.represent_fn = staticmethod(lambda img: [{"embedding": [0.5]}])
lib9 = FakeLibrary()
lib9.match_fn = lambda embedding: ("user_d", 0.05)
fi9 = FaceIdentifier(lib9)
result9 = fi9.maybe_update(FAKE_FACE_CROP, 30000.0, eye_points=None)
assert result9 == "user_d", f"测试9失败：期望user_d，实际{result9}"
assert _FakeDeepFace.last_extract_backend == user_library.RECOGNITION_DETECTOR_BACKEND
assert _FakeDeepFace.last_detector_backend == "skip"
print(f"测试9通过：eye_points缺失时正确退回'{_FakeDeepFace.last_detector_backend}'兜底")

print()
print("=" * 60)
print("测试10：align_face_by_eyes() —— 双眼已经水平时不应该产生旋转(输出应该"
      "跟输入一致)")
print("=" * 60)
synthetic_img = np.zeros((20, 20, 3), dtype=np.uint8)
synthetic_img[8, 4] = (255, 0, 0)   # 左眼位置画个标记像素
synthetic_img[8, 15] = (0, 255, 0)  # 右眼位置画个标记像素
aligned_no_rotation = align_face_by_eyes(synthetic_img, (4.0, 8.0), (15.0, 8.0))
assert aligned_no_rotation.shape == synthetic_img.shape, "测试10失败：旋转不应该改变画布尺寸"
assert np.array_equal(aligned_no_rotation, synthetic_img), (
    "测试10失败：双眼连线已经水平(dy=0)时，旋转角度应该是0，输出应该和输入一样"
)
print("测试10通过：双眼已水平时align_face_by_eyes()是恒等变换")

print()
print("=" * 60)
print("测试11：align_face_by_eyes() —— 双眼有夹角时，旋转后双眼连线应该变成水平"
      "(用同一个旋转矩阵反推验证，而不是断言具体像素值，避免对插值细节过度依赖)")
print("=" * 60)
left_eye = (4.0, 4.0)
right_eye = (16.0, 12.0)  # 明显有倾斜角度
tilted_img = np.zeros((20, 20, 3), dtype=np.uint8)
aligned_tilted = align_face_by_eyes(tilted_img, left_eye, right_eye)
assert aligned_tilted.shape == tilted_img.shape, "测试11失败：旋转不应该改变画布尺寸"
# 用align_face_by_eyes内部同样的角度计算逻辑，反推旋转矩阵，验证双眼连线旋转后
# 确实变成水平(y坐标相同)
import math as _math
h, w = tilted_img.shape[:2]
dx = right_eye[0] - left_eye[0]
dy = right_eye[1] - left_eye[1]
angle_deg = _math.degrees(_math.atan2(dy, dx))
rotation_matrix = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle_deg, 1.0)
pts = np.array([[left_eye, right_eye]], dtype=np.float32)
rotated_pts = cv2.transform(pts, rotation_matrix)[0]
assert abs(rotated_pts[0][1] - rotated_pts[1][1]) < 1e-4, (
    "测试11失败：旋转之后双眼的y坐标应该基本相等(连线变水平)"
)
print("测试11通过：有夹角的双眼旋转后连线变成水平")

print()
print("=" * 60)
print("测试12：estimate_eye_centers_from_landmarks() —— 用假的landmark对象验证"
      "内外角取中点、以及offset_x/offset_y换算子区域坐标是否正确")
print("=" * 60)


class _FakeLandmark:
    def __init__(self, x, y):
        self.x = x
        self.y = y


# 构造一个长度足够覆盖所有用到的索引的假landmarks列表，其余位置随便填占位对象
_num_landmarks = max(
    FACE_LANDMARK_INDEX_LEFT_EYE_LEFT_CORNER,
    FACE_LANDMARK_INDEX_LEFT_EYE_INNER_CORNER,
    FACE_LANDMARK_INDEX_RIGHT_EYE_INNER_CORNER,
    FACE_LANDMARK_INDEX_RIGHT_EYE_RIGHT_CORNER,
) + 1
fake_landmarks = [_FakeLandmark(0.0, 0.0) for _ in range(_num_landmarks)]
fake_landmarks[FACE_LANDMARK_INDEX_LEFT_EYE_LEFT_CORNER] = _FakeLandmark(0.1, 0.5)
fake_landmarks[FACE_LANDMARK_INDEX_LEFT_EYE_INNER_CORNER] = _FakeLandmark(0.3, 0.5)
fake_landmarks[FACE_LANDMARK_INDEX_RIGHT_EYE_INNER_CORNER] = _FakeLandmark(0.7, 0.5)
fake_landmarks[FACE_LANDMARK_INDEX_RIGHT_EYE_RIGHT_CORNER] = _FakeLandmark(0.9, 0.5)

crop_w, crop_h = 100, 100
left_xy, right_xy = estimate_eye_centers_from_landmarks(fake_landmarks, crop_w, crop_h)
assert abs(left_xy[0] - 20.0) < 1e-6 and abs(left_xy[1] - 50.0) < 1e-6, (
    f"测试12失败：左眼中心应该是(20, 50)((0.1+0.3)/2*100)，实际{left_xy}"
)
assert abs(right_xy[0] - 80.0) < 1e-6 and abs(right_xy[1] - 50.0) < 1e-6, (
    f"测试12失败：右眼中心应该是(80, 50)((0.7+0.9)/2*100)，实际{right_xy}"
)

# 再验证offset_x/offset_y换算子区域坐标：假设face_only_crop的左上角在大裁剪区域
# 里的偏移是(15, 20)，那么换算到face_only_crop坐标系后应该整体减掉这个偏移
left_xy_sub, right_xy_sub = estimate_eye_centers_from_landmarks(
    fake_landmarks, crop_w, crop_h, offset_x=15, offset_y=20
)
assert abs(left_xy_sub[0] - 5.0) < 1e-6 and abs(left_xy_sub[1] - 30.0) < 1e-6, (
    f"测试12失败：减掉offset后左眼中心应该是(5, 30)，实际{left_xy_sub}"
)
print("测试12通过：内外角取中点、offset换算子区域坐标都正确")

print()
print("=" * 60)
print("测试13：命中另一个已知用户时立即切换")
print("=" * 60)
_FakeDeepFace.call_count = 0
lib13 = FakeLibrary()
lib13.match_fn = lambda embedding: ("known01_id", 0.40)
fi13 = FaceIdentifier(lib13)
now13 = 40000.0
assert fi13.maybe_update(FAKE_FACE_CROP, now13) == "known01_id"
lib13.match_fn = lambda embedding: ("known02_id", 0.45)
now13 += FACE_ID_INFER_INTERVAL_SECONDS + 0.1
assert fi13.maybe_update(FAKE_FACE_CROP, now13) == "known02_id"
assert fi13.recognized_user_id == "known02_id"
assert fi13.identity_locked is True
assert fi13.pending_identity_active is False
print("测试13通过：一次有效结果就切换到known02")

print()
print("=" * 60)
print("测试14：检测到陌生人时立即清空旧ID")
print("=" * 60)
lib13.match_fn = lambda embedding: (None, 0.80)
now13 += FACE_ID_INFER_INTERVAL_SECONDS + 0.1
assert fi13.maybe_update(FAKE_FACE_CROP, now13) is None
assert fi13.recognized_user_id is None
assert fi13.identity_locked is False
assert fi13.last_embedding is not None
print("测试14通过：陌生人没有继承known02")

print()
print("=" * 60)
print("测试15：旧用户重新出现时直接恢复旧ID，不进入新用户流程")
print("=" * 60)
lib13.match_fn = lambda embedding: ("known01_id", 0.35)
now13 += FACE_ID_INFER_INTERVAL_SECONDS + 0.1
assert fi13.maybe_update(FAKE_FACE_CROP, now13) == "known01_id"
assert fi13.identity_locked is True
print("测试15通过：旧用户回来后恢复known01")

print()
print("=" * 60)
print("测试16：没有有效人脸时立即清空旧ID")
print("=" * 60)
assert fi13.maybe_update(None, now13 + 0.1) is None
assert fi13.recognized_user_id is None
assert fi13.last_embedding is None
assert fi13.identity_locked is False
print("测试16通过：无脸帧不会保留上一人的ID")

print()
print("=" * 60)
print("全部FaceIdentifier测试通过")
print("=" * 60)
