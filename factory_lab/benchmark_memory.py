"""Compare in-process allocations and outputs with a trusted Factory Lab checkout."""

import argparse
import gc
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns
import tracemalloc


def post(studio, path, body, compressed=True):
    """Exercise the real handler including parsing, validation and encoding, without sockets."""
    from email.message import Message
    from types import SimpleNamespace
    from server import Handler
    req = Handler.__new__(Handler)
    req.path = path
    req.server = SimpleNamespace(server_port=8765, studio=studio)
    req.headers = Message()
    req.headers["Host"] = "127.0.0.1:8765"
    req.headers["Content-Type"] = "application/json"
    req.headers["Content-Length"] = str(len(body))
    if compressed:
        req.headers["Accept-Encoding"] = "gzip"
    req.rfile = io.BytesIO(body)
    req.wfile = io.BytesIO()
    req.request_version = "HTTP/1.1"
    req.command = "POST"
    req.requestline = "POST " + path + " HTTP/1.1"
    req.do_POST()
    return req.wfile.getvalue()


def decode(reply):
    headers, body = reply.split(b"\r\n\r\n", 1)
    if b" 200 " not in headers or f"Content-Length: {len(body)}".encode() not in headers:
        raise ValueError(headers[:200])
    return gzip.decompress(body) if b"Content-Encoding: gzip" in headers else body


def csv_sample():
    from replay import FIELDS
    rows = [",".join(FIELDS)]
    for n in range(6000):
        tag = n // 2
        rows.append(f"PO-{tag // 50:03d},와셔,1,WS-{tag % 10:02d},"
                    f"{'Exit' if n % 2 else 'Entry'},run,"
                    f"2025-01-07 08:{n // 600:02d}:{n // 10 % 60:02d}.{n % 10}+09,T{tag:05d}")
    return "\n".join(rows)


def measure(folder, runs):
    sys.path.insert(0, str(folder))
    results = {}
    gc.collect()
    tracemalloc.start()
    import server
    gc.collect()
    results["server_import"] = dict(zip(("live", "peak"), tracemalloc.get_traced_memory()))
    tracemalloc.stop()
    from engine import Factory, _profile
    from journal import Journal
    from plant import Plant, presets
    import replay
    from statistics import median

    def check(name, fn, verify, prepare=None):
        # Separate memory and timing runs: allocation tracing distorts CPU results.
        if prepare:
            prepare()
        gc.collect()
        tracemalloc.start()
        output = fn()
        peak = tracemalloc.get_traced_memory()[1]
        gc.collect()
        live = tracemalloc.get_traced_memory()[0]
        tracemalloc.stop()
        digest = hashlib.sha256(verify(output)).hexdigest()
        del output
        times = []
        for _ in range(runs):
            if prepare:
                prepare()
            gc.collect()
            start = perf_counter_ns()
            output = fn()
            times.append(perf_counter_ns() - start)
            del output
        results[name] = dict(live=live, peak=peak, ms=round(median(times) / 1e6, 4), sha256=digest)

    check("sensor_profiles", lambda: Factory().monitors,
          lambda models: json.dumps([m.model.limit for m in models.values()]).encode(),
          _profile.cache_clear)
    lab = server.Lab()
    lab.run_id = "0" * 32
    lab.export()

    def history():
        line = server.Lab()
        line.run_id = lab.run_id
        for _ in range(599):
            line.step()
        return line

    check("line_600", history, lambda line: line.export())
    lab = history()
    check("sensor_csv", lab.export, bytes)

    cfg = dict(presets()[0], target=10000, defect_pct=30, ops=dict(parallel={"s2": 3, "s3": 2}))
    for row in cfg["materials"]:
        row["stock"] = 30000

    def produce():
        plant = Plant(cfg)
        plant.advance(1_000_000)
        return plant

    def canonical(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()

    check("parallel_10000", produce, lambda p: canonical([p.snapshot(), p.lot_report()]))
    # Stress an uncoalesced log, then a normally persisted series of receipts.
    # SQLite setup and disk I/O are outside both measurements.
    journal = Journal(":memory:")
    try:
        session = server.Studio(journal=journal)
        session.control(dict(action="start", config=cfg, rev=session.rev))
        session.control(dict(action="advance", seconds=3000, rev=session.rev))
        with journal.db as db:
            db.execute("DELETE FROM commands WHERE action='advance'")
            db.executemany("INSERT INTO commands(action,data) VALUES('advance',?)",
                           (('{"seconds":1}',) for _ in range(3000)))
        check("restore_3000", lambda: server.Studio(journal=journal),
              lambda saved: canonical(saved.plant.snapshot()))
        session.control(dict(action="edit", rev=session.rev))
        session.control(dict(action="start", config=cfg, rev=session.rev))
        for i in range(3000):
            session.control(dict(action="receive", rev=session.rev, index=0, qty=1 + i // 20 % 3))
        check("restore_receipts_3000", lambda: server.Studio(journal=journal),
              lambda saved: canonical([saved.plant.snapshot(), saved.plant.lot_report()]))
    finally:
        journal.close()

    studio = server.Studio()
    studio.plant = Plant(dict(cfg, ops=dict(pickup=1)))
    studio.plant.advance(1_000_000)
    if studio.plant.shipped != 10000:
        raise RuntimeError("Shipment example incomplete")
    trace_body = json.dumps(dict(action="trace", rev=studio.rev)).encode()
    csv_text = csv_sample()
    log_body = json.dumps(dict(action="parse", csv=csv_text), ensure_ascii=False).encode()
    for path, body in (("/api/replay", b'{"action":"sample"}'), ("/api/studio", trace_body)):
        decode(post(studio, path, body))
    check("parse_6000", lambda: replay.parse(csv_text), canonical)
    check("replay_http_6000", lambda: post(studio, "/api/replay", log_body), decode)
    check("trace_http_10000", lambda: post(studio, "/api/studio", trace_body), decode)
    cfg = dict(cfg, defect_pct=0, ops={})
    cfg["materials"][0].update(stock=0, per_unit=1)
    studio.plant = Plant(cfg)
    for _ in range(10000):
        studio.plant.receive(0, 1)
    studio.plant.advance(1_000_000)
    if studio.plant.shipped != 10000:
        raise RuntimeError("Receipt example incomplete")
    check("lots_http_10000", lambda: post(studio, "/api/studio", trace_body), decode)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Trusted earlier factory_lab folder or .pyz")
    parser.add_argument("--candidate", type=Path, default=Path(__file__).parent,
                        help="Trusted factory_lab folder or .pyz to measure")
    parser.add_argument("--runs", type=int, default=7)
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("Use at least one run")
    if args.child:
        print(json.dumps(measure(args.child.resolve(), args.runs)))
        return

    def collect(path):
        if not (path / "server.py").is_file() and not (path.suffix == ".pyz" and path.is_file()):
            parser.error(f"Missing Factory Lab server in {path}")
        return json.loads(subprocess.check_output([
            sys.executable, "-I", "-S", "-B", "-X", "utf8", __file__,
            "--child", str(path.resolve()), "--runs", str(args.runs)]))

    before = collect(args.baseline) if args.baseline else None
    current = collect(args.candidate)
    if before:
        for key, row in current.items():
            old = before[key]
            if old.get("sha256") != row.get("sha256"):
                raise SystemExit(f"Different output for {key}")
            row.update(("before_" + k, v) for k, v in old.items() if k != "sha256")
    print(json.dumps(dict(python=sys.version.split()[0], runs=args.runs, results=current), indent=2))


if __name__ == "__main__":
    main()
