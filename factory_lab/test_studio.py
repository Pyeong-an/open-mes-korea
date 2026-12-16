"""Exercise the studio HTTP contract and exactly-once publication boundary."""
import json
import unittest
from http.client import HTTPConnection
from unittest.mock import Mock

from orders import ReceiptError
from server import Handler, Lab
from test_lab import serve


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock()
        self.lab = Lab(gateway=self.gateway)
        self.server = serve(Handler, lab=self.lab)
        self.port = self.server.__enter__()
        self.addCleanup(self.server.__exit__, None, None, None)
        self.rev = None
        self.start = self.api()
        self.cfg = self.start["presets"][0]

    def api(self, action=None, code=200, **fields):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            if action:
                payload = dict(action=action, rev=self.rev)
                payload.update(fields)
                conn.request("POST", "/api/studio", json.dumps(payload),
                             {"Content-Type": "application/json"})
            else:
                conn.request("GET", "/api/studio")
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, code, data)
            if "rev" in data:
                self.rev = data["rev"]
            return data
        finally:
            conn.close()

    def test_stale_or_invalid_requests_do_not_mutate_a_run(self):
        start = self.api("start", config=self.cfg)
        self.api("start", config=self.cfg, code=400)
        self.api("advance", seconds=True, code=400)
        self.api("advance", seconds=3601, code=400)
        self.api("advance", seconds=2, rev=self.start["rev"], code=400)
        self.api("publish", code=400)
        self.assertEqual(self.rev, start["rev"])
        self.assertEqual(self.api()["plant"], start["plant"])
        self.gateway.save_experiment.assert_not_called()

    def test_stockout_completion_and_retry(self):
        self.cfg["materials"][0]["stock"] = 0
        start = self.api("start", config=self.cfg)
        self.assertEqual(start["plant"]["status"], "waiting")
        self.api("receive", index=0, qty=25)
        s = self.api("advance", seconds=3600)
        self.assertEqual(s["plant"]["status"], "completed")
        self.assertEqual(s["plant"]["shipped"], 20)
        receipt = {"result_id": "verified"}
        self.gateway.save_experiment.side_effect = [ReceiptError("lost"), receipt]
        self.api("publish", code=502)
        self.assertIsNone(self.api()["receipt"])
        self.assertEqual(self.api("publish")["receipt"], receipt)
        self.assertEqual(self.api("publish")["receipt"], receipt)
        self.assertEqual(self.gateway.save_experiment.call_count, 2)
        self.gateway.save_experiment.assert_called_with(
            start["run_id"], self.cfg["name"], s["plant"]["target"], s["plant"]["rejected"])
        self.assertIsNone(self.api("edit")["plant"])
        self.assertIsNone(self.api()["receipt"])

    def test_validate_is_read_only_and_keeps_original_lab_independent(self):
        old = self.lab.snapshot()
        self.api("validate", config={"stations": []}, code=400)
        self.assertEqual(self.api("validate", config=self.cfg)["config"], self.cfg)
        self.api("start", config=self.cfg)
        self.api("advance", seconds=65)
        s = self.api("ship", qty=1)
        self.assertEqual(s["plant"]["shipped"], 1)
        self.assertEqual(s["plant"]["economics"]["sales"], self.cfg["price"])
        self.assertEqual(old, self.lab.snapshot())
