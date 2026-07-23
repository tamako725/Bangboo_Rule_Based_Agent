"""
测试脚本：回归防护2026-07修复的一个关键bug——cropped_display不能和cropped_bgr是
同一个numpy数组引用，否则draw_face_landmarks_manual()/cv2.line()画的debug标记
(绿色关键点、头部朝向线)会被烧进face_only_crop的实际像素里，而face_only_crop正是
喂给B.6表情识别(HSEmotion)、B.9手势识别、B.11人脸身份识别(SFace embedding)这三个
模型的真实输入。

背景：用户实测同一个人前后两张照片，B.11算出的余弦距离高达~0.9(远超
RECOGNITION_MATCH_THRESHOLD=0.593)，排查后发现根因不是"自己实现的对齐精度不够"，
而是这个bug——每一帧关键点位置略有不同，画出来的绿点图案也不同，这堆图案差异被
SFace当成了"这是完全不同的两张脸"，掩盖了真实的人脸特征差异。

_run_loop()这类大循环函数依赖真实摄像头/YOLO/mediapipe，不适合像其他测试那样
做行为级单测；这里改用"源码静态检查"的方式做回归防护——直接检查修复后的代码模式
(`cropped_display = cropped_bgr.copy()`)是否还在，以及hand_gesture_recognizer.
update()有没有不小心又传回带标记的cropped_display——只要以后有人不小心把.copy()
删掉、或者又把cropped_display传给手势识别，这个测试就会失败，比完全没有防护好。
"""

import re

FILES_TO_CHECK = ["line_b_dev.py", "bombu_live_demo.py"]

print("=" * 60)
print("测试1：cropped_display必须是cropped_bgr的显式副本(.copy())，不能是同一个引用")
print("=" * 60)
for filename in FILES_TO_CHECK:
    with open(filename, "r", encoding="utf-8") as f:
        source = f.read()

    # 不能再出现"cropped_display = cropped_bgr"这种裸引用赋值(后面不跟.copy())
    bare_alias_pattern = re.compile(r"cropped_display\s*=\s*cropped_bgr\s*(?!\.copy\(\))[\r\n]")
    bad_matches = bare_alias_pattern.findall(source)
    assert not bad_matches, (
        f"测试1失败：{filename}里发现cropped_display被直接赋值成cropped_bgr的裸引用"
        f"(没有.copy())，会导致debug标记画到face_only_crop里，污染下游模型输入"
    )

    # 必须存在正确的.copy()写法
    assert "cropped_display = cropped_bgr.copy()" in source, (
        f"测试1失败：{filename}里没有找到修复后的'cropped_display = cropped_bgr.copy()'写法"
    )
    print(f"测试1通过({filename})：cropped_display正确使用了.copy()，跟cropped_bgr不是同一个引用")

print()
print("=" * 60)
print("测试2：hand_gesture_recognizer.update()必须传cropped_bgr(干净画面)，"
      "不能传cropped_display(画了debug标记的画面)")
print("=" * 60)
for filename in FILES_TO_CHECK:
    with open(filename, "r", encoding="utf-8") as f:
        source = f.read()

    # 找到所有"hand_gesture_recognizer.update(\n ... \n)"或单行调用，检查第一个参数
    # 用简单的模式匹配：调用后紧跟的非None第一个参数不应该是cropped_display
    bad_call_pattern = re.compile(
        r"hand_gesture_recognizer\.update\(\s*cropped_display\s*,"
    )
    bad_calls = bad_call_pattern.findall(source)
    assert not bad_calls, (
        f"测试2失败：{filename}里hand_gesture_recognizer.update()还在用cropped_display"
        f"(带debug标记的画面)，应该改成cropped_bgr"
    )
    good_call_pattern = re.compile(
        r"hand_gesture_recognizer\.update\(\s*cropped_bgr\s*,"
    )
    assert good_call_pattern.search(source), (
        f"测试2失败：{filename}里没有找到hand_gesture_recognizer.update(cropped_bgr, ...)"
        f"这个正确调用，可能这个文件里根本没有走到这条分支(检查一下是不是文件结构变了)"
    )
    print(f"测试2通过({filename})：hand_gesture_recognizer.update()正确传入了cropped_bgr")

print()
print("=" * 60)
print("测试3：手动复现bug场景 —— 验证.copy()确实能阻止画点操作影响原数组"
      "(纯numpy/cv2语义验证，不依赖mediapipe真实模型)")
print("=" * 60)
import numpy as np
import cv2

original = np.zeros((50, 50, 3), dtype=np.uint8)
original[:] = (100, 100, 100)  # 统一填充灰色，方便后面判断有没有被污染

# 模拟bug场景：不做.copy()，直接画点
buggy_display = original
cv2.circle(buggy_display, (25, 25), 1, (0, 255, 0), -1)
assert not np.array_equal(original[25, 25], [100, 100, 100]), (
    "测试3前置条件不成立：这里应该复现出bug(原数组被污染)，如果没有污染说明测试本身写错了"
)

# 修复后的做法：先.copy()再画点
original2 = np.zeros((50, 50, 3), dtype=np.uint8)
original2[:] = (100, 100, 100)
fixed_display = original2.copy()
cv2.circle(fixed_display, (25, 25), 1, (0, 255, 0), -1)
assert np.array_equal(original2[25, 25], [100, 100, 100]), (
    "测试3失败：用了.copy()之后，原数组还是被污染了，.copy()没有起到隔离作用"
)
assert not np.array_equal(fixed_display[25, 25], [100, 100, 100]), (
    "测试3失败：fixed_display本身应该确实被画上了点，不然这个验证没有意义"
)
print("测试3通过：.copy()确实能防止debug画点操作污染原始画面数组")

print()
print("=" * 60)
print("全部cropped_display/cropped_bgr隔离回归测试通过")
print("=" * 60)
