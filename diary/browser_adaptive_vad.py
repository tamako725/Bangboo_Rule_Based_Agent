"""Adaptive VAD controller shared by the browser audio adapter."""
import json
import os
import time
import numpy as np

_lc = None
_calibration = []
_calibration_frames = 78
_calibrated = False
_noise_ratio = 2.0

def install(lc, config_path):
    global _lc, _noise_ratio
    _lc = lc
    approved_noise = 0.0
    try:
        with open(config_path, "r", encoding="utf-8") as stream:
            approved = json.load(stream)
        lc.VAD_THRESHOLD = float(approved.get("vad_threshold", lc.VAD_THRESHOLD))
        lc.NEAR_FIELD_MIN_RMS = float(approved.get("rms_threshold", lc.NEAR_FIELD_MIN_RMS))
        approved_noise = float(approved.get("noise_rms") or 0.0)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    if approved_noise > 0:
        _noise_ratio = lc.NEAR_FIELD_MIN_RMS / approved_noise

    original = lc.SpeechEndpointDetector
    class AdaptiveEndpointDetector(original):
        def __init__(self):
            super().__init__()
            self.idle_frames = 0
            self.speaking_frames = 0
            self.last_raise_frame = 0

        def update(self, frame_audio, start_signal, continue_signal):
            event = super().update(frame_audio, start_signal, continue_signal)
            if event == "speech_start":
                self.idle_frames = 0
                self.speaking_frames = 0
                self.last_raise_frame = 0
            elif event in ("speech_end", "speech_end_forced"):
                self.idle_frames = 0
                self.speaking_frames = 0
            elif self.state == "IDLE":
                self.idle_frames += 1
                if self.idle_frames >= round(6.0 * lc.SAMPLE_RATE / lc.FRAME_SIZE):
                    lc.VAD_THRESHOLD = max(0.15, lc.VAD_THRESHOLD - 0.06)
                    lc.NEAR_FIELD_MIN_RMS = max(0.0008, lc.NEAR_FIELD_MIN_RMS * 0.78)
                    self.idle_frames = 0
                    print("[浏览器VAD] 6秒未检测到语音，降低门槛: "
                          f"VAD={lc.VAD_THRESHOLD:.3f}, RMS={lc.NEAR_FIELD_MIN_RMS:.6f}",
                          flush=True)
            else:
                self.speaking_frames += 1
                seven_seconds = round(7.0 * lc.SAMPLE_RATE / lc.FRAME_SIZE)
                one_second = round(1.0 * lc.SAMPLE_RATE / lc.FRAME_SIZE)
                if (self.speaking_frames >= seven_seconds and
                        self.speaking_frames - self.last_raise_frame >= one_second):
                    lc.VAD_THRESHOLD = min(0.88, lc.VAD_THRESHOLD + 0.06)
                    lc.NEAR_FIELD_MIN_RMS = min(0.04, lc.NEAR_FIELD_MIN_RMS * 1.12)
                    self.last_raise_frame = self.speaking_frames
                    print("[浏览器VAD] 聆听超过7秒，提高门槛: "
                          f"VAD={lc.VAD_THRESHOLD:.3f}, RMS={lc.NEAR_FIELD_MIN_RMS:.6f}",
                          flush=True)
            return event

    lc.SpeechEndpointDetector = AdaptiveEndpointDetector

def accept_calibration_block(samples):
    """Return False during the initial 2.5-second silence calibration."""
    global _calibrated
    if _calibrated or _lc is None:
        return True
    rms = float(np.sqrt(np.mean(np.asarray(samples, dtype=np.float64) ** 2)))
    _calibration.append(rms)
    if len(_calibration) < _calibration_frames:
        return False
    noise = float(np.median(_calibration))
    _lc.NEAR_FIELD_MIN_RMS = min(0.04, max(0.0008, noise * _noise_ratio))
    _calibrated = True
    print("[浏览器VAD] 底噪校准完成: "
          f"noise={noise:.6f}, VAD={_lc.VAD_THRESHOLD:.3f}, "
          f"RMS={_lc.NEAR_FIELD_MIN_RMS:.6f}", flush=True)
    return False
