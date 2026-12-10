"""Repeatable geometry and approval tests without Tk or model inference."""

import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from advanced_edit import AdvancedEdit, MODES, image_signature
from pose_geometry import BODY, approval_block, clean_person, coverage, crop_bounds, same_person, triples


BOX = {"x": 20, "y": 10, "width": 60, "height": 90}


def person():
    return {
        BODY: [value for i in range(18) for value in (32 + i, 20 + 4 * i, .9)],
        "hand_left_keypoints_2d": [39, 48, .9] * 21,
        "hand_right_keypoints_2d": [36, 36, .9] * 21,
    }


class PoseTests(unittest.TestCase):
    def test_aspect_correct_padding_contains_entire_detection(self):
        box = {"x": 1, "y": 1, "width": 20, "height": 120}
        left, top, right, bottom = crop_bounds(box, 768, 1024)
        self.assertLess(left, 0)
        self.assertLess(top, box["y"])
        self.assertGreater(right, box["x"] + box["width"])
        self.assertGreater(bottom, box["y"] + box["height"])
        self.assertAlmostEqual((right - left) / (bottom - top), .75, delta=.01)

    def test_origin_low_confidence_nonfinite_and_box_overflow(self):
        raw = person()
        raw[BODY][:12] = [0, 0, .9, 35, 35, .49, float("nan"), 20, .9, 88, 40, .8]
        clean = clean_person(raw, BOX, 100, 110)
        self.assertEqual(triples(clean[BODY])[:4], [(-1, -1, 0)] * 4)

    def test_detached_hand_is_removed(self):
        raw = person()
        raw["hand_right_keypoints_2d"] = [21, 15, .9] * 21
        clean = clean_person(raw, BOX, 100, 110)
        self.assertEqual(coverage(clean, BOX, 110)["right_hand_visible"], 0)
        self.assertEqual(coverage(clean, BOX, 110)["left_hand_visible"], 21)

    def test_padded_crop_maps_points_into_photo_coordinates(self):
        from PIL import Image

        spec = spec_from_file_location("stage0", Path(__file__).with_name("qwen-stage0-pose.py"))
        stage = module_from_spec(spec)
        spec.loader.exec_module(stage)
        head = SimpleNamespace(heatmap_size=(192, 256))
        model = SimpleNamespace(model=SimpleNamespace(diffusion_model=SimpleNamespace(heatmap_head=head)))
        photo = Image.new("RGB", (100, 110), "red")
        box = {"x": 0, "y": 2, "width": 25, "height": 90}
        left, top, _, _ = crop_bounds(box, 768, 1024)
        extractor = Mock()
        extractor.execute.return_value = [[{"people": [{BODY: [12 - left, 25 - top, .9, -1, -1, 0]}]}]]
        mapped, _ = stage.extract_person(photo, lambda crop: crop, box, model, None, extractor, False)
        self.assertEqual(mapped[BODY], [12, 25, .9, -1, -1, 0])
        crop = extractor.execute.call_args.args[2]
        self.assertEqual(crop.getpixel((0, 0)), (127, 127, 127))
        self.assertEqual(crop.getpixel((12 - left, 25 - top)), (255, 0, 0))

    def test_overlap_requires_agreement_on_same_person(self):
        second = {**BOX, "x": 25}
        self.assertTrue(same_person(BOX, second, person(), person()))
        shifted = person()
        shifted[BODY][::3] = [x + 10 for x in shifted[BODY][::3]]
        self.assertFalse(same_person(BOX, second, person(), shifted))

    def test_coverage_excludes_synthetic_neck(self):
        stats = coverage(person(), BOX, 110)
        self.assertEqual((stats["body_visible"], stats["hips_visible"], stats["limbs_connected"]),
                         (17, 2, 4))
        self.assertIsNone(approval_block([stats]))

    def test_crop_evidence_requires_a_knee_near_the_boundary(self):
        raw = person()
        raw[BODY][9 * 3:11 * 3] = [40, 92, .9, -1, -1, 0]
        self.assertTrue(coverage(raw, BOX, 100)["cropped_at_bottom"])
        self.assertFalse(coverage(raw, BOX, 110)["cropped_at_bottom"])

    def test_every_person_must_pass_approval(self):
        valid = {"hips_visible": 2, "limbs_connected": 4}
        self.assertIn("Person 2", approval_block([valid, {**valid, "limbs_connected": 1}]))
        self.assertIn("both hips", approval_block([{**valid, "hips_visible": 1}]))
        self.assertIsNotNone(approval_block([]))

    # Local-only regression: needs a saved failing preview (pose.png + pose.pose.json), never published.
    SAVED_FAILURE = Path(__file__).resolve().parent / "local-evidence" / "pose-failure"

    @unittest.skipUnless((SAVED_FAILURE / "pose.pose.json").is_file(), "no local saved pose failure")
    def test_saved_failure_cannot_be_approved(self):
        folder = self.SAVED_FAILURE
        diagnostics = json.loads((folder / "pose.pose.json").read_text(encoding="utf-8"))
        self.assertIn("both hips", approval_block(diagnostics["people"]))
        # Exercise the actual callback with the saved skeleton and metadata only.
        output = folder / "pose.png"
        window = SimpleNamespace(mode=Mock(), reference=Mock(), root=Mock(), pose_candidate=None,
                                 pose_approved=True, approve_button=Mock(), started=None,
                                 status=Mock(), pose_thumbnail=Mock(), pose_review=Mock())
        window.mode.get.return_value = MODES[1]
        window.reference.get.return_value = str(output)
        with patch("advanced_edit.tk.PhotoImage") as photo:
            photo.return_value.width.return_value = 1024
            photo.return_value.height.return_value = 701
            AdvancedEdit.show_pose(window, image_signature(output), output)
        AdvancedEdit.approve_pose(window)
        self.assertFalse(window.pose_approved)
        self.assertIsNone(window.pose_candidate)
        window.approve_button.configure.assert_called_once_with(state="disabled")
        self.assertIn("both hips", window.status.set.call_args.args[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
