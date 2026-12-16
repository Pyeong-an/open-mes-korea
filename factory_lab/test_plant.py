"""Layout, inventory, transport and KRW accounting invariants."""

import json
import unittest
from copy import deepcopy

if __package__:
    from .plant import Plant, presets
else:
    from plant import Plant, presets


class PlantTests(unittest.TestCase):
    def advance(self, plant, limit=2000):
        for _ in range(limit):
            if plant.status != "running":
                return plant.snapshot()
            plant.step()
        self.fail("plant did not finish or request stock before the time limit")

    def test_presets_conserve_every_material_and_piece_at_every_tick(self):
        for cfg in presets():
            plant = Plant(cfg)
            for _ in range(1000):
                s = plant.snapshot()
                self.assertEqual(s["started"], s["rejected"] + s["wip"] + s["good"])
                self.assertEqual(s["finished"] + s["shipped"], s["good"])
                self.assertLessEqual(s["started"] - s["rejected"], s["target"])
                count = 0
                for spec, m in zip(cfg["materials"], s["materials"]):
                    self.assertEqual(m["used"], s["started"] * m["per_unit"])
                    self.assertEqual(spec["stock"] + m["received"], m["stock"] + m["used"])
                for i, machine in enumerate(s["stations"]):
                    incoming = sum(t["qty"] for t in s["transfers"] if t["dest"] == i)
                    self.assertLessEqual(machine["queue"] + incoming, machine["buffer"])
                    count += machine["queue"] + int(machine["state"] in ("busy", "blocked"))
                self.assertEqual(s["wip"], count + sum(t["qty"] for t in s["transfers"]))
                if plant.status != "running":
                    break
                plant.step()
            self.assertEqual(plant.status, "completed")
            self.assertEqual(s["shipped"], cfg["target"])
            self.assertEqual(s["inspected"], s["started"])
            self.assertEqual(s["extra"], s["rejected"])
            self.assertGreater(s["rejected"], 0)
            self.assertEqual(s["wip"], 0)
            self.assertFalse(s["transfers"])
            plant.step()
            self.assertEqual(s, plant.snapshot())

    def test_receipts_resume_after_complete_drain(self):
        cfg = presets()[1]
        cfg.update(target=3, defect_pct=0)
        for material in cfg["materials"]:
            material["stock"] = material["per_unit"]
        plant = Plant(cfg)
        waiting = self.advance(plant)
        self.assertEqual(waiting["status"], "waiting")
        self.assertEqual(waiting["finished"], 1)
        self.assertEqual(waiting["remaining"], 2)
        self.assertEqual([m["needed"] for m in waiting["materials"]], [2, 4, 8])
        self.assertEqual(waiting["economics"]["sales"], 0)
        plant.step()
        self.assertEqual(plant.snapshot(), waiting)
        with self.assertRaises(ValueError):
            plant.ship(2)
        plant.ship(1)
        self.assertEqual(plant.snapshot()["economics"]["sales"], cfg["price"])
        for i, qty in enumerate([2, 4, 7]):
            plant.receive(i, qty)
        self.assertEqual(plant.status, "running")
        s = self.advance(plant)
        self.assertEqual(s["status"], "waiting")
        self.assertEqual([m["needed"] for m in s["materials"]], [0, 0, 1])
        plant.receive(2, 1)
        final = self.advance(plant)
        self.assertEqual(final["shipped"], 3)
        self.assertEqual(final["economics"]["sales"], cfg["price"] * 3)
        self.assertTrue(all(m["stock"] == 0 for m in final["materials"]))
        with self.assertRaises(ValueError):
            plant.ship()
        with self.assertRaises(ValueError):
            plant.receive(0, 1)

    def test_rejected_piece_requires_a_fresh_kit_even_after_initial_target(self):
        cfg = presets()[2]
        cfg.update(seed=1, defect_pct=50, target=1)
        cfg["materials"][0]["stock"] = 0
        plant = Plant(cfg)
        self.assertEqual(plant.status, "waiting")
        plant.receive(0, 1)
        s = self.advance(plant)
        self.assertEqual((s["rejected"], s["good"], s["status"]), (1, 0, "waiting"))
        self.assertEqual(s["materials"][0]["needed"], 1)
        plant.receive(0, 1)
        s = self.advance(plant)
        self.assertEqual((s["started"], s["extra"], s["shipped"]), (2, 1, 1))
        self.assertEqual(s["economics"]["scrap"], cfg["scrap_cost"])
        self.assertEqual(s["economics"]["material"], cfg["materials"][0]["cost"] * 2)

    def test_layout_changes_distance_and_time_but_not_defects(self):
        cfg = presets()[0]
        initial = self.advance(Plant(cfg))
        cfg["stations"][0].update(x=9, y=0)
        detour = self.advance(Plant(cfg))
        self.assertGreater(detour["distance"], initial["distance"])
        self.assertGreater(detour["tick"], initial["tick"])
        self.assertEqual(detour["rejected"], initial["rejected"])
        self.assertLess(detour["economics"]["profit"], initial["economics"]["profit"])

    def test_one_station_travel_time_cost_breakdown_and_zero_sales(self):
        cfg = presets()[2]
        cfg.update(target=1, price=0, defect_pct=0, power_per_kwh=360, labor_per_hour=3600)
        cfg["stations"] = [dict(cfg["stations"][0], x=2, y=3, cycle=10, kw=2)]
        plant = Plant(cfg)
        plant.step()
        transfer, = plant.snapshot()["transfers"]
        self.assertEqual((transfer["source"], transfer["dest"], transfer["qty"]), (-1, 0, 1))
        self.assertEqual((transfer["x"], transfer["y"]), (0, 3))
        s = self.advance(plant)
        # Three seconds inbound, ten cutting, eight outbound. No explicit
        # inspection station, so a single check occurs at the final operation.
        self.assertEqual(s["tick"], 21)
        self.assertEqual(s["inspected"], 1)
        cost = s["economics"]
        self.assertEqual((cost["energy"], cost["labor"]), (2, 21))
        self.assertEqual(cost["total"], cfg["materials"][0]["cost"] + 23)
        self.assertEqual(cost["unit_cost"], cost["total"])
        self.assertEqual(cost["profit"], -cost["total"])
        self.assertEqual(cost["margin_pct"], 0)
        json.dumps(s, allow_nan=False)

    def test_slow_cycle_backpressure_and_intermediate_wip(self):
        cfg = presets()[0]
        cfg.update(target=6, defect_pct=0)
        cfg["stations"][1].update(cycle=40, buffer=1)
        plant = Plant(cfg)
        seen = set()
        for _ in range(500):
            s = plant.snapshot()
            seen.update(m["state"] for m in s["stations"])
            if s["status"] == "completed":
                break
            plant.step()
        self.assertEqual(s["status"], "completed")
        self.assertTrue({"starved", "blocked", "busy", "done"}.issubset(seen))
        self.assertEqual([m["cycles"] for m in s["stations"]], [6] * 4)

    def test_bad_configs_are_rejected_and_inputs_are_copied(self):
        cfg = presets()[0]
        plant = Plant(cfg)
        saved = deepcopy(plant.snapshot())
        plant.snapshot()["events"][0]["message"] = "rewritten"
        for fields in ({"target": True}, {"defect_pct": 51}, {"materials": []},
                       {"product": "!"}, {"stations": [None]}, {"name": "<img>"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                Plant(dict(cfg, **fields))
        for fields in ({"x": -1}, {"y": 6}, {"x": 3, "y": 1}, {"kind": "unknown"},
                       {"buffer": 0}, {"cycle": 1.5}, {"kw": float("nan")}, {"id": "s2"}):
            bad = deepcopy(cfg)
            bad["stations"][0].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                Plant(bad)
        for args in ((0, False), (-1, 1), (0, 0), (0, 100_000_000)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                plant.receive(*args)
        cfg["stations"][0]["cycle"] = 0
        self.assertEqual(plant.snapshot(), saved)
        with self.assertRaises(ValueError):
            Plant(cfg)


if __name__ == "__main__":
    unittest.main()
