"""Verify work avoided by the planner without relying on machine-specific timings."""

from itertools import permutations
import unittest
from unittest.mock import patch

import planner
from plant import KINDS, Plant, presets


class PriorityReuseTests(unittest.TestCase):
    def test_nonoverlapping_orders_do_not_replay_720_identical_dispatches(self):
        rows = [
            dict(config=presets()[i % 3], quantity=1, release=i * 1000, due=10000)
            for i in range(6)
        ]
        with patch.object(planner, "_dispatch", wraps=planner._dispatch) as dispatch:
            result = planner.execute(dict(action="schedule", orders=rows))
        self.assertEqual(result["candidates"], 721)
        self.assertEqual(result["baseline"], result["optimized"])
        self.assertIsNone(result["priority"])
        self.assertLessEqual(dispatch.call_count, 4)

    def test_same_first_winning_priority_as_independent_exhaustive_search(self):
        rows = []
        for i in range(6):
            config = presets()[i % 3]
            if i % 2:
                config["ops"] = dict(
                    shift=27, rest=7, stops=[dict(at=17, id="s2", duration=15)]
                )
            rows.append(
                dict(config=config, quantity=2 + i, due=400 - i * 25, release=i % 2)
            )
        capacity = {kind: 2 if kind == "feed" else 1 for kind in KINDS}
        command = dict(
            action="schedule", orders=rows, capacity=capacity, setup=12, workers=2
        )
        actual = planner.execute(command)
        budget = dict(camera=100, work=30000, periods=10000)
        orders = [planner._read_order(row, budget) for row in rows]
        resources = orders, capacity, 12, 2, planner._outages(orders)
        best = planner._dispatch(*resources)
        chosen = None
        for priority in permutations(range(len(rows))):
            score = planner._dispatch(*resources, priority)
            if score < best:
                best, chosen = score, priority
        self.assertIsNotNone(chosen)
        self.assertEqual(actual["priority"], list(chosen))
        self.assertEqual(
            actual["optimized"], planner._dispatch(*resources, chosen, report=True)
        )


class LayoutReuseTests(unittest.TestCase):
    def test_identical_quality_patterns_run_each_layout_once_per_request(self):
        config = dict(presets()[0], defect_pct=0)
        command = dict(action="compare", config=config, runs=1000, due=175)
        with patch.object(planner, "Plant", wraps=Plant) as create:
            first = planner.execute(command)
            self.assertEqual(create.call_count, 2)
            config["materials"][0]["stock"] = 0
            second = planner.execute(command)
        self.assertEqual(first["paired"], 1000)
        self.assertEqual(second["samples"], [[None, None]] * 1000)

    def test_all_samples_match_separate_plant_runs(self):
        # Multiple layouts can differ in passage times and shift boundaries
        # even though both encounter identical quality decisions.
        for quality in ("hold", "scrap", "rework"):
            config = dict(
                presets()[0],
                target=6,
                defect_pct=32,
                ops=dict(
                    quality=quality,
                    success_pct=50,
                    shift=40,
                    rest=9,
                    parallel={"s2": 2},
                ),
            )
            command = dict(action="compare", config=config, runs=30, seed=100, due=170)
            result = planner.execute(command)
            straight = dict(
                config,
                stations=[
                    dict(s, x=x, y=3) for s, x in zip(config["stations"], [1, 3, 6, 8])
                ],
            )
            for sample, pair in enumerate(result["samples"], 100):
                for design, expected in zip((config, straight), pair):
                    plant = Plant(dict(design, seed=sample))
                    plant.advance(result["limit"])
                    finish = plant.tick if plant.status == "completed" else None
                    self.assertEqual(finish, expected, (quality, sample))
