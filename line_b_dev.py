"""
线路B - 开发中主文件（B.2 - B.8 + B.10，Pipeline已打通）

已实现：
    B.2 人体检测 + 主用户选择（2026-07：选择标准从"人体检测框占画面的面积比例"改成
        "人脸检测框占画面的面积比例"，见PrimaryUserTracker.update()和
        compute_candidate_face_area_ratio()的说明）
    B.3 主用户帧间追踪（IoU匹配 + 丢失容忍 + 切换迟滞）
    B.4 接近/离开检测（distance_trend + distance_level，阈值已按实测校准）
    B.5 人脸检测 + 关键点提取
        改用 MediaPipe Tasks API (FaceLandmarker)，
        旧版 mp.solutions.face_mesh 在近期版本里不稳定，官方已转向Tasks API。
    B.6 表情识别（angry/happy/sad/neutral/fear/disgust/surprise/unknown）
        用DeepFace，复用B.5的关键点算紧凑人脸框，1-2Hz降频+多数投票平滑。
    B.7 对视检测（eye_contact）
        复用B.5的关键点，用OpenCV solvePnP算头部yaw/pitch角度，
        简化方案：只用头部朝向近似判断，不做虹膜级别的精细视线估计。
    B.8 摄像头遮挡检测 —— 之前这里还包含挥手/伸手检测(基于Pose手腕关键点的时间序列
        动态轨迹判断)，但那套方法在摄像头晃动/双手交叉抱胸/自然下垂等场景下误判率
        一直压不下去(尝试过肩宽归一化、几何静止区门控、CTR-GCN骨架动作识别模型等
        多版方案，见git历史)，已整体移除，改用B.9的静态手型判断承担"挥手/伸手"这个
        交互信号的角色(见下面B.9的说明)。遮挡摄像头检测部分保留，独立于人体检测。
    B.9 静态手型识别 —— 用MediaPipe自带Gesture Recognizer任务模型，识别7类
        (点赞/倒竖大拇指/比耶/握拳/张开手掌/指向/爱你手势)，输出到VisionState的
        hand_gesture/hand_gesture_score字段。张开手掌(open_palm)现在承担"用户在跟
        机器人挥手/伸手互动"这个语义信号(decision_engine.py消费)：静态手型判断不看
        运动轨迹，只看当前这一帧手是什么形状，天然不会被摄像头晃动/交叉抱胸/自然
        下垂这些静态姿态误触发(手指在这些姿态下通常是蜷起或被遮挡的，很难被识别成
        open_palm)，用它换掉原来那套基于动态轨迹的判断。代价是不再区分"挥手"和
        "伸手"这两种具体动作，只保留"发生了一次开放手掌的互动信号"这一种粒度——
        decision_engine那边本来就是把wave/reach当同一种强信号处理，语义上没有损失。
        目前只接了MediaPipe默认支持的这7类，竖中指/OK手势/双手比心/飞吻等默认模型
        不支持的手势不在这次范围内。
    B.10 输出格式：build_vision_state() 把B.2-B.9所有信号收拢成统一的VisionState结构，
        这是线路B对外交付给线路E的最终接口，控制台每秒打印一次当前状态供检查。

运行方式：
    pip install ultralytics opencv-python mediapipe deepface tf-keras numpy

    首次运行会自动下载两个模型文件：
        face_landmarker.task (人脸关键点)
        gesture_recognizer.task (B.9静态手势识别)
    需要能访问 storage.googleapis.com，下载一次后会缓存在当前目录，
    以后运行不会重复下载。
    DeepFace首次运行也会自动下载它自己的表情识别模型权重，同样只需一次。

    python line_b_dev.py

按 q 退出。
会弹出两个窗口：主画面（检测框+状态栏）+ 主用户裁剪区域（人脸关键点+头部朝向可视化）。
控制台每秒打印一次完整的VisionState结构，格式为: [VisionState] {...}
"""

import os
import math
import time
import urllib.request
from collections import deque

import cv2
import numpy as np
import mediapipe as mp
from deepface import DeepFace
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision as mp_vision
from ultralytics import YOLO

# ---------- B.2 配置区 ----------
# 2026-07更新：主用户"是不是够格"的判定标准从"人体检测框占画面比例"改成
# "人脸检测框占画面比例"，真正的选择/挑战阈值是下面的FACE_AREA_THRESHOLD。
# AREA_THRESHOLD现在只是一道预筛选："人体框占比连这个都不到的候选人，明显太小/
# 太远，直接跳过、不去花算力检测他的脸"，纯粹是省性能用的，不再是主用户的判定依据。
AREA_THRESHOLD = 0.1  # 预筛选阈值：人体检测框占画面比例低于这个值，不参与人脸侦察
FACE_AREA_THRESHOLD = 0.01   # 主用户判定阈值(占位/未实测校准)：人脸检测框占画面面积比例
                              # 至少要到这个值才有资格成为/挑战主用户。人脸天然比人体
                              # 小很多，不能直接沿用AREA_THRESHOLD=0.1这个量级。
CONF_THRESHOLD = 0.5
MODEL_NAME = "yolov8n.pt"

# ---------- B.3 配置区 ----------
IOU_MATCH_THRESHOLD = 0.3
LOST_TOLERANCE_SECONDS = 0.8
SWITCH_MARGIN = 1.2
SWITCH_HYSTERESIS_SECONDS = 1.5

# ---------- B.4 配置区 ----------
# distance_trend(接近/离开趋势)部分已按实测校准，判断依据仍是人体框高度变化，未改动。
HEIGHT_WINDOW_SECONDS = 0.7
TREND_GROWTH_THRESHOLD = 1.15
TREND_SHRINK_THRESHOLD = 0.87

# distance_level(距离档位)：2026-07更新，判断依据从"人体检测框高度占画面高度比例"
# 改成"人脸检测框面积占画面面积比例"(跟B.2主用户选择这次改用的face_area_ratio
# 口径保持一致)，数值尺度完全不同，原来按人体框高度校准的0.90/0.70/0.50不能直接
# 沿用，这里是按人脸面积比例重新猜的占位值，未实测校准，需要之后用真实数据校准。
DISTANCE_LEVEL_TOO_CLOSE = 0.5  # 2026-07更新：从0.30上调到0.5
DISTANCE_LEVEL_NEAR = 0.1
DISTANCE_LEVEL_MID = 0.02

# ---------- B.5 配置区 ----------
CROP_PADDING_RATIO = 0.25

FACE_LANDMARKER_MODEL_PATH = "face_landmarker.task"
FACE_LANDMARKER_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/latest/face_landmarker.task"
)
FACE_MIN_DETECTION_CONFIDENCE = 0.5
FACE_MIN_PRESENCE_CONFIDENCE = 0.5
FACE_MIN_TRACKING_CONFIDENCE = 0.5

# ---------- B.6 配置区 ----------
# 表情识别，7类标准FER类别，与线路C语音情绪识别的类别体系保持一致
EMOTION_INFER_INTERVAL_SECONDS = 0.6   # 推理间隔，约1.7Hz，落在文档要求的1-2Hz区间
EMOTION_SMOOTHING_WINDOW_SECONDS = 1.5 # 多数投票的时间窗口，对应文档"1-2秒窗口"
# 2026-07更新：置信度阈值不再是7类统一的一个值，也不再是两档，而是拆到接近
# 逐类：happy误判成本最低，阈值维持0.6；surprise阈值提到0.8；sad/angry/fear/
# disgust这4类误判成本最高(容易引发不必要的负面响应)，阈值提到0.9，判定最谨慎。
# neutral和其他兜底情况仍用0.6。
EMOTION_CONFIDENCE_THRESHOLD_HAPPY = 0.6      # happy
EMOTION_CONFIDENCE_THRESHOLD_SURPRISE = 0.8   # surprise
EMOTION_CONFIDENCE_THRESHOLD_NEGATIVE = 0.9   # sad/angry/fear/disgust
EMOTION_CONFIDENCE_THRESHOLD_DEFAULT = 0.6    # neutral及其他兜底情况

# ---------- B.7 配置区 ----------
# 对视检测：简化方案，只用头部朝向(yaw/pitch)近似判断，不做虹膜级别精细视线估计
EYE_CONTACT_YAW_THRESHOLD_DEG = 20.0    # 左右朝向阈值，对应文档"建议15-20度起调"
EYE_CONTACT_PITCH_THRESHOLD_DEG = 15.0  # 上下朝向阈值，对应文档"建议10-15度起调"
EYE_CONTACT_SMOOTHING_WINDOW_SECONDS = 0.5  # 短窗口平滑，对应文档"5-10Hz输出，短窗口平滑"

# 通用3D人脸模型点(任意单位，只用于解算相对旋转角度，不代表真实物理尺寸)
# 这是头部姿态估计里常用的标准6点模型
FACE_MODEL_POINTS_3D = np.array([
    (0.0, 0.0, 0.0),           # 鼻尖
    (0.0, -330.0, -65.0),      # 下巴
    (-225.0, 170.0, -135.0),   # 左眼左角
    (225.0, 170.0, -135.0),    # 右眼右角
    (-150.0, -150.0, -125.0),  # 左嘴角
    (150.0, -150.0, -125.0),   # 右嘴角
], dtype="double")

# 对应上面6个3D点，在MediaPipe 468点人脸网格里的关键点索引(社区常用的标准映射)
FACE_LANDMARK_INDEX_NOSE_TIP = 1
FACE_LANDMARK_INDEX_CHIN = 152
FACE_LANDMARK_INDEX_LEFT_EYE_LEFT_CORNER = 33
FACE_LANDMARK_INDEX_RIGHT_EYE_RIGHT_CORNER = 263
FACE_LANDMARK_INDEX_LEFT_MOUTH_CORNER = 61
FACE_LANDMARK_INDEX_RIGHT_MOUTH_CORNER = 291

# ---------- B.9 配置区 ----------
# 静态手型识别(点赞/倒竖大拇指/比耶/握拳/张开手掌/指向/爱你手势)，用MediaPipe
# 自带的Gesture Recognizer任务模型，直接对"静态手型"分类(手指摆成什么形状)，
# 输出到VisionState的"hand_gesture"/"hand_gesture_score"字段。
#
# 张开手掌(open_palm)承担了原来B.8(已移除)的"挥手/伸手互动信号"角色，
# 见文件顶部docstring的说明。
#
# 默认模型能识别7类(不含"未识别到手势"这个兜底类)：
#   Closed_Fist(握拳) / Open_Palm(张开手掌) / Pointing_Up(指向) /
#   Thumb_Down(倒竖大拇指) / Thumb_Up(点赞) / Victory(比耶) / ILoveYou(爱你手势，形状接近比心)
# 竖中指/OK手势/双手比心/飞吻等默认模型不支持的手势，不在这次范围内(后续如果需要，
# 要么额外训练自定义手势分类器，要么走云端VLM兜底，这次先只接默认这7类)。
GESTURE_RECOGNIZER_MODEL_PATH = "gesture_recognizer.task"
GESTURE_RECOGNIZER_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/gesture_recognizer/"
    "gesture_recognizer/float16/latest/gesture_recognizer.task"
)
HAND_GESTURE_MIN_HAND_DETECTION_CONFIDENCE = 0.5
HAND_GESTURE_MIN_HAND_PRESENCE_CONFIDENCE = 0.5
HAND_GESTURE_MIN_TRACKING_CONFIDENCE = 0.5
HAND_GESTURE_MIN_SCORE = 0.6   # 模型给出的类别置信度低于这个值时当成"none"，避免模型犹豫不决
                                # 时给出的低置信度类别污染下游判断(占位值，需实测校准)
HAND_GESTURE_SMOOTHING_WINDOW_SECONDS = 0.5  # 短窗口多数投票平滑，跟B.6/B.7/B.8同样的做法，
                                # 避免单帧误判导致手势标签来回跳变

# MediaPipe原始类别名 -> 项目内统一使用的手势标签(snake_case，跟gesture字段的wave/reach/
# none/cover_camera风格保持一致)。"Unknown"是模型本身在极低置信度时可能给出的类别，
# 这里跟"None"一起统一映射成"none"，不额外区分。
HAND_GESTURE_CATEGORY_MAP = {
    "None": "none",
    "Unknown": "none",
    "Closed_Fist": "fist",
    "Open_Palm": "open_palm",
    "Pointing_Up": "pointing_up",
    "Thumb_Down": "thumbs_down",
    "Thumb_Up": "thumbs_up",
    "Victory": "victory",
    "ILoveYou": "love_you",
}

# 遮挡摄像头：纯图像统计特征，不依赖任何关键点检测，且要在全画面上跑
# (遮挡整个镜头时，人体检测本身也会失效，不能依赖裁剪区域)
#
# 实测反馈(务必看)：原来把"person检测连续失败"当成跟另外3个图像信号平级的投票项，
# 导致空房间/没人在画面里(完全正常的场景，不代表遮挡)时白送1票，只需要肤色HSV
# 这种粗糙阈值再蹭上1票(木门框/暖色墙面/海报肤色配色都很容易误触发)，就跨过
# MIN_SIGNALS=2误判成cover_camera。person检测失败只是"镜头真被挡住时会伴随发生的
# 副作用"，不该被当成能独立触发遮挡判定的证据，现在只保留在debug_info里参考，
# 不再计入投票，只用真正跟"镜头被挡住"直接相关的3个图像信号(亮度骤降/清晰度骤降/
# 肤色占比骤增)投票判定。
OCCLUSION_BRIGHTNESS_DROP_RATIO = 0.5   # 当前亮度低于基线均值的这个比例，算骤降(占位，需实测)
OCCLUSION_BLUR_VARIANCE_THRESHOLD = 50.0  # Laplacian方差低于这个值，算模糊/失焦(占位，需实测)
OCCLUSION_SKIN_RATIO_THRESHOLD = 0.6    # 肤色像素占比超过这个值，算异常(占位，需实测)
OCCLUSION_DETECTION_FAIL_STREAK = 5     # 连续这么多帧person检测失败，仅记录在debug_info里，
                                         # 不计入投票(原因见上面的实测反馈)
OCCLUSION_MIN_SIGNALS = 2               # 3个图像信号里至少命中这么多个才判定遮挡，避免单一指标误判
OCCLUSION_BASELINE_EMA_ALPHA = 0.05     # 亮度基线的指数滑动平均系数
OCCLUSION_BASELINE_MAX_STALE_SECONDS = 20.0  # 亮度基线最长冻结这么久(遮挡期间不更新基线，
                                         # 避免被异常低亮度污染)，超过这个时长还没解除遮挡判定，
                                         # 强制用当前亮度重新校准基线，防止一次误判后基线
                                         # 永久冻结、导致误判自我锁定再也解不开(这次这个截图
                                         # 场景疑似就是卡在了这种自锁状态)


def ensure_face_landmarker_model():
    """首次运行时自动下载人脸关键点模型文件，之后运行直接复用本地缓存"""
    if not os.path.exists(FACE_LANDMARKER_MODEL_PATH):
        print("首次运行，下载人脸关键点模型...")
        urllib.request.urlretrieve(FACE_LANDMARKER_MODEL_URL, FACE_LANDMARKER_MODEL_PATH)
        print(f"下载完成: {FACE_LANDMARKER_MODEL_PATH}")


def ensure_gesture_recognizer_model():
    """首次运行时自动下载静态手势识别模型文件(B.9)，之后运行直接复用本地缓存"""
    if not os.path.exists(GESTURE_RECOGNIZER_MODEL_PATH):
        print("首次运行，下载手势识别模型...")
        urllib.request.urlretrieve(GESTURE_RECOGNIZER_MODEL_URL, GESTURE_RECOGNIZER_MODEL_PATH)
        print(f"下载完成: {GESTURE_RECOGNIZER_MODEL_PATH}")


def reconnect_camera_with_retry(camera_index: int = 0):
    """
    摄像头读取失败(设备被拔出/系统休眠唤醒后驱动异常/被其他程序抢占等)后，不断尝试
    重新打开摄像头，而不是让调用方直接崩溃退出——道理跟D线串口的
    reconnect_serial_with_retry()(见line_d_dev.py)完全一样，这两处是同一类"外部
    硬件I/O瞬时故障不该让整个进程挂掉"的问题。

    重试间隔指数退避(1s -> 2s -> 4s -> ... 封顶10s)，避免设备真的拔出不用时还在
    疯狂重试刷屏；重新打开成功后会打印一条明确提示。这个函数不会返回失败(只会
    不断重试)，只在收到KeyboardInterrupt时才会往外抛，交给调用方处理退出。
    """
    wait_seconds = 1.0
    while True:
        time.sleep(wait_seconds)
        cap = cv2.VideoCapture(camera_index)
        if cap.isOpened():
            print(f"[{time.strftime('%H:%M:%S')}] 摄像头重连成功。\n")
            return cap
        cap.release()
        print(f"[{time.strftime('%H:%M:%S')}] 摄像头重连失败，{wait_seconds:.0f}秒后重试...")
        wait_seconds = min(wait_seconds * 2, 10.0)


def compute_area_ratio(bbox, frame_width, frame_height):
    x1, y1, x2, y2 = bbox
    box_area = (x2 - x1) * (y2 - y1)
    frame_area = frame_width * frame_height
    return box_area / frame_area


def compute_bbox_height(bbox):
    x1, y1, x2, y2 = bbox
    return y2 - y1


def compute_iou(bbox1, bbox2):
    x1_1, y1_1, x2_1, y2_1 = bbox1
    x1_2, y1_2, x2_2, y2_2 = bbox2

    inter_x1 = max(x1_1, x1_2)
    inter_y1 = max(y1_1, y1_2)
    inter_x2 = min(x2_1, x2_2)
    inter_y2 = min(y2_1, y2_2)

    inter_area = max(0, inter_x2 - inter_x1) * max(0, inter_y2 - inter_y1)
    if inter_area == 0:
        return 0.0

    area1 = (x2_1 - x1_1) * (y2_1 - y1_1)
    area2 = (x2_2 - x1_2) * (y2_2 - y1_2)
    union_area = area1 + area2 - inter_area

    return inter_area / union_area if union_area > 0 else 0.0


def crop_primary_user_region(frame, bbox, padding_ratio=CROP_PADDING_RATIO):
    frame_h, frame_w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1
    pad_w = w * padding_ratio
    pad_h = h * padding_ratio

    crop_x1 = max(0, int(x1 - pad_w))
    crop_y1 = max(0, int(y1 - pad_h))
    crop_x2 = min(frame_w, int(x2 + pad_w))
    crop_y2 = min(frame_h, int(y2 + pad_h))

    return (crop_x1, crop_y1, crop_x2, crop_y2)


def detect_face_landmarks(frame, crop_box, face_landmarker, timestamp_ms):
    """
    在裁剪区域内跑人脸关键点检测 (Tasks API版本)。
    检测不到人脸时返回 (cropped, None)，不抛异常。

    返回: (cropped_bgr_image, landmarks或None)
        landmarks是一个列表，每个元素有 .x .y .z 属性(0-1归一化坐标，相对裁剪区域)
    """
    cx1, cy1, cx2, cy2 = crop_box
    cropped = frame[cy1:cy2, cx1:cx2]

    if cropped.size == 0:
        return cropped, None

    rgb_cropped = cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_cropped)

    result = face_landmarker.detect_for_video(mp_image, timestamp_ms)

    if not result.face_landmarks:
        return cropped, None

    # num_faces=1，只会有一张脸
    landmarks = result.face_landmarks[0]
    return cropped, landmarks


def draw_face_landmarks_manual(image, landmarks):
    """
    手动画关键点(小圆点)，不依赖mp.solutions.drawing_utils。
    landmarks坐标是相对image尺寸的0-1归一化值。
    """
    h, w = image.shape[:2]
    for lm in landmarks:
        x = int(lm.x * w)
        y = int(lm.y * h)
        cv2.circle(image, (x, y), 1, (0, 255, 0), -1)


def compute_face_bbox_from_landmarks(landmarks, image_width, image_height, margin_ratio=0.1):
    """
    对应文档 B.6：复用B.5已提取的人脸关键点，算出一个比人体检测框更紧凑精确的人脸框，
    喂给DeepFace时可以用 detector_backend='skip'，避免DeepFace内部再检测一次人脸。
    """
    xs = [lm.x for lm in landmarks]
    ys = [lm.y for lm in landmarks]
    x1 = min(xs) * image_width
    y1 = min(ys) * image_height
    x2 = max(xs) * image_width
    y2 = max(ys) * image_height

    w = x2 - x1
    h = y2 - y1
    x1 -= w * margin_ratio
    x2 += w * margin_ratio
    y1 -= h * margin_ratio
    y2 += h * margin_ratio

    x1 = max(0, int(x1))
    y1 = max(0, int(y1))
    x2 = min(image_width, int(x2))
    y2 = min(image_height, int(y2))
    return (x1, y1, x2, y2)


def detect_candidate_face_bbox(frame, body_bbox, face_scout_landmarker):
    """
    对应B.2主用户选择：在某个候选人体框(body_bbox)的裁剪区域内跑一次性人脸检测，
    返回这张脸在整张画面(frame)坐标系下的检测框；检测不到脸时返回None。

    这里特意用一个独立的、IMAGE运行模式(无时序状态、不要求时间戳递增)的
    face_scout_landmarker实例，跟服务于"已经选定的主用户"的B.5那个VIDEO模式
    face_landmarker实例完全分开：B.5那个实例靠时间戳连续性做关键点时序平滑，
    是专门喂给同一个人连续帧的；如果拿它去交替检测好几个不同候选人的裁剪画面，
    会打乱它内部的时序假设，连带污染B.6(表情)/B.7(对视)真正在用的关键点稳定性。
    候选人脸侦察只是"这一帧这个人的脸大概占多大"，不需要时序平滑，用无状态的
    IMAGE模式实例反而更合适、也更干净。
    """
    crop_box = crop_primary_user_region(frame, body_bbox)
    cx1, cy1, cx2, cy2 = crop_box
    cropped = frame[cy1:cy2, cx1:cx2]
    if cropped.size == 0:
        return None

    rgb_cropped = cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_cropped)
    result = face_scout_landmarker.detect(mp_image)

    if not result.face_landmarks:
        return None

    landmarks = result.face_landmarks[0]  # num_faces=1，只会有一张脸
    crop_h, crop_w = cropped.shape[:2]
    face_x1, face_y1, face_x2, face_y2 = compute_face_bbox_from_landmarks(landmarks, crop_w, crop_h)

    # 上面算出的坐标是相对裁剪区域的，加回裁剪区域左上角的偏移，换算成整张画面坐标
    return (cx1 + face_x1, cy1 + face_y1, cx1 + face_x2, cy1 + face_y2)


def compute_candidate_face_area_ratio(frame, body_bbox, face_scout_landmarker, frame_width, frame_height):
    """
    算出某个候选人体框对应的人脸检测框占整个画面的面积比例(供PrimaryUserTracker
    评判"谁够格成为/挑战主用户"用，见该类文档说明)。检测不到脸时返回0.0，不编造数值。
    """
    face_bbox = detect_candidate_face_bbox(frame, body_bbox, face_scout_landmarker)
    if face_bbox is None:
        return 0.0
    return compute_area_ratio(face_bbox, frame_width, frame_height)


class EmotionRecognizer:
    """
    对应文档 B.6：表情识别 (angry/happy/sad/neutral/fear/disgust/surprise/unknown)。
    - 不是每帧都跑DeepFace，按 EMOTION_INFER_INTERVAL_SECONDS 降频
    - 在 EMOTION_SMOOTHING_WINDOW_SECONDS 窗口内做多数投票，避免逐帧输出抖动
    - 置信度低于阈值时输出 unknown，阈值接近逐类设置(见maybe_update()里的判断)：
      happy用EMOTION_CONFIDENCE_THRESHOLD_HAPPY=0.6，
      surprise用EMOTION_CONFIDENCE_THRESHOLD_SURPRISE=0.8，
      sad/angry/fear/disgust用EMOTION_CONFIDENCE_THRESHOLD_NEGATIVE=0.9(最谨慎)
    """

    def __init__(self):
        self.last_infer_time = 0.0
        self.vote_history = deque()   # [(timestamp, emotion_label), ...]
        self.current_emotion = "unknown"

    def reset(self):
        """主用户身份发生变化时调用，避免上一个人的表情数据污染新人的判断"""
        self.vote_history.clear()
        self.last_infer_time = 0.0
        self.current_emotion = "unknown"

    def _majority_vote(self):
        if not self.vote_history:
            return "unknown"
        counts = {}
        for _, label in self.vote_history:
            counts[label] = counts.get(label, 0) + 1
        return max(counts, key=counts.get)

    def maybe_update(self, face_crop_bgr, now):
        """
        每帧调用一次。face_crop_bgr 为None时代表这一帧没检测到人脸。
        返回当前平滑后的情绪标签。
        """
        if face_crop_bgr is None or face_crop_bgr.size == 0:
            # 没有人脸，不产生新的投票样本，但已有的窗口历史继续保留一小段时间，
            # 直接让多数投票结果自然过期，不做特殊处理
            self.current_emotion = self._majority_vote()
            return self.current_emotion

        if now - self.last_infer_time < EMOTION_INFER_INTERVAL_SECONDS:
            return self.current_emotion  # 还没到推理间隔，复用上次的平滑结果

        self.last_infer_time = now

        label = "unknown"
        try:
            results = DeepFace.analyze(
                img_path=face_crop_bgr,
                actions=["emotion"],
                detector_backend="skip",   # 已经用mediapipe关键点裁好了，跳过DeepFace内部检测
                enforce_detection=False,
            )
            result = results[0] if isinstance(results, list) else results
            emotion_probs = result["emotion"]  # dict: {"angry": 12.3, "happy": 60.1, ...} 单位是百分比
            dominant = max(emotion_probs, key=emotion_probs.get)
            confidence = emotion_probs[dominant] / 100.0
            # 2026-07更新：阈值拆到接近逐类，不再是两档。
            if dominant == "happy":
                threshold = EMOTION_CONFIDENCE_THRESHOLD_HAPPY
            elif dominant == "surprise":
                threshold = EMOTION_CONFIDENCE_THRESHOLD_SURPRISE
            elif dominant in ("sad", "angry", "fear", "disgust"):
                threshold = EMOTION_CONFIDENCE_THRESHOLD_NEGATIVE
            else:
                threshold = EMOTION_CONFIDENCE_THRESHOLD_DEFAULT
            if confidence >= threshold:
                label = dominant
        except Exception as e:
            print(f"表情识别出错(跳过这一次): {e}")

        now_vote_time = time.time()
        self.vote_history.append((now_vote_time, label))
        while self.vote_history and now_vote_time - self.vote_history[0][0] > EMOTION_SMOOTHING_WINDOW_SECONDS:
            self.vote_history.popleft()

        self.current_emotion = self._majority_vote()
        return self.current_emotion


def rotation_vector_to_euler_angles(rotation_vector):
    """
    把solvePnP解出的旋转向量转成欧拉角(pitch, yaw, roll)，单位是度。
    """
    rotation_matrix, _ = cv2.Rodrigues(rotation_vector)
    sy = math.sqrt(rotation_matrix[0, 0] ** 2 + rotation_matrix[1, 0] ** 2)
    singular = sy < 1e-6

    if not singular:
        pitch = math.atan2(rotation_matrix[2, 1], rotation_matrix[2, 2])
        yaw = math.atan2(-rotation_matrix[2, 0], sy)
        roll = math.atan2(rotation_matrix[1, 0], rotation_matrix[0, 0])
    else:
        pitch = math.atan2(-rotation_matrix[1, 2], rotation_matrix[1, 1])
        yaw = math.atan2(-rotation_matrix[2, 0], sy)
        roll = 0.0

    return math.degrees(pitch), math.degrees(yaw), math.degrees(roll)


def compute_head_pose(landmarks, crop_width, crop_height):
    """
    对应文档 B.7：复用B.5的人脸关键点，用solvePnP解算头部朝向。
    返回一个dict，失败(比如某个关键点索引越界)时返回None：
        {
            "yaw": 左右朝向角度(度)，正负号取决于solvePnP内部约定，重点看绝对值,
            "pitch": 上下朝向角度(度),
            "roll": 头部倾斜角度(度)，B.7暂时用不上，先算出来留着,
            "nose_2d": 鼻尖在裁剪图像里的2D像素坐标,
            "direction_end_2d": 头部朝向延伸出去的一个点，用于画方向指示线,
        }
    """
    try:
        image_points = np.array([
            (landmarks[FACE_LANDMARK_INDEX_NOSE_TIP].x * crop_width,
             landmarks[FACE_LANDMARK_INDEX_NOSE_TIP].y * crop_height),
            (landmarks[FACE_LANDMARK_INDEX_CHIN].x * crop_width,
             landmarks[FACE_LANDMARK_INDEX_CHIN].y * crop_height),
            (landmarks[FACE_LANDMARK_INDEX_LEFT_EYE_LEFT_CORNER].x * crop_width,
             landmarks[FACE_LANDMARK_INDEX_LEFT_EYE_LEFT_CORNER].y * crop_height),
            (landmarks[FACE_LANDMARK_INDEX_RIGHT_EYE_RIGHT_CORNER].x * crop_width,
             landmarks[FACE_LANDMARK_INDEX_RIGHT_EYE_RIGHT_CORNER].y * crop_height),
            (landmarks[FACE_LANDMARK_INDEX_LEFT_MOUTH_CORNER].x * crop_width,
             landmarks[FACE_LANDMARK_INDEX_LEFT_MOUTH_CORNER].y * crop_height),
            (landmarks[FACE_LANDMARK_INDEX_RIGHT_MOUTH_CORNER].x * crop_width,
             landmarks[FACE_LANDMARK_INDEX_RIGHT_MOUTH_CORNER].y * crop_height),
        ], dtype="double")
    except IndexError:
        return None

    # 没有真实相机标定参数，用图像尺寸近似估算焦距，够用于粗略的角度判断
    focal_length = crop_width
    center = (crop_width / 2.0, crop_height / 2.0)
    camera_matrix = np.array([
        [focal_length, 0, center[0]],
        [0, focal_length, center[1]],
        [0, 0, 1],
    ], dtype="double")
    dist_coeffs = np.zeros((4, 1))

    success, rotation_vector, translation_vector = cv2.solvePnP(
        FACE_MODEL_POINTS_3D, image_points, camera_matrix, dist_coeffs,
        flags=cv2.SOLVEPNP_ITERATIVE,
    )
    if not success:
        return None

    pitch, yaw, roll = rotation_vector_to_euler_angles(rotation_vector)

    # 已知问题：这套6点模型+SOLVEPNP_ITERATIVE，对近似平面的6点配置存在解算歧义，
    # 正对摄像头时pitch有时会解出接近±180度的等价解(数学上合法，物理含义是"翻转"了)。
    # 做归一化修正：把落在±90度外的值折回正常范围，落在-90到90之间才是符合直觉的角度。
    if pitch < -90:
        pitch += 180
    elif pitch > 90:
        pitch -= 180

    # 算一条从鼻尖指向头部朝向的线，纯粹用于可视化调试，方便你现场判断阈值合不合理
    nose_end_point_3d = np.array([(0.0, 0.0, 1000.0)])
    nose_end_point_2d, _ = cv2.projectPoints(
        nose_end_point_3d, rotation_vector, translation_vector, camera_matrix, dist_coeffs
    )

    nose_2d = (int(image_points[0][0]), int(image_points[0][1]))
    direction_end_2d = (int(nose_end_point_2d[0][0][0]), int(nose_end_point_2d[0][0][1]))

    return {
        "yaw": yaw,
        "pitch": pitch,
        "roll": roll,
        "nose_2d": nose_2d,
        "direction_end_2d": direction_end_2d,
    }


class EyeContactDetector:
    """
    对应文档 B.7：对视检测。
    - 用solvePnP算出的yaw/pitch跟阈值比较，得到"这一帧"是否在对视
    - 在 EYE_CONTACT_SMOOTHING_WINDOW_SECONDS 窗口内做多数投票，避免true/false来回跳
    """

    def __init__(self):
        self.vote_history = deque()  # [(timestamp, bool), ...]
        self.current_eye_contact = False

    def reset(self):
        """主用户身份变化时调用"""
        self.vote_history.clear()
        self.current_eye_contact = False

    def _trim_history(self, now):
        while self.vote_history and now - self.vote_history[0][0] > EYE_CONTACT_SMOOTHING_WINDOW_SECONDS:
            self.vote_history.popleft()

    def _majority_vote(self):
        if not self.vote_history:
            return False
        true_count = sum(1 for _, v in self.vote_history if v)
        return true_count > len(self.vote_history) / 2

    def update(self, landmarks, crop_width, crop_height, now):
        """
        每帧调用一次。landmarks为None时代表没检测到人脸。
        返回 (eye_contact_bool, head_pose_dict或None)
        head_pose_dict在成功解算时返回，用于主循环画方向指示线/显示角度数值。
        """
        if landmarks is None:
            self._trim_history(now)
            self.current_eye_contact = self._majority_vote()
            return self.current_eye_contact, None

        head_pose = compute_head_pose(landmarks, crop_width, crop_height)
        if head_pose is None:
            self._trim_history(now)
            self.current_eye_contact = self._majority_vote()
            return self.current_eye_contact, None

        raw_eye_contact = (
            abs(head_pose["yaw"]) < EYE_CONTACT_YAW_THRESHOLD_DEG
            and abs(head_pose["pitch"]) < EYE_CONTACT_PITCH_THRESHOLD_DEG
        )
        self.vote_history.append((now, raw_eye_contact))
        self._trim_history(now)
        self.current_eye_contact = self._majority_vote()
        return self.current_eye_contact, head_pose


def compute_brightness(image_bgr):
    """画面平均亮度，对应文档B.8遮挡检测里的"亮度骤降"信号"""
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    return float(gray.mean())


def compute_laplacian_variance(image_bgr):
    """
    清晰度指标(Laplacian方差)，对应文档B.8"清晰度骤降(物体贴近镜头会严重失焦)"信号。
    值越小代表画面越模糊。
    """
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def compute_skin_ratio(image_bgr):
    """
    肤色像素占比(粗略HSV阈值判断，不追求精确)，
    对应文档B.8"肤色像素占比骤增(颜色直方图判断)"信号。

    实测反馈：原来的范围(S下限30、H上限25)太宽，木门框/暖色墙面/浅色木质家具这类
    常见室内暖色调很容易被一并算进"肤色"，导致空房间也能被判定成高肤色占比、
    误触发遮挡。收紧到S下限60(排除低饱和度的浅木色/米白墙面这类"发灰"的暖色)、
    H上限20(缩小色相范围，更贴近典型肤色而不是泛泛的橙棕色系)，减少这类误判。
    仍然是粗糙阈值，不是精确肤色分割，指望它能完全不误判不现实。
    """
    hsv = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2HSV)
    lower_skin = np.array([0, 60, 60], dtype=np.uint8)
    upper_skin = np.array([20, 180, 255], dtype=np.uint8)
    mask = cv2.inRange(hsv, lower_skin, upper_skin)
    return float(np.count_nonzero(mask)) / mask.size


class CameraOcclusionDetector:
    """
    对应文档 B.8：遮挡摄像头检测。
    纯图像统计特征，不依赖任何关键点检测；在全画面上跑(不是裁剪区域)，
    因为遮挡整个镜头时，人体检测本身也会失效，裁剪区域可能根本不存在。

    投票信号：亮度骤降 / 清晰度骤降 / 肤色像素占比骤增，这3个才是真正跟"镜头被
    实物挡住"直接相关的图像特征，至少命中 OCCLUSION_MIN_SIGNALS 个才判定为遮挡。

    person检测连续失败(detection_fail_streak)不计入投票——它只是"镜头真被挡住时
    会伴随发生的副作用"，不是能独立证明遮挡的证据：画面里没有人是完全正常的场景
    (没人在摄像头前、人刚好走出画面等)，如果把这个也算一票，相当于没人在画面里
    时就已经"白送"了一票，只需要另外1个信号误触发(比如肤色阈值被木门框/暖色墙面
    蹭到)就会跨过MIN_SIGNALS判定成遮挡——这正是实测中空房间被误判成cover_camera
    的根因。这个字段仍然会计算并保留在debug_info里，只是不参与投票。
    """

    def __init__(self):
        self.brightness_baseline = None  # 亮度基线，指数滑动平均，只在没遮挡时更新
        self.detection_fail_streak = 0
        self._baseline_frozen_since = None  # 基线开始被冻结(判定为遮挡)的时间点，
                                             # 用于OCCLUSION_BASELINE_MAX_STALE_SECONDS超时强制校准

    def update(self, frame, person_present, now):
        """
        每帧调用一次。
        返回 (is_occluded_bool, debug_info_dict)
        """
        if not person_present:
            self.detection_fail_streak += 1
        else:
            self.detection_fail_streak = 0

        brightness = compute_brightness(frame)
        blur_variance = compute_laplacian_variance(frame)
        skin_ratio = compute_skin_ratio(frame)

        if self.brightness_baseline is None:
            self.brightness_baseline = brightness

        signals_hit = 0
        if self.brightness_baseline > 0 and brightness < self.brightness_baseline * OCCLUSION_BRIGHTNESS_DROP_RATIO:
            signals_hit += 1
        if blur_variance < OCCLUSION_BLUR_VARIANCE_THRESHOLD:
            signals_hit += 1
        if skin_ratio > OCCLUSION_SKIN_RATIO_THRESHOLD:
            signals_hit += 1

        is_occluded = signals_hit >= OCCLUSION_MIN_SIGNALS

        # 基线更新：正常情况下只在没有遮挡时更新，避免遮挡期间的异常低亮度污染了
        # "正常"基线。但如果一直被判定为遮挡(不管是真遮挡还是误判)超过
        # OCCLUSION_BASELINE_MAX_STALE_SECONDS，强制用当前亮度重新校准基线——
        # 否则基线一旦被冻结就再也没有机会更新，如果是误判(比如光线本身缓慢变化
        # 导致基线逐渐偏离现实)，会陷入"基线跟现实差距越来越大->更容易触发亮度骤降
        # 信号->一直判定为遮挡->基线永远没机会更新"的自锁死循环，真遮挡持续这么久
        # 也不太可能是"手一直按着不放"，重新校准更合理。
        if not is_occluded:
            self._baseline_frozen_since = None
            alpha = OCCLUSION_BASELINE_EMA_ALPHA
            self.brightness_baseline = (1 - alpha) * self.brightness_baseline + alpha * brightness
        else:
            if self._baseline_frozen_since is None:
                self._baseline_frozen_since = now
            elif now - self._baseline_frozen_since >= OCCLUSION_BASELINE_MAX_STALE_SECONDS:
                self.brightness_baseline = brightness
                self._baseline_frozen_since = now

        debug_info = {
            "brightness": brightness,
            "blur_variance": blur_variance,
            "skin_ratio": skin_ratio,
            "signals_hit": signals_hit,
            "detection_fail_streak": self.detection_fail_streak,  # 仅供调试参考，不参与投票
        }
        return is_occluded, debug_info


class HandGestureRecognizer:
    """
    对应文档 B.9：静态手型识别。
    用MediaPipe Gesture Recognizer任务模型，直接对"手指摆成什么形状"分类。
    张开手掌(open_palm)承担了原来B.8(已移除，见文件顶部docstring)的"挥手/伸手互动
    信号"角色，由decision_engine.py消费。

    默认模型能识别的类别见 HAND_GESTURE_CATEGORY_MAP，模型本身还会输出"None"(没检测到
    明确手势，但检测到了手)以及检测不到手的情况(result.gestures为空列表)，两者都统一
    映射成本项目的"none"标签。

    低置信度(< HAND_GESTURE_MIN_SCORE)的分类结果也当成"none"处理，不采纳模型犹豫不决
    时给出的低置信度类别。

    最终输出结果用短窗口多数投票平滑，跟B.6/B.7/B.8一致的做法，避免单帧误判导致标签
    来回跳变。
    """

    def __init__(self, recognizer):
        self._recognizer = recognizer
        self.vote_history = deque()  # [(timestamp, label), ...]
        self.current_gesture = "none"
        self.current_score = 0.0

    def reset(self):
        """主用户身份变化时调用，避免上一个人的手势数据污染新人的判断"""
        self.vote_history.clear()
        self.current_gesture = "none"
        self.current_score = 0.0

    def _majority_label(self):
        if not self.vote_history:
            return "none"
        counts = {}
        for _, label in self.vote_history:
            counts[label] = counts.get(label, 0) + 1
        return max(counts, key=counts.get)

    def _trim(self, now):
        while self.vote_history and now - self.vote_history[0][0] > HAND_GESTURE_SMOOTHING_WINDOW_SECONDS:
            self.vote_history.popleft()

    def update(self, cropped_bgr, now, timestamp_ms):
        """
        每帧调用一次。cropped_bgr为None(或空)代表这一帧没有可用画面(比如没有主用户/
        摄像头被遮挡)，直接产生一个"none"样本，不跳过、不报错。
        返回 (手势标签, 这一帧原始识别的置信度分数——注意是"这一帧"的原始分数，不是
        平滑后标签对应的分数，仅供调试参考)。
        """
        raw_label = "none"
        raw_score = 0.0

        if cropped_bgr is not None and cropped_bgr.size > 0:
            rgb_cropped = cv2.cvtColor(cropped_bgr, cv2.COLOR_BGR2RGB)
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_cropped)
            result = self._recognizer.recognize_for_video(mp_image, timestamp_ms)

            if result.gestures:
                # num_hands=1，只会有一只手的识别结果
                top_category = result.gestures[0][0]
                raw_score = top_category.score
                if raw_score >= HAND_GESTURE_MIN_SCORE:
                    raw_label = HAND_GESTURE_CATEGORY_MAP.get(top_category.category_name, "none")

        self.current_score = raw_score
        self.vote_history.append((now, raw_label))
        self._trim(now)
        self.current_gesture = self._majority_label()
        return self.current_gesture, raw_score


def build_vision_state(person_present, primary_user, tracker, distance_trend, distance_level,
                        face_detected, face_emotion, eye_contact, gesture,
                        hand_gesture="none", hand_gesture_score=0.0):
    """
    对应文档 B.10：把B.2-B.9散落的各路信号，收拢成统一的VisionState输出结构。
    这是线路B对外交付给线路E的最终接口，字段定义跟文档保持一致。

    不确定/没检测到时的字段统一用 unknown/none/False，不编造看似确定的值，
    这条原则贯穿整个线路B，这里做最后一次汇总检查。

    gesture字段：B.8的挥手/伸手动态判断已移除，现在这个字段只会是"cover_camera"或
    "none"(遮挡摄像头状态)。挥手/伸手互动信号改由hand_gesture=="open_palm"承担，
    decision_engine.py消费的是hand_gesture这个字段，不是gesture。
    """
    primary_user_detected = primary_user is not None

    if primary_user_detected:
        # 用主用户身份版本号构造一个内部追踪ID，仅用于帧间关联，不做真实身份识别
        primary_user_track_id = f"user_{tracker.identity_version}"
        confidence = primary_user.get("conf", 0.0)
    else:
        primary_user_track_id = "none"
        confidence = 0.0

    return {
        "person_present": person_present,
        "primary_user_detected": primary_user_detected,
        "primary_user_track_id": primary_user_track_id,
        "face_emotion": face_emotion if face_detected else "unknown",
        "eye_contact": eye_contact,
        "gesture": gesture,
        "hand_gesture": hand_gesture,
        "hand_gesture_score": hand_gesture_score,
        "distance_trend": distance_trend,
        "distance_level": distance_level,
        "confidence": confidence,
    }


class PrimaryUserTracker:
    """
    维护主用户的帧间追踪状态 (B.3) + 高度时间序列 (B.4)。

    2026-07更新：谁"够格"成为/挑战主用户，评分标准从"人体检测框占画面面积比例"
    (area_ratio)改成"人脸检测框占画面面积比例"(face_area_ratio)——update()里所有
    原本比较area_ratio的地方都改成比较face_area_ratio，包括初次选择、丢失后重新
    选择、挑战者判定。face_area_ratio需要由调用方在调用update()之前，对每个候选人
    额外跑一次人脸侦察算出来(见compute_candidate_face_area_ratio())，persons列表里
    不带这个字段的候选人默认当0处理(见update()里的.get())，永远不会够格。

    这带来一个行为变化：背对镜头/脸完全不可见的人，即使人体框很大，也不能成为/
    保持主用户身份(因为face_area_ratio=0，选择判定过不去)——这跟"主用户"这个概念
    本身的语义是一致的(既然要跟人互动，至少得看得到脸)。但同一个人身份的帧间延续
    仍然靠人体框IoU匹配(_match by compute_iou，见update()中段)，不要求每一帧都能
    看到脸，短暂转头/低头不会丢失主用户身份，只有真正丢失身体检测框超过
    LOST_TOLERANCE_SECONDS才会清空。
    """

    def __init__(self):
        self.primary_user = None
        self.lost_since = None
        self.switch_candidate = None
        self.switch_candidate_since = None
        self.height_history = deque()
        self.identity_version = 0   # 每次主用户变成"新的人"就+1，供外部(如B.6情绪识别)判断是否要重置状态

    def _reset_height_history(self):
        self.height_history.clear()
        self.identity_version += 1

    def _push_height_sample(self, bbox, now):
        height = compute_bbox_height(bbox)
        self.height_history.append((now, height))
        while self.height_history and now - self.height_history[0][0] > HEIGHT_WINDOW_SECONDS:
            self.height_history.popleft()

    def get_distance_trend(self):
        if len(self.height_history) < 2:
            return "unknown"
        earliest_time = self.height_history[0][0]
        latest_time = self.height_history[-1][0]
        if latest_time - earliest_time < HEIGHT_WINDOW_SECONDS * 0.5:
            return "unknown"

        earliest_height = self.height_history[0][1]
        latest_height = self.height_history[-1][1]
        if earliest_height <= 0:
            return "unknown"

        growth = latest_height / earliest_height
        if growth > TREND_GROWTH_THRESHOLD:
            return "approaching"
        elif growth < TREND_SHRINK_THRESHOLD:
            return "leaving"
        else:
            return "stable"

    def get_distance_level(self):
        """
        2026-07更新：判断依据从"人体检测框高度占画面高度比例"改成"人脸检测框面积占
        画面面积比例"(face_area_ratio)，不再需要frame_height参数(面积比例本身已经是
        归一化的，跟人体框高度比例不是同一套尺度，不能混用)。
        primary_user没有检测到脸(face_area_ratio缺省为0.0)时，同样落入"far"档，
        跟"看不清/看不到脸就不该判断很近"的直觉一致。
        """
        if self.primary_user is None:
            return "unknown"
        face_area_ratio = self.primary_user.get("face_area_ratio", 0.0)

        if face_area_ratio > DISTANCE_LEVEL_TOO_CLOSE:
            return "too_close"
        elif face_area_ratio > DISTANCE_LEVEL_NEAR:
            return "near"
        elif face_area_ratio > DISTANCE_LEVEL_MID:
            return "mid"
        else:
            return "far"

    def update(self, persons, face_area_threshold, now):
        """
        persons: 每个候选人的字典，除了原有的bbox/area_ratio/conf，还需要有
            face_area_ratio(这个候选人的人脸检测框占画面面积比例，检测不到脸时应为0.0，
            见compute_candidate_face_area_ratio())。没有这个字段的候选人.get()默认取0.0，
            永远不会够格成为/挑战主用户。
        face_area_threshold: 通常传FACE_AREA_THRESHOLD，是"人脸检测框占画面比例"的
            最低门槛，不再是人体框的门槛(旧版的area_threshold)。
        """
        candidates = [p for p in persons if p.get("face_area_ratio", 0.0) > face_area_threshold]

        if self.primary_user is None:
            if candidates:
                self.primary_user = max(candidates, key=lambda p: p["face_area_ratio"])
                self.lost_since = None
                self._reset_height_history()
                self._push_height_sample(self.primary_user["bbox"], now)
            return self.primary_user

        # 帧间身份延续：只看人体框IoU，不要求这一帧也检测到脸——短暂转头/低头
        # 不应该丢失已经确立的主用户身份，"是否够格成为主用户"和"是不是同一个人"
        # 是两件独立的事，见类文档说明。
        best_match = None
        best_iou = 0.0
        for p in persons:
            iou = compute_iou(self.primary_user["bbox"], p["bbox"])
            if iou > best_iou:
                best_iou = iou
                best_match = p

        if best_match is not None and best_iou > IOU_MATCH_THRESHOLD:
            self.primary_user = best_match
            self.lost_since = None
            self._push_height_sample(self.primary_user["bbox"], now)
        else:
            if self.lost_since is None:
                self.lost_since = now

        if self.lost_since is not None:
            lost_duration = now - self.lost_since
            if lost_duration >= LOST_TOLERANCE_SECONDS:
                self.primary_user = None
                self.lost_since = None
                self.switch_candidate = None
                self.switch_candidate_since = None
                self._reset_height_history()
                if candidates:
                    self.primary_user = max(candidates, key=lambda p: p["face_area_ratio"])
                    self._push_height_sample(self.primary_user["bbox"], now)
                return self.primary_user
            else:
                return self.primary_user

        challenger = None
        for p in candidates:
            if p["bbox"] == self.primary_user["bbox"]:
                continue
            if p["face_area_ratio"] > self.primary_user.get("face_area_ratio", 0.0) * SWITCH_MARGIN:
                if challenger is None or p["face_area_ratio"] > challenger["face_area_ratio"]:
                    challenger = p

        if challenger is not None:
            is_same_challenger = (
                self.switch_candidate is not None
                and compute_iou(self.switch_candidate["bbox"], challenger["bbox"]) > IOU_MATCH_THRESHOLD
            )
            if not is_same_challenger:
                self.switch_candidate = challenger
                self.switch_candidate_since = now

            challenge_duration = now - self.switch_candidate_since
            if challenge_duration >= SWITCH_HYSTERESIS_SECONDS:
                self.primary_user = challenger
                self.switch_candidate = None
                self.switch_candidate_since = None
                self._reset_height_history()
                self._push_height_sample(self.primary_user["bbox"], now)
        else:
            self.switch_candidate = None
            self.switch_candidate_since = None

        return self.primary_user


def main():
    ensure_face_landmarker_model()
    ensure_gesture_recognizer_model()

    model = YOLO(MODEL_NAME)

    face_base_options = mp_tasks.BaseOptions(model_asset_path=FACE_LANDMARKER_MODEL_PATH)
    face_landmarker_options = mp_vision.FaceLandmarkerOptions(
        base_options=face_base_options,
        running_mode=mp_vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=FACE_MIN_DETECTION_CONFIDENCE,
        min_face_presence_confidence=FACE_MIN_PRESENCE_CONFIDENCE,
        min_tracking_confidence=FACE_MIN_TRACKING_CONFIDENCE,
    )
    face_landmarker = mp_vision.FaceLandmarker.create_from_options(face_landmarker_options)

    # B.2主用户选择用的"候选人脸侦察"实例：IMAGE模式(无时序状态)，独立于上面
    # VIDEO模式的face_landmarker，见compute_candidate_face_area_ratio()的说明。
    face_scout_options = mp_vision.FaceLandmarkerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=FACE_LANDMARKER_MODEL_PATH),
        running_mode=mp_vision.RunningMode.IMAGE,
        num_faces=1,
        min_face_detection_confidence=FACE_MIN_DETECTION_CONFIDENCE,
        min_face_presence_confidence=FACE_MIN_PRESENCE_CONFIDENCE,
    )
    face_scout_landmarker = mp_vision.FaceLandmarker.create_from_options(face_scout_options)

    gesture_recognizer_base_options = mp_tasks.BaseOptions(model_asset_path=GESTURE_RECOGNIZER_MODEL_PATH)
    gesture_recognizer_options = mp_vision.GestureRecognizerOptions(
        base_options=gesture_recognizer_base_options,
        running_mode=mp_vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=HAND_GESTURE_MIN_HAND_DETECTION_CONFIDENCE,
        min_hand_presence_confidence=HAND_GESTURE_MIN_HAND_PRESENCE_CONFIDENCE,
        min_tracking_confidence=HAND_GESTURE_MIN_TRACKING_CONFIDENCE,
    )
    gesture_recognizer = mp_vision.GestureRecognizer.create_from_options(gesture_recognizer_options)

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("摄像头打不开，检查设备连接或索引号")
        return

    tracker = PrimaryUserTracker()
    emotion_recognizer = EmotionRecognizer()
    eye_contact_detector = EyeContactDetector()
    hand_gesture_recognizer = HandGestureRecognizer(gesture_recognizer)
    occlusion_detector = CameraOcclusionDetector()
    start_time = time.time()

    # 预先创建命名窗口，Mac上有时能改善窗口的键盘焦点/响应行为
    cv2.namedWindow("Line B - Main (B.2+B.3+B.4)", cv2.WINDOW_NORMAL)

    print("按 q 退出（先点一下摄像头画面窗口，确保它拿到键盘焦点，再按q）")
    print("如果q没反应，可以在终端按 Ctrl+C 强制退出")
    print("正对摄像头 / 侧身 / 背对，观察第二个窗口(裁剪区域)里 face_detected 状态的变化")
    print("B.6: 做几个明显的表情(笑/皱眉/惊讶)，观察face_emotion状态变化，注意有约0.6秒推理间隔")
    print("B.7: 正对摄像头 vs 转头看别处，观察eye_contact状态变化；黄色线是当前解算出的头部朝向")
    print("B.8: 用手完全遮住摄像头，观察gesture变成cover_camera")
    print("B.9: 对摄像头比出点赞/倒竖大拇指/比耶/握拳/张开手掌/指向/爱你手势，观察hand_gesture状态变化；"
          "张开手掌(open_palm)现在也代表挥手/伸手互动信号")

    try:
        # _run_loop()可能因为中途摄像头重连而返回一个跟传入时不同的cap对象(见
        # reconnect_camera_with_retry())，这里要用返回值覆盖，确保finally里
        # release()的是真正当前生效的句柄，不是重连前那个已经释放过的旧对象。
        cap = _run_loop(cap, model, tracker, emotion_recognizer, eye_contact_detector,
                         hand_gesture_recognizer, occlusion_detector,
                         face_landmarker, face_scout_landmarker, start_time)
    except KeyboardInterrupt:
        print("检测到 Ctrl+C，正在退出...")
    finally:
        cap.release()
        cv2.destroyAllWindows()
        face_landmarker.close()
        face_scout_landmarker.close()
        gesture_recognizer.close()


def _run_loop(cap, model, tracker, emotion_recognizer, eye_contact_detector,
              hand_gesture_recognizer, occlusion_detector,
              face_landmarker, face_scout_landmarker, start_time):
    prev_identity_version = tracker.identity_version  # 用于检测主用户身份是否发生了变化
    last_timestamp_ms = -1  # 用于保证喂给face_landmarker的时间戳严格递增
    last_state_print_time = 0.0  # 用于控制VisionState在控制台的打印频率，避免刷屏

    while True:
        ret, frame = cap.read()
        if not ret:
            # 摄像头读取失败(设备被拔出/系统休眠唤醒后驱动异常/被其他程序抢占等)，
            # 不直接崩溃退出——关掉旧的VideoCapture句柄，自动重连，见
            # reconnect_camera_with_retry()的说明。跟D线串口(line_d_dev.py的
            # reconnect_serial_with_retry())是同一类修复。
            print(f"\n[{time.strftime('%H:%M:%S')}] 摄像头读取失败(可能被拔出/"
                  f"被其他程序占用/系统唤醒异常)，尝试重连...")
            cap.release()
            cap = reconnect_camera_with_retry()
            continue

        frame_height, frame_width = frame.shape[:2]
        now = time.time()

        # detect_for_video 要求时间戳严格递增(不能相等)。
        # 如果两帧处理间隔小于1ms，直接取整到毫秒可能产生相同的值，触发报错，
        # 所以这里做个保护：取"按真实时间算出的值"和"上一次值+1"里更大的那个。
        raw_timestamp_ms = int((now - start_time) * 1000)
        timestamp_ms = max(raw_timestamp_ms, last_timestamp_ms + 1)
        last_timestamp_ms = timestamp_ms

        results = model(frame, classes=[0], conf=CONF_THRESHOLD, verbose=False)

        persons = []
        for box in results[0].boxes:
            x1, y1, x2, y2 = box.xyxy[0].tolist()
            bbox = (x1, y1, x2, y2)
            area_ratio = compute_area_ratio(bbox, frame_width, frame_height)
            detection_conf = float(box.conf[0].item())

            # B.2主用户选择现在按人脸检测框占画面比例判定(见PrimaryUserTracker类文档)，
            # AREA_THRESHOLD在这里只是一道预筛选：人体框太小/太远，明显不值得再花一次
            # 人脸检测的算力，直接给0.0(永远不会够格)，省下这次侦察。
            # 顺便保留face_bbox本身(不只是面积比例)，供下面的可视化画框用，避免
            # 为了画框再调用一次人脸检测。
            face_bbox = None
            face_area_ratio = 0.0
            if area_ratio > AREA_THRESHOLD:
                face_bbox = detect_candidate_face_bbox(frame, bbox, face_scout_landmarker)
                if face_bbox is not None:
                    face_area_ratio = compute_area_ratio(face_bbox, frame_width, frame_height)

            persons.append({
                "bbox": bbox,
                "area_ratio": area_ratio,
                "face_bbox": face_bbox,
                "face_area_ratio": face_area_ratio,
                "conf": detection_conf,
            })

        primary_user = tracker.update(persons, FACE_AREA_THRESHOLD, now)
        distance_trend = tracker.get_distance_trend()
        distance_level = tracker.get_distance_level()

        # ---------- B.8 遮挡摄像头检测：全画面上跑，独立于primary_user是否存在 ----------
        # (遮挡整个镜头时，人体检测本身也会失效，不能依赖裁剪区域，必须看全画面)
        person_present = len(persons) > 0
        is_occluded, occlusion_debug = occlusion_detector.update(frame, person_present, now)

        # 主用户身份变化时(换了个人)，情绪识别/对视检测/手势检测的历史投票都要清空，
        # 不然会把两个人的表情/朝向/动作数据混在一起判断
        if tracker.identity_version != prev_identity_version:
            emotion_recognizer.reset()
            eye_contact_detector.reset()
            hand_gesture_recognizer.reset()
            prev_identity_version = tracker.identity_version

        # ---------- B.5：只有主用户存在时才跑人脸检测，省算力 ----------
        face_detected = False
        cropped_display = None
        face_emotion = "unknown"
        eye_contact = False
        head_pose = None
        gesture = "none"
        hand_gesture = "none"
        hand_gesture_score = 0.0
        if primary_user is not None:
            crop_box = crop_primary_user_region(frame, primary_user["bbox"])
            cropped_bgr, landmarks = detect_face_landmarks(
                frame, crop_box, face_landmarker, timestamp_ms
            )
            cropped_display = cropped_bgr

            if landmarks is not None:
                face_detected = True
                draw_face_landmarks_manual(cropped_display, landmarks)

                crop_h, crop_w = cropped_display.shape[:2]

                # ---------- B.6：表情识别 ----------
                face_x1, face_y1, face_x2, face_y2 = compute_face_bbox_from_landmarks(
                    landmarks, crop_w, crop_h
                )
                face_only_crop = cropped_bgr[face_y1:face_y2, face_x1:face_x2]
                face_emotion = emotion_recognizer.maybe_update(face_only_crop, now)

                # ---------- B.7：对视检测 ----------
                eye_contact, head_pose = eye_contact_detector.update(
                    landmarks, crop_w, crop_h, now
                )
                if head_pose is not None:
                    # 画一条从鼻尖指向头部朝向的黄色线，方便现场判断阈值
                    cv2.line(cropped_display, head_pose["nose_2d"],
                             head_pose["direction_end_2d"], (0, 220, 255), 2)
            else:
                # 没检测到脸，不产生新样本，但仍然读取当前平滑结果(可能已经过期变回unknown/False)
                face_emotion = emotion_recognizer.maybe_update(None, now)
                eye_contact, head_pose = eye_contact_detector.update(None, 0, 0, now)

            # ---------- B.8：遮挡摄像头状态 + B.9：静态手型识别，复用B.5同一块裁剪区域 ----------
            if is_occluded:
                gesture = "cover_camera"  # 遮挡优先级最高，手型判断没有意义了
                hand_gesture, hand_gesture_score = hand_gesture_recognizer.update(None, now, timestamp_ms)
            else:
                hand_gesture, hand_gesture_score = hand_gesture_recognizer.update(
                    cropped_display, now, timestamp_ms
                )
        else:
            # 没有主用户时，遮挡判断依然要跑(全画面已经在上面跑过了)
            if is_occluded:
                gesture = "cover_camera"
            hand_gesture, hand_gesture_score = hand_gesture_recognizer.update(None, now, timestamp_ms)

        # ---------- 主画面可视化 ----------
        for person in persons:
            x1, y1, x2, y2 = [int(v) for v in person["bbox"]]
            is_primary = primary_user is not None and person["bbox"] == primary_user["bbox"]
            color = (0, 0, 255) if is_primary else (0, 255, 0)
            thickness = 3 if is_primary else 1
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)

            if is_primary:
                label_y = y1 - 10 if y1 - 10 > 10 else y1 + 20
                cv2.putText(frame, "primary_user", (x1, label_y),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)

            # 人脸检测框(B.2主用户选择现在按这个占比判定，见PrimaryUserTracker类文档)：
            # 主用户的脸用黄色更醒目，其他候选人的脸(如果检测到)用青色，方便直观看出
            # "谁的脸够格/不够格"。face_bbox为None代表这个候选人这一帧没检测到脸。
            face_bbox = person.get("face_bbox")
            if face_bbox is not None:
                fx1, fy1, fx2, fy2 = [int(v) for v in face_bbox]
                face_color = (0, 255, 255) if is_primary else (255, 255, 0)
                face_thickness = 2 if is_primary else 1
                cv2.rectangle(frame, (fx1, fy1), (fx2, fy2), face_color, face_thickness)

        primary_user_detected = primary_user is not None
        lost_status = ""
        if tracker.lost_since is not None:
            lost_status = f"  lost_for={now - tracker.lost_since:.1f}s"

        # ---------- B.10：汇总成统一的VisionState输出结构，这是线路B对外交付的最终接口 ----------
        vision_state = build_vision_state(
            person_present, primary_user, tracker, distance_trend, distance_level,
            face_detected, face_emotion, eye_contact, gesture,
            hand_gesture, hand_gesture_score,
        )
        if now - last_state_print_time >= 1:  # 按1秒节流打印，避免刷屏
            last_state_print_time = now
            print(f"[VisionState] {vision_state}")

        line1 = (f"person_present={person_present}  "
                 f"primary_user_detected={primary_user_detected}{lost_status}")
        line2 = f"distance_trend={distance_trend}  distance_level={distance_level}"
        line3 = f"face_detected={face_detected}  face_emotion={face_emotion}"
        if head_pose is not None:
            line4 = (f"eye_contact={eye_contact}  "
                     f"yaw={head_pose['yaw']:.1f} pitch={head_pose['pitch']:.1f}")
        else:
            line4 = f"eye_contact={eye_contact}"
        line5 = (f"gesture={gesture}  is_occluded={is_occluded}  "
                 f"brightness={occlusion_debug['brightness']:.0f} "
                 f"blur_var={occlusion_debug['blur_variance']:.0f} "
                 f"skin_ratio={occlusion_debug['skin_ratio']:.2f}")
        line6 = f"hand_gesture={hand_gesture}  score={hand_gesture_score:.2f}"

        # 状态文字区域先垫一块半透明黑色背景，避免镜头背景是浅色时文字看不清
        overlay = frame.copy()
        cv2.rectangle(overlay, (0, 0), (900, 195), (0, 0, 0), -1)
        cv2.addWeighted(overlay, 0.5, frame, 0.5, 0, frame)

        cv2.putText(frame, line1, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(frame, line2, (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        cv2.putText(frame, line3, (10, 90),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 255), 2)
        cv2.putText(frame, line4, (10, 120),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 220, 255), 2)
        cv2.putText(frame, line5, (10, 150),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 100, 255), 2)
        cv2.putText(frame, line6, (10, 180),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 220, 100), 2)

        cv2.imshow("Line B - Main (B.2+B.3+B.4)", frame)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or key == 27:  # 27是ESC键，多给一个退出方式
            break

        # 额外检测：如果用户直接点了窗口的叉号关掉，也要能退出，
        # 不然主窗口被关掉后主循环还在后台空转，看起来像"卡住了"
        try:
            if cv2.getWindowProperty("Line B - Main (B.2+B.3+B.4)", cv2.WND_PROP_VISIBLE) < 1:
                break
        except cv2.error:
            break

    # 把最终在用的cap对象(可能中途重连过、不是main()传进来的那个了)返回给调用方，
    # 让main()的finally块释放的是真正当前有效的句柄，而不是重连前那个已经release过的旧对象
    return cap


if __name__ == "__main__":
    main()
