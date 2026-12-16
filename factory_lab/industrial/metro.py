"""Offline, chronological MetroPT-3 evaluation. See METRO.md for scope and labels."""

import argparse
import csv
from datetime import datetime, timedelta
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import fmean, median, quantiles
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile


URL = "https://archive.ics.uci.edu/static/public/791/metropt+3+dataset.zip"
CSV_FILE = "MetroPT3(AirCompressor).csv"
CSV_SHA256 = "db30ccb4ea402e3c8bf2c99db06e288d4f2a772f6928f9dbe26a920d69793e24"
CSV_BYTES = 218_300_507
STEP = timedelta(minutes=5)
CALIBRATE = datetime(2020, 2, 21)
VALIDATE = datetime(2020, 3, 1)
TEST = datetime(2020, 4, 1)
# Preserve the naive report and CSV clocks. No inferred timezone or maintenance dates.
REPORTS = (
    (datetime(2020, 4, 18), datetime(2020, 4, 18, 23, 59)),
    (datetime(2020, 5, 29, 23, 30), datetime(2020, 5, 30, 6)),
    (datetime(2020, 6, 5, 10), datetime(2020, 6, 7, 14, 30)),
    (datetime(2020, 7, 15, 14, 30), datetime(2020, 7, 15, 19)),
)


def verify(path):
    """Pin the CSV bytes, allowing UCI to repackage the ZIP."""
    digest = hashlib.sha256()
    with ZipFile(path) as archive:
        if archive.getinfo(CSV_FILE).file_size != CSV_BYTES:
            raise ValueError("Unexpected MetroPT-3 CSV size")
        with archive.open(CSV_FILE) as stream:
            while chunk := stream.read(1 << 20):
                digest.update(chunk)
    if digest.hexdigest() != CSV_SHA256:
        raise ValueError("Unexpected MetroPT-3 CSV digest")


def download(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "metro.zip"
        with urlopen(URL, timeout=120) as source, temp.open("wb") as output:
            while chunk := source.read(1 << 20):
                if output.tell() + len(chunk) > 230_000_000:
                    raise ValueError("Unexpected ZIP size")
                output.write(chunk)
        verify(temp)
        temp.rename(path)


def measurements(stream):
    rows = csv.reader(stream)
    columns = next(rows)
    time, pressure, current = (columns.index(k) for k in ("timestamp", "Reservoirs", "Motor_current"))
    for row in rows:
        if len(row) != len(columns):
            raise ValueError(f"Malformed line {rows.line_num}")
        yield datetime.fromisoformat(row[time]), float(row[pressure]), float(row[current])


def windows(records):
    """Keep only completed wall-clock windows with sufficient coverage. Never fill gaps."""
    valid = []
    currents, pressures = [], []
    start = previous = first = left = None
    rows = gaps = max_gap = 0
    complete = False
    for moment, pressure, current in records:
        if not math.isfinite(pressure) or not math.isfinite(current) or moment.tzinfo is not None:
            raise ValueError("Expected finite signals and a timezone-naive clock")
        rows += 1
        delta = 0
        if previous is not None:
            if moment <= previous:
                raise ValueError("Non-increasing clock")
            delta = (moment - previous).total_seconds()
            gaps += delta > 30
            max_gap = max(max_gap, delta)
        if start is None or moment >= start + STEP:
            # The current reading only closes the previous window. Its values go in the next.
            if (start is not None and complete and len(pressures) >= 25
                    and (start + STEP - previous).total_seconds() <= 15):
                valid.append((start + STEP, fmean(pressures), fmean(currents)))
            start = moment.replace(minute=moment.minute // 5 * 5, second=0, microsecond=0)
            first = first or moment
            left = left or start
            complete = (moment - start).total_seconds() <= 15
            pressures.clear()
            currents.clear()
        elif delta > 30:
            complete = False
        pressures.append(pressure)
        currents.append(current)
        previous = moment
    if not valid:
        raise ValueError("No complete five-minute windows")
    return valid, dict(rows=rows, first=first.isoformat(), last=previous.isoformat(),
                       gaps_over_30s=gaps, largest_gap_seconds=int(max_gap),
                       valid_windows=len(valid), skipped_windows=(start - left) // STEP - len(valid))


def fit(training, calibration):
    """Freeze robust scales and a separate empirical upper tail for each rule."""
    def profile(values):
        q1, center, q3 = quantiles(values, n=4, method="inclusive")
        if q3 <= q1:
            raise ValueError("Degenerate training distribution")
        return center, q3 - q1

    p, dp = profile([pressure for _, pressure, _ in training])
    c, dc = profile([current for _, _, current in training])

    def score(pressure, current, pressure_only=False):
        drop = (p - pressure) / dp
        return drop if pressure_only else min(drop, (current - c) / dc)

    def threshold(single):
        values = sorted(score(p, c, single) for _, p, c in calibration)
        return values[math.ceil(0.99 * len(values)) - 1]

    model = dict(pressure_median=p, pressure_iqr=dp, current_median=c, current_iqr=dc,
                 joint_limit=threshold(False), pressure_limit=threshold(True))
    return score, model


def episodes(scored, limit):
    """Alert at the second consecutive exceedance. Rearm after two clear windows or a gap."""
    alarms = []
    previous = None
    for end, value in scored:
        if previous is None or end - previous != STEP:
            active = False
            streak = quiet = 0
        previous = end
        if value > limit:
            streak += 1
            quiet = 0
            if not active and streak == 2:
                alarms.append(end)
                active = True
        else:
            streak = 0
            quiet += 1
            if quiet >= 2:
                active = False
    return alarms


def compare(ends, alarms, reports):
    """Match fresh alarm onsets to reports; no backdating, padding or point adjustment."""
    events, delays = [], []
    outside = len(alarms)
    seconds = len(ends) * 300
    for start, stop in reports:
        hits = [time for time in alarms if start < time <= stop]
        monitored = sum((min(end, stop) - max(end - STEP, start)).total_seconds()
                        for end in ends if end > start and end - STEP < stop)
        seconds -= monitored
        outside -= len(hits)
        delay = (hits[0] - start).total_seconds() / 60 if hits else None
        if hits:
            delays.append(delay)
        events.append(dict(start=start.isoformat(), end=stop.isoformat(),
                           first_alarm=hits[0].isoformat() if hits else None,
                           delay_minutes=delay, alarms=len(hits), monitored_hours=round(monitored / 3600, 4)))
    hours = seconds / 3600
    return dict(events=len(events), detected=len(delays), missed=len(events) - len(delays),
                median_delay_minutes=median(delays) if delays else None,
                monitored_hours=round(len(ends) / 12, 4), outside_hours=round(hours, 4),
                false_alarms=outside, alarms=len(alarms),
                false_alarms_per_100h=round(100 * outside / hours, 4) if hours else None), events


def before_reports(ends, alarms, reports):
    """Partition the original outside alarms without changing detection counts."""
    horizon, minimum = timedelta(hours=1), timedelta(minutes=10)
    outside = {a for a in alarms if not any(start < a <= end for start, end in reports)}
    available = set(ends)
    events = []
    for start, _ in reports:
        # Both edges count. A window ending at the report is zero lead.
        targets = [start - horizon + STEP * i for i in range((horizon - minimum) // STEP + 1)]
        early = sorted(outside.intersection(targets))
        late = sorted(a for a in outside if start - minimum < a <= start)
        outside.difference_update(early + late)
        events.append(dict(start=start.isoformat(), observed=len(available.intersection(targets)),
                           possible=len(targets), timely=[a.isoformat() for a in early],
                           too_late=[a.isoformat() for a in late]))
    return dict(lead_minutes=[10, 60], events=events,
                timely_reports=sum(bool(e["timely"]) for e in events),
                other_alarms=[a.isoformat() for a in sorted(outside)])


def evaluate(records):
    data, stats = windows(records)
    # Window timestamps mark the right edge. The input interval excludes that edge.
    splits = {
        "training": [row for row in data if row[0] <= CALIBRATE],
        "calibration": [row for row in data if CALIBRATE < row[0] <= VALIDATE],
        "validation": [row for row in data if VALIDATE < row[0] <= TEST],
        "test": [row for row in data if row[0] > TEST],
    }
    if not all(splits.values()):
        raise ValueError("Missing chronological split")
    score, model = fit(splits["training"], splits["calibration"])

    def run(name, single=False):
        limit = model["pressure_limit" if single else "joint_limit"]
        scored = ((end, score(p, c, single)) for end, p, c in splits[name])
        return episodes(scored, limit)

    ends = [end for end, _, _ in splits["test"]]
    alerts = run("test")
    summary, events = compare(ends, alerts, REPORTS)
    pressure_alerts = run("test", True)
    baseline, baseline_events = compare(ends, pressure_alerts, REPORTS)
    validation, _ = compare([row[0] for row in splits["validation"]], run("validation"), ())
    shifts = []
    for hours in (-1, 1):
        shift = timedelta(hours=hours)
        alternate, _ = compare(ends, alerts, [(a + shift, b + shift) for a, b in REPORTS])
        shifts.append(dict(report_offset_hours=hours, **alternate))
    return dict(source="https://doi.org/10.24432/C5VW3R", csv_sha256=CSV_SHA256,
                clock="as recorded, timezone unspecified", data=stats,
                windows={name: len(rows) for name, rows in splits.items()},
                model={key: round(value, 10) for key, value in model.items()},
                validation=validation, summary=dict(rows=stats["rows"], **summary), events=events,
                before_reports=before_reports(ends, alerts, REPORTS),
                pressure_only=dict(summary=baseline, events=baseline_events,
                                   before_reports=before_reports(ends, pressure_alerts, REPORTS)),
                sensitivity=shifts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Path to the UCI ZIP outside the checkout")
    parser.add_argument("--download", action="store_true", help="Download from UCI when missing")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--output", type=Path, help="Write the JSON report instead of stdout")
    output.add_argument("--check", type=Path, help="Compare all results with a published JSON report")
    args = parser.parse_args()
    if args.output and args.output.resolve() == args.archive.resolve():
        parser.error("Choose a separate report file")
    if args.download and not args.archive.exists():
        download(args.archive)
    else:
        verify(args.archive)
    with ZipFile(args.archive) as archive, archive.open(CSV_FILE) as raw:
        with io.TextIOWrapper(raw, encoding="utf-8", newline="") as stream:
            report = evaluate(measurements(stream))
    text = json.dumps(report, indent=2, allow_nan=False)
    if args.check:
        if json.loads(args.check.read_text(encoding="utf-8")) != report:
            raise SystemExit("MetroPT-3 results differ from the reference")
        print(f"PASS {report['data']['rows']:,} rows. Full report matches {args.check}")
    elif args.output:
        args.output.write_text(text + "\n", encoding="utf-8", newline="\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
