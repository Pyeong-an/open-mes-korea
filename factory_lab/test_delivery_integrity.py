"""Adverse inputs and recovery against local in-memory controllers only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import copy
from hashlib import sha256
import json
from pathlib import Path
import random
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from benchmark_memory import post
from journal import Journal
from maintenance_store import MaintenanceStore
from orders import Order
from plant import presets
from server import Handler, Lab, Studio
from telemetry import MesClient, receipt_json, wire_json
from test_lab import serve
from test_light import fetch
from test_orders import MemoryGateway


class DeliveryIntegrityTests(TestCase):
    def test_mutated_read_only_requests_preserve_state(self):
        studio = Studio()
        before = studio.snapshot()
        cfg = presets()[0]
        cfg.update(ops=dict(stops=[dict(id="s2", lane=1, at=23, duration=8)], parallel=dict(s2=2),
                            receipts=[dict(index=1, qty=10, at=100)]))
        commands = (
            ("/api/studio", dict(action="validate", config=cfg)),
            ("/api/plan", dict(action="compare", config=cfg, runs=2, due=175)),
            ("/api/plan", dict(action="schedule", workers=2, setup=1,
                               orders=[dict(config=cfg, quantity=2, due=100, release=1)])),
            ("/api/replay", dict(action="parse", csv="A,B")),
        )
        cases = (None, [], {}, False, True, "", -1, 0, 1, 1.2, 1e160, "\ud800", float("inf"),
                 float("nan"), [None], 2**4000)

        def variants(obj):
            for key in (range(len(obj)) if isinstance(obj, list) else obj):
                for value in cases:
                    clone = copy(obj)
                    clone[key] = value
                    yield clone
                if isinstance(obj[key], (dict, list)):
                    for child in variants(obj[key]):
                        clone = copy(obj)
                        clone[key] = child
                        yield clone

        for url, command in commands:
            for body in variants(command):
                response = post(studio, url, json.dumps(body).encode())
                self.assertIn(response.split(None, 2)[1], (b"200", b"400"), (url, body))
            self.assertEqual(studio.snapshot(), before)

    def test_duplicate_commands_and_nonfinite_numbers_never_mutate_studio(self):
        studio = Studio()
        before = studio.snapshot()
        for fields in [b'"action":"start","action":"edit"', b'"action":"edit","x":1e999',
                       b'"action":"edit","value":NaN', b'"action":"edit","cfg":{"k":0,"k":1}']:
            body = b'{"rev":"' + studio.rev.encode() + b'",' + fields + b'}'
            self.assertIn(b" 400 ", post(studio, "/api/studio", body).splitlines()[0])
            self.assertEqual(studio.snapshot(), before)
        with self.assertRaises(ValueError):
            wire_json(b"[" * 5000 + b"]" * 5000)

    def test_wrong_shape_truncated_and_ambiguous_receipts(self):
        client = MesClient("http://localhost:4100", "fixture")
        body = b"[]"
        fields = dict(run_id="a", tick=1, stored=15, sha256=sha256(body).hexdigest())
        valid = json.dumps(fields).encode()
        with patch("telemetry.http.client.HTTPConnection") as factory:
            response = factory.return_value.getresponse.return_value
            response.status = 200
            response.length = 0
            for value in (dict(fields, tick=True), dict(fields, stored=15.0), dict(fields, tick=1.0),
                          dict(fields, stored=False), dict(fields, tick=None)):
                response.read.return_value = json.dumps(value).encode()
                self.assertTrue(client.confirm("a", 1, body))
            for raw in (b'{"tick":0,' + valid[1:], valid.ljust(2049), b"[" * 1500 + b"]" * 1500):
                response.read.return_value = raw
                self.assertTrue(client.confirm("a", 1, body))
            response.read.return_value = valid
            response.length = 1
            self.assertTrue(client.confirm("a", 1, body))
            response.length = 0
            self.assertEqual(client.confirm("a", 1, body), "")
            self.assertEqual(receipt_json(response), fields)

    def test_false_does_not_confirm_zero_quantity(self):
        gateway = MemoryGateway()
        original = gateway.request

        def invalid(path, body=None):
            row = original(path, body)
            if not body and "rejected" in row:
                row["rejected"] = False
            return row

        gateway.request = invalid
        order = Order("a" * 32, gateway)
        order.sync()
        self.assertEqual(order.phase, "opening")
        self.assertTrue(order.error)
        self.assertIsNone(order.receipt)

    def test_first_counts_during_failed_save_are_recoverable(self):
        with closing(Journal(":memory:")) as journal, closing(MaintenanceStore(journal)) as store:
            def fail(db):
                journal.counters("x")
                store.status()
                raise RuntimeError("simulated storage failure")

            with self.assertRaises(RuntimeError):
                store.save(0, {}, extra=fail)
            self.assertEqual(store.status()["pending"], 0)
            self.assertEqual(journal.counters("x")["backlog"], 0)
            self.assertEqual(store.load(), (0, None))

    def test_outbox_projection_matches_sql_through_retries_restart_and_rollback(self):
        rng = random.Random(39)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            for _ in range(3):
                with closing(Journal(path)) as journal:
                    db = journal.db
                    for tick in range(1, 401):
                        run = rng.choice("abcd")
                        with db:
                            db.execute("INSERT OR IGNORE INTO outbox(run,tick,body) VALUES(?,?,?)",
                                       (run, tick, b"[]"))
                        if tick % 5:
                            seq, key, *_ = journal.next_frame()
                            journal.finish_frame(seq, key, False)
                            journal.finish_frame(seq, key, tick % 3 != 0)
                        if tick % 11 == 0:
                            db.execute("SAVEPOINT stop")
                            db.execute("DELETE FROM outbox")
                            self.assertEqual(journal.counters(run)["backlog"], 0)
                            db.execute("ROLLBACK TO stop")
                            db.execute("RELEASE stop")
                        n, delay = db.execute("SELECT count(*),coalesce(sum(delayed),0) FROM outbox WHERE run=?",
                                              (run,)).fetchone()
                        status = journal.counters(run)
                        self.assertEqual(status["pending"], (n - delay) * 15)
                        self.assertEqual(status["unconfirmed"], delay * 15)
                        self.assertEqual(status["backlog"], db.execute("SELECT count(*)*15 FROM outbox").fetchone()[0])

    def test_maintenance_projection_tracks_commits_not_attempts(self):
        with closing(MaintenanceStore()) as store:
            self.assertEqual(store.status()["accepted"], 0)
            db = store.db
            with db:
                db.executemany("INSERT INTO maintenance_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                               [(i, "x", "A", 1, str(i), 1, i, "open", b"{}", "pending") for i in range(100)])
            with self.assertRaises(RuntimeError), db:
                db.execute("UPDATE maintenance_events SET delivery='accepted'")
                self.assertEqual(store.status()["accepted"], 100)
                raise RuntimeError("rollback")
            self.assertEqual(store.status()["pending"], 100)
            with db:
                db.execute("UPDATE maintenance_events SET delivery='accepted' WHERE seq < 3")
            self.assertEqual(store.status()["pending"], 97)
            self.assertEqual(store.status()["accepted"], 3)

    def test_storage_failure_forces_refresh_even_if_tick_rolls_back(self):
        with closing(Journal(":memory:")) as journal:
            lab = Lab(Mock(), journal=journal)
            lab.sender.status.return_value = {"pending": 15}
            with serve(Handler, lab=lab) as port:
                _, headers, _ = fetch(port, "/api/state")
                with patch("journal.MAX_FRAMES", 1), self.assertRaises(sqlite3.Error):
                    lab.control(dict(action="inject", station="FEED-01"))
                status, _, raw = fetch(port, f"/api/state?after=1&run={lab.run_id}",
                                       **{"X-Lab-Revision": headers["X-Lab-Revision"]})
                self.assertEqual(status, 200)
                state = json.loads(raw)
                self.assertTrue(state["paused"] and state["storage_error"])
                self.assertEqual(state["tick"], 1)

    def test_racing_first_order_commands_commit_once(self):
        with closing(Journal(":memory:")) as journal:
            lab = Lab(journal=journal)
            with serve(Handler, lab=lab) as port:
                command = dict(action="start_order", run_id=lab.run_id)
                with ThreadPoolExecutor(4) as pool:
                    statuses = list(pool.map(lambda _: fetch(port, "/api/control", command)[0], range(12)))
            self.assertEqual(sorted(statuses), [200] + [400] * 11)
            restored = Lab(journal=journal)
            self.assertEqual(restored.run_id, lab.run_id)
            self.assertEqual(restored.order.snapshot(), lab.order.snapshot())
