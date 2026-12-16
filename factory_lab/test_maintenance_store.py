"""Durability tests independent of Docker and any live MES."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from journal import Journal
from maintenance_store import KEY, MaintenanceStore, confirm_event, encode_event
from telemetry import MesClient
from verify_maintenance import events


class MaintenanceStoreTest(unittest.TestCase):
    def setUp(self):
        self.run = "a" * 32
        self.rows = events(self.run, "b" * 32)
        self.client = MesClient("http://127.0.0.1:4100", "test")
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "lab.sqlite3"

    def test_state_and_revisions_are_restored_without_resending_offline_history(self):
        with closing(Journal(self.path)) as journal, closing(MaintenanceStore(journal)) as store:
            self.assertEqual(store.load(), (0, None))
            self.assertEqual(store.save(0, {"done": True}, self.rows), 1)
            self.assertEqual(store.save(0, {"id": 7}, scope="studio"), 1)
            self.assertIsNone(store.worker)
            self.assertEqual(store.status(), dict(enabled=False, durable=True, pending=0,
                                                  accepted=0, error=""))
        with closing(Journal(self.path)) as journal, closing(MaintenanceStore(journal)) as store:
            self.assertEqual(store.load("line"), (1, {"done": True}))
            self.assertEqual(store.load("studio"), (1, {"id": 7}))
            self.assertEqual(store.history(self.run), self.rows)
            store.save(1, {}, [dict(self.rows[0], run_id="c" * 32)])
            self.assertNotEqual(store.history(limit=1)[0]["run_id"], self.run)
            self.assertEqual(store.history(self.run, 2), self.rows[-2:])
            self.assertEqual(store.history("other"), [])
            self.assertEqual(store.status()["pending"], 0)

    def test_duplicate_canonical_event_is_idempotent_but_changed_body_rolls_back_batch(self):
        with closing(MaintenanceStore()) as store:
            row = self.rows[0]
            store.save(0, {}, [row, dict(reversed(row.items()))])
            with self.assertRaisesRegex(ValueError, "충돌"):
                store.save(1, {"changed": True}, [self.rows[1], dict(row, model="other")])
            self.assertEqual(store.load(), (1, {}))
            self.assertEqual(store.history(), [row])
            self.assertFalse(store.status()["durable"])

    def test_no_approval_skip_reversal_gap_reopen_or_implicit_early_close(self):
        with closing(MaintenanceStore()) as store:
            stream = self.rows
            bad_sequences = [
                [stream[1]],
                [stream[0], dict(stream[1], status="repairing")],
                [stream[0], dict(stream[1], revision=3)],
                [stream[0], dict(stream[1], tick=0)],
                [stream[0], dict(stream[1], status="closed")],
                stream[:10] + [dict(stream[9], revision=11, status="open")],
                stream + [dict(stream[-1], revision=4, status="closed")],
            ]
            for sequence in bad_sequences:
                with self.subTest(last=sequence[-1]), self.assertRaises(ValueError):
                    store.save(0, {}, sequence)
            self.assertEqual(store.history(), [])
            store.save(0, {}, [stream[0], dict(stream[1], status="closed", reason="관측 종료")])

    def test_invalid_input_never_commits_or_queues(self):
        with closing(MaintenanceStore(client=self.client)) as store:
            for change in [
                dict(run_id="other"), dict(equipment_id=""), dict(equipment_id="x\0y"),
                dict(lane=True), dict(lane=0), dict(revision=2.0), dict(tick=-1),
                dict(status="unknown"), dict(status="deferred", revisit=10),
                dict(status="rejected", reason=" "), dict(evidence=[]),
                dict(evidence={"risk": float("nan")}), dict(model=" "),
                dict(model="가" * 8_000),
            ]:
                with self.subTest(fields=list(change)), self.assertRaises(ValueError):
                    store.save(0, {}, [dict(self.rows[0], **change)])
            self.assertIsNone(store.worker)
            self.assertEqual(store.load(), (0, None))

    def test_concurrent_approval_wins_exactly_once(self):
        with closing(MaintenanceStore()) as store:
            store.save(0, {"approved": False}, self.rows[:5])
            barrier = threading.Barrier(2)
            effects = []

            def approve(_):
                version, _ = store.load()
                barrier.wait(timeout=5)
                try:
                    return store.save(version, {"approved": True}, self.rows[5:7],
                                      extra=lambda db: effects.append(1))
                except ValueError:
                    return 0

            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(sorted(pool.map(approve, range(2))), [0, 2])
            self.assertEqual(effects, [1])
            self.assertEqual(store.history(), self.rows[:7])

    def test_studio_callback_failure_rolls_back_snapshot_events_and_command(self):
        def fail(db):
            db.execute("INSERT INTO commands(action,data) VALUES ('ops','{}')")
            raise sqlite3.OperationalError("full disk")

        with closing(Journal(self.path, 4100)) as journal:
            with closing(MaintenanceStore(journal, self.client)) as store:
                with self.assertRaises(sqlite3.OperationalError):
                    store.save(0, {}, self.rows, scope="studio", extra=fail)
                self.assertEqual(store.load("studio"), (0, None))
                self.assertEqual(store.history(), [])
                self.assertEqual(store.status()["pending"], 0)
                self.assertIsNone(store.worker)
            self.assertFalse(journal.db.execute("SELECT * FROM commands").fetchall())
            with closing(MaintenanceStore(journal)) as store, self.assertRaises(ValueError):
                with journal.lock, journal.db:
                    journal.db.execute("INSERT INTO commands(action,data) VALUES ('ops','{}')")
                    store.save(0, {}, self.rows, scope="studio")
                    raise ValueError("outer transaction failed")
            self.assertFalse(journal.db.execute("SELECT * FROM commands").fetchall())
            with closing(MaintenanceStore(journal)) as fresh:
                self.assertEqual(fresh.history(), [])
                self.assertEqual(fresh.load("studio"), (0, None))

    def test_conflict_keeps_ordered_outbox_and_resumes_on_restart(self):
        attempted = threading.Event()

        def conflict(client, body):
            attempted.set()
            return "HTTP 409"

        with patch("maintenance_store.confirm_event", side_effect=conflict) as first:
            with closing(Journal(self.path, 4100)) as journal, closing(MaintenanceStore(journal, self.client)) as store:
                store.save(0, {}, self.rows)
                self.assertTrue(attempted.wait(3))
                end = time.monotonic() + 3
                while not store.status()["error"] and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertEqual(store.status()["error"], "HTTP 409")
                self.assertEqual(store.status()["pending"], len(self.rows))
                self.assertEqual(first.call_args.args[1], encode_event(self.rows[0]))
        with patch("maintenance_store.confirm_event", return_value="") as resumed:
            with closing(Journal(self.path, 4100)) as journal, closing(MaintenanceStore(journal, self.client)) as store:
                deadline = time.monotonic() + 3
                while store.status()["pending"] and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(store.status()["accepted"], len(self.rows))
                self.assertEqual([call.args[1] for call in resumed.call_args_list],
                                 [encode_event(row) for row in self.rows])
                store.save(1, {}, self.rows)
                self.assertEqual(store.status()["pending"], 0)
                self.assertEqual(store.history(), self.rows)

    def test_receipt_requires_every_identity_field_and_digest(self):
        row = self.rows[0]
        body = encode_event(row)
        receipt = {key: row[key] for key in KEY}
        receipt["sha256"] = sha256(body).hexdigest()
        with patch("maintenance_store.http.client.HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            for status in (202, 409, 422):
                response.status = status
                self.assertIn(str(status), confirm_event(self.client, body))
            response.status = 200
            for field in receipt:
                response.read.return_value = json.dumps(dict(receipt, **{field: None})).encode()
                self.assertTrue(confirm_event(self.client, body))
            for data in (None, {}, dict(receipt, lane=True), dict(receipt, revision=1.0)):
                response.read.return_value = json.dumps(data).encode()
                self.assertTrue(confirm_event(self.client, body))
            response.read.return_value = json.dumps(receipt).encode()
            self.assertEqual(confirm_event(self.client, body), "")
            response.read.side_effect = TimeoutError()
            self.assertTrue(confirm_event(self.client, body))


if __name__ == "__main__":
    unittest.main()
