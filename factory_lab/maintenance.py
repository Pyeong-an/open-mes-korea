"""Interactive, blinded simulator and matched policy replay. No hardware controls."""

import random
import threading
from collections import deque
from uuid import uuid4

from advisory import PENDING, change, decide, propose
from health import Health, VERSION, _quality
from trial import DUE, END, IDS, OrderLine, PREVENT, REPAIR, TARGET


def compare(seed, mode, policy):
    """Counterfactual only. Assumes immediate operator consent in each policy."""
    if policy not in ("reactive", "periodic", "level", "predictive"):
        raise ValueError("unknown policy")
    level_only = policy == "level"
    line = OrderLine(seed, mode, metered=level_only or policy == "predictive")
    monitors = {s: Health(s) for s in IDS} if line.metered else {}
    next_pm = [24] * 3
    while not line.done:
        for s, status in line.step():
            if status == "recovered" and monitors:
                monitors[s] = Health(s)
        if line.done:
            break
        for i, sid in enumerate(IDS):
            state = line.states[sid]
            if state in ("queued", "repair"):
                continue
            request = state == "failed"
            if not request and monitors:
                request = monitors[sid].alarm(*line.measurements[sid], level_only=level_only)
            if policy == "periodic":
                request |= line.cycles[i] >= next_pm[i]
            if request:
                line.request(sid)
                next_pm[i] = line.cycles[i] + 24
    return dict(line.summary(), timeline=line.timeline)


def stopped(state):
    if state == "failed":
        return dict(status="failed", risk="unknown", reason="기능 정지 신호 수신",
                    advice="정지 후 점검을 요청하세요. 사전 경보에서 제외됩니다.")
    return dict(status="hold", risk="unknown", reason="정비 구간 · 판단 보류",
                advice="재가동 후 측정값을 다시 모읍니다.")


class Experiment:
    def __init__(self, seed, mode, run_id):
        self.line = OrderLine(seed, mode)
        self.run_id = run_id
        self.monitors = {s: Health(s) for s in IDS}
        self.trace = {s: deque(maxlen=90) for s in IDS}
        self.latest = {}
        self.events = []
        self.active = {}
        self.first = []
        self.report = None

    def record(self, event):
        sid = event["equipment_id"]
        self.events.append(event)
        if event["status"] in ("rejected", "closed"):
            self.active.pop(sid)
        else:
            self.active[sid] = event

    def close(self, sid, reason, **outcome):
        self.record(change(self.active[sid], self.line.tick, "closed", reason=reason, outcome=outcome))

    def _read(self, sid, failed):
        line = self.line
        tick, row, units = line.measurements[sid]
        state = line.states[sid]
        if state in ("queued", "repair", "failed"):
            result = stopped(state)
        else:
            result = self.monitors[sid].observe(tick, row, units)
        prev = self.latest.get(sid, {})
        self.latest[sid] = result
        self.trace[sid].append(result.get("score"))
        if result.get("anomaly") and not prev.get("anomaly"):
            self.first.append((line.tick, sid, "anomaly"))
        if result.get("spike_tick"):
            self.first.append((result["spike_tick"], sid, "spike"))
        if result.get("quality") not in (None, "warmup", "ok", prev.get("quality")):
            self.first.append((line.tick, sid, result["quality"]))
        candidate = result.get("recommend") and not prev.get("recommend")
        ev = self.active.get(sid)
        if ev:
            if ev["status"] == "recovered" and (candidate or failed):
                self.close(sid, "재가동 후 이상 재발", verified=False)
            elif failed and ev["status"] in PENDING:
                self.close(sid, "정비 전 기능 정지", failed=True)
            elif ev["status"] == "deferred" and line.tick >= ev["revisit"]:
                self.record(change(ev, line.tick, "open"))
            elif ev["status"] == "recovered" and result["status"] == "normal":
                self.close(sid, "재가동 후 정상 신호 확인", verified=True, good=line.cycles[-1])
        if sid not in self.active and (candidate or failed):
            evidence = dict(result, values=row, sample_tick=tick, units=units,
                            source="stop" if failed else "forecast", next_start=line.starts(),
                            duration=REPAIR if failed else PREVENT)
            self.record(propose(self.run_id, sid, 1, line.tick, VERSION, evidence))
            self.first.append((line.tick, sid, evidence["source"]))

    def advance(self, seconds, pause=True):
        if type(seconds) is not int or not 1 <= seconds <= END:
            raise ValueError("진행 시간을 확인하세요.")
        line = self.line
        start = len(self.events)
        for _ in range(seconds):
            changes = line.step()
            for sid, status in changes:
                if status == "failed":
                    continue
                ev = self.active[sid]
                self.record(change(ev, line.tick, status))
                if status == "recovered":
                    self.monitors[sid] = Health(sid)
            for sid in IDS:
                self._read(sid, (sid, "failed") in changes)
            if line.done:
                for s in list(self.active):
                    self.close(s, "주문 관측 종료 · 이후 상태 미확인", censored=True, **line.summary())
                break
            if pause and any(e["status"] == "open" for e in self.events[start:]):
                break

    def _reading(self, sid):
        """Display and authorize only the measurement attached to this score."""
        packet = self.line.measurements.get(sid)
        current = self.latest.get(sid)
        if not isinstance(packet, (list, tuple)) or len(packet) != 3:
            packet = None
        if current and current.get("quality") == "ok":
            tick, row, units = packet or (None, None, None)
            monitor = self.monitors[sid]
            if not (type(tick) is int and tick == self.line.tick == monitor.tick
                    and not _quality(row, units) and monitor.rows and monitor.rows[-1] == tuple(row)):
                return None, dict(status="hold", quality="missing", risk="unknown",
                                  reason="최신 측정과 판정이 일치하지 않습니다.")
        return packet, current

    def review(self, sid):
        """Keep the opening evidence intact and test current advice independently."""
        event = self.active.get(sid)
        if not event or event["status"] not in PENDING or event["evidence"]["source"] != "forecast":
            return None
        packet, current = self._reading(sid)
        tick, row, units = packet or (None, None, None)
        current = current or dict(quality="missing", reason="판정 누락")
        monitor = self.monitors[sid]
        available = current.get("quality") == "ok"
        return dict(tick=self.line.tick, sample_tick=tick, values=row, units=units,
                    can_approve=bool(available and monitor.high and current.get("recommend")),
                    risk=current["risk"] if available else "unknown",
                    reason=current["reason"] if tick in (None, self.line.tick) else "측정 시각 불일치",
                    quality=current.get("quality"), score=current.get("score"))

    def decide(self, command, *, legacy=False):
        sid = command.get("equipment_id")
        if sid not in IDS or type(command.get("lane", 1)) is not int or command.get("lane", 1) != 1:
            raise ValueError("설비를 선택하세요.")
        events = decide(self.active.get(sid), self.line.tick, command)
        check = None if legacy else self.review(sid)
        if check and check["tick"] != events[0]["evidence"]["sample_tick"]:
            for e in events:
                e["assessment"] = check
        if events[-1]["status"] == "queued":
            if check and not check["can_approve"]:
                raise ValueError("현재 유효한 고위험 신호가 없습니다. 최신 측정을 확인하고 보류하거나 기각하세요.")
            self.line.request(sid)
        for event in events:
            self.record(event)

    def reveal(self):
        if not self.line.done:
            raise ValueError("주문을 먼저 마쳐 주세요.")
        if self.report is None:
            line = self.line
            others = {p: compare(line.seed, line.mode, p)
                      for p in ("reactive", "periodic", "level", "predictive")}
            self.report = dict(seed=line.seed, policies=dict(operator=dict(line.summary(), timeline=line.timeline),
                                                             **others))
        return self.report

    def snapshot(self, *, replay=False, compact=False):
        line = self.line
        stations = []
        for i, sid in enumerate(IDS):
            packet, latest = self._reading(sid)
            if compact and latest:
                latest = {k: latest[k] for k in ("quality", "score", "risk", "reason", "advice") if k in latest}
            station = dict(id=sid, cycles=line.cycles[i], phase=round(line.phase[i], 5),
                           values=packet[1] if packet else None, sample_tick=packet[0] if packet else None,
                           units=packet[2] if packet else None, state=line.states.get(sid, "ready"), result=latest)
            if not replay:
                station["trace"] = list(self.trace[sid])
            stations.append(station)
        summary = line.summary()
        # This retrospective count depends on hidden wear, not on sensor data.
        if line.mode == "blind" and self.report is None:
            summary.pop("healthy_service")
        result = dict(run_id=self.run_id, tick=line.tick, done=line.done,
                      stations=stations, buffers=line.buffers.copy(), queue=[j.copy() for j in line.queue],
                      summary=summary, target=TARGET, due=DUE)
        if compact:
            result["active"] = [{k: ev[k] for k in ("equipment_id", "status", "tick", "revision")}
                                for ev in self.active.values()]
        else:
            result.update(mode=line.mode, next_start=line.starts(), model=VERSION, end=END,
                          active=[dict(ev, review=self.review(sid)) for sid, ev in self.active.items()])
        if not replay:
            result.update(first=self.first.copy(), report=self.report)
        return result


class Desk:
    """One experiment per server. Persist bounded replay instructions, not full RNG state."""

    def __init__(self, store, seed=42):
        self.store, self.seed = store, seed
        self.lock = threading.Lock()
        self.restore()

    def restore(self):
        self.version, self.state = self.store.load()
        self.exp = None
        if self.state:
            saved = self.state
            if saved["model"] != VERSION:
                raise ValueError("저장된 실험은 다른 모델 버전에서 실행되었습니다.")
            exp = Experiment(saved["seed"], saved["mode"], saved["run_id"])
            for at, command in saved["decisions"]:
                if at > exp.line.tick:
                    exp.advance(at - exp.line.tick, pause=False)
                # Pre-upgrade decisions are immutable even if today's review
                # would stop an approval. Only saved instructions can opt out.
                exp.decide(command, legacy=not command.get("recheck"))
            if saved["tick"] > exp.line.tick:
                exp.advance(saved["tick"] - exp.line.tick, pause=False)
            if exp.events != _canonical(self.store.history(exp.run_id, 1000)):
                raise ValueError("저장된 정비 이력을 재현할 수 없습니다.")
            self.exp = exp

    def _snapshot(self, history):
        view = dict(version=self.version, experiment=self.exp.snapshot() if self.exp else None,
                    delivery=self.store.status())
        if history:
            view["history"] = self.store.history(limit=40)
            # Redact only the reader's JSON copy, never a persisted receipt.
            if self.exp and self.exp.line.mode == "blind" and not self.exp.report:
                for event in view["history"]:
                    if event["run_id"] == self.exp.run_id:
                        (event.get("outcome") or {}).pop("healthy_service", None)
        return view

    def load(self, *, history=True):
        with self.lock:
            return self._snapshot(history)

    def control(self, command):
        with self.lock:
            if type(command.get("version")) is not int or command["version"] != self.version:
                raise ValueError("다른 탭에서 진행했습니다. 새로고침해 주세요.")
            action = command.get("action")
            history = command.get("history") is not False
            if action == "reveal" and self.exp:
                self.exp.reveal()
                return self._snapshot(history)
            # Validate before entering the rollback path. Replaying an unchanged
            # completed order would also erase the operator's revealed report.
            if action == "start":
                if self.exp and not self.exp.line.done and command.get("replace") is not True:
                    raise ValueError("기존 주문을 중단할지 확인하세요.")
                mode = command.get("mode")
                seed = random.SystemRandom().randrange(5_000_000, 1 << 31) if mode == "blind" else self.seed
                exp = Experiment(seed, mode, uuid4().hex)
                exp.advance(1)
            elif not self.exp or self.exp.line.done:
                raise ValueError("새 실험을 시작하세요.")
            previous = self.exp
            old_count = len(self.exp.events) if self.exp else 0
            old_events = []
            try:
                if action == "start":
                    if self.exp and not self.exp.line.done:
                        for sid in list(self.exp.active):
                            self.exp.close(sid, "사용자 중단", censored=True)
                        old_events = self.exp.events[old_count:]
                    old_count = 0
                    self.exp = exp
                    self.state = dict(seed=seed, mode=mode, run_id=exp.run_id, model=VERSION, decisions=[])
                elif action == "advance":
                    self.exp.advance(command.get("seconds"))
                else:
                    keys = ("equipment_id", "action", "event_id", "revision", "lane")
                    if action == "defer":
                        keys += ("delay",)
                    elif action == "reject":
                        keys += ("reason",)
                    decision = {k: command[k] for k in keys if k in command}
                    decision["recheck"] = True
                    self.exp.decide(decision)
                    self.state["decisions"].append((self.exp.line.tick, decision))
                self.state["tick"] = self.exp.line.tick
                self.version = self.store.save(self.version, self.state, old_events + self.exp.events[old_count:])
            except Exception:
                self.restore()
                if previous and previous.report and self.exp and self.exp.run_id == previous.run_id:
                    self.exp.report = previous.report
                raise
            return self._snapshot(history)


def _canonical(events):
    # Reconstruct tuple-valued physical channels after JSON roundtrip.
    for event in events:
        for evidence in (event["evidence"], event.get("assessment", {})):
            for key in ("values", "units"):
                if evidence.get(key) is not None:
                    evidence[key] = tuple(evidence[key])
    return events
