"""Cycle-end evidence and approval for the editable plant. No 1 Hz risk inference."""

from uuid import uuid4

from advisory import change, decide, propose


def work_end(ops, tick, seconds):
    # The single technician works FIFO, with fixed shift breaks.
    day, offset = divmod(tick, ops.period)
    last = day * ops.shift + min(offset, ops.shift) + seconds - 1
    day, offset = divmod(last, ops.shift)
    return day * ops.period + offset + 1


def machines(plant):
    if not plant or not plant.ops:
        return []
    ops = plant.ops
    latest = {}
    if ops.camera:
        remaining = len(ops.machine)
        for row in reversed(ops.camera.samples):
            key = row["station"], row.get("lane", 1)
            if key not in latest:
                latest[key] = [row]
            elif len(latest[key]) == 1:
                latest[key].append(row)
                remaining -= 1
                if not remaining:
                    break
    result = []
    for slot, (index, lane) in enumerate(ops.machine):
        sid = plant.stations[index]["id"]
        samples = latest.get((sid, lane), [])
        gap = samples[0]["tick"] - samples[1]["tick"] if len(samples) == 2 else None
        result.append(dict(index=index, lane=lane, equipment_id=sid, name=ops.machine_name(plant, slot),
                           blocked=slot in ops.blocked, sample=samples[0] if samples else None, gap=gap))
    return result


class StudioCare:
    """Used under Studio.lock. Stock, shifts and queue changes are journaled with approvals."""

    def __init__(self, store):
        self.store = store
        self.restore()

    def restore(self):
        self.version, saved = self.store.load("studio")
        self.engaged = saved or []

    def _save(self, studio, command, events):
        def write(db):
            studio.journal.write_studio(db, studio, command)

        try:
            self.version = self.store.save(self.version, self.engaged, events, "studio",
                                           write if command and studio.journal else None)
        except Exception:
            self.restore()
            if command and studio.journal:
                studio.restore()
            raise

    def follow(self, studio, command):
        plant = studio.plant
        tick = plant.tick if plant else command["_end_tick"]
        events, remaining = [], []
        for ev in self.engaged:
            if ev["status"] == "deferred" and tick >= ev["revisit"]:
                ev = change(ev, ev["revisit"], "open")
                events.append(ev)
            if ev["status"] == "queued" and tick >= ev["start"]:
                ev = change(ev, ev["start"], "repairing")
                events.append(ev)
            if ev["status"] == "repairing" and tick >= ev["finish"]:
                ev = change(ev, ev["finish"], "recovered")
                events.extend((ev, change(ev, ev["finish"], "closed", reason="가상 예방정비 완료",
                                          outcome=dict(service_complete=True, risk="unknown"))))
            elif not plant or plant.status == "completed":
                events.append(change(ev, tick, "closed", reason="설계 실험 종료",
                                     outcome=dict(censored=True)))
            else:
                remaining.append(ev)
        self.engaged = remaining
        self._save(studio, command, events)

    def snapshot(self, studio):
        plant = studio.plant
        return dict(rev=studio.rev, run_id=studio.run_id, machines=machines(plant),
                    tick=plant.tick if plant else 0, active=self.engaged.copy(),
                    complete=bool(plant and plant.status == "completed"))

    def control(self, studio, command):
        plant = studio.plant
        if not plant or not plant.ops or plant.status == "completed" or command.get("rev") != studio.rev:
            raise ValueError("운영 설정을 적용한 생산 실험을 열고 최신 상태를 확인하세요.")
        lane = command.get("lane")
        sid = command.get("equipment_id")
        machine = next((m for m in machines(plant) if m["equipment_id"] == sid and m["lane"] == lane), None)
        if type(lane) is not int or not machine:
            raise ValueError("실제 가동 중인 호기를 선택하세요.")
        current = next((e for e in self.engaged if e["equipment_id"] == sid and e["lane"] == lane), None)
        operation = None
        if command.get("action") == "propose":
            if current or machine["blocked"]:
                raise ValueError("이 호기에 미결 요청이나 정비가 있습니다.")
            sample = machine["sample"]
            evidence = dict(source="cycle", risk="unknown", sample=sample, gap=machine["gap"],
                            reason="부품 완료 시점의 측정값 · 30초 예측 보류" if sample else "센서 표본 없음 · 예측 보류",
                            advice="호기별 작업 이력과 점검 필요성을 확인하세요.",
                            duration=plant.ops.cfg["pm_time"])
            event = propose(studio.run_id, sid, lane, plant.tick, "studio-cycle-review-1", evidence)
            event["event_id"] = uuid4().hex
            events = [event]
        else:
            events = decide(current, plant.tick, command)
            if events[-1]["status"] == "queued":
                waiting = sum(job[1] for job in plant.ops.queue)
                duration = current["evidence"]["duration"]
                operation = dict(action="ops", kind="inspection", index=machine["index"],
                                 lane=lane, duration=duration)
                events[-1].update(start=work_end(plant.ops, plant.tick, waiting + 1),
                                  finish=work_end(plant.ops, plant.tick, waiting + duration))
                studio.apply(operation)
            self.engaged.remove(current)
        if events[-1]["status"] != "rejected":
            self.engaged.append(events[-1])
        self._save(studio, operation, events)
        studio.rev = uuid4().hex
        return self.snapshot(studio)
