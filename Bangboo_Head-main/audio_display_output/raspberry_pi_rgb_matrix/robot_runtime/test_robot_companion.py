#!/usr/bin/env python3

import time
import unittest

from robot_companion import (
    AudioFeatures,
    BehaviorState,
    CameraFeatures,
    EngineConfig,
    Perception,
    StateEngine,
    pcm16_rms_and_peak,
)


class StateEngineTest(unittest.TestCase):
    def test_loud_audio_becomes_startled(self) -> None:
        engine = StateEngine(EngineConfig())
        now = time.monotonic()

        decision = engine.update(
            Perception(
                now,
                CameraFeatures(ok=True, brightness=0.5),
                AudioFeatures(ok=True, rms=0.25, peak=12000, active=True),
            )
        )

        self.assertEqual(decision.state, BehaviorState.STARTLED)
        self.assertTrue(decision.changed)

    def test_face_and_voice_becomes_attentive_after_hold(self) -> None:
        engine = StateEngine(EngineConfig(min_state_hold_sec=0.0))
        now = time.monotonic()

        decision = engine.update(
            Perception(
                now,
                CameraFeatures(ok=True, face_present=True, brightness=0.5),
                AudioFeatures(ok=True, rms=0.08, peak=4000, active=True),
            )
        )

        self.assertEqual(decision.state, BehaviorState.ATTENTIVE)

    def test_quiet_dark_after_timeout_becomes_sleepy(self) -> None:
        engine = StateEngine(EngineConfig(sleep_after_sec=0.5, min_state_hold_sec=0.0))
        now = time.monotonic()
        engine.update(Perception(now, CameraFeatures(ok=True, brightness=0.05), AudioFeatures(ok=True)))

        decision = engine.update(
            Perception(
                now + 1.0,
                CameraFeatures(ok=True, brightness=0.05),
                AudioFeatures(ok=True, rms=0.0),
            )
        )

        self.assertEqual(decision.state, BehaviorState.SLEEPY)

    def test_pcm16_rms_and_peak(self) -> None:
        data = b"\x00\x00\x00\x40\x00\xc0"
        rms, peak = pcm16_rms_and_peak(data)

        self.assertEqual(peak, 16384)
        self.assertGreater(rms, 13000)
        self.assertLess(rms, 14000)


if __name__ == "__main__":
    unittest.main()
