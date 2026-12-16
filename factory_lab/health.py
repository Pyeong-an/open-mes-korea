"""Online, causal 1 Hz monitor for the synthetic fixed line. No labels or clocks as features."""

from collections import deque
from math import exp

from engine import METRICS

VERSION = "health-lab-1"
HORIZON = 30
WINDOW = 9
UNITS = tuple(field[1] for field in METRICS.values())
# Physical plausibility for this rig only. No automatic unit conversion.
LIMITS = ((-20, 150), (0, 12), (0, 130), (0, 45))
HOLDS = {
    "warmup": "측정값을 9회 연속 수집하는 중입니다.",
    "time": "시각은 양의 정수 초여야 합니다.",
    "reversed": "시각이 이전 측정보다 이릅니다.",
    "duplicate": "같은 시각의 측정값이 중복되었습니다.",
    "gap": "측정 사이에 공백이 있습니다.",
    "unit": "센서 단위가 학습 조건과 다릅니다.",
    "missing": "센서 측정값이 누락되었습니다.",
    "range": "측정값이 유효 범위를 벗어났습니다.",
    "stuck": "같은 값이 6회 이상 이어진 센서가 있습니다.",
}


def _quality(row, units=UNITS):
    if not isinstance(units, (tuple, list)) or tuple(units) != UNITS:
        return "unit"
    if not isinstance(row, (tuple, list)) or len(row) != 4 or None in row:
        return "missing"
    for x, (low, high) in zip(row, LIMITS):
        if type(x) not in (float, int) or not low <= x <= high:
            return "range"
    return None


def _median(a, b, c):
    return max(min(a, b), min(max(a, b), c))


def _point(profile, row):
    t, v, n, p = row
    (a, b, sv), (c, d, sn), nominal_kw = profile
    # Excess vibration and sound at this power draw, in healthy residual SDs.
    rv, rn = (v - a - b * p) / sv, (n - c - d * p) / sn
    # Compare different station sizes on a common scale. Convert both residuals
    # back to fractions of the nominal power swing. Vibration gets twice the
    # weight of the noisier acoustic channel.
    level = (2 * rv * sv / b + rn * sn / d) / (3 * nominal_kw)
    return level, t, p < nominal_kw / 2, rv, rn


def _window(points):
    # The baseline and model use the same trimmed mean and discard both extrema.
    values = [x[0] for x in points]
    values.sort()
    return sum(values[1:-1]) / (WINDOW - 2), values[-2] - values[1]


def _features(points, window=None):
    level, spread = window or _window(points)
    a, b, c, _, _, _, x, y, z = points
    slope = _median(x[0], y[0], z[0]) - _median(a[0], b[0], c[0])
    heat = _median(x[1], y[1], z[1]) - _median(a[1], b[1], c[1])
    idle = sum(r[2] for r in points) / WINDOW
    return level, spread, slope, heat, idle, idle * level, level * slope


def _probability(coef, features):
    logit = coef[0] + sum(w * x for w, x in zip(coef[1:], features))
    return 1 / (1 + exp(min(600, -logit)))


def _gate(score, limit, active):
    """Half the activation threshold is required to keep an alarm open."""
    return score >= (limit / 2 if active else limit)


class Health:
    """One instance per uninterrupted equipment history. Replace on repair/start."""

    __slots__ = ("sid", "profile", "tick", "rows", "points", "duration", "high")

    def __init__(self, station_id):
        from health_model import PROFILES

        self.sid = station_id
        self.profile = PROFILES[station_id]
        self.tick = self.duration = 0
        self.high = False
        self.rows = deque(maxlen=WINDOW)
        self.points = deque(maxlen=WINDOW)

    def dump(self):
        return dict(station=self.sid, model=VERSION, tick=self.tick, rows=list(self.rows),
                    duration=self.duration, high=self.high)

    @classmethod
    def restore(cls, station_id, state):
        obj = cls(station_id)
        rows, tick, duration, high = (state[k] for k in ("rows", "tick", "duration", "high"))
        if (state["model"] != VERSION or state["station"] != station_id
                or type(tick) is not int or type(duration) is not int or type(high) is not bool
                or not isinstance(rows, list) or not len(rows) <= min(tick, WINDOW)
                or not 0 <= duration <= tick or (duration and len(rows) != WINDOW)
                or (high and not duration) or any(_quality(row) for row in rows)):
            raise ValueError("예측 기록이 모델 또는 설비와 일치하지 않습니다.")
        obj.tick, obj.duration, obj.high = tick, duration, high
        obj.rows.extend(map(tuple, rows))
        obj.points.extend(_point(obj.profile, row) for row in rows)
        return obj

    def _hold(self, quality):
        if quality != "warmup":
            self.rows.clear()
            self.points.clear()
        self.duration = 0
        self.high = False
        return quality

    def _update(self, tick, row, units, level_only):
        """Advance one stream, returning its trimmed level or a hold reason."""
        import health_model as model

        if type(tick) is not int or tick < 1:
            return self._hold("time")
        if tick <= self.tick:
            return self._hold("duplicate" if tick == self.tick else "reversed")
        gap = self.tick and tick != self.tick + 1
        self.tick = tick
        quality = _quality(row, units)
        if quality or gap:
            return self._hold(quality or "gap")
        row = tuple(row)
        self.rows.append(row)
        self.points.append(_point(self.profile, row))
        if len(self.rows) >= 6:
            prev = self.rows[-2]
            for i, x in enumerate(row):
                if prev[i] == x and all(self.rows[-j][i] == x for j in range(3, 7)):
                    return self._hold("stuck")
        if len(self.rows) < WINDOW:
            return self._hold("warmup")

        window = _window(self.points)
        level = window[0]
        anomaly = _gate(level, model.ANOMALY_LIMIT, self.duration)
        self.duration = self.duration + 1 if anomaly else 0
        if level_only:
            self.high = _gate(level, model.BASELINE_LIMITS["level"], self.high)
        elif anomaly:
            prob = _probability(model.COEFFICIENTS, _features(self.points, window))
            self.high = _gate(prob, model.RISK_LIMIT, self.high)
        else:
            self.high = False
        return level

    def alarm(self, tick, row, units=UNITS, *, level_only=False):
        """Policy replay only. Use one dedicated monitor per station and rule."""
        self._update(tick, row, units, level_only)
        return self.high

    def observe(self, tick, row, units=UNITS):
        from health_model import ANOMALY_LIMIT

        level = self._update(tick, row, units, False)
        if isinstance(level, str):
            advice = ("측정값을 더 기다리세요." if level == "warmup"
                      else "데이터 수집 경로와 센서를 먼저 확인하세요.")
            return dict(status="hold", risk="unknown", quality=level, anomaly=False,
                        recommend=False, score=None, horizon_s=HORIZON, duration_s=0,
                        driver=None, reason=HOLDS[level], advice=advice, model=VERSION)
        anomaly = self.duration > 0
        level = max(0, level)
        score = round(100 * level / (ANOMALY_LIMIT + level), 1)
        driver = None
        reason, advice = "부하 대비 정상 범위", "추이를 계속 관찰하세요."
        if anomaly:
            # Present the strongest channel across this window. This identifies
            # a discrepancy, not a diagnosed physical root cause.
            i = 1 if sum(r[3] - r[4] for r in self.points) >= 0 else 2
            driver = "vibration" if i == 1 else "noise"
            name, unit, advice = METRICS[driver]
            a, b, sigma = self.profile[i - 1]
            center = a + b * row[3]
            lo, hi = center - 3 * sigma, center + 3 * sigma
            reason = f"{name} {row[i]:.2f} {unit} · 부하별 정상 범위 {lo:.2f}~{hi:.2f} {unit}"
        result = dict(status="critical" if self.high else "warning" if anomaly else "normal",
                      risk="high" if self.high else "watch" if anomaly else "low",
                      quality="ok", anomaly=anomaly, recommend=self.high, score=score,
                      horizon_s=HORIZON, duration_s=self.duration, driver=driver,
                      reason=reason, advice=advice, model=VERSION)
        # Only flag the previous point after seeing a return to baseline.
        # This retrospective note never alters a score or recommendation.
        if (abs(self.points[-2][0]) > 4 * ANOMALY_LIMIT
                and abs(self.points[-3][0]) < ANOMALY_LIMIT
                and abs(self.points[-1][0]) < ANOMALY_LIMIT):
            result["spike_tick"] = tick - 1
        return result
