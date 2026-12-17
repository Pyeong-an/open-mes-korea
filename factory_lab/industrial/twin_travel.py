"""로컬 CSV에서 동일 운반 구간의 예상·실측 시간과 대기 사유를 대조합니다."""

import argparse
from collections import Counter
import csv
from pathlib import Path
import re
import sys

HEADER = ["phase", "expected_wait", "observed_wait", "expected_s", "observed_s"]
PHASE = {"loaded": "적재", "empty": "공차"}
WAIT = {"none": "없음", "crossing": "통로", "shared": "배차", "unknown": "미확인"}
RATIO = ("80% 미만", "80~95% 미만", "95~105% 미만", "105~125% 미만", "125% 이상")
ERROR = ("5% 미만", "5~15% 미만", "15~30% 미만", "30% 이상")
OMIT = "근거 부족"
MIN_ROWS = 5
TAIL_ROWS = 20


def micros(value):
    """Accept positive decimal seconds only. Keep threshold ties exact."""
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,6})?", value):
        raise ValueError
    seconds, _, fraction = value.partition(".")
    result = int(seconds) * 1_000_000 + int(fraction.ljust(6, "0"))
    if not result:
        raise ValueError
    return result


def bands(expected, observed):
    """Bins of elapsed time ratio and absolute error relative to the estimate."""
    ratio = sum(100 * observed >= p * expected for p in (80, 95, 105, 125))
    error = sum(100 * abs(observed - expected) >= p * expected for p in (5, 15, 30))
    return ratio, error


def quantile(histogram, labels, n, percent):
    rank = (n * percent + 99) // 100
    for index, label in enumerate(labels):
        rank -= histogram[index]
        if rank <= 0:
            return label
    raise AssertionError("invalid histogram")


def summarize(rows):
    """Keep bounded histograms only. Never emit margins exposing suppressed cells."""
    if next(rows, None) != HEADER:
        raise ValueError("CSV 열 이름과 순서를 확인하세요.")
    groups = {}
    for number, row in enumerate(rows, 2):
        try:
            phase, planned, actual, expected, observed = (v.strip() for v in row)
            if phase not in PHASE or planned not in WAIT or actual not in WAIT:
                raise ValueError
            ratio, error = bands(micros(expected), micros(observed))
        except ValueError:
            raise ValueError(f"{number}행의 열 수와 허용값을 확인하세요.") from None
        key = phase, planned, actual
        if key not in groups:
            groups[key] = Counter(), Counter()
        ratios, errors = groups[key]
        ratios[ratio] += 1
        errors[error] += 1

    result = []
    for (phase, planned, actual), (ratios, errors) in sorted(groups.items()):
        n = sum(ratios.values())
        if n < MIN_ROWS:
            continue
        size = "5~19건" if n < TAIL_ROWS else "20~99건" if n < 100 else "100건 이상"
        middle = quantile(ratios, RATIO, n, 50)
        tail = quantile(errors, ERROR, n, 95) if n >= TAIL_ROWS else OMIT
        result.append((PHASE[phase], WAIT[planned], WAIT[actual], size, middle, tail))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="로컬 UTF-8 CSV")
    args = parser.parse_args()
    try:
        if str(args.file).startswith(("\\\\", "//")) or not args.file.is_file():
            raise OSError
        with args.file.open(encoding="utf-8-sig", newline="") as stream:
            result = summarize(csv.reader(stream, strict=True))
    except (OSError, UnicodeError, csv.Error):
        print("로컬 UTF-8 CSV를 읽을 수 없습니다.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    if not result:
        print(OMIT)
        return 0
    print("운반 | 예상 대기 | 관측 대기 | 건수 | 실측/예상 p50 | 예상 대비 절대오차율 p95")
    for row in result:
        print(" | ".join(row))
    print("5건 미만 조합은 숨김 · p95는 20건부터 표시")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
