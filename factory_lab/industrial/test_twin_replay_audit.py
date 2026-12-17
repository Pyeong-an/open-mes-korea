"""Regression tests for the independent DASCEN-LF replay oracle."""
import unittest

from twin_replay_audit import check, reference


CSV = b"""fauf,materialnummer,menge,arbeitsstation,eventtyp,zustand,zeitstempel,tag_id
A,X,1,D,Exit,,2025-01-01 10:00:00.000001+01,one
B,Y,2,C,Entry,,2025-01-01 10:00:00+01,two
A,X,1,D,Entry,,2025-01-01 09:00:00.0+00,one
A,X,1,D,Entry,,2025-01-01 09:00:00.0+00,one
"""


class ReplayAuditTests(unittest.TestCase):
    def test_normalized_ties_preserve_file_order_and_duplicates(self):
        rows, summary = reference(CSV)
        self.assertEqual(summary, dict(events=4, stations=2, ties=1, tied_rows=3, multi_site_ties=1))
        self.assertEqual([r["elapsed_us"] for r in rows], [0, 0, 0, 1])
        self.assertEqual([r["event"] for r in rows],
                         ["진입 · 원본 3행", "진입 · 원본 4행", "진입 · 원본 5행", "이탈 · 원본 2행"])
        self.assertEqual([r["active"] for r in rows], [["C"], ["C", "D"], ["C", "D"], ["D"]])
        self.assertEqual(rows[0]["latest"], {"C": 3, "D": None})
        self.assertEqual(rows[2]["latest"], {"C": 3, "D": 5})
        self.assertEqual(rows[2]["tie"], "같은 시각 3 / 3건")
        self.assertEqual(rows[-1]["counters"], [0, 3, 1])

    def test_clock_drift_stale_input_or_future_station_fails(self):
        row = reference(CSV)[0][0]
        check(row, row.copy(), 1)
        for key, wrong in (("elapsed_us", 1), ("tag", "one"), ("latest", {"C": 3, "D": 4}),
                           ("active", ["C", "D"]), ("counters", [0, 2, 0])):
            with self.subTest(key=key), self.assertRaisesRegex(AssertionError, key):
                check(row, {**row, key: wrong}, 1)
