"""The replay accelerators must agree with the observable, fully metered path."""

import unittest
from unittest.mock import patch

from health import Health, _features, _gate
from health_model import BASELINE_LIMITS
from maintenance import Desk, Experiment
from maintenance_store import MaintenanceStore
from trial import END, IDS, OrderLine


class ReplayTests(unittest.TestCase):
    def test_rule_and_model_match_full_detector_even_when_packets_are_invalid(self):
        for mode in ("drift", "pair", "quality", "blind"):
            sid = "PRESS-02"
            line = OrderLine(42, mode)
            full, model, simple = (Health(sid) for _ in range(3))
            active = False
            while not line.done:
                line.step()
                packet = line.measurements[sid]
                result = full.observe(*packet)
                active = result["quality"] == "ok" and _gate(
                    _features(full.points)[0], BASELINE_LIMITS["level"], active)
                self.assertIs(model.alarm(*packet), result["recommend"])
                self.assertIs(simple.alarm(*packet, level_only=True), active)
            self.assertEqual(full.dump(), model.dump())

    def test_unmetered_order_preserves_load_wear_stops_repair_and_random_stream(self):
        with self.assertRaises(ValueError):
            OrderLine(42, "guide", loads={})
        for mode in ("quality", "pair", "repeat", "blind"):
            measured = OrderLine(42, mode)
            draws = OrderLine(42, mode, metered=False)
            silent = OrderLine(42, mode, metered=False)
            loads = {s: [m.drive.load(t) for t in range(1, END + 1)] for s, m in draws.machines.items()}
            cached = OrderLine(42, mode, metered=False, loads=loads)
            while not measured.done:
                changes = measured.step()
                for line in (silent, cached):
                    self.assertEqual(changes, line.step())
                    self.assertEqual(line.states, measured.states)
                    self.assertEqual(line.cycles, measured.cycles)
                    self.assertFalse(line.measurements)
                    for sid in IDS:
                        m, other = measured.machines[sid], line.machines[sid]
                        self.assertEqual((m.drive.heat, m.wear), (other.drive.heat, other.wear))
                if not measured.done:
                    for sid in IDS:
                        if measured.states[sid] == "failed" or (measured.tick == 32 and sid == "FEED-01"):
                            for line in (measured, silent, cached):
                                line.request(sid)
            for sid in IDS:
                self.assertEqual(measured.machines[sid].drive.rng.getstate(),
                                 silent.machines[sid].drive.rng.getstate())
            for line in (silent, cached):
                self.assertEqual(line.summary(), measured.summary())
                self.assertEqual(line.timeline, measured.timeline)

    def test_trace_retains_only_visible_samples(self):
        exp = Experiment(42, "quality", "a" * 32)
        scores = []
        while not exp.line.done:
            exp.advance(1)
            scores.append(exp.latest["PRESS-02"].get("score"))
        self.assertGreater(len(scores), 90)
        self.assertEqual(list(exp.trace["PRESS-02"]), scores[-90:])
        self.assertEqual(exp.snapshot()["stations"][1]["trace"], scores[-90:])

    def test_live_response_skips_history_reads_but_keeps_the_durable_events(self):
        store = MaintenanceStore()
        self.addCleanup(store.close)
        desk = Desk(store)
        with patch.object(store, "history", side_effect=AssertionError("redundant read")):
            self.assertNotIn("history", desk.load(history=False))
            desk.control(dict(action="start", version=0, mode="guide", history=False))
            view = desk.control(dict(action="advance", seconds=END, version=1, history=False))
        full = desk.load()
        self.assertEqual(len(full.pop("history")), 1)
        self.assertEqual(view, full)
        self.assertEqual(desk.load(), Desk(store).load())
