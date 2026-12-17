"""Offline WebGL smoke and endurance check. Run with Playwright and an installed Edge."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent


@contextmanager
def serve(entry):
    with TemporaryDirectory() as cwd:
        with subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(entry.resolve()), "--state",
                               "soak.sqlite3", "--port", "0"], cwd=cwd, stdout=subprocess.PIPE, text=True,
                              encoding="utf8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                base = proc.stdout.readline().strip().split()[-1]
                if urlsplit(base).hostname != "127.0.0.1":
                    raise RuntimeError(base)
                yield base
            finally:
                proc.terminate()
                proc.wait(timeout=10)


def soak(entry, seconds, cycles, channel):
    with serve(entry) as url, sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel=channel)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_default_timeout(15000)
        errors = []
        requests = {"queries": 0, "commands": 0, "assets": 0}

        def check_request(request):
            path = urlsplit(request.url).path
            if not request.url.startswith(url + "/"):
                errors.append("Unexpected network destination")
            if request.method != "GET":
                requests["commands"] += 1
            elif path == "/api/state":
                requests["queries"] += 1
            elif path == "/twin-export.js":
                errors.append("Exporter fetched before use")
            elif path in ("/twin-models.js", "/twin-gl.js"):
                requests["assets"] += 1
            elif path.startswith("/api/"):
                errors.append(path)

        page.on("request", check_request)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda e: errors.append(e.text) if e.type == "error" else None)
        page.goto(url + "/?twin=1")
        # The test driver keeps returned ElementHandles alive until disposed.
        # Holding even one here would pin the first canvas and all its listeners.
        page.wait_for_selector(".tw-canvas canvas").dispose()
        cdp = page.context.new_cdp_session(page)
        gpu = page.evaluate("""()=>{
            const c=document.querySelector('.tw-canvas canvas');
            const gl=c.getContext('webgl2'),ext=gl.getExtension('WEBGL_debug_renderer_info');
            return gl.getParameter(ext?ext.UNMASKED_RENDERER_WEBGL:gl.RENDERER);
        }""")
        print(json.dumps(dict(gpu=gpu, version=browser.version)), flush=True)
        samples = []

        def sample(phase, n):
            cdp.send("HeapProfiler.collectGarbage")
            snapshot = page.evaluate("""()=>({...twinView.stats(),tick:state.tick,attached:
                document.querySelectorAll('.tw-canvas canvas').length,dom:document.getElementsByTagName('*').length})""")
            if errors or snapshot["attached"] != 1 or not snapshot.get("frames"):
                raise AssertionError((snapshot, errors[:5]))
            snapshot.update(phase=phase, n=n, **requests, heap=cdp.send("Runtime.getHeapUsage")["usedSize"],
                            listeners=cdp.send("Memory.getDOMCounters")["jsEventListeners"])
            samples.append(snapshot)
            print(json.dumps(snapshot), flush=True)

        page.wait_for_function("()=>twinView.stats()?.frames>0")
        sample("start", 0)
        start = monotonic()
        while monotonic() - start < seconds:
            page.wait_for_timeout(max(100, min(60, seconds - (monotonic() - start)) * 1000))
            sample("continuous", round(monotonic() - start, 1))
        if seconds >= 60 and samples[-1]["tick"] - samples[0]["tick"] < seconds * .85:
            raise AssertionError("Simulation fell behind")
        page.evaluate("window.disposedCanvases=[]")
        for n in range(1, cycles + 1):
            page.evaluate("disposedCanvases.push(new WeakRef(document.querySelector('.tw-canvas canvas')))")
            page.click('[data-tw="lite"]')
            page.wait_for_selector(".tw-canvas canvas", state="detached")
            page.click('[data-tw="open"]')
            page.wait_for_function("()=>twinView.stats()?.frames>0")
            if n in (1, 3, cycles) or not n % 10:
                sample("toggle", n)
        if len({s["resources"] for s in samples}) != 1:
            raise AssertionError("Live GL resource count changed")
        elapsed = monotonic() - start
        # At 1x the original poller waits >=650 ms after each response.
        if errors or requests["commands"] or requests["assets"] != 2 or requests["queries"] > 3 + elapsed / .65:
            raise AssertionError((errors, requests, elapsed))
        if samples[-1]["listeners"] > samples[0]["listeners"]:
            raise AssertionError("Live listener count grew with toggles")
        cdp.send("HeapProfiler.collectGarbage")
        retained = page.evaluate("disposedCanvases.filter(ref=>ref.deref()).length")
        if retained:
            raise AssertionError(f"{retained} disposed 3D canvases retained")
        browser.close()
        print("PASS", seconds, "seconds and", cycles, "round trips", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--cycles", type=int, default=50)
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    soak(args.entry, args.seconds, args.cycles, args.channel)
