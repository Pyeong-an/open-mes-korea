"""Check loaded/empty travel bins, independent suppression and local-only output."""

from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from twin_travel import ERROR, HEADER, OMIT, RATIO, bands, main, micros, summarize


def rows(*data):
    return summarize(iter([HEADER, *data]))


class TravelTests(unittest.TestCase):
    def test_public_shift_averages_are_not_individual_trips(self):
        # https://www.astesj.com/v05/i02/p31/ table 3. Minutes × 60.
        loaded = ["loaded", "unknown", "unknown", "277.8", "304.8"]
        empty = ["empty", "unknown", "unknown", "244.2", "299.4"]
        self.assertEqual(bands(*map(micros, loaded[-2:])), (3, 1))
        self.assertEqual(bands(*map(micros, empty[-2:])), (3, 2))
        self.assertEqual(rows(loaded, empty), [])

    def test_distinct_wait_pairs_and_small_cells_stay_separate(self):
        group = ["loaded", "none", "crossing", "5", "8"]
        small = [
            ["loaded", "crossing", "none", "5", "5"],
            ["empty", "none", "crossing", "5", "5"],
            ["loaded", "none", "shared", "5", "5"],
            ["loaded", "none", "unknown", "5", "5"],
        ]
        self.assertEqual(rows(*(small * 4 + [group] * 5)),
                         [("적재", "없음", "통로", "5~19건", "125% 이상", OMIT)])
        self.assertEqual(rows(), [])

    def test_boundary_precision_and_positive_seconds(self):
        self.assertEqual(micros("0.000001"), 1)
        self.assertEqual([bands(100, n)[0] for n in [79, 80, 95, 105, 125]], list(range(5)))
        self.assertEqual([bands(100, n)[1] for n in [100, 95, 85, 70]], list(range(4)))
        self.assertEqual(bands(micros("1"), micros("0.949999")), (1, 1))

    def test_percentiles_use_paired_ratios_and_absolute_errors(self):
        # Compare against sorted exact fractions with a mix of over/underestimates.
        for n in (5, 19, 20, 21, 99, 100, 1001):
            data = [["empty", "shared", "none", str(i + 1), str(i % 13 + 1)] for i in range(n)]
            result = rows(*data)[0]
            ratios = sorted(Fraction(int(r[4]), int(r[3])) for r in data)
            errors = sorted(abs(1 - r) for r in ratios)
            median = ratios[(n - 1) // 2]
            tail = errors[(n * 95 - 1) // 100]
            self.assertEqual(result[4], RATIO[sum(100 * median >= p for p in (80, 95, 105, 125))])
            self.assertEqual(result[5], ERROR[sum(100 * tail >= p for p in (5, 15, 30))]
                             if n >= 20 else OMIT)

    def test_reject_incomplete_pairs_identifiers_or_non_finite_values(self):
        good = ["loaded", "none", "unknown", "3", "3.01"]
        for invalid in ([], good[:-1], [*good, "secret"], ["AGV123", *good[1:]],
                        [good[0], "blocked", *good[2:]]):
            with self.assertRaises(ValueError):
                rows(invalid)
        for text in ("0", "-1", "0.0000001", "1E2", "NaN", "inf", "1,2", "", "0012345678"):
            with self.assertRaises(ValueError):
                rows([*good[:-1], text])
        with self.assertRaises(ValueError):
            summarize(iter([HEADER[::-1]]))

    def test_cli_prints_no_partial_results_or_private_values_on_error(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "secret.csv"
            valid = ",".join(HEADER) + "\n" + "loaded,none,none,2,3\n" * 5
            for text, status in [(valid, 0), (valid + "secret,none,none,8,9\n", 1)]:
                path.write_text(text, encoding="utf-8-sig")
                out, err = StringIO(), StringIO()
                with patch("sys.argv", ["twin_travel.py", str(path)]), redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(main(), status)
                self.assertNotIn("secret", out.getvalue() + err.getvalue())
                self.assertEqual(bool(out.getvalue()), not status)
                self.assertEqual(path.read_text(encoding="utf-8-sig"), text)
