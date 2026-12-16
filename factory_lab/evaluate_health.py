"""Replay complete withheld histories. No optimization, fitting or threshold selection here."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import ceil, comb, sqrt
from pathlib import Path
from statistics import median

from health import HORIZON, VERSION, Health, _features, _gate, _probability
from health_config import (
    BLOCK_SECONDS, KINDS, MIN_LEAD, SPLITS, active, blocks, cases,
)
from health_model import ANOMALY_LIMIT, BASELINE_LIMITS, COEFFICIENTS, RISK_LIMIT
from train_health import Baselines, METHODS
from wear import Machine


ROOT = Path(__file__).resolve().parent
DETECTORS = ("original_knn", "original_three_sigma", "temporal")
LABELS = (*METHODS, *DETECTORS)


def classify(starts, failure):
    """Assign one eligible rising edge to one failure. Never score a post-stop edge."""
    if failure is None:
        return "censored", None
    leads = [failure - t for t in starts if t < failure]
    for lead in leads:
        if MIN_LEAD <= lead <= HORIZON:
            return "hit", lead
    if not leads:
        return "miss", None
    return ("early" if leads[0] > HORIZON else "late"), leads[0]


def interval(hits, count):
    """Wilson 95% interval on independent single-failure runs."""
    if not count:
        return None
    z = 1.959964
    p = hits / count
    mid = p + z * z / (2 * count)
    half = z * sqrt((p * (1 - p) + z * z / (4 * count)) / count)
    return [round(max(0, (mid - half) / (1 + z * z / count)), 5),
            round(min(1, (mid + half) / (1 + z * z / count)), 5)]


def paired(test, reference):
    wins = sum(x and not y for x, y in zip(test, reference))
    losses = sum(y and not x for x, y in zip(test, reference))
    n = wins + losses
    p = min(1.0, 2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)) / (2**n))
    return dict(wins=wins, losses=losses, paired_exact_two_sided_p=round(p, 7))


class Calibration:
    """Track internal probability reliability. No probabilities are exposed in the UI."""

    def __init__(self):
        self.bins = [[0, 0.0, 0] for _ in range(10)]
        self.error = 0.0

    def add(self, probability, label):
        bucket = self.bins[min(9, int(10 * probability))]
        bucket[0] += 1
        bucket[1] += probability
        bucket[2] += label
        self.error += (probability - label) ** 2

    def result(self):
        size = sum(n for n, _, _ in self.bins)
        return dict(
            records=size,
            brier=round(self.error / size, 6),
            expected_calibration_error=round(sum(abs(p - k) for _, p, k in self.bins) / size, 6),
            bins=[dict(lower=i / 10, n=n, predicted=round(p/n, 6), observed=round(k/n, 6))
                  for i, (n, p, k) in enumerate(self.bins) if n],
        )


class Trial:
    """Compact per-run trace. Loaded one sensor row at a time by the same live monitor."""

    def __init__(self, key):
        self.seed, self.station, self.kind = key
        self.starts = {k: [] for k in LABELS}
        self.flags = dict.fromkeys(LABELS, False)
        self.normal = {k: Counter() for k in LABELS}
        self.exposure = Counter()
        self.onset = self.failure = None
        self.post_knn = False

    def record(self, tick, running, ready, flags):
        self.exposure["total"] += 1
        self.exposure["hold"] += int(not ready)
        normal = self.kind == "normal"
        category = "running" if running else "idle"
        if normal and ready:
            self.exposure[category] += 1
        for name, alarm in flags.items():
            start = alarm and not self.flags[name]
            if start:
                self.starts[name].append(tick)
            if normal and alarm and ready:
                counts = self.normal[name]
                counts[category + "_seconds"] += 1
                counts[category + "_starts"] += int(start)
        self.flags = flags

    def run(self, calibration):
        machine = Machine(self.seed, self.station, self.kind)
        detector = Health(self.station)
        base = Baselines(self.station)
        probabilities = []
        self.onset = machine.onset
        for tick in range(1, BLOCK_SECONDS + 1):
            running = active(self.seed, self.kind, tick)
            row = machine.step(running)
            knn, sigma, trend = base.step(row)
            raw = round(100 * knn / (1 + knn), 1) >= 50
            if machine.failed:
                self.failure = tick
                # Separate, retrospective stop-tick diagnostic. Never feed this
                # row to the forward predictor or count it as advance notice.
                self.post_knn = raw
                break
            advice = detector.observe(tick, row)
            if advice["quality"] not in ("ok", "warmup"):
                raise ValueError(f"unexpected sensor error in clean split {advice['quality']}")
            ready = advice["quality"] == "ok"
            flags = dict.fromkeys(METHODS, False)
            if ready:
                x = _features(detector.points)
                p = _probability(COEFFICIENTS, x)
                probabilities.append((tick, p))
                for name, value in zip(METHODS[:-1], (knn, sigma, trend, x[0])):
                    flags[name] = _gate(value, BASELINE_LIMITS[name], self.flags[name])
                flags["logistic"] = advice["recommend"]
            flags.update(original_knn=raw, original_three_sigma=sigma > 3, temporal=advice["anomaly"])
            self.record(tick, running, ready, flags)
        if self.kind != "normal" and self.failure is None:
            raise ValueError("incomplete failure run")
        for tick, p in probabilities:
            if self.failure is not None:
                calibration.add(p, int(self.failure - tick <= HORIZON))
            elif tick + HORIZON <= BLOCK_SECONDS:
                calibration.add(p, 0)

    def delay(self, name):
        return next((t - self.onset for t in self.starts[name]
                     if self.onset <= t < self.failure), None)

    def classification(self, name):
        return classify(self.starts[name], self.failure)

    def entry(self):
        return ",".join(str(x) if x is not None else "" for x in (
            self.seed, self.station, self.kind, self.onset, self.failure,
            *(self.delay(m) for m in DETECTORS),
            *("|".join(map(str, self.starts[m])) for m in METHODS),
            *self.classification("logistic"),
        ))


def forecast(rows, name):
    events = [run.classification(name) for run in rows]
    counts = Counter(label for label, _ in events)
    leads = sorted(lead for label, lead in events if label == "hit")
    n = len(rows)
    return dict(
        trials=n, hits=len(leads), early=counts["early"], late=counts["late"], miss=counts["miss"],
        recall=round(len(leads) / n, 5), wilson_95=interval(len(leads), n),
        median_s=median(leads) if leads else None,
        p10_s=leads[ceil(len(leads) / 10) - 1] if leads else None,
    )


def detection(rows, name):
    delays = [run.delay(name) for run in rows]
    seen = [d for d in delays if d is not None]
    return dict(trials=len(rows), detected=len(seen), median_delay_s=median(seen) if seen else None,
                wilson_95=interval(len(seen), len(rows)))


def evaluate():
    calibration = Calibration()
    normal = [Trial(key) for key in blocks("test")]
    faults = [Trial(key) for key in cases("test")]
    for trial in [*normal, *faults]:
        trial.run(calibration)
    healthy = sum((t.exposure for t in normal), Counter())
    all_records = healthy + sum((t.exposure for t in faults), Counter())
    if healthy["running"] < 360000:
        raise ValueError("insufficient healthy running exposure")
    slow = [r for r in faults if r.kind != "sudden"]
    abrupt = [r for r in faults if r.kind == "sudden"]
    alarms = {}
    for name in LABELS:
        counts = sum((r.normal[name] for r in normal), Counter())
        alarms[name] = dict(
            false_per_100h=round(360000 * counts["running_starts"] / healthy["running"], 5),
            running_starts=counts["running_starts"], running_seconds=counts["running_seconds"],
            idle_starts=counts["idle_starts"], idle_seconds=counts["idle_seconds"],
        )
    metrics = {}
    for name in METHODS:
        summary = forecast(faults, name)
        starts = sum(len(r.starts[name]) for r in [*normal, *faults])
        metrics[name] = dict(
            total=summary,
            with_precursor=forecast(slow, name),
            starts=starts, precision=round(summary["hits"] / starts, 5) if starts else None,
            by_kind={kind: forecast([r for r in faults if r.kind == kind], name) for kind in KINDS},
        )
    wins = {m: [run.classification(m)[0] == "hit" for run in faults] for m in METHODS}
    report = dict(
        synthetic=True, model=VERSION,
        sha256={path: sha256((ROOT / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                for path in ("health.py", "health_model.py", "health_config.py", "wear.py",
                             "engine.py", "train_health.py", "evaluate_health.py")},
        splits=SPLITS,
        lead_inclusive=[MIN_LEAD, HORIZON],
        thresholds=dict(BASELINE_LIMITS, anomaly=ANOMALY_LIMIT, logistic=RISK_LIMIT),
        normal_blocks=len(normal), normal_seconds=dict(healthy),
        observed_seconds=all_records["total"], held_seconds=all_records["hold"],
        hold_fraction=round(all_records["hold"] / all_records["total"], 6),
        healthy_alarm_burden=alarms,
        anomaly_after_onset={name: detection(slow, name) for name in DETECTORS},
        sudden=dict(trials=len(abrupt), original_knn_at_stop=sum(r.post_knn for r in abrupt)),
        forecast=metrics,
        paired_logistic_against={m: paired(wins["logistic"], wins[m]) for m in METHODS[:-1]},
        probability_diagnostic=calibration.result(),
    )
    header = "seed,station,kind,onset,failed," + ",".join(
        [*(name + "_delay" for name in DETECTORS), *(name + "_starts" for name in METHODS),
         "logistic_result", "logistic_lead"]
    )
    csv = "\n".join([header, *(t.entry() for t in faults), ""])
    return {"health.json": json.dumps(report, indent=2, allow_nan=False) + "\n",
            "health_trials.csv": csv}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    for filename, output in evaluate().items():
        path = ROOT / "benchmarks" / filename
        if args.write:
            path.write_text(output, encoding="utf-8", newline="\n")
        elif path.read_text(encoding="utf-8") != output:
            raise SystemExit(f"{filename} does not match replay")
        print(f"{filename} OK")
