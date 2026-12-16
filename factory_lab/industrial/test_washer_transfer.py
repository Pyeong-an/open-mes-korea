"""CSEM-MISD reader tests using generated frames only."""

from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import tarfile
import unittest


if any(find_spec(name) is None for name in ("cv2", "numpy")):
    raise unittest.SkipTest("Install the optional industrial/requirements.txt dependencies")

import cv2
import numpy as np

from washer_transfer import LIGHTS, predictions, summarize, verify_archive


def read_views(names):
    image = cv2.imencode(".png", np.full((512, 512), 100, np.uint8))[1].tobytes()
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name in names:
            info = tarfile.TarInfo("Washer/" + name)
            info.size = len(image)
            archive.addfile(info, BytesIO(image))
    buffer.seek(0)
    with tarfile.open(fileobj=buffer, mode="r|gz") as archive:
        return predictions(archive)


class WasherTransferTests(unittest.TestCase):
    def test_only_test_camera_frames(self):
        views = read_views(["Train/003/washer_003_501.png", "Test/001/washer_001_mask.png",
                            "Test/001/washer_001_segmentation.png", "Test/001/washer_001_501.png"])
        self.assertEqual(views, {"001": {"501": False}})

    def test_duplicate_view(self):
        with self.assertRaises(ValueError):
            read_views(["Test/001/washer_001_501.png"] * 2)

    def test_count_washers_and_changes_across_light_directions(self):
        views = {n: dict.fromkeys(LIGHTS, n == 0) for n in range(38)}
        views[1]["501"] = True
        report = summarize(views)
        self.assertEqual(report["rejected_at_501"], 2)
        self.assertEqual(report["always_rejected"], 1)
        self.assertEqual(report["never_rejected"], 36)
        self.assertEqual(report["decision_changes"], 1)
        self.assertEqual(len(report["rejected_parts_per_light"]), 108)
        del views[1]["501"]
        with self.assertRaises(ValueError):
            summarize(views)

    def test_wrong_archive(self):
        with self.assertRaises(ValueError):
            verify_archive(Path(__file__))


if __name__ == "__main__":
    unittest.main()
