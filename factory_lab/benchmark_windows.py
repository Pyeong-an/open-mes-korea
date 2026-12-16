"""Measure only fresh Windows Factory Lab server processes over real HTTP."""

import argparse
import ctypes
import gzip
import hashlib
import http.client
import json
import re
import statistics
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYTHON = [sys.executable, "-B", "-X", "utf8"]


class Counters(ctypes.Structure):
    # PROCESS_MEMORY_COUNTERS_EX. PrivateUsage is the process commit size.
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize",
            "WorkingSetSize",
            "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage",
            "PagefileUsage",
            "PeakPagefileUsage",
            "PrivateUsage",
        )
    ]


if sys.platform != "win32":
    raise SystemExit("This benchmark needs Windows process counters. Use benchmark_memory.py on other platforms.")

query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
query.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
query.restype = wintypes.BOOL


def snapshot(process):
    time.sleep(0.06)  # Let the HTTP request thread close its socket and exit.
    info = Counters()
    info.cb = ctypes.sizeof(info)
    if process.poll() is not None:
        raise RuntimeError("server exited")
    if not query(int(process._handle), ctypes.byref(info), info.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return dict(
        WorkingSet64=info.WorkingSetSize,
        PeakWorkingSet64=info.PeakWorkingSetSize,
        PrivateMemorySize64=info.PrivateUsage,
    )


def request(port, path, payload=None, *, check_gzip=False):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        body = (
            None
            if payload is None
            else json.dumps(payload, ensure_ascii=False).encode()
        )
        conn.request(
            "GET" if payload is None else "POST",
            path,
            body,
            {"Accept-Encoding": "gzip", "Content-Type": "application/json"},
        )
        response = conn.getresponse()
        raw = response.read()
        compressed = response.getheader("Content-Encoding") == "gzip"
        data = gzip.decompress(raw) if compressed else raw
        if response.status != 200 or (check_gzip and not compressed):
            raise RuntimeError((path, response.status, compressed, data[:180]))
        return json.loads(data) if path.startswith("/api/") else data
    finally:
        conn.close()


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def measure(archive, csv_text):
    command = [*PYTHON, str(archive), "--ephemeral", "--port", "0"]
    with subprocess.Popen(
        command,
        cwd=archive.parent,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as proc:
        try:
            line = proc.stdout.readline().strip()
            match = re.fullmatch(r"Factory Lab http://127\.0\.0\.1:(\d+)", line)
            if not match:
                raise RuntimeError(line)
            port = int(match[1])
            stages = {"ready": snapshot(proc)}
            page = request(port, "/studio", check_gzip=True)
            assets = re.findall(rb'(?:href|src)="(/[\w./-]+\.(?:css|js))"', page)
            if not assets:
                raise RuntimeError("No assets on /studio")
            for src in assets:
                request(port, src.decode(), check_gzip=True)
            state = request(port, "/api/studio")
            stages["studio"] = snapshot(proc)
            cfg = dict(
                state["presets"][0], target=10000, defect_pct=30, ops={"pickup": 1}
            )
            for item in cfg["materials"]:
                item["stock"] = 30000
            state = request(
                port, "/api/studio", dict(action="start", rev=state["rev"], config=cfg)
            )
            advances = 0
            while state["plant"]["status"] == "running" and advances < 280:
                state = request(
                    port,
                    "/api/studio",
                    dict(action="advance", rev=state["rev"], seconds=3600),
                )
                advances += 1
            if state["plant"]["shipped"] != 10000:
                raise RuntimeError("10,000-unit experiment did not finish")
            stages["production"] = snapshot(proc)
            trace = request(
                port,
                "/api/studio",
                dict(action="trace", rev=state["rev"]),
                check_gzip=True,
            )
            if len(trace["trace"]["shipments"]) != 10000:
                raise RuntimeError("unexpected shipment count")
            stages["trace_10000"] = snapshot(proc)
            replay = request(
                port, "/api/replay", dict(action="parse", csv=csv_text), check_gzip=True
            )
            if len(replay["events"]) != 6000:
                raise RuntimeError("unexpected replay count")
            stages["replay_6000"] = snapshot(proc)
            proof = dict(
                assets=len(assets),
                advances=advances,
                tick=state["plant"]["tick"],
                trace_sha256=digest(trace),
                replay_sha256=digest(replay),
            )
            return stages, proof
        finally:
            # Only our own direct Popen child, never a PID obtained from the network.
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--baseline", type=Path, required=True, help="Trusted older factory_lab folder or .pyz")
    parser.add_argument("--candidate", type=Path, default=ROOT, help="Trusted factory_lab folder or .pyz")
    args = parser.parse_args()
    if not 1 <= args.runs <= 10:
        parser.error("Use 1 to 10 runs per build")
    sources = {"baseline": args.baseline.resolve(), "current": args.candidate.resolve()}
    from benchmark_memory import csv_sample

    csv_text = csv_sample()
    report = {
        "runs": args.runs,
        "python": sys.version,
        "archives": {},
        "bytes": {},
        "medians": {},
    }
    with tempfile.TemporaryDirectory(prefix="pyz-mem-") as scratch:
        apps = {}
        for name, source in sources.items():
            archive = Path(scratch) / f"{name}.pyz"
            if source.is_file() and source.suffix == ".pyz":
                archive.write_bytes(source.read_bytes())
            else:
                subprocess.run(
                    [*PYTHON, str(source / "build_lite.py"), "--output", str(archive)],
                    cwd=scratch,
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
            apps[name] = archive
            report["archives"][name] = hashlib.sha256(archive.read_bytes()).hexdigest()
            report["bytes"][name] = []
        for i in range(args.runs):
            for name in list(apps)[:: 1 if i % 2 == 0 else -1]:
                stages, proof = measure(apps[name], csv_text)
                if report.setdefault("verified", proof) != proof:
                    raise RuntimeError(("output mismatch", report["verified"], proof))
                report["bytes"][name].append(stages)
                print(f"{i + 1}/{args.runs} {name}", file=sys.stderr, flush=True)
        for name, rows in report["bytes"].items():
            report["medians"][name] = {
                stage: {
                    metric: statistics.median(row[stage][metric] for row in rows)
                    for metric in metrics
                }
                for stage, metrics in rows[0].items()
            }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
