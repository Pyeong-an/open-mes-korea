"""Offline tests for MetroPT-3. The full archive can be rechecked with metro.py --check."""

from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import unittest

if __package__:
    from . import metro
else:
    import metro


T = datetime(2020, 2, 1)
STEP = metro.STEP


def block(start, p=9, c=1):
    return [(start + timedelta(seconds=s), p, c) for s in range(0, 300, 10)]


class MetroTests(unittest.TestCase):
    def test_columns_by_name_and_strict_clock(self):
        text = "Motor_current,timestamp,Reservoirs\n1,2020-02-01 00:00:00,9\n"
        self.assertEqual(list(metro.measurements(io.StringIO(text))), [(T, 9.0, 1.0)])
        for row in [(T, 9, 1), (T - STEP, 9, 1), (T + STEP, 9, float("nan"))]:
            with self.assertRaises(ValueError):
                metro.windows([(T, 9, 1), row])

    def test_no_interpolation_or_lookahead_at_edges(self):
        # A 40 s hole invalidates a window even when 27 observations remain.
        broken = block(T + STEP)
        del broken[10:13]
        records = block(T) + broken + block(T + 3 * STEP, 0, 8) + [(T + 4 * STEP, 50, 70)]
        valid, stats = metro.windows(records)
        self.assertEqual(valid, [(T + STEP, 9, 1), (T + 4 * STEP, 0, 8)])
        self.assertEqual(stats["skipped_windows"], 2)
        self.assertEqual(stats["gaps_over_30s"], 2)

    def test_alarm_waits_for_confirmation_and_rearms_only_after_quiet_or_gap(self):
        values = [1, 2, 2, 2, 0, 2, 2, 0, 0, 2, 2]
        scored = [(T + STEP * i, score) for i, score in enumerate(values)]
        scored += [(T + STEP * i, 2) for i in (14, 16, 17)]
        self.assertEqual(metro.episodes(scored, 1), [T + STEP * i for i in (2, 10, 17)])

    def test_future_values_cannot_change_fit_or_validation(self):
        history = []
        for start in (T, metro.CALIBRATE, metro.VALIDATE):
            for i in range(4):
                history.extend(block(start + STEP * i, 9 - i, 1 + i))
        reports = []
        for p in (9, 0):
            future = block(metro.TEST, p, 30) + block(metro.TEST + STEP, p, 30)
            reports.append(metro.evaluate(history + future + [(metro.TEST + STEP * 2, 0, 0)]))
        a, b = reports
        self.assertEqual(a["model"], b["model"])
        self.assertEqual(a["validation"], b["validation"])
        self.assertEqual((a["summary"]["alarms"], b["summary"]["alarms"]), (0, 1))

    def test_episode_start_boundary_and_partial_exposure(self):
        ends = [T + i * STEP for i in range(1, 13)]
        start = T + STEP
        stop = T + timedelta(minutes=24)
        reports = [(start, stop), (T + 8 * STEP, T + 10 * STEP)]
        stats, events = metro.compare(ends, ends[:3], reports)
        # The alarm at start used only pre-report readings. Both later alarms share one event.
        self.assertEqual((stats["false_alarms"], stats["detected"], stats["missed"]), (1, 1, 1))
        self.assertEqual(stats["outside_hours"], round(31 / 60, 4))
        self.assertEqual(stats["false_alarms_per_100h"], round(6000 / 31, 4))
        self.assertEqual(events[0]["delay_minutes"], 5)
        self.assertEqual(events[0]["alarms"], 2)
        self.assertIsNone(events[1]["first_alarm"])
        self.assertIsNone(events[1]["delay_minutes"])

    def test_timely_onsets_include_both_edges_but_exclude_ongoing_reports(self):
        clocks = [T + i * STEP for i in range(16)]
        alarms = [clocks[i] for i in (0, 1, 11, 12, 13, 14, 15)]
        report = metro.before_reports(clocks, alarms, [(clocks[13], clocks[14])])
        event = report["events"][0]
        self.assertEqual(event["timely"], [clocks[i].isoformat() for i in (1, 11)])
        self.assertEqual(event["too_late"], [clocks[i].isoformat() for i in (12, 13)])
        self.assertEqual(report["other_alarms"], [clocks[i].isoformat() for i in (0, 15)])
        self.assertEqual(report["timely_reports"], 1)
        self.assertEqual(event["observed"], 11)

    def test_published_counts_and_declared_reports(self):
        saved = json.loads(Path(__file__).with_name("metro.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["csv_sha256"], metro.CSV_SHA256)
        self.assertEqual(saved["summary"]["rows"], 1_516_948)
        self.assertEqual(sum(saved["windows"].values()), saved["data"]["valid_windows"])
        self.assertEqual([(e["start"], e["end"]) for e in saved["events"]],
                         [(a.isoformat(), b.isoformat()) for a, b in metro.REPORTS])
        self.assertEqual([e["delay_minutes"] for e in saved["events"]], [None, 30, 10, 110])
        self.assertEqual(saved["summary"]["false_alarms"], 15)
        self.assertEqual(saved["pressure_only"]["summary"]["detected"], 2)
        for score in (saved, saved["pressure_only"]):
            before = score["before_reports"]
            self.assertEqual([e["observed"] for e in before["events"]], [10, 11, 11, 11])
            self.assertEqual(before["timely_reports"], 0)
            self.assertEqual(len(before["other_alarms"]), score["summary"]["false_alarms"])


if __name__ == "__main__":
    unittest.main()
