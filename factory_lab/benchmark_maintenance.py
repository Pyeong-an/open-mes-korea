"""Measure incremental inference, simulated orders and SQLite growth without a live MES."""

import argparse
from contextlib import closing
import gc
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns
import tracemalloc

from health import Health, VERSION
from journal import Journal
from maintenance import Desk
from maintenance_store import MaintenanceStore
from trial import END, IDS, OrderLine


SEED = 42
MODES = ("guide", "pair", "repeat", "quality", "drift")


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def latency(values):
    return dict(n=len(values), median_ns=median(values),
                p95_ns=sorted(values)[math.ceil(len(values) * .95) - 1])


def samples():
    line = OrderLine(SEED, "guide")
    rows = []
    while not line.done:
        line.step()
        if line.states["PRESS-02"] == "failed":
            break
        rows.append(line.measurements["PRESS-02"])
    return rows


def observation_cost(runs):
    packets = samples()
    calls = []
    expected = None
    for i in range(runs + 1):
        monitor = Health("PRESS-02")
        output = []
        for packet in packets:
            start = perf_counter_ns()
            result = monitor.observe(*packet)
            elapsed = perf_counter_ns() - start
            if i:
                calls.append(elapsed)
            output.append(result)
        checksum = digest(output)
        if expected and expected != checksum:
            raise RuntimeError("Inference output changed")
        expected = checksum
    return dict(**latency(calls), per_run=len(packets), sha256=expected,
                warmup=sum(o["quality"] == "warmup" for o in output),
                high=sum(o["recommend"] for o in output))


def reactive(enabled, verify=False):
    """Control the same machines identically. Predictions never feed back into this workload."""
    records = []
    count = ticks = 0
    trace = sha256()
    for mode in MODES:
        line = OrderLine(SEED, mode)
        monitors = {sid: Health(sid) for sid in IDS} if enabled else {}
        while not line.done:
            for sid, status in line.step():
                if enabled and status == "recovered":
                    monitors[sid] = Health(sid)
            if verify:
                trace.update(json.dumps(line.measurements, sort_keys=True, allow_nan=False).encode())
            for sid in IDS:
                state = line.states[sid]
                if state == "failed":
                    if not line.done:
                        line.request(sid)
                elif state not in ("repair", "queued"):
                    count += 1
                    if enabled:
                        monitors[sid].observe(*line.measurements[sid])
        ticks += line.tick
        records.append((mode, line.summary(), line.timeline))
    return count, ticks, records, trace.hexdigest()


def paired_cost(runs):
    checked = reactive(False, True)
    if checked != reactive(True, True):
        raise RuntimeError("Monitoring changed the simulated sensor stream or order outcome")
    times = [[], []]
    cpu = [0, 0]
    for rep in range(runs):
        for enabled in ((False, True) if rep % 2 == 0 else (True, False)):
            start_cpu = process_time_ns()
            start = perf_counter_ns()
            result = reactive(enabled)
            times[enabled].append(perf_counter_ns() - start)
            cpu[enabled] += process_time_ns() - start_cpu
            if result[:3] != checked[:3]:
                raise RuntimeError("Inconsistent paired workloads")
    out = dict(modes=MODES, ticks=checked[1], observations=checked[0], sensors_sha256=checked[3],
               outcomes_sha256=digest(checked[2]))
    for i, key in enumerate(("off", "on")):
        gc.collect()
        tracemalloc.start()
        reactive(bool(i))
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        out[key] = dict(**latency(times[i]), cpu_total_ns=cpu[i], peak_bytes=peak)
    return out


def command(desk, action, **kw):
    return desk.control(dict(version=desk.version, action=action, **kw))["experiment"]


def guide(desk):
    command(desk, "start", mode="guide")
    view = command(desk, "advance", seconds=END)
    for action in ("ack", "approve"):
        event, = view["active"]
        view = command(desk, action, **{k: event[k] for k in ("equipment_id", "event_id", "revision")})
    view = command(desk, "advance", seconds=END)
    if not view["done"] or view["summary"]["approved"] != 1 or view["active"]:
        raise RuntimeError("Expected a completed order with one closed recommendation")
    return view


def desk_cost(path, runs):
    times = {key: [] for key in ("order", "restore", "reveal")}
    hashes = set()
    with closing(Journal(path)) as journal, closing(MaintenanceStore(journal)) as store:
        desk = Desk(store, SEED)
        for _ in range(6):  # Fill the 40-revision history window before timing.
            guide(desk)
        for _ in range(runs):
            start = perf_counter_ns()
            view = guide(desk)
            times["order"].append(perf_counter_ns() - start)
            start = perf_counter_ns()
            restored = Desk(store, SEED)
            times["restore"].append(perf_counter_ns() - start)
            if restored.load()["experiment"] != view:
                raise RuntimeError("SQLite experiment replay changed the order")
            start = perf_counter_ns()
            report = command(desk, "reveal")["report"]
            times["reveal"].append(perf_counter_ns() - start)
            hashes.add(digest(report))
    if len(hashes) != 1:
        raise RuntimeError("Policy comparison changed")
    return dict(**{k: latency(v) for k, v in times.items()}, policy_sha256=hashes.pop(),
                ticks=view["tick"], summary=view["summary"])


def size(path):
    return path.stat().st_size if path.exists() else 0


def growth(path, orders):
    marks = {0, 1, 10, orders // 2, orders}
    readings = []
    gc.collect()
    tracemalloc.start()
    with closing(Journal(path)) as journal, closing(MaintenanceStore(journal)) as store:
        desk = Desk(store, SEED)
        db = journal.db
        page = db.execute("PRAGMA page_size").fetchone()[0]
        for n in range(orders + 1):
            if n:
                guide(desk)
                command(desk, "reveal")
            if n in marks:
                gc.collect()
                live, peak = tracemalloc.get_traced_memory()
                pages = db.execute("PRAGMA page_count").fetchone()[0]
                revisions, runs, payload = db.execute("""
                    SELECT count(*),count(DISTINCT run),coalesce(sum(length(body)),0)
                    FROM maintenance_events
                """).fetchone()
                if runs != n or revisions != 7 * n:
                    raise RuntimeError("Expected seven durable revisions per order")
                readings.append(dict(orders=n, revisions=revisions, live_bytes=live, peak_bytes=peak,
                                     db_bytes=page * pages, wal_bytes=size(Path(str(path) + "-wal")),
                                     event_bytes=payload))
    tracemalloc.stop()
    return dict(checkpoints=readings, closed_db_bytes=size(path), page_bytes=page)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=32)
    parser.add_argument("--orders", type=int, default=120)
    args = parser.parse_args()
    if args.runs < 2 or args.orders < 20:
        parser.error("Use at least two timing runs and 20 orders.")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        output = dict(python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
                      system=platform.system(), machine=platform.machine(), model=VERSION,
                      seed=SEED, runs=args.runs, orders=args.orders,
                      observation=observation_cost(args.runs), paired=paired_cost(args.runs),
                      controller=desk_cost(root / "timing.sqlite3", args.runs),
                      growth=growth(root / "growth.sqlite3", args.orders))
    print(json.dumps(output, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
