"""Check per-piece camera decisions, synthetic samples and reproducible reports."""

import json
import unittest
from unittest.mock import patch

if __package__:
    from . import vision
    from .camera import Camera
    from .engine import METRICS
else:
    import vision
    from camera import Camera
    from engine import METRICS


LINE = [dict(id=f"s{i}", kind=kind)
        for i, kind in enumerate(("feed", "cut", "press", "assemble", "inspect", "pack"))]


class CameraTests(unittest.TestCase):
    def test_recheck_has_its_own_frame_on_the_same_serial(self):
        camera = Camera(42, LINE, 4)
        for index, (tick, cracked) in enumerate(((20, True), (31, False))):
            pixels = vision.render_washer(f"studio/42/7/{index}", cracked)
            result = vision.classify(pixels)
            rejected = camera.inspect(7, tick, cracked, recheck=bool(index))
            self.assertIs(rejected, result["rejected"])
            self.assertEqual(camera.entries[index], dict(
                serial=7, tick=tick, station="s4", cracked=cracked, recheck=bool(index),
                score=result["score"], rejected=rejected))
            self.assertEqual(camera.image(index), vision._thumbnail(pixels, result["box"]))
        self.assertTrue(camera.image(0).startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertNotEqual(camera.image(0), camera.image(1))
        for index in (-1, 2, 0.5, True, None):
            with self.assertRaises(ValueError):
                camera.image(index)

    def test_pixels_can_disagree_with_both_simulated_labels(self):
        camera = Camera(1, LINE, 4)
        good = vision.render_washer("counterfactual", False)
        bad = vision.render_washer("counterfactual", True)
        # Fit training centroids before swapping the camera's test frames.
        self.assertTrue(vision.classify(bad)["rejected"])
        with patch.object(vision, "render_washer", side_effect=[bad, good]):
            self.assertTrue(camera.inspect(8, 51, False))
            self.assertFalse(camera.inspect(8, 64, True, recheck=True))
        report = camera.report()
        self.assertEqual((report["false_positive"], report["missed"]), (1, 1))

    def test_only_supported_cycle_ends_sample_and_preserve_the_piece_id(self):
        camera = Camera(19, LINE, 4)
        for i in range(len(LINE)):
            camera.sample(i, 17, 80 + i)
        camera.inspect(17, 84, False)
        report = camera.report()
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        samples = report["samples"]
        self.assertEqual([(s["serial"], s["station"], s["tick"]) for s in samples],
                         [(17, "s0", 80), (17, "s2", 82), (17, "s5", 85)])
        for row, nominal in zip(samples, (39, 57, 43)):
            self.assertAlmostEqual(row["temp"], nominal, delta=1)
            self.assertTrue(all(isinstance(row[key], float) for key in METRICS))
            self.assertTrue(0 <= row["score"] <= 100)
            self.assertIn(row["status"], ("normal", "warning", "critical"))
        samples[0]["score"] = -1
        report["inspections"][0]["serial"] = 0
        self.assertGreaterEqual(camera.report()["samples"][0]["score"], 0)
        self.assertEqual(camera.entries[0]["serial"], 17)

    def test_replay_and_independent_histories_for_two_presses(self):
        line = LINE + [dict(id="second", kind="press")]

        def replay(seed, include_second=True):
            camera = Camera(seed, line, 4)
            for serial in range(1, 4):
                camera.sample(2, serial, 5 * serial)
                if include_second:
                    camera.sample(6, serial, 5 * serial)
                camera.inspect(serial, 5 * serial + 2, serial == 2)
            return camera.report()

        first = replay(42)
        self.assertEqual(first, replay(42))
        self.assertNotEqual(first["samples"], replay(43)["samples"])
        self.assertEqual(first["samples"][::2], replay(42, False)["samples"])
        self.assertNotEqual(first["samples"][0]["power"], first["samples"][1]["power"])


if __name__ == "__main__":
    unittest.main()
