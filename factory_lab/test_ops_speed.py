"""Operation jumps must conserve time, event order, and replayable state."""

import unittest
from unittest.mock import patch

if __package__:
    from .plant import Plant, presets
else:
    from plant import Plant, presets


class CalendarJumpTests(unittest.TestCase):
    def test_year_of_empty_shifts_stops_at_service_and_receipt(self):
        cfg = presets()[0]
        cfg["materials"][0]["stock"] = 0
        year = 31_536_000
        cfg["ops"] = dict(shift=1, rest=1, paid=False, pickup=1,
                          stops=[dict(at=0, id="s1", duration=86400),
                                 dict(at=1, id="s2", duration=10)],
                          receipts=[dict(at=year, index=0, qty=25)])
        p = Plant(cfg)
        jumps = []
        wait = p.ops.wait

        def capture(*args):
            size = wait(*args)
            jumps.append(p.tick)
            self.assertLessEqual(len(jumps), 4)
            return size

        with patch.object(p.ops, "wait", capture):
            p.advance(year)
        self.assertEqual(jumps, [1, 172799, 172819, year])
        self.assertEqual((p.tick, p.started, p.stock[0]), (year, 0, 25))
        self.assertEqual((p.ops.on_time, p.ops.off_time, p.ops.stock_wait),
                         (year // 2, year // 2, year // 2))
        self.assertEqual((p.ops.technician, p.ops.queued[1], p.ops.paid_time), (86410, 86399, 0))
        p.step()
        self.assertEqual((p.started, p.ops.paid_time), (1, 1))

    def test_wait_command_matches_short_steps_including_off_shift_pickup(self):
        cfg = dict(presets()[0], target=2, defect_pct=0)
        cfg["materials"][0]["stock"] = 1
        cfg["ops"] = dict(shift=3, rest=6, pickup=401, warehouse=1,
                          stops=[dict(at=401, id="s1", duration=3)])
        fast, slow = Plant(cfg), Plant(cfg)
        for p in (fast, slow):
            p.advance(600)
            self.assertEqual((p.status, p.good, p.shipped), ("waiting", 1, 0))
            p.operate(dict(kind="repair", index=1, duration=320))
        for seconds in (401 - fast.tick, 1, 599, 850):
            fast.operate(dict(kind="wait", seconds=seconds))
            for _ in range(seconds):
                slow.operate(dict(kind="wait", seconds=1))
            self.assertEqual(fast.snapshot(), slow.snapshot())
            self.assertEqual(fast.lot_report(), slow.lot_report())
        self.assertEqual(fast.ops.shipments, [(1, 401)])
        self.assertTrue(fast.ops.off(401))
        self.assertEqual(fast.ops.technician, 323)

    def test_repairs_and_storage_skip_inactive_cycles_but_keep_shuttle_returns(self):
        for transport in ("dedicated", "shared", "crossing"):
            options = dict(shift=1, rest=1, paid=False, pickup=1500, warehouse=1,
                           transport=transport, parallel={"s2": 2, "s3": 3},
                           stops=[dict(at=0, id="s1", duration=920),
                                  dict(at=873, id="s3", lane=2, duration=32)])
            cfg = dict(presets()[0], target=4, defect_pct=0, ops=options)
            fast, slow = Plant(cfg), Plant(cfg)
            with patch.object(fast.ops, "boundary", wraps=fast.ops.boundary) as boundaries:
                for end in (300, 873, 1801, 1840, 2300, 3000, 4333, 9000):
                    fast.advance(end - fast.tick)
                    while slow.tick < end and slow.status == "running":
                        slow.step()
                    self.assertEqual(fast.snapshot(), slow.snapshot())
                    self.assertEqual(fast.lot_report(), slow.lot_report())
                    self.assertEqual(fast.seeded.getstate(), slow.seeded.getstate())
                    self.assertEqual([vars(link) for link in fast.links],
                                     [vars(link) for link in slow.links])
                self.assertLess(boundaries.call_count, 1000)
            self.assertEqual((fast.shipped, fast.tick, fast.ops.technician), (4, 7500, 952))
            self.assertEqual((fast.ops.paid_time, fast.ops.stock_wait), (3750, 0))

    def test_simultaneous_repair_receipt_and_new_stop_at_shift_end(self):
        cfg = dict(presets()[0], target=5, defect_pct=25)
        cfg["materials"][0]["stock"] = 0
        cfg["ops"] = dict(shift=2, rest=3, parallel={"s1": 2, "s3": 2}, quality="rework",
                          pm_every=2, pm_time=5, transport="shared",
                          stops=[dict(at=0, id="s1", lane=2, duration=42),
                                 dict(at=102, id="s1", lane=1, duration=12)],
                          receipts=[dict(at=102, index=0, qty=100)])
        fast, slow = Plant(cfg), Plant(cfg)
        for seconds in (1, 100, 1, 3, 97, 3600):
            fast.advance(seconds)
            for _ in range(seconds):
                if slow.status != "running":
                    break
                slow.step()
            self.assertEqual(fast.snapshot(), slow.snapshot())
            self.assertEqual(fast.lot_report(), slow.lot_report())
            self.assertEqual(fast.ops.reinspect_rng.getstate(), slow.ops.reinspect_rng.getstate())
        self.assertEqual(fast.shipped, 5)
