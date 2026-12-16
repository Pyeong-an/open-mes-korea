"""Offline Factory Lab measurements. Run the same script with each checkout."""

from collections import deque
from hashlib import sha256
from http.client import HTTPConnection
import json
from statistics import median
import sys
from time import perf_counter

from plant import Plant, presets
from server import Handler, Lab
from test_lab import serve
from vision import inspect_piece


def retained_bytes(root):
    """Reachable Python containers and scalars, counting shared values once."""
    seen = set()

    def visit(value):
        if id(value) in seen:
            return 0
        seen.add(id(value))
        size = sys.getsizeof(value)
        if isinstance(value, dict):
            size += sum(visit(k) + visit(v) for k, v in value.items())
        if isinstance(value, (list, tuple, deque)):
            size += sum(map(visit, value))
        return size

    return visit(root)


def run_plant(slow_press):
    cfg = presets()[0]
    cfg["target"] = 1000 if slow_press else 10000
    if slow_press:
        cfg["stations"][1]["cycle"] = 150
    for material in cfg["materials"]:
        material["stock"] = 30000
    plant = Plant(cfg)
    start = perf_counter()
    if hasattr(plant, "advance"):
        plant.advance(1000000)
    else:  # Pre-optimization checkout
        while plant.status == "running":
            plant.step()
    ms = (perf_counter() - start) * 1000
    if plant.status != "completed":
        raise ValueError("Incomplete benchmark order")
    fingerprint = sha256(json.dumps(plant.snapshot(), sort_keys=True).encode()).hexdigest()
    return ms, fingerprint


def state_bytes(lab):
    with serve(Handler, lab=lab) as port:
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            path = f'/api/state?run={lab.run_id}&after={lab.frame["tick"] - 1}'
            conn.request("GET", path, headers={"Accept-Encoding": "gzip"})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError(f"Unexpected HTTP {response.status}")
            return len(response.read())
        finally:
            conn.close()


def main():
    results = {}
    for slow_press, key in ((False, "washer_10000"), (True, "press_150s_1000")):
        timings, digests = zip(*(run_plant(slow_press) for _ in range(5)))
        if len(set(digests)) != 1:
            raise ValueError("Non-reproducible result")
        results[key] = dict(median_ms=round(median(timings), 2), sha256=digests[0])
    lab = Lab()
    for _ in range(120):
        lab.step()
    results["state_body_bytes_tick_121"] = state_bytes(lab)
    for _ in range(879):
        lab.step()
    results["history_600_bytes"] = retained_bytes(lab.history)
    inspect_piece(1)  # Warm up the synthetic classifier.
    lab.control(dict(action="start_order", run_id=lab.run_id))
    while not lab.paused:
        lab.step()
    results["history_and_pieces_bytes"] = retained_bytes([lab.history, lab.order.pieces])
    results["csv_sha256"] = sha256(lab.export().replace(lab.run_id.encode(), b"R")).hexdigest()
    results["scores_sha256"] = sha256(bytes(lab.order.snapshot()["scores"])).hexdigest()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
