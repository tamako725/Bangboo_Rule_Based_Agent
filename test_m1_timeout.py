import unittest
from unittest.mock import patch

from decision_engine import (
    IDLE_ACTION_CODE,
    M1_MAX_DURATION_SECONDS,
    M1DurationLimiter,
    RuleBasedDecisionEngine,
)


class M1TimeoutTests(unittest.TestCase):
    @staticmethod
    def _primary_user():
        return {"person_present": True, "primary_user_detected": True}

    def test_continuous_m1_is_forced_immediately_into_m4_at_20_seconds(self):
        engine = RuleBasedDecisionEngine()
        with patch(
            "decision_engine._weighted_random_choice_excluding",
            return_value=IDLE_ACTION_CODE,
        ):
            started = engine.update(self._primary_user(), {}, now=0.0)
            before = engine.update(
                self._primary_user(), {}, now=M1_MAX_DURATION_SECONDS - 0.001)
            timed_out = engine.update(
                self._primary_user(), {}, now=M1_MAX_DURATION_SECONDS)
            still_locked = engine.update(
                self._primary_user(), {}, now=M1_MAX_DURATION_SECONDS + 1.0)

        self.assertEqual(started["M"], "M1")
        self.assertEqual(before["M"], "M1")
        self.assertEqual(timed_out["M"], "M4")
        self.assertEqual(timed_out["action_code"], IDLE_ACTION_CODE)
        self.assertEqual(timed_out["duration_so_far"], 0.0)
        self.assertEqual(engine.m4_idle_cycler.m4_entered_at, M1_MAX_DURATION_SECONDS)
        self.assertEqual(still_locked["M"], "M4")
        self.assertIn("超时锁定", still_locked["m_reason"])

    def test_m2_and_m3_refresh_the_window_from_their_latest_frame(self):
        limiter = M1DurationLimiter()
        self.assertEqual(limiter.update("M1", "start", 0.0)[0], "M1")
        self.assertEqual(limiter.update("M2", "speech", 10.0)[0], "M2")
        self.assertEqual(limiter.update("M3", "touch", 11.0)[0], "M3")
        self.assertEqual(limiter.update("M1", "resume", 30.999)[0], "M1")

        m, reason, force = limiter.update("M1", "resume", 31.0)
        self.assertEqual(m, "M4")
        self.assertIn("20秒", reason)
        self.assertTrue(force)

    def test_natural_m4_rearms_m1_after_the_person_leaves(self):
        limiter = M1DurationLimiter()
        limiter.update("M1", "present", 0.0)
        self.assertEqual(limiter.update("M1", "present", 20.0)[0], "M4")
        self.assertEqual(limiter.update("M1", "present", 21.0)[0], "M4")

        self.assertEqual(limiter.update("M4", "person left", 22.0)[0], "M4")
        self.assertEqual(limiter.update("M1", "person returned", 23.0)[0], "M1")
        self.assertEqual(limiter.update("M1", "person returned", 42.999)[0], "M1")
        self.assertEqual(limiter.update("M1", "person returned", 43.0)[0], "M4")

    def test_only_a_new_eye_contact_rising_edge_rearms_timed_out_m1(self):
        engine = RuleBasedDecisionEngine()
        looking = {**self._primary_user(), "eye_contact": True}
        looking_away = {**self._primary_user(), "eye_contact": False}

        self.assertEqual(engine.update(looking, {}, now=0.0)["M"], "M1")
        self.assertEqual(
            engine.update(looking, {}, now=M1_MAX_DURATION_SECONDS)["M"],
            "M4",
        )

        sustained = engine.update(looking, {}, now=21.0)
        self.assertEqual(sustained["M"], "M4")
        self.assertIn("超时锁定", sustained["m_reason"])

        self.assertEqual(engine.update(looking_away, {}, now=22.0)["M"], "M4")
        rearmed = engine.update(looking, {}, now=23.0)
        self.assertEqual(rearmed["M"], "M1")
        self.assertTrue(rearmed["action_code"].startswith("M1"))
        self.assertEqual(
            rearmed["m_reason"],
            "新的目光对视，解除M1超时锁定",
        )
        self.assertEqual(engine.m1_duration_limiter.window_started_at, 23.0)

    def test_sleep_internal_m4_does_not_rearm_a_timed_out_m1(self):
        limiter = M1DurationLimiter()
        limiter.update("M1", "present", 0.0)
        limiter.update("M1", "present", 20.0)

        self.assertEqual(
            limiter.update(
                "M4", "sleep latch", 30.0, rearm_on_m4=False)[0],
            "M4",
        )
        self.assertEqual(limiter.update("M1", "still present", 31.0)[0], "M4")

    def test_urgent_channels_do_not_refresh_or_clear_the_m1_window(self):
        limiter = M1DurationLimiter()
        limiter.update("M1", "present", 0.0)
        self.assertEqual(
            limiter.update("SAFETY_OVERRIDE", "safety", 10.0)[0],
            "SAFETY_OVERRIDE",
        )
        m, _reason, force = limiter.update("M1", "present", 20.0)
        self.assertEqual(m, "M4")
        self.assertTrue(force)


if __name__ == "__main__":
    unittest.main()
