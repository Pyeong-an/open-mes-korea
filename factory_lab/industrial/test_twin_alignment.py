"""Coarse bins, separate denominators and privacy checks."""
import unittest
from twin_alignment import HEADER, OMIT, summarize


def values(*rows):
    return list(summarize(iter([HEADER, *rows])).values())


class AlignmentTests(unittest.TestCase):
    def test_suppresses_each_column_independently(self):
        rows = [["1.5", "yes", "no", "-100"]] * 4
        self.assertEqual(values(*rows), [OMIT] * 4)
        result = values(*rows, ["", "no", "", "0"])
        self.assertEqual(result, [OMIT, "5~19건 · 불일치 있음", OMIT, "5~19건 · 100ms~1초 미만"])

    def test_percentile_uses_magnitude_without_double_counting_unknowns(self):
        result = values(*([["2", "yes", "yes", "0"]] * 18 +
                          [["", "", "", "-1000"], ["4", "", "no", "10000"]]))
        self.assertEqual(result, ["5~19건 · 2~4 미만", "5~19건 · 확인분 일치",
                                  "5~19건 · 불일치 있음", "20~99건 · 1~5초 미만"])

    def test_rejects_identifiers_non_numbers_and_wrong_schema(self):
        for row in (["0", "", "", ""], ["", "line-X", "", ""], ["", "", "", "NaN"],
                    ["", "yes", "no", "", "line-X"], ["", "", "", "1e3"]):
            with self.assertRaises(ValueError) as exc:
                values(row)
            self.assertNotIn("line-X", str(exc.exception))
        with self.assertRaises(ValueError):
            summarize(iter([["company"]]))
