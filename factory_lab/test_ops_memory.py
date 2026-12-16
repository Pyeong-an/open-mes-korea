"""Large orders and lazy LOT exports, without platform-specific byte thresholds."""

from collections import Counter
import json
import random
import unittest
from unittest.mock import PropertyMock, patch

if __package__:
    from .plant import Plant, presets
    from .plant_ops import Operations
else:
    from plant import Plant, presets
    from plant_ops import Operations


class HistoryTests(unittest.TestCase):
    def test_reconstructed_serials_exclude_unresolved_and_scrapped_parts(self):
        cfg = dict(presets()[0], ops=dict(parallel={"s2": 3, "s3": 2}, quality="hold",
                                          success_pct=100))
        for choice in ("scrap", "rework"):
            p = Plant(cfg)
            p.advance(300)
            self.assertEqual((p.ops.hold, p.ops.accepted), (7, list(range(1, 7))))
            p.operate(dict(kind="resolve", decision=choice))
            self.assertEqual(p.ops.accepted, list(range(1, 7)))
            p.advance(1000)
            self.assertEqual(p.ops.accepted, [n for n in range(1, p.started + 1)
                                              if n not in p.ops.scrapped])

    def test_snapshot_does_not_materialize_histories_and_reports_are_detached(self):
        cfg = dict(presets()[0], target=10000, defect_pct=50,
                   ops=dict(parallel={"s2": 3, "s3": 2, "s4": 2}))
        for material in cfg["materials"]:
            material["stock"] = 50000
        p = Plant(cfg)
        p.advance(10_000_000)
        self.assertEqual((p.status, p.shipped, p.rejected), ("completed", 10000, 9859))
        self.assertEqual(sorted(p.ops.accepted + p.ops.scrapped), list(range(1, p.started + 1)))
        self.assertEqual(len(p.events), 50)
        for name in ("accepted", "scrapped", "reworked", "shipments", "lots"):
            with patch.object(Operations, name, new_callable=PropertyMock) as accessor:
                result = p.snapshot()
                accessor.assert_not_called()
            self.assertEqual(result["ops"]["shipment_count"], 1)
        copy = p.lot_report()
        copy["scrap"].clear()
        copy["shipments"][0]["inputs"][0]["qty"] = -1
        self.assertEqual(len(p.lot_report()["scrap"]), p.rejected)
        self.assertEqual(p.lot_report()["shipments"][0]["inputs"][0]["qty"], 10000)

    def test_stream_matches_list_and_split_kits_by_direct_allocation(self):
        for seed in range(8):
            rng = random.Random(seed)
            cfg = dict(presets()[1], target=30, seed=seed, defect_pct=50,
                       ops=dict(pickup=rng.choice((10, 80)), warehouse=rng.randint(1, 5),
                                quality="rework", success_pct=45, parallel={"s4": 3, "s5": 2}))
            for m in cfg["materials"]:
                m["stock"] = 0
            p = Plant(cfg)
            by_material = []
            for i, material in enumerate(cfg["materials"], 1):
                raw = []
                n = 0
                while len(raw) < 160 * material["per_unit"]:
                    qty = rng.randint(1, 11)
                    p.receive(i - 1, qty)
                    n += 1
                    raw.extend([f"M{i}-{n}"] * qty)
                by_material.append(raw)
            p.advance(100000)
            self.assertEqual(p.shipped, p.target)
            streamed = p.lot_report(stream=True)
            rows = streamed["shipments"]
            self.assertIs(iter(rows), rows)
            streamed["shipments"] = list(rows)
            report = p.lot_report()
            self.assertEqual(json.dumps(streamed), json.dumps(report))
            self.assertEqual(p.ops.shipment_count, len(report["shipments"]))
            self.assertEqual(report["reworked"], p.ops.reworked)
            accepted = iter(p.ops.accepted)
            for shipment in report["shipments"]:
                expected = Counter()
                ids = [next(accepted) for _ in range(shipment["qty"])]
                self.assertEqual((shipment["first"], shipment["last"]), (ids[0], ids[-1]))
                for raw, material in zip(by_material, cfg["materials"]):
                    unit = material["per_unit"]
                    for serial in ids:
                        expected.update(raw[(serial - 1) * unit:serial * unit])
                self.assertEqual(shipment["inputs"],
                                 [dict(id=key, qty=n) for key, n in expected.items()])
            self.assertIsNone(next(accepted, None))

    def test_receipts_and_shipments_after_uint32_calendar(self):
        cfg = dict(presets()[0], target=1, defect_pct=0,
                   ops=dict(shift=1, rest=604800, stops=[dict(id="s1", at=0, duration=7200)]))
        p = Plant(cfg)
        p.advance(2**32 + 1)
        self.assertEqual((p.tick, p.good), (2**32 + 1, 0))
        p.receive(0, 90000000)
        for _ in range(20):
            p.receive(0, 1)
        p.advance(10**10)
        self.assertEqual(p.shipped, 1)
        report = p.lot_report()
        self.assertEqual(report["lots"][1]["received_at"], 2**32 + 1)
        self.assertEqual(report["lots"][1]["qty"], 90000000)
        self.assertEqual(report["shipments"][0]["tick"], p.tick)
        self.assertGreater(p.tick, 2**32)

    def test_large_receipts_stream_independently_of_shipment_iteration(self):
        cfg = dict(presets()[0], target=500, defect_pct=50, ops=dict(pickup=45))
        cfg["materials"][0].update(stock=0, per_unit=2)
        cfg["materials"][1].update(stock=1500)
        p = Plant(cfg)
        for _ in range(1000):
            p.receive(0, 3)
        p.advance(100000)
        self.assertEqual(p.shipped, 500)
        expected = p.lot_report()
        for order in (("lots", "shipments"), ("shipments", "lots")):
            result = p.lot_report(stream=True)
            for name in order:
                self.assertIs(iter(result[name]), result[name])
                result[name] = list(result[name])
            self.assertEqual(json.dumps(result), json.dumps(expected))
