"""Compare accelerators to independent, slower references without timing thresholds."""

import math
from random import Random
from statistics import fmean
import unittest

if __package__:
    from .engine import _index, _search, _profile, _Drive, STATIONS
    from .plant import Plant, presets
else:
    from engine import _index, _search, _profile, _Drive, STATIONS
    from plant import Plant, presets


class SensorIndexTests(unittest.TestCase):
    def test_exact_neighbours_with_ties_and_duplicates(self):
        pts = [(i, j, k, 1) for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)] * 10
        tree = _index(pts, list(range(len(pts))))
        for point in ((0, 0, 0, 1), (0, 0, 0, 0), pts[3], (200, -55, 0, 1)):
            best = [(math.inf, -1)] * 5
            _search(tree, pts, point, best)
            self.assertEqual(best, sorted((math.dist(point, p), i) for i, p in enumerate(pts))[:5])

    def test_distance_driver_and_delta_match_exhaustive_scan(self):
        rng = Random(5051)
        for sid, (_, nominal) in STATIONS.items():
            model = _profile(sid)
            drive = _Drive(nominal, 111)
            for tick in range(250):
                row = drive.measure(tick, tick % 7 != 0, rng.choice([0, 0.2, 1.5]))
                point = model.normalize(row)
                nearest = sorted(model.points, key=lambda p: math.dist(point, p))[:5]
                distance = fmean(math.dist(point, p) for p in nearest)
                residual = [x - fmean(col) for x, col in zip(point, zip(*nearest))]
                driver = max(range(4), key=lambda i: abs(residual[i]))
                expected = distance, driver, residual[driver] * model.scales[driver]
                self.assertEqual(model.distance(row), expected)


class FifoTests(unittest.TestCase):
    def assert_equivalent(self, slow, fast):
        self.assertEqual(slow.snapshot(), fast.snapshot())
        self.assertEqual(slow.seeded.getstate(), fast.seeded.getstate())
        self.assertEqual(slow.work, fast.work)
        self.assertEqual(slow.busy, fast.busy)
        self.assertEqual([vars(link) for link in slow.links], [vars(link) for link in fast.links])

    def test_loaded_shuttles_blocked_machines_and_replacement_logs(self):
        for cfg in presets():
            cfg.update(target=160, defect_pct=50)
            for m in cfg["materials"]:
                m["stock"] = 1000 * m["per_unit"]
            for s in cfg["stations"]:
                s.update(buffer=1, cycle=1 if s["kind"] != "inspect" else 13)
            slow, fast = Plant(cfg), Plant(cfg)
            for seconds in (2, 64, 63, 72, 505, 1, 3600, 30000):
                fast.advance(seconds)
                for _ in range(seconds):
                    if slow.status != "running":
                        break
                    slow.step()
                self.assert_equivalent(slow, fast)
                if fast.good > fast.shipped and fast.status == "running":
                    fast.ship(1)
                    slow.ship(1)
            self.assertEqual(fast.status, "completed")
            self.assertEqual(len(fast.events), 50)

    def test_stockout_and_restock_with_shuttles_returning(self):
        cfg = dict(presets()[0], defect_pct=50, target=21, seed=3)
        cfg["materials"][0]["stock"] = 2
        cfg["materials"][1]["stock"] = 200
        a, b = Plant(cfg), Plant(cfg)
        for _ in range(30):
            a.advance(100000)
            while b.status == "running":
                b.step()
            self.assert_equivalent(a, b)
            if a.status == "completed":
                break
            a.receive(0, 4)
            b.receive(0, 4)
        self.assertEqual(a.shipped, 21)

    def test_parallel_partial_work_and_handoff_to_repair_calendar(self):
        cfg = dict(presets()[0], defect_pct=48, target=120, seed=35)
        cfg["ops"] = dict(parallel={"s1": 2, "s2": 3, "s3": 4, "s4": 2})
        for material in cfg["materials"]:
            material["stock"] = 1000
        for station in cfg["stations"]:
            station.update(cycle=26 if station["kind"] == "pack" else 11, buffer=1)
        for repair in (False, True):
            slow, fast = Plant(cfg), Plant(cfg)
            for seconds in (41, 64, 257, 120, 1, 726, 3600, 10000):
                if seconds == 120 and repair:
                    for plant in (slow, fast):
                        plant.operate(dict(kind="repair", index=2, lane=2, duration=71))
                fast.advance(seconds)
                for _ in range(seconds):
                    if slow.status != "running":
                        break
                    slow.step()
                self.assert_equivalent(slow, fast)
                self.assertEqual(slow.lot_report(), fast.lot_report())
                self.assertEqual(slow.ops.accepted, fast.ops.accepted)
                for i, cell in slow.cells.items():
                    self.assertEqual(vars(cell), vars(fast.cells[i]))
            self.assertEqual(fast.status, "completed")


if __name__ == "__main__":
    unittest.main()
