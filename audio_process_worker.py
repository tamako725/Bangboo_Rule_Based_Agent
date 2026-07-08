"""
C线独立进程worker。

只import line_c_dev，完全不碰line_b_dev/cv2/mediapipe，作为一个真正独立的
操作系统进程运行(由bombu_live_demo.py用subprocess启动，不是多线程)。

为什么要用独立进程而不是多线程：mediapipe(B线用)和torch/funasr(C线用)这两个库
各自内部静态链接了自己的一套C++基础库实现，同进程里共存会导致底层mutex状态冲突，
报"mutex lock failed"直接abort整个进程——这是原生库层面的ABI冲突，不是Python代码
能规避的，唯一可靠的解法是让它们分别跑在不同的操作系统进程里，进程之间有独立的
地址空间，不可能发生符号/ABI层面的冲突。

跟主进程的通信方式：写本地JSON文件(BOMBU_AUDIO_STATE_PATH)，采用"写临时文件+
原子rename"的方式，避免主进程读到写了一半的文件。一次性事件(keyword等)用递增计数器
而不是布尔值表示，因为跨进程没法做"读了就清零"这种操作(会有竞态)，主进程自己记录
"上次看到的计数器值"，计数器变大了就代表"这次读取的间隔内发生过这个事件"，逻辑上
跟之前线程版本的"读了就清空"是等价的。

运行方式：
    python audio_process_worker.py
    (一般不需要手动运行，由bombu_live_demo.py自动用subprocess拉起)
"""

import json
import os
import tempfile
import time

import torch

import line_c_dev as lc

STATE_FILE_PATH = os.environ.get("BOMBU_AUDIO_STATE_PATH", "bombu_audio_state.json")
LIGHTWEIGHT_AUDIO = os.environ.get("BOMBU_AUDIO_LIGHTWEIGHT", "0") == "1"
DISABLE_INTENT = os.environ.get("BOMBU_DISABLE_INTENT", "0") == "1"

STALE_RESET_SECONDS = 5.0  # 说完话超过这么久没有新的语音结果，就把展示状态重置回中性值
                            # (asr_text=""/keyword="none"/semantic_intent="unknown"等)。
                            # 这只影响持续状态字段在画面上的展示，不影响决策——decision_engine
                            # 真正依赖的一次性事件(keyword_just_detected等)本来就只触发一次，
                            # 不会因为这个字段"看起来一直没变"而被重复触发，纯粹是体验层面的修复：
                            # 避免界面上一直挂着很久以前说的那句话，让人误以为程序卡住了。


def _atomic_write_json(path, data):
    """写临时文件再rename，避免读者读到写了一半的文件(rename在同一文件系统内是原子操作)"""
    dir_name = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, prefix=".bombu_audio_state_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


class _StateWriter:
    """
    维护当前的持续状态字段 + 一次性事件计数器，每次有更新就整体写一次JSON文件。
    计数器只增不减，主进程通过比较"这次读到的计数器" vs "上次读到的计数器"
    是否变大，来判断"这个事件在这次读取间隔内有没有发生过"。
    """

    def __init__(self, path):
        self._path = path
        self._continuous = {
            "speech_detected": False,
            "speech_directed_to_robot": "unknown",
            "asr_text": "",
            "speech_emotion": "unknown",
            "keyword": "none",
            "beat_detected": False,
            "semantic_intent": "unknown",
            "semantic_intent_confidence": 0.0,
        }
        self._event_counters = {
            "loud_noise": 0,
            "keyword_just_detected": 0,
            "command_stop_just_detected": 0,
            "environmental_play_just_detected": 0,
        }
        self._flush()

    def update_continuous(self, **fields):
        self._continuous.update(fields)
        self._flush()

    def raise_event(self, event_name):
        self._event_counters[event_name] += 1
        self._flush()

    def _flush(self):
        payload = {
            "state": self._continuous,
            "event_counters": self._event_counters,
            "written_at": time.time(),
        }
        _atomic_write_json(self._path, payload)


def main():
    print(f"[音频进程] 状态文件路径: {os.path.abspath(STATE_FILE_PATH)}")
    print("[音频进程] 加载Silero VAD模型...")
    vad_model = lc.load_silero_vad()
    if LIGHTWEIGHT_AUDIO:
        asr_model = None
        intent_classifier = None
        print("[音频进程] 轻量音频模式：跳过ASR/语义模型，只使用VAD、巨响和节拍检测")
    else:
        print("[音频进程] 加载SenseVoice ASR模型(如果本地没缓存，会从ModelScope下载权重)...")
        asr_model = lc.load_asr_model()
        if DISABLE_INTENT:
            intent_classifier = None
            print("[音频进程] 跳过语义意图模型(BOMBU_DISABLE_INTENT=1)，保留ASR和关键词检测")
        else:
            print("[音频进程] 加载bge-small-zh-v1.5语义意图分类模型(如果本地没缓存，会从ModelScope下载权重)...")
            intent_model = lc.load_intent_model()
            intent_classifier = lc.IntentClassifier(intent_model)
    print("[音频进程] 全部模型加载完成，开始监听麦克风\n")

    writer = _StateWriter(STATE_FILE_PATH)

    detector = lc.SpeechEndpointDetector()
    loud_noise_detector = lc.LoudNoiseDetector()
    beat_detector = lc.BeatDetector()

    last_asr_result_time = time.time()
    already_reset_to_neutral = True  # 还没说过话，本来就是中性状态

    import queue
    import sounddevice as sd

    audio_queue = queue.Queue()
    audio_input_device, input_sample_rate, input_blocksize = lc.get_audio_stream_config()
    if audio_input_device is not None:
        print(f"[音频进程] 使用麦克风设备: {audio_input_device}")
    print(f"[音频进程] 输入采样率: {input_sample_rate}Hz -> 处理采样率: {lc.SAMPLE_RATE}Hz")

    def audio_callback(indata, frames, time_info, status):
        if status:
            print(f"[音频进程] 音频流状态警告: {status}")
        audio_queue.put(indata[:, 0].copy())

    with sd.InputStream(
        device=audio_input_device,
        samplerate=input_sample_rate,
        channels=1,
        dtype="float32",
        blocksize=input_blocksize,
        callback=audio_callback,
    ):
        try:
            while True:
                frame_audio = lc.convert_input_audio_frame(audio_queue.get(), input_sample_rate)
                now = time.time()

                is_loud_noise, noise_debug = loud_noise_detector.update(frame_audio, now)
                current_rms = noise_debug["rms"]
                if is_loud_noise:
                    writer.raise_event("loud_noise")

                beat_detected = beat_detector.update(frame_audio, now)

                audio_tensor = torch.from_numpy(frame_audio)
                speech_prob = vad_model(audio_tensor, lc.SAMPLE_RATE).item()
                is_speech_raw = speech_prob >= lc.VAD_THRESHOLD

                is_near_field = current_rms >= lc.NEAR_FIELD_MIN_RMS
                is_speech_frame_for_start = is_speech_raw and is_near_field
                is_speech_frame_for_continue = is_speech_raw

                event = detector.update(frame_audio, is_speech_frame_for_start, is_speech_frame_for_continue)

                if event == "speech_start":
                    writer.update_continuous(speech_detected=True, beat_detected=beat_detected)

                elif event in ("speech_end", "speech_end_forced"):
                    speech_directed = lc.judge_speech_directed_to_robot()
                    keyword = "none"
                    intent_label, intent_confidence = "unknown", 0.0

                    if LIGHTWEIGHT_AUDIO:
                        asr_text = ""
                        speech_emotion = "unknown"
                        print("    [VAD] speech_end，轻量模式未做ASR")
                    else:
                        audio_segment = detector.get_buffered_audio()
                        asr_text, speech_emotion = lc.transcribe_audio(asr_model, audio_segment)

                        if asr_text:
                            keyword = lc.detect_keyword(asr_text)
                            if intent_classifier is not None:
                                intent_label, intent_confidence = intent_classifier.classify(asr_text)
                            print(f"    [ASR] \"{asr_text}\"  speech_emotion={speech_emotion}  "
                                  f"keyword={keyword}  semantic_intent={intent_label}({intent_confidence:.2f})")
                        else:
                            print("    [ASR] (空/识别失败/片段太短)")

                    writer.update_continuous(
                        speech_detected=False,
                        speech_directed_to_robot=speech_directed,
                        asr_text=asr_text,
                        speech_emotion=speech_emotion,
                        keyword=keyword,
                        beat_detected=beat_detected,
                        semantic_intent=intent_label,
                        semantic_intent_confidence=intent_confidence,
                    )
                    last_asr_result_time = now
                    already_reset_to_neutral = (asr_text == "")  # 识别失败/太短时本来就是中性值，
                                                                   # 不用标记成"非中性"，避免稍后
                                                                   # 做一次多余的重置写入

                    if keyword != "none":
                        writer.raise_event("keyword_just_detected")
                    if intent_label == "command_stop":
                        writer.raise_event("command_stop_just_detected")
                    if intent_label == "environmental_play":
                        writer.raise_event("environmental_play_just_detected")

                else:
                    # "silence" / "speech_continue"：只有beat_detected每帧都可能变，其余字段不用动，
                    # 但要顺便检查一下是不是该把展示状态重置回中性了(说完话太久没有新结果)
                    writer.update_continuous(beat_detected=beat_detected)

                    if not already_reset_to_neutral and (now - last_asr_result_time) > STALE_RESET_SECONDS:
                        writer.update_continuous(
                            asr_text="",
                            speech_emotion="unknown",
                            keyword="none",
                            semantic_intent="unknown",
                            semantic_intent_confidence=0.0,
                        )
                        already_reset_to_neutral = True

        except KeyboardInterrupt:
            pass

    print("[音频进程] 已退出")


if __name__ == "__main__":
    main()
