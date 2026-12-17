"""Audit disk writes, retained frames, replay allocations and portable startup."""
import argparse
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import statistics
from tempfile import TemporaryDirectory
from time import perf_counter
import tracemalloc
from urllib.request import build_opener, ProxyHandler

from journal import Journal
from maintenance import Desk
from maintenance_store import MaintenanceStore
from plant import presets
from server import Lab
from test_twin import decide, design, history
from trial import END
import twin


def audit(directory):
    with closing(Journal(directory / "test.db")) as journal, closing(MaintenanceStore(journal)) as store:
        lab = Lab(journal=journal)
        lab.control(dict(action="start_order", run_id=lab.run_id))
        while not lab.paused:
            lab.step()
        desk = Desk(store)
        decide(desk, "start", mode="guide")
        decide(desk, "advance", seconds=END)
        decide(desk, "ack")
        decide(desk, "approve")
        decide(desk, "advance", seconds=END)
        studio = lab.studio
        cfg = presets()[1]
        specs = [dict(cfg["stations"][0], id=f"s{k}", x=k % 10, y=k // 10, facing=k % 4 * 90)
                 for k in range(12)]
        design(studio, "start", config=dict(cfg, stations=specs, target=300,
               ops=dict(parallel={s["id"]: 4 for s in specs})))
        design(studio, "advance", seconds=500)

        def storage():
            return dict(bytes=sum(f.stat().st_size for f in directory.iterdir()),
                        changes=journal.db.total_changes)
        checks = dict(vision=lambda: history(lab),
                      maintenance=lambda: twin._maintenance(desk, desk.exp.run_id),
                      studio=lambda: twin._studio(studio, studio.run_id))
        result = {"before": storage()}
        for source, read in checks.items():
            tracemalloc.start()
            try:
                data = read()
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
            result[source] = dict(frames=len(data["frames"]), peak_bytes=peak,
                                  json_bytes=len(body), gzip_bytes=len(gzip.compress(body, 1)))
        assert [result[key]["frames"] for key in checks] == [410, 211, 175]
        result["after"] = storage()
        assert result["before"] == result["after"]
        return result


def startup(full, lite, repeat):
    from verify_twin_browser import serve
    http = build_opener(ProxyHandler({}))
    samples = {}
    for i in range(repeat + 1):
        for entry in ((full, lite) if i % 2 else (lite, full)):
            active = entry == full
            start = perf_counter()
            with serve(entry) as base:
                with http.open(base + "/maintenance", timeout=10) as response:
                    html = response.read()
                elapsed = (perf_counter() - start) * 1000
                assert (b"/twin.js" in html) == active
                if i:
                    samples.setdefault(entry, []).append(round(elapsed, 2))
    return {("full" if k == full else "lite"):
            dict(size_bytes=k.stat().st_size, sha256=hashlib.sha256(k.read_bytes()).hexdigest(),
                 median_ms=statistics.median(v), raw_ms=v) for k, v in samples.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", type=Path)
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--repeat", type=int, default=7)
    args = parser.parse_args()
    if bool(args.full) != bool(args.lite) or args.repeat < 1:
        parser.error("Supply both packages and a positive repetition count.")
    with TemporaryDirectory() as folder:
        report = dict(history=audit(Path(folder)))
    if args.full:
        report["startup"] = startup(args.full, args.lite, args.repeat)
    print(json.dumps(report, indent=2))
