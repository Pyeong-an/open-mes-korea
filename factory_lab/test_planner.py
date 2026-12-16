"""Schedule feasibility, robustness to poor inputs and paired simulation tests."""

import json
import random
import unittest
from copy import deepcopy

from planner import _Calendar, execute, inspect_gecad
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
        references = []
        for row in jobs:
            ref = Plant(dict(row["config"], target=row["quantity"]))
            ref.advance(100000)
            references.append(ref)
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
                self.assertEqual(step["change"], change)
                self.assertGreaterEqual(step["processing"] - step["start"], change)
                self.assertEqual(
                    step["end"] - step["start"],
                    change + step["work"] + step["interrupted"] + step["preventive"],
                )
                self.assertEqual(step["work"], references[i].busy[sequence[i]])
                stations[machine] = step["end"], family
                ready[i] = step["end"]
                sequence[i] += 1
            self.assertEqual(changeover, plan["setup"])
            self.assertEqual(len(plan["jobs"]), len(jobs))
            for i, job in enumerate(plan["jobs"]):
                if job["reason"]:
                    self.assertIsNone(job["delay"])
                    self.assertIsNone(job["completion"])
                    self.assertEqual(sequence[i], 0)
                    continue
                self.assertEqual(sequence[i], len(jobs[i]["config"]["stations"]))
                self.assertEqual(job["trial"]["started"], references[i].started)
                self.assertGreaterEqual(
                    job["completion"], references[i].tick + job["release"]
                )
                self.assertGreater(job["completion"], ready[i])
                self.assertEqual(
                    job["delay"], max(0, job["completion"] - jobs[i]["due"])
                )
            self.assertEqual(
                plan["late"], sum(bool(row["delay"]) for row in plan["jobs"])
            )
            self.assertEqual(
                plan["tardiness"], sum(row["delay"] or 0 for row in plan["jobs"])
            )
            self.assertEqual(
                plan["makespan"],
                max(
                    (row["completion"] for row in plan["jobs"] if not row["reason"]),
                    default=None,
                ),
            )

    def test_bearing_receipt_changes_dedicated_and_shared_due_dates(self):
        for at, done, late in ((71, 242, 0), (3671, 3842, 1)):
            row = order(1, 15, due=900)
            row["config"]["materials"][0]["stock"] = 3
            row["config"]["ops"] = dict(receipts=[dict(at=at, index=0, qty=25)])
            original = deepcopy(row)
            solo = schedule([row])
            self.assertEqual(solo["mode"], "line")
            self.assertEqual(solo["baseline"], solo["optimized"])
            result = solo["optimized"]
            self.assertEqual(result["makespan"], done)
            self.assertEqual(result["late"], late)
            self.assertEqual(result["jobs"][0]["trial"]["stock_wait"], at - 71)
            self.assertEqual(result["jobs"][0]["delay"], max(0, done - 900))
            jobs = [row, order()]
            both = schedule(jobs, workers=2)
            self.assertEqual(both["mode"], "batch")
            self.assert_feasible(both, jobs)
            for key in ("baseline", "optimized"):
                plan = both[key]
                self.assertEqual(plan["late"], late)
                self.assertEqual(plan["jobs"][0]["completion"], at + 526)
                self.assertEqual(plan["jobs"][0]["material_ready"], at)
                self.assertEqual(plan["jobs"][0]["trial"]["started"], 16)
            self.assertEqual(row, original)

    def test_unconfirmed_orders_never_promise_delivery_or_consume_shared_slots(self):
        stock, held, scrap_short, available = (
            order(),
            order(0, 20),
            order(0, 20),
            order(),
        )
        stock["config"]["materials"][0]["stock"] = 0
        held["config"]["ops"] = dict(quality="hold")
        scrap_short["config"]["ops"] = {}
        scrap_short["config"]["materials"][0]["stock"] = 20
        for job, reason in (
            (stock, "stock"),
            (held, "inspection"),
            (scrap_short, "stock"),
        ):
            plan = schedule([job])["optimized"]
            self.assertEqual(plan["jobs"][0]["reason"], reason)
            self.assertIsNone(plan["jobs"][0]["completion"])
            self.assertIsNone(plan["jobs"][0]["delay"])
            self.assertIsNone(plan["makespan"])
            self.assertEqual(plan["unconfirmed"], 1)
        jobs = [stock, held, scrap_short, available]
        plan = schedule(jobs, workers=1)
        self.assert_feasible(plan, jobs)
        self.assertEqual(plan["optimized"]["unconfirmed"], 3)
        self.assertEqual(
            plan["optimized"]["makespan"],
            schedule([available], workers=1)["optimized"]["makespan"],
        )

    def test_default_batch_must_have_materials_for_seeded_replacements(self):
        row = order(0, 20)
        row["config"]["materials"][0]["stock"] = 20
        for workers in (0, 1):
            job = schedule([row], workers=workers)["optimized"]["jobs"][0]
            self.assertEqual(job["reason"], "stock")
            self.assertIsNone(job["completion"])
        row["config"]["materials"][0]["stock"] += 1
        self.assertIsNone(schedule([row], workers=1)["optimized"]["jobs"][0]["reason"])

    def test_default_batch_spends_time_on_replacement_before_due_date(self):
        row = order(0, 1, 350)
        cfg = row["config"]
        cfg.update(
            seed=1,
            defect_pct=50,
            target=1,
            stations=[dict(cfg["stations"][2], x=1, y=3, cycle=300)],
        )
        plan = schedule([row], workers=1)
        self.assert_feasible(plan, [row])
        for name in ("baseline", "optimized"):
            result = plan[name]
            self.assertEqual(result["timeline"][0]["work"], 600)
            self.assertEqual(result["jobs"][0]["trial"]["rejected"], 1)
            self.assertEqual(
                (result["makespan"], result["late"], result["tardiness"]), (613, 1, 263)
            )
        cfg["ops"] = {}
        self.assertEqual(plan, schedule([row], workers=1))

    def test_replacement_increases_work_only_through_the_inspection_gate(self):
        job = order(0, 20)
        plan = schedule([job], workers=1)
        self.assertEqual(
            [s["work"] for s in plan["optimized"]["timeline"]], [63, 105, 63, 80]
        )

    def test_repeated_repairs_use_largest_multiplicity_across_designs(self):
        stop = dict(at=0, id="s1", duration=40)
        for counts in ((2,), (1, 2), (2, 2), (2, 3, 1)):
            jobs = [order() for _ in counts]
            for row, n in zip(jobs, counts):
                row["config"]["ops"] = dict(stops=[stop] * n)
            plan = schedule(jobs, workers=1)
            self.assert_feasible(plan, jobs)
            for key in ("baseline", "optimized"):
                self.assertEqual(plan[key]["timeline"][0]["start"], 40 * max(counts))
                self.assertEqual(
                    [o["trial"]["service"] for o in plan[key]["jobs"]],
                    [40 * n for n in counts],
                )

    def test_repair_window_blocks_any_product_on_affected_slot(self):
        failing, other = order(), order()
        failing["config"]["ops"] = dict(
            stops=[
                dict(at=0, id="s1", duration=30),
                dict(at=0, id="s2", duration=20),
            ]
        )
        jobs = [failing, other]
        one = schedule(jobs, workers=2)
        self.assert_feasible(one, jobs)
        for plan in (one["baseline"], one["optimized"]):
            self.assertEqual(plan["timeline"][0]["start"], 30)
            self.assertEqual(
                min(t["start"] for t in plan["timeline"] if t["kind"] == "press"), 50
            )
        two = schedule(jobs, capacity={"feed": 2}, workers=2)
        self.assertEqual(two["baseline"]["timeline"][0]["slot"], 1)
        self.assertEqual(two["baseline"]["timeline"][0]["start"], 2)

    def test_shift_changeover_maintenance_and_outbound_clock(self):
        row = order(0, 4, release=10)
        row["config"]["ops"] = dict(shift=9, rest=3, pm_every=2, pm_time=4, pickup=20)
        jobs = [row, order(1, 2)]
        plan = schedule(jobs, setup=15, workers=1)
        self.assert_feasible(plan, jobs)
        for name in ("baseline", "optimized"):
            first = [s for s in plan[name]["timeline"] if s["order"] == 0]
            self.assertTrue(all(s["preventive"] == 8 for s in first))
            self.assertTrue(all((s["start"] - 10) % 12 < 9 for s in first))
            self.assertTrue(all(s["interrupted"] > 0 for s in first))
            self.assertEqual((plan[name]["jobs"][0]["completion"] - 10) % 20, 0)

    def test_calendar_jumps_match_seconds_including_overlapping_days_off(self):
        rng = random.Random(33)
        breaks = [(13, 4), (37, 29), (105, 92)]
        for _ in range(200):
            c = _Calendar(1, rng.randint(1, 20), rng.randint(0, 10))
            start = rng.randint(1, 80)
            work = rng.randint(0, 40)
            tick, remaining = start, work
            while True:
                if (tick - 1) % (c.shift + c.rest) < c.shift and not any(
                    a <= tick < b for b, a in breaks
                ):
                    if not remaining:
                        break
                    remaining -= 1
                tick += 1
                if work and not remaining:
                    break
            self.assertEqual(c.finish(start, work, breaks), tick)

    def test_shared_press_outage_changes_the_selected_priority(self):
        jobs = [
            order(0, 20, 600),
            order(1, 10, 460),
            order(2, 5, 160),
            order(0, 8, 290),
        ]
        original = schedule(jobs, setup=15)
        jobs[0]["config"]["ops"] = dict(stops=[dict(at=40, id="s2", duration=300)])
        revised = schedule(jobs, setup=15)
        self.assert_feasible(revised, jobs)
        self.assertNotEqual(original["priority"], revised["priority"])
        self.assertEqual(revised["baseline"]["late"], 4)
        self.assertEqual(revised["optimized"]["late"], 3)
        for step in revised["optimized"]["timeline"]:
            if step["kind"] == "press":
                self.assertTrue(step["end"] <= 40 or step["start"] >= 340)

    def test_single_order_replays_parallel_equipment_and_individual_outage(self):
        row = order(1, 15, 900, 17)
        row["config"]["stations"][2]["cycle"] = 24
        row["config"]["ops"] = dict(
            parallel={"s3": 3},
            shift=49,
            rest=9,
            pm_every=3,
            pm_time=4,
            stops=[dict(at=0, id="s3", lane=2, duration=120)],
        )
        plant = Plant(row["config"])
        plant.advance(6000)
        solo = schedule([row])["optimized"]["jobs"][0]
        self.assertEqual(solo["completion"], 17 + plant.tick)
        self.assertEqual(solo["trial"]["service"], plant.ops.technician)
        self.assertEqual(solo["trial"]["failures"], 1)
        self.assertGreater(solo["trial"]["preventive"], 0)
        with self.assertRaises(ValueError):
            schedule([row, order()])
        jobs = [row, order()]
        self.assert_feasible(schedule(jobs, capacity={"assemble": 2}), jobs)

    def test_trial_budget_and_horizon_do_not_invent_a_due_date(self):
        row = order(0, 20)
        row["config"]["ops"] = dict(
            shift=1, rest=1, receipts=[dict(at=500000, index=0, qty=20)]
        )
        row["config"]["materials"][0]["stock"] = 0
        self.assertEqual(schedule([row])["optimized"]["jobs"][0]["reason"], "limit")
        row["quantity"] = 10000
        with self.assertRaises(ValueError):
            schedule([row])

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
        self.assertEqual(plan["baseline"]["tardiness"], 250)
        self.assertEqual(plan["baseline"]["late"], 2)
        self.assertEqual(plan["baseline"]["makespan"], 603)
        self.assertEqual(plan["optimized"]["late"], 1)
        self.assertEqual(plan["optimized"]["tardiness"], 23)
        self.assertEqual(plan["optimized"]["makespan"], 590)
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
            (1, 3, 856, 1003),
            (2, 2, 130, 565),
            (3, 2, 40, 590),
            (4, 1, 23, 590),
            (15, 1, 23, 590),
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
        # The dedicated shuttle must return for the second product.
        self.assertEqual([o["completion"] for o in plan["baseline"]["jobs"]], [35, 30])
        self.assertEqual([o["delay"] for o in plan["baseline"]["jobs"]], [17, 0])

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
