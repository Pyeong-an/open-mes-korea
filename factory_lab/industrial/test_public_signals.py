"""No external files or openpyxl needed to run the unit tests."""

from datetime import time
import json
from pathlib import Path
import unittest

from public_signals import MD5, bearings, production


class PublicSignalsTests(unittest.TestCase):
    def test_nested_and_overlapping_stops_and_repeated_dates(self):
        summary = [(1, 1, 0, 1), (1, 2, 1, 1), (2, 1, 0, 0)]
        events = [(1, 1, time(1), time(2), time(1)),
                  (2, 1, time(1, 10), time(1, 20), time(0, 10)),
                  (3, 1, time(1, 50), time(3), time(1, 10))]
        result = production(summary, events[::-1])
        self.assertEqual(result["event_union_hours"], 2)
        self.assertEqual(result["overlapping_events"], 2)
        self.assertEqual(result["common_days"], 1)
        self.assertEqual(result["common_days_with_gap_over_1s"], 0)
        self.assertEqual(result["unbalanced_summary_rows_over_1s"], 1)

    def test_invalid_stops(self):
        valid = (1, 1, time(1), time(2), time(1))
        for events in ([valid, valid], [(*valid[:4], time(0))]):
            with self.assertRaises(ValueError):
                production([], events)

    def test_window_order_and_column_sanity(self):
        a, b, c = [.001, 1, 2, 2, 10], [.002, 1, 2, 2, 20], [.005, 3, 2, 2, 40]
        result = bearings([a+b+c+["1"], b+c+a+["1"], c+a+b+["2"]])
        self.assertEqual(result["pairs_sharing_two_readings"], 1)
        state = result["states"]["1"]
        self.assertEqual(state["window_median_v_rms_mm_s"]["p50"], 2)
        self.assertEqual(state["window_median_temperature_column_raw"]["p50"], 20)
        self.assertEqual(state["windows_with_a_rms_gt_peak"], 2)
        for bad in (a+b+c+["8"], [float("nan")]+a[1:]+b+c+["1"]):
            with self.assertRaises(ValueError):
                bearings([bad])

    def test_published_summary(self):
        report = json.loads(Path(__file__).with_name("signals.json").read_text(encoding="utf-8"))
        self.assertEqual(report["source_md5"], MD5)
        self.assertEqual(report["production"]["events"], 1388)
        states = report["bearings"]["states"]
        self.assertEqual([states[str(i)]["windows"] for i in range(1, 8)],
                         [3294, 2634, 2635, 3130, 4617, 3670, 1665])
        self.assertEqual(sum(s["windows_with_a_rms_gt_peak"] for s in states.values()), 13082)
