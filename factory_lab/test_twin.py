"""Authoritative server replay, bounded retention, exact FIFO and no live side effects."""

from contextlib import closing
from copy import deepcopy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from journal import Journal, fingerprint
from maintenance import Desk
from maintenance_store import MaintenanceStore
from plant import Plant, presets, validate
from server import FactoryServer, Handler, Lab, ROW, STATUS_NAMES
from studio import Studio
from test_lab import serve
from test_light import fetch
from trial import END
import twin


def history(lab):
    return twin._vision(lab, lab.run_id, ROW, STATUS_NAMES)


def design(studio, action, **kw):
    return studio.control(dict(action=action, rev=studio.rev, **kw))


def decide(desk, action, **kw):
    if action not in ("start", "advance"):
        event = next(iter(desk.exp.active.values()))
        kw.update({k: event[k] for k in ("equipment_id", "event_id", "revision", "lane")})
    return desk.control(dict(action=action, version=desk.version, **kw))["experiment"]


class FixedTests(unittest.TestCase):
    def test_410_ticks_with_initial_stock_and_no_extra_mes_writes(self):
        sender = Mock()
        lab = Lab(sender)
        lab.control(dict(action="start_order", run_id=lab.run_id))
        while not lab.paused:
            lab.step()
        self.assertEqual(twin.parts([0, 0, 0])["buffers"], [["S3", "S4"], ["S1", "S2"]])
        before = (lab.last_view, sender.submit.call_count, lab.engine.tick, lab.order.snapshot())
        data = history(lab)
        self.assertEqual((data["first"], data["last"], len(data["frames"])), (1, 410, 410))
        self.assertEqual(before, (lab.last_view, sender.submit.call_count, lab.engine.tick, lab.order.snapshot()))
        for frame in data["frames"]:
            items = frame["parts"]
            self.assertEqual(list(map(len, items["buffers"])), frame["buffers"])
            self.assertEqual(frame["fed"] + 4, frame["produced"] + sum(frame["buffers"]))
            checked = frame["order"]["checked"]
            if checked:
                self.assertEqual(items["last"], f"S{checked}" if checked <= 4 else f"F{checked-4}")
                self.assertEqual(frame["order"]["latest"]["index"], checked)
                self.assertLessEqual(frame["order"]["latest"]["tick"], frame["tick"])
        self.assertEqual(data["frames"][-1]["order"]["good"], 100)
        self.assertEqual([data["frames"][e["tick"]-1]["order"]["checked"]
                          for e in data["events"] if e["kind"] == "reject"], [17, 52, 88])
        self.assertNotIn('"image"', json.dumps(data))

    def test_recovery_from_existing_samples_and_retained_suffix(self):
        with TemporaryDirectory() as root, closing(Journal(Path(root) / "line.db")) as journal:
            line = Lab(journal=journal)
            line.control(dict(action="inject", station="PRESS-02"))
            for _ in range(47):
                line.step()
            line.control(dict(action="repair", station="PRESS-02"))
            expected = history(line)
            self.assertIn("repair", [e["kind"] for e in expected["events"]])
            self.assertEqual(expected, history(Lab(journal=journal)))
            for _ in range(600):
                line.step()
            data = history(line)
            self.assertTrue(data["truncated"])
            self.assertEqual(len(data["frames"]), 600)
            self.assertEqual(len(line.motion), 600)
            old = Lab(journal=journal)
            self.assertEqual(history(old)["frames"], data["frames"][-1:])
            old.step()
            self.assertEqual(history(old)["first"], old.engine.tick)

    def test_http_coverage_and_stale_run_are_read_only(self):
        lab = Lab()
        desk = Desk(MaintenanceStore())
        self.addCleanup(desk.store.close)
        decide(desk, "start", mode="guide")
        design(lab.studio, "start", config=presets()[0])
        with serve(Handler, lab=lab, desk=desk, studio=lab.studio) as port:
            before = lab.last_view
            for source, run in [("vision", lab.run_id), ("maintenance", desk.exp.run_id),
                                ("studio", lab.studio.run_id)]:
                url = f"/api/twin?source={source}&run={run}"
                code, headers, body = fetch(port, url, **{"Accept-Encoding": "gzip"})
                self.assertEqual(code, 200)
                payload = json.loads(gzip.decompress(body) if headers.get("Content-Encoding") else body)
                self.assertEqual((payload["source"], payload["run_id"]), (source, run))
                self.assertEqual(fetch(port, url + "&run=wrong")[0], 400)
                self.assertEqual(fetch(port, url + "x")[0], 400)
            self.assertEqual(before, lab.last_view)
            self.assertEqual(fetch(port, "/api/twin?source=vision&run=" + desk.exp.run_id)[0], 400)
            self.assertEqual(fetch(port, "/api/twin?source=vision")[0], 400)

    def test_stale_tab_cannot_pause_replacement_order(self):
        lab = Lab()
        previous = lab.run_id
        lab.control(dict(action="start_order", run_id=previous))
        for action in ("pause", "speed", "inject", "repair", "reset"):
            with self.assertRaisesRegex(ValueError, "stale browser"):
                lab.control(dict(action=action, run_id=previous, value=True))
        self.assertFalse(lab.paused)
        lab.control(dict(action="pause", run_id=lab.run_id, value=True))
        self.assertTrue(lab.paused)

    def test_replay_alone_does_not_start_the_clock_or_create_orders(self):
        with FactoryServer(0, 42, None) as server:
            for source in ("vision", "studio", "maintenance", "invalid"):
                with self.assertRaises(ValueError):
                    twin.replay(server, f"source={source}&run=missing", ROW, STATUS_NAMES)
            self.assertIsNone(server._lab)
            self.assertIsNone(server._store)


class TransferTests(unittest.TestCase):
    def test_motion_ring_wraps_and_preserves_all_original_positions(self):
        lab = Lab()
        expected = []
        for n in range(1273):
            if n % 100 == 0:
                lab.engine.inject(("FEED-01", "PRESS-02", "PACK-03")[(n // 100) % 3])
            elif n % 100 == 60:
                for sid in list(lab.engine.faults):
                    lab.engine.repair(sid)
            lab.step()
            expected.append(lab.frame)
        self.assertEqual(len(lab.motion) * lab.motion.itemsize, 4800)
        for actual, origin in zip(history(lab)["frames"], expected[-600:], strict=True):
            for key in ("tick", "fed", "produced", "buffers"):
                self.assertEqual(actual[key], origin[key])
            for new, old in zip(actual["stations"], origin["stations"], strict=True):
                self.assertEqual((new["cycles"], new["phase"]), (old["cycles"], old["phase"]))

    def test_http_batches_match_full_replay_and_keep_compact_inputs(self):
        from types import SimpleNamespace
        from verify_twin_history import request
        from benchmark_memory import decode

        lab, desk = Lab(), Desk(MaintenanceStore())
        self.addCleanup(desk.store.close)
        server = SimpleNamespace(server_port=8765, lab=lab, desk=desk, studio=lab.studio)
        lab.control(dict(action="start_order", run_id=lab.run_id))
        while not lab.paused:
            lab.step()
        decide(desk, "start", mode="guide")
        decide(desk, "advance", seconds=END)
        decide(desk, "ack")
        design(lab.studio, "start", config=lab.studio.load()["presets"][5])
        design(lab.studio, "advance", seconds=7)
        design(lab.studio, "receive", index=0, qty=1)
        design(lab.studio, "advance", seconds=9)
        for name, obj in (("vision", lab), ("maintenance", desk.exp), ("studio", lab.studio)):
            query = f"source={name}&run={obj.run_id}"
            path = "/api/twin?" + query
            normal = twin.replay(server, query, ROW, STATUS_NAMES)
            expected = json.loads(json.dumps(normal))
            for gzip_on in (True, False):
                plain = decode(request(Handler, server, path, gzip_on))
                brief = decode(request(Handler, server, path + "&compact=1", gzip_on))
                self.assertEqual(json.loads(plain), expected)
                self.assertLess(len(brief), len(plain))
                self.check_compact(deepcopy(expected), json.loads(brief))
            for bad in ("0", "2", "1&compact=1", ""):
                self.assertIn(b" 400 ", request(Handler, server, path + "&compact=" + bad).splitlines()[0])

    def check_compact(self, expected, brief):
        self.assertEqual({k: v for k, v in expected.items() if k != "frames"},
                         {k: v for k, v in brief.items() if k != "frames"})
        for old, new in zip(expected["frames"], brief["frames"], strict=True):
            self.assertEqual((new["run_id"], new["tick"]), (old["run_id"], old["tick"]))
            if expected["source"] == "vision":
                for key in ("fed", "produced", "buffers"):
                    self.assertEqual(new[key], old[key])
                for key in ("good", "rejected", "latest"):
                    self.assertEqual(new["order"][key], old["order"][key])
                for station in old["stations"]:
                    station.pop("name")
                    station.pop("eta")
                self.assertEqual(new["stations"], old["stations"])
            elif expected["source"] == "maintenance":
                for key in ("done", "queue", "summary", "buffers", "target", "due"):
                    self.assertEqual(new[key], old[key])
                for station in old["stations"]:
                    result = station["result"]
                    station["result"] = {k: result[k] for k in ("risk", "reason", "advice", "quality", "score")
                                         if k in result}
                self.assertEqual(new["stations"], old["stations"])
                self.assertEqual(new["active"], [{k: e[k] for k in ("tick", "status", "revision", "equipment_id")}
                                                 for e in old["active"]])
            else:
                base, view = old["plant"], new["plant"]
                for key in ("tick", "status", "target", "transfers", "shipped", "wip", "finished", "good", "rejected"):
                    self.assertEqual(base[key], view[key])
                for key in ("queued", "down", "hold", "reworking", "stock_wait", "off", "starved",
                            "warehouse_full", "repairs", "receipts"):
                    self.assertEqual(base["ops"][key], view["ops"][key])
                for i, station in enumerate(view["stations"]):
                    if "lanes" in station:
                        keys = ("lane", "serial", "cycles", "state", "progress", "down", "queued", "utilization")
                        station["lanes"] = [dict(zip(keys, row, strict=True)) for row in station["lanes"]]
                    full = dict(expected["config"]["stations"][i], **station)
                    self.assertEqual(base["stations"][i], full)


class CareTests(unittest.TestCase):
    def test_quality_replay_preserves_sensor_clock_when_packets_arrive_out_of_order(self):
        with closing(MaintenanceStore()) as store:
            desk = Desk(store)
            run = decide(desk, "start", mode="quality")["run_id"]
            decide(desk, "advance", seconds=END)
            frames = twin._maintenance(desk, run)["frames"]
            samples = {f["tick"]: f["stations"][1]["sample_tick"] for f in frames}
            self.assertEqual([samples[t] for t in (92, 93, 94, 109)], [92, 92, 94, 106])

    def test_blind_service_truth_stays_in_revealed_report(self):
        with closing(MaintenanceStore()) as store:
            desk = Desk(store)
            run = decide(desk, "start", mode="blind")["run_id"]
            while not desk.exp.line.done:
                x = decide(desk, "advance", seconds=END)
                self.assertNotIn("healthy_service", x["summary"])
            self.assertNotIn('"healthy_service"', json.dumps(desk.load()))
            self.assertIn("healthy_service", desk.exp.reveal()["policies"]["operator"])
            data = twin._maintenance(desk, run)
            for key in ("seed", "report", "timeline", "healthy_service", "assignment"):
                self.assertNotIn('"' + key + '"', json.dumps(data))

    def test_care_replays_decisions_at_their_tick_without_truth_or_reveal(self):
        with closing(MaintenanceStore()) as store:
            desk = Desk(store)
            decide(desk, "start", mode="guide")
            decide(desk, "advance", seconds=END)
            decide(desk, "ack")
            decide(desk, "approve")
            decide(desk, "advance", seconds=END)
            run = desk.exp.run_id
            before = desk.load()
            data = twin._maintenance(desk, run)
            self.assertEqual(before, desk.load())
            self.assertEqual(data, twin._maintenance(Desk(store), run))
            for key in ("seed", "onset", "wear", "report", "timeline", "assignment"):
                self.assertNotIn('"' + key + '"', json.dumps(data))
            labels = [(e["tick"], e["kind"]) for e in data["events"]]
            for e in [(81, "anomaly"), (110, "forecast"), (110, "approved"), (111, "repairing"),
                      (120, "recovered")]:
                self.assertIn(e, labels)
            self.assertEqual(data["frames"][109]["active"][0]["status"], "queued")
            self.assertEqual(data["last"], 211)
            self.assertEqual(data["frames"][-1]["summary"], before["experiment"]["summary"])

    def test_deferred_decision_keeps_the_validity_check_and_changes_no_store_rows(self):
        with closing(MaintenanceStore()) as store:
            desk = Desk(store)
            decide(desk, "start", mode="drift")
            decide(desk, "advance", seconds=END)
            decide(desk, "ack")
            decide(desk, "defer", delay=10)
            decide(desk, "advance", seconds=END)
            final = decide(desk, "ack")
            before = store.db.total_changes
            data = twin._maintenance(desk, desk.exp.run_id)
            self.assertEqual(data["frames"][-1]["active"], final["active"])
            self.assertFalse(final["active"][0]["review"]["can_approve"])
            self.assertEqual(store.db.total_changes, before)


class StudioTests(unittest.TestCase):
    def verify(self, studio):
        live, digest = studio.snapshot(), fingerprint(studio.plant)
        data = twin._studio(studio, studio.run_id)
        final = live["plant"]
        final.pop("events")
        self.assertEqual(data["frames"][-1]["plant"], final)
        self.assertEqual(data["config"], live["config"])
        self.assertEqual(data["rev"], studio.rev)
        self.assertEqual(digest, fingerprint(studio.plant))
        self.assertLessEqual(len(data["frames"]), twin.WINDOW)
        self.assertEqual([r["tick"] for r in data["frames"]], list(range(data["first"], data["last"] + 1)))
        self.assertTrue(all(data["first"] <= e["tick"] <= data["last"] for e in data["events"]))
        return data

    def test_six_presets_reproduce_terminal_plant_with_fast_advances(self):
        for cfg in Studio().load()["presets"]:
            with self.subTest(cfg["name"]):
                studio = Studio()
                design(studio, "start", config=cfg)
                for _ in range(2):
                    if studio.plant.status != "running":
                        break
                    design(studio, "advance", seconds=3600)
                self.verify(studio)

    def test_48_lanes_have_independent_states_and_bounded_history(self):
        cfg = presets()[1]
        specs = [dict(cfg["stations"][0], id=f"s{k}", x=k % 10, y=k // 10, facing=k % 4 * 90)
                 for k in range(12)]
        studio = Studio()
        design(studio, "start", config=dict(cfg, stations=specs, target=300,
               ops=dict(parallel={s["id"]: 4 for s in specs})))
        design(studio, "advance", seconds=500)
        data = self.verify(studio)
        self.assertTrue(data["truncated"])
        self.assertEqual(sum(len(s["lanes"]) for s in data["frames"][-1]["plant"]["stations"]), 48)
        self.assertLessEqual(len(data["frames"]) * 48, 8400)
        for value in (1, True, -90, 90.0, 360, "90"):
            with self.assertRaises(ValueError):
                validate(dict(cfg, stations=[dict(specs[0], facing=value)]))

    def test_trips_keep_identity_in_return_and_empty_pickup_without_swapping_payloads(self):
        for transport in ("shared", "dedicated", "crossing"):
            plant = Plant(dict(presets()[0], ops=dict(transport=transport)))
            seen = {}
            for _ in range(370):
                if plant.status != "running":
                    break
                plant.step()
                frame = plant.snapshot()
                twin.identify(plant, frame)
                for move in frame["transfers"]:
                    if not move["qty"]:
                        self.assertNotIn("serial", move)
                    index = move["dest"]
                    if index not in seen or seen[index][0] != move["trip"]:
                        seen[index] = (move["trip"], move.get("serial"))
                    elif move["qty"]:
                        if seen[index][1] is not None:
                            self.assertEqual(seen[index][1], move["serial"])
                        seen[index] = (move["trip"], move["serial"])
                    if move["qty"] and index == 0:
                        self.assertEqual(move["serial"], plant.started)

    def test_wait_receive_manual_shipment_and_restart(self):
        cfg = deepcopy(presets()[0])
        cfg["materials"][0]["stock"] = 0
        with TemporaryDirectory() as root, closing(Journal(Path(root) / "studio.db")) as journal:
            studio = Studio(journal=journal)
            design(studio, "start", config=dict(cfg, ops=dict(shift=100, rest=20)))
            design(studio, "ops", kind="wait", seconds=35_000)
            design(studio, "receive", index=0, qty=30)
            design(studio, "advance", seconds=100)
            design(studio, "ship")
            data = self.verify(studio)
            self.assertEqual(data["frames"], self.verify(Studio(journal=journal))["frames"])
            self.assertTrue(data["truncated"])
