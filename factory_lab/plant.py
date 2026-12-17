"""A configurable, discrete-time line for the Factory Lab layout editor.

One material kit becomes one piece. Processing follows the station list.
The default uses independent shuttles. Optional operations add an exclusive
shared vehicle or crossing locks, shifts, repair, FIFO lots and reinspection.
"""

import math
import random
import re
from collections import deque
from dataclasses import dataclass

if __package__:
    from .plant_ops import Operations, configure
else:
    from plant_ops import Operations, configure

KINDS = ("feed", "cut", "press", "assemble", "inspect", "pack")
INBOUND, OUTBOUND = (-1, 3), (10, 3)


def presets():
    """Return editable examples, with illustrative KRW prices and cycle times."""
    def recipe(product, name, target, price, defect_pct, seed, scrap_cost, bom, route):
        materials = [dict(name=part, per_unit=n, stock=stock, cost=cost)
                     for part, n, stock, cost in bom]
        stations = [dict(id=f"s{i}", name=label, kind=kind, x=x, y=y, cycle=cycle,
                         buffer=cap, kw=kw)
                    for i, (label, kind, x, y, cycle, cap, kw) in enumerate(route, 1)]
        return dict(product=product, name=name, target=target, price=price,
                    defect_pct=defect_pct, seed=seed, labor_per_hour=24000,
                    power_per_kwh=160, scrap_cost=scrap_cost, materials=materials,
                    stations=stations)

    return [
        recipe("washer", "스테인리스 와셔", 20, 850, 5, 78, 70,
               [("강판 블랭크", 1, 25, 380), ("포장재", 1, 25, 50)],
               [("소재 공급", "feed", 1, 3, 3, 3, 1.8),
                ("프레스 성형", "press", 3, 1, 5, 2, 8.4),
                ("외관 검사", "inspect", 6, 3, 3, 2, 0.8),
                ("자동 포장", "pack", 8, 1, 4, 3, 2.6)]),
        recipe("bearing", "베어링 모듈", 15, 9800, 8, 12, 350,
               [("하우징", 1, 20, 3200), ("베어링", 2, 40, 1750), ("볼트", 4, 80, 70)],
               [("부품 공급", "feed", 1, 2, 4, 3, 1.6),
                ("압입", "press", 3, 4, 7, 2, 9.2),
                ("볼트 체결", "assemble", 5, 2, 10, 2, 3.8),
                ("회전 검사", "inspect", 7, 4, 6, 2, 1.2),
                ("포장", "pack", 8, 1, 5, 2, 2.4)]),
        recipe("bracket", "알루미늄 브래킷", 12, 4100, 10, 34, 130,
               [("알루미늄 판재", 1, 16, 2350)],
               [("판재 절단", "cut", 1, 2, 8, 2, 5.2),
                ("절곡", "press", 4, 4, 6, 2, 7.8),
                ("치수 검사", "inspect", 7, 2, 3, 3, 0.9)]),
    ]


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} 값은 {low:,}~{high:,} 사이의 정수여야 합니다.")
    return value


def _name(value, label):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 30
            or not value.isprintable() or "<" in value or ">" in value):
        raise ValueError(f"{label} 이름을 1~30자로 입력하세요.")
    return value.strip()


def _identifier(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value):
        raise ValueError(f"{label} ID는 영문, 숫자, 밑줄, 하이픈으로 1~32자까지 입력하세요.")
    return value


def _rows(value, high, label):
    if (not isinstance(value, list) or not 1 <= len(value) <= high
            or not all(isinstance(row, dict) for row in value)):
        raise ValueError(f"{label} 항목을 1~{high}개 등록하세요.")
    return value


def validate(config):
    """Copy only known fields. Station order, not screen position, defines flow."""
    if not isinstance(config, dict):
        raise ValueError("공장 설정이 올바르지 않습니다.")
    materials = []
    for row in _rows(config.get("materials"), 8, "자재"):
        name = _name(row.get("name"), "자재")
        if any(m["name"] == name for m in materials):
            raise ValueError("자재 이름이 중복됩니다.")
        materials.append(dict(name=name,
                              per_unit=_integer(row.get("per_unit"), 1, 100, "소요량"),
                              stock=_integer(row.get("stock"), 0, 100_000_000, "자재 재고"),
                              cost=_integer(row.get("cost"), 0, 10_000_000, "자재 단가")))
    stations = []
    for row in _rows(config.get("stations"), 12, "설비"):
        sid = _identifier(row.get("id"), "설비")
        x = _integer(row.get("x"), 0, 9, "가로 좌표")
        y = _integer(row.get("y"), 0, 5, "세로 좌표")
        if any(s["id"] == sid for s in stations):
            raise ValueError("설비 ID가 중복됩니다.")
        if any((s["x"], s["y"]) == (x, y) for s in stations):
            raise ValueError("한 칸에는 설비 한 대만 배치할 수 있습니다.")
        if row.get("kind") not in KINDS:
            raise ValueError("지원하지 않는 설비 종류입니다.")
        kw = row.get("kw")
        if type(kw) not in (int, float) or not 0 <= kw <= 1000:
            raise ValueError("설비 전력은 0~1,000 kW 범위로 입력하세요.")
        stations.append(dict(id=sid, name=_name(row.get("name"), "설비"),
                             kind=row["kind"], x=x, y=y, kw=kw,
                             cycle=_integer(row.get("cycle"), 1, 300, "작업 시간"),
                             buffer=_integer(row.get("buffer"), 1, 50, "대기 공간")))
        if "facing" in row:
            if type(row["facing"]) is not int or row["facing"] not in (0, 90, 180, 270):
                raise ValueError("설비 방향은 0, 90, 180, 270도 중에서 선택하세요.")
            stations[-1]["facing"] = row["facing"]
    result = dict(product=_identifier(config.get("product"), "제품"),
                name=_name(config.get("name"), "제품"), stations=stations, materials=materials,
                target=_integer(config.get("target"), 1, 10_000, "목표 수량"),
                seed=_integer(config.get("seed"), 0, 2**31 - 1, "시드"),
                price=_integer(config.get("price"), 0, 10_000_000, "판매 단가"),
                defect_pct=_integer(config.get("defect_pct"), 0, 50, "불량률"),
                labor_per_hour=_integer(config.get("labor_per_hour"), 0, 10_000_000, "시간당 인건비"),
                power_per_kwh=_integer(config.get("power_per_kwh"), 0, 100_000, "전력 단가"),
                scrap_cost=_integer(config.get("scrap_cost"), 0, 10_000_000, "불량 처리비"))
    if "ops" in config:
        result["ops"] = configure(config["ops"], stations, materials)
        if result["ops"]["camera"] and (
                result["product"] != "washer" or result["target"] > 100
                or not any(s["kind"] == "inspect" for s in stations)):
            raise ValueError("합성 카메라는 검사 설비가 있는 와셔 주문 100개까지 사용하세요.")
    return result


class _Shuttle:
    """An outbound trip reserves one input slot. The return trip is empty."""

    def __init__(self, source, start, end):
        self.source = source
        self.start = start
        self.end = end
        self.length = math.dist(start, end)
        self.duration = math.ceil(self.length)
        self.position = self.direction = 0
        self.elapsed = 0

    def snapshot(self, last):
        p = self.position / self.duration
        x, y = (a + (b - a) * p for a, b in zip(self.start, self.end))
        return dict(source=self.source, dest=self.source + 1, x=x, y=y, progress=p,
                    qty=int(self.direction == 1),
                    kind="raw" if self.source < 0 else "finished" if self.source == last else "wip")


@dataclass(slots=True)
class _Lane:
    number: int
    slot: int
    cycles: int = 0
    busy: int = 0
    serial: int | None = None
    value: int = 0
    approved: bool = False


class _Parallel:
    """A shared input queue with cyclic assignment and an ordered merge.

    A finished piece occupies its machine until all earlier pieces have
    departed or been scrapped. This keeps the merge bounded by machine count.
    """

    def __init__(self, ops, index):
        self.i = index
        self.lanes = [_Lane(n, ops.slots[index, n]) for n in range(1, ops.sizes[index] + 1)]
        self.order = deque()
        self.next_lane = self.assigned = 0

    def _release(self):
        lane = self.order.popleft()
        lane.serial = None
        lane.value = 0
        lane.approved = False

    def resolve(self, plant, choice):
        if choice == "scrap":
            self._release()
        else:
            self.order[0].value = -plant.ops.cfg["rework_time"]
        plant.work[self.i] = self.order[0].value if self.order else None

    def _load(self, plant):
        i, ops = self.i, plant.ops
        size = len(self.lanes)
        first = self.next_lane
        for n in range(size):
            if not plant.queue[i]:
                break
            index = (first + n) % size
            lane = self.lanes[index]
            if lane.serial is not None or lane.slot in ops.blocked:
                continue
            plant.queue[i] -= 1
            self.assigned += 1
            lane.serial = (self.assigned if i <= plant.gate else ops._accepted[self.assigned - 1])
            self.order.append(lane)
            self.next_lane = (index + 1) % size

    def advance(self, plant, dt, next_dt, delivered):
        i, ops = self.i, plant.ops
        cycle = plant.stations[i]["cycle"]
        for lane in self.order:
            if lane.slot in ops.blocked or lane.value == cycle:
                continue
            lane.value += dt
            lane.busy += dt
            plant.busy[i] += dt
            if lane.value == cycle and i != plant.gate:
                lane.cycles += 1
                plant.cycles[i] += 1
                ops.cycle_end(plant, i, lane)

        # Consume quality decisions in original kit order even if one lane
        # was stopped mid-cycle. A recheck stays on the same head machine.
        while self.order:
            head = self.order[0]
            if head.value != cycle or head.slot in ops.blocked:
                break
            if i == plant.gate and not head.approved:
                if not ops.reworking:
                    head.cycles += 1
                    plant.cycles[i] += 1
                    ops.cycle_end(plant, i, head)
                decision = ops.inspect(plant, head)
                if decision == "scrap":
                    self._release()
                    continue
                if decision == "rework":
                    head.value = -ops.cfg["rework_time"]
                    break
                if decision == "hold":
                    break
                head.approved = True
                if head.slot in ops.blocked:
                    break
            if not plant._dispatch(i, delivered):
                break
            outgoing = plant.links[i + 1]
            next_dt = min(next_dt, outgoing.duration - outgoing.position)
            self._release()

        if (plant.queue[i] and len(self.order) < len(self.lanes)
                and not (i == plant.gate and ops.hold)):
            self._load(plant)
        for lane in self.order:
            if lane.value < cycle and lane.slot not in ops.blocked:
                next_dt = min(next_dt, cycle - lane.value)
        plant.work[i] = self.order[0].value if self.order else None
        return next_dt

    _priority = {name: i for i, name in enumerate(("done", "hold", "off", "rework", "busy", "blocked", "down", "idle"))}

    def snapshot(self, plant, spec, compact=False):
        i, ops = self.i, plant.ops
        off = ops.off(plant.tick)
        best = len(self._priority)
        rows = []
        for lane in self.lanes:
            extra = (ops.cfg["rework_time"] if i == plant.gate and ops.reworking
                     and lane.serial == ops.reworking else 0)
            progress = (lane.value + extra) / (spec["cycle"] + extra)
            if plant.status == "completed":
                state = "done"
            elif i == plant.gate and ops.hold and lane.serial == ops.hold:
                state = "hold"
            elif off:
                state = "off"
            elif lane.slot in ops.blocked:
                state = "down"
            elif extra:
                state = "rework"
            elif lane.serial is None:
                state = "idle"
            else:
                state = "blocked" if lane.value == spec["cycle"] else "busy"
            utilization = round(lane.busy * 100 / plant.tick, 1) if plant.tick else 0
            down, queued = ops.down[lane.slot], ops.queued[lane.slot]
            if compact:
                # Positional fields are unpacked only when seeking in twin-studio.js.
                rows.append((lane.number, lane.serial, lane.cycles, state, progress, down, queued, utilization))
            else:
                rows.append(dict(lane=lane.number, serial=lane.serial, cycles=lane.cycles, state=state,
                                 progress=progress, down=down, queued=queued, utilization=utilization))
            rank = self._priority[state]
            if rank < best:
                best, focus, value = rank, state, progress
        return dict(spec, state=focus, progress=value,
                    queue=plant.queue[i], cycles=plant.cycles[i], lanes=rows,
                    merge=[lane.serial for lane in self.order],
                    utilization=round(plant.busy[i] * 100 / (len(rows) * plant.tick), 1)
                    if plant.tick else 0)


class _FifoCell:
    """Availability of identical, uninterrupted lanes with an ordered exit.

    Without downtime or rework all lanes run for the same duration. Their
    releases are in assignment order, so the next lane is always the oldest
    one, even if several become available at the same instant.
    """
    __slots__ = ("cell", "lane_free", "running", "lane")

    def __init__(self, cell):
        self.cell = cell
        count = len(cell.lanes)
        self.lane_free = deque([0] * count, maxlen=count)
        self.running, cell.order = cell.order, deque()

    def process(self, plant, at, slots, cycle, end):
        cell = self.cell
        i = cell.i
        if self.running:
            lane = self.running.popleft()
            start = -lane.value
        else:
            start = max(at, self.lane_free[0])
            slots.append(start)
            if start > end:
                plant.queue[i] += 1
                return None
            lane = cell.lanes[cell.next_lane]
            cell.next_lane = (cell.next_lane + 1) % len(cell.lanes)
            cell.assigned += 1
            lane.serial = (cell.assigned if i <= plant.gate else plant.ops._accepted[cell.assigned - 1])
        self.lane = lane
        finish = start + cycle
        duration = min(finish, end) - max(0, start)
        lane.busy += duration
        plant.busy[i] += duration
        lane.value += duration
        # An inspection is counted only when this piece reaches the front.
        # A completed, previously approved piece must not draw a second time.
        if i == plant.gate and not lane.approved:
            finish = max(finish, self.lane_free[-1])
        if finish > end:
            self.release(end + 1, end)
            return None
        if finish:
            lane.cycles += 1
            plant.cycles[i] += 1
        return finish

    def release(self, departure, end):
        self.lane_free.append(departure)
        if departure > end:
            self.cell.order.append(self.lane)
        else:
            self.lane.serial = None
            self.lane.value = 0
            self.lane.approved = False


class Plant:
    """One product route, with optional parallel machines at any stage."""

    def __init__(self, config):
        self.config = cfg = validate(config)
        self.target = cfg["target"]
        self.seeded = random.Random(cfg["seed"])
        self.stations = cfg["stations"]
        self.materials = cfg["materials"]
        self.tick = self.started = self.inspected = self.rejected = self.good = self.shipped = 0
        self.received = [0] * len(self.materials)
        self._supply = self._total_kits()
        count = len(self.stations)
        self.queue = [0] * count
        self.work = [None] * count
        self.cycles = [0] * count
        self.busy = [0] * count
        self.gate = next((i for i, s in enumerate(self.stations) if s["kind"] == "inspect"),
                         count - 1)
        path = [INBOUND, *((s["x"], s["y"]) for s in self.stations), OUTBOUND]
        self.links = [_Shuttle(i - 1, a, b) for i, (a, b) in enumerate(zip(path, path[1:]))]
        self.events = deque(maxlen=50)
        self.status = "running"
        self._log(f'{cfg["name"]} · 양품 {self.target}개 생산 지시')
        self.ops = Operations(self) if "ops" in cfg else None
        self.cells = {}
        if self.ops:
            self.cells = {i: _Parallel(self.ops, i) for i, n in enumerate(self.ops.sizes) if n > 1}
            self.ops.due(self)
        self._stock_status()

    def operate(self, command):
        if not self.ops or self.status == "completed":
            raise ValueError("운영 설정을 적용한 생산 중에만 사용할 수 있습니다.")
        self.ops.command(self, command)

    def lot_report(self, *, stream=False):
        """In streaming mode consume lots and shipments before changing the plant."""
        return self.ops.trace(self, stream=stream) if self.ops else None

    def _log(self, message, kind="system"):
        self.events.appendleft(dict(tick=self.tick, message=message, kind=kind))

    def _total_kits(self):
        # Every start consumes one fixed BOM. The total number of kits this
        # run can use changes only on receipt, not on each plant tick.
        return min((m["stock"] + n) // m["per_unit"]
                   for m, n in zip(self.materials, self.received))

    @property
    def stock(self):
        return [m["stock"] + n - self.started * m["per_unit"]
                for m, n in zip(self.materials, self.received)]

    def starved(self):
        return self.started == self.good + self.rejected and self.started == self._supply and self.good < self.target

    def _stock_status(self):
        # Drain the whole line before freezing. In-flight parts might be rejected.
        if self.ops and self.ops.hold:
            self.status = "waiting"
        elif self.starved() and not (self.ops and self.ops.receipts):
            if self.status != "waiting":
                self._log("자재 부족 · 입고 대기", "warning")
            self.status = "waiting"
        elif self.status == "waiting":
            self.status = "running"
            self._log("작업 재개" if self.ops else "자재 확보 · 생산 재개", "normal")

    def receive(self, index, qty):
        if self.status == "completed":
            raise ValueError("완료된 작업입니다.")
        _integer(index, 0, len(self.materials) - 1, "자재 번호")
        _integer(qty, 1, 100_000_000, "입고량")
        if self.stock[index] + qty > 100_000_000:
            raise ValueError("자재 재고 한도를 초과합니다.")
        if self.ops:
            self.ops.check_stock(self, index, qty)
            self.ops.record_lot(index, qty, self.tick)
        self.received[index] += qty
        self._supply = self._total_kits()
        self._log(f'{self.materials[index]["name"]} {qty}개 입고')
        self._stock_status()

    def ship(self, qty=None):
        available = self.good - self.shipped
        if not available:
            raise ValueError("출하할 완제품이 없습니다.")
        if qty is None:
            qty = available
        self.shipped += _integer(qty, 1, available, "출하량")
        if self.ops:
            self.ops.record_shipment(self, qty)
        self._log(f"완제품 {qty}개 출하", "normal")
        if self.shipped == self.target:
            self.status = "completed"
            self._log(f"작업 완료 · 양품 {self.good}개, 불량 {self.rejected}개", "normal")

    def _feed(self):
        # Each reject opens exactly one replacement slot, never a whole new lot.
        if (self.links[0].direction or self.started - self.rejected >= self.target
                or self.started >= self._supply or self.queue[0] >= self.stations[0]["buffer"]):
            return False
        if self.ops:
            if not self.ops.reserve(0):
                return False
            self.ops.dispatch(self.links[0])
        self.started += 1
        self.links[0].direction = 1
        if self.started == 1:
            self._log("첫 자재 투입")
        elif self.started > self.target:
            self._log(f"불량 보충 생산 · {self.started - self.target}번째 추가 투입")

        return True

    def _reject(self):
        # One seeded quality decision per piece, independent of timing.
        self.inspected += 1
        if self.seeded.random() * 100 >= self.config["defect_pct"]:
            return False
        self.rejected += 1
        self._log(f"검사 #{self.inspected} · 불량 분리", "critical")
        return True

    def _dispatch(self, i, delivered):
        """Reserve one outbound trip for a completed piece, from any lane."""
        outgoing = self.links[i + 1]
        if outgoing.direction:
            return False
        if i + 1 < len(self.stations):
            if self.queue[i + 1] >= self.stations[i + 1]["buffer"]:
                return False
        elif self.ops and self.ops.full(self, int(delivered)):
            return False
        if self.ops:
            if not self.ops.reserve(i + 1):
                return False
            self.ops.dispatch(outgoing)
        outgoing.direction = 1
        return True

    def step(self):
        """Advance exactly one simulated second, with no wall-clock dependencies."""
        self.advance(1)

    def _advance_fifo(self, end):
        """Schedule independent shuttles in piece order, relative to the current tick.

        A later kit can never pass an earlier one. For each stage retain only
        the machine release time, shuttle return time and the release times
        of its input slots. This avoids scanning the whole line per event.
        """
        n, gate = len(self.work), self.gate
        ops = self.ops
        banks = [None] * n
        for i, cell in self.cells.items():
            banks[i] = _FifoCell(cell)
        travel = [link.duration for link in self.links]
        returns = [2 * link.duration - link.position if link.direction == 1 else link.position
                   for link in self.links]
        elapsed = returns.copy()
        free = [0] * n
        cycles = [s["cycle"] for s in self.stations]
        slots = [deque([0] * s["buffer"], maxlen=s["buffer"]) for s in self.stations]

        # Drain downstream first. A negative start records work already done.
        pending = deque()
        for i in range(n, -1, -1):
            if i < n:
                if banks[i]:
                    pending.extend((i, 0) for _ in banks[i].running)
                elif self.work[i] is not None:
                    pending.append((i, -self.work[i]))
                if self.queue[i]:
                    pending.extend([(i, 0)] * self.queue[i])
                self.work[i], self.queue[i] = None, 0
            if self.links[i].direction == 1:
                pending.append((i, travel[i] - self.links[i].position))

        # Preserve log order on ties: reject, receive finished goods, feed.
        defects, feeds = deque(maxlen=self.events.maxlen), deque(maxlen=self.events.maxlen)
        first_good = []
        rejects = deque()
        last = 0
        draw, threshold = self.seeded.random, self.config["defect_pct"]
        trips = 0
        while True:
            if pending:
                i, at = pending.popleft()
            else:
                if self.started >= self._supply or self.started >= self.target + self.rejected:
                    break
                at = returns[0]
                if slots[0][0] > at:
                    at = slots[0][0]
                # A replacement can only be launched after its own rejection.
                while rejects and rejects[0] <= at:
                    rejects.popleft()
                if self.started >= self.target + self.rejected - len(rejects):
                    at = rejects.popleft()
                if at >= end:  # raw feed occurs before the next tick
                    break
                self.started += 1
                trips += 1
                if self.started == 1:
                    feeds.append((at, 2, 0))
                elif self.started > self.target:
                    feeds.append((at, 2, self.started - self.target))
                i = 0
                at += travel[0]
                returns[0] = at + travel[0]
                elapsed[0] += 2 * travel[0]

            while i < n and at <= end:
                bank = banks[i]
                cycle = cycles[i]
                if bank:
                    finish = bank.process(self, at, slots[i], cycle, end)
                    if finish is None:
                        break
                else:
                    start = at
                    if at >= 0:
                        if free[i] > start:
                            start = free[i]
                        slots[i].append(start)
                    if start > end:
                        self.queue[i] += 1
                        break
                    finish = start + cycle
                    if finish > end:
                        self.busy[i] += end - max(0, start)
                        self.work[i] = end - start
                        free[i] = end + 1
                        break
                    if finish:
                        self.busy[i] += cycle if start >= 0 else finish
                        self.cycles[i] += 1
                if i == gate and finish:
                    self.inspected += 1
                    if draw() * 100 < threshold:
                        self.rejected += 1
                        rejects.append(finish)
                        if ops:
                            ops.failed += 1
                            ops._scrapped.append(self.inspected)
                        defects.append((finish, 0, self.inspected))
                        if bank:
                            bank.release(finish, end)
                        free[i] = finish
                        last = max(last, finish)
                        break
                    if self.cells:
                        ops.accept(self.inspected)
                    if bank:
                        bank.lane.approved = True
                dest = i + 1
                depart = returns[dest] if returns[dest] > finish else finish
                if dest < n and slots[dest][0] > depart:
                    depart = slots[dest][0]
                free[i] = depart
                if bank:
                    bank.release(depart, end)
                if depart > end:
                    self.work[i] = cycles[i]
                    break
                i = dest
                trips += 1
                at = depart + travel[i]
                returns[i] = at + travel[i]
                elapsed[i] += 2 * travel[i]
            else:
                if i == n and at <= end:
                    self.good += 1
                    last = max(last, at)
                    if self.good == 1:
                        first_good.append((at, 1, 0))

        if self.started == self.good + self.rejected and (
                self.good == self.target or self.started == self._supply):
            end = last  # shipments and stockouts stop the clock immediately
        for i, link in enumerate(self.links):
            remaining = max(0, returns[i] - end)
            link.elapsed += elapsed[i] - remaining
            if remaining > travel[i]:
                link.direction, link.position = 1, 2 * travel[i] - remaining
            else:
                link.direction, link.position = (-1 if remaining else 0), remaining
        if ops:
            ops.trips += trips
            ops.on_time += end
            ops.paid_time += end
            for i, cell in self.cells.items():
                self.work[i] = cell.order[0].value if cell.order else None
        origin = self.tick
        # Format only entries that survive the fixed-size event history.
        logs = sorted([*defects, *first_good, *feeds])
        for at, kind, number in logs[-self.events.maxlen:]:
            self.tick = origin + at
            if kind == 0:
                message = f"#{number} 폐기 · 대체 생산" if ops else f"검사 #{number} · 불량 분리"
                self._log(message, "critical")
            elif kind == 1:
                self._log("첫 완제품 입고", "normal")
            else:
                self._log(f"불량 보충 생산 · {number}번째 추가 투입" if number else "첫 자재 투입")
        self.tick = origin + end
        if self.good == self.target:
            self.ship()
        else:
            self._stock_status()

    def advance(self, seconds):
        """Run until the time budget, stockout, or shipment.

        On an uninterrupted FIFO line, calculate the timeline once per kit.
        Otherwise advance all active counters to the next relevant event.
        """
        if type(seconds) is not int or seconds < 0:
            raise ValueError("진행 시간은 0 이상인 정수여야 합니다.")
        ops = self.ops
        if (seconds >= 64 and self.status == "running" and
                (not ops or ops.uninterrupted())):
            self._advance_fifo(seconds)
            return
        cells = self.cells
        work, queue, links, stations = self.work, self.queue, self.links, self.stations
        count = len(work)
        downstream_first = range(count - 1, -1, -1)
        dt = 1
        while seconds and self.status == "running":
            if ops:
                if self.starved():
                    seconds -= ops.wait(self, seconds)
                    dt = 1
                    continue
                limit = ops.limit(self.tick, seconds, self.good > self.shipped)
                if ops.off(self.tick):
                    if seconds >= 64 and ops.stalled(self):
                        seconds -= ops.wait(self, seconds, False)
                        dt = 1
                        continue
                    # Calendar time and staff time continue separately. No
                    # machine or shuttle moves while the shift is closed.
                    ops.account(self, limit, False)
                    self.tick += limit
                    seconds -= limit
                    ops.boundary(self)
                    ops.pickup(self)
                    dt = 1
                    continue
                dt = min(dt, limit)
            # A newly dispatched raw kit may arrive before the next known event.
            if self._feed():
                dt = min(dt, links[0].duration - links[0].position)
            if ops:
                ops.account(self, dt, False)
            self.tick += dt
            seconds -= dt
            next_dt = seconds
            delivered = False
            for dest, link in enumerate(links):
                if not link.direction:
                    continue
                link.elapsed += max(0, dt + link.position) if link.position < 0 else dt
                link.position += link.direction * dt
                if link.position == link.duration:
                    if ops:
                        ops.arrive(link)
                    else:
                        link.direction = -1
                    if dest < count:
                        queue[dest] += 1
                    else:
                        delivered = True
                    if not link.direction:
                        continue
                elif not link.position and link.direction < 0:
                    link.direction = 0
                    continue
                eta = link.duration - link.position if link.direction > 0 else link.position
                if eta < next_dt:
                    next_dt = eta

            # Downstream machines free buffer slots before upstream dispatch.
            # New work starts at zero so it cannot finish in this same tick.
            for i in downstream_first:
                if cells and i in cells:
                    next_dt = cells[i].advance(self, dt, next_dt, delivered)
                    continue
                if ops and i in ops.blocked:
                    continue
                cycle = stations[i]["cycle"]
                value = work[i]
                if value is not None and value < cycle:
                    self.busy[i] += dt
                    value += dt
                    if value == cycle:
                        if not (ops and i == self.gate and ops.reworking):
                            self.cycles[i] += 1
                            if ops:
                                ops.cycle_end(self, i)
                        if i == self.gate:
                            if ops:
                                decision = ops.inspect(self)
                                if decision == "scrap":
                                    value = None
                                elif decision == "rework":
                                    value = -ops.cfg["rework_time"]
                            elif self._reject():
                                value = None
                if ops and (i in ops.blocked or (i == self.gate and ops.hold)):
                    work[i] = value
                    continue
                if value == cycle and self._dispatch(i, delivered):
                    outgoing = links[i + 1]
                    value = None
                    if outgoing.duration - outgoing.position < next_dt:
                        next_dt = outgoing.duration - outgoing.position
                if value is None and queue[i]:
                    queue[i] -= 1
                    value = 0
                if value is not None and 0 < cycle - value < next_dt:
                    next_dt = cycle - value
                work[i] = value

            # Keep simultaneous event logs in their original order.
            if ops:
                ops.boundary(self)
                if dt == limit and seconds:
                    next_dt = 1
            if delivered:
                self.good += 1
                if self.good == 1:
                    self._log("첫 완제품 입고", "normal")
                if self.good == self.target and not (ops and ops.cfg["pickup"]):
                    self.ship()
                    return
            if ops:
                ops.pickup(self)
                if self.status == "completed":
                    return
                if delivered and ops.cfg["pickup"]:
                    next_dt = 1
            self._stock_status()
            dt = next_dt

    def _economics(self):
        cfg = self.config
        # Recognise material costs on issue, revenue on shipment. No charge
        # for unconsumed stock. Power is the active machine load only.
        material = self.started * sum(m["cost"] * m["per_unit"] for m in self.materials)
        kwh = sum(t * s["kw"] for s, t in zip(self.stations, self.busy)) / 3600
        energy = math.floor(kwh * cfg["power_per_kwh"] + 0.5)
        paid = self.ops.paid_time if self.ops else self.tick
        labor = (paid * cfg["labor_per_hour"] + 1800) // 3600
        scrap = self.rejected * cfg["scrap_cost"]
        if self.ops:
            scrap += len(self.ops._reworked) * self.ops.cfg["rework_cost"]
        total = material + energy + labor + scrap
        sales = self.shipped * cfg["price"]
        profit = sales - total
        return dict(material=material, energy=energy, labor=labor, scrap=scrap, total=total,
                    sales=sales, profit=profit, kwh=round(kwh, 6),
                    unit_cost=(total + self.good // 2) // self.good if self.good else 0,
                    margin_pct=round(100 * profit / sales, 2) if sales else 0)

    def _station(self, i, spec, compact=False):
        if i in self.cells:
            return self.cells[i].snapshot(self, spec, compact)
        work = self.work[i]
        progress = (work or 0) / spec["cycle"]
        if self.ops and i == self.gate and self.ops.reworking:
            extra = self.ops.cfg["rework_time"]
            progress = (work + extra) / (spec["cycle"] + extra)
        if self.status == "completed":
            state = "done"
        elif self.ops and i == self.gate and self.ops.hold:
            state = "hold"
        elif self.ops and self.ops.off(self.tick):
            state = "off"
        elif self.ops and i in self.ops.blocked:
            state = "down"
        elif self.ops and i == self.gate and self.ops.reworking:
            state = "rework"
        elif work is not None:
            state = "blocked" if work == spec["cycle"] else "busy"
        elif self.started - self.rejected == self.target and self.cycles[i] == (
                self.started if i <= self.gate else self.target):
            state = "idle"
        else:
            state = "starved"
        return dict(spec, state=state, progress=progress,
                    queue=self.queue[i], cycles=self.cycles[i],
                    utilization=round(self.busy[i] * 100 / self.tick, 1) if self.tick else 0)

    def _transfers(self):
        if self.ops:
            return self.ops.transfers(self)
        trips = [link.snapshot(len(self.stations) - 1) for link in self.links
                 if self.status == "running" and link.direction]
        return trips, sum(link.elapsed * link.length / link.duration for link in self.links)

    def snapshot(self):
        # "needed" is a lower bound. Later rejects may require further receipts.
        stock = self.stock
        unstarted = self.target + self.rejected - self.started
        materials = [
            dict(m, stock=stock[i], received=self.received[i], used=self.started * m["per_unit"],
                 needed=max(0, unstarted * m["per_unit"] - stock[i]))
            for i, m in enumerate(self.materials)
        ]
        stations = [self._station(i, s) for i, s in enumerate(self.stations)]
        transfers, distance = self._transfers()
        result = dict(tick=self.tick, status=self.status, target=self.target, started=self.started,
                    inspected=self.inspected, good=self.good, rejected=self.rejected,
                    finished=self.good - self.shipped, shipped=self.shipped,
                    wip=self.started - self.good - self.rejected, extra=max(0, self.started - self.target),
                    remaining=self.target - self.good, materials=materials, stations=stations,
                    route_length=round(sum(link.length for link in self.links), 2),
                    distance=round(distance, 2), transfers=transfers,
                    events=[event.copy() for event in self.events], economics=self._economics())
        if self.ops:
            result["ops"] = self.ops.snapshot(self)
        return result
