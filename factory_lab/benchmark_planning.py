"""Measure completed planning, camera hashing and SQLite Studio workloads in isolation."""

import argparse
from contextlib import closing
import gc
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns
import tracemalloc


def measure(work, runs):
    """Warm once. Time and trace allocations separately, hashing outside both."""
    def digest(value):
        return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()

    expected = digest(work())
    times = []
    for _ in range(runs):
        gc.collect()
        start = perf_counter_ns()
        result = work()
        times.append(perf_counter_ns() - start)
        if digest(result) != expected:
            raise AssertionError("Results changed between timing runs")
        del result
    gc.collect()
    tracemalloc.start()
    try:
        result = work()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    if digest(result) != expected:
        raise AssertionError("Allocation tracing changed the output")
    return dict(median_ms=round(median(times) / 1e6, 4), peak_bytes=peak, sha256=expected)


def run(folder, runs):
    sys.path.insert(0, str(folder.resolve()))
    from journal import Journal, fingerprint
    from planner import execute
    from plant import Plant, presets
    from studio import Studio

    results = {"runs": runs}
    for quality in ("rework", "hold"):
        config = dict(presets()[0], target=5, ops=dict(quality=quality, success_pct=70))
        command = dict(action="compare", config=config, runs=200, seed=103, due=144)
        results[quality] = measure(lambda cmd=command: execute(cmd), runs)
    default = dict(action="compare", config=presets()[0], runs=1000, due=175)
    results["layout1000"] = measure(lambda: execute(default), runs)

    # Use the existing 100-washer design, including all 314 cycle-end samples.
    config = dict(presets()[0], target=100, ops=dict(camera=True, parallel={"s1": 4, "s2": 4}))
    for material in config["materials"]:
        material["stock"] = 1000
    plant = Plant(config)
    plant.advance(10000)
    assert plant.shipped == 100 and len(plant.ops.camera.samples) == 314
    results["fingerprint"] = measure(lambda: fingerprint(plant), runs)

    with closing(Journal(":memory:")) as journal:
        studio = Studio(journal=journal)
        config = dict(config, ops=dict(parallel={s["id"]: 4 for s in config["stations"]}))

        def advance():
            studio.control(dict(action="edit", rev=studio.rev))
            studio.control(dict(action="start", config=config, rev=studio.rev))
            for _ in range(50):
                studio.control(dict(action="advance", seconds=1, rev=studio.rev))
            return studio.snapshot()["plant"]

        results["studio"] = measure(advance, runs)
        restored = Studio(journal=journal)
        assert restored.plant.tick == 50
        assert restored.snapshot()["plant"] == studio.snapshot()["plant"]
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=Path(__file__).resolve().parent,
                        help="Trusted factory_lab source directory or full 3D .pyz")
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if not (args.lab / "plant.py").is_file() and not (args.lab.suffix == ".pyz" and args.lab.is_file()):
        parser.error("Supply a trusted source directory or full 3D .pyz")
    if args.runs < 1:
        parser.error("At least one timing run is required")
    print(json.dumps(run(args.lab, args.runs), indent=2))
