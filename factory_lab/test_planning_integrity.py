"""Differential and restart checks for planning and durable production."""

from contextlib import closing
from hashlib import sha256
import random
import unittest
from unittest.mock import patch

from journal import Journal, encode, fingerprint
from plant import Plant, presets
import planner
from studio import Studio


class PlanningIntegrityTests(unittest.TestCase):
    def test_unattended_decisions_match_independent_runs(self):
        # The first pass and recheck RNGs advance at different rates. Loaded
        # and empty shuttles can change their arrival order across layouts.
        for quality, success in (("hold", 60), ("rework", 0), ("rework", 53), ("rework", 100)):
            config = dict(presets()[0], target=3, defect_pct=35, ops=dict(
                quality=quality, success_pct=success, parallel={"s3": 2}, transport="shared"))
            command = dict(action="compare", config=config, runs=48, seed=40, due=150)
            straight = dict(config, stations=[
                dict(s, x=x, y=3) for s, x in zip(config["stations"], [1, 3, 6, 8])])
            with patch.object(planner, "Plant", wraps=Plant) as create:
                result = planner.execute(command)
                self.assertLess(create.call_count, 2 * command["runs"])
            for seed, pair in enumerate(result["samples"], command["seed"]):
                for design, expected in zip((config, straight), pair):
                    plant = Plant(dict(design, seed=seed))
                    plant.advance(result["limit"])
                    actual = plant.tick if plant.status == "completed" else None
                    self.assertEqual(actual, expected, (seed, quality, success))
            with patch.object(planner, "Plant", wraps=Plant) as create:
                repeated = planner.execute(dict(command, config=straight))
                self.assertEqual(repeated["samples"], [[v, v] for _, v in result["samples"]])
                self.assertLessEqual(create.call_count, command["runs"])

    def test_durable_snapshot_hashed_before_visual_annotations(self):
        with closing(Journal(":memory:")) as journal:
            studio = Studio(journal=journal)
            config = dict(presets()[0], ops=dict(parallel={"s2": 2}, camera=True))
            studio.control(dict(action="start", rev=studio.rev, config=config))
            with patch.object(studio.plant, "snapshot", wraps=studio.plant.snapshot) as snapshot:
                view = studio.control(dict(action="advance", rev=studio.rev, seconds=7))
                self.assertEqual(snapshot.call_count, 1)
            self.assertEqual(view["plant"], studio.snapshot()["plant"])
            self.assertEqual(journal.read_studio()[1], fingerprint(studio.plant))
            before = studio.snapshot()
            for invalid in (None, 1, [], dict(action="receive", index=True, qty=1, rev=studio.rev),
                            dict(action="ops", kind="repair", index=1, duration=0, rev=studio.rev)):
                with self.assertRaises(ValueError):
                    studio.control(invalid)
                self.assertEqual(before, studio.snapshot())
            self.assertEqual(Studio(journal=journal).snapshot()["plant"], view["plant"])

    def test_camera_fingerprint_preserves_original_json_at_chunk_boundaries(self):
        plant = Plant(dict(presets()[0], ops=dict(camera=True)))
        camera = plant.ops.camera
        for count in (0, 64, 127, 128, 129, 192, 193, 600):
            camera.samples = [dict(tick=i, station="압입기", temperature=2.35) for i in range(count)]
            camera.entries = [dict(serial=i, cracked=i % 2 == 0, rejected=i % 3 == 0)
                              for i in range(count // 2)]
            digest = sha256(encode(plant.snapshot()).encode())
            digest.update(encode(camera.report()).encode())
            self.assertEqual(fingerprint(plant), digest.hexdigest())

    def test_parallel_calendar_invariants_at_jump_boundaries(self):
        rng = random.Random(2345)
        for transport in ("crossing", "shared", "dedicated"):
            for quality in ("scrap", "hold", "rework"):
                config = dict(presets()[0], target=4, defect_pct=45, ops=dict(
                    transport=transport, quality=quality, shift=7, rest=3, pm_every=3, pm_time=8,
                    parallel={"s2": 2, "s3": 3}, stops=[dict(at=64, id="s3", lane=2, duration=64)],
                    pickup=39, warehouse=1))
                fast, slow = Plant(config), Plant(config)
                for _ in range(40):
                    if fast.status == "completed":
                        break
                    if fast.ops.hold:
                        command = dict(kind="resolve", decision=rng.choice(["scrap", "rework"]))
                        fast.operate(command)
                        slow.operate(command)
                    seconds = rng.choice([1, 7, 63, 64, 65, 183, 286])
                    fast.advance(seconds)
                    for _ in range(seconds):
                        if slow.status != "running":
                            break
                        slow.step()
                    self.assertEqual(fast.snapshot(), slow.snapshot())
                    self.assertEqual(fast.lot_report(), slow.lot_report())
                    self.assertTrue(0 <= fast.shipped <= fast.good <= fast.started - fast.rejected <= fast.target)
                    self.assertGreaterEqual(min(fast.stock), 0)
                    self.assertEqual(fast.ops.on_time + fast.ops.off_time, fast.tick)
                self.assertEqual(fast.status, "completed")
