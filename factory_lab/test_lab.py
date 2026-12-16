"""Exercise the browser API and the EXT-1 wire contract on ephemeral loopback ports."""

import csv
import io
import json
import threading
import unittest
from contextlib import ExitStack, contextmanager
from datetime import datetime
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from server import Handler, Lab
from telemetry import MesClient, Sender


@contextmanager
def serve(handler, **attrs):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as httpd:
        for name, value in attrs.items():
            setattr(httpd, name, value)
        worker = threading.Thread(target=httpd.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            worker.join()


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        rows = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), rows))
        status, accepted = self.server.answer(len(self.server.calls))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps({"accepted": accepted}).encode())


class DeliveryTests(unittest.TestCase):
    def test_real_http_partial_batch_is_not_replayed(self):
        calls = []
        with serve(Receiver, calls=calls, answer=lambda n: (429, 7)) as port:
            sender = Sender(MesClient(f"http://localhost:{port}", "test-token"))
            try:
                lab = Lab(sender)
            finally:
                sender.close()
        self.assertEqual(len(calls), 1)
        path, auth, rows = calls[0]
        self.assertEqual((path, auth), ("/ingest/equipment", "Bearer test-token"))
        pairs = {(s["id"], key) for s in lab.frame["stations"]
                 for key in ["temp", "vibration", "noise", "power", "anomaly_score"]}
        self.assertEqual({(r["equipment_id"], r["metric_key"]) for r in rows}, pairs)
        self.assertEqual(len(rows), 15)
        for row in rows:
            self.assertEqual(row["meta"], {"run_id": lab.run_id, "tick": 1, "simulated": True})
            self.assertIsNotNone(datetime.fromisoformat(row["measured_at"]).tzinfo)
        status = sender.status()
        self.assertEqual((status["accepted"], status["unconfirmed"], status["pending"]), (7, 8, 0))
        self.assertIn("429", status["error"])

    def test_reset_ignores_inflight_response_from_old_run(self):
        entered, release = threading.Event(), threading.Event()

        def delayed_response(n):
            if n == 1:
                entered.set()
                release.wait(timeout=2)
                return 429, 3
            return 202, 15

        calls = []
        with serve(Receiver, calls=calls, answer=delayed_response) as port:
            sender = Sender(MesClient(f"http://127.0.0.1:{port}", "test-token"))
            try:
                lab = Lab(sender)
                old_id = lab.run_id
                self.assertTrue(entered.wait(timeout=2))
                for _ in range(sender.pending.maxsize + 1):
                    lab.step()
                self.assertEqual(sender.status()["unconfirmed"], 15)
                lab.control({"action": "reset"})
                self.assertNotEqual(old_id, lab.run_id)
            finally:
                release.set()
                sender.close()
        self.assertEqual([batch[0]["meta"]["run_id"] for _, _, batch in calls],
                         [old_id, lab.run_id])
        self.assertEqual(sender.status(), dict(enabled=True, accepted=15, pending=0,
                                               unconfirmed=0, error=""))

    def test_reject_invalid_urls_and_bad_receipts(self):
        for url in ["https://example.org:4000", "http://localhost", "http://localhost:4000/path"]:
            with self.assertRaises(ValueError):
                MesClient(url, "test-token")
        replies = [(202, True), (202, -1), (202, 2), (401, 1)]
        with serve(Receiver, calls=[], answer=lambda n: replies[n - 1]) as port:
            client = MesClient(f"http://localhost:{port}", "test-token")
            for _ in replies:
                count, error = client.send([{}])
                self.assertEqual(count, 0)
                self.assertTrue(error)


class ExperimentTests(unittest.TestCase):
    def test_detection_delay_and_production_gap(self):
        lab = Lab()
        for _ in range(40):
            lab.step()
            self.assertEqual(lab.frame["produced"], lab.frame["nominal"])
        onset = lab.frame["tick"]
        lab.control({"action": "inject", "station": "PRESS-02"})
        for _ in range(58):
            lab.step()
        result = lab.snapshot()
        trial = result["trials"]["PRESS-02"]
        self.assertEqual(trial["onset"], onset)
        self.assertTrue(0 < trial["detected"] < trial["critical"] < 40)
        self.assertLess(result["produced"], result["nominal"])
        lab.control({"action": "repair", "station": "PRESS-02"})
        self.assertEqual(lab.snapshot()["trials"]["PRESS-02"],
                         dict(trial, repaired=result["tick"]))
        lab.control({"action": "reset"})
        self.assertEqual(lab.snapshot()["trials"], {})


class ApiTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.lab = Lab()
        self.port = stack.enter_context(serve(Handler, lab=self.lab))

    def request(self, path, body=None, expected=200, mime="application/json"):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request("GET" if body is None else "POST", path, body, {"Content-Type": mime})
            response = conn.getresponse()
            self.assertEqual(response.status, expected)
            data = response.read()
            if response.getheader("Content-Type").startswith("application/json"):
                return json.loads(data)
            return data
        finally:
            conn.close()

    def test_controls_and_csv(self):
        def apply(action, **fields):
            return self.request("/api/control", json.dumps(dict(action=action, **fields)))

        start = self.request("/api/state")
        self.assertTrue(apply("pause", value=True)["paused"])
        self.assertEqual(apply("speed", value=4)["speed"], 4)
        self.assertTrue(apply("inject", station="PRESS-02")["stations"][1]["fault"])
        self.assertFalse(apply("repair", station="PRESS-02")["stations"][1]["fault"])
        data = self.request("/data.csv").decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(data)))
        self.assertEqual({r["run_id"] for r in rows}, {start["run_id"]})
        self.assertEqual([r["injected_fault"] for r in rows if r["equipment_id"] == "PRESS-02"],
                         ["False", "True", "False"])
        self.assertNotEqual(apply("reset")["run_id"], start["run_id"])

    def test_invalid_commands_leave_state_intact(self):
        start = self.request("/api/state")
        for body in ["[", "[]", "{}", " " * 513, '{"action":"speed","value":true}',
                     '{"action":"pause","value":1}', '{"action":"inject","station":"UNKNOWN"}']:
            self.request("/api/control", body, 400)
        self.request("/api/control", '{"action":"reset"}', 400, "text/plain")
        self.request("/unknown", expected=404)
        self.assertEqual(self.request("/api/state"), start)

    def test_order_closes_the_line_and_retains_inspection_evidence(self):
        start = self.request("/api/state")
        command = json.dumps(dict(action="start_order", run_id=start["run_id"]))
        state = self.request("/api/control", command)
        self.request("/api/control", command, 400)
        self.request("/api/control", '{"action":"reset"}', 400)
        self.assertEqual(state["speed"], 16)
        self.assertEqual(state["order"]["checked"], 0)
        self.assertFalse(state["order"]["connected"])
        self.request(f'/inspection/{state["run_id"]}/1.png', expected=404)

        # Advance the test clock without sleeping. Extra ticks must not overproduce.
        for _ in range(425):
            self.lab.step()
        state = self.request("/api/state")
        self.assertEqual(state["tick"], 410)
        order = state["order"]
        self.assertEqual(order["phase"], "completed")
        self.assertTrue(state["paused"])
        self.assertEqual((order["checked"], order["good"], order["extra"]), (103, 100, 3))
        self.assertEqual(order["defects"], [17, 52, 88])
        self.request("/api/control", '{"action":"pause","value":false}', 400)
        base = f'/inspection/{state["run_id"]}/'
        self.assertTrue(self.request(base + "17.png").startswith(b"\x89PNG"))
        self.request(base + "104.png", expected=404)
        rows = list(csv.DictReader(io.StringIO(self.request(base + "results.csv").decode("utf-8-sig"))))
        self.assertEqual(len(rows), 103)
        self.assertEqual([int(r["index"]) for r in rows if r["decision"] == "NG"], [17, 52, 88])
        self.request("/api/control", '{"action":"reset"}')
        self.request(base + "17.png", expected=404)


if __name__ == "__main__":
    unittest.main()
