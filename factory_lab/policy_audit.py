"""Matched, offline sensitivity study of intervention policies on the 1 Hz synthetic line."""

import argparse
from collections import Counter
from itertools import combinations
import json
from pathlib import Path
import random

from health import Health, VERSION, _features, _gate
from health_model import BASELINE_LIMITS
from maintenance import compare
from trial import DUE, END, IDS, OrderLine, PREVENT, REPAIR, TARGET, scenario


RESULT = Path(__file__).resolve().parent / "benchmarks" / "policy_audit.json"
SELECTION = range(7_100_000, 7_100_120)
BLIND = range(7_200_000, 7_200_300)
DRIFT = range(7_300_000, 7_300_060)
INTERVALS = tuple(range(16, 49, 4))
DELAYS = (0, 10, 20, 30)
DRAWS, DRAW_SEED = 2000, 74321


def periodic(seed, mode, interval, stations):
    """All stations still receive corrective service. Preventive clocks reset at service."""
    line = OrderLine(seed, mode)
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
    line = OrderLine(seed, mode)
    monitors = {s: Health(s) for s in IDS}
    pending = {}
    high = dict.fromkeys(IDS, False)
    preempted = cleared = 0
    while not line.done:
        for sid, status in line.step():
            if status == "recovered":
                monitors[sid] = Health(sid)
                high[sid] = False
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
                reading = monitor.observe(*line.measurements[sid])
                alarm = reading["recommend"]
                if method == "level":
                    alarm = reading["quality"] == "ok" and _gate(
                        _features(monitor.points)[0], BASELINE_LIMITS["level"], high[sid])
                if alarm and not high[sid] and sid not in pending:
                    pending[sid] = line.tick + delay
                high[sid] = alarm
                if pending.get(sid) != line.tick:
                    continue
                if recheck and not alarm:
                    pending.pop(sid)
                    cleared += 1
                    continue
            pending.pop(sid, None)
            line.request(sid)
    return dict(line.summary(), failed_before_approval=preempted,
                withdrawn=cleared, pending_at_end=len(pending))


def on_time(row):
    return int(not row["incomplete"] and row["shipped_s"] <= DUE)


def summarize(rows):
    def total(key):
        return sum(row[key] for row in rows)

    def average(key):
        return round(total(key) / len(rows), 4)

    result = dict(on_time=sum(map(on_time, rows)), unshipped=total("incomplete"),
                  failures=total("failures"), healthy_service=total("healthy_service"),
                  mean_delay_s=average("delay_s"), mean_service_s=average("service_s"),
                  mean_queue_s=average("queue_s"))
    if "failed_before_approval" in rows[0]:
        result.update(failed_before_approval=total("failed_before_approval"), withdrawn=total("withdrawn"),
                      pending_at_end=total("pending_at_end"))
    return result


def candidates():
    for count in range(1, len(IDS) + 1):
        for stations in combinations(IDS, count):
            for interval in INTERVALS:
                yield interval, stations


def rank(row):
    return (-row["on_time"], row["unshipped"], row["delay_s"], row["service_s"],
            row["interval"], row["stations"])


def select():
    grid = []
    for interval, stations in candidates():
        rows = [periodic(seed, "blind", interval, stations) for seed in SELECTION]
        grid.append(dict(interval=interval, stations=list(stations), on_time=sum(map(on_time, rows)),
                         unshipped=sum(r["incomplete"] for r in rows),
                         delay_s=sum(r["delay_s"] for r in rows),
                         service_s=sum(r["service_s"] for r in rows)))
    return sorted(grid, key=rank)


def paired(rows, ref):
    """Resample whole matched orders. Never split a single order's observations."""
    pairs = list(zip(rows, ref, strict=True))
    wins = [on_time(r) - on_time(b) for r, b in pairs]
    delays = [r["delay_s"] - b["delay_s"] for r, b in pairs]
    size = len(pairs)
    rng = random.Random(DRAW_SEED)
    win_draws, delay_draws = [], []
    for _ in range(DRAWS):
        indices = rng.choices(range(size), k=size)
        win_draws.append(sum(wins[i] for i in indices))
        delay_draws.append(sum(delays[i] for i in indices))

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
    groups = {
        "reactive": [compare(s, mode, "reactive") for s in seeds],
        "original_periodic": [compare(s, mode, "periodic") for s in seeds],
        "selected_periodic": [periodic(s, mode, chosen["interval"], chosen["stations"]) for s in seeds],
    }
    comparisons = {}
    for delay in DELAYS:
        level, ai = f"level_{delay}", f"logistic_{delay}"
        groups[level] = [forecast(s, mode, "level", delay) for s in seeds]
        groups[ai] = [forecast(s, mode, "logistic", delay) for s in seeds]
        references = ["reactive", "selected_periodic", level]
        if delay:
            references.append("logistic_0")
            stale = f"without_recheck_{delay}"
            groups[stale] = [forecast(s, mode, "logistic", delay, recheck=False) for s in seeds]
            references.append(stale)
        comparisons[ai] = {ref: paired(groups[ai], groups[ref]) for ref in references}
    return dict(orders=len(seeds), first_seed=seeds.start,
                summary={key: summarize(rows) for key, rows in groups.items()}, paired=comparisons)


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
