"""Local evaluation of previously recorded one-second recommendations. Outputs totals only."""

import argparse
from collections import deque
import csv
from dataclasses import dataclass
from itertools import islice
import json
from pathlib import Path
from statistics import median


COLUMNS = ("run_id", "equipment_id", "tick", "state", "quality", "recommend")
STATES = ("normal", "running", "failure", "repair", "idle", "unknown")
OFF, HELD, RISING = range(3)


@dataclass
class History:
    alarms: deque
    tick: int = 0
    normal: int = 0
    failure: bool = False


def records(path):
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            if tuple(next(rows, ())) != COLUMNS:
                raise ValueError("CSV 필수 열과 순서를 확인하세요.")
            for row in rows:
                if len(row) != len(COLUMNS):
                    raise ValueError("CSV 열 개수를 확인하세요.")
                run, machine, tick, state, quality, flag = row
                if (not all(k.strip() and k.strip() == k for k in (run, machine))
                        or not tick.isascii() or not tick.isdecimal()
                        or len(tick) > 18 or int(tick) <= 0
                        or state not in STATES or quality not in ("ok", "bad")
                        or flag not in ("0", "1")):
                    raise ValueError("실행·설비 ID, 시각, 가동 상태, 센서 품질과 권고 값을 확인하세요.")
                yield (run, machine), int(tick), state, quality == "ok", flag == "1"
    except (OSError, UnicodeError, csv.Error):
        raise ValueError("CSV 읽기 권한, UTF-8 인코딩과 구분자를 확인하세요.") from None


def evaluate(path, horizon, minimum):
    """Require a complete lead window and the prior sample to identify fresh onsets."""
    if not (type(horizon) is int and type(minimum) is int and 1 <= minimum <= horizon <= 86400):
        raise ValueError("최소 선행시간과 관측 범위는 1초 이상 86400초 이하의 정수여야 합니다.")
    histories = {}
    leads = []
    failures = excluded = late_only = healthy = exposure = false_alarms = 0
    alarm_seconds = carried = repeated = 0
    for key, tick, state, good, flag in records(path):
        if key not in histories:
            histories[key] = History(alarms=deque(maxlen=horizon + 1))
        h = histories[key]
        if h.tick >= tick:
            raise ValueError("같은 실행과 설비 안에서 중복 또는 역순인 시각이 있습니다.")
        if tick > h.tick + 1:
            h.alarms.clear()
            h.normal = 0
            h.failure = False
        h.tick = tick
        if state == "failure":
            if h.failure:
                raise ValueError("고장은 확인된 시작 시각 한 행만 기록하세요.")
            failures += 1
            if len(h.alarms) < horizon + 1:
                excluded += 1
            else:
                # Keep the context sample for continuity only. A persistently
                # high signal has no new edge, but does impose an alarm burden.
                carried += h.alarms[1] == HELD
                starts = (horizon - i for i, level in enumerate(islice(h.alarms, 1, None))
                          if level == RISING)
                first = next(starts, None)
                if first is not None:
                    repeated += sum(1 for _ in starts)
                    if first >= minimum:
                        leads.append(first)
                    else:
                        late_only += 1
        h.failure = state == "failure"
        if not good or state not in ("normal", "running"):
            h.alarms.clear()
            h.normal = 0
            continue
        h.normal = h.normal + 1 if state == "normal" else 0
        healthy += state == "normal"
        # Only count a healthy decision point after observing its entire future horizon.
        if h.normal >= horizon + 1 and len(h.alarms) == horizon + 1:
            exposure += 1
            false_alarms += h.alarms[1] == RISING
            alarm_seconds += h.alarms[1] != OFF
        level = OFF
        if flag:
            level = RISING if h.alarms and h.alarms[-1] == OFF else HELD
        h.alarms.append(level)
    if not histories:
        raise ValueError("비어 있는 CSV입니다.")
    return dict(horizon_s=horizon, minimum_lead_s=minimum, failures=failures,
                excluded_failures=excluded, scored_failures=failures - excluded,
                timely=len(leads), late_only=late_only,
                no_new_warning=failures - excluded - len(leads) - late_only,
                median_lead_s=median(leads) if leads else None,
                carried_into_window=carried, additional_starts=repeated,
                healthy_good_s=healthy, eligible_normal_s=exposure,
                eligible_alarm_s=alarm_seconds,
                eligible_alarm_fraction=alarm_seconds / exposure if exposure else None,
                false_alarms=false_alarms,
                false_per_100h=360000 * false_alarms / exposure if exposure else None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("--horizon", type=int, required=True)
    parser.add_argument("--minimum", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.history, args.horizon, args.minimum)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
