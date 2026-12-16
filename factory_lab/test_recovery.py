"""Repeatable recovery tests. No external packages, system services or network."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from journal import Journal, ReliableSender
from orders import ReceiptError
from plant import Plant, presets
from planner import execute
from server import Lab
from studio import Studio
from telemetry import MesClient


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "lab.sqlite3"

    def test_studio_preserves_inventory_quality_and_receipt(self):
        gateway = Mock()
        gateway.save_experiment.return_value = {"result_id": "stored"}
        cfg = dict(presets()[0], ops=dict(quality="hold", success_pct=100))
        with closing(Journal(self.path)) as journal:
            session = Studio(gateway, journal)
            session.control(dict(action="start", config=cfg, rev=session.rev))
            for seconds in (23, 17, 20):
                before = session.control(dict(action="advance", seconds=seconds, rev=session.rev))
            self.assertEqual(len(journal.read_studio()[2]), 2)
            self.assertEqual((before["plant"]["started"], before["plant"]["good"]), (13, 4))
        with closing(Journal(self.path)) as journal:
            session = Studio(gateway, journal)
            self.assertEqual(session.load()["plant"], before["plant"])
            self.assertEqual(session.run_id, before["run_id"])
            with self.assertRaises(ValueError):
                session.control(dict(action="advance", seconds=1, rev=before["rev"]))
            session.control(dict(action="advance", seconds=900, rev=session.rev))
            session = Studio(gateway, journal)
            self.assertEqual(session.plant.ops.hold, 7)
            session.control(dict(action="ops", kind="resolve", decision="rework", rev=session.rev))
            session.control(dict(action="advance", seconds=900, rev=session.rev))
            reference = Plant(cfg)
            reference.advance(960)
            reference.operate(dict(kind="resolve", decision="rework"))
            reference.advance(900)
            session.control(dict(action="publish", rev=session.rev))
            recovered = Studio(gateway, journal)
            self.assertEqual(recovered.plant.snapshot(), reference.snapshot())
            self.assertEqual(recovered.plant.lot_report(), reference.lot_report())
            self.assertEqual(recovered.receipt, {"result_id": "stored"})
            recovered.control(dict(action="publish", rev=recovered.rev))
            gateway.save_experiment.assert_called_once()
            recovered.control(dict(action="edit", rev=recovered.rev))
            self.assertIsNone(Studio(gateway, journal).plant)

    def test_replay_validates_snapshot_and_rejects_wrong_server(self):
        with closing(Journal(self.path, 4100)) as journal:
            session = Studio(journal=journal)
            session.control(dict(action="start", config=presets()[0], rev=session.rev))
            with self.assertRaises(ValueError):
                session.control(dict(action="advance", seconds=4, qty=float("nan"), rev=session.rev))
            self.assertEqual(session.plant.tick, 0)
            with journal.db:
                journal.db.execute("INSERT INTO commands(action,data) VALUES('advance',?)",
                                   (json.dumps({"seconds": 1}),))
            with self.assertRaisesRegex(ValueError, "복구"):
                Studio(journal=journal)
        with self.assertRaisesRegex(ValueError, "MES"):
            Journal(self.path, 4101)

    def test_parallel_outage_restarts_on_the_selected_lane(self):
        with closing(Journal(self.path)) as journal:
            session = Studio(journal=journal)
            cfg = next(p for p in session.load()["presets"] if p.get("ops", {}).get("parallel"))
            session.control(dict(action="start", rev=session.rev, config=cfg))
            session.control(dict(action="advance", rev=session.rev, seconds=53))
            session.control(dict(action="ops", rev=session.rev, kind="repair",
                                 index=2, lane=3, duration=77))
            session.control(dict(action="advance", rev=session.rev, seconds=15))
            saved = session.plant.snapshot()
            recovered = Studio(journal=journal)
            self.assertEqual(saved, recovered.plant.snapshot())
            self.assertEqual(session.run_id, recovered.run_id)
            slot = recovered.plant.ops.slots[2, 3]
            self.assertEqual(recovered.plant.ops.down[slot], 15)
            reference = Plant(cfg)
            reference.advance(53)
            reference.operate(dict(kind="repair", index=2, lane=3, duration=77))
            reference.advance(2000)
            recovered.control(dict(action="advance", rev=recovered.rev, seconds=2000))
            self.assertEqual(recovered.plant.status, "completed")
            self.assertEqual(recovered.plant.snapshot(), reference.snapshot())
            self.assertEqual(recovered.plant.lot_report(), reference.lot_report())

    def test_delayed_receipt_from_the_ui_survives_an_interrupted_wait(self):
        with closing(Journal(self.path)) as journal:
            session = Studio(journal=journal)
            cfg = next(p for p in session.load()["presets"] if p.get("ops", {}).get("receipts"))
            session.control(dict(action="start", rev=session.rev, config=cfg))
            session.control(dict(action="advance", rev=session.rev, seconds=3600))
            session = Studio(journal=journal)
            session.control(dict(action="advance", rev=session.rev, seconds=3600))
            self.assertEqual((session.plant.tick, session.plant.shipped), (3842, 15))
            self.assertEqual(session.plant.ops.stock_wait, 3600)

    def test_camera_trace_keeps_serial_and_recheck_after_recovery(self):
        for choice in ("scrap", "rework"):
            cfg = dict(presets()[0], ops=dict(quality="hold", success_pct=100,
                                               camera=True, warehouse=3, pickup=60))
            with self.assertRaisesRegex(ValueError, "카메라"):
                execute(dict(config=cfg, action="compare", runs=2, due=400))
            with closing(Journal(self.path)) as journal:
                lab = Studio(journal=journal)
                lab.control(dict(action="start", rev=lab.rev, config=cfg))
                lab.control(dict(action="advance", rev=lab.rev, seconds=600))
                self.assertEqual(lab.plant.ops.hold, 7)
                image = lab.control(dict(action="image", index=6, rev=lab.rev))
                self.assertTrue(image["image"].startswith("data:image/png;base64,iVBOR"))
                lab = Studio(journal=journal)
                lab.control(dict(action="ops", kind="resolve", decision=choice, rev=lab.rev))
                lab.control(dict(action="advance", seconds=900, rev=lab.rev))
                self.assertEqual(lab.plant.status, "completed")
                fresh = Studio(journal=journal)
                self.assertEqual(fresh.control(dict(action="image", index=6, rev=fresh.rev)), image)
                report = fresh.control(dict(action="trace", rev=fresh.rev))["trace"]
                self.assertEqual(report, lab.plant.lot_report())
                camera = report["camera"]
                checks = [e for e in camera["inspections"] if e["serial"] == 7]
                self.assertEqual([e["rejected"] for e in checks],
                                 [True] if choice == "scrap" else [True, False])
                packed = [s["serial"] for s in camera["samples"] if s["station"] == "s4"]
                self.assertEqual(len(packed), 20)
                self.assertEqual(7 in packed, choice == "rework")
                self.assertEqual(len(set(packed)), 20)
                lab.control(dict(action="edit", rev=lab.rev))

    def test_vision_resume_is_identical_to_uninterrupted_order(self):
        reference = Lab()
        reference.control(dict(action="start_order", run_id=reference.run_id))
        with closing(Journal(self.path)) as journal:
            lab = Lab(journal=journal)
            lab.control(dict(action="start_order", run_id=lab.run_id))
            ident = lab.run_id
            for _ in range(153):
                lab.step()
            self.assertEqual(lab.frame["tick"], 154)
        with closing(Journal(self.path)) as journal:
            lab = Lab(seed=777, journal=journal)
            self.assertTrue(lab.paused and lab.restored)
            self.assertEqual(lab.run_id, ident)
            lab.control(dict(action="pause", value=False))
            for line in (reference, lab):
                for _ in range(410):
                    line.step()
            self.assertEqual(lab.frame["tick"], 410)
            self.assertEqual(lab.frame, reference.frame)
            self.assertEqual(lab.history, reference.history)
            self.assertEqual(lab.events, reference.events)
            self.assertEqual(lab.order.snapshot(), reference.order.snapshot())
            self.assertEqual(lab.inspection_csv().replace(ident.encode(), b"ID"),
                             reference.inspection_csv().replace(reference.run_id.encode(), b"ID"))
            self.assertEqual(lab.order.defects, [17, 52, 88])

    def test_pending_order_uses_same_id_after_lost_receipt(self):
        gateway = Mock()
        gateway.sync.side_effect = [ReceiptError("timeout"), {"work_order_id": "w"}]
        with closing(Journal(self.path)) as journal:
            lab = Lab(gateway=gateway, journal=journal)
            lab.control(dict(action="start_order", run_id=lab.run_id))
            ident = lab.run_id
            self.assertTrue(lab.paused)
            restored = Lab(gateway=gateway, journal=journal)
            restored.control(dict(action="retry_order", run_id=ident))
            self.assertEqual(restored.order.phase, "running")
            self.assertEqual([call.args[0].run_id for call in gateway.sync.call_args_list], [ident, ident])

    def test_durable_frames_survive_lost_reply_restart_and_run_change(self):
        attempted = threading.Event()
        bodies = []

        def lose_response(run, tick, body):
            bodies.append((run, tick, body))
            attempted.set()
            return "timeout"

        client = Mock()
        client.confirm.side_effect = lose_response
        with closing(Journal(self.path)) as journal, closing(ReliableSender(client, journal)) as sender:
            lab = Lab(sender, journal=journal)
            ident = lab.run_id
            self.assertTrue(attempted.wait(3))
            lab.control(dict(action="reset"))
            other = lab.run_id
            self.assertNotEqual(ident, other)
        client.confirm.side_effect = None
        client.confirm.return_value = ""
        client.confirm.reset_mock()
        with closing(Journal(self.path)) as journal:
            self.assertEqual(journal.counters(ident)["unconfirmed"], 15)
            self.assertEqual(journal.counters(other)["backlog"], 30)
            with closing(ReliableSender(client, journal)) as sender:
                restored = Lab(sender, journal=journal)
                deadline = time.monotonic() + 3
                while sender.status()["backlog"] and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(sender.status()["backlog"], 0)
                self.assertEqual(restored.run_id, other)
                self.assertEqual(sender.status()["accepted"], 15)
                self.assertEqual(journal.counters(ident)["accepted"], 15)
                self.assertEqual(client.confirm.call_args_list[0].args, bodies[0])
                self.assertEqual(client.confirm.call_count, 2)

    def test_partial_ambiguous_or_foreign_receipt_is_not_confirmation(self):
        client = MesClient("http://127.0.0.1:4100", "test-token")
        body = b'[{"tick":1}]'
        receipt = dict(run_id="current", tick=1, stored=15, sha256=hashlib.sha256(body).hexdigest())
        with patch("telemetry.http.client.HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            for status, data in [(202, {"accepted": 15}), (429, {"accepted": 7}),
                                 (200, dict(receipt, stored=7)), (200, dict(receipt, tick=2)),
                                 (200, dict(receipt, sha256="other")),
                                 (200, dict(receipt, run_id="previous")), (200, None)]:
                response.status = status
                response.read.return_value = json.dumps(data).encode()
                self.assertTrue(client.confirm("current", 1, body))
            response.read.return_value = json.dumps(receipt).encode()
            self.assertEqual(client.confirm("current", 1, body), "")

    def test_uncertain_completion_restores_with_same_order_and_only_one_final_tick(self):
        gateway = Mock()
        gateway.sync.side_effect = [{"work_order_id": "w"}, ReceiptError("dropped"),
                                    {"work_order_id": "w", "result_id": "same"}]
        with closing(Journal(self.path)) as journal:
            lab = Lab(Mock(), gateway=gateway, journal=journal)
            lab.control(dict(action="start_order", run_id=lab.run_id))
            for _ in range(410):
                lab.step()
            self.assertEqual(lab.order.phase, "closing")
            self.assertEqual(journal.counters(lab.run_id)["pending"], 6150)
            restored = Lab(Mock(), gateway=gateway, journal=journal)
            self.assertTrue(restored.paused and restored.order.error)
            restored.control(dict(action="retry_order", run_id=lab.run_id))
            self.assertEqual(restored.order.phase, "completed")
            self.assertEqual(journal.counters(lab.run_id)["pending"], 6150)
            self.assertEqual(restored.order.receipt["result_id"], "same")
            final = Lab(Mock(), gateway=gateway, journal=journal)
            self.assertEqual(final.order.snapshot(), restored.order.snapshot())
            self.assertEqual(gateway.sync.call_count, 3)

    def test_full_queue_rolls_back_current_tick_and_fault_injection(self):
        with closing(Journal(self.path)) as journal:
            lab = Lab(Mock(), journal=journal)
            frame = lab.frame
            with patch("journal.MAX_FRAMES", 1), self.assertRaises(sqlite3.OperationalError):
                lab.control(dict(action="inject", station="PRESS-02"))
            self.assertEqual(lab.frame, frame)
            self.assertTrue(lab.paused and lab.storage_error)
            self.assertFalse(lab.trials)
            self.assertEqual(journal.counters(lab.run_id)["backlog"], 15)
            lab.control(dict(action="inject", station="PRESS-02"))
            self.assertEqual(lab.frame["tick"], 2)
            self.assertIn("PRESS-02", Lab(journal=journal).trials)


if __name__ == "__main__":
    unittest.main()
