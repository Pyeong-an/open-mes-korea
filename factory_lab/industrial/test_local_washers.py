"""Generated camera inputs only. No factory photos required."""

from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


if any(find_spec(name) is None for name in ("cv2", "numpy")):
    raise unittest.SkipTest("Install the optional industrial/requirements.txt dependencies")

import cv2
import numpy as np

from local_washers import evaluate, main, vision


def frame(seed, cracked):
    return np.frombuffer(vision.render_washer(seed, cracked), np.uint8).reshape(96, 96)


def png(image, level=1):
    return cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, level])[1].tobytes()


class LocalWasherTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.good = self.folder / "good" / "internal1.PNG"
        self.crack = self.folder / "crack" / "internal2.png"
        self.good.parent.mkdir()
        self.crack.parent.mkdir()
        self.good.write_bytes(png(frame(1, False)))
        self.crack.write_bytes(png(np.repeat(np.repeat(frame(2, True), 2, 0), 2, 1)))

    def test_only_counts_with_false_positives_and_negatives(self):
        self.good.with_name("a.png").write_bytes(png(frame(3, True)))
        for seed in (4, 5):
            self.crack.with_name(f"{seed}.png").write_bytes(png(frame(seed, False)))
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main([str(self.folder)]), 0)
        self.assertEqual(json.loads(out.getvalue()), dict(good=2, crack=3, tp=1, tn=1, fp=1, fn=2))
        self.assertEqual(err.getvalue(), "")

    def test_identical_pixels_even_with_different_encoding(self):
        copy = png(frame(1, False), level=9)
        self.assertNotEqual(copy, self.good.read_bytes())
        for directory in (self.good.parent, self.crack.parent):
            path = directory / "b.png"
            path.write_bytes(copy)
            with self.assertRaises(ValueError):
                evaluate(self.folder)
            path.unlink()

    def test_reject_invalid_images(self):
        raw = self.good.read_bytes()
        invalid = [raw[:-12], raw + raw, cv2.imencode(".jpg", frame(6, False))[1].tobytes(),
                   png(np.zeros((95, 95), np.uint8)), png(np.zeros((96, 97), np.uint8)),
                   png(np.zeros((96, 96, 3), np.uint8)), png(np.zeros((96, 96), np.uint16))]
        for index, data in enumerate(invalid):
            with self.subTest(case=index), self.assertRaises(ValueError):
                self.good.write_bytes(data)
                evaluate(self.folder)

    def test_never_output_paths_or_partial_result(self):
        self.crack.unlink()
        for folder in (self.folder, self.folder / "internal"):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertNotEqual(main([str(folder)]), 0)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(str(folder), err.getvalue())
            self.assertNotIn("internal", err.getvalue())

    def test_unexpected_entry(self):
        (self.good.parent / "extra.txt").touch()
        with self.assertRaises(ValueError):
            evaluate(self.folder)


if __name__ == "__main__":
    unittest.main()
