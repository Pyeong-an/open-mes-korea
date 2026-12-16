"""Regression checks for bounded storage, recovery and large HTTP responses."""

from contextlib import closing
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from benchmark_memory import csv_sample, decode, post
from journal import Journal, encode
from orders import ReceiptError
from plant import Plant, presets
import replay
from server import History, Lab, ROW, SAMPLES, STATUS_CODE
from studio import Studio


class MemoryTests(TestCase):
    def test_ring_keeps_the_exact_last_600_frames_across_restarts(self):
        with closing(Journal(":memory:")) as journal:
            lab = Lab(journal=journal)
            reference = []
            for tick in range(1, 1204):
                if tick > 1:
                    lab.step()
                frame = lab.frame
                rows = b"".join(
                    ROW.pack(*(s[k] for k in SAMPLES), STATUS_CODE[s["status"]],
                             s["fault"], s["running"], -1 if s["eta"] is None else s["eta"])
                    for s in frame["stations"]
                )
                reference.append((frame["tick"], frame["produced"], rows))
                if frame["tick"] in (600, 601, 1200, 1203):
                    self.assertEqual(lab.history.latest(), reference[-1])
                    self.assertEqual(list(lab.history), reference[-600:])
                    self.assertEqual(list(lab.history.recent(120)), reference[-120:])
                    self.assertEqual(list(lab.history.recent(0)), [])
            restored = Lab(journal=journal)
            self.assertEqual(lab.history, restored.history)
            self.assertEqual(lab.export(), restored.export())
            self.assertEqual(lab.snapshot()["series"], restored.snapshot()["series"])
            restored.step()
            self.assertEqual(list(restored.history)[:-1], reference[-599:])
            self.assertEqual(restored.history.latest()[0], 1204)

    def test_invalid_sample_never_gets_silently_padded_or_truncated(self):
        with self.assertRaises(ValueError):
            History([(1, 0, b"")])
        with self.assertRaises(ValueError):
            History([(1, 0, bytes(500))])

    def check_response(self, studio, path, command, expected):
        for compressed in (False, True):
            response = post(studio, path, encode(command).encode(), compressed)
            self.assertEqual(b"Content-Encoding: gzip" in response, compressed)
            self.assertEqual(decode(response), encode(expected).encode())

    def test_replay_preserves_order_flags_bom_and_batch_boundaries(self):
        lines = csv_sample().splitlines()
        for n in (255, 256, 257, 512, 513):
            with self.subTest(n=n):
                text = "\ufeff" + "\r\n".join(lines[:n] + [lines[1]])
                cmd = dict(action="parse", csv=text)
                expected = replay.execute(cmd)
                self.assertIn("duplicate", expected["summary"]["flags"])
                self.check_response(Studio(), "/api/replay", cmd, expected)
        invalid = json.dumps(dict(action="parse", csv=text + "\ninvalid")).encode()
        self.assertIn(b" 400 ", post(Studio(), "/api/replay", invalid).split(b"\r\n")[0])

    def test_lot_export_read_only_and_oversize_publish_rejected_before_expansion(self):
        gateway = Mock()
        studio = Studio(gateway=gateway)
        cfg = dict(presets()[0], target=513, ops=dict(pickup=1))
        for material in cfg["materials"]:
            material["stock"] = 3000
        studio.plant = Plant(cfg)
        studio.plant.advance(100000)
        self.assertEqual(studio.plant.ops.shipment_count, 513)
        before = studio.snapshot()
        command = dict(action="trace", rev=studio.rev)
        expected = dict(trace=studio.plant.lot_report())
        self.check_response(studio, "/api/studio", command, expected)
        self.assertEqual(studio.snapshot(), before)
        with patch.object(studio.plant, "lot_report", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                studio.control(dict(command, rev="old"))
            with self.assertRaises(ReceiptError):
                studio.control(dict(action="publish", rev=studio.rev))
        gateway.save_experiment.assert_not_called()

    def test_many_receipts_can_feed_one_shipment(self):
        studio = Studio()
        cfg = dict(presets()[0], target=513, defect_pct=0, ops=dict(pickup=0))
        cfg["materials"][0].update(stock=0, per_unit=1)
        cfg["materials"][1]["stock"] = 3000
        studio.plant = Plant(cfg)
        for _ in range(513):
            studio.plant.receive(0, 1)
        studio.plant.advance(100000)
        trace = studio.plant.lot_report()
        self.assertEqual(len(trace["shipments"]), 1)
        self.assertGreater(len(trace["shipments"][0]["inputs"]), 512)
        self.check_response(studio, "/api/studio", dict(action="trace", rev=studio.rev),
                            dict(trace=trace))

    def test_recovery_preserves_every_scan_across_query_batches(self):
        with closing(Journal(":memory:")) as journal:
            studio = Studio(journal=journal)
            cfg = dict(presets()[0], ops=dict(pickup=1))
            studio.control(dict(action="start", rev=studio.rev, config=cfg))
            for _ in range(130):
                studio.control(dict(action="receive", rev=studio.rev, index=0, qty=2))
            actions = journal.read_studio()[2]
            self.assertEqual(len(actions), 131)
            actions[1]["qty"] = 0
            self.assertEqual(actions[2]["qty"], 2)
            restored = Studio(journal=journal)
            self.assertEqual(studio.plant.lot_report(), restored.plant.lot_report())
