"""
线路B - Step 2: 主用户帧间追踪 (对应文档 B.3)

在 B.2 人体检测+主用户选择的基础上，加入帧间追踪逻辑，
防止多人距离接近时主用户身份来回闪烁。

三重机制：
1. 帧间关联匹配（IoU）：判断当前帧里哪个检测框大概率还是上一帧的主用户
2. 丢失容忍：主用户被短暂遮挡/漏检时，先不要立刻判定为"离开"
3. 切换迟滞：即使有新的候选人画面占比更大，也要持续一段时间才真正切换身份

运行方式：
    pip install ultralytics opencv-python
    python primary_user_tracking.py

按 q 退出。红框是当前主用户，绿框是其他检测到但未被选中的人。
左上角状态栏会显示 lost_for=X.Xs，代表主用户当前处于丢失容忍期，
方便你现场观察丢失容忍机制是否按预期工作。
"""

import time
import cv2
from ultralytics import YOLO

# ---------- 配置区，后续校准就是改这几个数字 ----------
AREA_THRESHOLD = 0.05           # 主用户最小画面占比
CONF_THRESHOLD = 0.5            # YOLO检测置信度阈值
MODEL_NAME = "yolov8n.pt"

IOU_MATCH_THRESHOLD = 0.3       # 帧间匹配的IoU阈值，超过这个值认为是同一个人
LOST_TOLERANCE_SECONDS = 0.8    # 丢失容忍时长（对应文档"容忍约0.5-1秒"）
SWITCH_MARGIN = 1.2             # 挑战者面积要超过当前主用户这个倍数才有资格挑战
SWITCH_HYSTERESIS_SECONDS = 1.5 # 挑战持续这么久才真正切换（对应文档"持续1-2秒才真正切换"）


def compute_area_ratio(bbox, frame_width, frame_height):
    """计算一个检测框占整个画面的面积比例"""
    x1, y1, x2, y2 = bbox
    box_area = (x2 - x1) * (y2 - y1)
    frame_area = frame_width * frame_height
    return box_area / frame_area


def compute_iou(bbox1, bbox2):
    """
    计算两个检测框的IoU(交并比)，用于判断"这一帧的这个人"
    是不是"上一帧的那个主用户"。
    """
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
    维护主用户的帧间追踪状态。
    对应文档 B.3：帧间关联匹配 + 丢失容忍 + 切换迟滞
    """

    def __init__(self):
        self.primary_user = None            # 当前主用户 {"bbox":..., "area_ratio":...}
        self.lost_since = None              # 从什么时候开始连续丢失匹配(None=没丢失)
        self.switch_candidate = None        # 正在挑战的候选人
        self.switch_candidate_since = None  # 挑战者从什么时候开始持续领先

    def update(self, persons, area_threshold, now):
        """
        每一帧调用一次。
        persons: 当前帧检测到的所有人 [{"bbox":..., "area_ratio":...}, ...]
        now: 当前时间戳 (time.time())
        返回: 当前的 primary_user（可能是 None）
        """
        candidates = [p for p in persons if p["area_ratio"] > area_threshold]

        # ---------- 还没有主用户：直接选画面占比最大的 ----------
        if self.primary_user is None:
            if candidates:
                self.primary_user = max(candidates, key=lambda p: p["area_ratio"])
                self.lost_since = None
            return self.primary_user

        # ---------- 1) 帧间关联匹配：在当前帧里找回上一帧的主用户 ----------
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
        else:
            if self.lost_since is None:
                self.lost_since = now

        # ---------- 2) 丢失容忍 ----------
        if self.lost_since is not None:
            lost_duration = now - self.lost_since
            if lost_duration >= LOST_TOLERANCE_SECONDS:
                # 丢失太久，判定真正离开，清空状态
                self.primary_user = None
                self.lost_since = None
                self.switch_candidate = None
                self.switch_candidate_since = None
                # 如果这一帧仍有满足阈值的候选人，直接选一个新的主用户
                if candidates:
                    self.primary_user = max(candidates, key=lambda p: p["area_ratio"])
                return self.primary_user
            else:
                # 还在容忍期内，保持原主用户身份，不更新位置
                return self.primary_user

        # ---------- 3) 切换迟滞：看看有没有更强的挑战者 ----------
        challenger = None
        for p in candidates:
            if p["bbox"] == self.primary_user["bbox"]:
                continue  # 跳过自己
            if p["area_ratio"] > self.primary_user["area_ratio"] * SWITCH_MARGIN:
                if challenger is None or p["area_ratio"] > challenger["area_ratio"]:
                    challenger = p

        if challenger is not None:
            is_same_challenger = (
                self.switch_candidate is not None
                and compute_iou(self.switch_candidate["bbox"], challenger["bbox"]) > IOU_MATCH_THRESHOLD
            )
            if not is_same_challenger:
                # 新的挑战者出现，重新计时
                self.switch_candidate = challenger
                self.switch_candidate_since = now

            challenge_duration = now - self.switch_candidate_since
            if challenge_duration >= SWITCH_HYSTERESIS_SECONDS:
                # 挑战持续够久，真正切换主用户
                self.primary_user = challenger
                self.switch_candidate = None
                self.switch_candidate_since = None
        else:
            # 没有有效挑战者，清空挑战计时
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
    print("可以叫另一个人一起入镜，观察红框(主用户)是否会因为两人距离接近而抖动切换")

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

        # ---------- 可视化 ----------
        for person in persons:
            x1, y1, x2, y2 = [int(v) for v in person["bbox"]]
            is_primary = primary_user is not None and person["bbox"] == primary_user["bbox"]
            color = (0, 0, 255) if is_primary else (0, 255, 0)
            thickness = 3 if is_primary else 1
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)
            label = f"area_ratio={person['area_ratio']:.3f}"
            cv2.putText(frame, label, (x1, max(y1 - 10, 0)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)

        person_present = len(persons) > 0
        primary_user_detected = primary_user is not None
        lost_status = ""
        if tracker.lost_since is not None:
            lost_status = f"  lost_for={now - tracker.lost_since:.1f}s"
        status_text = (f"person_present={person_present}  "
                        f"primary_user_detected={primary_user_detected}{lost_status}")
        cv2.putText(frame, status_text, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

        cv2.imshow("Line B - Primary User Tracking (B.3)", frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
