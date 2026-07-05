"""
线路C - 开发中主文件（C.1 + ASR + C.2 + C.3）

已实现：
    C.1 语音起止检测
        speech_detected: 基于VAD(Silero VAD)的持续检测开关信号
        起点：连续多帧确认为人声才触发(约60-100ms)，过滤瞬时噪声误触发
        终点：静音容忍(约500-800ms)，避免说话中间的自然停顿被切碎
        最大录音时长上限(10秒)，防止异常情况下永不触发结束
    ASR：语音转文本
        用SenseVoice(通过FunASR调用)，说话结束(speech_end)后，
        把这段完整的语音音频交给SenseVoice转成文字。
    C.2 语音情绪识别(angry/happy/sad/neutral/fear/disgust/surprise/unknown)
        直接复用SenseVoice的原始输出标签(在rich_transcription_postprocess清洗之前)，
        不需要额外模型、不增加任何耗时，跟ASR是同一次推理的副产品。
    C.3 关键词检测(场景二：基于ASR文本匹配，不是常驻低功耗监听)
        在识别出的文本里查找"邦布"/"伊艾斯"及其同音字变体，
        零额外推理成本，反正ASR文本已经有了，只是多做一次字符串查找。

待实现(后续)：
    speech_directed_to_robot 的判断(需要方向/音量/语气等更多信号，本文件先用占位逻辑)
    特殊声音事件检测(巨响/音乐节拍)(SenseVoice的AED能力后续同理可以复用)

运行方式：
    pip install sounddevice numpy silero-vad torch funasr

    (如果 pip install sounddevice 报错缺 portaudio，Mac上先
     brew install portaudio 再重试)

    首次运行会自动从ModelScope下载SenseVoice模型权重(几百MB)，下载一次后本地缓存，
    之后运行不会重复下载。

    python line_c_dev.py

按 Ctrl+C 退出。
"""

import time
import queue
import re

import numpy as np
import sounddevice as sd
import torch
from silero_vad import load_silero_vad
from funasr import AutoModel
from funasr.utils.postprocess_utils import rich_transcription_postprocess

# ---------- C.1 配置区 ----------
SAMPLE_RATE = 16000   # Silero VAD要求的采样率(支持8000/16000)，SenseVoice也支持16kHz输入
FRAME_SIZE = 512       # Silero VAD在16kHz下要求每次输入正好512个样本，不能随便改
FRAME_DURATION_MS = FRAME_SIZE / SAMPLE_RATE * 1000  # 由FRAME_SIZE反推，约32ms

VAD_THRESHOLD = 0.5            # Silero VAD输出的语音概率，超过这个值算"这一帧是人声"
SPEECH_START_CONFIRM_MS = 96   # 连续多久都判定为人声，才真正确认"开始说话"(对应文档60-100ms)
SPEECH_END_SILENCE_MS = 600    # 静音持续多久才判定"说话结束"(对应文档500-800ms)
MAX_RECORDING_SECONDS = 10     # 最大录音时长上限，防止异常情况下永不触发结束

SPEECH_START_CONFIRM_FRAMES = max(1, round(SPEECH_START_CONFIRM_MS / FRAME_DURATION_MS))
SPEECH_END_SILENCE_FRAMES = max(1, round(SPEECH_END_SILENCE_MS / FRAME_DURATION_MS))
MAX_RECORDING_FRAMES = round(MAX_RECORDING_SECONDS * 1000 / FRAME_DURATION_MS)


class SpeechEndpointDetector:
    """
    对应文档 C.1：语音起止检测。
    维护一个简单的状态机：
        IDLE(静音) --连续N帧判定为人声--> SPEAKING(说话中) --静音持续够久--> IDLE

    起点确认：避免瞬时噪声(比如一声咳嗽、椅子响)被误判成"开始说话"。
    终点的静音容忍：避免说话中间的自然停顿(换气、想词)被切成好几段。
    """

    def __init__(self):
        self.state = "IDLE"                   # IDLE / SPEAKING
        self.consecutive_speech_frames = 0     # 用于起点确认计数
        self.consecutive_silence_frames = 0    # 用于终点确认(静音容忍)计数
        self.speech_frame_count = 0            # 当前这段语音已经录了多少帧，用于最大时长限制
        self.audio_buffer = []                 # 当前这段语音的音频数据缓冲区
        self.pre_buffer = []                   # 起点确认期间的音频，确认后一并计入，避免开头丢字

    def update(self, frame_audio, is_speech_frame):
        """
        每个音频块(512样本)调用一次。
        frame_audio: 这一帧的原始音频数据(numpy float32 array，长度512)
        is_speech_frame: 这一帧VAD判断是否是人声(bool)

        返回事件字符串: "speech_start" / "speech_continue" / "speech_end" /
                        "speech_end_forced" / "silence"
        """
        if self.state == "IDLE":
            if is_speech_frame:
                self.consecutive_speech_frames += 1
                self.pre_buffer.append(frame_audio)
                if self.consecutive_speech_frames >= SPEECH_START_CONFIRM_FRAMES:
                    # 正式确认开始说话，把起点确认期间攒的音频一并计入，避免开头被截断
                    self.state = "SPEAKING"
                    self.audio_buffer = list(self.pre_buffer)
                    self.pre_buffer = []
                    self.speech_frame_count = len(self.audio_buffer)
                    self.consecutive_silence_frames = 0
                    return "speech_start"
                return "silence"
            else:
                self.consecutive_speech_frames = 0
                self.pre_buffer = []
                return "silence"

        else:  # SPEAKING
            self.speech_frame_count += 1
            self.audio_buffer.append(frame_audio)  # 静音容忍期内的音频也保留，避免掐头去尾

            if is_speech_frame:
                self.consecutive_silence_frames = 0
            else:
                self.consecutive_silence_frames += 1

            if self.consecutive_silence_frames >= SPEECH_END_SILENCE_FRAMES:
                return self._finish_speech()

            if self.speech_frame_count >= MAX_RECORDING_FRAMES:
                return self._finish_speech(forced=True)

            return "speech_continue"

    def _finish_speech(self, forced=False):
        self.state = "IDLE"
        self.consecutive_speech_frames = 0
        self.consecutive_silence_frames = 0
        self.speech_frame_count = 0
        return "speech_end_forced" if forced else "speech_end"

    def get_buffered_audio(self):
        """返回当前累积的完整语音片段音频数据(numpy array)，供后续ASR等模块使用"""
        if not self.audio_buffer:
            return np.array([], dtype=np.float32)
        return np.concatenate(self.audio_buffer)


def judge_speech_directed_to_robot():
    """
    占位实现。对应文档：speech_directed_to_robot 需要综合方向/音量/语气等线索判断，
    置信度不够时要保守输出，避免机器人对着环境里的对话/电话声莫名其妙搭话。
    C.1阶段先不做这个判断，后续单独实现，暂时统一返回unknown。
    """
    return "unknown"


# ---------- C.3 关键词检测配置区(场景二：基于ASR文本匹配) ----------
# 键: 关键词的"标准形式"(命中后统一返回这个，不管具体是哪个变体命中的)
# 值: 所有需要匹配的读音变体(含标准写法本身)，用于覆盖不同人发音在ASR识别后
#     可能出现的同音字/音近字偏差。下面这些变体是按普通话同音字规律推出来的占位值，
#     建议实际测试几次真实发音，把ASR实际识别出的偏差形式补充进来，比纯语音学规律更准。
KEYWORD_VARIANTS = {
    "邦布": [
        "邦布", "帮布", "帮不", "帮部", "帮步",
        "邦不", "邦部", "邦步", "棒布", "梆布",
        "汪助", "斑", "裆布", "帮助", "浜部",
        "半布", "安す", "光布", "帮户","帆布",
    ],
    "伊艾斯": [
        "伊艾斯", "伊爱斯", "依爱斯", "衣爱斯", "医爱斯",
        "伊艾丝", "伊爱丝", "依艾斯", "衣艾斯","y",
        "Yes", "ES","BS",
        "一爱斯", "一艾斯", "一艾丝", "一爱丝",
        "一爱死", "一艾死", "一艾丝", "一爱丝",
        "一爱思", "一艾思", "一艾斯", "一爱斯",
        "一爱司", "一艾司", "一艾斯", "一爱斯",
        "一爱斯", "一艾斯", "一艾丝","イ斯",
    ],
}


def detect_keyword(asr_text):
    """
    对应文档 C.3 场景二：基于ASR文本的关键词匹配。
    在识别出的文本里查找目标关键词及其同音变体，命中任意一个变体都统一返回
    关键词的标准形式，下游不需要关心具体是哪个变体命中的。

    返回: 匹配到的标准关键词("邦布"/"伊艾斯")，都没匹配到返回"none"
    """
    if not asr_text:
        return "none"
    for standard_form, variants in KEYWORD_VARIANTS.items():
        if any(variant in asr_text for variant in variants):
            return standard_form
    return "none"


# ---------- ASR 配置区 ----------
ASR_DEVICE = "cpu"  # SenseVoice通过FunASR调用，device可选"cpu"/"cuda:0"，
                     # Apple Silicon下如果装了支持mps的torch，也可以尝试改成"mps"看是否更快，
                     # 不确定是否兼容时先用"cpu"保证能跑通
MIN_ASR_AUDIO_SECONDS = 0.3  # 音频片段太短(可能是误触发的极短噪声)就不送去ASR，省一次无意义的推理

# ---------- C.2 语音情绪识别配置区(复用SenseVoice原始输出，不需要额外模型) ----------
# SenseVoice原始输出格式类似: <|zh|><|HAPPY|><|Speech|><|withitn|>今天天气怎么样？
# 标签依次是: 语种 / 情绪 / 声音事件 / 是否做了标点数字格式化
# 映射到线路B/C统一使用的7类标准情绪词表(angry/happy/sad/neutral/fear/disgust/surprise/unknown)
SENSEVOICE_EMOTION_TAG_MAP = {
    "HAPPY": "happy",
    "SAD": "sad",
    "ANGRY": "angry",
    "NEUTRAL": "neutral",
    "FEARFUL": "fear",
    "DISGUSTED": "disgust",
    "SURPRISED": "surprise",
}


def extract_emotion_from_raw_text(raw_text):
    """
    从SenseVoice的原始输出(rich_transcription_postprocess清洗之前)里解析情绪标签。
    遍历所有标签找第一个能匹配情绪词表的，不硬编码标签出现的位置顺序，更稳妥。
    没找到匹配的情绪标签(比如模型判断不确定)时返回unknown，不编造结果。
    """
    tags = re.findall(r"<\|([^|]+)\|>", raw_text)
    for tag in tags:
        mapped = SENSEVOICE_EMOTION_TAG_MAP.get(tag.upper())
        if mapped:
            return mapped
    return "unknown"


def load_asr_model():
    """
    加载SenseVoice模型(通过FunASR的AutoModel加载)。
    不传vad_model参数：因为C.1已经自己做了VAD和端点检测，喂给SenseVoice的已经是
    切好的单段语音，不需要它再做一次VAD分段，避免重复处理。
    """
    return AutoModel(model="iic/SenseVoiceSmall", device=ASR_DEVICE, disable_update=True)


def transcribe_audio(asr_model, audio_segment):
    """
    对应"ASR：语音转文本" + "C.2语音情绪识别"两部分。
    SenseVoice的原始输出本身就带情绪标签(在rich_transcription_postprocess清洗掉之前)，
    这里顺手把它解析出来，不需要额外推理、不增加任何耗时，等于免费拿到C.2的结果。

    输入: audio_segment，C.1切好的一段完整语音(numpy float32 array, 16kHz)
    返回: (clean_text, speech_emotion)
        clean_text: 识别出的干净文本(字符串)，识别失败或音频太短时为空字符串
        speech_emotion: angry/happy/sad/neutral/fear/disgust/surprise/unknown，
                         跟线路B表情识别的类别体系保持一致
    """
    duration_s = len(audio_segment) / SAMPLE_RATE
    if duration_s < MIN_ASR_AUDIO_SECONDS:
        return "", "unknown"

    try:
        result = asr_model.generate(
            input=audio_segment,
            cache={},
            language="auto",  # 自动语种检测("zh"/"en"/"yue"/"ja"/"ko"等)
            use_itn=True,      # 输出带标点和数字格式化，更适合直接展示/下游语义理解用
        )
        raw_text = result[0]["text"]
        clean_text = rich_transcription_postprocess(raw_text)
        speech_emotion = extract_emotion_from_raw_text(raw_text)
        return clean_text, speech_emotion
    except Exception as e:
        print(f"ASR识别出错(跳过这一次): {e}")
        return "", "unknown"


def main():
    print("加载Silero VAD模型(首次运行可能需要几秒初始化)...")
    vad_model = load_silero_vad()
    print("VAD模型加载完成")

    print("加载SenseVoice ASR模型(首次运行会从ModelScope下载权重，需要联网)...")
    asr_model = load_asr_model()
    print("ASR模型加载完成")

    print(f"帧大小: {FRAME_SIZE}样本 (~{FRAME_DURATION_MS:.1f}ms)  "
          f"起点确认: {SPEECH_START_CONFIRM_FRAMES}帧  "
          f"终点静音容忍: {SPEECH_END_SILENCE_FRAMES}帧")

    detector = SpeechEndpointDetector()
    audio_queue = queue.Queue()

    def audio_callback(indata, frames, time_info, status):
        if status:
            print(f"音频流状态警告: {status}")
        audio_queue.put(indata[:, 0].copy())  # 只取单声道

    print(f"开始监听麦克风 (采样率{SAMPLE_RATE}Hz)")
    print("按 Ctrl+C 退出\n")

    speech_detected = False
    last_status_print_time = 0.0

    try:
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=FRAME_SIZE,
            callback=audio_callback,
        ):
            while True:
                frame_audio = audio_queue.get()  # 阻塞等待下一块音频

                audio_tensor = torch.from_numpy(frame_audio)
                speech_prob = vad_model(audio_tensor, SAMPLE_RATE).item()
                is_speech_frame = speech_prob >= VAD_THRESHOLD

                event = detector.update(frame_audio, is_speech_frame)
                now = time.time()

                if event == "speech_start":
                    speech_detected = True
                    print(f"[C.1] speech_start   (VAD概率={speech_prob:.2f})")

                elif event in ("speech_end", "speech_end_forced"):
                    speech_detected = False
                    audio_segment = detector.get_buffered_audio()
                    duration_s = len(audio_segment) / SAMPLE_RATE
                    speech_directed = judge_speech_directed_to_robot()

                    forced_tag = "(达到最大时长上限)" if event == "speech_end_forced" else ""
                    print(f"[C.1] {event}{forced_tag}  时长={duration_s:.2f}s  "
                          f"speech_directed_to_robot={speech_directed}")

                    # ---------- ASR + C.2语音情绪识别：一次调用，两个结果 ----------
                    asr_start = time.time()
                    asr_text, speech_emotion = transcribe_audio(asr_model, audio_segment)
                    asr_elapsed = time.time() - asr_start
                    if asr_text:
                        print(f"    [ASR] \"{asr_text}\"  "
                              f"speech_emotion={speech_emotion}  (识别耗时{asr_elapsed:.2f}s)")

                        # ---------- C.3：基于ASR文本的关键词检测 ----------
                        keyword = detect_keyword(asr_text)
                        if keyword != "none":
                            print(f"    [C.3] 检测到关键词: {keyword}")
                    else:
                        print(f"    [ASR] (空/识别失败/片段太短)")

                # speech_detected 状态按1秒节流打印，避免刷屏(跟线路B的VisionState打印同一个思路)
                if now - last_status_print_time >= 1.0:
                    last_status_print_time = now
                    print(f"    [状态] speech_detected={speech_detected}  "
                          f"当前VAD概率={speech_prob:.2f}")

    except KeyboardInterrupt:
        print("\n检测到 Ctrl+C，正在退出...")


if __name__ == "__main__":
    main()
