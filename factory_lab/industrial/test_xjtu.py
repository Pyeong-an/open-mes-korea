"""Dataset-free tests for the separate real bearing benchmark."""

from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if find_spec("numpy") is None:
    raise unittest.SkipTest("Install the optional industrial/requirements.txt dependencies")

import numpy as np

if __package__:
    from . import xjtu
else:
    import xjtu


class BearingTests(unittest.TestCase):
    def test_integrity_and_order(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "other.zip"
            path.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                xjtu.verify(path)
        files = dict(xjtu.inventory())
        self.assertEqual(sum(map(len, files.values())), 9216)
        self.assertTrue(files["Bearing2_4"][9].endswith("/10.csv"))

    def test_waveforms(self):
        header = b"Horizontal_vibration_signals,Vertical_vibration_signals\r\n"
        samples = b"1,-2\r\n" * 32768
        np.testing.assert_array_equal(xjtu.snapshot(header + samples), [1, 2])
        for raw in (samples, header + b"1,2\n", header + samples.replace(b"1", b"nan", 1)):
            with self.assertRaises(ValueError):
                xjtu.snapshot(raw)

    def test_no_training_leakage(self):
        keys = dict(xjtu.inventory())
        for test in keys:
            train = xjtu.training_keys(keys, test, False)
            self.assertEqual(len(train), 14)
            self.assertNotIn(test, train)
            train = xjtu.training_keys(keys, test, True)
            self.assertEqual(len(train), 10)
            self.assertTrue(all(k.split("_")[0] != test.split("_")[0] for k in train))

    def test_future_and_duration_are_not_sensor_inputs(self):
        data = np.random.default_rng(13).uniform(1, 2, (100, 2))
        prefix = xjtu.features(data[:45])
        data[45:] = 7
        full = xjtu.features(data)
        self.assertEqual(prefix.shape, (36, 4))
        np.testing.assert_array_equal(prefix, full[:36])
        votes = xjtu.neighbors([prefix] * 5, full)
        np.testing.assert_array_equal(votes[:, :36], xjtu.neighbors([prefix] * 5, prefix))
        np.testing.assert_array_equal(votes[:, 35], np.ones(5))

    def test_alarm_boundaries_and_no_relabeling_of_ongoing_alarms(self):
        for lead in (4, 5, 20, 21):
            high = [False] * 3 + [True] * (lead + 1)
            result = xjtu.alarm(high)
            self.assertEqual(result["episodes"], 1)
            self.assertEqual(result["timely"], lead if 5 <= lead <= 20 else None)
            self.assertEqual(result["early"], int(lead > 20))
            self.assertEqual(result["late"], int(lead < 5))

    def test_published_denominators(self):
        report = json.loads(Path(__file__).with_name("xjtu.json").read_text(encoding="utf-8"))
        self.assertEqual(report["sha256"], xjtu.SHA256)
        self.assertEqual(report["snapshots"], {k: len(v) for k, v in xjtu.inventory()})
        for split in ("leave_bearing_out", "leave_condition_out"):
            summary = report[split]["summary"]
            self.assertEqual((summary["samples"], summary["runs"]), (9216 - 15 * 10, 15))
            self.assertEqual(set(report[split]["runs"]), set(report["snapshots"]))
            for key, record in report[split]["runs"].items():
                self.assertEqual(record["samples"], report["snapshots"][key] - xjtu.HISTORY)
            self.assertEqual(sum(c["runs"] for c in report[split]["conditions"].values()), 15)
            runs = list(report[split]["runs"].values())
            for method in ("knn", "rms_double"):
                self.assertEqual(xjtu.summarize(runs)[method], summary[method])
        summary = report["leave_condition_out"]["summary"]
        card = json.loads(Path(__file__).with_name("evidence.json").read_text(encoding="utf-8"))["studies"][0]
        self.assertEqual(card["source"], report["source"])
        self.assertIn(f'{summary["runs"]}개 중 {summary["knn"]["hits"]}개', card["result"])
        self.assertIn(f'{summary["mae"]:.0f}분', card["limit"])


if __name__ == "__main__":
    unittest.main()
