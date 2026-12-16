"""Deterministic, accelerated wear experiment. A tick represents one simulated second.

Run this file to compare the one-class model with fixed per-channel 3σ limits
on held-out synthetic streams. Neither a diagnosis nor a remaining-life model.
"""

import json
import math
import random
from array import array
from bisect import insort
from collections import deque
from functools import lru_cache


# Nominal readings at 65% motor load. Order is also the physical flow of parts.
STATIONS = {
    "FEED-01": ("부품 공급", (39.0, 0.93, 67.0, 1.8)),
    "PRESS-02": ("압입 조립", (57.0, 1.35, 76.0, 8.4)),
    "PACK-03": ("자동 포장", (43.0, 0.78, 70.0, 2.6)),
}
METRICS = {
    "temp": ("온도", "°C", "냉각 상태와 온도 센서 점검을 요청하세요."),
    "vibration": ("진동", "mm/s", "베어링과 축 정렬 점검을 요청하세요."),
    "noise": ("소음", "dBA", "마찰음과 체결 상태 점검을 요청하세요."),
    "power": ("전력", "kW", "모터 부하와 전력 계측값 확인을 요청하세요."),
}
CAPACITY = 4
INITIAL_PHASE = (0.0, 0.25, 0.5)
CYCLE_SECONDS = 4


class _Drive:
    """Thermal lag is slower than the mechanical response to a shared load."""

    def __init__(self, nominal, seed):
        self.nominal = nominal
        self.rng = random.Random(seed)
        self.phase = self.rng.uniform(0, math.tau)
        self.heat = 0.65

    def load(self, tick, metered=False):
        """Running load draw, independent of the chosen intervention policy."""
        rand = self.rng.gauss
        load = 0.65 + 0.22 * math.sin(tick / 12 + self.phase) + rand(0, 0.052)
        if not metered:
            # Keep the random stream aligned with the four unsampled channels.
            for _ in range(4):
                rand(0, 1)
        return max(0.25, min(load, 1.0))

    def measure(self, tick, running, wear=0.0):
        t, v, n, p = self.nominal
        rand = self.rng.gauss
        # A blocked or starved station keeps its motor idling.
        load = self.load(tick, True)
        if not running:
            load = 0.08
        self.heat += (load - self.heat) / 25
        return (
            round(t + 5 * (self.heat - 0.65) + rand(0, 0.12) + 2.6 * wear**2, 2),
            round(v * (0.48 + 0.8 * load + 0.8 * wear) + rand(0, 0.035), 3),
            round(n + 7 * (load - 0.65) + rand(0, 0.34) + 3.5 * wear, 2),
            round(p * (0.22 + 1.2 * load + rand(0, 0.025) + 0.04 * wear), 3),
        )


def _healthy(nominal, seed, size):
    drive = _Drive(nominal, seed)
    # Include planned idle cycles. A healthy motor can cool while a neighbour
    # bottlenecks the line; that should not by itself be flagged as wear.
    for t in range(size):
        yield drive.measure(t, t % 128 < 64 or t % 9 < 3)


def _index(points, indices):
    """Split on the widest normalized axis. Leaves store training indices only."""
    x, y, z, w = zip(*(points[i] for i in indices))
    bounds = min(x), max(x), min(y), max(y), min(z), max(z), min(w), max(w)
    del x, y, z, w
    if len(indices) <= 16:
        # The 512 original sample IDs fit in unsigned shorts. Keep stable
        # tie ordering without retaining one Python int for each larger ID.
        return bounds, array("H", indices) if len(points) <= 65536 else tuple(indices)
    axis = max(range(4), key=lambda i: bounds[2 * i + 1] - bounds[2 * i])
    indices.sort(key=lambda i: points[i][axis])
    mid = len(indices) // 2
    return (bounds, axis, points[indices[mid]][axis],
            _index(points, indices[:mid]), _index(points, indices[mid:]))


def _search(node, points, point, best):
    """Exact 5-NN with stable ties, including points on a split boundary."""
    if len(node) == 2:
        indices = node[1]
        distance = math.dist
        limit = best[-1][0]
        for index in indices:
            d = distance(point, points[index])
            if d <= limit:
                insort(best, (d, index))
                best.pop()
                limit = best[-1][0]
        return
    _, axis, split, left, right = node
    if point[axis] >= split:
        left, right = right, left
    _search(left, points, point, best)
    radius = best[-1][0]
    if abs(point[axis] - split) > radius:
        return
    # The nearest possible point in the other box is a lower bound on
    # every training distance in that box. Keep ties in training order.
    x, y, z, w = point
    a, b, c, d, e, f, g, h = right[0]
    closest = (a if x < a else b if x > b else x,
               c if y < c else d if y > d else y,
               e if z < e else f if z > f else z,
               g if w < g else h if w > h else w)
    if math.dist(point, closest) <= math.nextafter(radius, math.inf):
        _search(right, points, point, best)


def _normalized_column(values, center, scale):
    # Sensor rounding repeats many coordinates. Keep a single exact float
    # for each reading, discarding the interning table after this column.
    unique = {}
    return tuple(unique.setdefault(x, (x - center) / scale) for x in values)


class _NormalProfile:
    """One-class 5-NN. Fit and calibrate once on separate healthy streams."""

    def __init__(self, nominal):
        from statistics import fmean, pstdev

        columns = list(zip(*_healthy(nominal, 71001, 512)))
        self.centers = tuple(map(fmean, columns))
        self.scales = tuple(map(pstdev, columns))
        for i, (center, scale) in enumerate(zip(self.centers, self.scales)):
            columns[i] = _normalized_column(columns[i], center, scale)
        self.points = tuple(zip(*columns))
        del columns
        self.index = _index(self.points, list(range(len(self.points))))
        calibration = _healthy(nominal, 71002, 256)
        distances = sorted(self._nearest(self.normalize(row))[0] for row in calibration)
        self.limit = distances[math.ceil(0.99 * len(distances)) - 1]

    def normalize(self, row):
        x, y, z, w = row
        a, b, c, d = self.centers
        sx, sy, sz, sw = self.scales
        return (x - a) / sx, (y - b) / sy, (z - c) / sz, (w - d) / sw

    def _nearest(self, point):
        best = [(math.inf, -1)] * 5
        _search(self.index, self.points, point, best)
        return math.fsum(d for d, _ in best) / len(best), best

    def distance(self, row):
        point = self.normalize(row)
        distance, best = self._nearest(point)
        nearest = [self.points[i] for _, i in best]
        residuals = [x - math.fsum(values) / len(best) for x, values in zip(point, zip(*nearest))]
        driver = max(range(len(row)), key=lambda i: abs(residuals[i]))
        return distance, driver, residuals[driver] * self.scales[driver]


@lru_cache(maxsize=len(STATIONS))
def _profile(station_id):
    return _NormalProfile(STATIONS[station_id][1])


class _Monitor:
    """Only sensor values enter the detector. No plant state or fault labels."""

    def __init__(self, station_id):
        self.model = _profile(station_id)
        self.history = deque(maxlen=6)

    def observe(self, row):
        distance, index, delta = self.model.distance(row)
        ratio = distance / self.model.limit
        smoothed = 0.45 * ratio + 0.55 * (self.history[-1] if self.history else 0)
        self.history.append(smoothed)
        # Distance index, NOT a probability. Ratios of 1 and 4 map to 50 and 80.
        score = round(100 * smoothed / (1 + smoothed), 1)
        status = "critical" if score >= 80 else "warning" if score >= 50 else "normal"
        driver = tuple(METRICS)[index]
        name, unit, advice = METRICS[driver]
        eta = None
        if status == "normal":
            reason, advice = "정상 운전 범위", "측정 추이를 계속 관찰하세요."
        else:
            reason = f"유사한 정상 운전 대비 {name} {delta:+.2f} {unit}"
            if status == "critical":
                eta = 0
            elif len(self.history) == 6:
                # Least-squares slope over the last six measured distance ratios.
                slope = sum((i - 2.5) * v for i, v in enumerate(self.history)) / 17.5
                if slope > 0.03:
                    eta = math.ceil((4 - smoothed) / slope)
        return dict(score=score, status=status, driver=driver, reason=reason,
                    advice=advice, eta=eta)


class Factory:
    """Three stations, finite buffers and a single accelerated bearing-wear scenario."""

    def __init__(self, seed=42):
        self.tick = 0
        self.buffers = [2, 2]
        self.cycles = [0, 0, 0]
        self.phase = list(INITIAL_PHASE)
        self.drives = {sid: _Drive(nominal, f"{seed}/{sid}")
                       for sid, (_, nominal) in STATIONS.items()}
        self.monitors = {sid: _Monitor(sid) for sid in STATIONS}
        self.faults = {}

    def inject(self, station_id):
        if station_id not in STATIONS:
            raise ValueError(station_id)
        self.faults.setdefault(station_id, self.tick)

    def repair(self, station_id):
        if station_id not in STATIONS:
            raise ValueError(station_id)
        if self.faults.pop(station_id, None) is not None:
            self.monitors[station_id] = _Monitor(station_id)

    def step(self):
        self.tick += 1
        stations = []
        # Downstream first. A part leaves its input buffer only at transfer.
        for i, sid in reversed(list(enumerate(STATIONS))):
            blocked = i < 2 and self.buffers[i] >= CAPACITY
            starved = i > 0 and self.buffers[i - 1] == 0
            running = not blocked and not starved
            age = self.tick - self.faults.get(sid, self.tick)
            wear = min(1.5, age / 24)
            if running:
                self.phase[i] += 1 / (CYCLE_SECONDS * (1 + wear**2))
                if self.phase[i] >= 1:
                    self.phase[i] -= 1
                    self.cycles[i] += 1
                    if i > 0:
                        self.buffers[i - 1] -= 1
                    if i < 2:
                        self.buffers[i] += 1
            row = self.drives[sid].measure(self.tick, running, wear)
            stations.append(dict(id=sid, name=STATIONS[sid][0], running=running,
                                 fault=sid in self.faults, cycles=self.cycles[i],
                                 phase=round(self.phase[i], 5), **dict(zip(METRICS, row)),
                                 **self.monitors[sid].observe(row)))
        # Healthy stations share a fixed takt and never starve with the initial buffers.
        nominal = int(INITIAL_PHASE[-1] + self.tick / CYCLE_SECONDS)
        return dict(tick=self.tick, nominal=nominal, stations=stations[::-1], buffers=self.buffers.copy(),
                    fed=self.cycles[0], produced=self.cycles[-1])


def evaluate():
    """Score every observation on paired, held-out traces with known fault onsets."""
    from statistics import median

    labels = ("knn", "three_sigma")
    stats = {key: dict(false_positives=0, true_positives=0, delays=[]) for key in labels}
    positives = negatives = trials = 0
    for seed in range(4):
        for target in STATIONS:
            factory = Factory(seed=25700 + seed)
            onset = 64 + seed * 13
            first = {}
            trials += 1
            for t in range(onset + 90):
                if t == onset:
                    factory.inject(target)
                for station in factory.step()["stations"]:
                    row = tuple(station[k] for k in METRICS)
                    z = _profile(station["id"]).normalize(row)
                    alerts = (station["score"] >= 50, any(abs(x) > 3 for x in z))
                    if station["fault"]:
                        positives += 1
                    else:
                        negatives += 1
                    for key, alert in zip(labels, alerts):
                        if alert and station["fault"]:
                            stats[key]["true_positives"] += 1
                            first.setdefault(key, t - onset + 1)
                        elif alert:
                            stats[key]["false_positives"] += 1
            for key, delay in first.items():
                stats[key]["delays"].append(delay)
    for model in stats.values():
        delays = model.pop("delays")
        model.update(detected_trials=len(delays), median_delay_s=median(delays) if delays else None,
                     recall=round(model["true_positives"] / positives, 4),
                     false_positive_rate=round(model["false_positives"] / negatives, 4))
    return dict(synthetic=True, trials=trials, positive_samples=positives,
                negative_samples=negatives, **stats)


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
