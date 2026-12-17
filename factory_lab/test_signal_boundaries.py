"""Cross-check field logs, camera bytes and decision integrity at input boundaries."""

from array import array
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

import alerts
from camera import Camera
from maintenance import Desk, Experiment
from maintenance_store import MaintenanceStore
from orders import Order
from trial import END
import vision


class SignalBoundaryTests(unittest.TestCase):
    def test_regeneration_handles_missing_boxes_and_keeps_original_coordinates(self):
        for index in (1, 17):
            live = vision.inspect_piece(index, binary=True)
            self.assertEqual(vision.inspection_image(dict(index=index)), live["image"])
        order = Order("f" * 32)
        order.sync()
        box = [1, 2, 3, 4]
        order.record(dict(index=1, rejected=True, score=90, box=box), 1)
        box.clear()
        order.snapshot()["latest"]["box"].clear()
        self.assertEqual(order.pieces[0]["box"], [1, 2, 3, 4])

    def test_unattended_and_live_inspection_match(self):
        for index in range(1, 104):
            live = vision.inspect_piece(index, binary=True)
            piece = vision.inspect_piece(index, binary=True, preview=False)
            self.assertEqual("image" in piece, piece["rejected"])
            if "image" not in piece:
                piece["image"] = vision.inspection_image(piece)
            self.assertEqual(piece, live)

    def test_same_tick_replacements_cannot_authorize_cached_advice(self):
        exp = Experiment(42, "guide", "a" * 32)
        exp.advance(END)
        sid, = exp.active
        event = exp.active[sid]
        cmd = dict(event_id=event["event_id"], equipment_id=sid, revision=1)
        exp.decide(dict(cmd, action="ack"))
        tick, row, units = exp.line.measurements[sid]
        approve = dict(cmd, action="approve", revision=2)
        for packet in [(tick, None, units), (tick, row, ()), (tick, (float("nan"), *row[1:]), units),
                       (tick, (row[0] + .1, *row[1:]), units), (float(tick), row, units), (tick,), None]:
            with self.subTest(packet=packet), patch.dict(exp.line.measurements):
                if packet is None:
                    del exp.line.measurements[sid]
                else:
                    exp.line.measurements[sid] = packet
                self.assertFalse(exp.review(sid)["can_approve"])
                view = exp.snapshot()
                json.dumps(view, allow_nan=False)
                station = next(s for s in view["stations"] if s["id"] == sid)
                self.assertEqual(station["result"]["status"], "hold")
                self.assertIsNone(station["values"])
                with self.assertRaises(ValueError):
                    exp.decide(approve)
                self.assertFalse(exp.line.queue)
                self.assertEqual(exp.active[sid]["revision"], 2)
        exp.decide(approve)
        self.assertEqual(len(exp.line.queue), 1)

    def test_rejected_commands_never_hide_the_revealed_report(self):
        store = MaintenanceStore()
        self.addCleanup(store.close)
        desk = Desk(store)
        desk.control(dict(action="start", mode="quality", version=0))
        desk.control(dict(action="advance", seconds=END, version=1))
        expected = desk.control(dict(action="reveal", version=2))
        self.assertIsNotNone(expected["experiment"]["report"])
        with patch.object(store, "load", side_effect=AssertionError("unnecessary replay")):
            for command in [dict(action="start", mode="bad"), dict(action="advance", seconds=1)]:
                with self.assertRaises(ValueError):
                    desk.control(dict(command, version=2))
                self.assertEqual(desk.load(), expected)
        with patch.object(store, "save", side_effect=OSError):
            with self.assertRaises(OSError):
                desk.control(dict(action="start", mode="guide", version=2))
        self.assertEqual(desk.load(), expected)

    def test_interleaved_reordered_sensor_columns_and_unmatched_series(self):
        with TemporaryDirectory() as folder:
            data, checks = [Path(folder) / name for name in ("sensor.csv", "checks.csv")]
            checks.write_text("label,end_tick,equipment_id,run_id,start_tick\n"
                              "fault,4,a,r,3\nnormal,2,a,r,1\nfault,3,b,r,2\n", encoding="utf-8")
            first = "status,tick,noise,equipment_id,running,run_id\n"
            rows = ["normal,1,x,a,1,r", "normal,1,y,b,1,r", "critical,2,x,a,1,r",
                    "warning,3,y,b,1,r", "warning,3,x,a,1,r", "normal,4,x,a,1,r", "critical,1,z,c,1,r"]
            data.write_text(first + "\n".join(rows), encoding="utf-8")
            report = alerts.evaluate(data, checks, 1)
            self.assertEqual(report["events"]["detected"], 1)
            self.assertEqual(report["events"]["incomplete"], 1)
            self.assertEqual(report["median_first_delay_s"], -1)
            self.assertEqual(report["alarms"]["unverified"], 1)
            self.assertEqual(report["alarms"]["unknown_start"], 1)
            self.assertEqual(report["seconds"]["internal_missing"], 1)
            data.write_text(first + "\n".join(rows + rows[:1]), encoding="utf-8")
            with self.assertRaises(ValueError):
                alerts.evaluate(data, checks)

    def test_camera_rejects_malformed_pixels_without_changing_valid_decisions(self):
        size = vision.SIZE ** 2
        frame = vision.render_washer("line/17", True)
        expected = vision.classify(frame)
        for data in (memoryview(frame), list(frame), bytearray(frame), array("B", frame)):
            self.assertEqual(vision.classify(data), expected)
        for data in (None, "a" * size, [True] * size, [256] * size, [float("nan")] * size,
                     array("H", frame * 2), memoryview(frame).cast("B", shape=[96, 96])):
            with self.assertRaises(ValueError):
                vision.classify(data)

    def test_png_filter_palette_and_overlay_match_reference(self):
        for index in (1, 17, 52, 88):
            frame = vision.render_washer(f"line/{index}", index != 1)
            box = vision.classify(frame)["box"]
            png = vision._thumbnail(frame, box)
            start = len(vision._PNG_START)
            size = int.from_bytes(png[start:start + 4], "big")
            rows = zlib.decompress(png[start + 8:start + 8 + size])
            expected = bytearray(v // 4 for v in frame)
            if box:
                x, y, w, h = box
                for i in range(w):
                    for j in range(h):
                        if min(i, j, w-1-i, h-1-j) < 2:
                            expected[(y+j) * vision.SIZE + x+i] = 64
            self.assertEqual(rows, b"".join(b"\0" + expected[i:i+vision.SIZE]
                                            for i in range(0, len(expected), vision.SIZE)))

    def test_camera_read_only_hash_can_share_records_but_client_cannot(self):
        camera = Camera(42, [dict(id="p", kind="press")], 0)
        camera.sample(0, 1, 5)
        camera.inspect(1, 5, True)
        internal = camera.report(copy=False)
        public = camera.report()
        self.assertEqual(public, internal)
        for field in ("samples", "inspections"):
            self.assertIsNot(internal[field][0], public[field][0])
        self.assertIs(internal["samples"], camera.samples)
        self.assertIs(internal["inspections"], camera.entries)
