import unittest

from decision_engine import (
    ACTION_DURATIONS,
    ActionSelector,
    COOLDOWN_BRIDGE_ACTION_CODE,
    SemanticTransitionGuard,
    SLEEP_ACTION_CODE,
    SLEEP_WAKE_EXIT_DURATION_SECONDS,
    WAKE_BRIDGE_ACTION_CODE,
)


DT = 0.1
HIGH_ACTION_CODE = "M2U0I1E1"
LOW_WAKE_ACTION_CODE = "M1U0I0E0"


def run_pipeline(source_code, desired_at, seconds):
    selector = ActionSelector()
    selector.current_action_code = source_code
    selector.action_started_at = 0.0

    guard = SemanticTransitionGuard()
    previous = source_code
    changes = []

    for step in range(int(seconds / DT) + 1):
        now = round(step * DT, 6)
        desired_code = desired_at(now)
        guarded_code = guard.update(
            current_code=selector.current_action_code,
            desired_code=desired_code,
            current_started_at=selector.action_started_at,
            now=now,
        )
        result = selector.update(guarded_code, now)
        current = result["action_code"]
        if current != previous:
            changes.append((now, current))
            previous = current

    return changes


class SemanticTransitionGuardTests(unittest.TestCase):
    def test_sleep_to_e1_i1_uses_only_half_awake_exit(self):
        changes = run_pipeline(
            SLEEP_ACTION_CODE,
            lambda _now: HIGH_ACTION_CODE,
            seconds=SLEEP_WAKE_EXIT_DURATION_SECONDS + 4.0,
        )

        self.assertEqual(
            [code for _time, code in changes],
            [WAKE_BRIDGE_ACTION_CODE, HIGH_ACTION_CODE],
        )
        wake_time = changes[0][0]
        high_time = changes[1][0]
        self.assertEqual(wake_time, 0.0)
        self.assertGreaterEqual(
            high_time - wake_time,
            SLEEP_WAKE_EXIT_DURATION_SECONDS,
        )

    def test_short_low_wake_target_is_latched_behind_half_awake_exit(self):
        changes = run_pipeline(
            SLEEP_ACTION_CODE,
            lambda now: LOW_WAKE_ACTION_CODE if now == 0.0 else HIGH_ACTION_CODE,
            seconds=SLEEP_WAKE_EXIT_DURATION_SECONDS + 4.0,
        )

        self.assertEqual(
            [code for _time, code in changes[:2]],
            [WAKE_BRIDGE_ACTION_CODE, LOW_WAKE_ACTION_CODE],
        )
        wake_time = changes[0][0]
        low_time = changes[1][0]
        self.assertGreaterEqual(
            low_time - wake_time,
            SLEEP_WAKE_EXIT_DURATION_SECONDS,
        )

    def test_high_excitation_to_sleep_uses_quiet_companion(self):
        changes = run_pipeline(
            HIGH_ACTION_CODE,
            lambda _now: SLEEP_ACTION_CODE,
            seconds=7.0,
        )

        self.assertEqual(
            [code for _time, code in changes],
            [COOLDOWN_BRIDGE_ACTION_CODE, SLEEP_ACTION_CODE],
        )
        companion_time = changes[0][0]
        sleep_time = changes[1][0]
        self.assertGreaterEqual(
            sleep_time - companion_time,
            ACTION_DURATIONS[COOLDOWN_BRIDGE_ACTION_CODE],
        )

    def test_quiet_companion_can_enter_sleep_without_another_bridge(self):
        changes = run_pipeline(
            COOLDOWN_BRIDGE_ACTION_CODE,
            lambda _now: SLEEP_ACTION_CODE,
            seconds=4.0,
        )

        self.assertEqual(
            [code for _time, code in changes],
            [SLEEP_ACTION_CODE],
        )

    def test_urgent_actions_bypass_sleep_bridge(self):
        for urgent_code in ("SAFETY_OVERRIDE", "COMMAND_STOP"):
            with self.subTest(urgent_code=urgent_code):
                changes = run_pipeline(
                    SLEEP_ACTION_CODE,
                    lambda _now, code=urgent_code: code,
                    seconds=0.1,
                )
                self.assertEqual(changes[0], (0.0, urgent_code))


if __name__ == "__main__":
    unittest.main()
