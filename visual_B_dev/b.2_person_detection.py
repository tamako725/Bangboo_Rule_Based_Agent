"""
线路B - Step 1: 人体检测 + 主用户选择
对应文档 B.2 章节

运行方式：
    pip install ultralytics opencv-python
    python person_detection.py

按 q 退出。会实时显示摄像头画面，用绿框标出所有检测到的人，
红框标出被选中的"主用户"（画面占比最大且超过阈值的人）。
"""

import cv2
from ultralytics import YOLO

# ---------- 配置区，后续校准就是改这几个数字 ----------
AREA_THRESHOLD = 0.05      # 主用户最小画面占比，先给个初始值，你需要现场测试校准
CONF_THRESHOLD = 0.5       # YOLO检测置信度阈值，低于这个的检测框直接丢弃
MODEL_NAME = "yolov8n.pt"  # nano版本，最轻量，边缘设备优先用这个


def compute_area_ratio(bbox, frame_width, frame_height):
    """计算一个检测框占整个画面的面积比例"""
    x1, y1, x2, y2 = bbox
    box_area = (x2 - x1) * (y2 - y1)
    frame_area = frame_width * frame_height
    return box_area / frame_area


def select_primary_user(persons, area_threshold):
    """
    从所有检测到的人里选出"主用户"：
    画面占比超过阈值的人里，选占比最大的那个。
    对应文档里的:
        candidates = [p for p in detected_persons if p.area_ratio > AREA_THRESHOLD]
        if candidates:
            primary_user = max(candidates, key=lambda p: p.area_ratio)
    """
    candidates = [p for p in persons if p["area_ratio"] > area_threshold]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p["area_ratio"])


def main():
    model = YOLO(MODEL_NAME)
    cap = cv2.VideoCapture(0)  # 0 是默认摄像头，如果打不开可以试试1、2

    if not cap.isOpened():
        print("摄像头打不开，检查设备连接或索引号")
        return

    print("按 q 退出")

    while True:
        ret, frame = cap.read()
        if not ret:
            print("读取画面失败")
            break

        frame_height, frame_width = frame.shape[:2]

        # YOLO推理，只关心person类别（COCO数据集里person的class id是0）
        results = model(frame, classes=[0], conf=CONF_THRESHOLD, verbose=False)

        persons = []
        for box in results[0].boxes:
            x1, y1, x2, y2 = box.xyxy[0].tolist()
            bbox = (x1, y1, x2, y2)
            area_ratio = compute_area_ratio(bbox, frame_width, frame_height)
            persons.append({"bbox": bbox, "area_ratio": area_ratio})

        primary_user = select_primary_user(persons, AREA_THRESHOLD)

        # ---------- 可视化，方便你现场调阈值 ----------
        for person in persons:
            x1, y1, x2, y2 = [int(v) for v in person["bbox"]]
            is_primary = primary_user is not None and person["bbox"] == primary_user["bbox"]
            color = (0, 0, 255) if is_primary else (0, 255, 0)  # 主用户红框，其余绿框
            thickness = 3 if is_primary else 1
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)
            label = f"area_ratio={person['area_ratio']:.3f}"
            cv2.putText(frame, label, (x1, max(y1 - 10, 0)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)

        # 对应 VisionState 里 person_present / primary_user_detected 这两个字段
        person_present = len(persons) > 0
        primary_user_detected = primary_user is not None
        status_text = f"person_present={person_present}  primary_user_detected={primary_user_detected}"
        cv2.putText(frame, status_text, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

        cv2.imshow("Line B - Person Detection", frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
