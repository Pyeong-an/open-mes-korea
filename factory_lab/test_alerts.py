"""Closed-loop export and event-level alarm accounting without a network listener."""

import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from alerts import evaluate, field_summary, main
from server import Lab


class AlarmTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "data.csv"
        self.checks = Path(temp.name) / "private-checks.csv"

    def rows(self, *streams):
        # '_' is a missing tick. Lowercase means idle. + is injected wear.
        header = "run_id,equipment_id,tick,running,status,injected_fault"
        lines = [header]
        for run, machine, readings, truth in streams:
            for tick, state in enumerate(readings, 1):
                if state != "_":
                    status = dict(N="normal", W="warning", C="critical")[state.upper()]
                    fault = truth[tick-1] == "+"
                    lines.append(f"{run},{machine},{tick},{state.isupper()},{status},{fault}")
        self.data.write_text("\n".join(lines), encoding="utf-8-sig")

    def maintenance(self, *rows):
        text = "\n".join(["run_id,equipment_id,start_tick,end_tick,label", *rows])
        self.checks.write_text(text, encoding="utf-8")

    def test_summary_requires_independent_records_and_removes_identifiers(self):
        self.rows(("secret-run", "secret-machine", "NWNNWN", "......"))
        self.maintenance("secret-run,secret-machine,1,3,normal", "secret-run,secret-machine,4,6,fault")
        with self.assertRaises(ValueError):
            field_summary(evaluate(self.data))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main([str(self.data), "--maintenance", str(self.checks), "--summary"])
        self.assertEqual(json.loads(out.getvalue()), dict(
            verified_normal_seconds=3, false_alarm_episodes=1, scored_faults=1,
            detected_faults=1, excluded_faults=0, lookback_s=0, median_first_delay_s=1))
        self.maintenance("secret-run,secret-machine,1,3,normal", "unknown,x,1,6,fault")
        with self.assertRaises(ValueError):
            field_summary(evaluate(self.data, self.checks))

    def test_unmodified_line_export_cli(self):
        lab = Lab()
        lab.engine.inject("PRESS-02")
        for _ in range(50):
            lab.step()
        lab.engine.repair("PRESS-02")
        lab.step()
        self.data.write_bytes(lab.export())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main([str(self.data)])
        self.assertNotIn(lab.run_id, out.getvalue())
        self.assertNotIn("PRESS", out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual(result["sensor_series"], 3)
        self.assertEqual(result["events"]["detected"], 1)
        self.assertEqual(result["event_recall"], 1)
        self.assertGreater(result["median_first_delay_s"], 0)
        self.assertEqual(result["seconds"]["internal_missing"], 0)

    def test_rates_use_verified_running_seconds_and_alarm_rising_edges(self):
        self.rows(("r", "a", "NWCWnwNWCCNWNNN", "------++++++-+-"))
        result = evaluate(self.data)
        self.assertEqual(result["seconds"]["normal"], 6)
        self.assertEqual(result["seconds"]["idle"], 2)
        self.assertEqual(result["alarms"]["normal"], 1)
        self.assertEqual(result["alarms"]["idle"], 1)
        self.assertEqual(result["alarms"]["fault"], 2)
        self.assertEqual(result["alarms"]["continued_samples"], 4)
        self.assertEqual(result["false_alarms_per_running_hour"], 600)
        self.assertEqual(result["events"]["detected"], 1)
        self.assertEqual(result["events"]["missed"], 1)
        self.assertEqual(result["median_first_delay_s"], 1)
        self.assertEqual(result["event_recall"], 0.5)

    def test_external_truth_overrides_flags_and_never_infers_normal(self):
        self.rows(("r", "a", "WNWNWNWNN", "+++++++++"))
        self.maintenance("r,a,6,7,repair", "r,a,4,5,fault", "r,a,8,9,unverified")
        result = evaluate(self.data, self.checks)
        self.assertEqual(result["alarms"]["unverified"], 2)
        self.assertEqual(result["alarms"]["repair"], 1)
        self.assertEqual(result["seconds"]["unverified"], 5)
        self.assertEqual(result["seconds"]["repair"], 2)
        self.assertEqual(result["events"]["detected"], 1)
        self.assertIsNone(result["false_alarms_per_running_hour"])
        self.assertEqual(result["median_first_delay_s"], 1)

    def test_early_detection_can_claim_only_one_event(self):
        self.rows(("r", "a", "NNWCCCN", "-------"))
        self.maintenance("r,a,1,4,normal", "r,a,5,5,fault", "r,a,6,7,fault")
        late = evaluate(self.data, self.checks)
        self.assertEqual(late["events"]["missed"], 2)
        self.assertEqual(late["alarms"]["normal"], 1)
        early = evaluate(self.data, self.checks, lookback=2)
        self.assertEqual(early["events"]["missed"], 1)
        self.assertEqual(early["seconds"]["normal"], 2)
        self.assertEqual(early["alarms"]["normal"], 0)
        self.assertEqual(early["median_first_delay_s"], -2)
        self.assertEqual(early["early_detections"], 1)

    def test_excluded_intervals_stop_lookback(self):
        self.rows(("r", "a", "NWNNWN", "------"))
        for label in ("repair", "unverified"):
            self.maintenance("r,a,1,2,normal", f"r,a,3,3,{label}", "r,a,4,6,fault")
            result = evaluate(self.data, self.checks, lookback=10)
            self.assertEqual(result["alarms"]["normal"], 1)
            self.assertEqual(result["min_first_delay_s"], 1)

    def test_partial_open_and_stopped_windows_are_not_misses(self):
        self.rows(("r", "a", "NNW_WNWNNW", "-++++----+"),
                  ("r", "b", "NnnN", "-++-"))
        result = evaluate(self.data)
        self.assertEqual(result["seconds"]["internal_missing"], 1)
        self.assertEqual(result["alarms"]["unknown_start"], 1)
        self.assertEqual(result["events"]["incomplete"], 2)
        self.assertEqual(result["events"]["pending_repair"], 1)
        self.assertEqual(result["events"]["idle_only"], 1)
        self.assertEqual(result["events"]["missed"], 0)
        self.assertIsNone(result["event_recall"])
        self.assertIsNone(result["median_first_delay_s"])

    def test_missing_seconds_and_machines_are_not_silently_dropped(self):
        self.rows(("r", "a", "NNW_WNWNNW", "----------"))
        self.maintenance("r,a,2,6,fault", "r,a,7,12,fault", "other,a,3,4,fault")
        result = evaluate(self.data, self.checks)
        self.assertEqual(result["unmatched_maintenance_series"], 1)
        self.assertEqual(result["seconds"]["missing_in_fault_windows"], 5)
        self.assertEqual(result["events"]["incomplete"], 3)
        self.assertEqual(result["events"]["excluded_with_alarm"], 2)
        self.assertIsNone(result["event_recall"])

    def test_external_columns_minimal_multiple_series(self):
        self.data.write_text("run_id,equipment_id,tick,running,status\n"
                             "r,a,1,1,warning\nr,b,1,0,warning\ns,a,1,1,critical\n",
                             encoding="utf-8")
        self.maintenance("r,a,1,1,fault", "r,b,1,1,normal")
        result = evaluate(self.data, self.checks)
        self.assertEqual(result["alarms"]["idle"], 1)
        self.assertEqual(result["alarms"]["unverified"], 1)
        self.assertEqual(result["median_first_delay_s"], 0)
        with self.assertRaises(ValueError):
            evaluate(self.data)

    def test_left_censored_and_large_gaps(self):
        self.data.write_text("run_id,equipment_id,tick,running,status,injected_fault\n"
                             "r,a,999999999,1,critical,1\nr,a,1999999999,1,warning,0\n",
                             encoding="utf-8")
        result = evaluate(self.data)
        self.assertEqual(result["alarms"]["unknown_start"], 2)
        self.assertEqual(result["seconds"]["internal_missing"], 999999999)
        self.assertEqual(result["events"]["incomplete"], 1)
        self.assertEqual(result["alarms"]["normal"], 0)

    def test_reject_ambiguous_intervals_and_incompatible_exports(self):
        self.rows(("r", "a", "NNW", "---"))
        for rows in [(), ("r,a,1,2,normal", "r,a,2,3,fault"), ("r,a,3,2,fault",),
                     ("r,a,0,2,repair",), ("r,a,1,2,typo",), ("z,a,1,2,fault",)]:
            self.maintenance(*rows)
            with self.assertRaises(ValueError):
                evaluate(self.data, self.checks)
        with self.assertRaises(ValueError):
            evaluate(self.data, lookback=-1)

    def test_reject_bad_samples_without_disclosing_input(self):
        header = "run_id,equipment_id,tick,running,status,injected_fault\n"
        first = "private,a,2,True,normal,True\n"
        for row in [first, "private,a,1,1,normal,0", "private,a,3,1,typo,0",
                    "private,a,3,1,normal,", "private,a,3,,normal,1", "private,a,3,1,normal",
                    "private,a,3,1,normal,0,extra", "private,,3,1,normal,0"]:
            self.data.write_text(header + first + row, encoding="utf-8")
            with self.assertRaises(ValueError):
                evaluate(self.data)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            main([str(self.data)])
        self.assertNotIn("private", err.getvalue())
        self.assertNotIn(self.data.name, err.getvalue())


if __name__ == "__main__":
    unittest.main()
