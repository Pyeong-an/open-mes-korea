"""Check the 3D studio and CSV adapters in an isolated local browser session.

Run with Playwright and Edge. Pass --entry path/to/full.pyz to test the bundled server.
"""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from plant import Plant
from verify_twin_browser import ROOT, serve


def design(page):
    """Drag via the real orthographic canvas, reject overlaps and round-trip JSON."""
    page.click('[data-tw="top"]')
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    rect = page.locator(".tw-studio canvas").bounding_box()
    w, h = rect["width"], rect["height"]
    shift = -24 if w < 565 else 0
    cell = min((w - 12 + shift * 2) / 29.09, (h - 25) / 16.32) * .954 * 2.4

    def drag(origin, dest):
        def move(point):
            page.mouse.move(rect["x"] + w / 2 + shift + (point["x"] - 4.5) * cell,
                            rect["y"] + h / 2 + (point["y"] - 2.5) * cell, steps=4)
        move(origin)
        page.mouse.down()
        move(dest)
        page.mouse.up()

    first, second = page.evaluate("cfg.stations.slice(0,2)")
    new = dict(first, y=2)
    drag(first, new)
    assert page.evaluate("cfg.stations[0]") == new
    drag(new, second)
    assert page.evaluate("cfg.stations[0]") == new
    page.click('[data-tw="rotate"]')
    page.click("#later")
    assert page.evaluate("cfg.stations[1]") == dict(new, facing=90)
    page.click("#files")
    with page.expect_download() as pending:
        page.click("#saveFile")
    content = pending.value.path().read_bytes()
    assert json.loads(content)["stations"][1] == dict(new, facing=90)
    page.click("#undo")
    assert page.evaluate("cfg.stations[0].id") == first["id"]
    page.set_input_files("#import", {"name": "test.json", "mimeType": "application/json", "buffer": content})
    page.wait_for_selector('#route button:nth-of-type(2)[data-id="s1"]')
    assert page.evaluate("cfg.stations[1]") == dict(new, facing=90)
    print("PASS drag, collision, rotation, order, undo, JSON round trip", flush=True)


def fingerprint(snapshot):
    """Drop display-only identifiers. Retain every quantity, lane and downtime counter."""
    fields = ("tick", "status", "started", "good", "wip", "finished", "rejected", "shipped", "materials", "ops")
    result = {k: snapshot.get(k) for k in fields}
    result["stations"] = [{k: v for k, v in s.items() if k != "serial"} for s in snapshot["stations"]]
    result["transfers"] = [{k: v for k, v in t.items() if k not in ("trip", "serial")}
                           for t in snapshot["transfers"]]
    return result


def stress_config(page):
    cfg = page.evaluate("presets[5]")
    specs = cfg["stations"]
    cfg["stations"] = [
        dict(specs[i % len(specs)], id=f"cell{i + 1}", name=f"설비{i + 1}",
             x=i % 6 + 1, y=i // 6 * 3 + 1, facing=i % 4 * 90)
        for i in range(12)
    ]
    cfg["ops"].update(parallel={s["id"]: 4 for s in cfg["stations"]},
                      stops=[dict(id="cell1", lane=1, at=5, duration=12),
                             dict(id="cell9", lane=3, at=5, duration=12)])
    return cfg


def begin(page, config):
    page.evaluate("conf => install(conf)", config)
    # A real start runs automatically. Stop the timer in the same browser
    # task so a slow driver round trip cannot introduce an unrequested tick.
    assert page.evaluate("""async () => {
        if (!await act("start", {config:cfg}))return false;
        toggle(false);render(false);
        return plant.tick===0 && !playing;
    }""")


def samples(page, n):
    return page.evaluate("""async n=>{
        const snapshots=[];
        for(let i=0;i<n;i++){
          if(!await act('advance',{seconds:1}))throw Error('advance failed');
          snapshots.push(plant);
        }
        return snapshots;
    }""", n)


def through_shipment(page, config, mode, expected):
    """Continue beyond the 64-tick cross-check, keeping only one batch in memory."""
    plant = Plant(config)
    plant.advance(64)
    assert fingerprint(plant.snapshot()) == expected[-1]
    while plant.status != "completed":
        if plant.ops and plant.ops.hold:
            command = dict(kind="resolve", decision="rework")
            plant.operate(command)
            assert page.evaluate("""async c=>{
                if(!await act("ops",c))return false;
                toggle(false);
                return true;
            }""", command)
        chunk = []
        for _ in range(32):
            before = plant.tick
            plant.advance(1)
            assert plant.tick == before + 1 and plant.tick <= 6000
            chunk.append(fingerprint(plant.snapshot()))
            if plant.status == "completed" or plant.ops and plant.ops.hold:
                break
        actual = samples(page, len(chunk))
        for i, row in enumerate(actual):
            got = fingerprint(row)
            assert got == chunk[i], (config["name"], mode, row["tick"],
                                     [k for k in got if got[k] != chunk[i][k]])
        if mode != "off":
            assert page.locator(".tw-studio").get_attribute("data-tick") == str(plant.tick)
    page.evaluate("document.getElementById('modal').close()")
    assert plant.shipped == config["target"]
    return plant.tick


def equivalence(page, complete=False):
    presets = page.evaluate("presets")
    assert len(presets) >= 6
    for config in [*presets, stress_config(page)]:
        plant = Plant(config)
        expected = []
        for _ in range(64):
            plant.advance(1)
            expected.append(fingerprint(plant.snapshot()))
        ticks = 64
        for mode in ("off", "on", "toggle"):
            page.click('[data-tw="lite"]')
            if mode != "off":
                page.click('[data-tw="open"]')
                page.wait_for_selector(".tw-studio canvas:visible")
            begin(page, config)
            actual = samples(page, 32)
            if mode == "toggle":
                page.click('[data-tw="lite"]')
                actual.extend(samples(page, 16))
                page.click('[data-tw="open"]')
                page.wait_for_selector(".tw-studio canvas:visible")
                actual.extend(samples(page, 16))
            else:
                actual.extend(samples(page, 32))
            assert len(actual) == len(expected)
            for i, row in enumerate(actual):
                current = fingerprint(row)
                assert current == expected[i], (config["name"], mode, i + 1,
                                                [k for k in current if current[k] != expected[i][k]])
            if mode != "off":
                assert page.locator(".tw-studio").get_attribute("data-tick") == "64"
                assert page.locator('[data-tw="rotate"]').is_hidden()
                if len(config["stations"]) == 12:
                    assert page.locator(".tw-focus option").count() == 48
                    assert page.evaluate("studioView.stats().machines") == 48
                    assert "설비9 3호기 12초" in page.locator(".tw-foot").inner_text()
            if complete:
                ticks = through_shipment(page, config, mode, expected)
            assert page.evaluate('async () => await act("edit")')
        print("PASS", config["name"], len(config["stations"]), f"stations x 3 modes x {ticks} ticks", flush=True)


def playback(page):
    begin(page, page.evaluate("presets[3]"))
    samples(page, 21)
    page.click("#cycleSignal")
    page.wait_for_selector('#cycleSignal:has-text("확인됨")')
    page.wait_for_selector('.tw-values:has-text("표본 시각")')
    assert page.evaluate('async () => await act("edit")')
    begin(page, page.evaluate("presets[5]"))
    samples(page, 32)
    page.select_option(".tw-studio .tw-focus select", "4")
    assert page.evaluate("selected") == "s3"
    assert "lane=3" in page.locator("#cycleSignal + a").get_attribute("href")
    before = page.evaluate("session.rev")
    page.click('[data-tw="history"]')
    page.wait_for_selector('.tw-studio[data-mode="record"]')
    assert page.evaluate("studioView.reviewing && !!$('play').closest('[inert]')")
    assert not page.evaluate('async () => await act("advance", {seconds:1})')
    page.click('[data-tw="back"]')
    assert page.locator(".tw-studio").get_attribute("data-tick") == "31"
    page.click('[data-tw="live"]')
    assert page.locator(".tw-studio").get_attribute("data-tick") == "32"
    page.click("#replay")
    page.wait_for_selector("#rpView:visible")
    assert not page.locator(".tw-csv canvas").count()
    page.click('.tw-csv [data-tw="open"]')
    page.wait_for_selector(".tw-csv canvas:visible")
    initial = page.locator(".tw-csv .tw-values").inner_text()
    page.click("#rpNext")
    assert page.locator("#rpTime").inner_text() == page.locator(".tw-csv .tw-stamp b").inner_text()
    for position in (37, 1):
        page.eval_on_selector("#rpSlider", "(el,n)=>{el.value=n;el.dispatchEvent(new Event('input'))}", position)
    assert page.locator(".tw-csv .tw-values").inner_text() == initial
    page.click("#rpClose")
    page.wait_for_selector(".tw-csv", state="detached")
    assert page.evaluate("session.rev") == before
    assert page.evaluate("async () => (await request()).rev") == before
    print("PASS cycle samples, parallel selection, read-only history, CSV seek", flush=True)

    # The care API enumerates all first lanes before extra lanes, so the
    # selected item number in the 3D menu cannot be reused as a care index.
    page.click("#cycleSignal + a")
    page.wait_for_selector("#cycle .panel:focus h3")
    assert "3호기 · s3" in page.locator("#cycle .panel:focus h3").inner_text()
    page.goto(page.url.replace("?run=", "?run=old-"))
    page.wait_for_selector("#cycle [data-action=propose]:disabled")
    assert not page.locator("#cycle [data-action=propose]:enabled").count()
    assert "호기가 바뀌었습니다" in page.locator("#alert").inner_text()
    print("PASS maintenance handoff and stale link guard", flush=True)


def verify(entry, channel, complete=False):
    with serve(entry) as url, sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel=channel)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda e: errors.append(e.stack or str(e)))
            page.on("console", lambda e: errors.append(e.text) if e.type == "error" else None)
            page.goto(url + "/studio?twin=1")
            page.wait_for_selector('.tw-studio[data-mode="draft"] canvas')
            design(page)
            equivalence(page, complete)
            playback(page)
            assert not errors, errors[:3]
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--through-ship", action="store_true", help="Compare every second through final shipment")
    args = parser.parse_args()
    verify(args.entry, args.channel, args.through_ship)
