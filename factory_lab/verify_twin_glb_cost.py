"""Paired Edge test of GLB assembly on a frozen 48-lane studio frame.

Run from a checkout containing the original 3D release. Neither the probe nor
the original source is shipped in the app. V8 deltas measure retained JS
objects and backing stores during packing, not native Blob storage or RSS.
"""
import argparse
import json
import statistics
import subprocess

from playwright.sync_api import sync_playwright

from verify_twin_browser import ROOT, serve
from verify_twin_studio import begin, samples, stress_config

BASE = "99142fd28fee7c2b31c4dd94f0961526016473e8"

HOOK = """let factory;
Object.defineProperty(window,'createTwinGL',{
  get(){return (...args)=>window.costStage=factory(...args);},
  set(value){factory=value;},configurable:true
});"""

BENCH = """()=>{
  window.make=name=>window[name](still,{source:'studio',mode:'paused',
    tick:6,geometry:'illustrative',scale:'illustrative',yawDegrees:0},1,0,false);
  window.bench=([name,count])=>{
    let size=0;
    const start=performance.now();
    for(let i=0;i<count;i++)size+=make(name).size;
    return [(performance.now()-start)/count,size/count];
  };
}"""


def original(name):
    return subprocess.check_output(
        ["git", "show", f"{BASE}:factory_lab/static/{name}.js"], cwd=ROOT
    ).decode("utf-8")


def expose(page, source, name):
    # Bypass the modal, file system, and download timing for both versions.
    prefix, boundary, _ = source.partition("window.openTwinExport=")
    assert boundary and prefix.count("return new Blob([") == 1, "Refresh GLB instrumentation"
    page.evaluate("()=>{" + prefix + "window." + name + "=build;})();}")
    # In a separate untimed pass, keep the serializer's input and temporary
    # byte arrays alive at the point of final assembly. Collect other garbage.
    fields = "doc,binary,data" + (",out" if name == "original" else "")
    prefix = prefix.replace("return new Blob([", "window.retained={" + fields + "};return new Blob([")
    page.evaluate("()=>{" + prefix + "window." + name + "Probe=build;})();}")


def profile(page, url, repeats, batch):
    page.add_init_script(HOOK)
    page.goto(url + "/studio?twin=1")
    page.wait_for_selector(".tw-studio canvas")
    begin(page, stress_config(page))
    samples(page, 6)
    # Both builders consume the very same object graph. The previous release
    # generated flat triangles on demand and needs its original vertex helper.
    vertices = original("twin-gl").split("function vertices(cylinder){", 1)[1].split("function mesh(cylinder)", 1)[0]
    page.evaluate("()=>{window.oldVerts=function(cylinder){const {PI,sin,cos}=Math;" + vertices +
                  ";window.still={...costStage.snapshot(),vertices:oldVerts}}")
    assert page.evaluate("still.scene.entries.length===48 && still.frame.tick===6")
    expose(page, original("twin-export"), "original")
    expose(page, (ROOT / "static/twin-export.js").read_text(encoding="utf-8"), "optimized")
    page.evaluate(BENCH)
    cdp = page.context.new_cdp_session(page)

    def heap():
        cdp.send("HeapProfiler.collectGarbage")
        usage = cdp.send("Runtime.getHeapUsage")
        return usage["usedSize"] + usage["backingStorageSize"]

    results = {}
    for name in ("original", "optimized"):
        _, size = page.evaluate("args=>bench(args)", [name, 4])
        results[name] = dict(file_bytes=size, per_call_ms=[], retained_js_bytes=[])
    for i in range(repeats):
        for name in (reversed(results) if i % 2 else results):
            result = results[name]
            page.evaluate("window.retained=null")
            heap()
            ms, size = page.evaluate("args=>bench(args)", [name, batch])
            assert size == result["file_bytes"]
            result["per_call_ms"].append(round(ms, 3))
            base = heap()
            assert page.evaluate("name=>make(name+'Probe').size", name) == size
            result["retained_js_bytes"].append(heap() - base)
    for result in results.values():
        for metric in ("per_call_ms", "retained_js_bytes"):
            result["median_" + metric] = statistics.median(result[metric])
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--repeat", type=int, default=9)
    parser.add_argument("--batch", type=int, default=5)
    args = parser.parse_args()
    if min(args.repeat, args.batch) < 1:
        parser.error("Specify positive repeat and batch counts.")
    with serve(ROOT / "server.py") as url, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, channel=args.channel)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            results = profile(page, url, args.repeat, args.batch)
            print(json.dumps(dict(base=BASE, browser=browser.version, batch=args.batch, **results), indent=2))
        finally:
            browser.close()
