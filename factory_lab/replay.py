"""Read DASCEN-LF event logs. Public downloads are an explicit CLI operation only."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
from pathlib import Path
import re
from urllib.request import urlopen

# Patrick Jordan et al., iwb/TUM, DASCEN-LF, CC BY 4.0. See REPLAY.md.
REVISION = "ab8f9fec35f3c210fcc248829944074b046dbe32"
SCENARIOS = {
    "01_line_3ws_auto_mix": "81bdb1bcc31229ca848a233949757a609c5aae9c9bbb6058a2cf2a666d39f72d",
    "02_wshop_4ws_man_HD": "96bc28201b4efacfa1b4ad39bd99a031e07d110f52ce36a53436a0a82323758f",
    "03_line_5ws_auto_HD": "de111b38c267d07b2157da51faa831d77d95b32428178f4dc53bb18f94bb075d",
    "04_wshop_5ws_man_HD": "b596c40a1091cdd9126df69d70917c3983ed037a5a96bf022be882eeb34b350c",
    "05_wshop_5ws_auto_mix": "4c73a984196026e18dd7ee04bc612337aa6403ce9236e48751eabe6ba471066e",
    "06_line_5ws_man_mix": "e0323f79f31976467a2f88329f1d8860b4272761ecc4a934ab47930673482590",
}
MAX_BYTES = 640 * 1024
FIELDS = "fauf,materialnummer,menge,arbeitsstation,eventtyp,zustand,zeitstempel,tag_id".split(
    ","
)
KINDS = ("Generation", "Entry", "Exit")
STAMP = re.compile(
    r"(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(Z|[+-]\d\d(?::\d\d)?)"
)


def timestamp(value):
    # The files use +01 and variable-length fractions. Normalize for Python 3.10.
    match = STAMP.fullmatch(value)
    if not match:
        raise ValueError()
    base, fraction, offset = match.groups()
    if offset == "Z":
        offset = "+00:00"
    if len(offset) == 3:
        offset += ":00"
    if int(offset[-2:]) >= 60:
        raise ValueError()
    stamp = datetime.fromisoformat(base + "." + (fraction or "").ljust(6, "0") + offset)
    return stamp.astimezone(timezone.utc)


def sample():
    """Synthetic demonstration only. Include a duplicate, a reversed pair and a test tag."""
    rows = [",".join(FIELDS)]
    for n in range(8):
        for station, kind, second in (
            ("투입", "Generation", 0),
            ("조립", "Entry", 1),
            ("조립", "Exit", 8),
            ("검사", "Entry", 9),
            ("검사", "Exit", 12),
        ):
            m, s = divmod(n * 9 + second, 60)
            order = "Test" if n == 4 else f"PO-{n // 2 + 1:02d}"
            rows.append(
                f"{order},와셔,1,{station},{kind},예시,2025-01-07 08:{m:02d}:{s:02d}+09,W{n:02d}"
            )
    rows[7], rows[8] = rows[8], rows[7]
    rows.insert(15, rows[14])
    rows.pop(-2)
    return "\n".join(rows)


def parse(text):
    if (
        not isinstance(text, str)
        or len(text) > MAX_BYTES
        or len(text.encode()) > MAX_BYTES
    ):
        raise ValueError("UTF-8 CSV 파일은 640 KiB 이하로 선택하세요.")
    reader = csv.reader(
        io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True
    )
    if next(reader, []) != FIELDS:
        raise ValueError("DASCEN-LF 원본 CSV의 열 이름과 순서를 확인하세요.")
    digest = sha256(text.encode()).hexdigest()
    scenario = next(
        (name for name, expected in SCENARIOS.items() if digest == expected), None
    )
    rows, seen = [], set()
    previous = None
    for line in reader:
        if not line:
            continue
        if len(rows) >= 6000:
            raise ValueError("한 번에 6,000행까지 읽을 수 있습니다.")
        if len(line) != len(FIELDS) or any(
            len(v) > 128 or not v.isprintable() for v in line
        ):
            raise ValueError(f"{reader.line_num}행의 열 수와 문자열을 확인하세요.")
        order, part, qty, station, kind, _, raw_time, tag = line
        if (
            not all(v.strip() for v in (order, part, station, tag))
            or not re.fullmatch("[0-9]{1,8}", qty)
            or kind not in KINDS
        ):
            raise ValueError(
                f"{reader.line_num}행의 주문·부품·수량·지점·이벤트·태그를 확인하세요."
            )
        try:
            at = timestamp(raw_time)
        except (ValueError, OverflowError) as exc:
            raise ValueError(
                f"{reader.line_num}행에 시간대를 포함한 시각이 필요합니다."
            ) from exc
        flags = []
        if previous and at < previous:
            flags.append("reversed")
        previous = at
        if "test" in order.lower():
            flags.append("test")
        elif scenario and not re.fullmatch(r"PO-(0[1-9]|10)", order):
            flags.append("unexpected")
        if int(qty) == 0:
            flags.append("zero")
        identity = tuple(line)
        if identity in seen:
            flags.append("duplicate")
        seen.add(identity)
        rows.append(
            dict(
                source=reader.line_num,
                order=order,
                part=part,
                station=station,
                kind=kind,
                tag=tag,
                qty=int(qty),
                at=at,
                timestamp=raw_time,
                flags=flags,
            )
        )
    if not rows:
        raise ValueError("재생할 기록이 없습니다.")
    rows.sort(key=lambda row: row["at"])  # Stable for simultaneous observations.
    start = rows[0]["at"]
    opened = {}
    for row in rows:
        elapsed = row.pop("at") - start
        row["ms"] = (
            elapsed.days * 86400 + elapsed.seconds
        ) * 1000 + elapsed.microseconds / 1000
        # Generation may represent a new component, not necessarily a station entry.
        # Flag suspicious observations without removing or fabricating any events.
        if "duplicate" in row["flags"]:
            continue
        key = (row["order"], row["part"], row["tag"], row["station"])
        if row["kind"] == "Entry":
            if key in opened:
                row["flags"].append("repeat")
            else:
                opened[key] = row
        elif row["kind"] == "Exit":
            if opened.pop(key, None) is None:
                row["flags"].append("noEntry")
    for row in opened.values():
        row["flags"].append("noExit")
    summary = dict(
        rows=len(rows),
        duration_ms=rows[-1]["ms"],
        orders=len({r["order"] for r in rows}),
        events=dict(Counter(r["kind"] for r in rows)),
        flags=dict(Counter(f for r in rows for f in r["flags"])),
        review=sum(bool(r["flags"]) for r in rows),
    )
    return dict(summary=summary, events=rows, scenario=scenario)


def execute(command):
    if not isinstance(command, dict) or command.get("action") not in (
        "sample",
        "parse",
    ):
        raise ValueError("재생 요청을 확인하세요.")
    demo = command["action"] == "sample"
    try:
        return dict(parse(sample() if demo else command.get("csv")), synthetic=demo)
    except (csv.Error, UnicodeError) as exc:
        raise ValueError("CSV 형식이나 문자 인코딩을 확인하세요.") from exc


def fetch(folder):
    """Fetch only the six pinned research files and verify before saving."""
    folder.mkdir(parents=True, exist_ok=True)
    total = Counter()
    for name, digest in SCENARIOS.items():
        filename = f"scenario_{name[:2]}_data_raw.csv"
        path = folder / filename
        if path.exists():
            data = path.read_bytes()
        else:
            url = (
                f"https://raw.githubusercontent.com/iwb/ce-dascen-lf-data/{REVISION}"
                f"/scenarios/{name}/data/{filename}"
            )
            with urlopen(url, timeout=30) as response:
                data = response.read(MAX_BYTES + 1)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"{filename} 검증 실패. 기존 파일은 교체하지 않습니다.")
        info = parse(data.decode("utf-8-sig"))["summary"]
        if not path.exists():
            with path.open("xb") as f:
                f.write(data)
        print(filename, info)
        total["rows"] += info["rows"]
        total["reversed"] += info["flags"].get("reversed", 0)
        total.update(info["events"])
    print(dict(total))
    return dict(total)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--download", required=True, type=Path, help="Directory outside your checkout"
    )
    fetch(parser.parse_args().download)
