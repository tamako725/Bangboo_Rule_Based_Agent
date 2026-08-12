import unittest

from sim.action_motion_library import (
    ActionMotionLibrary,
    HALF_AWAKE_CODE,
    SLEEP_CODE,
)


class SleepWakeMotionTests(unittest.TestCase):
    @staticmethod
    def _sleeping_library():
        library = ActionMotionLibrary(blend_seconds=0.0)
        library.get_targets(SLEEP_CODE, 0.0)
        library.get_targets(SLEEP_CODE, 10.0)
        return library

    def test_sleep_wake_starts_directly_at_half_awake_exit(self):
        library = self._sleeping_library()
        library.get_targets(HALF_AWAKE_CODE, 10.0)

        self.assertEqual(library.active_code, HALF_AWAKE_CODE)
        self.assertEqual(library.phase, "exit")
        context = library.playback_context(10.0)
        self.assertEqual(context["frame"], 0.0)

    def test_half_awake_exit_holds_its_last_frame_until_target_is_released(self):
        library = self._sleeping_library()
        library.get_targets(HALF_AWAKE_CODE, 10.0)
        exit_motion = library._motions[HALF_AWAKE_CODE].exit
        held_at = 10.0 + exit_motion.duration + 0.1

        held = library.get_targets(HALF_AWAKE_CODE, held_at)
        self.assertEqual(library.active_code, HALF_AWAKE_CODE)
        self.assertEqual(library.phase, "exit")
        self.assertTrue((held == exit_motion.frames[-1]).all())

        library.get_targets("M2U0I0E0", held_at + 0.1)
        self.assertEqual(library.active_code, "M2U0I0E0")

    def test_urgent_action_can_interrupt_the_wake_exit(self):
        library = self._sleeping_library()
        library.get_targets(HALF_AWAKE_CODE, 10.0)
        library.get_targets("SAFETY_OVERRIDE", 10.1)

        self.assertEqual(library.active_code, "SAFETY_OVERRIDE")
        self.assertEqual(library.phase, "static")


if __name__ == "__main__":
    unittest.main()
