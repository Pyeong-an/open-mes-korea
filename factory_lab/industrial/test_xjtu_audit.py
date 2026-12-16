"""Reference evidence checks, independent of NumPy and raw vibration files."""

from importlib.util import find_spec
from itertools import combinations
import json
from pathlib import Path
import unittest

if __package__:
    from . import xjtu_audit as audit
else:
    import xjtu_audit as audit


class FirstAlarmTests(unittest.TestCase):
    @unittest.skipUnless(find_spec("numpy"), "Original waveform evaluator requires NumPy")
    def test_against_chronological_alarm_traces(self):
        if __package__:
            from .xjtu import alarm
        else:
            from xjtu import alarm

        # Up to four episodes, each two high samples plus a separating gap.
        count = 0
        for total in range(5):
            for leads in combinations(range(1, 25), total):
                if any(b - a < 3 for a, b in zip(leads, leads[1:])):
                    continue
                trace = [False] * 25
                for t in leads:
                    trace[-t] = trace[-t - 1] = True
                result = audit.summarize({"run": alarm(trace)})
                self.assertEqual(result["episodes"], total)
                for m, check in result["by_minimum_minutes"].items():
                    self.assertEqual(check["first_hits"], int(m) <= max(leads, default=0) <= 20)
                    self.assertEqual(check["any_hits"], any(int(m) <= t <= 20 for t in leads))
                count += 1
        self.assertEqual(count, 4456)

    def test_repeated_hits_do_not_rescue_an_early_first_alarm(self):
        events = {
            "a": dict(timely=20, early=2, late=1, episodes=5),
            "b": dict(timely=5, early=0, late=0, episodes=1),
            "c": dict(timely=10, early=0, late=1, episodes=2),
            "d": dict(timely=None, early=0, late=1, episodes=1),
            "e": dict(timely=None, early=0, late=0, episodes=0),
        }
        out = audit.summarize(events)
        self.assertEqual(out["first_in_window_rank"], {"a": 3, "b": 1, "c": 1})
        self.assertEqual(out["repeated_in_window"], 1)
        self.assertEqual(out["first_alarm"], dict(early=["a"], timely=["b", "c"], late=["d"], silent=["e"]))
        self.assertEqual(out["by_minimum_minutes"], {
            "5": dict(any_hits=3, first_hits=2),
            "10": dict(any_hits=2, first_hits=1),
            "15": dict(any_hits=1, first_hits=0),
        })

    def test_reject_contradictory_or_out_of_range_summaries(self):
        event = dict(timely=10, early=0, late=0, episodes=1)
        for patch in (dict(timely=None), dict(timely=21), dict(timely=4), dict(early=True),
                      dict(early=1), dict(episodes=-1), dict(late=2)):
            with self.subTest(change=patch), self.assertRaises(ValueError):
                audit.first_alarm(dict(event, **patch))

    def test_missing_bearing_wrong_horizon_and_stale_counts_are_detected(self):
        data = json.loads((Path(__file__).parent / "xjtu.json").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            audit.audit(dict(data, minutes_before_end=[1, 15]))
        data["leave_condition_out"]["summary"]["knn"]["episodes"] += 1
        with self.assertRaises(ValueError):
            audit.audit(data)
        del data["leave_bearing_out"]["runs"]["Bearing1_1"]
        with self.assertRaisesRegex(ValueError, "held-out"):
            audit.audit(data)

    def test_published_results_and_matched_bearings(self):
        saved = json.loads((Path(__file__).parent / "xjtu_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit.report(), saved)
        for split in audit.SPLITS:
            result = saved[split]
            self.assertEqual(result["first_paired"], dict(knn_only=3, rule_only=2, both=0, neither=10))
            knn = result["knn"]
            self.assertEqual(knn["by_minimum_minutes"]["5"], dict(first_hits=3, any_hits=7))
            for method in audit.METHODS:
                stats = result[method]
                groups = stats["first_alarm"]
                self.assertEqual(sum(map(len, groups.values())), 15)
                self.assertEqual(stats["episodes"], stats["early"] + stats["late"]
                                 + len(stats["first_in_window_rank"]) + stats["repeated_in_window"])
        left = saved["omit_one_test_condition"]["40Hz10kN"]
        self.assertEqual(left["knn"]["first_hits"], left["rms_double"]["first_hits"])
