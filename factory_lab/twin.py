"""Optional, read-only scene history. Never advance a live controller or call a gateway."""

from bisect import bisect_right
from collections import deque
from copy import deepcopy
import struct
from urllib.parse import parse_qs

from engine import Factory, METRICS, STATIONS
from plant import Plant


WINDOW = 600
MAX_EVENTS = 512
_MOTION = struct.Struct("<3q3d")
_CHANGED = "실행이 바뀌었거나 아직 시작하지 않았습니다. 현재 화면을 다시 확인하세요."


def motion(frame):
    """Keep only the mechanical channels missing from the existing 600-row history."""
    stations = frame["stations"]
    return _MOTION.pack(*(s["cycles"] for s in stations), *(s["phase"] for s in stations))


def _part(n):
    # Four initial pieces, numbered downstream first, then the first raw feed.
    return f"S{n}" if n <= 4 else f"F{n - 4}"


def parts(cycles):
    """A fixed-line part stays in its input buffer until the transfer commits."""
    fed, pressed, packed = cycles
    return {
        "buffers": [[_part(i) for i in range(pressed + 3, fed + 5)],
                    [_part(i) for i in range(packed + 1, pressed + 3)]],
        "last": _part(packed) if packed else None,
    }


def _event(tick, kind, station, message):
    return dict(tick=tick, kind=kind, station=station, message=message)


def _result(source, run, frames, events, **fields):
    first, last = frames[0]["tick"], frames[-1]["tick"]
    return dict(source=source, run_id=run, first=first, last=last,
                truncated=first > (0 if source == "studio" else 1),
                frames=frames, events=sorted(events, key=lambda e: e["tick"])[-MAX_EVENTS:],
                events_truncated=len(events) > MAX_EVENTS, **fields)


def _recover_motion(samples, row, seed):
    """A pre-existing journal has no movement track. Validate a from-start replay."""
    if samples[0][0] != 1:
        return []
    engine, result = Factory(seed), []
    for tick, produced, rows in samples:
        for sid, data in zip(STATIONS, row.iter_unpack(rows)):
            if data[6]:
                engine.inject(sid)
            elif sid in engine.faults:
                engine.repair(sid)
        frame = engine.step()
        if frame["tick"] != tick or frame["produced"] != produced:
            return []
        for s, data in zip(frame["stations"], row.iter_unpack(rows)):
            if s["running"] != data[7] or tuple(s[k] for k in METRICS) != data[:4]:
                return []
        result.append(motion(frame))
    return result


def _vision(lab, run, row, statuses):
    with lab.lock:
        if run != lab.run_id:
            raise ValueError(_CHANGED)
        samples = list(lab.history)
        tracks = list(lab.motion)
        seed, current = lab.seed, motion(lab.frame)
        order = lab.order
        if order:
            inspections = [{k: v for k, v in p.items() if k != "image"} for p in order.pieces]
            defects = order.defects.copy()

    if len(tracks) < len(samples):
        # On restart use the exact local samples to validate reconstructed motion.
        # With no origin we expose only the retained suffix, never infer positions.
        tracks = _recover_motion(samples, row, seed) or tracks or [current]
    frames, events = [], []
    for (tick, produced, rows), track in zip(samples[-len(tracks):], tracks, strict=True):
        values = _MOTION.unpack(track)
        cycles = values[:3]
        fifo = parts(cycles)
        stations = []
        for i, (sid, data) in enumerate(zip(STATIONS, row.iter_unpack(rows))):
            temp, vibration, noise, power, score, status, fault, running, eta = data
            station = dict(id=sid, name=STATIONS[sid][0], cycles=cycles[i], phase=values[i+3],
                           temp=temp, vibration=vibration, noise=noise, power=power, score=score,
                           running=running, fault=fault, status=statuses[status],
                           eta=None if eta < 0 else eta)
            stations.append(station)
            if not frames:
                continue
            prev = frames[-1]["stations"][i]
            if prev["status"] != station["status"]:
                label = {"normal": "정상 복귀", "warning": "이상 감지", "critical": "위험 경보"}
                events.append(_event(tick, station["status"], sid, label[station["status"]]))
            if prev["fault"] != fault:
                events.append(_event(tick, "fault" if fault else "repair", sid,
                                     "마모 신호 시작" if fault else "정비 후 첫 측정"))
        inspection = None
        if order:
            latest = inspections[produced - 1] if produced else None
            rejected = bisect_right(defects, produced)
            inspection = dict(checked=produced, rejected=rejected, good=produced - rejected,
                              target=order.target, latest=latest, defects=defects[:rejected])
            if latest and latest["tick"] == tick and latest["rejected"]:
                events.append(_event(tick, "reject", "PACK-03", f"검사 #{produced} · 불량 분리"))
        frames.append(dict(tick=tick, run_id=run, stations=stations, produced=produced,
                           fed=cycles[0], buffers=list(map(len, fifo["buffers"])),
                           parts=fifo, order=inspection))
    return _result("vision", run, frames, events)


def _maintenance(desk, run):
    from maintenance import Experiment

    with desk.lock:
        if not desk.state or run != desk.state["run_id"]:
            raise ValueError(_CHANGED)
        saved = deepcopy(desk.state)
        version = desk.version
    # Replay only recorded decisions into an isolated, non-persistent experiment.
    # No reveal(), no scenario labels, no RNG state and no future measurement.
    exp = Experiment(saved["seed"], saved["mode"], run)
    frames, events = [], []
    decisions = iter(saved["decisions"])
    pending = next(decisions, None)
    for tick in range(1, saved["tick"] + 1):
        exp.advance(1, pause=False)
        while pending and pending[0] == tick:
            command = pending[1]
            exp.decide(command, legacy=not command.get("recheck"))
            pending = next(decisions, None)
        frame = exp.snapshot()
        # History itself supplies the trace. Keep the final revision within each
        # tick while retaining all transitions as independently seekable events.
        for station in frame["stations"]:
            station.pop("trace")
        frame.pop("first")
        frame.pop("report")
        frames.append(frame)
    labels = dict(anomaly="이상 감지", spike="일시 이상", forecast="정비 권고", stop="기능 정지",
                  open="확인 요청", acknowledged="권고 확인", deferred="보류", rejected="기각",
                  approved="승인", queued="기사 대기", repairing="정비 시작",
                  recovered="정비 완료", closed="사건 종료")
    for tick, sid, kind in exp.first:
        events.append(_event(tick, kind, sid, labels.get(kind, "센서 품질 확인")))
    for e in exp.events:
        kind = e["status"]
        if kind != "open" or e["revision"] > 1:
            events.append(_event(e["tick"], kind, e["equipment_id"], labels[kind]))
    return _result("maintenance", run, frames, events, version=version)


def _serial(plant, stage, rank):
    """Map an ordered release after inspection back through recorded rejects."""
    if stage <= plant.gate or not plant.rejected:
        return rank
    if not plant.ops:
        return None  # Plain legacy lines have no durable rejection index.
    # The n-th accepted part is the first serial with n passing decisions.
    rejects = plant.ops._scrapped
    low, high = rank, rank + len(rejects)
    while low < high:
        mid = (low + high) // 2
        if mid - bisect_right(rejects, mid) >= rank:
            high = mid
        else:
            low = mid + 1
    return low


def identify(plant, frame):
    """Annotate a fresh studio view only. Do not alter journal fingerprints."""
    for i, station in enumerate(frame["stations"]):
        if i in plant.cells or plant.work[i] is None:
            continue
        if i == plant.gate and plant.ops and plant.ops.reworking:
            serial = plant.ops.reworking
        else:
            rank = plant.cycles[i] + int(plant.work[i] < station["cycle"])
            serial = _serial(plant, i, rank)
        if serial is not None:
            station["serial"] = serial
    for move in frame["transfers"]:
        index = move["dest"]
        link = plant.links[index]
        # A dedicated shuttle accrues outbound and return time. A shared
        # truck tracks its empty approach separately from loaded travel.
        legs = 1 if plant.ops and plant.ops.shared else 2
        rank = link.elapsed // (legs * link.duration) + 1
        move["trip"] = f"{index}:{rank}"
        if move["qty"]:
            serial = _serial(plant, index, rank)
            if serial is not None:
                move["serial"] = serial


class Script:
    """Bound studio replay by two rolling blocks, keeping no per-tick snapshots.

    The existing SQLite journal replays these same commands during recovery.
    One block can cover a long quiet period without growing on each advance.
    """

    def __init__(self):
        self.blocks = deque(maxlen=2)

    def record(self, plant, command):
        action = command["action"]
        if action == "edit":
            self.blocks.clear()
        elif action == "start":
            self.blocks.clear()
            self.blocks.append((None, []))
        elif action != "publish":
            checkpoint, ops = self.blocks[-1]
            if action != "advance":
                # Reproduce elapsed production between commands from their ticks.
                keys = ("index", "qty", "duration", "delay", "lane", "seconds")
                op = dict(action=action, **{k: command[k] for k in keys if type(command.get(k)) is int})
                if action == "ops":
                    op["kind"] = command["kind"]
                    if op["kind"] == "resolve":
                        op["decision"] = command["decision"]
                at = plant.tick - (op["seconds"] if action == "ops" and op["kind"] == "wait" else 0)
                ops.append((at, op))
            if len(ops) >= 512 or plant.tick - (checkpoint.tick if checkpoint else 0) >= 30_000:
                self.blocks.append((deepcopy(plant), []))

    def plan(self, first):
        checkpoint, ops = self.blocks[0]
        if len(self.blocks) == 2:
            latest, tail = self.blocks[-1]
            if latest.tick <= first:
                checkpoint, ops = latest, tail
            else:
                ops = ops + tail
        return checkpoint, list(ops)


def _studio(studio, run):
    with studio.lock:
        if run != studio.run_id or not studio.plant:
            raise ValueError(_CHANGED)
        config, end, rev = studio.plant.config, studio.plant.tick, studio.rev
        # Cap the number of materialized lane rows for large layouts.
        count = sum(studio.plant.ops.sizes) if studio.plant.ops else len(studio.plant.stations)
        limit = min(WINDOW, 8_400 // count)
        first = max(0, end - limit + 1)
        checkpoint, operations = studio.tape.plan(first)

    plant = deepcopy(checkpoint) if checkpoint is not None else Plant(config)
    first = max(first, plant.tick)
    frames, events = [], []

    def capture():
        if plant.tick < first:
            return
        state = plant.snapshot()
        identify(plant, state)
        log = state.pop("events")
        frame = dict(tick=plant.tick, run_id=run, plant=state)
        if frames and frames[-1]["tick"] == plant.tick:
            frames.pop()
            while events and events[-1]["tick"] == plant.tick:
                events.pop()
        frames.append(frame)
        for event in reversed(log):
            if event["tick"] == plant.tick:
                events.append(dict(event, station=None))

    def advance(target, waiting=False):
        while plant.tick < target:
            before = plant.tick
            seconds = min(target - before, max(1, first - before))
            if waiting:
                plant.operate(dict(kind="wait", seconds=seconds))
            else:
                plant.advance(seconds)
            if plant.tick <= before:
                raise ValueError("기록한 시점까지 진행할 수 없습니다.")
            capture()

    capture()
    for tick, command in operations:
        advance(tick)
        action = command["action"]
        if action == "receive":
            plant.receive(command["index"], command["qty"])
        elif action == "ship":
            plant.ship(command.get("qty"))
        elif command["kind"] == "wait":
            advance(tick + command["seconds"], waiting=True)
            continue
        else:
            plant.operate(command)
        capture()
    advance(end)
    return _result("studio", run, frames, events, config=config, rev=rev)


def replay(server, query, row, statuses):
    args = parse_qs(query, keep_blank_values=True, max_num_fields=4)
    if set(args) != {"source", "run"} or any(len(values) != 1 for values in args.values()):
        raise ValueError("기록 출처와 실행 ID를 지정하세요.")
    source, run = args["source"][0], args["run"][0]
    if not run:
        raise ValueError(_CHANGED)
    # Never lazily create a new vision run/clock merely to inspect history.
    if source == "vision":
        lab = getattr(server, "_lab", vars(server).get("lab"))
        if lab is None:
            raise ValueError(_CHANGED)
        return _vision(lab, run, row, statuses)
    if source == "maintenance":
        desk = getattr(server, "_desk", vars(server).get("desk"))
        if desk is None:
            raise ValueError(_CHANGED)
        return _maintenance(desk, run)
    if source == "studio":
        return _studio(server.studio, run)
    raise ValueError("기록 출처를 확인하세요.")
