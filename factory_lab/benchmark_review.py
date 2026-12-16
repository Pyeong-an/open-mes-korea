"""Compare policy replay, a live response and two on-site aggregations across source revisions."""

from contextlib import closing
import gc
import gzip
from itertools import accumulate
import json
from pathlib import Path
import random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tracemalloc
from unittest.mock import patch
from uuid import UUID

from benchmark_maintenance import digest, guide, observation_cost
from industrial import field_lead, maintenance_times
from journal import encode
from maintenance import Desk, compare
from maintenance_store import MaintenanceStore


def measure(fn, runs):
    expected = digest(fn())
    times = []
    for _ in range(runs):
        start = perf_counter_ns()
        result = fn()
        times.append(perf_counter_ns() - start)
        if digest(result) != expected:
            raise RuntimeError("Output changed across repetitions")
    gc.collect()
    tracemalloc.start()
    try:
        fn()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return dict(runs=runs, median_ns=median(times), peak_bytes=peak, sha256=expected)


def live():
    # Six prior orders saturate the 40-event window. Replay the same non-mutating
    # read as the UI, measuring JSON production separately from network latency.
    with closing(MaintenanceStore()) as store, patch("maintenance.uuid4", side_effect=(
            UUID(int=i) for i in range(1, 8))):
        desk = Desk(store)
        for _ in range(6):
            guide(desk)
        desk.control(dict(action="start", version=desk.version, mode="guide"))
        desk.control(dict(action="advance", version=desk.version, seconds=275))
        full = desk.load()
        if len(full["history"]) != 40:
            raise RuntimeError("Expected full history")
        try:
            desk.load(history=False)
        except TypeError:  # Older builds always sent history.
            read = desk.load
        else:
            def read():
                return desk.load(history=False)

        result = measure(lambda: encode(read()), 100)
        data = read()
        payload = encode(data).encode()
        data.pop("history", None)
        if data != {k: v for k, v in full.items() if k != "history"}:
            raise RuntimeError("Live state lost")
        return dict(result, json_bytes=len(payload), gzip_bytes=len(gzip.compress(payload, 1, mtime=0)),
                    live_sha256=digest(data), history_sha256=digest(full["history"]))


def local_files(root):
    sensors, stages = root / "samples.csv", root / "times.csv"
    with sensors.open("w", encoding="utf-8") as f:
        print(*field_lead.COLUMNS, sep=",", file=f)
        for tick in range(1, 4098):
            for k in range(24):
                print(f"run,{k},{tick},normal,ok,{int((k + tick) % 89 < 3)}", file=f)
    rng = random.Random(90)
    with stages.open("w", encoding="utf-8") as f:
        print(*maintenance_times.COLUMNS, sep=",", file=f)
        for _ in range(50_000):
            times = accumulate(rng.randrange(n) for n in (2000, 6500, 2500, 19000, 1000))
            print("approved", *times, sep=",", file=f)
    return dict(lead=measure(lambda: field_lead.evaluate(sensors, 3600, 300), 5),
                exact=measure(lambda: maintenance_times.evaluate(stages), 5),
                coarse=measure(lambda: maintenance_times.evaluate(stages, coarse=True), 5))


def benchmark():
    with TemporaryDirectory() as folder:
        return dict(observation=observation_cost(32), live=live(),
                    replay=measure(lambda: [compare(42, "guide", key) for key in
                                            ("reactive", "periodic", "level", "predictive")], 32),
                    **local_files(Path(folder)))


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
