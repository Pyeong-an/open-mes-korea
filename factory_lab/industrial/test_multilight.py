"""Small synthetic checks. Do not require the licensed archive."""

from importlib.util import find_spec
import json
from pathlib import Path
import unittest

if any(find_spec(name) is None for name in ("cv2", "numpy")):
    raise unittest.SkipTest("Install the optional industrial/requirements.txt dependencies")

import numpy as np

if __package__:
    from . import multilight as m
else:
    import multilight as m


class SurfaceTests(unittest.TestCase):
    def test_duplicate_requires_all_views_and_different_annotations(self):
        a = dict.fromkeys(m.FIELDS, b"first")
        b = dict(a, mask=b"second")
        m.check_conflict({"062": a, "067": b})
        for invalid in ({"062": a}, {"062": a, "067": a},
                        {"062": a, "067": {**b, "501": b"other"}}):
            with self.assertRaises(ValueError):
                m.check_conflict(invalid)

    def test_original_pixel_counts_exclude_non_surface_marks(self):
        roi = np.zeros((512, 512), np.uint8)
        mask = np.zeros_like(roi)
        roi[:4, :4] = 255
        mask[0, :5] = [127, 128, 255, 0, 255]
        area, positive, outside = m.counts(roi, mask)
        self.assertEqual((area.sum(), positive.sum(), outside), (16, 2, 1))
        self.assertEqual(positive[0], 2)

    def test_ties_and_empty_tiles(self):
        area, positive = np.array([0, 16, 16]), np.array([0, 4, 0])
        tied = m.metrics(np.array([10, 1, 1]), area, positive)
        self.assertEqual(tied["ap"], 4 / 32)
        self.assertEqual(tied["recall"], 1)
        self.assertEqual(tied["area"], 1)
        ranked = m.metrics(np.array([10, 2, 1]), area, positive)
        self.assertEqual(ranked["ap"], 4 / 16)
        self.assertEqual(ranked["area"], 0.5)
        with self.assertRaises(ValueError):
            m.metrics(np.zeros(3), area, np.zeros(3))

    def test_features_are_independent_of_masks_and_light_order(self):
        rng = np.random.default_rng(7)
        frames = {k: rng.integers(0, 256, (128, 128), dtype=np.uint8) for k in ("501", "502")}
        data = m.features(frames, ("501", "502"))
        frames["mask"] = np.ones((512, 512), np.uint8)
        np.testing.assert_allclose(data, m.features(frames, ("502", "501")))
        self.assertFalse(np.array_equal(data, m.features(frames, ("501",))))

    def test_training_weights_are_frozen_and_finite(self):
        model = m.Discriminant()
        data = np.random.default_rng(1).standard_normal((60, 10))
        label = (data[:, 0] > 0).astype(int)
        model.add(data, np.ones_like(label), label)
        weights = model.freeze()
        self.assertTrue(np.isfinite(weights).all())
        self.assertGreater(weights[0], 0)
        before = weights.copy()
        model.add(data, np.ones_like(label), 1 - label)
        np.testing.assert_array_equal(before, weights)

    def test_report_scope(self):
        report = json.loads(Path(__file__).with_name("multilight.json").read_text(encoding="utf-8"))
        self.assertEqual(report["md5"], m.MD5)
        self.assertEqual([report["stats"][s]["parts"] for s in ("Train", "Test")], [32, 18])
        self.assertEqual(report["macro"].keys(), set(m.METHODS))
        clean = report["sensitivity"]
        self.assertEqual(clean["train_parts"], 30)
        self.assertEqual(set(clean["excluded_train"]), m.CONFLICT)
        self.assertEqual(clean["macro"].keys(), set(m.METHODS))
        for summary in (*report["macro"].values(), *clean["macro"].values()):
            self.assertTrue(all(0 <= value <= 1 for value in summary.values()))


if __name__ == "__main__":
    unittest.main()
