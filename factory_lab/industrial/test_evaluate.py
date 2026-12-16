"""Dataset-free tests. The optional full run checks the published archive separately."""

from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


if any(find_spec(name) is None for name in ("cv2", "numpy", "sklearn")):
    raise unittest.SkipTest("Install the optional industrial/requirements.txt dependencies")

import numpy as np

from evaluate import SHA256, folds, metrics, surface_features, verify_archive


class EvaluationTests(unittest.TestCase):
    def test_physical_item_never_shared_across_train_and_test(self):
        groups = np.repeat(np.arange(1, 51), 8)[:-1]
        held_out = np.zeros_like(groups)
        for train, test in folds(groups):
            self.assertFalse(set(groups[train]) & set(groups[test]))
            self.assertEqual(len(set(groups[test])), 10)
            held_out += test
        self.assertTrue(np.all(held_out == 1))

    def test_orientation_of_confusion_matrix_and_empty_denominator(self):
        truth = np.array([True, True, False, False, False])
        result = metrics(truth, np.array([True, False, False, True, True]))
        self.assertEqual(result, dict(tp=1, fp=2, tn=1, fn=1, precision=0.3333,
                                      recall=0.5, f1=0.4))
        self.assertIsNone(metrics(truth, np.zeros_like(truth))["precision"])

    def test_thin_ridge_stronger_than_constant_surface(self):
        flat = np.full((512, 256), 180, np.uint8)
        line = flat.copy()
        line[250:256, 90:] = 60
        self.assertGreater(max(surface_features(line)), max(surface_features(flat)))

    def test_reject_wrong_archive(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrong.zip"
            path.write_bytes(b"not the reference dataset")
            with self.assertRaises(ValueError):
                verify_archive(path)

    def test_committed_report_denominators(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text(encoding="utf-8"))
        self.assertEqual(report["sha256"], SHA256)
        for sample, expected in ((report, (50, 399, 52)), (report["unseen_at_design"], (40, 319, 42))):
            self.assertEqual((sample["items"], sample["images"], sample["positive"]), expected)
            for row in sample["models"].values():
                self.assertEqual(row["tp"] + row["fn"], sample["positive"])
                self.assertEqual(row["tn"] + row["fp"], sample["negative"])
                self.assertEqual(sample["positive"] + sample["negative"], sample["images"])


if __name__ == "__main__":
    unittest.main()
