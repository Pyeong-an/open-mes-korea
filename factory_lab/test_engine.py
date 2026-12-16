import json
import unittest

if __package__:
    from .engine import CAPACITY, METRICS, STATIONS, Factory, _Monitor, evaluate
else:
    from engine import CAPACITY, METRICS, STATIONS, Factory, _Monitor, evaluate


class FactoryTests(unittest.TestCase):
    def test_reproducible_streams_and_independent_snapshots(self):
        first, second = Factory(), Factory()
        snapshot = first.step()
        before = json.dumps(snapshot, allow_nan=False)
        self.assertEqual(snapshot, second.step())
        self.assertEqual(snapshot["tick"], 1)
        self.assertNotEqual(snapshot, Factory(seed=43).step())
        for _ in range(10):
            self.assertEqual(first.step(), second.step())
        self.assertEqual(before, json.dumps(snapshot, allow_nan=False))

    def test_blockage_starvation_and_conservation(self):
        line = Factory()
        for _ in range(40):
            frame = line.step()
        self.assertEqual(frame["produced"], 10)
        line.inject("PRESS-02")
        stopped = set()
        for _ in range(180):
            frame = line.step()
            stopped.update(s["id"] for s in frame["stations"] if not s["running"])
            feed, press, pack = [s["cycles"] for s in frame["stations"]]
            self.assertEqual(frame["buffers"], [2 + feed - press, 2 + press - pack])
            self.assertTrue(all(0 <= n <= CAPACITY for n in frame["buffers"]))
        self.assertEqual(stopped, {"FEED-01", "PACK-03"})
        self.assertLess(frame["produced"], frame["tick"] // 4)

    def test_wear_forecast_and_replacement_on_each_station(self):
        for index, station_id in enumerate(STATIONS):
            with self.subTest(station_id=station_id):
                line = Factory()
                line.inject(station_id)
                self.assertEqual(line.step()["stations"][index]["status"], "normal")
                # Repeated requests do not restart the wear ramp.
                samples = []
                for _ in range(24):
                    line.inject(station_id)
                    samples.append(line.step()["stations"][index])
                self.assertTrue(any(s["status"] == "warning" for s in samples[:8]))
                self.assertTrue(any(s["eta"] and s["eta"] > 0 for s in samples))
                self.assertEqual(samples[-1]["status"], "critical")
                self.assertEqual(samples[-1]["eta"], 0)
                line.repair(station_id)
                healthy = line.step()["stations"][index]
                self.assertFalse(healthy["fault"])
                self.assertEqual(healthy["status"], "normal")
                self.assertIsNone(healthy["eta"])

    def test_scores_reproducible_from_four_channels_alone(self):
        line = Factory()
        monitor = _Monitor("PRESS-02")
        for tick in range(45):
            if tick == 10:
                line.inject("PRESS-02")
            sample = line.step()["stations"][1]
            replay = monitor.observe(tuple(sample[key] for key in METRICS))
            self.assertEqual(replay, {key: sample[key] for key in replay})
            self.assertTrue(0 <= sample["score"] <= 100)

    def test_unknown_station_is_rejected(self):
        line = Factory()
        for action in [line.inject, line.repair]:
            with self.assertRaises(ValueError):
                action("NOT-A-STATION")

    def test_synthetic_regression(self):
        report = evaluate()
        self.assertTrue(report["synthetic"])
        self.assertEqual(report["positive_samples"], report["trials"] * 90)
        knn = report["knn"]
        self.assertEqual(knn["detected_trials"], report["trials"])
        self.assertLess(knn["false_positive_rate"], 0.01)
        self.assertLess(knn["median_delay_s"], report["three_sigma"]["median_delay_s"])


if __name__ == "__main__":
    unittest.main()
