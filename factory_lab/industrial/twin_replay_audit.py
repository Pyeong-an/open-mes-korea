"""Offline CSV → 3D seek audit on six hash-pinned DASCEN-LF logs.

From the repository root after replay.py --download ../dascen-lf:
    python factory_lab/industrial/twin_replay_audit.py ../dascen-lf

Requires Playwright and local Edge (--channel chrome also supported). The
reference uses the original CSV and Python's strptime, never the replay API
or the application parser. Inspect UI and submitted WebGL states, not pixels,
sensor accuracy, wall-clock playback speed or physical routes. See Lugaresi
et al. (2023), https://re.public.polimi.it/handle/11311/1262499 for the
distinction between event sequences and performance indicators.
"""

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
from hashlib import sha256
import io
from itertools import groupby
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
LABELS = {"Generation": "생성", "Entry": "진입", "Exit": "이탈"}


def reference(raw):
    """Compute expected UI values for every prefix, including equal-time rows."""
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    rows = []
    for row in reader:
        stamp = row["zeitstempel"]
        # Raw DASCEN-LF uses ±HH, with or without a fractional part.
        fmt = "%Y-%m-%d %H:%M:%S" + (".%f" if "." in stamp else "") + "%z"
        rows.append((datetime.strptime(stamp + "00", fmt), reader.line_num, row))
    rows.sort()
    latest = dict.fromkeys(r["arbeitsstation"] for _, _, r in rows)
    counts = Counter()
    expected = []
    summary = dict(events=len(rows), stations=len(latest), ties=0, tied_rows=0, multi_site_ties=0)
    for at, group in groupby(rows, key=lambda item: item[0]):
        block = list(group)
        n = len(block)
        if n > 1:
            summary["ties"] += 1
            summary["tied_rows"] += n
            summary["multi_site_ties"] += len({r["arbeitsstation"] for _, _, r in block}) > 1
        active = set()
        for index, (_, source, r) in enumerate(block, 1):
            name = r["arbeitsstation"]
            kind = r["eventtyp"]
            counts[kind] += 1
            latest[name] = source
            active.add(name)
            expected.append(dict(
                source=source,
                time=r["zeitstempel"],
                elapsed_us=(at - rows[0][0]) // timedelta(microseconds=1),
                station=name,
                event=f"{LABELS[kind]} · 원본 {source}행",
                order=r["fauf"],
                part=r["materialnummer"],
                tag=r["tag_id"],
                qty=f"{int(r['menge']):,}개",
                counters=[counts[k] for k in LABELS],
                tie=f"같은 시각 {index:,} / {n:,}건" if n > 1 else "이 시각 한 건",
                latest=latest.copy(),
                active=sorted(active),
            ))
    return expected, summary


def check(expected, actual, position):
    if expected != actual:
        keys = [k for k in expected if expected[k] != actual.get(k)]
        raise AssertionError(f"seek {position} mismatch: {keys}")


# Observe the real renderer after installing the regular Studio 3D view.
# Never synthesize a model or use the application's parsed event list here.
OBSERVE = """() => {
  const create = window.createTwinGL;
  window.createTwinGL = (...args) => {
    const view = create(...args), update = view.update;
    view.update = frame => {
      update(frame);
      if (frame.source === 'csv') window.auditFrame = frame;
    };
    return view;
  };
}"""

READ = r"""positions => {
  const root = document.querySelector('.tw-csv');
  const byId = id => document.getElementById('rp' + id);
  const slider = byId('Slider');
  return positions.map(position => {
    window.auditFrame = null;
    slider.value = position;
    slider.dispatchEvent(new Event('input'));
    const frame = window.auditFrame;
    const selected = root.querySelector('.tw-focus select').selectedOptions[0].textContent;
    const names = frame.stations.map(s => s.name);
    const points = new Set(frame.stations.map(s => [s.x,s.y].join(',')));
    if (points.size !== names.length || new Set(names).size !== names.length ||
        frame.editable || frame.transfers.length ||
        frame.stations.find(s => s.id === frame.selected)?.name !== selected)
      throw Error('Invalid marker mapping or unexpected physical state');
    const detail = Object.fromEntries(Array.from(root.querySelectorAll('.tw-values > div'),
      el => [el.firstChild.textContent.trim(), el.querySelector('b').textContent]));
    const latest = Object.fromEntries(frame.stations.map(s => {
      const event = Object.fromEntries(s.details)['이벤트'];
      return [s.name, event.includes('기록 없음') ? null : Number(/원본 (\d+)행/.exec(event)[1])];
    }));
    const active = frame.stations.filter(s => ['hold','event'].includes(s.lanes[0].state));
    const tie = byId('TiePosition').textContent;
    if (detail['시각'] !== root.querySelector('.tw-stamp b').textContent ||
        detail['시각'] !== byId('Time').textContent ||
        (tie.startsWith('같은') && (byId('Ties').hidden || !frame.notice.includes(tie))))
      throw Error('3D label and replay controls disagree');
    return {
      source:frame.row, time:detail['시각'], elapsed_us:Math.round(frame.tick * 1e6),
      station:selected, event:detail['이벤트'], order:detail['주문'],
      part:detail['부품'], tag:detail['태그'], qty:detail['수량'],
      counters:['Generation','Entry','Exit'].map(id => Number(byId(id).textContent.replaceAll(',',''))),
      tie, latest, active:active.map(s => s.name).sort()
    };
  });
}"""


def exercise(page, raw, number):
    expected, summary = reference(raw)
    page.set_input_files("#rpFile", {"name": "events.csv", "mimeType": "text/csv", "buffer": raw})
    page.wait_for_function("n=>document.getElementById('rpSource').textContent.includes('시나리오 '+n)", arg=number)
    if int(page.get_attribute("#rpSlider", "max")) != len(expected):
        raise AssertionError("Event count mismatch")
    # Exhaust both directions. A renderer can coalesce draws between seeks.
    for positions in (range(1, len(expected) + 1), range(len(expected), 0, -1)):
        for start in range(0, len(positions), 100):
            chunk = list(positions[start:start + 100])
            observed = page.evaluate(READ, chunk)
            for position, actual in zip(chunk, observed, strict=True):
                check(expected[position - 1], actual, position)
    return dict(scenario=number, **summary)


def controls(page):
    # Only the first two instants coincide. The file has no review flags.
    probe = b"""fauf,materialnummer,menge,arbeitsstation,eventtyp,zustand,zeitstempel,tag_id
PO-01,X,1,A,Generation,,2025-01-01 01:00:00+01,x
PO-01,Y,1,B,Generation,,2025-01-01 00:00:00.00+00,y
PO-01,Z,1,C,Generation,,2025-01-01 00:00:00.000001+00,z
"""
    page.set_input_files("#rpFile", {"name": "probe.csv", "mimeType": "text/csv", "buffer": probe})
    page.wait_for_selector('#rpSource:has-text("probe.csv")')
    check_rows = reference(probe)[0]
    for position, actual in enumerate(page.evaluate(READ, [1, 2, 3]), 1):
        check(check_rows[position - 1], actual, position)
    if page.input_value("#rpFilter") != "ties" or page.text_content("#rpReview") != "0":
        raise AssertionError("Equal timestamps should be searchable without a warning")
    if not page.is_disabled("#rpTieFirst") or not page.is_disabled("#rpNext"):
        raise AssertionError("Boundary buttons enabled")
    for action, expected in [("Find", 1), ("TieLast", 2), ("TieFirst", 1), ("Next", 2), ("Prev", 1)]:
        page.click("#rp" + action)
        if page.input_value("#rpSlider") != str(expected):
            raise AssertionError(f"{action} advanced to the wrong row")


def audit(folder, channel, entry):
    sys.path.insert(0, str(ROOT))
    from replay import REVISION, SCENARIOS
    from verify_twin_browser import serve, sync_playwright

    reports = []
    with serve(entry) as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel=channel)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda e: errors.append(e.text) if e.type == "error" else None)
            page.goto(url + "/studio?twin=1")
            page.wait_for_selector(".tw-studio canvas")
            page.evaluate(OBSERVE)
            page.click("#replay")
            page.click('.tw-csv [data-tw="open"]')
            page.wait_for_selector(".tw-csv canvas:visible")
            controls(page)
            for name, digest in SCENARIOS.items():
                path = folder / f"scenario_{name[:2]}_data_raw.csv"
                raw = path.read_bytes()
                if sha256(raw).hexdigest() != digest:
                    raise ValueError(f"Not the pinned raw CSV: {path.name}")
                reports.append(exercise(page, raw, name[:2]))
            if errors:
                raise AssertionError(errors[:3])
        finally:
            browser.close()
    return {
        "dataset": "Patrick Jordan et al., TUM, DASCEN-LF (CC BY 4.0)",
        "source": f"https://github.com/iwb/ce-dascen-lf-data/tree/{REVISION}/scenarios",
        "scope": "CSV vs UI and WebGL inputs, forward and backward seeks. No physical or pixel validation.",
        "scenarios": reports,
        "events": sum(r["events"] for r in reports),
        "verified_seeks": 2 * sum(r["events"] for r in reports),
        "verified_station_states": 2 * sum(r["events"] * r["stations"] for r in reports),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    args = parser.parse_args()
    print(json.dumps(audit(args.folder, args.channel, args.entry), indent=2))
