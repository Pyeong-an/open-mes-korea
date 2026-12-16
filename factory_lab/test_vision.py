"""Exercise the simulated camera, pixel-based decisions and operator thumbnails."""

import base64
import json
import unittest
from unittest.mock import patch

if __package__:
    from . import vision
else:
    import vision


class InspectionTests(unittest.TestCase):
    def test_lot_reaches_100_good_parts_on_piece_103(self):
        rejected = []
        for i in range(1, 104):
            result = vision.inspect_piece(i)
            self.assertEqual(result["index"], i)
            self.assertTrue(0 <= result["score"] <= 100)
            self.assertEqual(result["rejected"], result["score"] >= 50)
            self.assertEqual(result["rejected"], result["box"] is not None)
            if result["rejected"]:
                rejected.append(i)
        self.assertEqual(rejected, [17, 52, 88])
        self.assertEqual(103 - len(rejected), 100)

    def test_swapping_camera_frames_changes_decisions_without_changing_indices(self):
        good = vision.render_washer("counterfactual", False)
        cracked = vision.render_washer("counterfactual", True)
        # Fit before swapping camera frames so training still uses independent pairs.
        self.assertFalse(vision.classify(good)["rejected"])
        self.assertTrue(vision.classify(cracked)["rejected"])
        with patch.object(vision, "render_washer", side_effect=[good, cracked]):
            self.assertFalse(vision.inspect_piece(17)["rejected"])
            self.assertTrue(vision.inspect_piece(18)["rejected"])

    def test_overlay_localizes_the_crack_and_is_json_serializable(self):
        for i in (17, 52, 88):
            frame = vision.render_washer(f"line/{i}", True)
            intact = vision.render_washer(f"line/{i}", False)
            result = json.loads(json.dumps(vision.inspect_piece(i), allow_nan=False))
            x, y, w, h = result["box"]
            size = vision.SIZE
            self.assertTrue(0 <= x < x + w <= size and 0 <= y < y + h <= size)
            changed = [j for j, v in enumerate(frame) if intact[j] - v > 60]
            self.assertGreater(len(changed), 10)
            self.assertTrue(all(x <= j % size < x + w and y <= j // size < y + h for j in changed))
            prefix, data = result["image"].split(",")
            self.assertEqual(prefix, "data:image/png;base64")
            self.assertTrue(base64.b64decode(data, validate=True).startswith(b"\x89PNG\r\n\x1a\n"))

    def test_malformed_input(self):
        with self.assertRaises(ValueError):
            vision.classify(b"")
        for index in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                vision.inspect_piece(index)

    def test_holdout_from_disjoint_seeds(self):
        report = vision.evaluate_vision()
        self.assertTrue(report["synthetic"])
        self.assertEqual(report["held_out_samples"], 64)
        self.assertEqual(report["true_positives"] + report["false_negatives"], 32)
        self.assertEqual(report["true_negatives"] + report["false_positives"], 32)
        self.assertGreaterEqual(report["true_positives"], 30)
        self.assertGreaterEqual(report["true_negatives"], 30)


if __name__ == "__main__":
    unittest.main()
