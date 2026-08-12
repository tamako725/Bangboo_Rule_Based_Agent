import math
import unittest
from unittest.mock import patch

from decision_engine import (
    ACTION_DURATIONS,
    IDLE_ACTION_CODE,
    M4_IDLE_CYCLE_WEIGHTS,
    M4_NON_SLEEP_RELATIVE_WEIGHTS,
    M4_SLEEP_SUPPRESS_SECONDS,
    M4IdleCycler,
    RuleBasedDecisionEngine,
    SLEEP_ACTION_CODE,
    SLEEP_WAKE_EXIT_DURATION_SECONDS,
    WAKE_BRIDGE_ACTION_CODE,
)


class M4SleepPolicyTests(unittest.TestCase):
    def test_weights_and_initial_suppression(self):
        self.assertTrue(math.isclose(sum(M4_IDLE_CYCLE_WEIGHTS.values()), 1.0))
        self.assertEqual(M4_IDLE_CYCLE_WEIGHTS[SLEEP_ACTION_CODE], 0.40)
        self.assertTrue(math.isclose(
            sum(M4_IDLE_CYCLE_WEIGHTS[code] for code in M4_NON_SLEEP_RELATIVE_WEIGHTS),
            0.60,
        ))
        exclusions = []

        def choose(_weights, excluded):
            exclusions.append(set(excluded))
            return IDLE_ACTION_CODE

        cycler = M4IdleCycler()
        cycler.m4_entered_at = 0.0
        with patch("decision_engine._weighted_random_choice_excluding", side_effect=choose):
            cycler._reroll(M4_SLEEP_SUPPRESS_SECONDS - 0.001)
            cycler._reroll(M4_SLEEP_SUPPRESS_SECONDS)
        self.assertEqual(exclusions, [{SLEEP_ACTION_CODE}, set()])

    def test_hesitant_companion_probability_before_and_after_sleep_window(self):
        hesitant_code = "M4U1I1E1"
        non_sleep_total = sum(M4_NON_SLEEP_RELATIVE_WEIGHTS.values())
        before_40_seconds = (
            M4_NON_SLEEP_RELATIVE_WEIGHTS[hesitant_code] / non_sleep_total
        )
        after_40_seconds = M4_IDLE_CYCLE_WEIGHTS[hesitant_code]

        self.assertTrue(math.isclose(before_40_seconds, 1 / 92))
        self.assertTrue(math.isclose(after_40_seconds, 3 / 460))

    def test_sleep_candidate_uses_half_awake_then_latches_sleep(self):
        cycler = M4IdleCycler()
        cycler.m4_entered_at = 0.0
        cycler.cycling_active = True
        cycler.current_override_code = IDLE_ACTION_CODE
        cycler.cycle_started_at = 0.0
        cycler.loops_target = 1
        with patch(
            "decision_engine._weighted_random_choice_excluding",
            return_value=SLEEP_ACTION_CODE,
        ), patch("decision_engine.random.random", return_value=0.75):
            self.assertEqual(
                cycler.update(
                    "M4", SLEEP_ACTION_CODE, 41.0,
                    active_code=IDLE_ACTION_CODE, active_started_at=0.0),
                WAKE_BRIDGE_ACTION_CODE,
            )
            self.assertEqual(
                cycler.update(
                    "M4", SLEEP_ACTION_CODE, 42.0,
                    active_code=WAKE_BRIDGE_ACTION_CODE, active_started_at=42.0),
                WAKE_BRIDGE_ACTION_CODE,
            )
            self.assertEqual(
                cycler.update(
                    "M4", SLEEP_ACTION_CODE,
                    42.0 + ACTION_DURATIONS[WAKE_BRIDGE_ACTION_CODE],
                    active_code=WAKE_BRIDGE_ACTION_CODE, active_started_at=42.0),
                SLEEP_ACTION_CODE,
            )
        self.assertTrue(cycler.sleep_latched)
        self.assertEqual(
            cycler.update(
                "M4", "M4U1I1E1", 1000.0,
                active_code=SLEEP_ACTION_CODE, active_started_at=50.0),
            SLEEP_ACTION_CODE,
        )

    def test_sleep_ignores_vision_and_any_speech_starts_wake_bridge(self):
        engine = RuleBasedDecisionEngine()
        engine.action_selector.current_action_code = SLEEP_ACTION_CODE
        engine.action_selector.action_started_at = 0.0
        cycler = engine.m4_idle_cycler
        cycler.m4_entered_at = 0.0
        cycler.cycling_active = True
        cycler.current_override_code = SLEEP_ACTION_CODE
        cycler.sleep_latched = True
        vision = {
            "person_present": True,
            "primary_user_detected": True,
            "eye_contact": True,
            "gesture": "open_palm",
            "hand_gesture": "open_palm",
            "distance_trend": "approaching",
            "face_emotion": "happy",
        }
        sleeping = engine.update(vision, {}, now=100.0)
        self.assertEqual(sleeping["action_code"], SLEEP_ACTION_CODE)
        self.assertTrue(sleeping["vision_input_suppressed"])
        waking = engine.update(vision, {"speech_detected": True}, now=101.0)
        self.assertEqual(waking["action_code"], WAKE_BRIDGE_ACTION_CODE)
        awake = engine.update(
            vision, {},
            now=101.0 + SLEEP_WAKE_EXIT_DURATION_SECONDS + 0.001,
        )
        self.assertTrue(awake["action_code"].startswith("M2"))


if __name__ == "__main__":
    unittest.main()
