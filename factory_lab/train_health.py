"""Rebuild the fixed-line maintenance model. Uses only fit and calibration histories."""

import argparse
from collections import deque
from math import exp, sqrt
from pathlib import Path
from statistics import fmean

from engine import _profile
from health import HORIZON, WINDOW, _features, _gate, _point, _probability
from health_config import (
    BLOCK_SECONDS, CALIBRATION_STEPS, MAX_FALSE_STARTS, MIN_LEAD, SID,
    active, blocks, cases,
)
from wear import Machine

MODEL_PATH = Path(__file__).with_name("health_model.py")
METHODS = ("knn", "three_sigma", "trend", "level", "logistic")


def samples(key):
    """Expose labels only to the training target and scoring procedures."""
    seed, station, kind = key
    machine = Machine(*key)
    for tick in range(1, BLOCK_SECONDS + 1):
        running = active(seed, kind, tick)
        row = machine.step(running)
        if machine.failed:
            return
        yield tick, running, row
    if kind != "normal":
        raise AssertionError("censored fault challenge must not be labelled")


def fit_profiles():
    """Predict vibration and sound from measured power on separate healthy histories."""
    profiles = {}
    for key in blocks("fit"):
        rows = [row for _, _, row in samples(key)]
        power = [row[3] for row in rows]
        avg = fmean(power)
        ss = sum((x - avg) ** 2 for x in power)

        def fit(column):
            y = [row[column] for row in rows]
            b = sum((p - avg) * t for p, t in zip(power, y)) / ss
            a = fmean(y) - b * avg
            sd = sqrt(fmean((v - a - b * p) ** 2 for p, v in zip(power, y)))
            return tuple(round(v, 10) for v in (a, b, sd))

        sid = key[1]
        profiles[sid] = fit(1), fit(2), round(fmean(row[3] for _, running, row in samples(key)
                                                 if running), 8)
    assert set(profiles) == set(SID)
    return profiles


def features(key, profiles):
    window = deque(maxlen=WINDOW)
    for tick, running, row in samples(key):
        window.append(_point(profiles[key[1]], row))
        yield tick, running, row, _features(window) if len(window) == WINDOW else None


def training_rows(profiles):
    for key in cases("fit"):
        observed = [x for _, _, _, x in features(key, profiles) if x is not None]
        stop = len(observed)
        for index, x in enumerate(observed):
            # The first failed tick is one after the last observation. All
            # these challenges reach failure, including unheralded stops.
            yield x, int(stop - index <= HORIZON)
    for key in blocks("fit"):
        for tick, _, _, x in features(key, profiles):
            # Last 30 s of a healthy right-censored trace have no full label.
            if x and tick + HORIZON <= BLOCK_SECONDS:
                yield x, 0


def solve(matrix, rhs):
    """Elimination on a small symmetric positive definite Hessian."""
    for i, row in enumerate(matrix):
        scale = row[i]
        for k in range(i + 1, len(matrix)):
            factor = matrix[k][i] / scale
            for j in range(i, len(row)):
                matrix[k][j] -= factor * row[j]
            rhs[k] -= factor * rhs[i]
    for i in reversed(range(len(matrix))):
        rhs[i] = (rhs[i] - sum(matrix[i][j] * rhs[j] for j in range(i + 1, len(rhs)))) / matrix[i][i]
    return rhs


def fit(rows, ridge=8.0):
    """Newton iterations, standardized features, L2 penalty except the intercept."""
    columns = list(zip(*(x for x, _ in rows)))
    mu = [fmean(c) for c in columns]
    sd = [sqrt(fmean((x - m)**2 for x in c)) or 1.0 for c, m in zip(columns, mu)]
    data = [((1.0, *((v - m) / s for v, m, s in zip(x, mu, sd))), y) for x, y in rows]
    p = len(mu) + 1
    coef = [0.0] * p
    for _ in range(30):
        h = [[0.0] * p for i in range(p)]
        grad = [0.0] * p
        for x, y in data:
            pred = 1 / (1 + exp(min(600, -sum(v * w for v, w in zip(x, coef)))))
            curvature = pred * (1 - pred)
            for i, v in enumerate(x):
                grad[i] += (y - pred) * v
                part = v * curvature
                for j in range(i + 1):
                    h[i][j] += x[j] * part
        for i in range(1, p):
            h[i][i] += ridge
            grad[i] -= ridge * coef[i]
            for j in range(i):
                h[j][i] = h[i][j]
        change = solve(h, grad)
        coef = [w + d for w, d in zip(coef, change)]
        if max(map(abs, change)) < 1e-8:
            weights = [w / s for w, s in zip(coef[1:], sd)]
            offset = coef[0] - sum(w * m for w, m in zip(weights, mu))
            return tuple(round(v, 9) for v in (offset, *weights))
    raise RuntimeError("logistic fit did not converge")


class Baselines:
    """Exact engine distance, smoothing and slope plus a fixed per-channel z score."""

    def __init__(self, sid):
        self.model = _profile(sid)
        self.history = deque(maxlen=6)

    def step(self, row):
        z = self.model.normalize(row)
        ratio = self.model._nearest(z)[0] / self.model.limit
        smooth = 0.45 * ratio + 0.55 * (self.history[-1] if self.history else 0)
        self.history.append(smooth)
        trend = smooth
        if len(self.history) == 6:
            slope = sum((i - 2.5) * v for i, v in enumerate(self.history)) / 17.5
            if slope > 0.03:
                trend += MIN_LEAD * slope
        return smooth, max(map(abs, z)), trend


def series(key, profiles, coef):
    base = Baselines(key[1])
    for _, _, row, x in features(key, profiles):
        values = base.step(row)
        if x:
            yield (*values, x[0], _probability(coef, x))


def tuned_threshold(histories, floor):
    """Search identical ranges of relative resolutions within a zero-alert budget."""
    ceiling = max(map(max, histories))
    best = None
    winner = floor
    for i in range(CALIBRATION_STEPS + 1):
        limit = floor + (ceiling - floor) * i / CALIBRATION_STEPS
        if limit < floor:
            break
        starts = hits = 0
        centered = 0
        for trace in histories:
            high = hit = False
            for lead, value in zip(range(len(trace), 0, -1), trace):
                now = _gate(value, limit, high)
                if now and not high:
                    starts += 1
                    if not hit and MIN_LEAD <= lead <= HORIZON:
                        hit = True
                        hits += 1
                        centered += abs(lead - (MIN_LEAD + HORIZON) / 2)
                high = now
        # Maximize event F1. Prefer more hits and margin from the window
        # boundaries on ties. No test records take part in this decision.
        rank = 2 * hits / (len(histories) + starts), hits, -centered
        if best is None or rank > best:
            winner, best = limit, rank
    return round(winner, 10)


def calibrate(profiles, coef):
    assert MAX_FALSE_STARTS == 0
    peak = [0.0] * len(METHODS)
    for key in blocks("calibrate"):
        for row in series(key, profiles, coef):
            peak = list(map(max, peak, row))
    anomaly = round(1.25 * peak[3], 8)
    signals = [[] for _ in METHODS]
    for key in cases("calibrate"):
        anomalous = False
        trace = []
        for row in series(key, profiles, coef):
            anomalous = _gate(row[3], anomaly, anomalous)
            trace.append((*row[:-1], row[-1] if anomalous else 0.0))
        for histories, values in zip(signals, zip(*trace)):
            histories.append(values)
    thresholds = [tuned_threshold(traces, limit * 1.25)
                  for traces, limit in zip(signals, peak)]
    if not all(limit > maximum for limit, maximum in zip(thresholds, peak)):
        raise RuntimeError("unmet calibration false alarm budget")
    return anomaly, thresholds


def build():
    profiles = fit_profiles()
    coef = fit(list(training_rows(profiles)))
    anomaly, thresholds = calibrate(profiles, coef)
    lines = ['"""Generated by train_health.py. Synthetic fixed-line data only."""', "",
             "PROFILES = {"]
    lines.extend(f'    "{k}": {v!r},' for k, v in profiles.items())
    lines.extend(["}", f"COEFFICIENTS = {coef!r}", f"ANOMALY_LIMIT = {anomaly}",
                  f"RISK_LIMIT = {thresholds[-1]}", "BASELINE_LIMITS = {"])
    lines.extend(f'    "{k}": {v},' for k, v in zip(METHODS[:-1], thresholds))
    return "\n".join([*lines, "}", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    artifact = build()
    if args.write:
        MODEL_PATH.write_text(artifact, encoding="utf-8", newline="\n")
    elif MODEL_PATH.read_text(encoding="utf-8") != artifact:
        raise SystemExit("generated model does not match frozen parameters")
    print(artifact)
