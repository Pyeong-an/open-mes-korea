"""Repeatable recovery tests. No external packages, system services or network."""

from contextlib import closing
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
from server import Lab
from studio import Studio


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
