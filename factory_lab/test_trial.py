import unittest

from trial import END, IDS, OrderLine, PREVENT, REPAIR, packet, scenario
from wear import KINDS, Machine


class PhysicsTests(unittest.TestCase):
    def test_station_streams_match_until_onset(self):
        for s in IDS:
            for kind in KINDS:
                a, b = Machine(200, s, kind), Machine(200, s, "normal")
                for _ in range((a.onset or 320) - 1):
                    self.assertEqual(a.step(), b.step())
                if kind == "normal":
                    self.assertFalse(a.failed)
                    continue
                rows = [a.step() for _ in range(100)]
                self.assertTrue(a.failed)
                self.assertEqual(len(rows[-1]), 4)
                a.repair()
                a.step()
                self.assertFalse(a.failed)
                self.assertEqual(a.wear, 0)

    def test_idle_reduces_damage(self):
        working, idle = [Machine(302, IDS[1], "slow") for _ in range(2)]
        for _ in range(170):
            working.step()
            idle.step(False)
        self.assertTrue(working.failed)
        self.assertFalse(idle.failed)

    def test_untreated_failure_and_recovery(self):
        line = OrderLine(42, "guide")
        while not line.done:
            line.step()
        self.assertEqual(line.tick, END)
        self.assertTrue(line.summary()["incomplete"])
        self.assertEqual(line.stats["failures"], 1)
        self.assertGreater(line.stats["corrective_s"], 90)
        self.assertGreater(line.stats["blocked_s"], 0)
        self.assertGreater(line.stats["starved_s"], 0)
        line = OrderLine(42, "guide")
        while not line.done:
            if ("PRESS-02", "failed") in line.step():
                line.request("PRESS-02")
        self.assertEqual(line.stats["service_s"], REPAIR)
        self.assertFalse(line.summary()["incomplete"])

    def test_shared_staff_and_input_pairing(self):
        line, ref = OrderLine(15, "pair"), OrderLine(15, "pair")
        for _ in range(55):
            self.assertEqual(line.step(), ref.step())
        expected = {}
        for sid in IDS:
            expected[sid] = line.starts()
            line.request(sid)
            with self.assertRaises(ValueError):
                line.request(sid)
        while line.queue:
            ref.step()
            for sid, status in line.step():
                if status == "repairing":
                    self.assertEqual(expected[sid], line.tick)
        self.assertEqual(line.stats["service_s"], 3 * PREVENT)
        self.assertGreater(line.stats["queue_s"], 0)
        for sid in IDS:
            self.assertEqual(line.machines[sid].drive.rng.getstate(), ref.machines[sid].drive.rng.getstate())

    def test_normal_and_unheralded_and_diagnostics(self):
        self.assertTrue({"normal", "sudden"}.issubset(
            {next(iter(scenario(i, "blind").values())) for i in range(100)}))
        self.assertIsNone(packet(21, (), "quality")[1])
        self.assertEqual(packet(109, (), "quality")[0], 106)
        line = OrderLine(42, "quality")
        while not line.done:
            line.step()
        self.assertEqual(line.stats["failures"], 0)
        self.assertEqual(line.stats["stock_s"], 5)
        self.assertFalse(line.summary()["incomplete"])
