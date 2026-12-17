"""Summarize anonymous local cross-checks without exporting observations."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sys

HEADER = ["spacing_ratio", "lane", "unit", "skew_ms"]
MIN_ITEMS = 5
OMIT = "근거 부족"


def number(text, signed=False):
    if not text:
        return None
    if not re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,6})?", text):
        raise ValueError
    value = Decimal(text)
    if not signed and value <= 0:
        raise ValueError
    return abs(value)


def group(n):
    if n < MIN_ITEMS:
        return OMIT
    return "5~19건" if n < 20 else "20~99건" if n < 100 else "100건 이상"


def band(values, percentile, limits, labels):
    if len(values) < MIN_ITEMS:
        return OMIT
    # Nearest rank. Each column excludes its own missing values.
    p = sorted(values)[(len(values) * percentile - 1) // 100]
    return group(len(values)) + " · " + labels[sum(p >= threshold for threshold in limits)]


def match_status(values):
    if len(values) < MIN_ITEMS:
        return OMIT
    return group(len(values)) + " · " + ("불일치 있음" if "no" in values else "확인분 일치")


def summarize(rows):
    if next(rows, None) != HEADER:
        raise ValueError("열 이름과 순서를 확인하세요.")
    geometry, lanes, units, offsets = [], [], [], []
    for i, row in enumerate(rows, 2):
        if i > 100001:
            raise ValueError("한 번에 최대 10만 행을 입력하세요.")
        try:
            ratio, lane, unit, delta = (v.strip() for v in row)
            if lane not in ("", "yes", "no") or unit not in ("", "yes", "no"):
                raise ValueError
            if ratio:
                geometry.append(number(ratio))
            if lane:
                lanes.append(lane)
            if unit:
                units.append(unit)
            if delta:
                offsets.append(number(delta, signed=True))
        except (ValueError, InvalidOperation):
            raise ValueError(f"{i}행의 열 수와 값 형식을 확인하세요.") from None
    return {
        "중심 간격 / 평균 폭 중앙값": band(geometry, 50, (1, 2, 4), ("1 미만", "1~2 미만", "2~4 미만", "4 이상")),
        "호기 대응": match_status(lanes),
        "단위와 배율": match_status(units),
        "동일 사건 시각 차이 절댓값 p95": band(offsets, 95, (100, 1000, 5000),
                                            ("100ms 미만", "100ms~1초 미만", "1~5초 미만", "5초 이상")),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        with args.file.open(encoding="utf-8-sig", newline="") as stream:
            result = summarize(csv.reader(stream, strict=True))
    except (OSError, UnicodeError, csv.Error):
        print("로컬 UTF-8 CSV를 읽을 수 없습니다.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    for label, value in result.items():
        print(label, value, sep="　")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
