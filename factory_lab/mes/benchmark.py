"""Compare two local release images. No service, network, database or host mount."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import median
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def docker(*args, source=None):
    result = subprocess.run(["docker", *args], input=source, capture_output=True, timeout=240)
    if result.returncode:
        raise SystemExit((result.stderr + result.stdout).decode("utf-8", "replace")[:2400])
    return result.stdout.decode("utf-8")


def run(image_id, source, options, stamp):
    command = [
        "run", "--rm", "--pull", "never", "--network", "none", "--entrypoint", "sh", "-i",
        "-e", "DATABASE_URL=ecto://unused:unused@127.0.0.1:1/unused",
        "-e", "SECRET_KEY_BASE=" + "benchmark-only-" * 6,
        "-e", "LAB_BENCH_CLOCK=" + stamp,
        "-e", f"LAB_BENCH_REPEATS={options.repeats}",
        "-e", f"LAB_BENCH_PASSES={options.passes}",
        "-e", f"LAB_BENCH_FRAMES={options.frames}",
        image_id, "-ec", 'exec bin/open_mes eval "$(cat)"',
    ]
    data = docker(*command, source=source)
    for line in data.splitlines():
        if line.startswith("BENCHMARK="):
            return json.loads(line.split("=", 1)[1])
    raise SystemExit("Missing result: " + data[:1000])


def summarize(runs):
    first = runs[0]
    out = {k: first[k] for k in ("otp", "elixir", "schedulers", "frame_bytes", "rows",
                                 "trace_bytes", "passes", "gzip_bytes")}
    for stage in ("ready", "after_gc"):
        out[stage] = {key: median(r[stage][key] for r in runs) for key in first[stage]}
    for label in ("validate", "trace"):
        samples = [s[label] for r in runs for s in r["results"]]
        signatures = {s["signature"] for s in samples}
        if len(signatures) != 1:
            raise SystemExit(f"Non-deterministic {label} results")
        out[label] = dict(samples=len(samples), sha256=signatures.pop(),
                          median_us=median(s["us"] for s in samples),
                          median_reductions=median(s["reductions"] for s in samples),
                          median_erts_bytes=median(s["memory"]["total"] for s in samples),
                          max_sampled_erts_bytes=max(s["memory"]["total"] for s in samples))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs=2, metavar="IMAGE", help="Local baseline and candidate image tags")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--frames", type=int, default=600)
    parser.add_argument("--passes", type=int, default=200)
    parser.add_argument("--save", help="optional raw result filename in the current directory")
    options = parser.parse_args()
    if min(options.rounds, options.repeats, options.frames, options.passes) < 1:
        parser.error("Counts must be positive")
    if options.save and (Path(options.save).name != options.save or not options.save.endswith(".json")):
        parser.error("Use a JSON basename for --save")
    source = (HERE / "benchmark.exs").read_bytes()
    raw = {}
    for image in options.images:
        if image.startswith("-") or image in raw:
            parser.error("Use two distinct local image tags")
        ident, size = docker("image", "inspect", "--format", "{{.Id}} {{.Size}}", image).split()
        raw[image] = dict(id=ident, image_bytes=int(size), rounds=[])
    stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    for turn in range(options.rounds):
        for image in options.images[::1 if turn % 2 == 0 else -1]:
            row = raw[image]
            print(f"round {turn+1}/{options.rounds}: {image}", file=sys.stderr, flush=True)
            row["rounds"].append(run(row["id"], source, options, stamp))
    results = {name: dict(id=r["id"], image_bytes=r["image_bytes"], **summarize(r["rounds"]))
               for name, r in raw.items()}
    for label in ("validate", "trace"):
        if len({r[label]["sha256"] for r in results.values()}) != 1:
            raise SystemExit(f"Different {label} output")
    print(json.dumps(results, indent=2))
    if options.save:
        Path(options.save).write_text(json.dumps(dict(utc=stamp, summary=results, raw=raw), indent=2),
                                         encoding="utf-8")


if __name__ == "__main__":
    main()
