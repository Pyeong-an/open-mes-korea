"""Offline checks for two pinned Zenodo datasets. See SIGNALS.md for assumptions."""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median, quantiles

MD5 = {
    "production_raw.xlsx": "d9c095d5eba8706ac7dda92af63f5c35",
    "Machines_Data.csv": "8fc01208d8c8f13e05805c8dda11c94e",
}


def distribution(values):
    deciles = quantiles(values, n=10, method="inclusive") if len(values) > 1 else values * 9
    return dict(zip(("p10", "p50", "p90"), (round(deciles[i], 4) for i in (0, 4, 8))))


def ms(t):
    return (t.hour * 3600 + t.minute * 60 + t.second) * 1000 + t.microsecond // 1000


def production(summary, events):
    pauses = defaultdict(int)
    monitored = inconsistent = 0
    for day, *_, hours, running, paused in summary:
        pauses[day] += round(paused * 3600000)
        monitored += hours
        inconsistent += abs(hours - running - paused) * 3600 > 1

    ids = set()
    intervals = []
    for key, day, start, end, duration in events:
        a, b = ms(start), ms(end)
        if not key or key in ids or b <= a or abs(b - a - ms(duration)) > 1:
            raise ValueError(f"Invalid stop or duplicate id: {key}")
        ids.add(key)
        intervals.append((day, a, b))

    # Compare individual logged stops with the union of time ranges on the line.
    totals = defaultdict(int)
    last_end = defaultdict(int)
    overlaps = 0
    for day, a, b in sorted(intervals):
        overlaps += a < last_end[day]
        totals[day] += max(0, b - max(a, last_end[day]))
        last_end[day] = max(b, last_end[day])
    common = pauses.keys() & totals.keys()
    durations = [(b - a) / 1000 for _, a, b in intervals]
    return {
        "summary_rows": len(summary),
        "summary_days": len(pauses),
        "unbalanced_summary_rows_over_1s": inconsistent,
        "monitored_hours": round(monitored, 4),
        "summary_pause_hours": round(sum(pauses.values()) / 3600000, 4),
        "events": len(ids),
        "event_days": len(totals),
        "overlapping_events": overlaps,
        "event_sum_hours": round(sum(durations) / 3600, 4),
        "event_union_hours": round(sum(totals.values()) / 3600000, 4),
        "common_days": len(common),
        "common_days_with_gap_over_1s": sum(abs(totals[d] - pauses[d]) > 1000 for d in common),
        "duration_seconds": distribution(durations),
        "under_60s": sum(d < 60 for d in durations),
        "at_least_600s": sum(d >= 600 for d in durations),
    }


def bearings(rows):
    previous = None
    shared = same_state = 0
    states = defaultdict(list)
    for row in rows:
        if len(row) != 16 or row[-1] not in {"1", "2", "3", "4", "5", "6", "7"}:
            raise ValueError("Invalid bearing state or row width")
        state = row[-1]
        samples = tuple(map(float, row[:-1]))
        if not all(map(math.isfinite, samples)):
            raise ValueError("Non-finite measurement")
        if previous and previous[0] == state:
            same_state += 1
            shared += previous[1][5:] == samples[:10]
        previous = state, samples
        # RMS cannot exceed the absolute peak of the same signal.
        suspect = any(r > p for r, p in zip(samples[1::5], samples[2::5]))
        states[state].append((1000 * median(samples[0::5]), median(samples[4::5]), suspect))
    return {
        "windows": sum(map(len, states.values())),
        "adjacent_pairs_same_state": same_state,
        "pairs_sharing_two_readings": shared,
        "states": {
            key: {
                "windows": len(data),
                "windows_with_a_rms_gt_peak": sum(row[2] for row in data),
                "window_median_v_rms_mm_s": distribution([row[0] for row in data]),
                "window_median_temperature_column_raw": distribution([row[1] for row in data]),
            }
            for key, data in sorted(states.items())
        },
    }


def report(folder):
    import openpyxl

    for file, expected in MD5.items():
        actual = hashlib.md5((folder / file).read_bytes(), usedforsecurity=False).hexdigest()
        if actual != expected:
            raise ValueError(f"Zenodo checksum mismatch: {file}")
    book = openpyxl.load_workbook(folder / "production_raw.xlsx", read_only=True, data_only=True)
    try:
        stops = production(list(book["daily_operation_summary"].values)[1:],
                           list(book["downtime_event_log"].values)[1:])
    finally:
        book.close()
    with (folder / "Machines_Data.csv").open(encoding="utf-8", newline="") as source:
        rows = csv.reader(source)
        next(rows)
        signals = bearings(rows)
    return {"source_md5": MD5, "production": stops, "bearings": signals}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(report(args.folder), indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8", newline="\n")
    else:
        print(result)
