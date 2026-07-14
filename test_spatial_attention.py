import unittest

import numpy as np

from sim.action_motion_library import ActionMotionLibrary
from sim.spatial_attention import (
    SpatialAttentionController,
    attention_weight_for_context,
    look_angles_from_vector,
)


def context(code, frame, phase="single", frame_count=251):
    return {
        "code": code,
        "phase": phase,
        "frame": float(frame),
        "frame_count": frame_count,
        "fps": 24.0,
    }


class SpatialAttentionTests(unittest.TestCase):
    def test_confirmed_frame_windows(self):
        self.assertEqual(attention_weight_for_context(context("M1U0I1E1", 10)), 0.0)
        self.assertEqual(attention_weight_for_context(context("M1U0I1E1", 27)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M1U0I1E1", 103)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M1U0I1E1", 120)), 0.0)
        self.assertEqual(attention_weight_for_context(context("M1U0I1E1", 147)), 1.0)

        self.assertEqual(attention_weight_for_context(context("M2U0I0E1", 80)), 0.0)
        self.assertEqual(attention_weight_for_context(context("M2U0I0E1", 100)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M2U0I0E1", 130)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M2U0I0E1", 171)), 0.0)

        self.assertEqual(attention_weight_for_context(context("M2U1I1E1", 9)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M2U1I1E1", 116)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M2U1I1E1", 137)), 0.0)

        self.assertEqual(attention_weight_for_context(context("M4U1I1E0", 115)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M4U1I1E0", 152)), 0.0)
        self.assertEqual(attention_weight_for_context(context("M4U1I1E0", 325)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M4U1I1E0", 459)), 0.0)

        self.assertEqual(attention_weight_for_context(context("M2U0I1E0", 40)), 0.0)
        self.assertEqual(attention_weight_for_context(context("M2U0I1E0", 64)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M2U0I1E0", 145)), 1.0)
        self.assertEqual(attention_weight_for_context(context("M2U0I1E0", 194)), 0.0)

    def test_m3_enjoy_interaction_has_no_spatial_overlay(self):
        controller = SpatialAttentionController()
        controller.update_target_vector((1.0, -0.5, 0.2), 0.0)
        original = np.array([0.1, -0.1, 0.2, 0.3, 0.4, -0.3, -0.4])
        result = controller.modify_pose(
            original,
            context("M3U0I1E1", 80),
            0.0,
        )
        np.testing.assert_allclose(result, original)

    def test_gentle_search_scans_away_then_locks_to_face(self):
        controller = SpatialAttentionController()
        face_yaw_deg = 20.0
        controller.update_target_vector(
            (1.0, -np.tan(np.deg2rad(face_yaw_deg)), 0.0), 0.0
        )
        original = np.zeros(7)
        original[2] = np.deg2rad(8.0)
        original[3:] = (0.1, 0.2, -0.1, -0.2)

        away = controller.modify_pose(original, context("M1U0I1E0", 24), 0.0)
        turn_start = controller.modify_pose(original, context("M1U0I1E0", 33), 0.0)
        locked = controller.modify_pose(original, context("M1U0I1E0", 52), 0.0)
        released = controller.modify_pose(original, context("M1U0I1E0", 141), 0.0)

        self.assertAlmostEqual(np.rad2deg(away[2]), -face_yaw_deg, places=6)
        self.assertAlmostEqual(np.rad2deg(turn_start[2]), -face_yaw_deg, places=6)
        self.assertAlmostEqual(np.rad2deg(locked[2]), face_yaw_deg, places=6)
        self.assertAlmostEqual(np.rad2deg(released[2]), 8.0, places=6)
        np.testing.assert_allclose(locked[3:], original[3:])

    def test_fixed_authored_yaw_is_rebased_to_face_target(self):
        controller = SpatialAttentionController()
        desired_yaw_deg = 20.0
        target_vector = (1.0, -np.tan(np.deg2rad(desired_yaw_deg)), 0.0)
        controller.update_target_vector(target_vector, 0.0)
        original = np.zeros(7)
        original[2] = np.deg2rad(-10.0)
        original[3:] = (0.1, 0.2, -0.1, -0.2)
        result = controller.modify_pose(
            original,
            context("M2U0I1E0", 100),
            0.0,
        )
        self.assertAlmostEqual(np.rad2deg(result[2]), desired_yaw_deg, places=6)
        np.testing.assert_allclose(result[3:], original[3:])

    def test_response_releases_gaze_after_side_tilt(self):
        controller = SpatialAttentionController()
        desired_yaw_deg = 20.0
        controller.update_target_vector(
            (1.0, -np.tan(np.deg2rad(desired_yaw_deg)), 0.0), 0.0
        )
        original = np.zeros(7)
        original[2] = np.deg2rad(-5.0)
        result = controller.modify_pose(
            original, context("M2U0I1E0", 194), 0.0
        )
        self.assertAlmostEqual(np.rad2deg(result[2]), -5.0, places=6)

    def test_response_uses_the_single_clip_side_tilt_window(self):
        library = ActionMotionLibrary()
        code = "M2U0I1E0"
        motion = library._motions[code]
        self.assertTrue(motion.is_single)
        self.assertEqual(motion.entry.n, 251)
        self.assertAlmostEqual(motion.entry.duration, 251.0 / 24.0, places=3)

    def test_guarded_peek_keeps_turn_away_and_scales_later_peek(self):
        controller = SpatialAttentionController()
        controller.update_target_vector((1.0, 0.0, 0.0), 0.0)

        turned_away = np.zeros(7)
        turned_away[2] = np.deg2rad(5.2)
        away_result = controller.modify_pose(
            turned_away, context("M2U1I1E0", 40, phase="entry", frame_count=114), 0.0
        )
        np.testing.assert_allclose(away_result, turned_away)

        small_peek = np.zeros(7)
        small_peek[2] = np.deg2rad(-4.8)
        peek_result = controller.modify_pose(
            small_peek, context("M2U1I1E0", 68, phase="entry", frame_count=114), 0.0
        )
        progress = (5.25 - (-4.8)) / (5.25 - (-10.0))
        expected_yaw = -4.8 + progress * 10.0
        self.assertAlmostEqual(np.rad2deg(peek_result[2]), expected_yaw, places=6)

    def test_sleep_peek_turn_away_is_not_dragged_toward_target(self):
        controller = SpatialAttentionController()
        controller.update_target_vector((1.0, 0.0, 0.0), 0.0)
        original = np.zeros(7)
        original[2] = np.deg2rad(7.1)
        result = controller.modify_pose(
            original, context("M4U1I1E0", 130, frame_count=501), 0.0
        )
        np.testing.assert_allclose(result, original)

    def test_motion_library_supplies_confirmed_local_frame(self):
        plain_library = ActionMotionLibrary()
        tracked_library = ActionMotionLibrary()
        controller = SpatialAttentionController()
        desired_yaw_deg = 20.0
        controller.update_target_vector(
            (1.0, -np.tan(np.deg2rad(desired_yaw_deg)), 0.0), 0.0
        )
        for step in range(501):
            now = step / 120.0
            plain = plain_library.get_targets("M2U0I1E0", now)
            tracked = tracked_library.get_targets(
                "M2U0I1E0", now, pose_modifier=controller.modify_pose
            )
        playback = tracked_library.playback_context(now)
        self.assertAlmostEqual(playback["frame"], 100.0, delta=0.01)
        self.assertAlmostEqual(np.rad2deg(tracked[2]), desired_yaw_deg, delta=0.5)
        self.assertAlmostEqual(tracked[0], plain[0], places=10)
        np.testing.assert_allclose(tracked[3:], plain[3:])

    def test_look_angle_joint_signs(self):
        pitch, yaw = look_angles_from_vector((1.0, 1.0, 1.0))
        self.assertGreater(pitch, 0.0)
        self.assertLess(yaw, 0.0)

    def test_quiet_companion_drifts_away_and_returns(self):
        controller = SpatialAttentionController(random_seed=3)
        controller.update_target_vector((1.0, 0.0, 0.0), 0.0)
        raw = np.zeros(7)
        seen_non_face = False
        returned_to_face = False
        max_abs_yaw = 0.0
        for now in np.arange(0.0, 35.0, 0.1):
            result = controller.modify_pose(
                raw,
                context("M4U0I1E1", 20, phase="loop", frame_count=141),
                float(now),
            )
            mode = controller.debug_state()["mode"]
            if mode != "face":
                seen_non_face = True
            elif seen_non_face:
                returned_to_face = True
            max_abs_yaw = max(max_abs_yaw, abs(np.rad2deg(result[2])))
        self.assertTrue(seen_non_face)
        self.assertTrue(returned_to_face)
        self.assertGreaterEqual(max_abs_yaw, 7.5)


if __name__ == "__main__":
    unittest.main()
