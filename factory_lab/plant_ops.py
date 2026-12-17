"""Optional deterministic shop-floor rules for the single-product line.

The plant owns the clock and its normal event loop. Operations adds only
calendar boundaries, maintenance, inspection decisions and transport locks.
"""

import math
import random
from array import array
from bisect import bisect_left, bisect_right
from collections import deque


def integer(n, low, high, label):
    if type(n) is not int or not low <= n <= high:
        raise ValueError(f"{label} 값은 {low:,}~{high:,} 사이의 정수여야 합니다.")
    return n


def configure(options, stations, materials):
    if not isinstance(options, dict):
        raise ValueError("운영 설정을 확인하세요.")

    def number(key, default, low, high, label):
        return integer(options.get(key, default), low, high, label)

    def choice(key, allowed):
        value = options.get(key, allowed[0])
        if value not in allowed:
            raise ValueError("운영 방식 선택을 확인하세요.")
        return value

    def rows(key):
        values = options.get(key, [])
        if (
            not isinstance(values, list)
            or len(values) > 32
            or not all(isinstance(v, dict) for v in values)
        ):
            raise ValueError("예약은 종류별로 최대 32건까지 등록할 수 있습니다.")
        return values

    paid = options.get("paid", True)
    camera = options.get("camera", False)
    if type(camera) is not bool:
        raise ValueError("카메라 사용 여부를 확인하세요.")
    if type(paid) is not bool:
        raise ValueError("입고 대기 급여 설정을 확인하세요.")
    capacity = number("warehouse", 0, 0, 10000, "완제품 창고 용량")
    pickup = number("pickup", 0, 0, 86400, "출하 주기")
    if capacity and not pickup:
        raise ValueError("창고 용량이 유한하면 출하 주기를 1초 이상으로 설정하세요.")
    sizes = options.get("parallel", {})
    if not isinstance(sizes, dict) or set(sizes) - {s["id"] for s in stations}:
        raise ValueError("병렬로 가동할 공정을 다시 선택하세요.")
    parallel = {sid: count for sid, count in sizes.items()
                if integer(count, 1, 4, "공정별 설비 수") > 1}
    receipts, stops = [], []
    stocks = [m["stock"] for m in materials]
    for item in rows("receipts"):
        idx = integer(item.get("index"), 0, len(materials) - 1, "입고 자재")
        qty = integer(item.get("qty"), 1, 100_000_000, "예약 입고량")
        stocks[idx] += qty
        integer(stocks[idx], 0, 100_000_000, "입고 예정 재고")
        receipts.append(dict(at=integer(item.get("at"), 1, 31_536_000, "입고 시각"), index=idx, qty=qty))
    for item in rows("stops"):
        if not any(s["id"] == item.get("id") for s in stations):
            raise ValueError("예약 정지할 설비를 다시 선택하세요.")
        lane = integer(item.get("lane", 1), 1, parallel.get(item["id"], 1), "정지할 설비 번호")
        stops.append(
            dict(
                at=integer(item.get("at"), 0, 31_536_000, "정지 시각"),
                id=item["id"],
                duration=integer(item.get("duration"), 1, 86_400, "수리 시간"),
                **({"lane": lane} if lane > 1 else {}),
            )
        )
    return dict(
        shift=number("shift", 28800, 1, 86400, "근무 시간"),
        rest=number("rest", 0, 0, 604800, "휴무 시간"),
        paid=paid,
        camera=camera,
        warehouse=capacity,
        pickup=pickup,
        quality=choice("quality", ("scrap", "rework", "hold")),
        rework_time=number("rework_time", 20, 1, 3600, "재작업 시간"),
        rework_cost=number("rework_cost", 0, 0, 10_000_000, "재작업 비용"),
        success_pct=number("success_pct", 80, 0, 100, "재검사 통과율"),
        transport=choice("transport", ("dedicated", "crossing", "shared")),
        pm_every=number("pm_every", 0, 0, 10000, "예방정비 주기"),
        pm_time=number("pm_time", 30, 1, 86400, "예방정비 시간"),
        receipts=sorted(receipts, key=lambda r: r["at"]),
        stops=sorted(stops, key=lambda r: r["at"]),
        **({"parallel": parallel} if parallel else {}),
    )


def conflicts(left, right):
    """Straight segments reserve interior crossings and shared stretches.

    Adjacent segments touching only at their common dock have separate berths.
    """
    a, b = left.start, left.end
    c, d = right.start, right.end

    def cross(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    x, y = cross(a, b, c), cross(a, b, d)
    if x == y == 0:
        axis = 0 if a[0] != b[0] else 1
        own, other = sorted((a[axis], b[axis])), sorted((c[axis], d[axis]))
        return min(own[1], other[1]) > max(own[0], other[0])
    return not ({a, b} & {c, d}) and x * y <= 0 and cross(c, d, a) * cross(c, d, b) <= 0


class _Movements:
    """Compact FIFO material receipts or finished-goods shipments.

    Calendar time can exceed a 32-bit tick after a long break. Store times
    separately from the smaller quantities and emit pairs lazily.
    """

    __slots__ = ("quantities", "ticks")

    def __init__(self, pairs):
        quantities, ticks = zip(*pairs)
        self.quantities = array("I", quantities)
        self.ticks = array("Q", ticks)

    @staticmethod
    def record(rows, qty, tick):
        # Most materials have just one receipt. Allocate typed buffers only
        # for longer histories and keep the same iteration order in both.
        if isinstance(rows, list):
            if len(rows) < 16:
                rows.append((qty, tick))
                return rows
            rows = _Movements(rows)
        rows.quantities.append(qty)
        rows.ticks.append(tick)
        return rows

    def __len__(self):
        return len(self.quantities)

    def __iter__(self):
        return zip(self.quantities, self.ticks)


def reinspection_rng(seed):
    """Keep planning and per-piece reinspection on the same independent stream."""
    return random.Random(seed ^ 0xD1B54A32)


class Operations:
    def __init__(self, plant):
        self.cfg = cfg = plant.config["ops"]
        self.on_time = self.off_time = self.stock_wait = self.paid_time = 0
        self.full_time = 0
        self.camera = None
        self.queue = deque()
        self.stops = deque(cfg["stops"])
        self.receipts = deque(cfg["receipts"])
        # Reserve the first N maintenance slots for the original machines.
        # Additional machines share a stage, but never share repair state.
        self.sizes = [cfg.get("parallel", {}).get(s["id"], 1) for s in plant.stations]
        # Only a camera or downstream parallel cell looks up passing serials
        # by position. Other routes can recover them from the sorted rejects.
        lookup = cfg["camera"] or (cfg.get("parallel") and max(self.sizes[plant.gate + 1:], default=1) > 1)
        self._accepted = array("I") if lookup else None
        self._last_pass = 0
        self.machine = [(i, 1) for i in range(len(self.sizes))]
        self.machine.extend((i, lane) for i, n in enumerate(self.sizes) for lane in range(2, n + 1))
        self.slots = {machine: slot for slot, machine in enumerate(self.machine)}
        if cfg["camera"]:
            if __package__:
                from .camera import Camera
            else:
                from camera import Camera
            # Each physical machine needs an independent load and sensor history.
            stations = list(plant.stations)
            for i, lane in self.machine[len(plant.stations):]:
                spec = plant.stations[i]
                stations.append(dict(spec, id=f"{spec['id']}/{lane}"))
            self.camera = Camera(plant.config["seed"], stations, plant.gate)
        self.down = [0] * len(self.machine)
        self.queued = [0] * len(self.machine)
        self.technician = self.preventive = self.failures = 0
        self.shift, self.rest = cfg["shift"], cfg["rest"]
        self.period = self.shift + self.rest
        self.capacity, self.interval = cfg["warehouse"], cfg["pickup"]
        self.blocked = set()
        self.hold = self.reworking = None
        self.failed = self.rechecks = self.saved = 0
        self.reinspect_rng = reinspection_rng(plant.config["seed"])
        self._reworked = array("I")
        self._scrapped = array("I")
        self._lots = [[] for _ in plant.materials]
        self._shipments = []
        for i, m in enumerate(plant.materials):
            self.record_lot(i, m["stock"], 0)
        self.shared = cfg["transport"] == "shared"
        self.vehicle = None
        self.park = plant.links[0].start
        self.empty = self.deadhead = self.trips = 0
        self.locks = [()] * len(plant.links)
        if cfg["transport"] == "crossing":
            self.locks = [tuple(other for other in plant.links
                                if own is not other and conflicts(own, other))
                          for own in plant.links]

    # Preserve the list-shaped history accessors without retaining an int
    # object per event or materializing history on each snapshot.
    @property
    def accepted(self):
        if self._accepted is not None:
            return self._accepted.tolist()
        result, start = [], 1
        for serial in self._scrapped:
            if serial > self._last_pass:
                break
            result.extend(range(start, serial))
            start = serial + 1
        result.extend(range(start, self._last_pass + 1))
        return result

    def accept(self, serial):
        if self._accepted is None:
            self._last_pass = serial
        else:
            self._accepted.append(serial)

    @property
    def scrapped(self):
        return self._scrapped.tolist()

    @property
    def reworked(self):
        return self._reworked.tolist()

    @property
    def lots(self):
        return [list(entries) for entries in self._lots]

    @property
    def shipments(self):
        return list(self._shipments)

    @property
    def shipment_count(self):
        return len(self._shipments)

    @property
    def lot_count(self):
        return sum(map(len, self._lots))

    def uninterrupted(self):
        """Only plain FIFO work may bypass the shared event calendar.

        Even a past repair can change the lane rotation of work in flight.
        """
        return (self.cfg["transport"] == "dedicated" and self.cfg["quality"] == "scrap"
                and not (self.rest or self.capacity or self.interval or self.camera
                         or self.cfg["pm_every"] or self.failures or self.queue
                         or self.stops or self.receipts))

    def reserve(self, i):
        if self.shared:
            return self.vehicle is None or self.vehicle == i
        for link in self.locks[i]:
            if link.direction:
                return False
        return True

    def dispatch(self, link):
        self.trips += 1
        if self.shared:
            # A negative position represents an empty move to the pickup point.
            self.vehicle = link.source + 1
            self.empty = math.dist(self.park, link.start)
            link.position = -math.ceil(self.empty)

    def arrive(self, link):
        if self.shared:
            self.vehicle = None
            self.deadhead += self.empty
            self.park = link.end
            self.empty = 0
            link.position = link.direction = 0
        else:
            link.direction = -1

    def transfers(self, plant):
        data = []
        distance = self.deadhead
        for link in plant.links:
            distance += link.elapsed * link.length / link.duration
            if not link.direction or plant.status == "completed":
                continue
            item = link.snapshot(len(plant.stations) - 1)
            if link.position < 0:
                fraction = 1 + link.position / math.ceil(self.empty)
                x, y = (a + (b - a) * fraction for a, b in zip(self.park, link.start))
                item.update(x=x, y=y, progress=fraction, qty=0, reserved=1)
                distance += fraction * self.empty
            data.append(item)
        if self.empty and all(link.position >= 0 for link in plant.links):
            distance += self.empty
        return data, distance

    def off(self, tick):
        return bool(self.rest and tick % self.period >= self.shift)

    def machine_name(self, plant, slot):
        i, lane = self.machine[slot]
        name = plant.stations[i]["name"]
        return f"{name} {lane}호기" if self.sizes[i] > 1 else name

    def service(self, plant, index, duration, preventive=False):
        self.queue.append([index, duration, preventive])
        self.blocked.add(index)
        self.failures += int(not preventive)
        self.preventive += int(preventive)
        reason = "예방정비" if preventive else "고장 수리"
        phase = "시작" if len(self.queue) == 1 and not self.off(plant.tick) else "대기"
        plant._log(f"{self.machine_name(plant, index)} · {reason} {phase} {duration}초", "warning")

    def cycle_end(self, plant, i, lane=None):
        if self.camera and i != plant.gate:
            # Parallel completions can be out of order even though the exit is FIFO.
            serial = lane.serial if lane else plant.cycles[i]
            if not lane and i > plant.gate:
                serial = self._accepted[serial - 1]
            before = len(self.camera.samples)
            self.camera.sample(lane.slot if lane else i, serial, plant.tick)
            if lane and len(self.camera.samples) > before:
                self.camera.samples[-1].update(station=plant.stations[i]["id"], lane=lane.number)
        every = self.cfg["pm_every"]
        if every and (lane.cycles if lane else plant.cycles[i]) % every == 0:
            self.service(plant, lane.slot if lane else i, self.cfg["pm_time"], True)

    def due(self, plant):
        while self.stops and self.stops[0]["at"] <= plant.tick:
            stop = self.stops.popleft()
            i = next(i for i, s in enumerate(plant.stations) if s["id"] == stop["id"])
            self.service(plant, self.slots[i, stop.get("lane", 1)], stop["duration"])
        while self.receipts and self.receipts[0]["at"] <= plant.tick:
            item = self.receipts.popleft()
            plant.receive(item["index"], item["qty"])

    def full(self, plant, inbound=0):
        return self.capacity > 0 and plant.good - plant.shipped + inbound >= self.capacity

    def pickup(self, plant):
        # A separate outbound crew collects available goods even during plant breaks.
        every = self.interval
        if every and plant.good > plant.shipped and plant.tick % every == 0:
            plant.ship()

    def limit(self, tick, seconds, available=True):
        """Bound a jump by all events that change staff or material availability."""
        every = self.interval
        if every and available:
            until = every - tick % every
            if until < seconds:
                seconds = until
        if self.rest:
            pos = tick % self.period
            until = (self.period if pos >= self.shift else self.shift) - pos
            if until < seconds:
                seconds = until
        if self.receipts:
            seconds = min(seconds, self.receipts[0]["at"] - tick)
        if self.stops:
            seconds = min(seconds, self.stops[0]["at"] - tick)
        if self.queue and (not self.rest or pos < self.shift):
            remaining = self.queue[0][1]
            if remaining < seconds:
                seconds = remaining
        return seconds

    def stalled(self, plant):
        """Check whether a return to work could move even a single piece.

        Called only on long breaks with no stockout. Any remaining transport,
        including an empty return trip, must first run on the ordinary clock.
        """
        full = self.full(plant)
        if not (self.queue or full or plant.good == plant.target):
            return False
        for link in plant.links:
            if link.direction:
                return False
        stations, queue = plant.stations, plant.queue
        if (plant.started - plant.rejected < plant.target and plant.started < plant._supply
                and queue[0] < stations[0]["buffer"]):
            return False
        for i, spec in enumerate(stations):
            if i in plant.cells:
                cell = plant.cells[i]
                for lane in cell.lanes:
                    if lane.slot in self.blocked:
                        continue
                    if lane.serial is None:
                        if queue[i]:
                            return False
                    elif lane.value < spec["cycle"]:
                        return False
                if not cell.order or cell.order[0].slot in self.blocked:
                    continue
                if i == plant.gate and not cell.order[0].approved:
                    return False
            else:
                if i in self.blocked:
                    continue
                if plant.work[i] is None:
                    if queue[i]:
                        return False
                    continue
                if plant.work[i] < spec["cycle"]:
                    return False
            # A finished piece can still leave if the next buffer has room.
            if i + 1 == len(stations):
                if not full:
                    return False
            elif queue[i + 1] < stations[i + 1]["buffer"]:
                return False
        return True

    def wait(self, plant, seconds, idle=True):
        """Skip calendar shifts on a stationary line, up to the next event.

        No equipment or transport moves in this state. A repair uses working
        time even during unpaid stockouts. A pickup may occur on a break.
        """
        tick = plant.tick
        if self.receipts:
            seconds = min(seconds, self.receipts[0]["at"] - tick)
        if self.stops:
            seconds = min(seconds, self.stops[0]["at"] - tick)
        if self.interval and plant.good > plant.shipped:
            seconds = min(seconds, self.interval - tick % self.interval)
        if self.rest:
            day, offset = divmod(tick, self.period)
            before = day * self.shift + min(offset, self.shift)
            if self.queue:
                # The last second of a shift completes work *before* the
                # break. Convert that second back from working to wall time.
                day, offset = divmod(before + self.queue[0][1] - 1, self.shift)
                seconds = min(seconds, day * self.period + offset + 1 - tick)
            day, offset = divmod(tick + seconds, self.period)
            worked = day * self.shift + min(offset, self.shift) - before
        else:
            if self.queue:
                seconds = min(seconds, self.queue[0][1])
            worked = seconds
        if self.full(plant):
            self.full_time += seconds
        self.off_time += seconds - worked
        self.on_time += worked
        if idle:
            self.stock_wait += worked
        if not idle or self.cfg["paid"]:
            self.paid_time += worked
        if self.queue:
            self._repair_time(worked)
        plant.tick += seconds
        self.boundary(plant)
        self.pickup(plant)
        return seconds

    def _repair_time(self, dt):
        self.technician += dt
        current = self.queue[0]
        current[1] -= dt
        for i in self.blocked:
            self.down[i] += dt
            if i != current[0]:
                self.queued[i] += dt

    def account(self, plant, dt, idle):
        if self.capacity and plant.good - plant.shipped >= self.capacity:
            self.full_time += dt
        if self.rest and plant.tick % self.period >= self.shift:
            self.off_time += dt
            return
        self.on_time += dt
        if idle:
            self.stock_wait += dt
        if not idle or self.cfg["paid"]:
            self.paid_time += dt
        if self.queue:
            self._repair_time(dt)

    def boundary(self, plant):
        """Finish work after production, before the next clock interval."""
        if self.queue and not self.queue[0][1]:
            i, _, _ = self.queue.popleft()
            self.blocked = {job[0] for job in self.queue}
            plant._log(f"{self.machine_name(plant, i)} · 정비 완료", "normal")
            if self.queue:
                plant._log(f"{self.machine_name(plant, self.queue[0][0])} · 다음 정비 배정")
        if self.receipts or self.stops:
            self.due(plant)

    def inspect(self, plant, lane=None):
        if self.reworking:
            serial = self.reworking
            self.reworking = None
            self.rechecks += 1
            rejected = self.reinspect_rng.random() * 100 >= self.cfg["success_pct"]
            if self.camera:
                rejected = self.camera.inspect(serial, plant.tick, rejected, recheck=True)
                if lane:
                    self.camera.entries[-1]["lane"] = lane.number
            if not rejected:
                if self.camera or plant.cells:
                    self.accept(serial)
                self.saved += 1
                plant._log(f"#{serial} 재검사 통과", "normal")
                return "pass"
            self.scrap(plant, serial)
            return "scrap"

        plant.inspected += 1
        rejected = plant.seeded.random() * 100 < plant.config["defect_pct"]
        if self.camera:
            rejected = self.camera.inspect(plant.inspected, plant.tick, rejected)
            if lane:
                self.camera.entries[-1]["lane"] = lane.number
        if not rejected:
            if self.camera or plant.cells:
                self.accept(plant.inspected)
            return "pass"
        self.failed += 1
        serial = plant.inspected
        decision = self.cfg["quality"]
        if decision == "hold":
            self.hold = serial
            plant._log(f"#{serial} 검사 보류 · 처리 선택 필요", "warning")
        elif decision == "rework":
            self.rework(plant, serial)
        else:
            self.scrap(plant, serial)
        return decision

    def rework(self, plant, serial):
        self.reworking = serial
        self._reworked.append(serial)
        plant._log(f"#{serial} 재작업 시작 · 동일 부품 재검사")

    def scrap(self, plant, serial):
        self._scrapped.append(serial)
        plant.rejected += 1
        plant._log(f"#{serial} 폐기 · 대체 생산", "critical")

    def command(self, plant, command):
        kind = command.get("kind")
        if kind in ("repair", "inspection"):
            i = integer(command.get("index"), 0, len(plant.stations) - 1, "설비 번호")
            lane = integer(command.get("lane", 1), 1, self.sizes[i], "정지할 설비 번호")
            i = self.slots[i, lane]
            if i in self.blocked:
                raise ValueError("이미 정비 중입니다.")
            self.service(plant, i, integer(command.get("duration"), 1, 86400, "수리 시간"),
                         preventive=kind == "inspection")
        elif kind == "resolve":
            choice = command.get("decision")
            if not self.hold or choice not in ("scrap", "rework"):
                raise ValueError("보류된 부품과 처리 방법을 확인하세요.")
            if choice == "scrap":
                self.scrap(plant, self.hold)
                plant.work[plant.gate] = None
            else:
                self.rework(plant, self.hold)
                plant.work[plant.gate] = -self.cfg["rework_time"]
            if plant.gate in plant.cells:
                plant.cells[plant.gate].resolve(plant, choice)
            self.hold = None
        elif kind == "wait":
            if self.hold or plant.status != "waiting":
                raise ValueError("자재 입고 대기 중에만 대기 시간을 추가할 수 있습니다.")
            # Waiting for an unscheduled delivery is an explicit action, so
            # merging consecutive advance commands is always replay-safe.
            seconds = integer(command.get("seconds"), 1, 86400, "대기 시간")
            while seconds:
                seconds -= self.wait(plant, seconds)
        elif kind == "plan":
            i = integer(command.get("index"), 0, len(plant.materials) - 1, "입고 자재")
            qty = integer(command.get("qty"), 1, 100_000_000, "입고 수량")
            delay = integer(command.get("delay"), 1, 31_536_000, "입고 대기 시간")
            self.check_stock(plant, i, qty)
            if len(self.receipts) >= 32:
                raise ValueError("입고 예약은 최대 32건입니다.")
            self.receipts.append(dict(at=plant.tick + delay, index=i, qty=qty))
            self.receipts = deque(sorted(self.receipts, key=lambda r: r["at"]))
            plant._log(f"{plant.materials[i]['name']} {qty}개 · {delay}초 뒤 입고 예약")
        else:
            raise ValueError("지원하지 않는 운영 요청입니다.")
        plant._stock_status()

    def _station_time(self, values):
        if len(values) == len(self.sizes):
            return values.copy()
        totals = [0] * len(self.sizes)
        for (i, _), seconds in zip(self.machine, values):
            totals[i] += seconds
        return totals

    def snapshot(self, plant):
        return dict(
            hold=self.hold,
            reworking=self.reworking,
            failed=self.failed,
            reworked=len(self._reworked),
            rechecks=self.rechecks,
            saved=self.saved,
            on_time=self.on_time,
            off_time=self.off_time,
            stock_wait=self.stock_wait,
            paid_time=self.paid_time,
            warehouse_full=self.full(plant),
            full_time=self.full_time,
            first_yield=round(100 * (plant.inspected - self.failed) / plant.inspected, 2)
            if plant.inspected else None,
            final_yield=round(100 * plant.good / (plant.good + plant.rejected), 2)
            if plant.good + plant.rejected else None,
            off=self.off(plant.tick),
            starved=plant.starved(),
            technician=self.technician,
            preventive=self.preventive,
            failures=self.failures,
            down=self._station_time(self.down),
            queued=self._station_time(self.queued),
            trips=self.trips,
            repairs=[dict(index=self.machine[i][0], seconds=s, preventive=p,
                          **({"lane": self.machine[i][1]} if self.sizes[self.machine[i][0]] > 1 else {}))
                     for i, s, p in self.queue],
            receipts=[r.copy() for r in self.receipts],
            lot_count=self.lot_count,
            shipment_count=self.shipment_count,
            camera_count=len(self.camera.entries) if self.camera else 0,
            rework_cost=self.cfg["rework_cost"] * len(self._reworked),
        )

    def check_stock(self, plant, index, qty):
        on_order = sum(r["qty"] for r in self.receipts if r["index"] == index)
        integer(plant.stock[index] + qty + on_order, 0, 100_000_000, "입고 예정 재고")

    def record_lot(self, index, qty, tick):
        if qty:
            self._lots[index] = _Movements.record(self._lots[index], qty, tick)

    def record_shipment(self, plant, qty):
        # The serial line and in-place rework preserve release order.
        self._shipments = _Movements.record(self._shipments, qty, plant.tick)

    def _lot_rows(self, plant, index):
        spec = plant.materials[index]
        offset, unit = 0, spec["per_unit"]
        for n, (qty, tick) in enumerate(self._lots[index], 1):
            used = min(qty, max(0, plant.started * unit - offset))
            yield dict(
                id=f"M{index + 1}-{n}", index=index, name=spec["name"],
                qty=qty, used=used, remaining=qty - used, received_at=tick, per_unit=unit,
                first=offset // unit + 1 if used else None,
                last=(offset + used - 1) // unit + 1 if used else None,
            )
            offset += qty

    def trace(self, plant, *, stream=False):
        """Derive exact FIFO allocations from cumulative component positions.

        Lot and shipment spans avoid keeping a Python object per piece per
        machine. A kit may use parts from more than one receipt of a material.
        """
        lots = (row for i in range(len(plant.materials)) for row in self._lot_rows(plant, i))
        if not stream or self.lot_count < 256:
            lots = list(lots)
        bad = self.scrapped
        final = plant.started if plant.status == "completed" else None
        shipments = self._shipment_rows(plant.materials, bad, final)
        stations = []
        for i, spec in enumerate(plant.stations):
            processed = plant.cycles[i]
            scrap = plant.rejected if i == plant.gate else 0
            rework = len(self._reworked) if i == plant.gate else 0
            pending = int(bool(self.hold or self.reworking) and i == plant.gate)
            stations.append(
                dict(
                    id=spec["id"],
                    name=spec["name"],
                    processed=processed,
                    good=processed - scrap - pending,
                    scrap=scrap,
                    rework=rework,
                )
            )
        return dict(
            lots=lots,
            shipments=shipments if stream else list(shipments),
            stations=stations,
            scrap=bad,
            reworked=self.reworked,
            **({"camera": self.camera.report()} if self.camera else {}),
        )

    def _spans(self, index):
        """Half-open component ranges in FIFO receipt order, independent of the LOT export."""
        end = 0
        for n, (qty, _) in enumerate(self._lots[index], 1):
            end += qty
            yield f"M{index + 1}-{n}", end - qty, end

    def _shipment_rows(self, materials, bad, final):
        """Yield independent rows, holding just one cursor per material."""
        open_lots = []
        for index, spec in enumerate(materials):
            source = self._spans(index)
            open_lots.append([spec["per_unit"], source, next(source, None)])
        first, cursor = 1, 0
        for n, (qty, tick) in enumerate(self._shipments, 1):
            while cursor < len(bad) and bad[cursor] == first:
                cursor += 1
                first += 1
            if final and n == len(self._shipments):
                # The last replacement kit in a closed order necessarily
                # passed inspection. No later shipment needs the scrap cursor.
                last = final
            else:
                last = first if qty == 1 else first + qty - 1
                while cursor < len(bad) and bad[cursor] <= last:
                    cursor += 1
                    last += 1
            inputs = []
            for pos in open_lots:
                unit, source, lot = pos
                left, right = (first - 1) * unit, last * unit
                while lot and lot[2] <= left:
                    lot = next(source, None)
                while lot and lot[1] < right:
                    name, begin, limit = lot
                    if begin <= left and right <= limit:
                        # The whole shipment came from one lot of this material.
                        count = qty * unit
                    else:
                        start = max(left, begin)
                        end = min(right, limit)
                        count = end - start
                        if bad:
                            a, b = start // unit + 1, (end - 1) // unit + 1
                            i, j = bisect_left(bad, a), bisect_right(bad, b)
                            count -= (j - i) * unit
                            if j > i and bad[i] == a:
                                count += start - (a - 1) * unit
                            if j > i and bad[j - 1] == b:
                                count += b * unit - end
                    if count:
                        inputs.append(dict(id=name, qty=count))
                    if limit > right:
                        break
                    lot = next(source, None)
                pos[2] = lot
            yield dict(id=f"F{n}", tick=tick, qty=qty, first=first, last=last, inputs=inputs)
            first = last + 1
