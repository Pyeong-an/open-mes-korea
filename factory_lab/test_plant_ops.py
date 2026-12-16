"""Invariant checks for the optional shop-floor rules."""

import random
import unittest

if __package__:
    from .plant import Plant, presets
else:
    from plant import Plant, presets


class OperationsTests(unittest.TestCase):
    def test_departures_and_storage_block_the_last_transfer(self):
        with self.assertRaises(ValueError):
            Plant(dict(presets()[0], ops=dict(warehouse=2)))
        for mode in ("dedicated", "shared", "crossing"):
            for cap in (0, 1, 3):
                for rest in (0, 30):
                    cfg = dict(presets()[0], ops=dict(transport=mode, warehouse=cap,
                                                       pickup=60, shift=70, rest=rest))
                    manual, fast = Plant(cfg), Plant(cfg)
                    fast.advance(5000)
                    self.assertEqual(fast.status, "completed")
                    for _ in range(fast.tick):
                        manual.step()
                        if cap:
                            self.assertLessEqual(manual.good - manual.shipped, cap)
                    self.assertEqual(manual.snapshot(), fast.snapshot())
                    self.assertEqual(manual.lot_report(), fast.lot_report())
                    self.assertTrue(all(t % 60 == 0 for _, t in fast.ops.shipments))
                    if mode == "dedicated" and not rest:
                        self.assertEqual(fast.tick, {0: 240, 1: 1200, 3: 420}[cap])

    def test_first_pass_and_final_yield_after_reinspection(self):
        p = Plant(dict(presets()[0], ops=dict(quality="rework", success_pct=100)))
        self.assertIsNone(p.snapshot()["ops"]["first_yield"])
        p.advance(900)
        stats = p.snapshot()["ops"]
        self.assertEqual((stats["first_yield"], stats["final_yield"]), (95, 100))

    def test_delayed_receipts_and_staff_costs(self):
        for paid in (True, False):
            cfg = presets()[1]
            cfg["materials"][0]["stock"] = 3
            cfg["ops"] = dict(paid=paid)
            manual = Plant(cfg)
            manual.advance(3600)
            self.assertEqual((manual.status, manual.tick), ("waiting", 71))
            manual.operate(dict(kind="wait", seconds=3600))
            manual.receive(0, 25)
            manual.advance(3600)
            planned = Plant(cfg)
            planned.advance(71)
            planned.operate(dict(kind="plan", index=0, delay=3600, qty=25))
            planned.advance(3600)
            planned.advance(3600)
            cfg["ops"]["receipts"] = [dict(index=0, at=3671, qty=25)]
            scheduled = Plant(cfg)
            scheduled.advance(6000)
            for line in (manual, planned, scheduled):
                self.assertEqual((line.status, line.tick, line.shipped), ("completed", 3842, 15))
                self.assertEqual(line.ops.stock_wait, 3600)
                self.assertEqual(line.snapshot()["economics"]["labor"], 25613 if paid else 1613)
                self.assertEqual(manual.lot_report(), line.lot_report())

    def test_rest_freezes_production_and_repair_with_single_crew(self):
        p = Plant(dict(presets()[0], ops=dict(shift=9, rest=3)))
        p.operate(dict(kind="repair", index=1, duration=10))
        p.operate(dict(kind="repair", index=2, duration=6))
        p.advance(9)
        paused = p.snapshot()
        self.assertTrue(paused["ops"]["off"])
        p.advance(3)
        self.assertEqual(p.ops.technician, 9)
        self.assertEqual(paused["transfers"], p.snapshot()["transfers"])
        p.advance(7)
        self.assertEqual(p.ops.down, [0, 10, 16, 0])
        self.assertEqual(p.ops.queued, [0, 0, 10, 0])
        self.assertEqual(p.ops.technician, 16)
        self.assertFalse(p.ops.queue)
        p.advance(400)
        self.assertEqual(p.tick, p.ops.on_time + p.ops.off_time)
        self.assertEqual(p.shipped, 20)

    def test_hold_reinspect_or_scrap_conserves_materials(self):
        for choice, success, discard in (("rework", 100, 0), ("rework", 0, 1), ("scrap", 100, 1)):
            cfg = dict(presets()[0], ops=dict(quality="hold", success_pct=success, rework_cost=400))
            p = Plant(cfg)
            p.advance(600)
            self.assertEqual((p.status, p.ops.hold), ("waiting", 7))
            before = p.snapshot()
            p.advance(600)
            self.assertEqual(p.snapshot(), before)
            self.assertEqual(before["stations"][p.gate]["state"], "hold")
            p.operate(dict(kind="resolve", decision=choice))
            p.advance(600)
            self.assertEqual((p.shipped, p.rejected, p.started), (20, discard, 20 + discard))
            self.assertEqual(p.inspected, p.started)
            self.assertEqual(p.ops.failed, 1)
            self.assertEqual(p.ops.rechecks, int(choice == "rework"))
            self.assertEqual(p.lot_report()["scrap"], [7] if discard else [])
            self.assertEqual(
                p.snapshot()["economics"]["scrap"], discard * cfg["scrap_cost"] + 400 * p.ops.rechecks
            )

    def test_fifo_multiple_receipts_join_one_kit_and_split_shipments(self):
        cfg = dict(presets()[0], ops={})
        cfg["materials"][0].update(stock=11, per_unit=2)
        p = Plant(cfg)
        # Five pieces and half a kit from the first lot, a split sixth kit,
        # a two-component lot entirely consumed by rejected serial #7.
        for n in (1, 2, 28):
            p.receive(0, n)
        p.advance(80)
        p.ship(3)
        p.advance(3600)
        trace = p.lot_report()
        self.assertEqual(trace["scrap"], [7])
        first, second = trace["shipments"]
        self.assertEqual(first["qty"], 3)
        self.assertEqual((second["first"], second["last"]), (4, 21))
        self.assertEqual(
            {r["id"]: r["qty"] for r in second["inputs"]}, {"M1-1": 5, "M1-2": 1, "M1-4": 28, "M2-1": 17}
        )
        self.assertEqual([s["processed"] for s in trace["stations"]], [21, 21, 21, 20])
        self.assertEqual([s["scrap"] for s in trace["stations"]], [0, 0, 1, 0])
        trace["lots"].clear()
        self.assertEqual(len(p.lot_report()["lots"]), 5)

    def test_exclusive_crossings_and_shared_empty_travel(self):
        cfg = dict(presets()[0], target=8, defect_pct=0)
        for spec, (x, y) in zip(cfg["stations"], [(0, 0), (6, 4), (6, 0), (0, 4)]):
            spec.update(x=x, y=y)
        base = Plant(cfg)
        base.advance(3600)
        for mode in ("crossing", "shared"):
            p = Plant(dict(cfg, ops=dict(transport=mode)))
            previous_distance = 0
            for _ in range(1000):
                p.step()
                for i, link in enumerate(p.links):
                    if link.direction:
                        self.assertTrue(p.ops.reserve(i))
                metrics = p.snapshot()
                if mode == "shared":
                    self.assertLessEqual(len(metrics["transfers"]), 1)
                self.assertGreaterEqual(metrics["distance"], previous_distance)
                previous_distance = metrics["distance"]
                if p.status == "completed":
                    break
            self.assertEqual(p.shipped, 8)
            self.assertEqual(p.ops.trips, 40)
            self.assertGreater(p.tick, base.tick)
            self.assertEqual(bool(p.ops.deadhead), mode == "shared")

    def test_merged_advances_match_second_steps(self):
        rng = random.Random(109)
        for _ in range(24):
            cfg = rng.choice(presets())
            cfg["ops"] = dict(
                quality="rework",
                transport=rng.choice(["dedicated", "crossing", "shared"]),
                shift=rng.randint(10, 50),
                rest=rng.randrange(20),
                pm_every=rng.randint(2, 8),
                pm_time=5,
                stops=[dict(id="s2", at=rng.randrange(70), duration=19)],
            )
            cfg.update(target=8, defect_pct=30)
            for m in cfg["materials"]:
                m["stock"] = 1000
            line, fast = Plant(cfg), Plant(cfg)
            fast.advance(3600)
            for _ in range(3600):
                if line.status != "running":
                    break
                line.step()
            self.assertEqual(line.snapshot(), fast.snapshot())
            self.assertEqual(line.lot_report(), fast.lot_report())
            self.assertGreater(line.ops.preventive, 0)
            self.assertEqual(line.shipped, 8)

    def test_invalid_requests_do_not_modify_state(self):
        cfg = presets()[0]
        for ops in (
            False,
            dict(paid=1),
            dict(shift=False),
            dict(quality="unknown"),
            dict(rest=-1),
            dict(receipts=[dict(index=0, at=1, qty=100000000)]),
            dict(stops=[dict(id="gone", at=1, duration=1)]),
            dict(transport=["shared"]),
        ):
            with self.assertRaises(ValueError):
                Plant(dict(cfg, ops=ops))
        p = Plant(dict(cfg, ops={}))
        before = p.snapshot()
        for cmd in (
            dict(kind="resolve", decision="scrap"),
            dict(kind="repair", index=-1, duration=1),
            dict(kind="wait", seconds=2),
            dict(kind="plan", index=0, delay=1, qty=-3),
        ):
            with self.assertRaises(ValueError):
                p.operate(cmd)
        self.assertEqual(p.snapshot(), before)
