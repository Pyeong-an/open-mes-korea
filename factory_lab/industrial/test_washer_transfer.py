"""CSEM-MISD reader tests using generated frames only."""

from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from hashlib import md5


if any(find_spec(name) is None for name in ("cv2", "numpy")):
    raise unittest.SkipTest("Install the optional industrial/requirements.txt dependencies")

import cv2
import numpy as np

from washer_transfer import LIGHTS, fetch, predictions, summarize, verify_archive


def read_views(names, **options):
    image = cv2.imencode(".png", np.full((512, 512), 100, np.uint8))[1].tobytes()
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name in names:
            info = tarfile.TarInfo("Washer/" + name)
            info.size = len(image)
            archive.addfile(info, BytesIO(image))
    buffer.seek(0)
    with tarfile.open(fileobj=buffer, mode="r|gz") as archive:
        return predictions(archive, **options)


class WasherTransferTests(unittest.TestCase):
    def test_download_resumes_only_a_matching_range(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "washer.tar.gz"
            part = target.with_name(target.name + ".part")
            part.write_bytes(b"old")
            with patch("washer_transfer.ARCHIVE_SIZE", 6), patch("washer_transfer.urlopen") as fetch_url:
                response = fetch_url.return_value.__enter__.return_value
                response.status = 200
                with self.assertRaises(ValueError):
                    fetch(target)
                self.assertEqual(part.read_bytes(), b"old")
                response.status = 206
                response.headers = {"Content-Range": "bytes 3-5/6"}
                response.read.return_value = b"new"
                with patch("washer_transfer.MD5", md5(b"oldnew", usedforsecurity=False).hexdigest()):
                    fetch(target)
                self.assertEqual(fetch_url.call_args.args[0].get_header("Range"), "bytes=3-5")
                self.assertEqual(target.read_bytes(), b"oldnew")
                self.assertFalse(part.exists())
                fetch(target)
                self.assertEqual(fetch_url.call_count, 2)

    def test_only_test_camera_frames(self):
        views = read_views(["Train/003/washer_003_501.png", "Test/001/washer_001_mask.png",
                            "Test/001/washer_001_segmentation.png", "Test/001/washer_001_501.png"])
        self.assertEqual(views, {"001": {"501": False}})

    def test_duplicate_view(self):
        with self.assertRaises(ValueError):
            read_views(["Test/001/washer_001_501.png"] * 2)

    def test_count_washers_and_changes_across_light_directions(self):
        views = {n: dict.fromkeys(LIGHTS, n == 0) for n in range(18)}
        views[1]["501"] = True
        report = summarize(views)
        self.assertEqual(report["rejected_at_501"], 2)
        self.assertEqual(report["always_rejected"], 1)
        self.assertEqual(report["never_rejected"], 16)
        self.assertEqual(report["images"], 1944)
        self.assertEqual(report["rejected_images"], 109)
        self.assertEqual(report["decision_changes"], 1)
        self.assertEqual(len(report["rejected_parts_per_light"]), 108)
        del views[1]["501"]
        with self.assertRaises(ValueError):
            summarize(views)

    def test_wrong_archive(self):
        with self.assertRaises(ValueError):
            verify_archive(Path(__file__))

    def test_distinct_splits_are_scored_separately(self):
        pair = ["Train/002/washer_002_501.png", "Test/001/washer_001_501.png"]
        peaks = {}
        groups = read_views(pair, both=True, peaks=peaks)
        self.assertEqual(set(peaks), {"Test", "Train"})
        self.assertLess(peaks["Test"]["501"], 50)
        self.assertEqual(set(groups["Train"]), {"002"})
        self.assertEqual(set(groups["Test"]), {"001"})
        with self.assertRaisesRegex(ValueError, "both splits"):
            read_views(pair + ["Train/001/washer_001_501.png"], both=True)
        views = {i: dict.fromkeys(LIGHTS, False) for i in range(32)}
        self.assertEqual(summarize(views, "Train")["images"], 3456)
        with self.assertRaises(ValueError):
            summarize(views)


if __name__ == "__main__":
    unittest.main()
