"""Reference checks for shared sensor coordinates and compact radial lookups."""

import math
import random
import unittest

if __package__:
    from . import engine, vision
else:
    import engine
    import vision


class ModelMemoryTests(unittest.TestCase):
    def test_repeated_sensor_values_share_exact_normalized_coordinates(self):
        for sid, (_, nominal) in engine.STATIONS.items():
            model = engine._profile(sid)
            drive = engine._Drive(nominal, 71001)
            self.assertEqual(len(model.points), 512)
            shared = [{} for _ in nominal]
            for tick, point in enumerate(model.points):
                row = drive.measure(tick, tick % 128 < 64 or tick % 9 < 3)
                for x, m, s, value, pool in zip(
                    row, model.centers, model.scales, point, shared
                ):
                    self.assertEqual(value.hex(), ((x - m) / s).hex())
                    self.assertIs(pool.setdefault(x, value), value)
            self.assertTrue(all(len(pool) < len(model.points) for pool in shared))

    def test_exact_pixel_addresses_even_for_non_symmetric_rounding(self):
        # Use addresses themselves as sample values so an off-by-one cannot
        # be hidden by similar shades on a synthetic washer.
        addresses = range(vision.SIZE**2)
        rays = []
        for source in (addresses, addresses[::-1]):
            for inner, outer in vision._STRIPS:
                rays.append(inner(source) + outer(source))
        for i, inner, outer in vision._CORRECTIONS:
            rays[i] = inner(addresses) + outer(addresses)
        self.assertEqual(tuple(rays), tuple(vision._RAYS))

    def test_arbitrary_frames_and_equal_strength_ties_match_full_angular_search(self):
        rng = random.Random(982)
        size = vision.SIZE**2
        for pixels in [bytes(size), *(rng.randbytes(size) for _ in range(16))]:
            means = []
            for ray in vision._RAYS:
                levels = [pixels[j] for j in ray]
                means.append((sum(levels[:7]) / 7, sum(levels[7:]) / 7))
            candidates = []
            for i in range(len(means)):
                left, center, right = (
                    means[i - 4],
                    means[i],
                    means[(i + 4) % len(means)],
                )
                a, b = ((x + z) / 2 - y for x, y, z in zip(left, center, right))
                candidates.append(((a + b) / 2, min(a, b), i * math.tau / len(means)))
            strength, continuity, angle = max(candidates)
            self.assertEqual(vision._features(pixels), ((strength, continuity), angle))
