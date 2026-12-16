"""Local summary of elapsed maintenance stages. No site or event IDs in the CSV."""

import argparse
from array import array
from bisect import bisect_right
import csv
from itertools import accumulate
import json
from pathlib import Path


COLUMNS = ("decision", "decision_s", "isolated_s", "repair_start_s", "repair_end_s", "resumed_s")
DECISIONS = ("approved", "rejected", "pending", "unknown")
ISOLATION = ("before_approval", "at_approval", "during_wait", "at_repair_start",
             "approval_and_start_tied", "unknown")
INTERVALS = ("to_approval", "approval_to_start", "repair", "end_to_resume",
             "production_stop", "to_resume")
LIMITS = (60, 300, 900, 3600, 14400)


def _time(value):
    if not value:
        return None
    if len(value) > 12 or not value.isascii() or not value.isdecimal():
        raise ValueError("경과 초는 음수가 아닌 정수로 입력하고 모르는 시각은 비워 두세요.")
    return int(value)


def _check_order(at, stop, start, end, resumed):
    # Approval and isolation may occur in either order, even with missing stages.
    last = max(at or 0, stop or 0)
    for value in (start, end, resumed):
        if value is not None:
            if value < last:
                raise ValueError("승인·설비 정지·작업 시작·작업 종료·생산 재개 순서를 확인하세요.")
            last = value


def records(path):
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            if tuple(next(rows, ())) != COLUMNS:
                raise ValueError("CSV 열과 순서를 확인하세요. 식별자와 날짜는 넣지 않습니다.")
            for row in rows:
                if len(row) != len(COLUMNS) or row[0] not in DECISIONS:
                    raise ValueError("열 개수와 결정 상태를 확인하세요.")
                decision = row[0]
                at, stop, start, end, resumed = map(_time, row[1:])
                if decision in ("pending", "unknown") and at is not None:
                    raise ValueError("결정이 없거나 모르면 결정 시각은 비워 두세요.")
                if decision in ("pending", "rejected") and any(v is not None for v in (start, end, resumed)):
                    raise ValueError("보류·기각한 권고에 정비 실적을 연결하지 마세요.")
                _check_order(at, stop, start, end, resumed)
                yield decision, at, stop, start, end, resumed
    except (OSError, UnicodeError, csv.Error):
        raise ValueError("CSV 읽기 권한, UTF-8 인코딩과 구분자를 확인하세요.") from None


def _phase(at, stop, start):
    if None in (at, stop, start):
        return "unknown"
    if stop < at:
        return "before_approval"
    if stop == at:
        return "approval_and_start_tied" if at == start else "at_approval"
    return "at_repair_start" if stop == start else "during_wait"


def _count(n):
    return ("<5", "5–9", "10–24", "25–49", "50–99", "100+")[bisect_right((5, 10, 25, 50, 100), n)]


def _band(seconds):
    return ("<1m", "1–<5m", "5–<15m", "15–<60m", "1–<4h", "4h+")[
        bisect_right(LIMITS, seconds)]


class _Banded:
    # For an even median, averaging this cap with zero still reaches the
    # highest band. Clamping at the band boundary itself would be incorrect.
    CAP = 2 * LIMITS[-1]

    def __init__(self):
        self.values = array("H")
        self.counts = None
        self.n = 0

    def append(self, seconds):
        if seconds > self.CAP:
            seconds = self.CAP
        self.n += 1
        if self.counts is None:
            self.values.append(seconds)
            if self.n == self.CAP:
                # Stay compact on small files and bound storage on large ones.
                self.counts = array("Q", [0]) * (self.CAP + 1)
                for value in self.values:
                    self.counts[value] += 1
                self.values = None
        else:
            self.counts[seconds] += 1


def _summarize(values, total, coarse):
    n = values.n if coarse else len(values)
    count = _count if coarse else int
    result = dict(observed=count(n), missing=count(total - n), median=None, p90=None)
    if n and (not coarse or n >= 5):
        convert = _band if coarse else float
        indices = ((n - 1) // 2, n // 2, (9 * n - 1) // 10)
        if coarse and values.counts is not None:
            cumulative = array("Q", accumulate(values.counts))
            lower, upper, p90 = (bisect_right(cumulative, i) for i in indices)
        else:
            ordered = sorted(values.values if coarse else values)
            lower, upper, p90 = (ordered[i] for i in indices)
        result.update(median=convert((lower + upper) / 2), p90=convert(p90))
    return result


def evaluate(path, coarse=False):
    decisions = dict.fromkeys(DECISIONS, 0)
    isolation = dict.fromkeys(ISOLATION, 0)
    samples = {key: _Banded() if coarse else array("Q") for key in INTERVALS}
    approval, wait, repair, restart, downtime, elapsed = (group.append for group in samples.values())
    for decision, at, stop, start, end, resumed in records(path):
        decisions[decision] += 1
        if decision != "approved":
            continue
        isolation[_phase(at, stop, start)] += 1
        if at is not None:
            approval(at)
            if start is not None:
                wait(start - at)
        if start is not None and end is not None:
            repair(end - start)
        if resumed is not None:
            elapsed(resumed)
            if end is not None:
                restart(resumed - end)
            if stop is not None:
                downtime(resumed - stop)
    if not any(decisions.values()):
        raise ValueError("비어 있는 CSV입니다.")
    durations = {key: _summarize(values, decisions["approved"], coarse)
                 for key, values in samples.items()}
    if coarse:
        decisions = {k: _count(n) for k, n in decisions.items()}
        isolation = {k: _count(n) for k, n in isolation.items()}
    return dict(units="bands" if coarse else "seconds", decisions=decisions,
                approved_intervals=durations, approved_stop_phase=isolation)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("--coarse", action="store_true", help="Bin counts and times, hide timings for n < 5")
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.history, args.coarse)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
