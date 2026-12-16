"""Tests for the aggregate-only, pre-failure field audit."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import field_lead as field
else:
    import field_lead as field


def row(tick, flag=0, state="normal", quality="ok", key="anonymous"):
    return f"local,{key},{tick},{state},{quality},{flag}"


class FieldTests(unittest.TestCase):
    def audit(self, rows, horizon=4, minimum=2):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.csv"
            path.write_text(",".join(field.COLUMNS) + "\n" + "\n".join(rows), encoding="utf-8")
            result = field.evaluate(path, horizon, minimum)
            for value in ("local", "anonymous", "private"):
                self.assertNotIn(value, json.dumps(result))
            return result

    def test_edges_new_starts_only(self):
        for first, timely, late in ((1, 0, 0), (2, 1, 0), (4, 1, 0), (5, 0, 1), (6, 0, 0)):
            rows = [row(t, int(t >= first)) for t in range(1, 6)]
            result = self.audit(rows + [row(6, 1, "failure", "bad")])
            self.assertEqual((result["timely"], result["late_only"]), (timely, late))
            self.assertEqual(result["no_new_warning"], 1 - timely - late)
            self.assertEqual(result["median_lead_s"], 6 - first if timely else None)
            self.assertEqual(result["eligible_normal_s"], 0)
            self.assertIsNone(result["false_per_100h"])

    def test_gap_or_ambiguous_onset_excludes_fault(self):
        for altered in ([], [row(3, 1, "running", "bad")],
                        [row(3, state="idle")], [row(3, state="repair")], [row(3, state="unknown")]):
            rows = [row(1), row(2, 1)] + altered + [row(4), row(5), row(6, state="failure")]
            result = self.audit(rows)
            self.assertEqual((result["excluded_failures"], result["scored_failures"]), (1, 0))

    def test_healthy_exposure_requires_verified_normal_future_and_previous_sample(self):
        rows = [row(t, int(t in (2, 3, 7))) for t in range(1, 8)]
        result = self.audit(rows)
        self.assertEqual(result["healthy_good_s"], 7)
        self.assertEqual(result["eligible_normal_s"], 2)
        self.assertEqual(result["false_alarms"], 1)
        self.assertEqual(result["false_per_100h"], 180000)
        for state in ("repair", "running", "idle", "unknown"):
            rows[4] = row(5, state=state)
            self.assertEqual(self.audit(rows)["eligible_normal_s"], 0)

    def test_streams_remain_separate_and_repair_allows_fresh_warning(self):
        rows = []
        for t in range(1, 14):
            state = "failure" if t in (6, 13) else ("repair" if t == 7 else "running")
            rows += [row(t, int(t in (2, 4, 10)), state), row(t, key="other")]
        result = self.audit(rows)
        self.assertEqual((result["timely"], result["median_lead_s"]), (2, 3.5))
        self.assertEqual(result["eligible_normal_s"], 8)
        self.assertEqual(result["false_alarms"], 0)

    def test_invalid_inputs_do_not_echo_values(self):
        for rows in ([row(1), row(1)], [row(1, 5)], [row(1, state="personal_data")],
                     [row(1, state="failure"), row(2, state="failure")], []):
            with self.assertRaises(ValueError) as caught:
                self.audit(rows)
            self.assertNotIn("personal_data", str(caught.exception))
        for limits in ((5, 6), (0, 0), (4, 0), (86401, 3), (4, True)):
            with self.assertRaises(ValueError):
                self.audit([row(1)], *limits)


if __name__ == "__main__":
    unittest.main()
