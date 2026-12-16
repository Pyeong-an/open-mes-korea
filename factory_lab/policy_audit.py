"""Matched, offline sensitivity study of intervention policies on the 1 Hz synthetic line."""

import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
from operator import itemgetter
from pathlib import Path
import random

from health import Health, VERSION
from maintenance import compare
from trial import DUE, END, IDS, OrderLine, PREVENT, REPAIR, TARGET, scenario


RESULT = Path(__file__).resolve().parent / "benchmarks" / "policy_audit.json"
SELECTION = range(7_100_000, 7_100_120)
BLIND = range(7_200_000, 7_200_300)
DRIFT = range(7_300_000, 7_300_060)
INTERVALS = tuple(range(16, 49, 4))
DELAYS = (0, 10, 20, 30)
DRAWS, DRAW_SEED = 2000, 74321


def periodic(seed, mode, interval, stations, *, loads=None):
    """All stations still receive corrective service. Preventive clocks reset at service."""
    line = OrderLine(seed, mode, metered=False, loads=loads)
    due = dict.fromkeys(stations, interval)
    while not line.done:
        line.step()
        if line.done:
            break
        for i, sid in enumerate(IDS):
            state = line.states[sid]
            if state in ("queued", "repair"):
                continue
            if state == "failed" or (sid in due and line.cycles[i] >= due[sid]):
                line.request(sid)
                if sid in due:
                    due[sid] = line.cycles[i] + interval
    return line.summary()


def forecast(seed, mode, method, delay, *, recheck=True):
    """A recommendation stays pending as in the desk. A stop supersedes it immediately."""
    if method not in ("level", "logistic") or type(delay) is not int or delay < 0:
        raise ValueError("invalid forecast policy")
    return _replay(seed, mode, method, delay, recheck)[0]


def _replay(seed, mode, method, delay, recheck):
    """Return outcome and whether any forecast decision could affect this run."""
    line = OrderLine(seed, mode)
    monitors = {s: Health(s) for s in IDS}
    pending = {}
    level_only = method == "level"
    proposed = False
    preempted = cleared = 0
    while not line.done:
        for sid, status in line.step():
            if status == "recovered":
                monitors[sid] = Health(sid)
        if line.done:
            break
        for sid in IDS:
            state = line.states[sid]
            if state in ("queued", "repair"):
                continue
            if state == "failed":
                preempted += int(sid in pending)
            else:
                monitor = monitors[sid]
                was_high = monitor.high
                alarm = monitor.alarm(*line.measurements[sid], level_only=level_only)
                if alarm and not was_high and sid not in pending:
                    proposed = True
                    pending[sid] = line.tick + delay
                if pending.get(sid) != line.tick:
                    continue
                if recheck and not alarm:
                    pending.pop(sid)
                    cleared += 1
                    continue
            pending.pop(sid, None)
            line.request(sid)
    return dict(line.summary(), failed_before_approval=preempted,
                withdrawn=cleared, pending_at_end=len(pending)), proposed


def _forecasts(seed, mode):
    """Share only identical trajectories, without using the simulated fault labels."""
    immediate = {m: _replay(seed, mode, m, 0, True) for m in ("level", "logistic")}
    for delay in DELAYS:
        for method, (initial, proposed) in immediate.items():
            # With no proposal, the approval delay cannot change any decision.
            row = forecast(seed, mode, method, delay) if proposed and delay else initial
            yield f"{method}_{delay}", row
            if delay and method == "logistic":
                # Until a withdrawal, the unchecked policy takes exactly the same actions.
                if row["withdrawn"]:
                    row = forecast(seed, mode, method, delay, recheck=False)
                yield f"without_recheck_{delay}", row


def on_time(row):
    return int(not row["incomplete"] and row["shipped_s"] <= DUE)


class _Group:
    """Keep only the paired observations and totals, never the order timelines."""

    def __init__(self):
        self.hits, self.delays = [], []
        self.totals = Counter()

    def add(self, row):
        self.hits.append(on_time(row))
        self.delays.append(row["delay_s"])
        for key in ("incomplete", "failures", "healthy_service", "service_s", "queue_s",
                    "failed_before_approval", "withdrawn", "pending_at_end"):
            if key in row:
                self.totals[key] += row[key]

    def summary(self):
        t, n = self.totals, len(self.hits)
        result = dict(on_time=sum(self.hits), unshipped=t["incomplete"],
                      failures=t["failures"], healthy_service=t["healthy_service"],
                      mean_delay_s=round(sum(self.delays) / n, 4), mean_service_s=round(t["service_s"] / n, 4),
                      mean_queue_s=round(t["queue_s"] / n, 4))
        if "failed_before_approval" in t:
            result.update(failed_before_approval=t["failed_before_approval"], withdrawn=t["withdrawn"],
                          pending_at_end=t["pending_at_end"])
        return result


def _outcomes(rows):
    if isinstance(rows, _Group):
        return zip(rows.hits, rows.delays, strict=True)
    return ((on_time(r), r["delay_s"]) for r in rows)


def candidates():
    for count in range(1, len(IDS) + 1):
        for stations in combinations(IDS, count):
            for interval in INTERVALS:
                yield interval, stations


def rank(row):
    return (-row["on_time"], row["unshipped"], row["delay_s"], row["service_s"],
            row["interval"], row["stations"])


def select():
    grid = [dict(interval=interval, stations=list(stations), on_time=0, unshipped=0, delay_s=0, service_s=0)
            for interval, stations in candidates()]
    for seed in SELECTION:
        # Only the random load draws are common. Every candidate still simulates
        # its own production, idle time, heat, wear and technician availability.
        machines = OrderLine(seed, "blind", metered=False).machines
        loads = {sid: [m.drive.load(t) for t in range(1, END + 1)] for sid, m in machines.items()}
        for item in grid:
            row = periodic(seed, "blind", item["interval"], item["stations"], loads=loads)
            item["on_time"] += on_time(row)
            item["unshipped"] += row["incomplete"]
            item["delay_s"] += row["delay_s"]
            item["service_s"] += row["service_s"]
    return sorted(grid, key=rank)


def paired(rows, ref):
    """Resample whole matched orders. Never split a single order's observations."""
    wins, delays = [], []
    for (w, d), (bw, bd) in zip(_outcomes(rows), _outcomes(ref), strict=True):
        wins.append(w - bw)
        delays.append(d - bd)
    size = len(wins)
    rng = random.Random(DRAW_SEED)
    win_draws, delay_draws = [], []
    variable_wins = min(wins) != max(wins)
    variable_delays = min(delays) != max(delays)
    if variable_wins or variable_delays:
        population = list(range(size))
        for _ in range(DRAWS):
            pick = itemgetter(*rng.choices(population, k=size))
            if variable_wins:
                win_draws.append(sum(pick(wins)))
            if variable_delays:
                delay_draws.append(sum(pick(delays)))

    def interval(values, draws, scale):
        if min(values) == max(values):
            return None
        draws.sort()
        return [round(draws[i] * scale / size, 4) for i in (DRAWS // 40 - 1, 39 * DRAWS // 40 - 1)]

    return dict(wins=wins.count(1), losses=wins.count(-1), ties=wins.count(0),
                delta_on_time_pp=round(100 * sum(wins) / size, 4),
                on_time_pp_95=interval(wins, win_draws, 100),
                delta_delay_s=round(sum(delays) / size, 4),
                delay_s_95=interval(delays, delay_draws, 1))


def evaluate(seeds, mode, chosen):
    groups = defaultdict(_Group)
    for seed in seeds:
        groups["reactive"].add(compare(seed, mode, "reactive"))
        groups["original_periodic"].add(compare(seed, mode, "periodic"))
        groups["selected_periodic"].add(periodic(seed, mode, chosen["interval"], chosen["stations"]))
        for key, row in _forecasts(seed, mode):
            groups[key].add(row)
    comparisons = {}
    for delay in DELAYS:
        level, ai = f"level_{delay}", f"logistic_{delay}"
        references = ["reactive", "selected_periodic", level]
        if delay:
            references.append("logistic_0")
            stale = f"without_recheck_{delay}"
            references.append(stale)
        comparisons[ai] = {ref: paired(groups[ai], groups[ref]) for ref in references}
    return dict(orders=len(seeds), first_seed=seeds.start,
                summary={key: group.summary() for key, group in groups.items()}, paired=comparisons)


def study():
    grid = select()
    assignment = Counter(next(iter(scenario(s, "blind").values())) for s in BLIND)
    return dict(synthetic=True, model=VERSION, target=TARGET, due_s=DUE, end_s=END,
                preventive_s=PREVENT, repair_s=REPAIR, response_delays_s=list(DELAYS),
                resampling=dict(seed=DRAW_SEED, draws=DRAWS),
                selection=dict(first_seed=SELECTION.start, orders=len(SELECTION), ranked=grid),
                blind=dict(evaluate(BLIND, "blind", grid[0]), assignment=dict(assignment)),
                drift=evaluate(DRIFT, "drift", grid[0]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Replace the checked-in report")
    args = parser.parse_args()
    data = study()
    if args.write:
        RESULT.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    elif data != json.loads(RESULT.read_text(encoding="utf-8")):
        raise SystemExit("Policy audit mismatch")
    print("Policy audit verified", data["selection"]["ranked"][0])
    for key, item in data["blind"]["summary"].items():
        print(key, item["on_time"], item["mean_delay_s"])
