"""Measure isolated, non-networked HTTP, database and device work on trusted sources."""
import argparse
from contextlib import closing
import gc
import io
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns
import tracemalloc
from types import SimpleNamespace


def measure(work, n, rounds):
    work()
    gc.collect()
    tracemalloc.start()
    try:
        work()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    times = []
    for _ in range(rounds):
        gc.collect()
        start = perf_counter_ns()
        for _ in range(n):
            work()
        times.append((perf_counter_ns() - start) / n / 1000)
    return dict(median_us=round(median(times), 2), peak_bytes=peak, batch=n)


def run(root, rounds):
    sys.path.insert(0, str(root.resolve()))
    from journal import Journal
    from maintenance_store import MaintenanceStore
    from server import Handler, Lab, SAMPLES
    from telemetry import measurements

    lab = Lab()
    for _ in range(599):
        lab.step()
    lab.run_id = "a" * 32
    lab.paused = True
    h = Handler.__new__(Handler)
    h.server = SimpleNamespace(lab=lab)
    h.headers = {}
    h.request_version = "HTTP/1.1"
    h.command = "GET"
    h.requestline = "GET /api/state HTTP/1.1"

    def poll():
        h.wfile = io.BytesIO()
        h.state("device=1")
        return h.wfile.getvalue().split(b"\r\n\r\n", 1)[1]

    body = poll()
    state = json.loads(body)
    assert state["tick"] == 600 and state["run_id"] == lab.run_id
    assert state["paused"] and state["produced"] == lab.frame["produced"]
    for row, expect in zip(state["stations"], lab.frame["stations"], strict=True):
        assert all(row[k] == expect[k] for k in (*SAMPLES, "id", "running"))
    results = dict(rounds=rounds, device_bytes=len(body), device=measure(poll, 50, rounds))
    results["measurements"] = measure(lambda: measurements(lab.frame, lab.run_id), 500, rounds)
    with closing(Journal(":memory:")) as journal, closing(MaintenanceStore(journal)) as store:
        order = Lab(journal=journal)
        order.control(dict(action="start_order", run_id=order.run_id))
        for _ in range(399):
            order.step()
        assert len(order.order.pieces) > 95
        results["checkpoint"] = measure(order.checkpoint, 50, rounds)
        assert Lab(journal=journal).order.snapshot() == order.order.snapshot()
        # Model an existing installation before the first status read. No network.
        with journal.db as db:
            db.executemany("INSERT INTO outbox(run,tick,body,delayed) VALUES (?,?,?,?)",
                           ((lab.run_id, t, b"{}", int(t == 1)) for t in range(1, 10001)))
            db.executemany("INSERT INTO maintenance_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                           ((i, lab.run_id, "PRESS-02", 1, str(i), 1, i, "open", b"{}", "accepted")
                            for i in range(1, 10001)))
        assert journal.counters(lab.run_id)["pending"] == 9999 * 15
        assert store.status()["accepted"] == 10000
        results["telemetry_status"] = measure(lambda: journal.counters(lab.run_id), 50, rounds)
        results["maintenance_status"] = measure(store.status, 50, rounds)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--rounds", type=int, default=9)
    args = parser.parse_args()
    print(json.dumps(run(args.lab, args.rounds), indent=2))
