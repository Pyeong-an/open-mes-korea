"""Exercise local GLB downloads in Edge and independently inspect the glTF scene graph."""
import argparse
import json
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright
from verify_twin_browser import ROOT, serve
from verify_twin_studio import begin, samples, stress_config
from verify_twin_ui import tick, tool


def inspect(path, count):
    raw = path.read_bytes()
    kind, version, length, size, chunk = struct.unpack_from("<5I", raw)
    assert (kind, version, length, chunk) == (0x46546C67, 2, len(raw), 0x4E4F534A)
    doc = json.loads(raw[20:20 + size])
    n, kind = struct.unpack_from("<2I", raw, 20 + size)
    assert n == length - size - 28 and kind == 0x004E4942
    assert doc["buffers"] == [dict(byteLength=n)] and "images" not in doc
    assert doc["asset"]["version"] == "2.0" and doc["scenes"] == [dict(nodes=[0])]
    nodes = doc["nodes"]
    root = nodes[0]
    lanes = [nodes[i] for i in root["children"] if "extras" in nodes[i]]
    assert len(lanes) == count == len({s["name"] for s in lanes})
    assert sum(s["extras"]["selected"] for s in lanes) == 1
    indices = {p["indices"] for m in doc["meshes"] for p in m["primitives"]}
    assert 1 <= len(indices) <= 2
    # Each box shares 24 indexed corners. A cylinder needs 66 for its caps and sides.
    access = doc["accessors"]
    assert {access[i]["count"] for i in indices} == ({36} if count == 2 else {36, 192})
    assert all(access[i]["componentType"] == 5121 for i in indices)
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            corners = {36: 24, 192: 66}[access[primitive["indices"]]["count"]]
            assert all(access[primitive["attributes"][attr]]["count"] == corners for attr in ("POSITION", "NORMAL"))
    if count == 48:
        # Every lane must reference a single common housing with multiple parts.
        shared = set.intersection(*({nodes[i]["mesh"] for i in lane["children"]} for lane in lanes))
        assert any(len(doc["meshes"][i]["primitives"]) > 1 for i in shared)
    reached = set()

    def walk(i):
        assert i not in reached
        reached.add(i)
        node = nodes[i]
        if "mesh" in node:
            assert 0 <= node["mesh"] < len(doc["meshes"])
            if "matrix" in node:
                assert len(node["matrix"]) == 16 and all(map(math.isfinite, node["matrix"]))
            else:
                assert all(map(math.isfinite, node.get("scale", []) + node.get("translation", [])))
        else:
            for j in node["children"]:
                walk(j)

    walk(0)
    assert len(reached) == len(nodes)
    print(path.name, length, "bytes", len(nodes), "nodes", count, "lanes", flush=True)
    return root, lanes


def routes(page):
    """Compare every link against the simulator, including overlaps and common docks."""
    from math import ceil, dist
    from random import Random
    from types import SimpleNamespace

    from plant import INBOUND, OUTBOUND
    from plant_ops import conflicts

    rng = Random(753)
    cells = [(x, y) for x in range(10) for y in range(6)]
    cases = [[(2, 3), (4, 3)], [(0, 3), (7, 3), (2, 3)], [(0, 0), (6, 4), (6, 0), (0, 4)],
             [(0, 0), (2, 2), (1, 0)], [(0, 0), (2, 2), (1, 1)]]
    cases.extend(rng.sample(cells, 1 + i % 12) for i in range(252))
    reports = page.evaluate("""cases => cases.map(points=>
        twinModels.routes(points.map(([x,y])=>({x,y}))))""", cases)
    total = 0
    for case, report in zip(cases, reports, strict=True):
        points = [INBOUND, *case, OUTBOUND]
        links = [SimpleNamespace(start=a, end=b) for a, b in zip(points, points[1:])]
        total += len(links)
        pairs = passes = 0
        for link, data in zip(links, report["links"], strict=True):
            hits = [j for j, other in enumerate(links, 1) if other is not link and conflicts(link, other)]
            pairs += len(hits)
            # Independent separating-axis check for a straight segment
            # against the interior of each non-endpoint unit grid cell.
            (a, b), (c, d) = link.start, link.end
            via = [j for j, (x, y) in enumerate(case, 1)
                   if (x, y) not in (link.start, link.end) and
                   min(a, c) <= x <= max(a, c) and min(b, d) <= y <= max(b, d) and
                   2 * abs((c - a) * (y - b) - (d - b) * (x - a)) < abs(c - a) + abs(d - b)]
            passes += bool(via)
            assert data == dict(seconds=ceil(dist(link.start, link.end)), through=via, cross=hits)
        assert report["pairs"] == pairs // 2 and report["passes"] == passes
    print("PASS", len(cases), "layouts,", total, "directed links", flush=True)


def exercise(page, url, folder):
    commands = []
    page.on("request", lambda r: commands.append(r.url) if r.method != "GET" else None)

    def save(name, count):
        before = len(commands)
        button = page.locator(".tw-export button[type=submit]")
        with page.expect_download() as dl:
            button.click()
        page.wait_for_selector(".tw-export", state="detached")
        assert len(commands) == before
        target = folder / (name + ".glb")
        dl.value.save_as(target)
        return inspect(target, count)

    page.goto(url + "/?twin=1")
    tool(page, "export")
    before = int(page.inner_text(".tw-export p").split("·")[1].strip()[:-1])
    page.fill(".tw-export [name=span]", "-1")
    assert not page.evaluate("document.querySelector('.tw-export form').checkValidity()")
    page.fill(".tw-export [name=span]", "9.1")
    page.fill(".tw-export [name=turn]", "90")
    page.wait_for_function("t=>Number(document.querySelector('.tw').dataset.tick)>t", arg=before)
    root, lanes = save("vision", 3)
    assert root["extras"]["tick"] == before and "runId" not in root["extras"]
    assert all("stationId" not in lane["extras"] for lane in lanes)
    assert root["extras"]["geometry"] == "illustrative"
    assert math.isclose(root["rotation"][1], -math.sqrt(.5))
    assert math.isclose(math.dist(*(s["translation"] for s in lanes[:2])) * root["scale"][0], 9.1)
    page.goto(url + "/maintenance?twin=1")
    page.click("#skip")
    tick(page, 110)
    tool(page, "history")
    page.wait_for_selector(".tw-time:visible")
    page.select_option(".tw-time select", "81")
    tick(page, 81)
    tool(page, "export")
    page.check(".tw-export [name=ids]")
    root, lanes = save("maintenance", 3)
    meta = root["extras"]
    assert meta["tick"] == 81 and meta["mode"] == "history" and meta["runId"] and meta["version"]
    assert lanes[1]["extras"]["stationId"] == "PRESS-02"
    assert lanes[1]["extras"]["sampleTick"] == 81
    assert meta["scale"] == "illustrative"
    page.goto(url + "/studio?twin=1")
    page.wait_for_selector(".tw-studio canvas")
    routes(page)
    begin(page, stress_config(page))
    samples(page, 6)
    page.click(".tw-routes summary")
    assert page.locator(".tw-routes li").count() == 13
    assert page.locator(".tw-routes li").first.evaluate("e=>getComputedStyle(e).listStyleType") == "decimal"
    tool(page, "isolate")
    tool(page, "export")
    box = page.locator(".tw-export input[type=checkbox]").bounding_box()
    assert box["width"] == box["height"] == 16
    root, lanes = save("studio", 48)
    assert root["extras"]["tick"] == 6 and "cell9" not in json.dumps(lanes)
    assert len(root["extras"]["links"]) == 13
    assert len({tuple(s["translation"]) for s in lanes}) == 48
    assert all(s["extras"]["lane"] == i % 4 + 1 for i, s in enumerate(lanes))
    assert lanes[34]["extras"]["state"] in ("down", "failed", "repair")
    # Hold the first lazy script request while replacing the CSV underneath it.
    page.goto(url + "/studio")
    delayed = []
    page.route("**/twin-export.js", lambda route: delayed.append(route), times=1)
    page.click("#replay")
    page.click('.tw-csv [data-tw="open"]')
    page.wait_for_selector(".tw-csv canvas")
    with page.expect_request("**/twin-export.js"):
        page.click(".tw-csv [data-tw=export]")
    raw = b"""fauf,materialnummer,menge,arbeitsstation,eventtyp,zustand,zeitstempel,tag_id
Secret01,SecretX,1,SecretA,Generation,,2025-01-01 01:00:00+01,SecretTag
Secret02,SecretY,1,SecretB,Generation,,2025-01-01 00:00:00+00,SecretOther
"""
    page.set_input_files("#rpFile", {"name": "Secret.csv", "mimeType": "text/csv", "buffer": raw})
    page.wait_for_selector('#rpSource:has-text("Secret.csv")')
    assert len(delayed) == 1
    delayed[0].continue_()
    page.wait_for_selector(".tw-csv [data-tw=export]:enabled")
    assert page.evaluate("typeof openTwinExport==='function'")
    assert not page.locator(".tw-export").count(), "old CSV export reopened after replacement"
    choice = page.locator(".tw-csv .tw-focus select")
    choice.select_option("1")
    page.click(".tw-csv [data-tw=lite]")
    page.click(".tw-csv [data-tw=open]")
    page.wait_for_selector(".tw-csv canvas")
    assert choice.input_value() == "1"
    page.click("#rpTieLast")
    page.click(".tw-csv [data-tw=export]")
    assert page.locator(".tw-export section").is_hidden()
    root, lanes = save("csv", 2)
    assert root["extras"]["row"] == 3 and "tick" not in root["extras"]
    assert all(s["extras"]["state"] == "event" for s in lanes)
    data = (folder / "csv.glb").read_bytes()
    assert b"Secret" not in data and b"2025-01-01" not in data


def verify(entry, channel, output):
    with TemporaryDirectory() as scratch, serve(entry) as url, sync_playwright() as p:
        if output:
            output.mkdir()
        browser = p.chromium.launch(headless=True, channel=channel)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: errors.append("external request") if not r.url.startswith(url + "/") else None)
            exercise(page, url, output or Path(scratch))
            assert not errors, errors
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--output", type=Path, help="New directory for optional independent validation")
    args = parser.parse_args()
    verify(args.entry, args.channel, args.output)
