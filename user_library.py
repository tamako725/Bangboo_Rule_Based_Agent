"""
线路B - B.11（可选）：用户库 —— 20人上限的人脸身份库

背景/设计讨论见对话记录，这里只记结论：

    - 谁够格被自动注册进库：某个人成为主用户(primary_user)后连续满
      ENROLLMENT_MIN_PRIMARY_SECONDS(30)秒，且这期间decision_engine至少进入过一次
      M2(直接互动)状态，才视为"真实交互"，够格被自动拍照+注册。单纯被摄像头扫到、
      路过、或者刚成为主用户但机器人还没判定为在互动，都不会触发注册——这个判断
      由EnrollmentTracker完成，但它本身不知道M2是什么，由调用方(bombu_live_demo.py
      的_run_loop)把decision_engine算出来的decision['M']喂进来。
    - LRU淘汰同理只认"真实交互"：UserLibrary.touch()（更新last_interaction_at）
      只应在decision_engine判定为M2时调用，不是随便检测到人脸就调用，否则一个
      路人如果多待了几秒，可能把真正的家庭成员挤出库外，语义上不对。
    - FACE_ID_ENABLED是唯一需要的总开关：设成False后，UserLibrary的match/enroll/
      touch/add_embedding_sample全部短路成空操作，不产生任何磁盘IO，也不会跑
      DeepFace推理(见line_b_dev.py FaceIdentifier.maybe_update的短路判断)。
      调用方(line_b_dev.py/bombu_live_demo.py)不需要为这个开关加任何if判断，
      本模块自己负责短路。

已知限制(如实告知，不夸大可靠性，跟README"已知限制"一节风格保持一致)：
    - 人脸识别用DeepFace的SFace模型算embedding，20人以内闭集比对，在普通USB摄像头、
      家用光照条件下能达到"猜出大概是谁"这类个性化互动体验的可用程度，达不到
      门禁/支付级别的准确率——双胞胎/近亲长相相似、戴口罩/墨镜、逆光、大侧脸角度
      都可能识别错，不能当成安全认证机制用。
    - RECOGNITION_MATCH_THRESHOLD用的是DeepFace官方给SFace+cosine的默认阈值
      (0.593)，未用真实数据重新校准，跟B线其余占位阈值属于同一类"能跑但没调优"。
    - 自动拍照入库涉及生物识别敏感信息，只应在明确告知/获得同意的场景下启用，
      且提供了UserLibrary.remove_user()作为人工删除单个用户的出口，不是纯静默
      单向采集。
"""

import json
import os
import uuid

import cv2
import numpy as np

# ---------- 总开关 ----------
# 唯一需要的可操控变量：设为False即可完全禁用整个用户库功能(不识别/不注册/不淘汰/
# 不产生任何文件IO/不跑任何DeepFace推理)，B线其余逻辑不受影响。
FACE_ID_ENABLED = True

# ---------- 配置区 ----------
MAX_LIBRARY_SIZE = 20
ENROLLMENT_MIN_PRIMARY_SECONDS = 30.0   # 连续成为主用户至少这么久，且期间进过M2，才够格注册

RECOGNITION_MODEL_NAME = "SFace"        # 轻量、速度快，20人闭集比对够用
RECOGNITION_DISTANCE_METRIC = "cosine"
RECOGNITION_MATCH_THRESHOLD = 0.593     # DeepFace对SFace+cosine的官方默认阈值，未实测校准
# 2026-07更新(第一次)：从1.0调到2.0秒，缓解卡顿——当时人脸身份识别每周期要跑
# "centerface检测+SFace embedding"两次模型推理，且全部跑在主线程/视频渲染同一个
# 循环里(不像C/D线是独立进程)，1Hz频率实测明显卡顿。
# 2026-07更新(第二次)：改回1.0秒。见FaceIdentifier.maybe_update()和本文件
# RECOGNITION_DETECTOR_BACKEND上面"第四版"的说明——现在正常路径已经改成复用
# B.5(line_b_dev.py的face_landmarker)已经算出的双眼关键点自己对齐，
# detector_backend="skip"，每周期只需要一次模型推理(embedding)，不再重复跑
# centerface检测，实测卡顿问题已缓解，用户确认后改回1Hz以换取更快的身份确认速度。
# 已识别的身份本身也是"粘滞"的(见FaceIdentifier.reset()的说明)，不会因为
# 确认慢一点就在画面上消失，如果之后又出现卡顿，这里是第一个可以往回调的地方。
RECOGNITION_INFER_INTERVAL_SECONDS = 1.0
# 2026-07修复(第一版)：不能用"skip"。SFace这类人脸识别模型依赖"对齐"(按双眼位置
# 把脸转正/裁到标准尺度)才能稳定出embedding，detector_backend="skip"会让DeepFace
# 完全跳过检测+对齐，直接把我们自己框的裁剪区域(只是普通的矩形裁剪，双眼没有被
# 摆正)硬喂给模型——这会导致同一个人只是换个角度/距离拍，embedding就漂移得很
# 厉害，实测中出现过同一个人被连续注册成两个不同用户、彼此余弦距离高达0.83~0.93
# (远超RECOGNITION_MATCH_THRESHOLD=0.593)的情况。
#
# 2026-07修复(第二版)：第一版改成"opencv"后，在实际部署环境里又踩了一个新坑——
# DeepFace的opencv检测器依赖opencv-python自带的Haar cascade数据文件
# (cv2/data/haarcascade_frontalface_default.xml)，但这个数据文件在部分
# opencv-python安装方式下会缺失(比如混装了opencv-python-headless、或者装的
# 版本/渠道没带全data目录)，一旦缺失，DeepFace.represent()每次都会抛
# "Confirm that opencv is installed..."这个异常，被maybe_update()的try/except
# 兜住不崩溃，但代价是识别功能整体静默失效(embedding永远算不出来)——实测确认过。
# 改用"mediapipe"：这个backend不依赖任何opencv自带的数据文件，而且mediapipe本身
# 已经是这个项目B线的核心依赖、同一个进程里已经稳定并存了好几个mediapipe实例
# (face_landmarker/face_scout_landmarker/gesture_recognizer)，不会引入新的ABI
# 冲突风险(README里提到的mediapipe/torch冲突是另一类问题，不适用于"同进程多个
# mediapipe实例"这种情况，那本来就是这个项目一直在用的正常用法)。
#
# 2026-07修复(第三版)：第二版改成"mediapipe"后，实际部署环境又报了新错误——
# "module 'mediapipe' has no attribute 'solutions'"。DeepFace的mediapipe检测器
# 内部用的是旧版"Solutions" API(`mp.solutions.face_detection`)，但这个项目其余
# 地方(包括DeepFace自己的Tasks API检测器)用的都是新版Tasks API，装的mediapipe
# 版本没有导出`mp.solutions`这个旧接口——踩坑连续两次都是"DeepFace某个检测后端
# 依赖了一个在当前环境里缺失的旧版/可选组件"这个同一类问题。
# 改用"centerface"：这是DeepFace自带的一个很小的独立ONNX人脸检测模型，只依赖
# `cv2.dnn`(opencv编译进主库的核心DNN推理模块，不是像Haar cascade那样的可选
# 数据文件，几乎不可能缺失)去跑推理，不依赖mediapipe的任何API、也不依赖
# ultralytics的特定版本(yolov8n-face这个选项对ultralytics版本有硬性要求，
# 且权重挂在Google Drive上，直接下载经常会遇到确认页面/限流问题，风险也不小，
# 权衡后没选它)。权重文件从GitHub直接下载(几MB，比其他检测器都小)，首次运行
# 需要联网，之后走本地缓存。目前这是踩坑最少的一个选择。
#
# 2026-07更新(第四版，降低卡顿)：这个值现在只在"兜底路径"上还会用到——正常路径
# 已经改成FaceIdentifier自己复用B.5(line_b_dev.py的face_landmarker)已经算出来的
# 双眼关键点做对齐(见line_b_dev.py的align_face_by_eyes/
# estimate_eye_centers_from_landmarks)，对齐后detector_backend直接传"skip"，
# 不再调用DeepFace内部的centerface检测器，省掉每个识别周期里"检测+embedding"
# 两次模型推理中的一次。只有极端情况下调用方没能提供双眼关键点时(理论上不应该
# 发生，因为送进来的裁剪本来就是从landmarks算出来的)，才会退回到这里配置的
# centerface重新检测+对齐，牺牲速度换稳妥。也就是说，之前"skip会导致同一人被
# 识别成两个用户"的坑，根源是"完全不对齐"，不是"skip"这个参数本身——现在自己
# 做了对齐再用skip，不会重新踩回那个坑。
RECOGNITION_DETECTOR_BACKEND = "centerface"

EMBEDDINGS_PER_USER = 5                    # 每个用户最多保留几份embedding样本(滚动窗口)
MIN_FACE_AREA_RATIO_FOR_ENROLLMENT = 0.02  # 用来注册/入库的那一帧，人脸占比不能太小/太糊

USER_LIBRARY_DIR = "user_library"
USER_LIBRARY_INDEX_PATH = os.path.join(USER_LIBRARY_DIR, "index.json")
USER_LIBRARY_PHOTOS_DIR = os.path.join(USER_LIBRARY_DIR, "photos")


def _cosine_distance(a, b):
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    if denom == 0:
        return 1.0
    return 1.0 - float(np.dot(a, b) / denom)


class UserLibrary:
    """
    20人上限的用户身份库，JSON+照片文件持久化(规模小，不需要引入数据库)。

    FACE_ID_ENABLED=False(或构造时传enabled=False)时，match/enroll/touch/
    add_embedding_sample全部直接短路返回，不读写任何文件。
    """

    def __init__(self, enabled=None, index_path=USER_LIBRARY_INDEX_PATH,
                 photos_dir=USER_LIBRARY_PHOTOS_DIR):
        self.enabled = FACE_ID_ENABLED if enabled is None else enabled
        self._index_path = index_path
        self._photos_dir = photos_dir
        self.users = {}  # user_id -> {embeddings, created_at, last_interaction_at, photo_path}
        if self.enabled:
            self._load()

    # ---------- 持久化 ----------
    def _load(self):
        os.makedirs(self._photos_dir, exist_ok=True)
        if not os.path.exists(self._index_path):
            self.users = {}
            return
        try:
            with open(self._index_path, "r") as f:
                payload = json.load(f)
            self.users = payload.get("users", {})
        except (json.JSONDecodeError, OSError):
            print(f"[UserLibrary] 索引文件损坏/读取失败，视为空库启动: {self._index_path}")
            self.users = {}
        self._ensure_slots_assigned()

    def _save(self):
        if not self.enabled:
            return
        os.makedirs(os.path.dirname(self._index_path) or ".", exist_ok=True)
        tmp_path = self._index_path + ".tmp"
        with open(tmp_path, "w") as f:
            json.dump({"users": self.users}, f)
        os.replace(tmp_path, self._index_path)  # 原子替换，避免写一半时被读到/被中断成半截文件

    # ---------- 匹配 ----------
    def match(self, embedding):
        """
        返回 (user_id, best_distance)。
        库为空/未启用/embedding为None时返回(None, None)；
        有库内数据但没人距离够近时返回(None, best_distance)，方便调用方按需打日志；
        命中时返回(user_id, distance)，distance <= RECOGNITION_MATCH_THRESHOLD。
        """
        if not self.enabled or not self.users or embedding is None:
            return None, None

        best_user_id = None
        best_distance = None
        for user_id, record in self.users.items():
            for sample in record.get("embeddings", []):
                d = _cosine_distance(embedding, sample)
                if best_distance is None or d < best_distance:
                    best_distance = d
                    best_user_id = user_id

        if best_distance is not None and best_distance <= RECOGNITION_MATCH_THRESHOLD:
            return best_user_id, best_distance
        return None, best_distance

    # ---------- 交互时间戳(供LRU淘汰用) ----------
    def touch(self, user_id, now):
        """
        只应在decision_engine判定为M2(真实互动)时调用，而不是随便检测到人脸就调用，
        否则LRU淘汰的语义会失真(见模块顶部说明)。
        """
        if not self.enabled or user_id not in self.users:
            return
        self.users[user_id]["last_interaction_at"] = now
        self._save()

    def add_embedding_sample(self, user_id, embedding):
        """
        已识别用户又拿到一份新embedding样本时追加，滚动保留最近EMBEDDINGS_PER_USER份，
        提升后续比对对表情/角度/光照变化的鲁棒性。
        """
        if not self.enabled or user_id not in self.users or embedding is None:
            return
        samples = self.users[user_id].setdefault("embeddings", [])
        samples.append(list(np.asarray(embedding, dtype=float)))
        if len(samples) > EMBEDDINGS_PER_USER:
            del samples[0]
        self._save()

    # ---------- 注册新用户 ----------
    def enroll(self, embedding, face_crop_bgr, now):
        """
        注册一个新用户；超过MAX_LIBRARY_SIZE时先淘汰last_interaction_at最久远的一个。
        返回新分配的user_id；未启用/embedding为空时返回None，不做任何事。
        """
        if not self.enabled or embedding is None:
            return None

        if len(self.users) >= MAX_LIBRARY_SIZE:
            self._evict_oldest()

        user_id = f"user_{uuid.uuid4().hex[:8]}"
        photo_path = None
        if face_crop_bgr is not None and getattr(face_crop_bgr, "size", 0) > 0:
            os.makedirs(self._photos_dir, exist_ok=True)
            photo_path = os.path.join(self._photos_dir, f"{user_id}.jpg")
            cv2.imwrite(photo_path, face_crop_bgr)

        self.users[user_id] = {
            "embeddings": [list(np.asarray(embedding, dtype=float))],
            "created_at": now,
            "last_interaction_at": now,
            "photo_path": photo_path,
            "slot": self._allocate_slot(),  # 供display_label()显示known01~known20用
        }
        self._save()
        label = self.display_label(user_id)
        print(f"[UserLibrary] 注册新用户 {user_id}（{label}，当前库内 {len(self.users)}/{MAX_LIBRARY_SIZE}）")
        return user_id

    # ---------- 显示标签(known01~known20) ----------
    def _allocate_slot(self):
        """
        分配一个1~MAX_LIBRARY_SIZE范围内、当前没有被任何在库用户占用的最小编号。
        淘汰/删除用户时不需要显式"归还"槽位——这里每次都是现从self.users里的占用
        情况现算，被淘汰的用户从self.users里删掉的那一刻，它的槽位自然就空出来了，
        下一个新用户会优先复用这个编号，而不是一直往后递增。
        """
        used_slots = {record.get("slot") for record in self.users.values()
                      if record.get("slot") is not None}
        for slot in range(1, MAX_LIBRARY_SIZE + 1):
            if slot not in used_slots:
                return slot
        # 正常情况下走不到这里(size上限本来就是MAX_LIBRARY_SIZE，且这里在enroll()里
        # 已经先淘汰过一次)；真出现异常也不炸，给个超出正常范围的编号，display_label()
        # 显示出来能一眼看出不对劲，方便排查，而不是直接抛异常打断整条视觉流水线。
        return MAX_LIBRARY_SIZE + 1

    def _ensure_slots_assigned(self):
        """
        兼容"这个功能上线之前就已存在的index.json"(没有slot字段)：按created_at从早到晚
        的顺序，给缺slot的用户补上槽位分配，并立刻持久化，之后就跟正常注册的用户一样了。
        """
        missing_ids = [uid for uid, record in self.users.items() if record.get("slot") is None]
        if not missing_ids:
            return
        missing_ids.sort(key=lambda uid: self.users[uid].get("created_at", 0))
        for uid in missing_ids:
            self.users[uid]["slot"] = self._allocate_slot()
        self._save()

    def display_label(self, user_id):
        """
        返回给该用户的展示标签，如"known05"，用于叠加显示在检测框上(primary_user后面)。
        user_id为None/不在库里/未启用时返回None，调用方按None处理成"不显示"。
        """
        if not self.enabled or user_id is None:
            return None
        record = self.users.get(user_id)
        if record is None:
            return None
        slot = record.get("slot")
        if slot is None:
            return None
        return f"known{slot:02d}"

    def _evict_oldest(self):
        if not self.users:
            return
        oldest_id = min(self.users, key=lambda uid: self.users[uid].get("last_interaction_at", 0))
        photo_path = self.users[oldest_id].get("photo_path")
        if photo_path and os.path.exists(photo_path):
            try:
                os.remove(photo_path)
            except OSError:
                pass
        del self.users[oldest_id]
        print(f"[UserLibrary] 库已满，淘汰最久未交互用户 {oldest_id}")

    def remove_user(self, user_id):
        """人工删除出口(合规/隐私需要)，不依赖LRU，随时可调用。返回是否真的删除了。"""
        if user_id not in self.users:
            return False
        photo_path = self.users[user_id].get("photo_path")
        if photo_path and os.path.exists(photo_path):
            try:
                os.remove(photo_path)
            except OSError:
                pass
        del self.users[user_id]
        self._save()
        return True

    def size(self):
        return len(self.users)


class EnrollmentTracker:
    """
    按主用户身份版本号(tracker.identity_version)区分"主用户会话"，跟踪：
        - 这个人从什么时候开始连续是主用户(session_start)
        - 这期间decision_engine有没有进过至少一次M2

    满足"连续>=ENROLLMENT_MIN_PRIMARY_SECONDS秒 且 期间见过M2"时，
    should_attempt_enrollment()才返回True；调用方尝试匹配/注册后调用mark_decided()，
    同一个identity_version只会触发一次判定，避免同一个人被反复注册/反复尝试。

    只维护"够不够格判定"这一层状态，不直接碰UserLibrary/DeepFace——具体去匹配还是
    注册，由调用方(bombu_live_demo.py)拿着当前的人脸embedding决定。
    """

    def __init__(self):
        self._session_identity_version = None
        self._session_start = None
        self._reached_m2 = False
        self._decided = False  # 这个session是否已经尝试过匹配/注册，避免重复触发

    def update(self, identity_version, primary_user_detected, m_channel, now):
        # 2026-07新增诊断打印：30s+M2门槛判定不到的常见原因之一是"计时器一直被
        # 重置，从来没攒够30秒"——如果不打印出来，用户完全没法判断是这个原因还是
        # 别的原因(比如注册时的质量门槛没过)。只在"已经攒了一段时间(>2秒，避免
        # 正常的短暂抖动也刷屏)的会话被清零"时才打印，不是每次都打印。
        if not primary_user_detected:
            if self._session_start is not None and now - self._session_start > 2.0:
                print(f"[EnrollmentTracker] 主用户丢失，30s连续计时清零"
                      f"(之前已持续{now - self._session_start:.1f}s，"
                      f"reached_m2={self._reached_m2})")
            self._session_identity_version = None
            self._session_start = None
            self._reached_m2 = False
            self._decided = False
            return

        if identity_version != self._session_identity_version:
            if self._session_start is not None and now - self._session_start > 2.0:
                print(f"[EnrollmentTracker] 主用户身份(identity_version)变化，"
                      f"30s连续计时重新开始(之前已持续{now - self._session_start:.1f}s，"
                      f"reached_m2={self._reached_m2})——如果这个提示频繁出现，说明"
                      f"主用户追踪不够稳定(短暂丢失/重新捕获)，计时器一直攒不够30秒，"
                      f"见PrimaryUserTracker.LOST_TOLERANCE_SECONDS")
            self._session_identity_version = identity_version
            self._session_start = now
            self._reached_m2 = False
            self._decided = False

        if m_channel == "M2":
            self._reached_m2 = True

    def should_attempt_enrollment(self, now):
        if self._decided or self._session_start is None or not self._reached_m2:
            return False
        return (now - self._session_start) >= ENROLLMENT_MIN_PRIMARY_SECONDS

    def mark_decided(self):
        """调用方尝试过匹配/注册后调用(不管是否成功)，避免同一session反复触发。"""
        self._decided = True
