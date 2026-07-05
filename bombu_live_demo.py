"""
邦布实时演示：线路B(视觉感知) + 决策引擎(M/U/I/E规则) 联调

不修改line_b_dev.py，以模块方式导入调用它的类和函数，复用它的全部检测逻辑
(YOLO人体检测、主用户追踪、表情/对视/手势识别)。

已知限制(这次只接了B线)：
    线路C(语音)是独立跑在另一个终端进程的脚本，这次没有接进来，
    audio_state 用固定的空占位值代替(speech_detected=False, keyword="none"等)。
    这意味着 M2 里"喊名字/说话"这两条触发路径这次测不出来，
    只能测到"挥手/伸手"这条M2路径，以及M1的人物接近触发。
    如果需要完整联调，需要把C线也用多线程方式接进来，跟这个脚本共享同一份audio_state。

运行方式：
    确保 line_b_dev.py 和 decision_engine.py 在同一个文件夹下
    python bombu_live_demo.py

按 q 退出（先点一下摄像头画面窗口再按）。
"""

import time

import cv2

import line_b_dev as lb
from decision_engine import RuleBasedDecisionEngine


def empty_audio_state():
    """
    C线(语音)暂未接入，用固定的空状态代替。
    等C线接进来后，这里应该换成从C线实时拿到的真实AudioState。
    """
    return {
        "speech_detected": False,
        "speech_directed_to_robot": "unknown",
        "asr_text": "",
        "speech_emotion": "unknown",
        "keyword": "none",
        "beat_detected": False,
    }


def main():
    # ---------- 复用line_b_dev的初始化逻辑(不修改它，只是调用它定义的东西) ----------
    lb.ensure_face_landmarker_model()
    lb.ensure_pose_landmarker_model()

    model = lb.YOLO(lb.MODEL_NAME)

    face_base_options = lb.mp_tasks.BaseOptions(model_asset_path=lb.FACE_LANDMARKER_MODEL_PATH)
    face_landmarker_options = lb.mp_vision.FaceLandmarkerOptions(
        base_options=face_base_options,
        running_mode=lb.mp_vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=lb.FACE_MIN_DETECTION_CONFIDENCE,
        min_face_presence_confidence=lb.FACE_MIN_PRESENCE_CONFIDENCE,
        min_tracking_confidence=lb.FACE_MIN_TRACKING_CONFIDENCE,
    )
    face_landmarker = lb.mp_vision.FaceLandmarker.create_from_options(face_landmarker_options)

    pose_base_options = lb.mp_tasks.BaseOptions(model_asset_path=lb.POSE_LANDMARKER_MODEL_PATH)
    pose_landmarker_options = lb.mp_vision.PoseLandmarkerOptions(
        base_options=pose_base_options,
        running_mode=lb.mp_vision.RunningMode.VIDEO,
        num_poses=1,
        min_pose_detection_confidence=lb.POSE_MIN_DETECTION_CONFIDENCE,
        min_pose_presence_confidence=lb.POSE_MIN_PRESENCE_CONFIDENCE,
        min_tracking_confidence=lb.POSE_MIN_TRACKING_CONFIDENCE,
    )
    pose_landmarker = lb.mp_vision.PoseLandmarker.create_from_options(pose_landmarker_options)

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("摄像头打不开，检查设备连接或索引号")
        return

    tracker = lb.PrimaryUserTracker()
    emotion_recognizer = lb.EmotionRecognizer()
    eye_contact_detector = lb.EyeContactDetector()
    gesture_detector = lb.GestureDetector()
    occlusion_detector = lb.CameraOcclusionDetector()

    # ---------- 决策引擎(新的部分，B线原本没有这个) ----------
    decision_engine = RuleBasedDecisionEngine()

    start_time = time.time()
    cv2.namedWindow("Bombu Live Demo", cv2.WINDOW_NORMAL)

    print("按 q 退出（先点一下摄像头画面窗口，确保它拿到键盘焦点，再按q）")
    print("如果q没反应，可以在终端按 Ctrl+C 强制退出")
    print("这次测试C线未接入，audio_state固定为空，M2只能靠挥手/伸手触发，M1靠人物出现/靠近触发")

    try:
        _run_loop(cap, model, tracker, emotion_recognizer, eye_contact_detector,
                  gesture_detector, occlusion_detector, face_landmarker, pose_landmarker,
                  decision_engine, start_time)
    except KeyboardInterrupt:
        print("\n检测到 Ctrl+C，正在退出...")
    finally:
        cap.release()
        cv2.destroyAllWindows()
        face_landmarker.close()
        pose_landmarker.close()


def _run_loop(cap, model, tracker, emotion_recognizer, eye_contact_detector,
              gesture_detector, occlusion_detector, face_landmarker, pose_landmarker,
              decision_engine, start_time):
    prev_identity_version = tracker.identity_version
    last_timestamp_ms = -1
    last_state_print_time = 0.0
    prev_gesture = "none"  # 用于判断gesture是不是刚变成wave/reach(边沿触发，喂给决策引擎的events)

    while True:
        ret, frame = cap.read()
        if not ret:
            print("读取画面失败")
            break

        frame_height, frame_width = frame.shape[:2]
        now = time.time()

        raw_timestamp_ms = int((now - start_time) * 1000)
        timestamp_ms = max(raw_timestamp_ms, last_timestamp_ms + 1)
        last_timestamp_ms = timestamp_ms

        # ---------- B.2: 人体检测 + 主用户选择/追踪(直接复用line_b_dev的类) ----------
        results = model(frame, classes=[0], conf=lb.CONF_THRESHOLD, verbose=False)

        persons = []
        for box in results[0].boxes:
            x1, y1, x2, y2 = box.xyxy[0].tolist()
            bbox = (x1, y1, x2, y2)
            area_ratio = lb.compute_area_ratio(bbox, frame_width, frame_height)
            detection_conf = float(box.conf[0].item())
            persons.append({"bbox": bbox, "area_ratio": area_ratio, "conf": detection_conf})

        primary_user = tracker.update(persons, lb.AREA_THRESHOLD, now)
        distance_trend = tracker.get_distance_trend()
        distance_level = tracker.get_distance_level(frame_height)

        # ---------- B.8 遮挡检测：全画面，独立于primary_user ----------
        person_present = len(persons) > 0
        is_occluded, occlusion_debug = occlusion_detector.update(frame, person_present, now)

        if tracker.identity_version != prev_identity_version:
            emotion_recognizer.reset()
            eye_contact_detector.reset()
            gesture_detector.reset()
            prev_identity_version = tracker.identity_version

        # ---------- B.5/B.6/B.7/B.8：只有主用户存在时才跑 ----------
        face_detected = False
        cropped_display = None
        face_emotion = "unknown"
        eye_contact = False
        head_pose = None
        gesture = "none"

        if primary_user is not None:
            crop_box = lb.crop_primary_user_region(frame, primary_user["bbox"])
            cropped_bgr, landmarks = lb.detect_face_landmarks(
                frame, crop_box, face_landmarker, timestamp_ms
            )
            cropped_display = cropped_bgr

            if landmarks is not None:
                face_detected = True
                lb.draw_face_landmarks_manual(cropped_display, landmarks)

                crop_h, crop_w = cropped_display.shape[:2]

                face_x1, face_y1, face_x2, face_y2 = lb.compute_face_bbox_from_landmarks(
                    landmarks, crop_w, crop_h
                )
                face_only_crop = cropped_bgr[face_y1:face_y2, face_x1:face_x2]
                face_emotion = emotion_recognizer.maybe_update(face_only_crop, now)

                eye_contact, head_pose = eye_contact_detector.update(
                    landmarks, crop_w, crop_h, now
                )
                if head_pose is not None:
                    cv2.line(cropped_display, head_pose["nose_2d"],
                             head_pose["direction_end_2d"], (0, 220, 255), 2)
            else:
                face_emotion = emotion_recognizer.maybe_update(None, now)
                eye_contact, head_pose = eye_contact_detector.update(None, 0, 0, now)

            if is_occluded:
                gesture = "cover_camera"
            else:
                crop_h, crop_w = cropped_display.shape[:2]
                pose_landmarks = lb.detect_pose_landmarks(cropped_display, pose_landmarker, timestamp_ms)
                if pose_landmarks is not None:
                    lb.draw_wrist_and_shoulder_manual(cropped_display, pose_landmarks)
                gesture, _ = gesture_detector.update(pose_landmarks, crop_w, crop_h, now)
        else:
            if is_occluded:
                gesture = "cover_camera"
            else:
                gesture, _ = gesture_detector.update(None, 0, 0, now)

        # ---------- B.10：汇总VisionState(直接复用line_b_dev的build_vision_state) ----------
        vision_state = lb.build_vision_state(
            person_present, primary_user, tracker, distance_trend, distance_level,
            face_detected, face_emotion, eye_contact, gesture,
        )

        # ---------- 决策引擎：喂入VisionState + 占位AudioState ----------
        audio_state = empty_audio_state()
        gesture_just_detected = gesture in ("wave", "reach") and prev_gesture not in ("wave", "reach")
        prev_gesture = gesture
        events = {
            "loud_noise": False,          # C线未接入，暂时恒False
            "keyword_just_detected": False,  # C线未接入，暂时恒False
            "gesture_just_detected": gesture_just_detected,
        }
        decision = decision_engine.update(vision_state, audio_state, events=events, now=now)

        if now - last_state_print_time >= 1.0:
            last_state_print_time = now
            print(f"[VisionState] {vision_state}")
            print(f"[Decision] M={decision['M']}  action={decision['action_code']}"
                  f"({decision['action_name']})  E={decision['E']} U={decision['U']} I={decision['I']}")

        # ---------- 可视化 ----------
        for person in persons:
            x1, y1, x2, y2 = [int(v) for v in person["bbox"]]
            is_primary = primary_user is not None and person["bbox"] == primary_user["bbox"]
            color = (0, 0, 255) if is_primary else (0, 255, 0)
            thickness = 3 if is_primary else 1
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)

        primary_user_detected = primary_user is not None
        lost_status = ""
        if tracker.lost_since is not None:
            lost_status = f"  lost_for={now - tracker.lost_since:.1f}s"

        line1 = (f"person_present={person_present}  "
                 f"primary_user_detected={primary_user_detected}{lost_status}")
        line2 = f"distance_trend={distance_trend}  distance_level={distance_level}  gesture={gesture}"
        line3 = f"face_emotion={face_emotion}  eye_contact={eye_contact}"
        line4 = f">>> M={decision['M']}   action={decision['action_code']} ({decision['action_name']})"
        line5 = (f">>> E={decision['E']:5.1f}(bit={decision['E_bit']})   "
                 f"U={decision['U']:5.1f}(bit={decision['U_bit']})   "
                 f"I={decision['I']:5.1f}(bit={decision['I_bit']})")
        line6 = f">>> 已播放 {decision['duration_so_far']:.1f}s"

        overlay = frame.copy()
        cv2.rectangle(overlay, (0, 0), (900, 220), (0, 0, 0), -1)
        cv2.addWeighted(overlay, 0.5, frame, 0.5, 0, frame)

        cv2.putText(frame, line1, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
        cv2.putText(frame, line2, (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1)
        cv2.putText(frame, line3, (10, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 255), 1)
        # 决策结果用更大字号、更显眼的颜色，跟上面的原始感知信号区分开
        cv2.putText(frame, line4, (10, 115), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2)
        cv2.putText(frame, line5, (10, 150), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2)
        cv2.putText(frame, line6, (10, 180), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (150, 255, 150), 1)

        cv2.imshow("Bombu Live Demo", frame)

        if cropped_display is not None and cropped_display.size > 0:
            cv2.imshow("Primary User Crop (from line_b_dev)", cropped_display)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or key == 27:
            break
        try:
            if cv2.getWindowProperty("Bombu Live Demo", cv2.WND_PROP_VISIBLE) < 1:
                break
        except cv2.error:
            break


if __name__ == "__main__":
    main()
