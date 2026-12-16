"""Matched order study. No refitting or selection using outcomes."""

import csv
import json
from pathlib import Path
from statistics import mean

from maintenance import compare
from trial import END, scenario


POLICIES = ("reactive", "periodic", "predictive")
ROOT = Path(__file__).resolve().parent / "benchmarks"


def audit_summary(report):
    """Ship only the on-time counts from the independent policy audit."""
    blind = report["blind"]
    return dict(orders=blind["orders"], **{
        key: blind["summary"][key]["on_time"]
        for key in ("level_0", "logistic_0", "logistic_20", "selected_periodic")
    })


def orders():
    for seed in range(6_000_000, 6_000_300):
        yield seed, "blind"
    for mode in ("drift", "pair", "repeat", "quality", "guide"):
        yield 42, mode


def study():
    rows, detail, summary = [], [], {}
    checks = []
    for seed, mode in orders():
        scenario_id = next(iter(scenario(seed, mode).values())) if mode == "blind" else mode
        group, times = {}, {}
        for policy in POLICIES:
            data = compare(seed, mode, policy)
            times[policy] = {status: t for t, _, status, _ in data.pop("timeline")}
            data["observed_s"] = data["shipped_s"] or END
            row = dict(seed=seed, mode=mode, assignment=scenario_id, policy=policy, **data)
            rows.append(row)
            group[policy] = row
        if mode == "blind":
            detail.append(group)
            failure = times["reactive"].get("failed")
            if failure and scenario_id != "sudden":
                checks.append(times["predictive"].get("recovered", END + 1) - failure)
    for policy in POLICIES:
        group = [r[policy] for r in detail]
        summary[policy] = {k: round(mean(row[k] for row in group), 4)
                           for k in group[0] if k not in ("mode", "seed", "assignment", "policy", "shipped_s")}
        summary[policy]["unshipped"] = sum(r["incomplete"] for r in group)
        summary[policy]["on_time"] = sum(not r["delay_s"] and not r["incomplete"] for r in group)
    paired = {}
    for other in POLICIES[:2]:
        diffs = [r["predictive"]["observed_s"] - r[other]["observed_s"] for r in detail]
        paired[other] = dict(faster=sum(d < 0 for d in diffs), tied=diffs.count(0),
                             slower=sum(d > 0 for d in diffs), mean_delta_s=round(mean(diffs), 4))
    return rows, dict(orders=len(detail), horizon=END, means=summary, paired=paired,
                      with_precursor=len(checks), restored_before_stop=sum(d < 0 for d in checks),
                      restored_at_stop=checks.count(0), restored_later=sum(d > 0 for d in checks),
                      scenarios={k: sum(r["predictive"]["assignment"] == k for r in detail)
                                 for k in ("slow", "fast", "normal", "intermittent", "sudden")})


if __name__ == "__main__":
    rows, summary = study()
    summary["audit"] = audit_summary(json.loads((ROOT / "policy_audit.json").read_text(encoding="utf-8")))
    with (ROOT / "policies.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    report = json.dumps(summary, indent=2)
    (ROOT / "policies.json").write_text(report + "\n", encoding="utf-8")
    print(report)
