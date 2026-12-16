"""Offline XJTU-SY experiment. See PREDICTION.md for data provenance and limitations."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from statistics import fmean
from zipfile import ZipFile

import numpy as np


SOURCE = "https://biaowang.tech/xjtu-sy-bearing-datasets/"
MIRROR = ("https://huggingface.co/datasets/DavidNguyen/XJTU-SY_Bearing_Datasets/"
          "resolve/274226336036cd8deb2c40b4ba323af2d11a7290/XJTU-SY_Bearing_Datasets.zip")
SHA256 = "3cc815649a315ac7da202980c489f33db44ca2db0317bbe3bcb9dcf415375e10"
SIZE = 5_447_931_446
CONDITIONS = ("35Hz12kN", "37.5Hz11kN", "40Hz10kN")
LENGTHS = ((123, 161, 158, 122, 52), (491, 161, 533, 42, 339), (2538, 2496, 371, 1515, 114))
HISTORY = 10
K = 5
MIN_LEAD, MAX_LEAD = 5, 20  # minutes to experiment end, not the simulated factory horizon


def inventory():
    for i, condition in enumerate(CONDITIONS):
        for j, count in enumerate(LENGTHS[i]):
            key = f"Bearing{i + 1}_{j + 1}"
            prefix = f"XJTU-SY_Bearing_Datasets/{condition}/{key}/"
            yield key, [f"{prefix}{n}.csv" for n in range(1, count + 1)]


def verify(path):
    if path.stat().st_size != SIZE:
        raise ValueError("XJTU-SY archive length mismatch")
    digest = sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != SHA256:
        raise ValueError("XJTU-SY archive SHA-256 mismatch")
    with ZipFile(path) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(".csv")]
        if sorted(names) != sorted(n for _, files in inventory() for n in files):
            raise ValueError("Unexpected CSV inventory")


def snapshot(data):
    stream = BytesIO(data)
    if stream.readline().strip() != b"Horizontal_vibration_signals,Vertical_vibration_signals":
        raise ValueError("Unexpected vibration channels")
    signal = np.loadtxt(stream, delimiter=",")
    if signal.shape != (32768, 2) or not np.isfinite(signal).all():
        raise ValueError("Invalid vibration signal")
    return np.sqrt(np.mean(signal * signal, axis=0))


def read_run(job):
    path, key, names = job
    with ZipFile(path) as archive:
        return key, np.array([snapshot(archive.read(name)) for name in names])


def read_runs(path, workers):
    verify(path)
    jobs = [(path, key, names) for key, names in inventory()]
    if workers == 1:
        return dict(map(read_run, jobs))
    # Heaviest bearings first to reduce waiting. Restore canonical order for ties.
    jobs.sort(key=lambda job: -len(job[2]))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return dict(sorted(pool.map(read_run, jobs)))


def features(rms):
    """One causal vector per snapshot, starting at snapshot ten."""
    if len(rms) < HISTORY or not np.isfinite(rms).all() or np.any(rms <= 0):
        raise ValueError("Expected positive RMS after ten snapshots")
    ratio = np.log(rms / np.median(rms[:HISTORY], axis=0))
    history = np.lib.stride_tricks.sliding_window_view(ratio, HISTORY, axis=0)
    now = np.median(history[:, :, 5:], axis=2)
    past = np.median(history[:, :, :5], axis=2)
    return np.column_stack([now, now - past])


def training_keys(keys, target, by_condition):
    """Use no rows from the held-out bearing or the entire operating condition."""
    if by_condition:
        return [k for k in keys if k.split("_")[0] != target.split("_")[0]]
    return [k for k in keys if k != target]


def neighbors(training, queries):
    """One vote per training bearing, regardless of lifetime. Rows are scored independently."""
    if len(training) < K:
        raise ValueError("Fewer training runs than neighbors")
    distances, labels = [], []
    for run in training:
        # Limit intermediate arrays for long trajectories.
        nearest, residual = [], []
        for start in range(0, len(queries), 64):
            block = queries[start:start + 64]
            d = (block[:, None, 0] - run[:, 0]) ** 2
            for j in range(1, run.shape[1]):
                d += (block[:, None, j] - run[:, j]) ** 2
            index = d.argmin(axis=1)
            nearest.extend(d[np.arange(len(block)), index])
            # Training trajectories omit their terminal snapshot. Last label is 1 min.
            residual.extend(len(run) - index)
        distances.append(nearest)
        labels.append(residual)
    order = np.argsort(distances, axis=0, kind="stable")[:K]
    return np.sort(np.take_along_axis(np.asarray(labels), order, axis=0), axis=0)


def alarm(high):
    """Two consecutive high samples required. Count new episodes only."""
    active = False
    first = []
    for index, value in enumerate(high):
        if value and not active and index and high[index - 1]:
            first.append(len(high) - index)
            active = True
        if not value:
            active = False
    return dict(timely=next((int(t) for t in first if MIN_LEAD <= t <= MAX_LEAD), None),
                early=sum(t > MAX_LEAD for t in first), late=sum(t < MIN_LEAD for t in first),
                episodes=len(first))


def score(training, target):
    votes = neighbors(training, target)
    estimate = votes[K // 2]
    # The lifetime-only comparator sees elapsed minutes. The sensor model does not.
    duration = np.median([len(run) + HISTORY for run in training])
    baseline = np.maximum(0, duration - np.arange(HISTORY, HISTORY + len(target)))
    remaining = np.arange(len(target), 0, -1)
    return dict(
        samples=len(target),
        mae=float(np.abs(estimate - remaining).mean()),
        baseline_mae=float(np.abs(baseline - remaining).mean()),
        covered=float(((votes[0] <= remaining) & (remaining <= votes[-1])).mean()),
        width=float(np.mean(votes[-1] - votes[0])),
        knn=alarm(estimate <= MAX_LEAD),
        rms_double=alarm(target[:, :2].max(axis=1) >= np.log(2)),
    )


def summarize(rows):
    def alarms(method):
        alarms = [r[method] for r in rows]
        return dict(hits=sum(a["timely"] is not None for a in alarms),
                    episodes=sum(a["episodes"] for a in alarms),
                    early=sum(a["early"] for a in alarms), late=sum(a["late"] for a in alarms))

    return dict(runs=len(rows), samples=sum(r["samples"] for r in rows),
                **{k: round(fmean(r[k] for r in rows), 4)
                   for k in ("mae", "baseline_mae", "covered", "width")},
                knn=alarms("knn"), rms_double=alarms("rms_double"))


def evaluation(data, by_condition):
    detail = {}
    for key, target in data.items():
        training = [data[k] for k in training_keys(data, key, by_condition)]
        detail[key] = score(training, target)
    conditions = {}
    for i in range(1, 4):
        rows = [row for k, row in detail.items() if k.startswith(f"Bearing{i}_")]
        conditions[CONDITIONS[i - 1]] = summarize(rows)
    report = summarize(list(detail.values()))
    for row in detail.values():
        for field in ("mae", "baseline_mae", "covered", "width"):
            row[field] = round(row[field], 4)
    return dict(summary=report, conditions=conditions, runs=detail)


def evaluate(runs):
    data = {k: features(v[:-1]) for k, v in runs.items()}
    return dict(source=SOURCE, mirror=MIRROR, sha256=SHA256,
                snapshots={k: len(v) for k, v in runs.items()},
                minutes_before_end=[MIN_LEAD, MAX_LEAD], warmup_snapshots=HISTORY,
                leave_bearing_out=evaluation(data, False), leave_condition_out=evaluation(data, True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Path to the pinned ZIP outside the checkout")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--output", type=Path)
    output.add_argument("--check", type=Path)
    args = parser.parse_args()
    if args.output and args.archive.resolve() == args.output.resolve():
        parser.error("Choose a separate report path")
    report = evaluate(read_runs(args.archive, args.workers))
    if args.check:
        if json.loads(args.check.read_text(encoding="utf-8")) != report:
            raise SystemExit("XJTU-SY results differ from reference")
        print(f"PASS {sum(report['snapshots'].values()):,} snapshots. All results match {args.check}")
    elif args.output:
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n",
                               encoding="utf-8", newline="\n")
    else:
        print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
