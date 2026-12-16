"""Finite-capacity batch planning and paired layout experiments.

Schedule different products together without touching the running line.
The layout experiment uses the regular single-piece simulation, including its
inventory limits. Neither calculation sends measurements or orders to MES.
"""

from dataclasses import dataclass
from itertools import combinations, permutations
import math
from statistics import median
from threading import Lock

from plant import INBOUND, KINDS, OUTBOUND, Plant, validate

# Planning must not keep an unbounded number of CPU-bound HTTP threads alive.
_CALCULATING = Lock()
MAX_ORDERS = 15
MAX_SECONDS = 31_536_000


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} 값은 {low:,}~{high:,} 사이의 정수여야 합니다.")
    return value


@dataclass(frozen=True)
class _Step:
    kind: str
    name: str
    duration: int
    travel: int


@dataclass(frozen=True)
class _Order:
    product: str
    name: str
    quantity: int
    release: int
    due: int
    steps: tuple
    shipment: int

    @property
    def family(self):
        return self.product, self.name

    @property
    def lead(self):
        return self.shipment + sum(s.duration + s.travel for s in self.steps)


def _read_order(row):
    if not isinstance(row, dict):
        raise ValueError("주문 항목을 확인하세요.")
    config = validate(row.get("config"))
    qty = _integer(row.get("quantity", config["target"]), 1, 10_000, "주문 수량")
    release = _integer(row.get("release", 0), 0, MAX_SECONDS, "입고 가능 시각")
    due = _integer(row.get("due"), 1, MAX_SECONDS, "납기")
    prior = INBOUND
    steps = []
    for station in config["stations"]:
        position = station["x"], station["y"]
        travel = math.ceil(math.dist(prior, position))
        steps.append(
            _Step(station["kind"], station["name"], qty * station["cycle"], travel)
        )
        prior = position
    return _Order(
        config["product"],
        config["name"],
        qty,
        release,
        due,
        tuple(steps),
        math.ceil(math.dist(prior, OUTBOUND)),
    )


def _dispatch(orders, capacity, setup, workers, priority=None, *, report=False):
    """Start when a batch, a machine and (optionally) an operator are ready.

    A batch occupies one physical slot for setup and processing. On finishing
    the entire batch, its next step becomes eligible after transport. Machines
    of each kind are interchangeable. No deliberate idling to await new jobs.
    """
    slots = {kind: [[0, None] for _ in range(n)] for kind, n in capacity.items()}
    staff = [0] * workers
    pending = {i: (0, order.release) for i, order in enumerate(orders)}
    rank = {i: j for j, i in enumerate(priority or ())}
    completions = [0] * len(orders)
    timeline = []
    setup_total = 0

    while pending:
        # Operators can run any machine. Their earliest availability is
        # therefore common to all candidates, even across machine types.
        worker = min(range(workers), key=staff.__getitem__) if staff else None
        staffed_at = staff[worker] if staff else 0
        selected = None
        for i, (step_index, previous) in pending.items():
            order = orders[i]
            step = order.steps[step_index]
            ready = previous + step.travel
            # FCFS is per operation arrival, with input row breaking ties.
            precedence = ready if priority is None else rank[i]
            for slot, (free_at, last) in enumerate(slots[step.kind]):
                change = setup if last is not None and last != order.family else 0
                key = (max(ready, free_at, staffed_at), precedence, i, change, slot)
                if selected is None or key < selected:
                    selected = key

        start, _, i, change, slot = selected
        index, previous = pending[i]
        order = orders[i]
        step = order.steps[index]
        end = start + change + step.duration
        slots[step.kind][slot] = [end, order.family]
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
                    ready=previous + step.travel,
                    start=start,
                    processing=start + change,
                    end=end,
                )
            )
        if index + 1 == len(order.steps):
            completions[i] = end + order.shipment
            del pending[i]
        else:
            pending[i] = index + 1, end

    delays = [max(0, finish - order.due) for order, finish in zip(orders, completions)]
    late = sum(bool(delay) for delay in delays)
    if not report:
        return late, sum(delays), max(completions), setup_total
    return dict(
        late=late,
        tardiness=sum(delays),
        makespan=max(completions),
        setup=setup_total,
        jobs=[
            dict(
                order=i,
                product=o.product,
                name=o.name,
                quantity=o.quantity,
                due=o.due,
                release=o.release,
                completion=completions[i],
                delay=delays[i],
            )
            for i, o in enumerate(orders)
        ],
        timeline=timeline,
    )


def _priorities(orders):
    """All fixed priority permutations for small cases, bounded search otherwise."""
    indices = range(len(orders))
    if len(orders) <= 6:
        yield from permutations(indices)
        return
    keys = (
        lambda o: o.due,
        lambda o: o.due - o.release - o.lead,
        lambda o: o.lead,
        lambda o: (o.family, o.due),
    )
    for key in keys:
        yield tuple(sorted(indices, key=lambda i: key(orders[i])))


def _schedule(command):
    raw = command.get("orders")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ORDERS:
        raise ValueError(f"주문은 1~{MAX_ORDERS}건까지 계산할 수 있습니다.")
    orders = [_read_order(row) for row in raw]
    setup = _integer(command.get("setup", 0), 0, 86_400, "품목 교체 시간")
    workers = _integer(command.get("workers", 0), 0, MAX_ORDERS, "공용 작업자 수")
    cap = command.get("capacity", {})
    if not isinstance(cap, dict) or any(kind not in KINDS for kind in cap):
        raise ValueError("설비 유형별 대수를 확인하세요.")
    capacity = {kind: _integer(cap.get(kind, 1), 1, 4, "설비 대수") for kind in KINDS}

    best = _dispatch(orders, capacity, setup, workers)
    chosen = None
    seen = set()

    def consider(priority):
        nonlocal chosen, best
        if priority not in seen:
            seen.add(priority)
            value = _dispatch(orders, capacity, setup, workers, priority)
            if value < best:
                best, chosen = value, priority

    for priority in _priorities(orders):
        consider(priority)
    if len(orders) > 6:
        # Search around the best dispatch rule, or earliest due dates if none improved.
        base = chosen or next(_priorities(orders))
        for i, j in combinations(range(len(orders)), 2):
            trial = list(base)
            trial[i], trial[j] = trial[j], trial[i]
            consider(tuple(trial))

    return dict(
        baseline=_dispatch(orders, capacity, setup, workers, report=True),
        optimized=_dispatch(orders, capacity, setup, workers, chosen, report=True),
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
    current, linear = [], []
    for sample in range(seed, seed + runs):
        for layout, results in ((config, current), (straight, linear)):
            plant = Plant(dict(layout, seed=sample))
            plant.advance(limit)
            results.append(plant.tick if plant.status == "completed" else None)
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
