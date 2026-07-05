#!/usr/bin/env python3
"""Camera/microphone -> state -> expression/audio/head runtime.

This script is intentionally hardware-tolerant: OpenCV, pyserial, gpiozero,
and ALSA are used when present, while dry-run logging still exercises the
decision and command pipeline on a development machine.
"""

from __future__ import annotations

import argparse
import math
import shutil
import signal
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class BehaviorState(str, Enum):
    IDLE = "idle"
    ATTENTIVE = "attentive"
    CURIOUS = "curious"
    STARTLED = "startled"
    SLEEPY = "sleepy"


@dataclass(frozen=True)
class CameraFeatures:
    ok: bool = False
    face_present: bool = False
    brightness: Optional[float] = None
    motion: float = 0.0


@dataclass(frozen=True)
class AudioFeatures:
    ok: bool = False
    rms: float = 0.0
    peak: int = 0
    active: bool = False


@dataclass(frozen=True)
class Perception:
    now: float
    camera: CameraFeatures
    audio: AudioFeatures


@dataclass(frozen=True)
class StateDecision:
    state: BehaviorState
    changed: bool
    reason: str
    confidence: float


@dataclass(frozen=True)
class EngineConfig:
    audio_threshold: float = 0.035
    loud_threshold: float = 0.18
    motion_threshold: float = 0.08
    dark_threshold: float = 0.22
    sleep_after_sec: float = 20.0
    min_state_hold_sec: float = 1.2


@dataclass(frozen=True)
class BehaviorPlan:
    expression: str
    audio_sample: Optional[str]
    head_pan: int
    head_tilt: int


BEHAVIOR_PLANS = {
    BehaviorState.IDLE: BehaviorPlan("normal", None, 0, 0),
    BehaviorState.ATTENTIVE: BehaviorPlan("normal", "friendly", 0, 0),
    BehaviorState.CURIOUS: BehaviorPlan("normal", "intensely_curious", 18, -6),
    BehaviorState.STARTLED: BehaviorPlan("sad", "startled", -25, 10),
    BehaviorState.SLEEPY: BehaviorPlan("sleep", "sleepy", 0, 28),
}


class CameraSensor:
    def __init__(
        self,
        enabled: bool,
        index: int,
        width: int,
        height: int,
        rotate_180: bool,
    ) -> None:
        self.enabled = enabled
        self.index = index
        self.width = width
        self.height = height
        self.rotate_180 = rotate_180
        self.cv2 = None
        self.cap = None
        self.face_cascade = None
        self.previous_gray = None
        self.warned = False

    def start(self) -> None:
        if not self.enabled:
            return

        try:
            import cv2  # type: ignore
        except Exception as exc:  # pragma: no cover - depends on host packages
            print(f"[camera] OpenCV unavailable, camera disabled: {exc}", file=sys.stderr)
            self.enabled = False
            return

        self.cv2 = cv2
        self.cap = cv2.VideoCapture(self.index)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)

        cascade_path = getattr(cv2.data, "haarcascades", "") + "haarcascade_frontalface_default.xml"
        cascade = cv2.CascadeClassifier(cascade_path)
        if not cascade.empty():
            self.face_cascade = cascade

        if not self.cap.isOpened():
            print(f"[camera] cannot open /dev/video{self.index}; camera disabled", file=sys.stderr)
            self.enabled = False
            self.cap.release()
            self.cap = None
            return

        detector = "face+motion" if self.face_cascade is not None else "motion-only"
        print(f"[camera] opened /dev/video{self.index} ({detector})")

    def read(self) -> CameraFeatures:
        if not self.enabled or self.cv2 is None or self.cap is None:
            return CameraFeatures()

        ok, frame = self.cap.read()
        if not ok:
            if not self.warned:
                print("[camera] frame read failed; continuing without camera", file=sys.stderr)
                self.warned = True
            return CameraFeatures()

        cv2 = self.cv2
        if self.rotate_180:
            frame = cv2.rotate(frame, cv2.ROTATE_180)

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        scale = 160.0 / max(1, gray.shape[1])
        small = cv2.resize(gray, (160, max(1, int(gray.shape[0] * scale))))

        brightness = float(small.mean()) / 255.0
        motion = 0.0
        if self.previous_gray is not None and self.previous_gray.shape == small.shape:
            diff = cv2.absdiff(small, self.previous_gray)
            motion = float(diff.mean()) / 255.0
        self.previous_gray = small

        face_present = False
        if self.face_cascade is not None:
            faces = self.face_cascade.detectMultiScale(
                small,
                scaleFactor=1.2,
                minNeighbors=4,
                minSize=(24, 24),
            )
            face_present = len(faces) > 0

        return CameraFeatures(
            ok=True,
            face_present=face_present,
            brightness=brightness,
            motion=motion,
        )

    def close(self) -> None:
        if self.cap is not None:
            self.cap.release()
            self.cap = None


class MicrophoneSensor:
    def __init__(
        self,
        enabled: bool,
        device: str,
        rate: int,
        channels: int,
        chunk_ms: int,
        active_threshold: float,
    ) -> None:
        self.enabled = enabled
        self.device = device
        self.rate = rate
        self.channels = channels
        self.chunk_ms = chunk_ms
        self.active_threshold = active_threshold
        self.proc: Optional[subprocess.Popen[bytes]] = None
        frames_per_chunk = max(1, int(rate * chunk_ms / 1000))
        self.chunk_bytes = frames_per_chunk * channels * 2

    def start(self) -> None:
        if not self.enabled:
            return

        if shutil.which("arecord") is None:
            print("[mic] arecord not found; microphone disabled", file=sys.stderr)
            self.enabled = False
            return

        cmd = [
            "arecord",
            "-D",
            self.device,
            "-f",
            "S16_LE",
            "-c",
            str(self.channels),
            "-r",
            str(self.rate),
            "-t",
            "raw",
            "-q",
        ]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as exc:  # pragma: no cover - depends on host devices
            print(f"[mic] cannot start arecord on {self.device}: {exc}", file=sys.stderr)
            self.enabled = False
            return

        print(f"[mic] capturing {self.device} S16_LE {self.channels}ch {self.rate}Hz")

    def read(self) -> AudioFeatures:
        if not self.enabled or self.proc is None or self.proc.stdout is None:
            return AudioFeatures()

        data = self.proc.stdout.read(self.chunk_bytes)
        if not data:
            return AudioFeatures()

        rms, peak = pcm16_rms_and_peak(data)
        normalized_rms = min(1.0, rms / 32768.0)
        return AudioFeatures(
            ok=True,
            rms=normalized_rms,
            peak=peak,
            active=normalized_rms >= self.active_threshold,
        )

    def close(self) -> None:
        if self.proc is None:
            return

        self.proc.terminate()
        try:
            self.proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=1.0)
        self.proc = None


def pcm16_rms_and_peak(data: bytes) -> tuple[float, int]:
    sample_count = len(data) // 2
    if sample_count == 0:
        return 0.0, 0

    sum_squares = 0
    peak = 0
    for (sample,) in struct.iter_unpack("<h", data[: sample_count * 2]):
        abs_sample = abs(sample)
        peak = max(peak, abs_sample)
        sum_squares += sample * sample

    return math.sqrt(sum_squares / sample_count), peak


class StateEngine:
    def __init__(self, config: EngineConfig) -> None:
        self.config = config
        self.state = BehaviorState.IDLE
        self.state_since = 0.0
        self.last_activity_at = 0.0
        self.last_face_at = 0.0
        self.last_sound_at = 0.0
        self.last_motion_at = 0.0

    def update(self, perception: Perception) -> StateDecision:
        now = perception.now
        if self.state_since == 0.0:
            self.state_since = now
            self.last_activity_at = now

        camera = perception.camera
        audio = perception.audio
        moving = camera.ok and camera.motion >= self.config.motion_threshold
        sound = audio.ok and audio.rms >= self.config.audio_threshold
        loud = audio.ok and audio.rms >= self.config.loud_threshold

        if camera.face_present:
            self.last_face_at = now
            self.last_activity_at = now
        if moving:
            self.last_motion_at = now
            self.last_activity_at = now
        if sound:
            self.last_sound_at = now
            self.last_activity_at = now

        desired, reason, confidence = self._choose_state(now, camera, audio, moving, sound, loud)
        can_switch = (now - self.state_since) >= self.config.min_state_hold_sec
        if desired != self.state and (can_switch or desired == BehaviorState.STARTLED):
            self.state = desired
            self.state_since = now
            return StateDecision(desired, True, reason, confidence)

        return StateDecision(self.state, False, reason, confidence)

    def _choose_state(
        self,
        now: float,
        camera: CameraFeatures,
        audio: AudioFeatures,
        moving: bool,
        sound: bool,
        loud: bool,
    ) -> tuple[BehaviorState, str, float]:
        brightness = camera.brightness if camera.brightness is not None else 0.5
        inactive_sec = now - self.last_activity_at

        if loud:
            return BehaviorState.STARTLED, f"loud audio rms={audio.rms:.3f}", 0.95

        if moving and self.state == BehaviorState.SLEEPY:
            return BehaviorState.STARTLED, f"motion woke sleepy state motion={camera.motion:.3f}", 0.8

        if camera.face_present and sound:
            return BehaviorState.ATTENTIVE, "face and voice detected", 0.9

        if camera.face_present:
            return BehaviorState.CURIOUS, "face detected", 0.75

        if sound:
            return BehaviorState.ATTENTIVE, f"voice activity rms={audio.rms:.3f}", 0.7

        if moving:
            return BehaviorState.CURIOUS, f"scene motion={camera.motion:.3f}", 0.65

        if inactive_sec >= self.config.sleep_after_sec and brightness <= self.config.dark_threshold:
            return BehaviorState.SLEEPY, f"quiet and dark for {inactive_sec:.1f}s", 0.7

        return BehaviorState.IDLE, "no strong stimulus", 0.5


class SerialLine:
    def __init__(self, label: str, port: Optional[str], baud: int, dry_run: bool) -> None:
        self.label = label
        self.port = port
        self.baud = baud
        self.dry_run = dry_run or port is None
        self.serial = None

    def start(self) -> None:
        if self.dry_run:
            print(f"[{self.label}] dry-run serial")
            return

        try:
            import serial  # type: ignore
        except Exception as exc:  # pragma: no cover - depends on host packages
            print(f"[{self.label}] pyserial unavailable, using dry-run: {exc}", file=sys.stderr)
            self.dry_run = True
            return

        try:
            self.serial = serial.Serial(self.port, self.baud, timeout=0.1)
            time.sleep(2.0)
        except Exception as exc:  # pragma: no cover - depends on host devices
            print(f"[{self.label}] cannot open {self.port}, using dry-run: {exc}", file=sys.stderr)
            self.dry_run = True
            return

        print(f"[{self.label}] opened {self.port} @ {self.baud}")

    def send(self, line: str) -> None:
        if self.dry_run or self.serial is None:
            print(f"[{self.label}] > {line}")
            return

        self.serial.write((line.rstrip() + "\n").encode("utf-8"))
        self.serial.flush()

    def close(self) -> None:
        if self.serial is not None:
            self.serial.close()
            self.serial = None


class HeadController:
    def __init__(
        self,
        servo_pin: Optional[int],
        serial_line: SerialLine,
        dry_run: bool,
    ) -> None:
        self.servo_pin = servo_pin
        self.serial_line = serial_line
        self.dry_run = dry_run or servo_pin is None
        self.servo = None

    def start(self) -> None:
        self.serial_line.start()
        if self.servo_pin is None:
            return

        try:
            from gpiozero import AngularServo  # type: ignore
        except Exception as exc:  # pragma: no cover - depends on host packages
            print(f"[head] gpiozero unavailable, using serial/dry-run: {exc}", file=sys.stderr)
            self.dry_run = True
            return

        try:
            self.servo = AngularServo(
                self.servo_pin,
                min_angle=-45,
                max_angle=45,
                min_pulse_width=0.0005,
                max_pulse_width=0.0025,
            )
            self.dry_run = False
            print(f"[head] opened AngularServo on GPIO{self.servo_pin}")
        except Exception as exc:  # pragma: no cover - depends on host devices
            print(f"[head] cannot open GPIO{self.servo_pin}, using serial/dry-run: {exc}", file=sys.stderr)
            self.dry_run = True

    def move(self, pan: int, tilt: int) -> None:
        pan = max(-45, min(45, pan))
        tilt = max(-45, min(45, tilt))
        if self.servo is not None:
            self.servo.angle = pan
        self.serial_line.send(f"head {pan} {tilt}")

    def close(self) -> None:
        if self.servo is not None:
            self.servo.detach()
            self.servo = None
        self.serial_line.close()


class OutputCoordinator:
    def __init__(
        self,
        expression: SerialLine,
        audio: SerialLine,
        head: HeadController,
        voice_cooldown_sec: float,
    ) -> None:
        self.expression = expression
        self.audio = audio
        self.head = head
        self.voice_cooldown_sec = voice_cooldown_sec
        self.last_voice_at = 0.0
        self.current_state: Optional[BehaviorState] = None

    def start(self) -> None:
        self.expression.start()
        self.audio.start()
        self.head.start()

    def apply(self, decision: StateDecision) -> None:
        if not decision.changed and self.current_state == decision.state:
            return

        plan = BEHAVIOR_PLANS[decision.state]
        self.current_state = decision.state
        now = time.monotonic()

        self.expression.send(f"state {plan.expression}")
        self.head.move(plan.head_pan, plan.head_tilt)

        if plan.audio_sample and now - self.last_voice_at >= self.voice_cooldown_sec:
            self.audio.send(f"play {plan.audio_sample}")
            self.last_voice_at = now
        elif plan.audio_sample is None:
            self.audio.send("stop")

    def close(self) -> None:
        self.expression.close()
        self.audio.close()
        self.head.close()


class DemoSequenceSensor:
    def __init__(self, state: BehaviorState) -> None:
        self.state = state

    def perception(self) -> Perception:
        now = time.monotonic()
        if self.state == BehaviorState.ATTENTIVE:
            return Perception(now, CameraFeatures(True, True, 0.5, 0.0), AudioFeatures(True, 0.06, 2200, True))
        if self.state == BehaviorState.CURIOUS:
            return Perception(now, CameraFeatures(True, True, 0.5, 0.01), AudioFeatures(True, 0.0, 0, False))
        if self.state == BehaviorState.STARTLED:
            return Perception(now, CameraFeatures(True, False, 0.5, 0.0), AudioFeatures(True, 0.25, 12000, True))
        if self.state == BehaviorState.SLEEPY:
            return Perception(now, CameraFeatures(True, False, 0.05, 0.0), AudioFeatures(True, 0.0, 0, False))
        return Perception(now, CameraFeatures(True, False, 0.5, 0.0), AudioFeatures(True, 0.0, 0, False))


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Robot companion runtime: camera/mic input -> state -> voice/expression/head output."
    )
    parser.add_argument("--camera", type=int, default=0, help="OpenCV camera index, usually /dev/video0.")
    parser.add_argument("--no-camera", action="store_true", help="Disable camera input.")
    parser.add_argument("--camera-width", type=int, default=640)
    parser.add_argument("--camera-height", type=int, default=480)
    parser.add_argument("--no-rotate-camera", action="store_true", help="Do not rotate the WHEELTEC image by 180 degrees.")

    parser.add_argument("--audio-device", default="plughw:CARD=HKMIC,DEV=0", help="ALSA device for arecord.")
    parser.add_argument("--no-mic", action="store_true", help="Disable microphone input.")
    parser.add_argument("--audio-rate", type=int, default=48000)
    parser.add_argument("--audio-channels", type=int, default=2)
    parser.add_argument("--audio-chunk-ms", type=int, default=160)
    parser.add_argument("--audio-threshold", type=float, default=0.035)
    parser.add_argument("--loud-threshold", type=float, default=0.18)

    parser.add_argument("--expression-port", help="Serial port for ESP32/EyeAnimations.")
    parser.add_argument("--audio-port", help="Serial port for ESP32/MoonlightLocalMp3.")
    parser.add_argument("--head-port", help="Optional serial port for a pan/tilt head controller.")
    parser.add_argument("--head-servo-pin", type=int, help="Optional Raspberry Pi GPIO pin for a pan servo.")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--dry-run", action="store_true", help="Log output commands instead of requiring serial devices.")

    parser.add_argument("--motion-threshold", type=float, default=0.08)
    parser.add_argument("--dark-threshold", type=float, default=0.22)
    parser.add_argument("--sleep-after-sec", type=float, default=20.0)
    parser.add_argument("--min-state-hold-sec", type=float, default=1.2)
    parser.add_argument("--voice-cooldown-sec", type=float, default=8.0)
    parser.add_argument("--loop-hz", type=float, default=5.0)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--once", action="store_true", help="Run a single perception/update cycle.")
    parser.add_argument(
        "--demo-state",
        choices=[state.value for state in BehaviorState],
        help="Bypass hardware and emit commands for one synthetic state.",
    )
    return parser.parse_args(argv)


def build_runtime(args: argparse.Namespace) -> tuple[StateEngine, OutputCoordinator, Optional[CameraSensor], Optional[MicrophoneSensor]]:
    engine = StateEngine(
        EngineConfig(
            audio_threshold=args.audio_threshold,
            loud_threshold=args.loud_threshold,
            motion_threshold=args.motion_threshold,
            dark_threshold=args.dark_threshold,
            sleep_after_sec=args.sleep_after_sec,
            min_state_hold_sec=args.min_state_hold_sec,
        )
    )

    expression_line = SerialLine("expression", args.expression_port, args.baud, args.dry_run)
    audio_line = SerialLine("audio", args.audio_port, args.baud, args.dry_run)
    head_line = SerialLine("head", args.head_port, args.baud, args.dry_run or args.head_port is None)
    head = HeadController(args.head_servo_pin, head_line, args.dry_run)
    outputs = OutputCoordinator(expression_line, audio_line, head, args.voice_cooldown_sec)

    camera = CameraSensor(
        enabled=not args.no_camera,
        index=args.camera,
        width=args.camera_width,
        height=args.camera_height,
        rotate_180=not args.no_rotate_camera,
    )
    mic = MicrophoneSensor(
        enabled=not args.no_mic,
        device=args.audio_device,
        rate=args.audio_rate,
        channels=args.audio_channels,
        chunk_ms=args.audio_chunk_ms,
        active_threshold=args.audio_threshold,
    )
    return engine, outputs, camera, mic


def log_decision(decision: StateDecision, perception: Perception) -> None:
    cam = perception.camera
    aud = perception.audio
    brightness = "na" if cam.brightness is None else f"{cam.brightness:.2f}"
    print(
        "[state] "
        f"{decision.state.value:<9} changed={str(decision.changed):<5} "
        f"reason={decision.reason}; "
        f"face={cam.face_present} motion={cam.motion:.3f} brightness={brightness} "
        f"audio_rms={aud.rms:.3f} peak={aud.peak}"
    )


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    engine, outputs, camera, mic = build_runtime(args)

    if args.demo_state:
        outputs.start()
        demo = DemoSequenceSensor(BehaviorState(args.demo_state))
        decision = engine.update(demo.perception())
        if not decision.changed:
            decision = StateDecision(BehaviorState(args.demo_state), True, "demo override", 1.0)
        outputs.apply(decision)
        outputs.close()
        return 0

    stop = False

    def request_stop(signum: int, _frame: object) -> None:
        nonlocal stop
        print(f"[runtime] stopping on signal {signum}")
        stop = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    outputs.start()
    assert camera is not None
    assert mic is not None
    camera.start()
    mic.start()

    min_loop_sec = 1.0 / max(0.1, args.loop_hz)
    last_log_at = 0.0

    try:
        while not stop:
            started = time.monotonic()
            perception = Perception(started, camera.read(), mic.read())
            decision = engine.update(perception)
            outputs.apply(decision)

            if decision.changed or args.verbose and started - last_log_at >= 2.0:
                log_decision(decision, perception)
                last_log_at = started

            if args.once:
                break

            elapsed = time.monotonic() - started
            time.sleep(max(0.0, min_loop_sec - elapsed))
    finally:
        camera.close()
        mic.close()
        outputs.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
