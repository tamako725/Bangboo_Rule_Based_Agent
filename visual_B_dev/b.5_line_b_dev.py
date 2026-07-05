"""
线路B - 开发中主文件（B.2 + B.3 + B.4 + B.5）

已实现：
    B.2 人体检测 + 主用户选择
    B.3 主用户帧间追踪（IoU匹配 + 丢失容忍 + 切换迟滞）
    B.4 接近/离开检测（distance_trend + distance_level，阈值已按实测校准）
    B.5 人脸检测 + 关键点提取
        改用 MediaPipe Tasks API (FaceLandmarker)，
        旧版 mp.solutions.face_mesh 在近期版本里不稳定，官方已转向Tasks API。

运行方式：
    pip install ultralytics opencv-python mediapipe

    首次运行会自动下载人脸关键点模型文件(face_landmarker.task, 几MB)，
    需要能访问 storage.googleapis.com，下载一次后会缓存在当前目录，
    以后运行不会重复下载。

    python line_b_dev.py

按 q 退出。
会弹出两个窗口：主画面（检测框+状态栏）+ 主用户裁剪区域（人脸关键点可视化）。
"""

import os
import time
import urllib.request
from collections import deque

import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision as mp_vision
from ultralytics import YOLO

# ---------- B.2 配置区 ----------
AREA_THRESHOLD = 0.05
CONF_THRESHOLD = 0.5
MODEL_NAME = "yolov8n.pt"

# ---------- B.3 配置区 ----------
IOU_MATCH_THRESHOLD = 0.3
LOST_TOLERANCE_SECONDS = 0.8
SWITCH_MARGIN = 1.2
SWITCH_HYSTERESIS_SECONDS = 1.5

# ---------- B.4 配置区（已按实测校准）----------
HEIGHT_WINDOW_SECONDS = 0.7
TREND_GROWTH_THRESHOLD = 1.15
TREND_SHRINK_THRESHOLD = 0.87

DISTANCE_LEVEL_TOO_CLOSE = 0.90
DISTANCE_LEVEL_NEAR = 0.70
DISTANCE_LEVEL_MID = 0.50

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


def ensure_face_landmarker_model():
    """首次运行时自动下载人脸关键点模型文件，之后运行直接复用本地缓存"""
    if not os.path.exists(FACE_LANDMARKER_MODEL_PATH):
        print("首次运行，下载人脸关键点模型...")
        urllib.request.urlretrieve(FACE_LANDMARKER_MODEL_URL, FACE_LANDMARKER_MODEL_PATH)
        print(f"下载完成: {FACE_LANDMARKER_MODEL_PATH}")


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


class PrimaryUserTracker:
    """维护主用户的帧间追踪状态 (B.3) + 高度时间序列 (B.4)"""

    def __init__(self):
        self.primary_user = None
        self.lost_since = None
        self.switch_candidate = None
        self.switch_candidate_since = None
        self.height_history = deque()

    def _reset_height_history(self):
        self.height_history.clear()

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

    def get_distance_level(self, frame_height):
        if self.primary_user is None:
            return "unknown"
        height = compute_bbox_height(self.primary_user["bbox"])
        height_ratio = height / frame_height

        if height_ratio > DISTANCE_LEVEL_TOO_CLOSE:
            return "too_close"
        elif height_ratio > DISTANCE_LEVEL_NEAR:
            return "near"
        elif height_ratio > DISTANCE_LEVEL_MID:
            return "mid"
        else:
            return "far"

    def update(self, persons, area_threshold, now):
        candidates = [p for p in persons if p["area_ratio"] > area_threshold]

        if self.primary_user is None:
            if candidates:
                self.primary_user = max(candidates, key=lambda p: p["area_ratio"])
                self.lost_since = None
                self._reset_height_history()
                self._push_height_sample(self.primary_user["bbox"], now)
            return self.primary_user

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
                    self.primary_user = max(candidates, key=lambda p: p["area_ratio"])
                    self._push_height_sample(self.primary_user["bbox"], now)
                return self.primary_user
            else:
                return self.primary_user

        challenger = None
        for p in candidates:
            if p["bbox"] == self.primary_user["bbox"]:
                continue
            if p["area_ratio"] > self.primary_user["area_ratio"] * SWITCH_MARGIN:
                if challenger is None or p["area_ratio"] > challenger["area_ratio"]:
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

    model = YOLO(MODEL_NAME)

    base_options = mp_tasks.BaseOptions(model_asset_path=FACE_LANDMARKER_MODEL_PATH)
    face_landmarker_options = mp_vision.FaceLandmarkerOptions(
        base_options=base_options,
        running_mode=mp_vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=FACE_MIN_DETECTION_CONFIDENCE,
        min_face_presence_confidence=FACE_MIN_PRESENCE_CONFIDENCE,
        min_tracking_confidence=FACE_MIN_TRACKING_CONFIDENCE,
    )
    face_landmarker = mp_vision.FaceLandmarker.create_from_options(face_landmarker_options)

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("摄像头打不开，检查设备连接或索引号")
        return

    tracker = PrimaryUserTracker()
    start_time = time.time()

    # 预先创建命名窗口，Mac上有时能改善窗口的键盘焦点/响应行为
    cv2.namedWindow("Line B - Main (B.2+B.3+B.4)", cv2.WINDOW_NORMAL)

    print("按 q 退出（先点一下摄像头画面窗口，确保它拿到键盘焦点，再按q）")
    print("如果q没反应，可以在终端按 Ctrl+C 强制退出")
    print("正对摄像头 / 侧身 / 背对，观察第二个窗口(裁剪区域)里 face_detected 状态的变化")

    try:
        _run_loop(cap, model, tracker, face_landmarker, start_time)
    except KeyboardInterrupt:
        print("检测到 Ctrl+C，正在退出...")
    finally:
        cap.release()
        cv2.destroyAllWindows()
        face_landmarker.close()


def _run_loop(cap, model, tracker, face_landmarker, start_time):
    while True:
        ret, frame = cap.read()
        if not ret:
            print("读取画面失败")
            break

        frame_height, frame_width = frame.shape[:2]
        now = time.time()
        timestamp_ms = int((now - start_time) * 1000)  # VIDEO模式要求时间戳单调递增

        results = model(frame, classes=[0], conf=CONF_THRESHOLD, verbose=False)

        persons = []
        for box in results[0].boxes:
            x1, y1, x2, y2 = box.xyxy[0].tolist()
            bbox = (x1, y1, x2, y2)
            area_ratio = compute_area_ratio(bbox, frame_width, frame_height)
            persons.append({"bbox": bbox, "area_ratio": area_ratio})

        primary_user = tracker.update(persons, AREA_THRESHOLD, now)
        distance_trend = tracker.get_distance_trend()
        distance_level = tracker.get_distance_level(frame_height)

        # ---------- B.5：只有主用户存在时才跑人脸检测，省算力 ----------
        face_detected = False
        cropped_display = None
        if primary_user is not None:
            crop_box = crop_primary_user_region(frame, primary_user["bbox"])
            cropped_bgr, landmarks = detect_face_landmarks(
                frame, crop_box, face_landmarker, timestamp_ms
            )
            cropped_display = cropped_bgr

            if landmarks is not None:
                face_detected = True
                draw_face_landmarks_manual(cropped_display, landmarks)

        # ---------- 主画面可视化 ----------
        for person in persons:
            x1, y1, x2, y2 = [int(v) for v in person["bbox"]]
            is_primary = primary_user is not None and person["bbox"] == primary_user["bbox"]
            color = (0, 0, 255) if is_primary else (0, 255, 0)
            thickness = 3 if is_primary else 1
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)

        person_present = len(persons) > 0
        primary_user_detected = primary_user is not None
        lost_status = ""
        if tracker.lost_since is not None:
            lost_status = f"  lost_for={now - tracker.lost_since:.1f}s"

        line1 = (f"person_present={person_present}  "
                 f"primary_user_detected={primary_user_detected}{lost_status}")
        line2 = f"distance_trend={distance_trend}  distance_level={distance_level}"
        line3 = f"face_detected={face_detected}"

        cv2.putText(frame, line1, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(frame, line2, (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        cv2.putText(frame, line3, (10, 90),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 255), 2)

        cv2.imshow("Line B - Main (B.2+B.3+B.4)", frame)

        if cropped_display is not None and cropped_display.size > 0:
            cv2.imshow("Line B - Primary User Crop + Face Landmarks (B.5)", cropped_display)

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


if __name__ == "__main__":
    main()
