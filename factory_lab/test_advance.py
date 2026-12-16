"""Check event jumps against one-second progression, including interleaved controls."""

import random
import unittest

if __package__:
    from .plant import KINDS, Plant, presets
else:
    from plant import KINDS, Plant, presets


class AdvanceTests(unittest.TestCase):
    def test_randomized_boundaries(self):
        rng = random.Random(94)
        for case in range(40):
            cfg = rng.choice(presets())
            cfg.update(target=rng.randint(1, 16), seed=case, defect_pct=rng.randint(0, 50))
            cells = rng.sample(range(60), rng.randint(1, 12))
            cfg["stations"] = [
                dict(id=f"s{i}", kind=rng.choice(KINDS), name="S", x=cell % 10, y=cell // 10,
                     kw=2.1, cycle=rng.choice([1, 2, 4, 8, 15, 70]), buffer=rng.randint(1, 4))
                for i, cell in enumerate(cells)
            ]
            for m in cfg["materials"]:
                m["stock"] = rng.randrange(5) * m["per_unit"]
            slow, fast = Plant(cfg), Plant(cfg)
            with self.subTest(case=case):
                for _ in range(150):
                    if slow.status == "waiting":
                        for i, m in enumerate(cfg["materials"]):
                            qty = rng.randint(1, 8) * m["per_unit"]
                            slow.receive(i, qty)
                            fast.receive(i, qty)
                    if slow.good > slow.shipped and rng.randrange(3) == 0:
                        qty = rng.randint(1, slow.good - slow.shipped)
                        slow.ship(qty)
                        fast.ship(qty)
                    seconds = rng.choice([1, 2, 3, 8, 16, 48, 125, 3600])
                    for _ in range(seconds):
                        if slow.status != "running":
                            break
                        slow.step()
                    fast.advance(seconds)
                    self.assertEqual(slow.snapshot(), fast.snapshot())
                    if slow.status == "completed":
                        break
                self.assertEqual(slow.status, "completed")

    def test_advance_stops_on_requested_boundaries_and_skips_idle_ticks(self):
        class CountingPlant(Plant):
            rounds = 0

            def _feed(self):
                self.rounds += 1
                return super()._feed()

        cfg = presets()[0]
        cfg.update(target=1, defect_pct=0)
        cfg["stations"] = [dict(cfg["stations"][0], cycle=300)]
        plant = CountingPlant(cfg)
        plant.advance(301)  # Two ticks inbound, then 299 of 300 processing ticks.
        self.assertEqual(plant.snapshot()["stations"][0]["progress"], 299 / 300)
        self.assertLess(plant.rounds, 10)
        plant.advance(3600)
        self.assertEqual((plant.tick, plant.shipped), (311, 1))

    def test_zero_or_invalid_time_leaves_state_intact(self):
        plant = Plant(presets()[0])
        before = plant.snapshot()
        plant.advance(0)
        for bad in (-1, True, 1.2, "1", None):
            with self.assertRaises(ValueError):
                plant.advance(bad)
        self.assertEqual(before, plant.snapshot())
