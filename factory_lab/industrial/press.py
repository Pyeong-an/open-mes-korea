"""Causal, cycle-indexed evaluation on anonymized cold-forming press force waveforms."""

import argparse
import csv
import hashlib
import json
import math
from collections import deque
from itertools import chain, repeat
from pathlib import Path
from statistics import fmean, median, pstdev

SOURCE = "https://github.com/EngineeringUnsupervisedPdM/EngUnsPdM"
REVISION = "92d9159c9f04f4e914ef5b4639cf20d58b42f5b1"
REPORT = Path(__file__).with_suffix(".json")
WIDTH, PROFILE, SMOOTH, FACTOR = 500, 60, 30, 6.5
LEAD, HORIZON = 26, 210
_INVALID_STRIKE = f"Each strike needs {WIDTH} finite readings"


class Profile:
    """Freeze the initial reference per segment. No failure or episode information."""

    def __init__(self):
        self.samples = []
        self.recent = deque(maxlen=SMOOTH)
        self.active = False
        self.limit = None

    def observe(self, vector):
        if self.limit is None:
            self.samples.append(vector)
            if len(self.samples) == PROFILE:
                near = [min(math.dist(x, y) for j, y in enumerate(self.samples) if i != j)
                        for i, x in enumerate(self.samples)]
                self.limit = fmean(near) + FACTOR * pstdev(near)
            return None
        self.recent.append(min(map(math.dist, repeat(vector), self.samples)))
        if len(self.recent) < SMOOTH:
            return None
        alert = median(self.recent) > self.limit
        edge = alert and not self.active
        self.active = alert
        return edge


def vectors(row):
    if len(row) != WIDTH:
        raise ValueError(_INVALID_STRIKE)
    # fsum preserves fmean's rounding for these fixed-width blocks. NaNs and
    # infinities propagate to their block mean (mixed infinities raise).
    try:
        shape = tuple(math.fsum(row[i:i+20]) / 20 for i in range(0, WIDTH, 20))
    except (ValueError, OverflowError):
        if all(map(math.isfinite, row)):
            raise
        raise ValueError(_INVALID_STRIKE) from None
    if not all(map(math.isfinite, shape)):
        raise ValueError(_INVALID_STRIKE)
    return (max(row),), shape


def load_index(path, header):
    with path.open(encoding="utf-8", newline="") as f:
        rows = csv.reader(f)
        if next(rows, None) != ["", *header]:
            raise ValueError("Index columns differ from published source")
        records = []
        for i, row in enumerate(rows):
            if len(row) != len(header) + 1 or row[0] != str(i):
                raise ValueError("Invalid event index")
            records.append(tuple(int(v) for v in row[1:]))
    return records


def _strike_rows(stream):
    # The published data rows contain unquoted numbers. Hand any quoted
    # record and the rest of the stream to csv, including multiline fields.
    limit = csv.field_size_limit()
    for line in stream:
        if '"' in line or len(line) > limit:
            yield from map(iter, csv.reader(chain((line,), stream)))
            return
        yield iter(line.split(","))


def waveform(path, start):
    with path.open(encoding="utf-8", newline="") as f:
        if next(csv.reader(f), None) != ["", *map(str, range(WIDTH))]:
            raise ValueError("Unexpected strike columns")
        for i, fields in enumerate(_strike_rows(f), start):
            if next(fields, None) != str(i):
                raise ValueError("Missing or reordered strike")
            yield i, vectors(tuple(map(float, fields)))


def classify(starts, end, failure, ignored=()):
    # The endpoint is for evaluation only. No alert can be scored on a failure row.
    def label(idx):
        if not failure:
            return "non_failure"
        lead = end - idx
        if lead > HORIZON:
            return "early"
        return "timely" if lead >= LEAD else "late"

    edges = [t for t in starts if t < end or not failure]
    usable = [t for t in edges if not any(a <= t <= b for a, b in ignored)]
    timely = [t for t in usable if label(t) == "timely"]
    return dict(starts=edges, excluded=len(edges) - len(usable), counted=len(usable),
                first=label(usable[0]) if usable else "none", any_timely=bool(timely),
                lead=end-timely[0] if timely else None)


def replay(stream, reset):
    labels = ("peak", "shape", "reset")
    peak_profile, shape_profile = Profile(), Profile()
    reset_profile = None
    starts = {k: [] for k in labels}
    ready = dict.fromkeys(labels, 0)
    end = None
    for index, (peak, shape) in stream:
        if index in reset:
            reset_profile = Profile()
        # Before the first maintenance, both shape monitors have identical
        # histories. Observe once, but record each policy independently.
        shape_edge = shape_profile.observe(shape)
        reset_edge = shape_edge if reset_profile is None else reset_profile.observe(shape)
        for name, edge in (("peak", peak_profile.observe(peak)), ("shape", shape_edge),
                           ("reset", reset_edge)):
            if edge is not None:
                ready[name] += 1
            if edge:
                starts[name].append(index)
        end = index
    if end is None:
        raise ValueError("Empty episode")
    return end, starts, ready


def summary(episodes, name):
    failed = [row[name] for row in episodes if row["failure"]]
    other = [row[name] for row in episodes if not row["failure"]]
    return dict(failures=len(failed), first_timely=sum(r["first"] == "timely" for r in failed),
                any_timely=sum(r["any_timely"] for r in failed),
                first_early=sum(r["first"] == "early" for r in failed),
                first_late=sum(r["first"] == "late" for r in failed),
                missed=sum(r["first"] == "none" for r in failed),
                non_failure=len(other), other_with_edges=sum(bool(r["counted"]) for r in other),
                other_edges=sum(r["counted"] for r in other),
                excluded=sum(r["excluded"] for r in failed + other),
                ready=sum(r[name]["ready"] for r in episodes))


def evaluate(folder, expected):
    files = ["ignoreindexes.csv", "maintenances.csv", *(f"Episode{i}.csv" for i in range(1, 21))]
    for filename in files:
        # Use Git text LF bytes so a Windows autocrlf checkout can be replayed.
        digest = hashlib.sha256()
        with (folder / filename).open("rb") as stream:
            for line in stream:
                digest.update(line.replace(b"\r\n", b"\n"))
        if digest.hexdigest() != expected[filename]:
            raise ValueError(f"Input SHA-256 mismatch for {filename}")
    resets = {i for i, in load_index(folder / files[1], ["maintenances indexes"])}
    ignored = load_index(folder / files[0], ["start", "end"])
    episodes = []
    start = 0
    for n, filename in enumerate(files[2:], 1):
        end, starts, ready = replay(waveform(folder / filename, start), resets)
        failed = n <= 12
        ep = dict(id=n, start=start, end=end, failure=failed,
                  resets=sorted(i for i in resets if start <= i <= end))
        for name, edges in starts.items():
            ep[name] = dict(classify(edges, end, failed, ignored), ready=ready[name])
        episodes.append(ep)
        start = end + 1
    totals, raw = {}, []
    for ep in episodes:
        row = dict(failure=ep["failure"])
        for key in ("peak", "shape", "reset"):
            row[key] = dict(classify(ep[key]["starts"], ep["end"], ep["failure"]), ready=ep[key]["ready"])
        raw.append(row)
    for name in ("peak", "shape", "reset"):
        totals[name] = dict(scored=summary(episodes, name), unfiltered=summary(raw, name))
    return dict(source=SOURCE, revision=REVISION, sha256_lf=expected,
                rows=start, readings=start*WIDTH, ignored=[list(r) for r in ignored],
                profile=PROFILE, smooth=SMOOTH, factor=FACTOR, lead=LEAD, horizon=HORIZON,
                totals=totals, episodes=episodes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="EngUnsPdM/CaseStudyData")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    expected = json.loads(REPORT.read_text(encoding="utf-8"))
    result = evaluate(args.folder, expected["sha256_lf"])
    if args.check and result != expected:
        raise SystemExit("Press evaluation differs from pinned report")
    print(json.dumps(result["totals"] if args.check else result, indent=2))


if __name__ == "__main__":
    main()
