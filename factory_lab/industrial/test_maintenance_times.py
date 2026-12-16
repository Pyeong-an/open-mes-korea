"""Aggregate-only lifecycle tests with unfinished jobs, ties and missing measurements."""

import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import maintenance_times as stages
else:
    import maintenance_times as stages


class MaintenanceTimesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sensitive-site.csv"

    def write(self, *rows):
        self.path.write_text(",".join(stages.COLUMNS) + "\n" + "\n".join(rows), encoding="utf-8-sig")

    def test_approval_wait_and_only_actual_downtime(self):
        self.write("approved,15,20,80,160,190", "rejected,22,,,,", "pending,,,,,", "unknown,,,,,")
        report = stages.evaluate(self.path)
        self.assertEqual(report["decisions"], dict.fromkeys(stages.DECISIONS, 1))
        self.assertEqual(report["approved_stop_phase"]["during_wait"], 1)
        self.assertEqual({k: v["median"] for k, v in report["approved_intervals"].items()},
                         dict(to_approval=15, approval_to_start=65, repair=80,
                              end_to_resume=30, production_stop=170, to_resume=190))

    def test_partial_rows_preserve_known_pairs_and_missing_is_not_zero(self):
        self.write("approved,,10,20,30,", "approved,0,,,,", "approved,2,,,14,18")
        report = stages.evaluate(self.path)
        d = report["approved_intervals"]
        self.assertEqual(d["to_approval"], dict(observed=2, missing=1, median=1, p90=2))
        self.assertEqual(d["repair"], dict(observed=1, missing=2, median=10, p90=10))
        self.assertEqual(d["approval_to_start"], dict(observed=0, missing=3, median=None, p90=None))
        self.assertEqual(d["end_to_resume"]["median"], 4)
        self.assertEqual(report["approved_stop_phase"]["unknown"], 3)

    def test_stop_may_precede_approval_and_ties_do_not_imply_order(self):
        self.write("approved,3,1,5,,", "approved,3,3,5,,", "approved,3,4,5,,",
                   "approved,3,5,5,,", "approved,3,3,3,,", "approved,3,,5,,")
        self.assertEqual(stages.evaluate(self.path)["approved_stop_phase"],
                         dict.fromkeys(stages.ISOLATION, 1))

    def test_quantiles_and_coarse_suppression(self):
        self.write(*(f"approved,{at},,,," for at in range(55, 65)))
        summary = stages.evaluate(self.path)["approved_intervals"]["to_approval"]
        self.assertEqual((summary["median"], summary["p90"]), (59.5, 63))
        coarse = stages.evaluate(self.path, coarse=True)
        self.assertEqual(coarse["approved_intervals"]["to_approval"],
                         dict(observed="10–24", missing="<5", median="<1m", p90="1–<5m"))
        self.write(*(["approved,12345,12345,12345,12345,12345"] * 4))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            stages.main([str(self.path), "--coarse"])
        self.assertNotIn("12345", out.getvalue())
        self.assertNotIn("sensitive-site", out.getvalue())
        for record in json.loads(out.getvalue())["approved_intervals"].values():
            self.assertEqual(record, dict(observed="<5", missing="<5", median=None, p90=None))

    def test_invalid_values_fail_without_echoing_input(self):
        for row in ("", "secret,1,,,,", "approved,secret,,,,", "approved,1,2,3,4,5,secret",
                    "approved,1,,0,5,6", "approved,,,2,,1", "approved,,9,,7,",
                    "pending,0,,,,", "rejected,1,,3,,", "approved,-1,,,,"):
            self.write(row)
            with self.subTest(row=row), self.assertRaises(ValueError) as caught:
                stages.evaluate(self.path)
            self.assertNotIn("secret", str(caught.exception))
        self.path.write_text("site,decision,decision_s,isolated_s,repair_start_s,repair_end_s,resumed_s\n")
        with self.assertRaises(ValueError):
            stages.evaluate(self.path)
        with self.assertRaises(ValueError) as caught:
            stages.evaluate(self.path.with_name("secret"))
        self.assertNotIn("secret", str(caught.exception))

    def test_long_intervals_preserve_even_median_at_band_boundary(self):
        for upper, expected in ((28799, "1–<4h"), (28800, "4h+"), (999_999_999_999, "4h+")):
            self.write(*(["approved,0,,,,"] * 3 + [f"approved,{upper},,,,"] * 3))
            exact = stages.evaluate(self.path)["approved_intervals"]["to_approval"]
            self.assertEqual((exact["median"], exact["p90"]), (upper / 2, upper))
            coarse = stages.evaluate(self.path, coarse=True)["approved_intervals"]["to_approval"]
            self.assertEqual((coarse["median"], coarse["p90"]), (expected, "4h+"))

    def test_large_coarse_summary_matches_sorted_ranks_with_missing_stages(self):
        # Cross the histogram transition mid-stream and keep one sparse column.
        n = stages._Banded.CAP + 2
        half = n // 2
        self.write(*(["approved,59,,,,"] * half + ["approved,61,,,,"] * (half - 5)
                      + ["approved,61,,80,,"] * 5))
        values = stages.evaluate(self.path, coarse=True)["approved_intervals"]
        self.assertEqual(values["to_approval"],
                         dict(observed="100+", missing="<5", median="1–<5m", p90="1–<5m"))
        self.assertEqual(values["approval_to_start"],
                         dict(observed="5–9", missing="100+", median="<1m", p90="<1m"))

    def test_unapproved_is_not_success_or_delay(self):
        self.write("pending,,1,,,", "rejected,15,,,,")
        report = stages.evaluate(self.path)
        self.assertEqual(report["decisions"]["approved"], 0)
        for item in report["approved_intervals"].values():
            self.assertEqual(item, dict(observed=0, missing=0, median=None, p90=None))
