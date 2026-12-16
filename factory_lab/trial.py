"""A finite 1 Hz order with independent material, staffing, wear and noise streams."""

import random

from engine import CAPACITY, CYCLE_SECONDS, INITIAL_PHASE, METRICS, STATIONS
from wear import Machine


IDS = tuple(STATIONS)
TARGET, DUE, END = 50, 215, 275
PREVENT, REPAIR = 10, 38
UNITS = tuple(value[1] for value in METRICS.values())


def scenario(seed, mode):
    if mode == "guide":
        return {"PRESS-02": "slow"}
    if mode == "pair":
        return {"PRESS-02": "fast", "FEED-01": "slow"}
    if mode == "repeat":
        return {"PRESS-02": "fast"}
    if mode in ("quality", "drift"):
        return {}
    if mode == "blind":
        rng = random.Random(f"assignment/{seed}")
        return {rng.choice(IDS): rng.choice(("slow", "intermittent", "fast", "sudden", "normal", "normal"))}
    raise ValueError("알 수 없는 실험입니다.")


def packet(tick, values, mode):
    """Independent collection issues in the diagnostic exercise."""
    units = UNITS
    if mode == "drift" and 48 <= tick < 84:
        # Correlated calibration drift can imitate real damage.
        t, v, n, p = values
        bias = (tick - 47) / 34
        values = round(t + 2 * bias**2, 2), round(v + bias, 3), round(n + 3 * bias, 2), p
    if mode == "quality":
        if tick in (21, 22):
            values = None
        elif 34 <= tick < 47:
            values = (56.7, 1.4, 75.0, 8.0)
        elif tick == 59:
            values = (910.0, *values[1:])
        elif tick == 76:
            units = ("°F", *units[1:])
        elif tick == 93:
            tick -= 1
        elif tick == 109:
            tick -= 3
        elif tick == 132:
            values = (values[0], values[1] + 1.8, *values[2:])
    return tick, values, units


class OrderLine:
    """Simulate mechanics only. No model, recommendation or approval policy."""

    def __init__(self, seed, mode, *, metered=True, loads=None):
        if metered and loads is not None:
            raise ValueError("Shared load draws are for unmetered replay only")
        self.metered, self.loads = metered, loads
        self.seed, self.mode = seed, mode
        assignment = scenario(seed, mode)
        self.machines = {s: Machine(seed, s, assignment.get(s, "normal")) for s in IDS}
        self.phase = list(INITIAL_PHASE)
        self.buffers = [2, 2]
        self.cycles = [0, 0, 0]
        self.tick = 0
        self.queue = []
        self.timeline = []
        self.measurements = {}
        self.states = {}
        # Shortage and outside technician assignment are independent of decisions.
        self.shortage = random.Random(f"material/{seed}").randint(18, 45)
        staff = random.Random(f"staff/{seed}")
        self.unavailable = (staff.randint(60, 82), staff.randint(87, 115))
        self.stats = dict(failures=0, corrective_s=0, planned_s=0, queue_s=0, service_s=0,
                          approved=0, healthy_service=0, starved_s=0, blocked_s=0, stock_s=0)

    @property
    def done(self):
        return self.tick >= END or self.cycles[2] >= TARGET

    def summary(self):
        shipped = self.cycles[2] == TARGET
        return dict(**self.stats, good=self.cycles[2], shipped_s=self.tick if shipped else None,
                    delay_s=max(0, self.tick - DUE), incomplete=int(not shipped))

    def starts(self):
        """First service second of a newly requested job (one-based)."""
        t = self.tick + 1
        start, stop = self.unavailable
        if start <= t < stop:
            t = stop
        for job in self.queue:
            new = t + job["left"]
            t = new + stop - start if t < start <= new else new
        return t

    def request(self, sid):
        if self.done or sid not in self.machines or any(j["sid"] == sid for j in self.queue):
            raise ValueError("정비 요청이 중복되거나 주문이 종료되었습니다.")
        machine = self.machines[sid]
        self.queue.append(dict(sid=sid, left=REPAIR if machine.failed else PREVENT,
                               failed=machine.failed, started=False))
        self.stats["approved"] += 1

    def step(self):
        if self.done:
            raise ValueError("종료된 주문입니다.")
        self.tick += 1
        tick = self.tick
        changes = []
        technician = not self.unavailable[0] <= tick < self.unavailable[1]
        active = self.queue[0] if self.queue and technician else None
        if active:
            sid = active["sid"]
            if not active["started"]:
                active["started"] = True
                changes.append((sid, "repairing"))
                self.stats["healthy_service"] += int(self.machines[sid].wear == 0)
            active["left"] -= 1
            self.stats["service_s"] += 1
        self.stats["queue_s"] += len(self.queue) - bool(active)
        held = {job["sid"] for job in self.queue} if self.queue else ()
        for i in (2, 1, 0):
            sid = IDS[i]
            m = self.machines[sid]
            if self.mode == "repeat" and tick == 146 and sid == "PRESS-02":
                m.onset = 146
            if tick == m.onset:
                self.timeline.append((tick, sid, "onset", m.kind))
            failed = m.failed
            if sid in held:
                state = "repair" if active and active["sid"] == sid else "queued"
            elif failed:
                state = "failed"
            elif not i and self.shortage <= tick < self.shortage + 5:
                state = "stock"
            elif i < 2 and self.buffers[i] == CAPACITY:
                state = "blocked"
            elif i and not self.buffers[i-1]:
                state = "starved"
            else:
                state = "running"
            row = m.step(state == "running", sid in held, self.metered,
                         self.loads[sid] if self.loads is not None else None)
            if m.failed and not failed:
                state = "failed"
                changes.append((sid, "failed"))
                self.stats["failures"] += 1
            if m.failed:
                self.stats["corrective_s"] += 1
            elif sid in held:
                self.stats["planned_s"] += 1
            elif state != "running":
                self.stats[state + "_s"] += 1
            else:
                self.phase[i] += 1 / (CYCLE_SECONDS * (1 + 0.32 * m.wear**2))
                if self.phase[i] >= 1:
                    self.cycles[i] += 1
                    self.phase[i] -= 1
                    if i:
                        self.buffers[i-1] -= 1
                    if i < 2:
                        self.buffers[i] += 1
            if self.metered:
                self.measurements[sid] = packet(tick, row, self.mode if i == 1 else "")
            self.states[sid] = state
        if active and not active["left"]:
            sid = self.queue.pop(0)["sid"]
            self.machines[sid].repair()
            changes.append((sid, "recovered"))
        for sid, status in changes:
            self.timeline.append((tick, sid, status, None))
        return changes
