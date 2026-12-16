"""Protect pairing, intervention boundaries and policy selection against regressions."""

import json
import unittest
from unittest.mock import patch

import policy_audit as audit
from evaluate_policy import ROOT, audit_summary
from maintenance import Experiment, compare
from policy_audit import (
    BLIND, DELAYS, DRIFT, IDS, RESULT, SELECTION, candidates, forecast, on_time,
    paired, periodic, rank,
)
from trial import DUE, END, REPAIR


def desk_outcome(seed, mode, delay):
    """Reference replay through the actual operator acknowledgment and approval path."""
    demo = Experiment(seed, mode, "1" * 32)
    while not demo.line.done:
        demo.advance(1)
        for event in list(demo.active.values()):
            if event["status"] != "open":
                continue
            if event["evidence"]["source"] == "forecast" and demo.line.tick < event["tick"] + delay:
                continue
            demo.decide(dict(event, action="ack"))
            sid = event["equipment_id"]
            if event["evidence"]["source"] == "forecast" and not demo.latest[sid]["recommend"]:
                demo.decide(dict(demo.active[sid], action="reject", reason="정비 시점에 신호가 회복됨"))
            else:
                demo.decide(dict(demo.active[sid], action="approve"))
    return demo.line.summary()


class AuditTests(unittest.TestCase):
    def test_policy_shortcuts_match_each_independent_replay(self):
        for mode in ("quality", "drift", "pair", "repeat", "blind"):
            with self.subTest(mode=mode):
                expected = {}
                for delay in DELAYS:
                    for method in ("level", "logistic"):
                        expected[f"{method}_{delay}"] = forecast(42, mode, method, delay)
                    if delay:
                        expected[f"without_recheck_{delay}"] = forecast(42, mode, "logistic", delay, recheck=False)
                self.assertEqual(dict(audit._forecasts(42, mode)), expected)

    def test_load_sharing_matches_independent_periodic_clocks(self):
        seeds = SELECTION[:3]
        with patch.object(audit, "SELECTION", seeds), patch.object(audit, "INTERVALS", (16, 44)):
            candidates_used = audit.select()
        for entry in candidates_used:
            rows = [periodic(s, "blind", entry["interval"], entry["stations"]) for s in seeds]
            self.assertEqual(entry["on_time"], sum(map(on_time, rows)))
            self.assertEqual(entry["unshipped"], sum(r["incomplete"] for r in rows))
            for key in ("service_s", "delay_s"):
                self.assertEqual(entry[key], sum(r[key] for r in rows))

    def test_streaming_keeps_order_pairing_and_constant_columns(self):
        a = dict(incomplete=0, shipped_s=DUE + 1, delay_s=1)
        b = dict(incomplete=0, shipped_s=DUE + 5, delay_s=5)
        first, second = audit._Group(), audit._Group()
        for row in (a, b, b):
            first.add(row)
        for row in (b, a, b):
            second.add(row)
        result = paired(first, second)
        self.assertEqual(result, paired([a, b, b], [b, a, b]))
        self.assertIsNone(result["on_time_pp_95"])
        self.assertEqual(result["delay_s_95"], [-4.0, 4.0])
        self.assertEqual(first.summary()["mean_delay_s"], 3.6667)

    def test_original_benchmarks_unchanged(self):
        for mode in ("guide", "pair", "quality", "repeat", "blind", "drift"):
            actual = periodic(42, mode, 24, IDS)
            expected = compare(42, mode, "periodic")
            expected.pop("timeline")
            self.assertEqual(actual, expected)
            actual = forecast(42, mode, "logistic", 0)
            expected = compare(42, mode, "predictive")
            expected.pop("timeline")
            self.assertEqual({k: actual[k] for k in expected}, expected)

    def test_delayed_requests_match_the_desk(self):
        for mode in ("guide", "pair", "repeat", "drift"):
            for delay in (10, 20):
                expected = desk_outcome(42, mode, delay)
                actual = forecast(42, mode, "logistic", delay)
                self.assertEqual({k: actual[k] for k in expected}, expected)

    def test_stop_supersedes_forecast_at_decision_tick(self):
        before = forecast(42, "guide", "logistic", 14)
        self.assertEqual(before["shipped_s"], DUE)
        self.assertEqual(on_time(before), 1)
        same = forecast(42, "guide", "logistic", 15)
        self.assertEqual(same["failed_before_approval"], 1)
        self.assertEqual(same["approved"], 1)
        self.assertEqual(same["service_s"], REPAIR)
        self.assertEqual(same["shipped_s"], compare(42, "guide", "reactive")["shipped_s"])

    def test_drift_clears_before_delayed_consent(self):
        checked = forecast(42, "drift", "logistic", 20)
        stale = forecast(42, "drift", "logistic", 20, recheck=False)
        self.assertEqual(checked["withdrawn"], 1)
        self.assertFalse(checked["approved"])
        self.assertEqual(stale["healthy_service"], 1)

    def test_invalid_choices_and_censored_orders(self):
        self.assertFalse(on_time(dict(incomplete=1, shipped_s=None)))
        self.assertFalse(on_time(dict(incomplete=0, shipped_s=END)))
        for method, delay in (("unknown", 0), ("logistic", True), ("level", -1)):
            with self.assertRaises(ValueError):
                forecast(42, "guide", method, delay)

    def test_statistics_are_paired_and_have_direction(self):
        a = dict(incomplete=0, shipped_s=DUE, delay_s=0)
        b = dict(incomplete=0, shipped_s=DUE + 2, delay_s=2)
        r = paired([a, a, b, b], [b, b, a, b])
        self.assertEqual((r["wins"], r["ties"], r["losses"]), (2, 1, 1))
        self.assertEqual(r["delta_on_time_pp"], 25.0)
        self.assertEqual(r["delta_delay_s"], -0.5)
        self.assertEqual(r, paired([a, a, b, b], [b, b, a, b]))
        self.assertIsNone(paired([b], [b])["on_time_pp_95"])
        with self.assertRaises(ValueError):
            paired([a], [a, b])

    def test_ui_reports_independent_comparison(self):
        audit = json.loads(RESULT.read_text(encoding="utf-8"))
        batch = json.loads((ROOT / "policies.json").read_text(encoding="utf-8"))
        self.assertEqual(batch["audit"], audit_summary(audit))
        self.assertEqual(batch["audit"]["orders"], len(BLIND))
        self.assertEqual(batch["audit"]["level_0"], audit["blind"]["summary"]["level_0"]["on_time"])

    def test_selection_and_evaluation_are_separate(self):
        self.assertLessEqual(SELECTION.stop, BLIND.start)
        self.assertLessEqual(BLIND.stop, DRIFT.start)
        report = json.loads(RESULT.read_text(encoding="utf-8"))
        self.assertEqual(report["response_delays_s"], list(DELAYS))
        grid = report["selection"]["ranked"]
        self.assertEqual(grid, sorted(grid, key=rank))
        self.assertCountEqual([(r["interval"], tuple(r["stations"])) for r in grid], candidates())
        self.assertEqual(sum(report["blind"]["assignment"].values()), len(BLIND))
        for key, seeds in (("selection", SELECTION), ("blind", BLIND), ("drift", DRIFT)):
            group = report[key]
            self.assertEqual(group["first_seed"], seeds.start)
            self.assertEqual(group["orders"], len(seeds))
            if key == "selection":
                continue
            self.assertCountEqual(group["paired"], [f"logistic_{d}" for d in DELAYS])
            for delay in DELAYS[1:]:
                self.assertIn(f"without_recheck_{delay}", group["paired"][f"logistic_{delay}"])
            for method, comparisons in group["paired"].items():
                for ref, stats in comparisons.items():
                    self.assertEqual(stats["wins"] + stats["losses"] + stats["ties"], len(seeds))
                    self.assertEqual(stats["wins"] - stats["losses"],
                                     group["summary"][method]["on_time"] - group["summary"][ref]["on_time"])
