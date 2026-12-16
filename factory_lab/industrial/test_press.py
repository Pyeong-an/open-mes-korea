"""Dataset-free checks for cold-forming press replay."""

import json
import tempfile
import unittest
from pathlib import Path
from statistics import fmean

if __package__:
    from . import press
else:
    import press


class PressTests(unittest.TestCase):
    def test_endpoint_and_rising_edges(self):
        for t, label in [(289, "early"), (290, "timely"), (474, "timely"),
                         (475, "late"), (500, "none"), (501, "none")]:
            result = press.classify([t], 500, True)
            self.assertEqual(result["first"], label)
        repeated = press.classify([34, 300, 455, 499], 500, True)
        self.assertEqual(repeated["first"], "early")
        self.assertTrue(repeated["any_timely"])
        self.assertEqual(repeated["lead"], 200)
        excluded = press.classify([34, 300, 455], 500, True, [(30, 300)])
        self.assertEqual(excluded["first"], "timely")
        self.assertEqual(excluded["excluded"], 2)
        censored = press.classify([34, 300, 500], 500, False)
        self.assertFalse(censored["any_timely"])
        self.assertEqual(censored["counted"], 3)

    def test_consecutive_and_reset(self):
        def stream(last):
            for i in range(last):
                yield i, press.vectors([0 if i < 100 else 1] * 500)
        _, starts, valid = press.replay(stream(220), {100})
        self.assertEqual(starts["shape"], [114])
        self.assertEqual(starts["peak"], starts["shape"])
        self.assertEqual(starts["reset"], [])
        self.assertEqual(valid["reset"], 220 - 2 * 89)
        for time in (115, 150, 212):
            self.assertEqual(press.replay(stream(time), {100})[1], starts)

    def test_shape_preserves_location_at_same_peak(self):
        x = press.vectors([3] + [0] * 499)
        y = press.vectors([0] * 499 + [3])
        self.assertEqual(x[0], y[0])
        self.assertNotEqual(x[1], y[1])
        for row in ([0] * 499, [0] * 501, [float("nan")] * 500):
            with self.assertRaises(ValueError):
                press.vectors(row)

    def test_block_means_and_nonfinite_values(self):
        row = ([1e20, 1.0, -1e20] + [0.0] * 17) * 25
        expected = tuple(fmean(row[i:i+20]) for i in range(0, 500, 20))
        self.assertEqual(press.vectors(row), ((max(row),), expected))
        for values in ([float("nan")], [float("-inf")], [float("inf"), float("-inf")]):
            with self.assertRaisesRegex(ValueError, "finite"):
                press.vectors(row[:-len(values)] + values)
        with self.assertRaises(OverflowError):
            press.vectors([1e308] * 500)
        with self.assertRaisesRegex(ValueError, "finite"):
            press.vectors([1e308] * 499 + [float("nan")])

    def test_shared_shape_matches_independent_maintenance_profile(self):
        def sample(i):
            return ((1.0,), (float(i % 100 >= 65), 1.0))

        for resets in (set(), {0}, {132, 140, 276}):
            monitor = press.Profile()
            expected, count = [], 0
            for i in range(500):
                if i in resets:
                    monitor = press.Profile()
                edge = monitor.observe(sample(i)[1])
                count += edge is not None
                if edge:
                    expected.append(i)
            _, starts, ready = press.replay(((i, sample(i)) for i in range(500)), resets)
            self.assertEqual(starts["reset"], expected)
            self.assertEqual(ready["reset"], count)
            self.assertIsNot(starts["shape"], starts["reset"])

    def test_streaming_csv_keeps_quoted_and_multiline_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "strike.csv"
            header = "," + ",".join(map(str, range(500)))
            records = ["0" + ",1" * 500, '"1","2\n"' + ",2" * 499, "2" + ",3" * 500]
            sample.write_bytes("\r\n".join([header, *records]).encode())
            self.assertEqual(list(press.waveform(sample, 0)),
                             [(i, press.vectors([i+1] * 500)) for i in range(3)])

    def test_integrity_and_index_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "ignoreindexes.csv").write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                press.evaluate(folder, {"ignoreindexes.csv": "mismatch"})
            sample = folder / "strike.csv"
            header = "," + ",".join(map(str, range(500)))
            sample.write_text(header + "\n42" + ",1" * 500, encoding="utf-8")
            self.assertEqual(next(press.waveform(sample, 42))[0], 42)
            with self.assertRaisesRegex(ValueError, "reordered"):
                list(press.waveform(sample, 41))

    def test_report_matches_each_start_and_screen(self):
        report = json.loads(press.REPORT.read_text(encoding="utf-8"))
        self.assertEqual(report["revision"], press.REVISION)
        self.assertEqual(len(report["sha256_lf"]), 22)
        episodes = report["episodes"]
        self.assertEqual(len(episodes), 20)
        end = -1
        for row in episodes:
            self.assertEqual(end + 1, row["start"])
            self.assertEqual(row["failure"], row["id"] <= 12)
            end = row["end"]
            for key in ("shape", "reset", "peak"):
                actual = row[key]
                expected = press.classify(actual["starts"], end, row["failure"], report["ignored"])
                self.assertEqual(actual, dict(expected, ready=actual["ready"]))
        self.assertEqual(end + 1, report["rows"])
        for key in ("shape", "reset", "peak"):
            self.assertEqual(press.summary(episodes, key), report["totals"][key]["scored"])
        cards = json.loads(press.REPORT.with_name("evidence.json").read_text(encoding="utf-8"))
        card, = [row for row in cards["studies"] if press.REVISION in row["source"]]
        stats = report["totals"]["reset"]["scored"]
        self.assertIn(f'고장 {stats["failures"]}건 중 {stats["any_timely"]}건', card["result"])
        self.assertIn(f'첫 경보 적중은 {stats["first_timely"]}건', card["result"])
