"""Score alarm episodes against synthetic fault flags or local maintenance records."""

import argparse
from array import array
import csv
from dataclasses import dataclass
import json
from operator import itemgetter
from pathlib import Path
from statistics import median


IDENTITY = ("run_id", "equipment_id")
RUNNING, ALARM, FAULT = 1, 2, 4


def _records(path, columns):
    """Keep paths, identifiers and row contents out of diagnostics."""
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            header = next(rows, [])
            if len(set(header)) != len(header) or not set(IDENTITY + columns) <= set(header):
                raise ValueError("CSV 열을 확인하세요. 필수 열 " + ", ".join(IDENTITY + columns))
            identity = itemgetter(*(header.index(name) for name in IDENTITY))
            fields = itemgetter(*(header.index(name) for name in columns))
            for row in rows:
                if not row:
                    continue
                if len(row) != len(header):
                    raise ValueError(f"{rows.line_num}행의 열 수와 식별자를 확인하세요.")
                key = identity(row)
                if not key[0] or not key[1] or key[0].strip() != key[0] or key[1].strip() != key[1]:
                    raise ValueError(f"{rows.line_num}행의 열 수와 식별자를 확인하세요.")
                yield rows.line_num, key, fields(row)
    except (OSError, UnicodeError, csv.Error):
        raise ValueError("로컬 CSV의 읽기 권한과 UTF-8 인코딩, 구분 기호를 확인하세요.") from None


def _tick(text, line):
    if not (text.isascii() and text.isdecimal() and len(text) <= 18 and (tick := int(text)) > 0):
        raise ValueError(f"{line}행의 시간은 1부터 시작하는 정수 초여야 합니다.")
    return tick


def _flag(text, line):
    if text.lower() in ("true", "1"):
        return True
    if text.lower() in ("false", "0"):
        return False
    raise ValueError(f"{line}행의 참·거짓 값을 확인하세요.")


@dataclass(slots=True)
class Window:
    start: int
    end: int
    label: str
    truncated: bool = False
    pending: bool = False
    onset: int = 0
    observed: int = 0
    running: int = 0
    first: int | None = None


def _maintenance(path):
    groups = {}
    for line, key, (start, end, label) in _records(path, ("start_tick", "end_tick", "label")):
        start, end = _tick(start, line), _tick(end, line)
        if start > end or label not in ("fault", "normal", "repair", "unverified"):
            raise ValueError(f"정비 CSV {line}행의 구간과 판정값을 확인하세요.")
        groups.setdefault(key, []).append(Window(start, end, label))
    if not groups:
        raise ValueError("정비 CSV에 확인 구간이 없습니다.")
    for windows in groups.values():
        windows.sort(key=lambda w: w.start)
        if any(a.end >= b.start for a, b in zip(windows, windows[1:])):
            raise ValueError("같은 실행·설비의 정비 구간이 겹칩니다.")
    return groups


def _samples(path, checks, seconds, alarms):
    # Known windows can be scored online, including interleaved machines.
    # Embedded labels require a second pass because lookback can move an onset.
    series = {}
    synthetic = not checks
    fields = ("tick", "running", "status") + (("injected_fault",) if synthetic else ())
    for line, key, row in _records(path, fields):
        cursor = series.get(key)
        if cursor is None:
            cursor = series[key] = (array("Q"), bytearray()) if synthetic else _Cursor(checks.get(key, ()))
        tick = _tick(row[0], line)
        previous = (cursor[0][-1] if cursor[0] else 0) if synthetic else cursor.tick
        if tick <= previous:
            raise ValueError(f"센서 CSV {line}행의 중복 또는 역순 시각을 확인하세요.")
        if previous:
            seconds["internal_missing"] += tick - previous - 1
        if row[2] not in ("normal", "warning", "critical"):
            raise ValueError(f"센서 CSV {line}행의 경보 상태를 확인하세요.")
        mask = RUNNING if _flag(row[1], line) else 0
        if row[2] != "normal":
            mask |= ALARM
        if synthetic:
            if _flag(row[3], line):
                mask |= FAULT
            cursor[0].append(tick)
            cursor[1].append(mask)
        else:
            cursor.score(tick, mask, seconds, alarms)
    if not series:
        raise ValueError("센서 CSV에 측정값이 없습니다.")
    return series


def _embedded(ticks, flags):
    """A missing sample on either fault boundary hides the actual transition."""
    windows = []
    for tick, mask in zip(ticks, flags):
        label = "fault" if mask & FAULT else "normal"
        gap = tick > (windows[-1].end + 1 if windows else 1)
        if gap and windows:
            windows[-1].truncated = True
        if gap or not windows or windows[-1].label != label:
            windows.append(Window(tick, tick, label, truncated=gap))
        else:
            windows[-1].end = tick
    windows[-1].pending = windows[-1].label == "fault"
    return windows


def _extend(windows, lookback):
    # Reserve each early-warning second once. Missing observations anywhere
    # in the resulting interval will exclude it from scoring.
    adjusted = []
    floor = 1
    for win in windows:
        if win.label == "fault":
            win.onset = win.start
            if not win.truncated:
                win.start = max(floor, win.start - lookback)
                while adjusted and adjusted[-1].end >= win.start:
                    if adjusted[-1].start < win.start:
                        adjusted[-1].end = win.start - 1
                        break
                    adjusted.pop()
        if win.label != "normal":
            floor = win.end + 1
        adjusted.append(win)
    return adjusted


@dataclass(slots=True)
class _Cursor:
    windows: list | tuple
    index: int = 0
    tick: int = 0
    mask: int = 0

    def score(self, tick, mask, seconds, alarms):
        windows, index = self.windows, self.index
        while index < len(windows) and windows[index].end < tick:
            index += 1
        self.index = index
        win = windows[index] if index < len(windows) and windows[index].start <= tick else None
        label = win.label if win else "unverified"
        active = bool(mask & RUNNING)
        if win:
            win.observed += 1
            win.running += active
        # Exposure classes are exclusive. A repair may itself be logged as idle.
        category = "idle" if not active and label in ("normal", "fault") else label
        seconds[category] += 1
        seconds["running"] += active
        if mask & ALARM:
            if tick != self.tick + 1:
                alarms["unknown_start"] += 1
                if category == "fault":
                    win.truncated = True
            elif self.mask & ALARM:
                alarms["continued_samples"] += 1
            else:
                alarms[category] += 1
                if category == "fault" and win.first is None:
                    win.first = tick
        self.tick, self.mask = tick, mask


def evaluate(data, maintenance=None, lookback=0):
    """Return aggregate counts only. Ticks and interval endpoints are inclusive."""
    if type(lookback) is not int or lookback < 0:
        raise ValueError("사전 탐지 시간은 0 이상의 정수 초로 입력하세요.")
    checks = _maintenance(maintenance) if maintenance is not None else {}
    for key, windows in checks.items():
        checks[key] = _extend(windows, lookback)
    labels = ("normal", "fault", "repair", "unverified", "idle")
    seconds = dict.fromkeys(labels, 0)
    seconds.update(running=0, internal_missing=0, missing_in_fault_windows=0)
    alarms = dict.fromkeys(labels, 0)
    alarms.update(unknown_start=0, continued_samples=0)
    events = dict(scored=0, detected=0, missed=0, incomplete=0, pending_repair=0,
                  idle_only=0, excluded_with_alarm=0)
    series = _samples(data, checks, seconds, alarms)
    if checks and series.keys().isdisjoint(checks):
        raise ValueError("두 CSV에 일치하는 실행·설비 식별자가 없습니다.")
    delays = []
    for key in checks or series:
        if checks:
            windows = checks[key]
        else:
            ticks, flags = series[key]
            windows = _extend(_embedded(ticks, flags), lookback)
            cursor = _Cursor(windows)
            for tick, mask in zip(ticks, flags):
                cursor.score(tick, mask, seconds, alarms)
        for win in windows:
            if win.label != "fault":
                continue
            missing = win.end - win.start + 1 - win.observed
            seconds["missing_in_fault_windows"] += missing
            if missing or win.truncated:
                events["incomplete"] += 1
            elif win.pending:
                events["pending_repair"] += 1
            elif not win.running:
                events["idle_only"] += 1
            else:
                events["scored"] += 1
                if win.first is not None:
                    events["detected"] += 1
                    delays.append(win.first - win.onset)
                else:
                    events["missed"] += 1
                continue
            events["excluded_with_alarm"] += win.first is not None

    return dict(
        source="maintenance" if checks else "injected_fault",
        lookback_s=lookback,
        sensor_series=len(series),
        unmatched_maintenance_series=len(checks.keys() - series.keys()),
        seconds=seconds, alarms=alarms, events=events,
        false_alarms_per_running_hour=(
            3600 * alarms["normal"] / seconds["normal"] if seconds["normal"] else None
        ),
        event_recall=events["detected"] / events["scored"] if events["scored"] else None,
        median_first_delay_s=median(delays) if delays else None,
        min_first_delay_s=min(delays, default=None),
        max_first_delay_s=max(delays, default=None),
        early_detections=sum(d < 0 for d in delays),
    )


def field_summary(result):
    """Only the totals needed for an external review of already recorded alarms."""
    if result["source"] != "maintenance":
        raise ValueError("현장 요약은 정비 확인 CSV가 필요합니다.")
    if result["unmatched_maintenance_series"]:
        raise ValueError("센서와 매칭되지 않은 정비 기록을 먼저 확인하세요.")
    events = result["events"]
    return {
        "verified_normal_seconds": result["seconds"]["normal"],
        "false_alarm_episodes": result["alarms"]["normal"],
        "scored_faults": events["scored"],
        "detected_faults": events["detected"],
        "excluded_faults": events["incomplete"] + events["pending_repair"] + events["idle_only"],
        "lookback_s": result["lookback_s"],
        "median_first_delay_s": result["median_first_delay_s"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="로컬 정비 이력과 설비별 경보 사건을 대조합니다.")
    parser.add_argument("data", type=Path, help="고정 라인의 센서 CSV")
    parser.add_argument("--maintenance", type=Path, help="별도 정비 확인 구간 CSV")
    parser.add_argument("--lookback", type=int, default=0, help="고장 시작 전 인정할 초 (기본 0)")
    parser.add_argument("--summary", action="store_true", help="정비 이력 대조용 집계 7개만 출력")
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.data, args.maintenance, args.lookback)
        if args.summary:
            result = field_summary(result)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
