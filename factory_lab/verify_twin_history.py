"""Measure /api/twin through the HTTP handler, excluding socket I/O and test setup."""
import argparse
from contextlib import closing
from email.message import Message
import gc
import gzip
import io
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns
import tracemalloc
from types import SimpleNamespace


def request(handler, server, path, compressed=True):
    req = handler.__new__(handler)
    req.path, req.server = path, server
    req.headers = Message()
    req.headers["Host"] = "127.0.0.1:8765"
    if compressed:
        req.headers["Accept-Encoding"] = "gzip"
    req.wfile = io.BytesIO()
    req.request_version = "HTTP/1.1"
    req.command = "GET"
    req.requestline = "GET " + path + " HTTP/1.1"
    req.do_GET()
    return req.wfile.getvalue()


def measure(read, runs):
    reply = read()
    headers, body = reply.split(b"\r\n\r\n", 1)
    assert b" 200 " in headers and f"Content-Length: {len(body)}".encode() in headers
    assert b"Content-Encoding: gzip" in headers
    raw = gzip.decompress(body)
    size = len(json.loads(raw)["frames"])
    # Allocation tracing changes timing, so run it independently.
    gc.collect()
    tracemalloc.start()
    try:
        read()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    times = []
    for _ in range(runs):
        gc.collect()
        start = perf_counter_ns()
        read()
        times.append((perf_counter_ns() - start) / 1e6)
    return dict(frames=size, peak_bytes=peak, json_bytes=len(raw), gzip_bytes=len(body),
                median_ms=round(median(times), 3))


def survey(root, runs, compact):
    sys.path.insert(0, str(root.resolve()))
    from maintenance import Desk
    from maintenance_store import MaintenanceStore
    from plant import presets
    from server import Handler, Lab
    from test_twin import decide, design
    from trial import END

    lab = Lab()
    lab.control(dict(action="start_order", run_id=lab.run_id))
    while not lab.paused:
        lab.step()
    with closing(MaintenanceStore()) as store:
        desk = Desk(store)
        decide(desk, "start", mode="guide")
        decide(desk, "advance", seconds=END)
        decide(desk, "ack")
        decide(desk, "approve")
        decide(desk, "advance", seconds=END)
        studio = lab.studio
        cfg = presets()[1]
        stations = [dict(cfg["stations"][0], id=f"s{k}", x=k % 10, y=k // 10, facing=k % 4 * 90)
                    for k in range(12)]
        design(studio, "start", config=dict(cfg, stations=stations, target=300,
               ops=dict(parallel={s["id"]: 4 for s in stations})))
        design(studio, "advance", seconds=500)
        server = SimpleNamespace(server_port=8765, lab=lab, desk=desk, studio=studio)
        fixed = Lab()
        for _ in range(599):
            fixed.step()
        track = fixed.motion
        assert len(track) == 600
        # The original deque owns a separate bytes object per row. A packed
        # array stores every value in its own backing allocation.
        memory = sys.getsizeof(track)
        if not hasattr(track, "itemsize"):
            memory += sum(map(sys.getsizeof, track))
        report = dict(runs=runs, compact=compact, motion_container_bytes=memory)
        for name, obj, count in (("vision", lab, 410), ("maintenance", desk.exp, 211), ("studio", studio, 175)):
            path = f"/api/twin?source={name}&run={obj.run_id}" + ("&compact=1" if compact else "")
            report[name] = measure(lambda: request(Handler, server, path), runs)
            assert report[name]["frames"] == count
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=Path(__file__).resolve().parent,
                        help="Trusted factory_lab source directory (e.g. the previous revision)")
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--compact", action="store_true", help="Measure the reduced 3D viewer response")
    args = parser.parse_args()
    if args.runs <= 0:
        parser.error("--runs must be positive")
    print(json.dumps(survey(args.lab, args.runs, args.compact), indent=2))
