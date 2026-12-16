"""Keep synthetic health inference causal, bounded and independent of hidden wear labels."""

import csv
import hashlib
import json
import math
import unittest
from collections import Counter
from unittest.mock import patch

from engine import STATIONS, _Monitor
from evaluate_health import DETECTORS, ROOT, Trial, classify, interval, paired
from health import HORIZON, UNITS, VERSION, WINDOW, Health, _gate
from health_config import BLOCK_SECONDS, KINDS, SPLITS, blocks, cases
from health_model import PROFILES
from train_health import Baselines, METHODS, fit, training_rows
from wear import Machine


PRESS = "PRESS-02"
NORMAL = STATIONS[PRESS][1]


def stream(kind, seed=820):
    machine = Machine(seed, PRESS, kind)
    while not machine.failed:
        row = machine.step()
        if not machine.failed:
            yield row


def replay(rows, offset=0):
    detector = Health(PRESS)
    return [detector.observe(tick, row) for tick, row in enumerate(rows, 1 + offset)]


class SignalTests(unittest.TestCase):
    def test_causal_prefix_does_not_depend_on_future_length_or_wall_clock(self):
        rows = list(stream("slow"))
        prefix = rows[:-14]
        measured = replay(prefix)
        self.assertTrue(any(x["anomaly"] for x in measured))
        self.assertEqual(measured, replay(rows)[:len(prefix)])
        self.assertEqual(measured, replay(prefix + [None] * 200, offset=70_000)[:len(prefix)])
        with self.assertRaises(TypeError):
            Health(PRESS).observe(1, NORMAL, failure=123)

    def test_distinguish_first_deviation_from_high_risk_and_explain(self):
        for kind in KINDS[:-1]:
            with self.subTest(kind=kind):
                rows = list(stream(kind))
                events = replay(rows)
                first = next(i for i, r in enumerate(events) if r["anomaly"])
                high = next(i for i, r in enumerate(events) if r["recommend"])
                self.assertLess(first, high)
                alert = events[high]
                self.assertEqual((alert["model"], alert["risk"], alert["quality"]),
                                 (VERSION, "high", "ok"))
                self.assertEqual(alert["duration_s"], high - first + 1)
                self.assertIn("정상 범위", alert["reason"])
                self.assertIn(alert["driver"], ("vibration", "noise"))
                self.assertNotIn("probability", alert)
                self.assertNotIn("rul", alert)
                # A gap must also clear a previously latched recommendation.
                h = Health(PRESS)
                for t, row in enumerate(rows[:high + 1], 1):
                    h.observe(t, row)
                self.assertFalse(h.observe(high + 3, NORMAL)["recommend"])
                self.assertEqual(h.observe(high + 4, NORMAL)["quality"], "warmup")

    def test_unheralded_stop_does_not_announce_itself(self):
        events = replay(list(stream("sudden")))
        self.assertTrue(events)
        self.assertFalse(any(e["anomaly"] or e["recommend"] for e in events))

    def test_hold_on_sensor_or_clock_fault(self):
        faults = [
            (2, None, UNITS, "missing"), (2, [57.0], UNITS, "missing"),
            (2, [0, 0, 0, None], UNITS, "missing"),
            (2, NORMAL, ("°F", *UNITS[1:]), "unit"),
            (2, NORMAL, None, "unit"), (1, NORMAL, UNITS, "duplicate"),
            (4, NORMAL, UNITS, "gap"), (0, NORMAL, UNITS, "time"),
            (True, NORMAL, UNITS, "time"),
        ]
        for invalid in (math.nan, math.inf, -1e99, "57", True, 800):
            faults.append((2, (invalid, *NORMAL[1:]), UNITS, "range"))
        for tick, row, units, expected in faults:
            with self.subTest(q=expected, tick=tick, row=row):
                detector = Health(PRESS)
                detector.observe(1, NORMAL)
                result = detector.observe(tick, row, units)
                self.assertEqual((result["status"], result["risk"], result["quality"]),
                                 ("hold", "unknown", expected))
                self.assertIsNone(result["score"])
                self.assertFalse(result["recommend"])
                json.dumps(result, allow_nan=False)
        detector = Health(PRESS)
        detector.observe(5, NORMAL)
        self.assertEqual(detector.observe(3, NORMAL)["quality"], "reversed")
        self.assertEqual(detector.observe(5, NORMAL)["quality"], "duplicate")

    def test_stuck_channel_requires_fresh_contiguous_history(self):
        d, source = Health(PRESS), stream("normal")
        for tick in range(1, 7):
            response = d.observe(tick, (56.7, *next(source)[1:]))
        self.assertEqual(response["quality"], "stuck")
        for t in range(7, 7 + WINDOW):
            response = d.observe(t, next(source))
            self.assertEqual(response["quality"], "ok" if t == 6 + WINDOW else "warmup")

    def test_single_spike_logged_only_when_following_point_confirms(self):
        normal = list(zip(range(18), stream("normal")))
        rows = [row for _, row in normal]
        rows[12] = (rows[12][0], 10.0, *rows[12][2:])
        out = replay(rows)
        self.assertFalse(any(r["anomaly"] or r["recommend"] for r in out))
        self.assertEqual([(i, r["spike_tick"]) for i, r in enumerate(out, 1)
                          if "spike_tick" in r], [(14, 13)])

    def test_independent_machines_and_snapshot_roundtrip(self):
        live = {sid: Health(sid) for sid in STATIONS}
        restored = {sid: Health(sid) for sid in STATIONS}
        sources = {sid: Machine(24, sid, "fast" if sid != "PACK-03" else "normal")
                   for sid in STATIONS}
        seen = set()
        for tick in range(1, 128):
            for sid, machine in sources.items():
                row = machine.step()
                if machine.failed:
                    continue
                actual = live[sid].observe(tick, row)
                self.assertEqual(actual, restored[sid].observe(tick, row))
                if actual["recommend"]:
                    seen.add(sid)
                state = json.loads(json.dumps(restored[sid].dump(), allow_nan=False))
                self.assertLessEqual(len(state["rows"]), WINDOW)
                restored[sid] = Health.restore(sid, state)
        self.assertEqual(seen, {"PRESS-02", "FEED-01"})
        with self.assertRaises(ValueError):
            Health.restore(PRESS, live["FEED-01"].dump())
        with self.assertRaises(ValueError):
            Health.restore(PRESS, dict(live[PRESS].dump(), model="incompatible"))
        with self.assertRaises(ValueError):
            Health.restore(PRESS, dict(live[PRESS].dump(), rows=[NORMAL] * (WINDOW + 1)))

    def test_hysteresis_and_reset(self):
        active = False
        statuses = []
        for score in (0.9, 1.1, 0.8, 1.01, 0.5, 0.49, 0.65):
            active = _gate(score, 1, active)
            statuses.append(active)
        self.assertEqual(statuses, [False, True, True, True, True, False, False])
        pre = replay(list(stream("fast")))
        self.assertTrue(pre[-1]["recommend"])
        post = replay(list(stream("fast", seed=832)), offset=len(pre))
        self.assertTrue(all(r["quality"] == "warmup" for r in post[:WINDOW - 1]))
        self.assertEqual(post[WINDOW - 1]["status"], "normal")
        self.assertTrue(any(x["recommend"] for x in post))


class EvaluationTests(unittest.TestCase):
    def test_timing_edges_and_censoring(self):
        for first, result in ((69, "early"), (70, "hit"), (90, "hit"),
                              (91, "late"), (100, "miss"), (101, "miss")):
            self.assertEqual(classify([first], 100)[0], result)
        self.assertEqual(classify([44, 74, 82, 91], 100), ("hit", 26))
        self.assertEqual(classify([73], None), ("censored", None))
        run = Trial((4, PRESS, "normal"))
        for t in range(1, 11):
            run.record(t, t <= 7, True, {k: t in (3, 4, 5, 8) for k in METHODS + DETECTORS})
        self.assertEqual(run.starts["logistic"], [3, 8])
        self.assertEqual(run.normal["logistic"]["running_starts"], 1)
        self.assertEqual(run.normal["logistic"]["running_seconds"], 3)
        self.assertEqual(run.normal["logistic"]["idle_starts"], 1)

    def test_knn_baseline_matches_original(self):
        original, current = _Monitor(PRESS), Baselines(PRESS)
        for row in stream("intermittent"):
            actual = original.observe(row)
            ratio, _, _ = current.step(row)
            self.assertEqual(actual["score"], round(100 * ratio / (1 + ratio), 1))

    def test_training_horizon_censoring_and_small_fit(self):
        with patch("train_health.cases", return_value=[(97, PRESS, "slow")]), \
                patch("train_health.blocks", return_value=[(9, PRESS, "normal")]):
            labels = [y for _, y in training_rows(PROFILES)]
        normal_samples = BLOCK_SECONDS - HORIZON - WINDOW + 1
        self.assertEqual(sum(labels), HORIZON)
        self.assertEqual(labels[-normal_samples:], [0] * normal_samples)
        self.assertEqual(labels[-normal_samples - HORIZON:-normal_samples], [1] * HORIZON)
        bias, w = fit([((-1,), 0), ((1,), 1)])
        self.assertGreater(w, 0)
        self.assertAlmostEqual(bias, 0)

    def test_held_out_runs_reproducible_and_non_overlapping(self):
        used = set()
        for split in SPLITS:
            records = [*blocks(split), *cases(split)]
            seeds = {x[0] for x in records}
            self.assertEqual(len(seeds), len(records))
            self.assertFalse(used.intersection(seeds))
            used.update(seeds)
        self.assertEqual(paired([1, 1, 0], [0, 1, 1])["paired_exact_two_sided_p"], 1)
        self.assertEqual(interval(0, 120)[0], 0)
        self.assertEqual(interval(120, 120)[1], 1)

    def test_published_metrics_match_all_trial_rows_and_frozen_sources(self):
        report = json.loads((ROOT / "benchmarks" / "health.json").read_text(encoding="utf-8"))
        for name, expected in report["sha256"].items():
            data = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected, name)
        self.assertGreaterEqual(report["normal_seconds"]["running"], 360000)
        with (ROOT / "benchmarks" / "health_trials.csv").open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([(int(r["seed"]), r["station"], r["kind"]) for r in rows],
                         list(cases("test")))
        for model in METHODS:
            observed = Counter()
            for row in rows:
                starts = row[model + "_starts"]
                edges = list(map(int, starts.split("|"))) if starts else []
                label, lead = classify(edges, int(row["failed"]))
                observed[label] += 1
                if model == "logistic":
                    self.assertEqual(row["logistic_result"], label)
                    self.assertEqual(row["logistic_lead"], str(lead) if lead is not None else "")
            totals = report["forecast"][model]["total"]
            self.assertEqual(observed["hit"], totals["hits"])
            for key in ("early", "late", "miss"):
                self.assertEqual(observed[key], totals[key])


if __name__ == "__main__":
    unittest.main()
