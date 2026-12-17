"""Compatibility and idle behaviour of the low-resource server."""
import gzip
import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import Mock

from server import FactoryServer, Handler, Lab
from test_lab import serve
from vision import inspect_piece


def fetch(port, path, payload=None, **headers):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        if payload is not None:
            headers["Content-Type"] = "application/json"
            conn.request("POST", path, json.dumps(payload), headers)
        else:
            conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


class LightweightTests(unittest.TestCase):
    def test_only_the_vision_page_starts_the_clock_and_idle_clock_stops(self):
        with FactoryServer(0, 42, None) as server:
            worker = threading.Thread(target=server.serve_forever, args=(.01,))
            worker.start()
            try:
                for path in ("/studio", "/api/studio", "/api/industrial", "/"):
                    self.assertEqual(fetch(server.server_port, path)[0], 200)
                self.assertIsNone(server._lab)
                self.assertEqual(fetch(server.server_port, "/api/state")[0], 200)
                lab = server.lab
                self.assertTrue(server.clock.is_alive())
                with lab.lock:
                    lab.control(dict(action="pause", value=True))
                    lab.last_view -= 31
                    lab.wake.clear()
                    lab.view()
                    self.assertTrue(lab.wake.is_set())
            finally:
                server.shutdown()
                worker.join()
        self.assertFalse(server.clock.is_alive())

    def test_chart_cursor_reconstructs_every_sample_and_expires(self):
        lab = Lab()
        with serve(Handler, lab=lab) as port:
            for _ in range(130):
                lab.step()
            _, headers, data = fetch(port, "/api/state")
            cursor = f"/api/state?run={lab.run_id}&after=131"
            revision = {"X-Lab-Revision": headers["X-Lab-Revision"]}
            self.assertEqual(fetch(port, cursor, **revision)[::2], (204, b""))
            previous = json.loads(data)["series"]
            for _ in range(6):
                lab.step()
            status, headers, data = fetch(port, cursor, **revision, **{"Accept-Encoding": "gzip"})
            self.assertEqual((status, headers["Content-Encoding"]), (200, "gzip"))
            updated = json.loads(gzip.decompress(data))
            self.assertEqual(updated.pop("series_from"), 131)
            for sid, samples in updated["series"].items():
                self.assertEqual(len(samples), 6)
                updated["series"][sid] = (previous[sid] + samples)[-120:]
            self.assertEqual(updated, json.loads(fetch(port, "/api/state")[2]))
            for _ in range(114):
                lab.step()
            self.assertNotIn("series_from", json.loads(fetch(port, cursor)[2]))
            lab.control({"action": "reset"})
            old = cursor.rsplit("=", 1)[0] + "=1"
            self.assertNotIn("series_from", json.loads(fetch(port, old)[2]))

    def test_unchanged_tick_still_delivers_mes_receipt_and_pause(self):
        sender = Mock()
        sender.status.return_value = dict(enabled=True, pending=15)
        lab = Lab(sender)
        with serve(Handler, lab=lab) as port:
            path = f"/api/state?run={lab.run_id}&after=1"
            _, headers, _ = fetch(port, "/api/state")
            sender.status.return_value = dict(enabled=True, pending=0)
            status, headers, data = fetch(port, path, **{"X-Lab-Revision": headers["X-Lab-Revision"]})
            self.assertEqual((status, json.loads(data)["mes"]["pending"]), (200, 0))
            lab.control({"action": "pause", "value": True})
            status, _, data = fetch(port, path, **{"X-Lab-Revision": headers["X-Lab-Revision"]})
            self.assertTrue(json.loads(data)["paused"])

    def test_assets_revalidate_compressed_and_identity_separately(self):
        with serve(Handler) as port:
            compressed = {"Accept-Encoding": "gzip, deflate"}
            _, headers, blob = fetch(port, "/performance.js", **compressed)
            _, plain, source = fetch(port, "/performance.js", **{"Accept-Encoding": "gzip;q=0"})
            self.assertEqual(gzip.decompress(blob), source)
            self.assertNotEqual(headers["ETag"], plain["ETag"])
            compressed["If-None-Match"] = headers["ETag"]
            self.assertEqual(fetch(port, "/performance.js", **compressed)[::2], (304, b""))

    def test_compact_studio_preserves_materials_and_configuration(self):
        lab = Lab()
        with serve(Handler, lab=lab) as port:
            path = "/api/studio"
            initial = json.loads(fetch(port, path)[2])
            cfg = initial["presets"][0]
            start = dict(action="start", config=cfg, rev=initial["rev"])
            run = json.loads(fetch(port, path, start)[2])
            for seconds in (12, 60, 3600):
                command = dict(action="advance", rev=run["rev"], seconds=seconds, compact=True)
                run = json.loads(fetch(port, path, command)[2])
                self.assertTrue(run.pop("compact"))
                self.assertNotIn("config", run)
                for key in ("materials", "stations"):
                    rows = run["plant"][key]
                    self.assertNotIn("name", rows[0])
                    run["plant"][key] = [{**base, **row} for base, row in zip(cfg[key], rows)]
                run["config"] = cfg
                self.assertEqual(run, lab.studio.snapshot())

    def test_only_recent_and_rejected_images_stay_in_memory(self):
        lab = Lab()
        lab.control(dict(action="start_order", run_id=lab.run_id))
        while len(lab.order.pieces) < 19:
            lab.step()
        self.assertEqual([p["index"] for p in lab.order.pieces if "image" in p], [17])
        with serve(Handler, lab=lab) as port:
            path = f"/inspection/{lab.run_id}/19.png"
            self.assertEqual(fetch(port, path)[2], inspect_piece(19, binary=True)["image"])
            self.assertIn("image", lab.order.pieces[-1])
        while len(lab.order.pieces) < 22:
            lab.step()
        stored = [p["index"] for p in lab.order.pieces if "image" in p]
        self.assertEqual(stored, [17, 20, 21, 22])
        with serve(Handler, lab=lab) as port:
            for index in (1, 17, 22):
                path = f"/inspection/{lab.run_id}/{index}.png"
                self.assertEqual(fetch(port, path)[2], inspect_piece(index, binary=True)["image"])
        while len(lab.order.pieces) < 30:
            lab.step()
        self.assertEqual([p["index"] for p in lab.order.pieces if "image" in p], [17])
