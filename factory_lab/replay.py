"""Read DASCEN-LF event logs. Public downloads are an explicit CLI operation only."""

from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
from pathlib import Path
import re


def urlopen(*args, **kwargs):
    """Load the optional HTTP client only for an explicit CLI download."""
    from urllib.request import urlopen as open_url
    return open_url(*args, **kwargs)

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
QUANTITY = re.compile("[0-9]{1,8}")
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


def parse(text, *, stream=False):
    if (
        not isinstance(text, str)
        or len(text) > MAX_BYTES
        or len(raw := text.encode()) > MAX_BYTES
    ):
        raise ValueError("UTF-8 CSV 파일은 640 KiB 이하로 선택하세요.")
    del text
    # Decode one line at a time; StringIO keeps a wide copy of the entire file.
    reader = csv.reader(io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline=""),
                        strict=True)
    if next(reader, []) != FIELDS:
        raise ValueError("DASCEN-LF 원본 CSV의 열 이름과 순서를 확인하세요.")
    digest = sha256(raw).hexdigest()
    scenario = next(
        (name for name, expected in SCENARIOS.items() if digest == expected), None
    )
    rows, seen = [], {}
    names = {}
    share = names.setdefault
    previous = last_time = None
    for line in reader:
        if not line:
            continue
        if len(rows) >= 6000:
            raise ValueError("한 번에 6,000행까지 읽을 수 있습니다.")
        if len(line) != len(FIELDS) or any(
            len(v) > 128 or not v.isprintable() for v in line
        ):
            raise ValueError(f"{reader.line_num}행의 열 수와 문자열을 확인하세요.")
        order, part, qty, station, kind, status, raw_time, tag = line
        if (
            not (order.strip() and part.strip() and station.strip() and tag.strip())
            or not QUANTITY.fullmatch(qty)
            or kind not in KINDS
        ):
            raise ValueError(
                f"{reader.line_num}행의 주문·부품·수량·지점·이벤트·태그를 확인하세요."
            )
        try:
            at = previous if raw_time == last_time else timestamp(raw_time)
            last_time = raw_time
        except (ValueError, OverflowError) as exc:
            raise ValueError(
                f"{reader.line_num}행에 시간대를 포함한 시각이 필요합니다."
            ) from exc
        # Share repeated labels within this request only. Preserve all eight
        # original fields (including status and quantity spelling) for duplicate checks.
        identity = (share(order, order), share(part, part), share(qty, qty),
                    share(station, station), share(kind, kind), share(status, status),
                    raw_time, share(tag, tag))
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
        line_number = reader.line_num
        if seen.setdefault(identity, line_number) != line_number:
            flags.append("duplicate")
        rows.append((at, line_number, identity, flags))
    if not rows:
        raise ValueError("재생할 기록이 없습니다.")
    del seen, share, names, reader, raw
    rows.sort(key=lambda row: row[0])  # Preserve source order on equal timestamps.
    start = rows[0][0]
    opened = {}
    for _, _, fields, flags in rows:
        if "duplicate" in flags:
            continue
        order, part, _, station, kind, _, _, tag = fields
        if kind == "Entry":
            key = order, part, tag, station
            if key in opened:
                flags.append("repeat")
            else:
                opened[key] = flags
        elif kind == "Exit" and opened.pop((order, part, tag, station), None) is None:
            flags.append("noEntry")
    for flags in opened.values():
        flags.append("noExit")
    del opened
    summary = dict(
        rows=len(rows),
        duration_ms=_ms(rows[-1][0] - start),
        orders=len({fields[0] for _, _, fields, _ in rows}),
        events=dict(Counter(fields[4] for _, _, fields, _ in rows)),
        flags=dict(Counter(f for _, _, _, flags in rows for f in flags)),
        review=sum(bool(flags) for _, _, _, flags in rows),
    )
    if stream and len(rows) >= 256:
        events = (_event(row, start) for row in rows)
    else:
        # Replace the sort records, instead of retaining a second full list.
        for i, row in enumerate(rows):
            rows[i] = _event(row, start)
        events = rows
    return dict(summary=summary, events=events, scenario=scenario)


def _ms(elapsed):
    return (elapsed.days * 86400 + elapsed.seconds) * 1000 + elapsed.microseconds / 1000


def _event(row, start):
    at, source, fields, flags = row
    order, part, qty, station, kind, _, raw_time, tag = fields
    return dict(source=source, order=order, part=part, station=station, kind=kind,
                tag=tag, qty=int(qty), timestamp=raw_time, flags=flags, ms=_ms(at - start))


def execute(command, *, stream=False, consume_csv=False):
    if not isinstance(command, dict) or command.get("action") not in (
        "sample",
        "parse",
    ):
        raise ValueError("재생 요청을 확인하세요.")
    demo = command["action"] == "sample"
    # The HTTP handler owns the request. Release its wide Unicode CSV as
    # soon as parse has the UTF-8 bytes, before allocating the event index.
    read = command.pop if consume_csv else command.get
    try:
        return dict(parse(sample() if demo else read("csv", None), stream=stream), synthetic=demo)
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
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--download", required=True, type=Path, help="Directory outside your checkout"
    )
    fetch(parser.parse_args().download)
