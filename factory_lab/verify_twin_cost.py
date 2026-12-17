"""Compare synchronous 48-lane UI work and retained history in two local builds."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from playwright.sync_api import sync_playwright

from verify_twin_browser import serve
from verify_twin_studio import begin, stress_config


# One browser task per sample. Measure only the CPU work for the adapter, DOM
# state and renderer update. Rasterization has its own test in verify_twin_fps.
WARM = """async () => {
  const inputs=[];
  for(let i=0;i<175;i++){
    if(!await act("advance",{seconds:1})) throw Error("advance failed");
    inputs.push(session);
  }
  if(plant.tick!==175)throw Error("wrong fixture");
  const original=session;
  let tick=plant.tick;
  window.pump=()=>{
    const start=performance.now();
    for(const s of inputs){
      session=s;plant=s.plant;
      const saved=plant.tick;
      plant.tick=++tick;
      studioView.update();
      plant.tick=saved;
    }
    return (performance.now()-start)*1000/inputs.length;
  };
  window.restore=()=>{
    session=original;plant=original.plant;
    window.pump=window.restore=null;
  };
}"""


def run(browser, entry):
    with serve(entry) as url:
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(20000)
        try:
            page.goto(url + "/studio?twin=1")
            page.wait_for_selector(".tw-studio canvas")
            begin(page, stress_config(page))
            page.evaluate(WARM)
            report = {}
            for mode in ("active", "hidden"):
                if mode == "hidden":
                    page.click('[data-tw="lite"]')
                for _ in range(3):
                    page.evaluate("pump()")
                elapsed = [page.evaluate("pump()") for _ in range(9)]
                report[mode + "_us"] = round(median(elapsed), 2)
            page.evaluate("restore()")
            # Fresh navigation avoids retaining benchmark input or fabricated ticks.
            page.goto(url + "/studio?twin=1", wait_until="load")
            page.wait_for_selector('.tw-studio[data-tick="175"]')
            page.wait_for_function("()=>studioView.stats()?.frames>0")
            cdp = page.context.new_cdp_session(page)

            def heap():
                cdp.send("HeapProfiler.collectGarbage")
                return cdp.send("Runtime.getHeapUsage")["usedSize"]

            report["before_bytes"] = heap()
            page.click('[data-tw="history"]')
            page.wait_for_selector('.tw-studio[data-mode="record"]')
            report["history_bytes"] = heap() - report["before_bytes"]
            report["buffer_bytes"] = page.evaluate("studioView.stats().bufferBytes")
            text = page.evaluate("""()=>{
              const el=document.querySelector('.tw-time input'), target=document.querySelector('.tw-studio');
              const list=target.querySelector('.tw-focus select');
              if(Number(el.max)!==174||list.options.length!==48)throw Error('missing rows');
              const out=[];
              for(let i=0;i<175;i++){
                el.value=i;el.dispatchEvent(new Event('input'));
                list.value=(i*5)%48;list.dispatchEvent(new Event('change'));
                if(Number(target.dataset.tick)!==i+1)throw Error('tick mismatch');
                out.push(['.tw-summary','.tw-values','.tw-focus strong','.tw-explain','.tw-foot span']
                  .map(q=>target.querySelector(q).textContent));
              }
              return JSON.stringify(out);
            }""")
            report["ui_digest"] = sha256(text.encode()).hexdigest()
            page.click('[data-tw="live"]')
            assert not errors, errors
            return report
        finally:
            page.close()


def compare(entries, repeat, channel):
    digests = set()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=channel)
        try:
            print(json.dumps({"browser": browser.version, "ticks": 175, "lanes": 48}), flush=True)
            for index in range(repeat):
                for entry in (entries[::-1] if index % 2 else entries):
                    report = run(browser, entry)
                    digests.add(report["ui_digest"])
                    print(json.dumps(dict(entry=entry.name, **report)), flush=True)
        finally:
            browser.close()
    if len(digests) != 1:
        raise AssertionError("History UI values changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entries", type=Path, nargs="+")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    compare(args.entries, args.repeat, args.channel)
