"""Decisions, restoration, censored orders and matched control trials."""

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from maintenance import Desk, compare
from maintenance_store import MaintenanceStore
from plant import presets
from server import FactoryServer
from trial import END


def decision(event, action, **extra):
    fields = {k: event[k] for k in ("equipment_id", "event_id", "revision", "lane")}
    return dict(action=action, **fields, **extra)


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.store = MaintenanceStore()
        self.addCleanup(self.store.close)
        self.desk = Desk(self.store)

    def run_to_pause(self):
        return self.desk.control(dict(action="advance", seconds=END, version=self.desk.version))["experiment"]

    def start(self, mode="guide"):
        self.desk.control(dict(action="start", mode=mode, version=self.desk.version))
        return self.run_to_pause()

    def act(self, action, **extra):
        ev = next(iter(self.desk.exp.active.values()))
        cmd = decision(ev, action, version=self.desk.version, **extra)
        return self.desk.control(cmd)["experiment"]

    def test_blind_to_truth_until_reveal_and_after_restart(self):
        with patch("maintenance.random.SystemRandom.randrange", return_value=42):
            x = self.start("blind")
        for k in ("seed", "onset", "wear", "faults", "timeline", "assignment"):
            self.assertNotIn('"' + k + '"', json.dumps(x))
        self.assertIsNone(x["report"])
        if not x["done"]:
            with self.assertRaises(ValueError):
                self.desk.control(dict(action="reveal", version=self.desk.version))
        while not x["done"]:
            x = self.run_to_pause()
        self.desk.restore()
        r = self.desk.control(dict(action="reveal", version=self.desk.version))
        self.assertEqual(r["experiment"]["report"]["seed"], 42)

    def test_acknowledgment_and_defer_expiry_survive_restart(self):
        x = self.start()
        with self.assertRaises(ValueError):
            self.act("approve")
        self.act("ack")
        with self.assertRaises(ValueError):
            self.act("defer", delay=True)
        self.act("defer", delay=4)
        self.desk = Desk(self.store)
        reviewed = self.run_to_pause()
        self.assertEqual(reviewed["tick"], x["tick"] + 4)
        self.assertEqual(reviewed["active"][0]["status"], "open")
        self.act("ack")
        with self.assertRaises(ValueError):
            self.act("reject", reason="  ")
        self.act("reject", reason="현장 재확인")
        later = self.run_to_pause()
        self.assertEqual(later["summary"]["approved"], 0)
        self.assertEqual(later["active"][0]["evidence"]["source"], "stop")
        self.assertNotEqual(later["active"][0]["event_id"], x["active"][0]["event_id"])
        self.assertTrue(self.run_to_pause()["summary"]["incomplete"])
        self.assertTrue(self.store.history()[-1]["outcome"]["censored"])

    def test_parallel_approvals_and_rollback(self):
        self.start()
        event, = self.act("ack")["active"]
        cmd = decision(event, "approve", version=self.desk.version)
        with patch.object(self.store, "save", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.Error):
                self.desk.control(cmd)
        self.assertFalse(self.desk.exp.line.queue)
        self.assertEqual(len(self.store.history()), 2)

        def approve():
            try:
                self.desk.control(cmd)
                return 1
            except ValueError:
                return 0

        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(approve) for _ in range(2)]
            self.assertEqual(sum(f.result() for f in attempts), 1)
        self.desk.restore()
        self.assertEqual(len(self.desk.exp.line.queue), 1)
        self.run_to_pause()
        self.assertEqual([ev["status"] for ev in self.store.history()], [
            "open", "acknowledged", "approved", "queued", "repairing", "recovered", "closed"])
        self.assertTrue(self.store.history()[-1]["outcome"]["verified"])
        self.assertEqual(self.desk.exp.line.stats["approved"], 1)

    def test_deferred_drift_rechecks_signal_before_service(self):
        x = self.start("drift")
        original = x["active"][0]["evidence"]
        self.act("ack")
        self.act("defer", delay=10)
        later, = self.run_to_pause()["active"]
        self.assertFalse(later["review"]["can_approve"])
        self.assertEqual(later["review"]["risk"], "watch")
        self.assertEqual(later["evidence"], original)
        self.act("ack")
        self.desk = Desk(self.store)
        with self.assertRaisesRegex(ValueError, "고위험"):
            self.act("approve", recheck=False)
        self.assertFalse(self.desk.exp.line.queue)
        self.act("reject", reason="현재 신호 확인")
        self.desk.restore()
        last = self.store.history()[-1]
        self.assertEqual(last["assessment"]["tick"], x["tick"] + 10)
        self.assertEqual(last["evidence"]["sample_tick"], x["tick"])
        self.assertEqual(self.run_to_pause()["summary"]["approved"], 0)

    def test_previous_approval_survives_replay_of_legacy_decisions(self):
        self.start("drift")
        self.act("ack")
        self.act("defer", delay=10)
        self.run_to_pause()
        old = self.desk.exp
        size = len(old.events)
        for action in ("ack", "approve"):
            cmd = decision(old.active["PRESS-02"], action)
            old.decide(cmd, legacy=True)
            self.desk.state["decisions"].append((old.line.tick, cmd))
        self.store.save(self.desk.version, self.desk.state, old.events[size:])
        restored = Desk(self.store)
        self.assertEqual(restored.exp.line.stats["approved"], 1)
        self.assertEqual(restored.exp.events, old.events)

    def test_unavailable_signal_cannot_be_approved_or_mistaken_for_recovery(self):
        self.start()
        self.act("ack")
        exp = self.desk.exp
        sid = "PRESS-02"
        tick = exp.line.tick
        cmd = decision(exp.active[sid], "approve")
        with patch.dict(exp.line.measurements, {sid: (tick - 1, None, ())}):
            self.assertEqual(exp.review(sid)["risk"], "unknown")
            with self.assertRaises(ValueError):
                exp.decide(cmd)
        with patch.dict(exp.latest, {sid: dict(status="hold", quality="missing", reason="수집 오류")}):
            self.assertEqual(exp.review(sid)["risk"], "unknown")
            with self.assertRaises(ValueError):
                exp.decide(cmd)
        self.assertEqual(exp.active[sid]["status"], "acknowledged")
        self.assertEqual(len(exp.line.queue), 0)

    def test_high_risk_remains_actionable_with_two_evidence_points(self):
        x = self.start()
        self.act("ack")
        self.act("defer", delay=10)
        self.run_to_pause()
        self.act("ack")
        self.act("approve")
        self.desk.restore()
        event = self.store.history()[-1]
        self.assertTrue(event["assessment"]["can_approve"])
        self.assertEqual(event["assessment"]["tick"], x["tick"] + 10)
        self.assertEqual(event["evidence"]["sample_tick"], x["tick"])

    def test_replacement_marks_censored_without_new_service(self):
        self.start()
        self.act("ack")
        self.act("approve")
        cmd = dict(action="start", mode="quality", version=self.desk.version)
        with self.assertRaises(ValueError):
            self.desk.control(cmd)
        self.desk.control(dict(cmd, replace=True))
        self.assertTrue(self.store.history()[-1]["outcome"]["censored"])
        self.assertFalse(self.desk.exp.active)
        self.assertFalse(self.desk.exp.line.queue)

    def test_approved_replays_match_policy_including_recurrence_and_shared_staff(self):
        for mode in ("guide", "repeat", "pair", "drift", "quality"):
            x = self.start(mode)
            while not x["done"]:
                for ev in x["active"]:
                    if ev["status"] == "open":
                        for action in ("ack", "approve"):
                            latest = self.desk.exp.active[ev["equipment_id"]]
                            self.desk.control(decision(latest, action, version=self.desk.version))
                self.desk.restore()
                x = self.run_to_pause()
            report = self.desk.exp.reveal()["policies"]
            self.assertEqual(report["operator"], report["predictive"])
            if mode in ("pair", "repeat"):
                self.assertEqual(x["summary"]["approved"], 2)
                self.assertEqual(len({e["event_id"] for e in self.desk.exp.events}), 2)
            if mode == "quality":
                self.assertEqual(x["summary"]["approved"], 0)
                self.assertTrue({"missing", "stuck", "unit", "range", "reversed", "duplicate",
                                 "gap", "spike"} <= {i[2] for i in x["first"]})

    def test_policy_tradeoff(self):
        for mode, faster in (("guide", True), ("drift", False)):
            p = compare(42, mode, "predictive")
            r = compare(42, mode, "reactive")
            self.assertEqual(p["shipped_s"] < r["shipped_s"], faster)
            self.assertEqual(p["healthy_service"], int(not faster))

    def test_live_simple_rule_matches_separate_policy_study(self):
        from policy_audit import forecast
        for mode in ("blind", "guide", "repeat", "pair", "drift", "quality"):
            live = compare(42, mode, "level")
            live.pop("timeline")
            independent = forecast(42, mode, "level", 0)
            self.assertEqual(live, {key: independent[key] for key in live})


class StudioCareTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "journal.sqlite3"
        self.server = FactoryServer(0, 42, None, self.path)
        self.addCleanup(lambda: self.server.server_close())
        self.cfg = dict(presets()[0], ops=dict(camera=True, parallel={"s2": 2}, pm_time=7,
                                               shift=10, rest=5))
        self.control("start", config=self.cfg)
        self.control("advance", seconds=63)

    def control(self, action, **args):
        studio = self.server.studio
        return studio.control(dict(action=action, rev=studio.rev, **args))

    def care(self, action, **args):
        view = self.server.cycle_care()
        cmd = (dict(action=action, **args) if action == "propose"
               else decision(view["active"][0], action, **args))
        return self.server.cycle_care(dict(cmd, rev=view["rev"]))

    def test_lane_evidence_and_shift_aware_queue(self):
        self.control("ops", kind="repair", index=0, duration=8)
        result = self.care("propose", equipment_id="s2", lane=2)
        ev = result["active"][0]
        self.assertEqual(ev["evidence"]["risk"], "unknown")
        self.assertEqual(ev["lane"], 2)
        self.assertGreater(ev["evidence"]["sample"]["tick"], 0)
        self.assertNotEqual(ev["evidence"]["gap"], 1)
        self.care("ack")
        job = self.care("approve")["active"][0]
        with self.assertRaises(ValueError):
            self.control("ops", kind="inspection", index=1, lane=1, duration=1)
        self.server.server_close()
        self.server = FactoryServer(0, 42, None, self.path)
        self.assertIsNone(self.server._lab)
        self.assertEqual(self.server.cycle_care()["active"][0], job)
        self.control("advance", seconds=job["finish"] - 64)
        self.assertEqual(self.server.cycle_care()["active"][0]["status"], "repairing")
        self.assertEqual(self.server.studio.plant.ops.queue[0][1], 1)
        self.control("advance", seconds=1)
        self.assertFalse(self.server.studio.plant.ops.queue)
        self.assertFalse(self.server.cycle_care()["active"])
        self.assertEqual(self.server._store.history()[-1]["tick"], job["finish"])

    def test_atomic_rollback_and_cancel(self):
        self.care("propose", equipment_id="s2", lane=1)
        self.care("ack")
        with patch.object(self.server.journal, "write_studio", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.Error):
                self.care("approve")
        self.assertFalse(self.server.studio.plant.ops.queue)
        self.assertEqual(self.server._store.history()[-1]["status"], "acknowledged")
        self.control("edit")
        self.assertTrue(self.server._store.history()[-1]["outcome"]["censored"])
        self.assertFalse(self.server.cycle_care()["active"])
