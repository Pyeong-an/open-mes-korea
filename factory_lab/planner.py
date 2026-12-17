"""Finite-capacity batch planning and paired layout experiments.

Schedule different products together without touching the running line.
The layout experiment uses the regular single-piece simulation, including its
inventory limits. Neither calculation sends measurements or orders to MES.
"""

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from itertools import combinations, permutations
import math
import random
from statistics import median
from threading import Lock

from plant import INBOUND, KINDS, OUTBOUND, Plant, validate
from plant_ops import reinspection_rng

# Planning must not keep an unbounded number of CPU-bound HTTP threads alive.
_CALCULATING = Lock()
MAX_ORDERS = 15
MAX_SECONDS = 31_536_000


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} 값은 {low:,}~{high:,} 사이의 정수여야 합니다.")
    return value


@dataclass(frozen=True)
class _Calendar:
    """One work calendar anchored to the release time of the design."""

    origin: int
    shift: int = 28800
    rest: int = 0

    def opened(self, tick):
        if not self.rest:
            return tick
        period = self.shift + self.rest
        phase = (tick - self.origin) % period
        return tick if phase < self.shift else tick + period - phase

    def worked(self, tick):
        if not self.rest:
            return tick - self.origin
        cycles, phase = divmod(tick - self.origin, self.shift + self.rest)
        return cycles * self.shift + min(self.shift, phase)

    def finish(self, start, duration, breaks=()):
        """Skip shift changes arithmetically and count overlapping closures once."""
        if not self.rest and not breaks:
            return start + duration
        if breaks:
            # Each tuple is (reopened_at, closed_at), disjoint and increasing.
            first = bisect_right(breaks, (start, math.inf))
            for i in range(first, len(breaks)):
                reopen, closed = breaks[i]
                if closed > start:
                    available = self.worked(closed) - self.worked(start)
                    if duration and duration <= available:
                        break
                    if not duration and self.opened(start) < closed:
                        break
                    duration -= available
                start = reopen
        if not duration:
            return self.opened(start)
        total = self.worked(start) + duration
        return self.origin + total + (total - 1) // self.shift * self.rest


@dataclass(frozen=True)
class _Step:
    kind: str
    name: str
    duration: int
    travel: int
    upkeep: int


@dataclass(frozen=True)
class _Order:
    product: str
    name: str
    quantity: int
    release: int
    due: int
    steps: tuple
    shipment: int
    calendar: _Calendar
    pickup: int
    ready: int
    stops: tuple
    reason: str | None
    trial: dict

    @property
    def family(self):
        return self.product, self.name

    @property
    def lead(self):
        return self.shipment + sum(s.duration + s.travel for s in self.steps)


def _trial(config, release, budget):
    """Probe each design once, never once per optimizer candidate."""
    ops = config["ops"]
    plant = Plant(config)
    limit = MAX_SECONDS
    if ops["rest"]:
        limit = min(limit, budget * (ops["shift"] + ops["rest"]))
    if ops["pickup"]:
        limit = min(limit, budget * ops["pickup"])
    plant.advance(limit)
    if plant.status == "completed":
        reason = None
    elif plant.status == "waiting":
        reason = "inspection" if plant.ops.hold else "stock"
    else:
        reason = "limit"
    summary = dict(
        completion=release + plant.tick if reason is None else None,
        elapsed=plant.tick,
        started=plant.started,
        rejected=plant.rejected,
        stock_wait=plant.ops.stock_wait,
        off=plant.ops.off_time,
        service=plant.ops.technician,
        failures=plant.ops.failures,
        preventive=plant.ops.preventive,
        rechecks=plant.ops.rechecks,
        receipts=len(ops["receipts"]) - len(plant.ops.receipts),
    )
    return plant, summary, reason


def _read_order(row, budget):
    if not isinstance(row, dict) or not isinstance(row.get("config"), dict):
        raise ValueError("주문 항목을 확인하세요.")
    # Even a basic design needs the actual replacement cycles up to its
    # inspection gate. Use the same simulation for stock, work and shipment.
    config = validate({"ops": {}, **row["config"]})
    qty = _integer(row.get("quantity", config["target"]), 1, 10_000, "주문 수량")
    release = _integer(row.get("release", 0), 0, MAX_SECONDS, "시작 가능 시각")
    due = _integer(row.get("due"), 1, MAX_SECONDS, "납기")
    ops = config["ops"]
    calendar = _Calendar(release, ops["shift"], ops["rest"])
    if ops["camera"]:
        budget["camera"] -= qty
    budget["work"] -= qty * len(config["stations"])
    if min(budget.values()) < 0:
        raise ValueError(
            "전체 주문의 수량 × 공정 수 합은 30,000, 카메라 수량 합은 100까지입니다."
        )
    plant, trial, reason = _trial(dict(config, target=qty), release, budget["periods"])

    # The batch model needs its entire kit, including the trial's replacements.
    # Each input design carries stock allocated to this order only.
    needed = max(qty, plant.started)
    shortage = [m["per_unit"] * needed - m["stock"] for m in config["materials"]]
    ready = release
    for receipt in ops["receipts"]:
        i = receipt["index"]
        if shortage[i] > 0:
            ready = release + receipt["at"]
            shortage[i] -= receipt["qty"]
    if max(shortage) > 0 and not reason:
        reason = "stock"

    prior = INBOUND
    steps = []
    kinds = {}
    every = ops["pm_every"]
    for i, station in enumerate(config["stations"]):
        position = station["x"], station["y"]
        kinds[station["id"]] = station["kind"]
        travel = math.ceil(math.dist(prior, position))
        upkeep = plant.cycles[i] // every * ops["pm_time"] if every else 0
        work = plant.busy[i]
        steps.append(_Step(station["kind"], station["name"], work, travel, upkeep))
        prior = position
    stops = tuple(
        (release + s["at"], kinds[s["id"]], s.get("lane", 1) - 1, s["duration"])
        for s in ops["stops"]
    )
    return _Order(
        config["product"],
        config["name"],
        qty,
        release,
        due,
        tuple(steps),
        math.ceil(math.dist(prior, OUTBOUND)),
        calendar,
        ops["pickup"],
        ready,
        stops,
        reason,
        trial,
    )


def _outages(orders):
    """A shared outage repeated within a design requires repeated service."""
    jobs = {}
    for order in orders:
        # Count occurrence 1, 2, ... independently per design. Matching
        # occurrences in other orders refer to the same physical repair.
        seen = Counter()
        for stop in order.stops:
            seen[stop] += 1
            jobs.setdefault((stop, seen[stop]), order.calendar)
    intervals = {}
    crew = 0
    for stop, occurrence in sorted(jobs, key=lambda key: key[0][0]):
        start, kind, slot, duration = stop
        crew = jobs[stop, occurrence].finish(max(crew, start), duration)
        blocks = intervals.setdefault((kind, slot), [])
        if blocks and blocks[-1][0] >= start:
            start = blocks.pop()[1]
        blocks.append((crew, start))
    return intervals


def _report(orders, completions, timeline, setup, report):
    delays = [
        None if t is None else max(0, t - o.due) for t, o in zip(completions, orders)
    ]
    late = sum(bool(delay) for delay in delays)
    total = sum(delay or 0 for delay in delays)
    finish = max((t for t in completions if t is not None), default=None)
    if not report:
        return late, total, finish, setup
    return dict(
        late=late,
        tardiness=total,
        makespan=finish,
        setup=setup,
        unconfirmed=completions.count(None),
        jobs=[
            dict(
                order=i,
                product=o.product,
                name=o.name,
                quantity=o.quantity,
                due=o.due,
                release=o.release,
                material_ready=None if o.reason else o.ready,
                completion=completions[i],
                delay=delays[i],
                reason=o.reason,
                trial=o.trial,
            )
            for i, o in enumerate(orders)
        ],
        timeline=timeline,
    )


def _dispatch(
    orders,
    capacity,
    setup,
    workers,
    outages,
    priority=None,
    *,
    report=False,
    ahead=None,
):
    """Reserve each machine and its worker through the entire batch, including interruptions."""
    slots = {
        kind: [(0, None, outages.get((kind, j), ())) for j in range(n)]
        for kind, n in capacity.items()
    }
    staff = [0] * workers
    families = [order.family for order in orders]
    # Transport finishes at a fixed time independent of subsequent contention.
    pending = {
        i: (0, o.calendar.finish(o.ready, o.steps[0].travel))
        for i, o in enumerate(orders)
        if not o.reason
    }
    rank = {i: j for j, i in enumerate(priority or ())}
    completions = [None] * len(orders)
    timeline = []
    setup_total = 0

    while pending:
        staffed_at = min(staff) if staff else 0
        worker = staff.index(staffed_at) if staff else None
        selected = None
        earliest = math.inf
        contenders = 0
        for i, (step_index, ready) in pending.items():
            if ready > earliest:
                continue
            order = orders[i]
            step = order.steps[step_index]
            available = ready if ready > staffed_at else staffed_at
            # FCFS is per operation arrival, with input row breaking ties.
            precedence = ready if priority is None else rank[i]
            for slot, (free_at, last, breaks) in enumerate(slots[step.kind]):
                if free_at > earliest:
                    continue
                start = available if available > free_at else free_at
                if breaks or order.calendar.rest:
                    start = order.calendar.finish(start, 0, breaks)
                if start > earliest:
                    continue
                if start < earliest:
                    earliest = start
                    contenders = 0
                contenders |= 1 << i
                change = setup if last is not None and last != families[i] else 0
                key = (start, precedence, i, change, slot, ready)
                if selected is None or key < selected:
                    selected = key
                # Later slots cannot start before the job and its worker
                # are ready, nor beat a zero changeover on an earlier slot.
                if start == available and not change:
                    break

        start, _, i, change, slot, ready = selected
        if ahead is not None:
            # Only ties between *orders* consult the fixed priority. Record
            # each winner/loser pair, independent of which slot was chosen.
            contenders ^= 1 << i
            while contenders:
                other = contenders.bit_length() - 1
                ahead.add((i, other))
                contenders ^= 1 << other
        index, _ = pending[i]
        order = orders[i]
        step = order.steps[index]
        breaks = slots[step.kind][slot][2]
        end = order.calendar.finish(start, change + step.duration + step.upkeep, breaks)
        slots[step.kind][slot] = end, families[i], breaks
        if worker is not None:
            staff[worker] = end
        setup_total += change
        if report:
            timeline.append(
                dict(
                    order=i,
                    step=index,
                    name=step.name,
                    kind=step.kind,
                    slot=slot,
                    worker=worker,
                    ready=ready,
                    start=start,
                    processing=order.calendar.finish(start, change, breaks),
                    end=end,
                    change=change,
                    work=step.duration,
                    preventive=step.upkeep,
                    interrupted=end - start - change - step.duration - step.upkeep,
                )
            )
        if index + 1 == len(order.steps):
            finish = order.calendar.finish(end, order.shipment)
            if order.pickup:
                finish += (order.release - finish) % order.pickup
            # A batch cannot promise earlier shipping than a dedicated line
            # struggling with the same transport or warehouse bottleneck.
            completions[i] = max(finish, order.trial["completion"])
            del pending[i]
        else:
            travel = order.steps[index + 1].travel
            pending[i] = index + 1, order.calendar.finish(end, travel)
    return _report(orders, completions, timeline, setup_total, report)


def _priorities(orders):
    """All fixed priority permutations for small cases, bounded search otherwise."""
    indices = [i for i, o in enumerate(orders) if not o.reason]
    if len(indices) <= 6:
        yield from permutations(indices)
        return
    keys = (
        lambda o: o.due,
        lambda o: o.due - o.ready - o.lead,
        lambda o: o.lead,
        lambda o: (o.family, o.due),
    )
    for key in keys:
        yield tuple(sorted(indices, key=lambda i: key(orders[i])))


def _schedule(command):
    raw = command.get("orders")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ORDERS:
        raise ValueError(f"주문은 1~{MAX_ORDERS}건까지 계산할 수 있습니다.")
    setup = _integer(command.get("setup", 0), 0, 86_400, "품목 교체 시간")
    workers = _integer(command.get("workers", 0), 0, MAX_ORDERS, "공용 작업자 수")
    cap = command.get("capacity", {})
    if not isinstance(cap, dict) or any(kind not in KINDS for kind in cap):
        raise ValueError("설비 유형별 대수를 확인하세요.")
    capacity = {kind: _integer(cap.get(kind, 1), 1, 4, "설비 대수") for kind in KINDS}

    budget = dict(camera=100, work=30_000, periods=60_000 // len(raw))
    dedicated = len(raw) == 1 and not workers
    orders = [_read_order(row, budget) for row in raw]
    if dedicated:
        # A dedicated design has no dispatch conflicts and retains its real
        # piece-by-piece flow. Do not fabricate a batch Gantt for it.
        line = _report(orders, [orders[0].trial["completion"]], [], 0, True)
        return dict(
            mode="line",
            baseline=line,
            optimized=line,
            priority=None,
            candidates=1,
            capacity=capacity,
            workers=workers,
            changeover=setup,
        )
    outages = _outages(orders)
    if any(slot >= capacity[kind] for kind, slot in outages):
        raise ValueError("고장이 예약된 설비 번호에 맞게 공용 설비 대수를 늘려 주세요.")
    active = sum(not o.reason for o in orders)
    resources = orders, capacity, setup, workers, outages
    best = _dispatch(*resources)
    chosen = None
    seen = set()

    def consider(priorities):
        """Skip only priorities proven to give the identical dispatch trace.

        With identical earlier decisions, every possible start and eligible
        slot is identical. If each tie winner still outranks the same rivals,
        the next decision is identical too. A bit per priority tracks the
        subset still needing evaluation, in the original enumeration order.
        """
        nonlocal chosen, best
        group = list(dict.fromkeys(p for p in priorities if p not in seen))
        seen.update(group)
        remaining = (1 << len(group)) - 1
        before = {}
        while remaining:
            first = remaining & -remaining
            priority = group[first.bit_length() - 1]
            ahead = set()
            value = _dispatch(*resources, priority, ahead=ahead)
            if value < best:
                best, chosen = value, priority
            same = remaining
            for pair in ahead:
                if same == first:
                    break
                if pair not in before:
                    a, b = pair
                    before[pair] = sum(
                        1 << k for k, p in enumerate(group) if p.index(a) < p.index(b)
                    )
                same &= before[pair]
            remaining &= ~(same | first)

    if active > 1:
        consider(_priorities(orders))
    if active > 6:
        # Search around the best dispatch rule, or earliest due dates if none improved.
        base = chosen or next(_priorities(orders))
        trials = []
        for i, j in combinations(range(active), 2):
            trial = list(base)
            trial[i], trial[j] = trial[j], trial[i]
            trials.append(tuple(trial))
        consider(trials)

    baseline = _dispatch(*resources, report=True)
    return dict(
        mode="batch",
        baseline=baseline,
        optimized=_dispatch(*resources, chosen, report=True) if chosen else baseline,
        priority=list(chosen) if chosen else None,
        candidates=1 + len(seen),
        capacity=capacity,
        workers=workers,
        changeover=setup,
    )


def _stats(times, due):
    finished = sorted(t for t in times if t is not None)
    on_time = sum(t <= due for t in finished)
    return dict(
        completed=len(finished),
        incomplete=len(times) - len(finished),
        median=median(finished) if finished else None,
        p95=finished[math.ceil(0.95 * len(finished)) - 1] if finished else None,
        on_time=on_time,
        on_time_pct=round(100 * on_time / len(times), 2),
    )


def _inspection_pattern(sample, target, defect_pct, quality, success_pct=80):
    """Return a bounded exact outcome key or None to run normally.

    Without the camera, the primary seed influences only pass/fail decisions,
    in FIFO order on either layout. Use one bit per first inspection and
    one extra bit per recheck. The leading sentinel preserves initial passes.
    """
    if not defect_pct:
        return 0
    if target > 64:
        return None
    draw = random.Random(sample).random
    recheck = None
    pattern = 1
    for _ in range(2 * target + 16):
        rejected = draw() * 100 < defect_pct
        pattern = (pattern << 1) | rejected
        if rejected and quality == "hold":
            # Any manual hold precludes completion in both unattended runs.
            return 1
        if rejected and quality == "rework":
            if recheck is None:
                recheck = reinspection_rng(sample).random
            rejected = recheck() * 100 >= success_pct
            pattern = (pattern << 1) | rejected
        if not rejected:
            target -= 1
            if not target:
                return pattern
    # Never group runs by a truncated prefix.
    return None


def _compare(command):
    config = validate(command.get("config"))
    runs = _integer(command.get("runs", 100), 1, 1000, "반복 수")
    seed = _integer(command.get("seed", 0), 0, 2**31 - runs, "시작 시드")
    due = _integer(command.get("due"), 1, MAX_SECONDS, "납기")
    count = len(config["stations"])
    if count > 10:
        raise ValueError("직선 배치는 설비가 10대 이하일 때 가능합니다.")

    # Work ceiling is per pair across all seeds. Protect even very long routes
    # and large orders without changing quantities, stock or quality settings.
    ops = config.get("ops")
    if ops and ops.get("camera"):
        raise ValueError("반복 실험은 현장 운영에서 합성 카메라를 끈 뒤 진행하세요.")
    max_runs = min(1000, (10_000 if ops else 100_000) // (config["target"] * count))
    if max_runs == 0:
        raise ValueError("한 회의 계산량이 큽니다. 주문 수량을 줄여 주세요.")
    if runs > max_runs:
        raise ValueError(f"현재 설계는 한 번에 {max_runs:,}회까지 비교할 수 있습니다.")
    # Keep the horizon stable for a given design, including different seed
    # ranges. Limit shift-boundary work even for a one-second work calendar.
    limit = 500_000 if ops else 10_000_000
    if ops and ops["rest"]:
        limit = min(limit, (ops["shift"] + ops["rest"]) * (150_000 // max_runs))
    straight = dict(
        config,
        stations=[
            dict(station, x=round((i + 1) * 11 / (count + 1)) - 1, y=3)
            for i, station in enumerate(config["stations"])
        ],
    )
    quality = ops["quality"] if ops else "scrap"
    success = ops["success_pct"] if ops else 0
    one_layout = config["stations"] == straight["stations"]
    pairs = {}
    current, linear = [], []
    for sample in range(seed, seed + runs):
        key = _inspection_pattern(
            sample, config["target"], config["defect_pct"], quality, success
        )
        pair = pairs.get(key)
        if pair is None:
            pair = []
            for layout in ((config,) if one_layout else (config, straight)):
                plant = Plant(dict(layout, seed=sample))
                plant.advance(limit)
                pair.append(plant.tick if plant.status == "completed" else None)
            if one_layout:
                pair.append(pair[0])
            if key is not None:
                pairs[key] = pair
        current.append(pair[0])
        linear.append(pair[1])
    deltas = [a - b for a, b in zip(current, linear) if a is not None and b is not None]
    return dict(
        runs=runs,
        seed=seed,
        due=due,
        limit=limit,
        current=_stats(current, due),
        straight=_stats(linear, due),
        samples=[list(pair) for pair in zip(current, linear)],
        paired=len(deltas),
        wins=sum(d > 0 for d in deltas),
        savings=median(deltas) if deltas else None,
    )


def execute(command):
    if not isinstance(command, dict):
        raise ValueError("계획 요청을 확인하세요.")
    if not _CALCULATING.acquire(blocking=False):
        raise ValueError("다른 계산을 진행하고 있습니다. 잠시 후 다시 시도하세요.")
    try:
        if command.get("action") == "schedule":
            return _schedule(command)
        if command.get("action") == "compare":
            return _compare(command)
        raise ValueError("지원하지 않는 계획 요청입니다.")
    finally:
        _CALCULATING.release()


def inspect_gecad(source, result):
    """Check literal references, without guessing how undocumented modes map."""
    from collections import Counter

    machines = {m["id"]: set(m["task_modes"]) for m in source["machines"]}
    modes = {m["id"]: len(m["power"]) for m in source["task_modes"]}
    tasks = {t["id"]: set(t["task_modes"]) for t in source["tasks"]}
    requested = Counter()
    for row in source["product_requests"]:
        requested[row["product"]] += row["amount"]
    finished = Counter()
    missing_modes = Counter()
    assignments = matched = mismatches = 0
    for cell in result["cell_schedules"]:
        for machine in cell["machines"]:
            for row in machine["assignments"]:
                assignments += 1
                mode = row["task_mode"]
                if row.get("product_finished"):
                    finished[row["product_finished"]] += 1
                if mode not in modes:
                    missing_modes[mode] += 1
                elif mode not in machines.get(
                    machine["machine"], set()
                ) or mode not in tasks.get(row["task"], set()):
                    mismatches += 1
                else:
                    matched += 1
    return dict(
        machine_count=len(machines),
        product_count=len(source["products"]),
        request_count=len(source["product_requests"]),
        requested_units=sum(requested.values()),
        finished_markers=sum(finished.values()),
        count_delta={
            key: finished[key] - requested[key]
            for key in sorted(requested.keys() | finished.keys())
            if finished[key] != requested[key]
        },
        assignments=assignments,
        literal_matches=matched,
        modes_absent_from_input=dict(missing_modes),
        machine_or_task_mismatches=mismatches,
    )


def _verify_public_data():
    """Read pinned GECAD v0.1 JSON files supplied by the user on local disk."""
    import argparse
    import hashlib
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(
        description="Inspect https://zenodo.org/records/4106746 offline"
    )
    parser.add_argument(
        "--gecad", required=True, type=Path, help="folder with two original JSON files"
    )
    folder = parser.parse_args().gecad
    files = []
    for kind, expected in (
        ("Input", "b9be4a13a865a2364651259b562b81a1"),
        ("Output", "85c29dee9e1aa8bcd57df0d9b0e5de38"),
    ):
        name = f"{kind}_JSON_Schedule_Optimization.json"
        try:
            with (folder / name).open("rb") as stream:
                data = stream.read(500_000)
        except OSError:
            parser.error(f"Missing {name}")
        if hashlib.md5(data, usedforsecurity=False).hexdigest() != expected:
            parser.error(f"Expected unmodified GECAD v0.1 file {name}")
        files.append(json.loads(data))
    print(json.dumps(inspect_gecad(*files), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    _verify_public_data()
