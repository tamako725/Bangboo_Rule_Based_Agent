"""
线路B - 开发中主文件（B.2 + B.3 + B.4）
后续B.5及以后会继续在这个文件里加，等模块基本成型后再拆分。

已实现：
    B.2 人体检测 + 主用户选择
    B.3 主用户帧间追踪（IoU匹配 + 丢失容忍 + 切换迟滞）
    B.4 接近/离开检测（distance_trend + distance_level）
        - 由于线路D不含Proximity传感器，这里是全系统唯一的距离判断来源

运行方式：
    pip install ultralytics opencv-python
    python line_b_dev.py

按 q 退出。
画面左上角状态栏显示 distance_trend 和 distance_level，供你现场校准阈值。
"""

import time
from collections import deque
import cv2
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

# ---------- B.4 配置区 ----------
HEIGHT_WINDOW_SECONDS = 0.7        # 高度时间序列窗口长度，对应文档"最近0.5-1秒"
TREND_GROWTH_THRESHOLD = 1.15      # 高度增长超过这个倍数判定为 approaching
TREND_SHRINK_THRESHOLD = 0.87      # 高度缩小超过这个倍数判定为 leaving

# distance_level 阈值：按 bbox高度 / 画面高度 这个比例分档
# 下面是占位数字，务必现场实测不同距离下这个比例，再回来改这几个阈值
DISTANCE_LEVEL_TOO_CLOSE = 0.90    # 高度占比超过这个值 -> too_close
DISTANCE_LEVEL_NEAR = 0.70         # 超过这个值 -> near
DISTANCE_LEVEL_MID = 0.5          # 超过这个值 -> mid
                                    # 再小 -> far


def compute_area_ratio(bbox, frame_width, frame_height):
    """计算一个检测框占整个画面的面积比例"""
    x1, y1, x2, y2 = bbox
    box_area = (x2 - x1) * (y2 - y1)
    frame_area = frame_width * frame_height
    return box_area / frame_area


def compute_bbox_height(bbox):
    x1, y1, x2, y2 = bbox
    return y2 - y1


def compute_iou(bbox1, bbox2):
    """计算两个检测框的IoU(交并比)，用于判断是不是同一个人"""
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


class PrimaryUserTracker:
    """
    维护主用户的帧间追踪状态 (B.3)，
    并在此基础上维护高度时间序列，用于接近/离开判断 (B.4)。
    """

    def __init__(self):
        self.primary_user = None
        self.lost_since = None
        self.switch_candidate = None
        self.switch_candidate_since = None

        # ---------- B.4 新增状态 ----------
        # 存 (timestamp, height) 元组，只在"拿到新的真实检测结果"时才追加
        # 丢失容忍期内不追加，避免用旧数据污染趋势判断
        self.height_history = deque()

    def _reset_height_history(self):
        self.height_history.clear()

    def _push_height_sample(self, bbox, now):
        height = compute_bbox_height(bbox)
        self.height_history.append((now, height))
        # 只保留窗口内的样本
        while self.height_history and now - self.height_history[0][0] > HEIGHT_WINDOW_SECONDS:
            self.height_history.popleft()

    def get_distance_trend(self):
        """
        对应文档 B.4：
        用高度时间序列首尾比值判断 approaching / leaving / stable / unknown
        """
        if len(self.height_history) < 2:
            return "unknown"
        # 窗口时间跨度不够长，样本还不够可信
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
        """
        对应文档 B.4 新增部分：
        用当前主用户bbox高度占画面高度的比例，分档估算距离，
        替代原本由Proximity硬件提供的距离档位。
        """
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

        # ---------- 还没有主用户：直接选画面占比最大的 ----------
        if self.primary_user is None:
            if candidates:
                self.primary_user = max(candidates, key=lambda p: p["area_ratio"])
                self.lost_since = None
                self._reset_height_history()          # 新主用户，重置高度历史
                self._push_height_sample(self.primary_user["bbox"], now)
            return self.primary_user

        # ---------- 1) 帧间关联匹配 ----------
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
            self._push_height_sample(self.primary_user["bbox"], now)  # 拿到新数据，追加样本
        else:
            if self.lost_since is None:
                self.lost_since = now

        # ---------- 2) 丢失容忍 ----------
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
                # 容忍期内不追加高度样本(没有新数据)，直接返回
                return self.primary_user

        # ---------- 3) 切换迟滞 ----------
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
                # 真正切换到挑战者，是"新的人"，重置高度历史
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
    model = YOLO(MODEL_NAME)
    cap = cv2.VideoCapture(0)

    if not cap.isOpened():
        print("摄像头打不开，检查设备连接或索引号")
        return

    tracker = PrimaryUserTracker()

    print("按 q 退出")
    print("测试distance_trend: 匀速走近/走远摄像头，观察状态栏变化")
    print("测试distance_level: 站在不同距离，记录此时的height_ratio数值，反推校准上面的阈值常量")

    while True:
        ret, frame = cap.read()
        if not ret:
            print("读取画面失败")
            break

        frame_height, frame_width = frame.shape[:2]
        now = time.time()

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

        # ---------- 可视化 ----------
        for person in persons:
            x1, y1, x2, y2 = [int(v) for v in person["bbox"]]
            is_primary = primary_user is not None and person["bbox"] == primary_user["bbox"]
            color = (0, 0, 255) if is_primary else (0, 255, 0)
            thickness = 3 if is_primary else 1
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)
            height_ratio = compute_bbox_height(person["bbox"]) / frame_height
            label = f"area={person['area_ratio']:.3f} h_ratio={height_ratio:.3f}"
            cv2.putText(frame, label, (x1, max(y1 - 10, 0)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)

        person_present = len(persons) > 0
        primary_user_detected = primary_user is not None
        lost_status = ""
        if tracker.lost_since is not None:
            lost_status = f"  lost_for={now - tracker.lost_since:.1f}s"

        line1 = (f"person_present={person_present}  "
                 f"primary_user_detected={primary_user_detected}{lost_status}")
        line2 = f"distance_trend={distance_trend}  distance_level={distance_level}"

        cv2.putText(frame, line1, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(frame, line2, (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)

        cv2.imshow("Line B - Dev (B.2+B.3+B.4)", frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
