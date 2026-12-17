"""Pair a trusted previous factory_lab checkout with this local alert and camera code."""

import argparse
import gc
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import random
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tracemalloc
import zlib

import alerts
import vision


def previous(folder, name):
    module_name = "baseline_" + name
    spec = spec_from_file_location(module_name, folder / (name + ".py"))
    module = sys.modules[module_name] = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def paired(before, after, runs):
    calls = (before, after)
    times = [[], []]
    for n in range(runs):
        for index in ((1, 0) if n % 2 else (0, 1)):
            start = perf_counter_ns()
            calls[index]()
            times[index].append((perf_counter_ns() - start) / 1e6)
    result = {}
    for key, fn, samples in zip(("before", "after"), calls, times):
        gc.collect()
        tracemalloc.start()
        try:
            value = fn()
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        result[key] = dict(median_ms=round(median(samples), 4), peak_bytes=peak, ms=samples)
        if isinstance(value, int):
            result[key]["png_bytes"] = value
    return result


def camera(baseline):
    # Exclude frame generation and inference from the PNG timing.
    pairs = []
    digest = sha256()
    for i in range(1, 104):
        frame = baseline.render_washer(f"line/{i}", i in (17, 52, 88))
        decision = baseline.classify(frame)
        if vision.classify(frame) != decision:
            raise AssertionError("Camera decision changed")
        pairs.append((frame, decision["box"]))
        rows = []
        for module in (baseline, vision):
            image = module._thumbnail(*pairs[-1])
            offset = len(module._PNG_START)
            length = int.from_bytes(image[offset:offset + 4], "big")
            rows.append(zlib.decompress(image[offset + 8:offset + 8 + length]))
        if rows[0] != rows[1]:
            raise AssertionError("Thumbnail pixels changed")
        digest.update(rows[0])

    def batch(func):
        return sum(len(func(*pair)) for pair in pairs)

    def viewed(module, adaptive):
        # Request every preview, including the first one before viewer detection.
        total = 0
        for i in range(1, 104):
            if adaptive and i == 1:
                piece = module.inspect_piece(i, binary=True, preview=False)
                image = module.inspection_image(piece)
            else:
                image = module.inspect_piece(i, binary=True)["image"]
            total += len(image)
        return total

    return dict(frames=len(pairs), scanlines_sha256=digest.hexdigest(),
                viewed=paired(lambda: viewed(baseline, False), lambda: viewed(vision, True), 7),
                **paired(lambda: batch(baseline._thumbnail), lambda: batch(vision._thumbnail), 9))


def csv_report(folder, baseline):
    data, checks = folder / "sensors.csv", folder / "maintenance.csv"
    header = "status,noise,tick,run_id,running,equipment_id,injected_fault\n"
    labels = "run_id,equipment_id,start_tick,end_tick,label\n"
    rng = random.Random(12)
    for _ in range(80):
        data.write_text(header + "".join(
            f"{rng.choice(('warning','normal','critical'))},unused,{t},r,{rng.randrange(2)},id{i},{rng.randrange(2)}\n"
            for t in range(1, 101) for i in range(4) if rng.random() > .08), encoding="utf-8")
        checks.write_text(labels + "".join(
            f"r,id{i},{t},{t+8},{rng.choice(('normal','fault','repair','unverified'))}\n"
            for t in range(1, 110, 10) for i in range(3)), encoding="utf-8")
        for source in (checks, None):
            lookback = rng.randrange(20)
            if alerts.evaluate(data, source, lookback) != baseline.evaluate(data, source, lookback):
                raise AssertionError("Alarm totals changed")

    checks.write_text(labels + "".join(f"r,id{i},1,4900,normal\nr,id{i},4901,5000,fault\n"
                                       for i in range(4)), encoding="utf-8")
    data.write_text(header + "".join(
        f"{'warning' if t % 100 == 2 else 'normal'},unused,{t},r,1,id{i},{int(t > 4900)}\n"
        for t in range(1, 5001) for i in range(4)), encoding="utf-8")
    result = dict(rows=20000, differential_checks=160)
    for key, source in (("external", checks), ("embedded", None)):
        if baseline.evaluate(data, source, 3) != alerts.evaluate(data, source, 3):
            raise AssertionError("Alarm totals changed")
        result[key] = paired(lambda: baseline.evaluate(data, source, 3),
                             lambda: alerts.evaluate(data, source, 3), 5)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path, help="Trusted earlier factory_lab directory")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        print(json.dumps(dict(alerts=csv_report(Path(folder), previous(args.baseline, "alerts")),
                              camera=camera(previous(args.baseline, "vision"))), indent=2))
