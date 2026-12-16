"""Local evaluation of previously recorded one-second recommendations. Outputs totals only."""

import argparse
import csv
from dataclasses import dataclass, field
import json
from pathlib import Path
from statistics import median


COLUMNS = ("run_id", "equipment_id", "tick", "state", "quality", "recommend")
STATES = ("normal", "running", "failure", "repair", "idle", "unknown")
OFF, HELD, RISING = range(3)


@dataclass(slots=True)
class History:
    # Store one byte per evaluated second. The context sample before the
    # window establishes the previous flag but has no level of its own.
    alarms: bytearray = field(default_factory=bytearray)
    oldest: int = 0
    previous: bool | None = None
    tick: int = 0
    normal: int = 0
    failure: bool = False

    def clear(self):
        self.alarms.clear()
        self.oldest = self.normal = 0
        self.previous = None

    def first_lead(self):
        """Search the two chronological parts of a full circular buffer."""
        pos = self.alarms.find(RISING, self.oldest)
        if pos >= 0:
            return len(self.alarms) - pos + self.oldest
        pos = self.alarms.find(RISING, 0, self.oldest)
        return self.oldest - pos if pos >= 0 else None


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
                if (not run or run.strip() != run or not machine or machine.strip() != machine
                        or not tick.isascii() or not tick.isdecimal()
                        or len(tick) > 18 or (second := int(tick)) <= 0
                        or state not in STATES or quality not in ("ok", "bad")
                        or flag not in ("0", "1")):
                    raise ValueError("실행·설비 ID, 시각, 가동 상태, 센서 품질과 권고 값을 확인하세요.")
                yield (run, machine), second, state, quality == "ok", flag == "1"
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
        h = histories.get(key)
        if h is None:
            histories[key] = h = History()
        if h.tick >= tick:
            raise ValueError("같은 실행과 설비 안에서 중복 또는 역순인 시각이 있습니다.")
        if tick > h.tick + 1:
            h.clear()
            h.failure = False
        h.tick = tick
        if state == "failure":
            if h.failure:
                raise ValueError("고장은 확인된 시작 시각 한 행만 기록하세요.")
            failures += 1
            if len(h.alarms) < horizon:
                excluded += 1
            else:
                # Keep the context sample for continuity only. A persistently
                # high signal has no new edge, but does impose an alarm burden.
                carried += h.alarms[h.oldest] == HELD
                first = h.first_lead()
                if first is not None:
                    repeated += h.alarms.count(RISING) - 1
                    if first >= minimum:
                        leads.append(first)
                    else:
                        late_only += 1
        h.failure = state == "failure"
        if not good or state not in ("normal", "running"):
            h.clear()
            continue
        h.normal = h.normal + 1 if state == "normal" else 0
        healthy += state == "normal"
        if h.previous is None:
            h.previous = flag
            continue
        level = (HELD if h.previous else RISING) if flag else OFF
        h.previous = flag
        if len(h.alarms) < horizon:
            h.alarms.append(level)
        else:
            # Count the outgoing second only with a complete healthy future.
            i = h.oldest
            if h.normal > horizon:
                exposure += 1
                false_alarms += h.alarms[i] == RISING
                alarm_seconds += h.alarms[i] != OFF
            h.alarms[i] = level
            h.oldest = 0 if i + 1 == horizon else i + 1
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
