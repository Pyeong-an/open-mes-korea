"""Exactness checks for the low-CPU camera path. No machine-specific timing limits."""

from hashlib import sha256
import json
import random
import unittest
from unittest.mock import patch

if __package__:
    from . import vision
else:
    import vision


class CameraEquivalenceTests(unittest.TestCase):
    def test_complete_order_matches_every_reference_pixel(self):
        # Raw 96x96 grayscale frames from 9397623, before the rim optimization.
        digest = sha256()
        for index in range(1, 104):
            digest.update(vision.render_washer(f"line/{index}", index in (17, 52, 88)))
        self.assertEqual(digest.hexdigest(),
                         "aaf4c98221d3a31c6881eb36df4b1e68b808f4640eecf85b989e717c9bd3aabd")

    def test_reference_frames_and_decisions(self):
        # SHA-256 of the original e4ddc41 grayscale bytes and canonical decisions.
        # Exclude compressed output, since zlib versions can encode a PNG differently.
        digest = sha256()
        for seed in ("line/17", "train/7", "studio/78/7/0", "studio/78/7/1", 0, 42):
            for cracked in (False, True):
                pixels = vision.render_washer(seed, cracked)
                digest.update(pixels)
                result = json.dumps(vision.classify(pixels), sort_keys=True, separators=(",", ":"))
                digest.update(result.encode())
        self.assertEqual(digest.hexdigest(),
                         "0095be73c506d15b6e8f2f4b53dd609aaf8f46de283e9dfc4fe1fc0f01c9d57a")

    def test_scan_preserves_rng_state_pixels_and_features(self):
        indices = set(index for ray in vision._RAYS for index in ray)
        for seed, cracked in (("studio/42/1/0", False), ("studio/42/1/1", True)):
            a, b = random.Random(seed), random.Random(seed)
            with patch.object(vision.random, "Random", side_effect=[a, b]):
                full = vision.render_washer(seed, cracked)
                scan = vision.render_washer(seed, cracked, _scan_only=True)
            self.assertEqual(a.getstate(), b.getstate())
            self.assertTrue(all(scan[i] == full[i] for i in indices))
            self.assertEqual(vision._features(scan), vision._features(full))
            self.assertEqual(vision.classify(scan), vision.classify(full))

    def test_same_centroids_from_full_training_frames(self):
        from statistics import fmean

        def fit(cracked):
            features = [vision._features(vision.render_washer(f"train/{i}", cracked))[0]
                        for i in vision.TRAIN]
            return tuple(map(fmean, zip(*features)))

        self.assertEqual(vision._centroids(), (fit(False), fit(True)))


if __name__ == "__main__":
    unittest.main()
