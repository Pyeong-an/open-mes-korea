"""Schedule feasibility, robustness to poor inputs and paired simulation tests."""

import json
import random
import unittest
from copy import deepcopy

from planner import execute, inspect_gecad
from plant import Plant, presets


def order(recipe=0, quantity=1, due=500, release=0):
    return dict(config=presets()[recipe], quantity=quantity, due=due, release=release)


def schedule(orders, **options):
    return execute(dict(action="schedule", orders=orders, **options))


class ScheduleTests(unittest.TestCase):
    def assert_feasible(self, result, jobs):
        def score(name):
            plan = result[name]
            return plan["late"], plan["tardiness"], plan["makespan"], plan["setup"]

        self.assertLessEqual(score("optimized"), score("baseline"))
        for key in ("baseline", "optimized"):
            plan = result[key]
            stations = {}
            staff = [0] * result["workers"]
            ready = [job["release"] for job in jobs]
            sequence = [0] * len(jobs)
            changeover = 0
            for step in plan["timeline"]:
                i = step["order"]
                cfg = jobs[i]["config"]
                spec = cfg["stations"][sequence[i]]
                machine = (step["kind"], step["slot"])
                family = (cfg["product"], cfg["name"])
                free, previous = stations.get(machine, (0, None))
                self.assertGreaterEqual(step["start"], free)
                self.assertLess(step["slot"], result["capacity"][spec["kind"]])
                self.assertGreaterEqual(step["start"], step["ready"])
                self.assertGreater(step["ready"], ready[i])
                self.assertEqual(step["kind"], spec["kind"])
                self.assertEqual(step["step"], sequence[i])
                if staff:
                    worker = step["worker"]
                    self.assertIn(worker, range(len(staff)))
                    self.assertGreaterEqual(step["start"], staff[worker])
                    staff[worker] = step["end"]
                else:
                    self.assertIsNone(step["worker"])
                change = result["changeover"] if previous and previous != family else 0
                changeover += change
                self.assertEqual(step["processing"] - step["start"], change)
                self.assertEqual(
                    step["end"] - step["processing"],
                    jobs[i]["quantity"] * spec["cycle"],
                )
                stations[machine] = step["end"], family
                ready[i] = step["end"]
                sequence[i] += 1
            self.assertEqual(changeover, plan["setup"])
            self.assertEqual(len(plan["jobs"]), len(jobs))
            for i, job in enumerate(plan["jobs"]):
                self.assertEqual(sequence[i], len(jobs[i]["config"]["stations"]))
                self.assertGreater(job["completion"], ready[i])
                self.assertEqual(
                    job["delay"], max(0, job["completion"] - jobs[i]["due"])
                )
            self.assertEqual(
                plan["late"], sum(row["delay"] > 0 for row in plan["jobs"])
            )
            self.assertEqual(
                plan["tardiness"], sum(row["delay"] for row in plan["jobs"])
            )
            self.assertEqual(
                plan["makespan"], max(row["completion"] for row in plan["jobs"])
            )

    def test_default_demo_improves_without_mutation(self):
        jobs = [
            order(0, 20, 600),
            order(1, 10, 460),
            order(2, 5, 160),
            order(0, 8, 290),
        ]
        original = deepcopy(jobs)
        plan = schedule(jobs, setup=15)
        self.assertEqual(jobs, original)
        self.assertEqual(plan["candidates"], 25)
        self.assertEqual(plan["baseline"]["tardiness"], 209)
        self.assertEqual(plan["baseline"]["late"], 2)
        self.assertEqual(plan["optimized"]["late"], 0)
        self.assertEqual(plan["optimized"]["makespan"], 556)
        self.assert_feasible(plan, jobs)
        self.assertEqual(plan, json.loads(json.dumps(plan, allow_nan=False)))

    def test_two_parallel_machines_run_different_orders_at_once(self):
        jobs = [order(0, 10), order(0, 10)]
        plan = schedule(jobs, capacity={"feed": 2}, setup=45)
        self.assert_feasible(plan, jobs)
        first, second = plan["optimized"]["timeline"][:2]
        self.assertEqual(first["start"], second["start"])
        self.assertNotEqual(first["slot"], second["slot"])
        self.assertEqual(plan["optimized"]["setup"], 0)

    def test_one_worker_prevents_parallel_work_even_on_two_machines(self):
        jobs = [order(0, 10), order(0, 10)]
        for count in (1, 2):
            plan = schedule(jobs, capacity={"feed": 2}, workers=count)
            self.assert_feasible(plan, jobs)
            for name in ("baseline", "optimized"):
                first, second = plan[name]["timeline"][:2]
                self.assertEqual(first["worker"], 0)
                if count == 1:
                    self.assertEqual(second["start"], first["end"])
                    self.assertEqual(second["worker"], 0)
                else:
                    self.assertEqual(second["start"], first["start"])
                    self.assertEqual(second["worker"], 1)

    def test_staffing_demo_includes_changeovers_and_cross_machine_assignments(self):
        jobs = [
            order(0, 20, 600),
            order(1, 10, 460),
            order(2, 5, 160),
            order(0, 8, 290),
        ]
        for count, late, delay, finish in (
            (1, 3, 753, 954),
            (2, 2, 92, 594),
            (3, 1, 6, 556),
            (4, 0, 0, 556),
            (15, 0, 0, 556),
        ):
            plan = schedule(jobs, setup=15, workers=count)
            self.assertEqual(plan["workers"], count)
            self.assert_feasible(plan, jobs)
            best = plan["optimized"]
            self.assertEqual(best["late"], late)
            self.assertEqual(best["tardiness"], delay)
            self.assertEqual(best["makespan"], finish)
        self.assertEqual(schedule(jobs), schedule(jobs, workers=0))

    def test_one_step_physical_travel_setup_and_release(self):
        jobs = [order(0, 2, 18, 0), order(1, 1, 30, 3)]
        for row in jobs:
            s = row["config"]["stations"][0]
            s.update(x=0, y=3, cycle=4)
            row["config"]["stations"] = [s]
        plan = schedule(jobs, setup=7)
        self.assert_feasible(plan, jobs)
        # One inbound second + 8 processing seconds + 10 outbound seconds.
        self.assertEqual([o["completion"] for o in plan["baseline"]["jobs"]], [19, 30])
        self.assertEqual([o["delay"] for o in plan["baseline"]["jobs"]], [1, 0])

    def test_randomized_priorities_releases_and_capacities(self):
        rng = random.Random(12)
        for count in (1, 3, 5, 6, 7, 12, 15):
            jobs = [
                order(
                    rng.randrange(3),
                    rng.randint(2, 30),
                    rng.randint(30, 900),
                    rng.randrange(100),
                )
                for _ in range(count)
            ]
            capacity = {"press": 3, "feed": 2, "pack": 2}
            options = dict(setup=21, capacity=capacity, workers=count % 4)
            plan = schedule(jobs, **options)
            self.assert_feasible(plan, jobs)
            self.assertLessEqual(plan["candidates"], 721)
            self.assertEqual(plan, schedule(jobs, **options))

    def test_invalid_orders_rejected(self):
        for command in (
            None,
            [],
            {},
            dict(action="schedule", orders=[None]),
            dict(action="schedule", orders=[order()] * 16),
            dict(action="schedule", orders=[order()], setup=False),
            dict(action="schedule", orders=[order()], workers=True),
            dict(action="schedule", orders=[order()], workers=1.5),
            dict(action="schedule", orders=[order()], workers=-1),
            dict(action="schedule", orders=[order()], workers=16),
            dict(action="schedule", orders=[order()], capacity={"feed": 0}),
            dict(action="schedule", orders=[order()], capacity={"unknown": 1}),
            dict(action="schedule", orders=[order(quantity=1.5)]),
            dict(action="schedule", orders=[order(due=-1)]),
        ):
            with self.assertRaises(ValueError):
                execute(command)

    def test_public_schedule_references_are_not_relabelled(self):
        source = dict(
            machines=[dict(id="M1", task_modes=["A"])],
            task_modes=[dict(id="A", power=[1]), dict(id="B", power=[2])],
            tasks=[dict(id="Heating", task_modes=["A", "B"])],
            products=[{}],
            product_requests=[dict(product="X  Y", amount=1)],
        )
        rows = [dict(task="Heating", task_mode=k) for k in "ABC"]
        rows[0]["product_finished"] = "X Y"
        result = inspect_gecad(
            source,
            dict(
                cell_schedules=[dict(machines=[dict(machine="M1", assignments=rows)])]
            ),
        )
        self.assertEqual(result["count_delta"], {"X Y": 1, "X  Y": -1})
        self.assertEqual(result["literal_matches"], 1)
        self.assertEqual(result["modes_absent_from_input"], {"C": 1})
        self.assertEqual(result["machine_or_task_mismatches"], 1)


class LayoutTests(unittest.TestCase):
    def test_paired_scenario_matches_regular_plant(self):
        config = presets()[0]
        command = dict(action="compare", config=config, seed=0, runs=1000, due=175)
        expected = deepcopy(command)
        result = execute(command)
        self.assertEqual(command, expected)
        self.assertEqual(result["runs"], result["paired"])
        self.assertEqual(
            (result["current"]["median"], result["straight"]["median"]), (190, 146)
        )
        self.assertEqual(
            (result["current"]["p95"], result["straight"]["p95"]), (210, 164)
        )
        self.assertEqual(result["straight"]["on_time"], 994)
        self.assertEqual(result["samples"][78], [190, 146])
        for seed in (1, 24, 999):
            ref = Plant(dict(config, seed=seed))
            ref.advance(3600)
            self.assertEqual(result["samples"][seed][0], ref.tick)

    def test_incomplete_runs_are_neither_fast_nor_on_time(self):
        config = presets()[0]
        config["materials"][0]["stock"] = 0
        result = execute(dict(action="compare", config=config, runs=10, due=1000))
        self.assertEqual(result["samples"], [[None, None]] * 10)
        self.assertEqual(result["paired"], 0)
        self.assertIsNone(result["savings"])
        self.assertIsNone(result["current"]["p95"])
        self.assertEqual(result["current"]["on_time_pct"], 0)
        self.assertEqual(result["straight"]["incomplete"], 10)

    def test_calendar_and_manual_hold_respected_without_changing_horizon(self):
        config = presets()[0]
        config["ops"] = dict(shift=30, rest=10)
        command = dict(action="compare", config=config, runs=2, due=220, seed=78)
        result = execute(command)
        self.assertEqual(result["samples"][0], [250, 186])
        self.assertEqual(result["limit"], execute(dict(command, runs=10))["limit"])
        config["ops"]["quality"] = "hold"
        self.assertEqual(execute(command)["samples"][0], [None, None])

    def test_invalid_or_unbounded_requests(self):
        config = presets()[0]
        for extra in (
            dict(runs=True),
            dict(runs=0),
            dict(runs=1001),
            dict(seed=2**31 - 1),
            dict(config=dict(config, target=10000)),
        ):
            cmd = dict(action="compare", config=config, due=50)
            with self.assertRaises(ValueError):
                execute({**cmd, **extra})
