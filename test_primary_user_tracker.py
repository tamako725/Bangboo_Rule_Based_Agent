"""
测试脚本：验证B.2主用户选择规则从"人体检测框占画面比例"改成"人脸检测框占画面比例"
之后，PrimaryUserTracker.update()的选择/延续/挑战逻辑是否符合预期(assert式，失败会抛异常)。

line_b_dev.py顶部import了mediapipe/ultralytics/deepface/hsemotion_onnx这几个
重量级依赖，但PrimaryUserTracker本身是纯Python逻辑，不需要这些库真正跑起来——
这里在import line_b_dev之前，把这几个模块名注册成空的占位模块，让import语句能
通过，不需要真的安装这些重依赖也能跑这个测试(不需要摄像头/GPU/模型文件)。
"""

import sys
import types

for _name in ("mediapipe", "mediapipe.tasks", "mediapipe.tasks.python",
              "mediapipe.tasks.python.vision", "deepface", "ultralytics",
              "hsemotion_onnx", "hsemotion_onnx.facial_emotions"):
    if _name not in sys.modules:
        sys.modules[_name] = types.ModuleType(_name)

# deepface.DeepFace / ultralytics.YOLO / hsemotion_onnx.facial_emotions.HSEmotionRecognizer
# 只是在line_b_dev.py里被"from X import Y"，占位模块本身没有这个属性会导致
# ImportError，补上占位属性即可(不会被真正调用——EmotionRecognizer()才会真的去
# 构造HSEmotionRecognizer，这个测试完全不涉及EmotionRecognizer)。
sys.modules["deepface"].DeepFace = object()
sys.modules["ultralytics"].YOLO = object()
sys.modules["hsemotion_onnx.facial_emotions"].HSEmotionRecognizer = object()

sys.path.insert(0, ".")
from line_b_dev import (
    PrimaryUserTracker, FACE_AREA_THRESHOLD, SWITCH_MARGIN, SWITCH_HYSTERESIS_SECONDS,
    LOST_TOLERANCE_SECONDS, lookup_cached_face_area_ratio, IOU_MATCH_THRESHOLD,
)


def person(bbox, area_ratio, face_area_ratio, conf=0.9):
    return {"bbox": bbox, "area_ratio": area_ratio, "face_area_ratio": face_area_ratio, "conf": conf}


print("=" * 60)
print("测试1：人体框更大但没检测到脸 vs 人体框更小但脸清晰可见 -> 应该选中有脸的那个")
print("=" * 60)
tracker = PrimaryUserTracker()
now = 1000.0
big_body_no_face = person((0, 0, 400, 800), area_ratio=0.5, face_area_ratio=0.0)
small_body_with_face = person((500, 0, 700, 500), area_ratio=0.2, face_area_ratio=0.03)
primary = tracker.update([big_body_no_face, small_body_with_face], FACE_AREA_THRESHOLD, now)
assert primary is not None and primary["bbox"] == small_body_with_face["bbox"], "测试1失败：应该选中脸清晰可见的候选人"
print("测试1通过：选中了", primary["bbox"])

print()
print("=" * 60)
print("测试2：身份延续 - 主用户短暂转头(这一帧face_area_ratio=0)，不应该丢失主用户身份")
print("=" * 60)
now += 0.2
same_body_no_face_this_frame = person(small_body_with_face["bbox"], area_ratio=0.2, face_area_ratio=0.0)
primary = tracker.update([same_body_no_face_this_frame], FACE_AREA_THRESHOLD, now)
assert primary is not None and primary["bbox"] == small_body_with_face["bbox"], "测试2失败：短暂转头不应该丢失主用户身份"
print("测试2通过：转头瞬间仍保持同一个主用户身份，bbox=", primary["bbox"])

print()
print("=" * 60)
print("测试3：真的走丢(超过LOST_TOLERANCE_SECONDS完全匹配不到人体框) -> 主用户清空")
print("=" * 60)
now += 0.1
primary = tracker.update([], FACE_AREA_THRESHOLD, now)  # 这一帧才第一次匹配失败，lost_since刚开始计时
assert primary is not None, "测试3失败：刚丢失的瞬间应该还在容忍时间内，不应立刻清空"
now += LOST_TOLERANCE_SECONDS + 0.1  # 再过够LOST_TOLERANCE_SECONDS，才真正判定为丢失
primary = tracker.update([], FACE_AREA_THRESHOLD, now)
assert primary is None, "测试3失败：超时丢失后应该清空主用户"
print("测试3通过：主用户已清空")

print()
print("=" * 60)
print("测试4：挑战者需要持续SWITCH_HYSTERESIS_SECONDS秒、且face_area_ratio超过"
      "现有主用户*SWITCH_MARGIN才能成功换人")
print("=" * 60)
tracker2 = PrimaryUserTracker()
now2 = 2000.0
user_a = person((0, 0, 200, 600), area_ratio=0.3, face_area_ratio=0.02)
primary = tracker2.update([user_a], FACE_AREA_THRESHOLD, now2)
assert primary["bbox"] == user_a["bbox"], "初始选择应该是user_a"

# user_b脸明显更突出(超过user_a的SWITCH_MARGIN倍)，但只出现一瞬间，不应该立刻换人
now2 += 0.1
user_b_strong = person((300, 0, 500, 600), area_ratio=0.25, face_area_ratio=user_a["face_area_ratio"] * SWITCH_MARGIN * 1.5)
primary = tracker2.update([user_a, user_b_strong], FACE_AREA_THRESHOLD, now2)
assert primary["bbox"] == user_a["bbox"], "测试4失败：挑战者刚出现的瞬间不应该立刻换人"

# 持续满足超过SWITCH_HYSTERESIS_SECONDS，应该换成user_b
now2 += SWITCH_HYSTERESIS_SECONDS + 0.1
primary = tracker2.update([user_a, user_b_strong], FACE_AREA_THRESHOLD, now2)
assert primary["bbox"] == user_b_strong["bbox"], "测试4失败：持续挑战够久之后应该换成user_b"
print("测试4通过：挑战者持续够久后成功换人")

print()
print("=" * 60)
print("测试5：face_area_ratio低于FACE_AREA_THRESHOLD的候选人不够格，即使人体框很大")
print("=" * 60)
tracker3 = PrimaryUserTracker()
now3 = 3000.0
huge_body_tiny_face = person((0, 0, 900, 900), area_ratio=0.8, face_area_ratio=FACE_AREA_THRESHOLD * 0.5)
primary = tracker3.update([huge_body_tiny_face], FACE_AREA_THRESHOLD, now3)
assert primary is None, "测试5失败：face_area_ratio没过阈值，不应该被选为主用户"
print("测试5通过：face_area_ratio不够阈值时不会被选中，即使人体框很大")

print()
print("=" * 60)
print("测试6：lookup_cached_face_area_ratio() —— B.2候选侦察降频的结转逻辑")
print("(2026-07新增：跳过真实侦察的帧靠这个函数结转上一次真实结果，不能简单置0，"
      "否则会破坏PrimaryUserTracker的换人挑战计时器，见该函数文档说明)")
print("=" * 60)
cache = [
    {"bbox": (100, 100, 200, 300), "face_area_ratio": 0.05},
    {"bbox": (500, 100, 600, 300), "face_area_ratio": 0.02},
]
# 6a：这一帧同一个人几乎没动(bbox跟缓存里几乎一样) -> 应该命中，结转对应的face_area_ratio
same_person_bbox = (102, 100, 202, 300)
ratio = lookup_cached_face_area_ratio(cache, same_person_bbox)
assert ratio == 0.05, f"测试6a失败：应该结转0.05，实际{ratio}"
print("测试6a通过：位置几乎没变的候选人正确结转了上一次的face_area_ratio")

# 6b：画面里新出现的人，缓存里完全没有匹配 -> 应该是0.0(等价于"还没被侦察过")
brand_new_bbox = (900, 900, 950, 950)
ratio = lookup_cached_face_area_ratio(cache, brand_new_bbox)
assert ratio == 0.0, f"测试6b失败：全新的人应该结转0.0，实际{ratio}"
print("测试6b通过：缓存里没有的新人正确返回0.0")

# 6c：IoU刚好不超过IOU_MATCH_THRESHOLD(几乎不重叠) -> 不应该被误匹配
barely_overlapping_bbox = (195, 100, 295, 300)  # 跟第一条缓存只有一点点重叠
ratio = lookup_cached_face_area_ratio(cache, barely_overlapping_bbox)
assert ratio == 0.0, (
    f"测试6c失败：IoU不够高时不应该被误匹配到无关的人身上，实际{ratio}"
)
print("测试6c通过：IoU不够高时不会误结转成别人的face_area_ratio")
print(f"(当前IOU_MATCH_THRESHOLD={IOU_MATCH_THRESHOLD}，用于参考)")

print()
print("=" * 60)
print("全部PrimaryUserTracker测试通过")
print("=" * 60)
