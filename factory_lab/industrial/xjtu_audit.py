"""Check how XJTU-SY results change when an operator acts on the first alarm."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SPLITS = ("leave_bearing_out", "leave_condition_out")
METHODS = ("knn", "rms_double")
CONDITIONS = ("35Hz12kN", "37.5Hz11kN", "40Hz10kN")
# Subsets of the original 5–20 minute interval. No predictions are recomputed.
MINUTES = (5, 10, 15)


def first_alarm(event):
    """Infer only order information preserved by xjtu.alarm, never unknown times."""
    total, early, late = (event[key] for key in ("episodes", "early", "late"))
    if any(type(n) is not int or n < 0 for n in (total, early, late)):
        raise ValueError("Invalid alarm count")
    lead = event["timely"]
    if lead is not None and (type(lead) is not int or not 5 <= lead <= 20):
        raise ValueError("Invalid minutes before end")
    inside = total - early - late
    if inside < 0 or (inside > 0) != (lead is not None):
        raise ValueError("Inconsistent episode counts")
    if early:
        return "early"
    if lead is not None:
        return "timely"
    return "late" if late else "silent"


def summarize(rows):
    first = {key: first_alarm(event) for key, event in rows.items()}
    hits = {k: e["timely"] for k, e in rows.items() if e["timely"] is not None}
    # 'timely' is the earliest qualifying onset in time, hence the largest
    # qualifying lead. Earlier out-of-window alarms all precede this one.
    return dict(
        episodes=sum(r["episodes"] for r in rows.values()),
        early=sum(r["early"] for r in rows.values()),
        late=sum(r["late"] for r in rows.values()),
        repeated_in_window=sum(r["episodes"] - r["early"] - r["late"] for r in rows.values()) - len(hits),
        first_alarm={label: sorted(k for k, v in first.items() if v == label)
                     for label in ("early", "timely", "late", "silent")},
        first_in_window_rank={k: rows[k]["early"] + 1 for k in sorted(hits)},
        by_minimum_minutes={str(m): dict(
            any_hits=sum(t >= m for t in hits.values()),
            first_hits=sum(t >= m and first[k] == "timely" for k, t in hits.items()),
        ) for m in MINUTES},
    )


def compare(runs):
    groups = {m: summarize({key: row[m] for key, row in runs.items()}) for m in METHODS}
    model, rule = (set(groups[m]["first_alarm"]["timely"]) for m in METHODS)
    return dict(bearings=len(runs), **groups,
                first_paired=dict(knn_only=len(model - rule), rule_only=len(rule - model),
                                  both=len(model & rule), neither=len(runs) - len(model | rule)))


def audit(source):
    if source["minutes_before_end"] != [5, 20] or source["warmup_snapshots"] != 10:
        raise ValueError("Unexpected timing protocol")
    conditions = {f"Bearing{i}_{j}": c for i, c in enumerate(CONDITIONS, 1) for j in range(1, 6)}
    if set(source["snapshots"]) != set(conditions):
        raise ValueError("Expected all 15 bearings")
    out = {}
    for split in SPLITS:
        runs = source[split]["runs"]
        if set(runs) != set(conditions) or any(
            row["samples"] != source["snapshots"][key] - 10 for key, row in runs.items()
        ):
            raise ValueError("Inconsistent held-out runs")
        result = compare(runs)
        for method in METHODS:
            record = result[method]
            summary = source[split]["summary"][method]
            if (len(record["first_in_window_rank"]) != summary["hits"]
                    or any(record[k] != summary[k] for k in ("episodes", "early", "late"))):
                raise ValueError("Alarm counts differ from published totals")
        out[split] = result
    # These are *subsets of fixed test predictions*, not additional model fits.
    runs = source["leave_condition_out"]["runs"]
    omitted = {}
    for excluded in CONDITIONS:
        sub = {key: row for key, row in runs.items() if conditions[key] != excluded}
        comparison = compare(sub)
        omitted[excluded] = dict(bearings=len(sub),
                                 **{m: comparison[m]["by_minimum_minutes"]["5"] for m in METHODS})
    return dict(**out, omit_one_test_condition=omitted)


def report():
    raw = (ROOT / "xjtu.json").read_bytes().replace(b"\r\n", b"\n")
    return dict(source_sha256_lf=sha256(raw).hexdigest(), **audit(json.loads(raw)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_mutually_exclusive_group()
    args.add_argument("--check", action="store_true", help="Compare to the published audit")
    args.add_argument("--write", action="store_true", help="Regenerate xjtu_audit.json")
    opts = parser.parse_args()
    result = report()
    path = ROOT / "xjtu_audit.json"
    if opts.check:
        if result != json.loads(path.read_text(encoding="utf-8")):
            raise SystemExit("XJTU-SY audit mismatch")
        print("PASS both held-out splits, first alarms, lead times and condition sensitivity")
    elif opts.write:
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    else:
        print(json.dumps(result, indent=2))
