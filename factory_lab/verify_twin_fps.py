"""Measure the served twin renderer under continuous scripted motion in Edge.

Run with Playwright and an installed Edge. Use --entry path/to/full.pyz to test
a build. This is a renderer benchmark, separate from the live simulation soak.
"""

import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from verify_twin_browser import ROOT, serve


# The independent sampler counts completed renderer callbacks, not idle browser
# animation callbacks. The JS clock and frame timestamps stay in one process.
BENCH = """async ({eco,seconds,stagger}) => {
  const host=document.getElementById("fixture");
  const stage=createTwinGL(host,{select(){},lost(){throw Error("Lost WebGL context");}});
  const canvas=host.querySelector("canvas"), gl=canvas.getContext("webgl2");
  const ext=gl.getExtension("WEBGL_debug_renderer_info");
  const gpu=gl.getParameter(ext?ext.UNMASKED_RENDERER_WEBGL:gl.RENDERER);
  const kinds=["feed","press","pack","assemble","inspect","cut"];
  const count=eco?12:3, parallel=eco?4:1;
  function step(tick){
    const stations=Array.from({length:count},(_,i)=>{
      const lanes=Array.from({length:parallel},(_,j)=>{
        // In the default fixture all three cycles roll over at tick 8.
        // Offset the last lane to measure uninterrupted interpolation as a control.
        const phase=(tick+2*i+j+(stagger&&!eco&&i===2?1:0))/(4+i%4);
        return {lane:j+1, state:"running", progress:phase%1, cycles:Math.floor(phase),
                serial:1+i*4+j};
      });
      return {id:String(i),name:"설비 "+(i+1),kind:kinds[i%6],risk:"low",lanes,
              queue:2,x:1+2*(i%4),y:Math.floor(i/4)*2,rotation:90*(i%4)};
    });
    stage.update({source:eco?"studio":"vision",run_id:"bench",tick,speed:4,eco,
      selected:"1",lane:1,stations,buffers:[2,2],transfers:[],materials:[{stock:16}],finished:8});
  }
  const nextFrame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const warm=await nextFrame();
  let tick=-1, first, last, before, previous;
  const intervals=[],idleTicks=new Set();
  while(true){
    const now=await nextFrame();
    const current=Math.floor((now-warm)/250);
    if(current!==tick){tick=current;step(tick);}
    const stats=stage.stats();
    if(now-warm<1500)continue;
    if(!before){before=stats;first=last=now;previous=stats.frames;}
    if(!stats.active)idleTicks.add(tick);
    if(stats.frames===previous){
      if(now-last>5000)throw Error("No rendered frame in 5s");
      continue;
    }
    intervals.push(now-last);last=now;previous=stats.frames;
    const ms=now-first;
    if(ms<seconds*1000)continue;
    const frames=stats.frames-before.frames;
    const error=gl.getError();
    if(frames!==intervals.length||stats.machines!==count*parallel||!stats.visible||
       canvas.clientWidth!==1920||canvas.clientHeight!==1080||
       gl.isContextLost()||error!==gl.NO_ERROR)
      throw Error(JSON.stringify({stats,frames,intervals:intervals.length,error}));
    intervals.sort((a,b)=>a-b);
    const round=n=>Math.round(n*100)/100;
    const result={gpu,eco,css:[canvas.clientWidth,canvas.clientHeight],
      pixels:[canvas.width,canvas.height],machines:stats.machines,frames,ms:round(ms),
      staggered:stagger&&!eco,idle_ticks:[...idleTicks],
      fps:round(frames*1000/ms),avg_ms:round(ms/frames),
      p95_ms:round(intervals[Math.ceil(frames*.95)-1]),
      draw_calls:stats.drawCalls-before.drawCalls,buffer_bytes:stats.bufferBytes};
    stage.destroy();
    return result;
  }
}"""


def cpu_name():
    if platform.system() == "Windows":
        import winreg
        key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as cpu:
            return winreg.QueryValueEx(cpu, "ProcessorNameString")[0].strip()
    return platform.processor() or platform.machine()


def measure(playwright, url, channel, backend, seconds, stagger=False):
    # Force software for WebGL only. Keep the browser compositor on its
    # default backend in both tests so it isn't part of the comparison.
    switches = ["--use-angle=swiftshader-webgl"] if backend == "software" else []
    browser = playwright.chromium.launch(headless=True, channel=channel, args=switches)
    try:
        page = browser.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1,
                                reduced_motion="no-preference")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda msg: print(msg.text, file=sys.stderr)
                if msg.type in ("warning", "error") and "GPU stall" not in msg.text else None)
        page.set_content('<div id="fixture" style="position:absolute;inset:0"></div>')
        digest = hashlib.sha256()
        for name in ("twin-models.js", "twin-gl.js"):
            asset = page.request.get(url + "/" + name)
            if not asset.ok:
                raise RuntimeError(f"Cannot load {name} ({asset.status})")
            digest.update(asset.body())
            page.add_script_tag(content=asset.text())
        print(json.dumps(dict(channel=channel, version=browser.version, requested=backend,
                              cpu=cpu_name(), os=platform.platform(), renderer_sha256=digest.hexdigest())), flush=True)
        for eco in (False, True):
            result = page.evaluate(BENCH, dict(eco=eco, seconds=seconds, stagger=stagger))
            if errors:
                raise AssertionError(errors)
            gpu = result["gpu"].lower()
            software = any(name in gpu for name in ("swiftshader", "llvmpipe", "software", "basic render"))
            if backend == "software" and not software:
                raise RuntimeError("Software renderer not available: " + result["gpu"])
            result.update(software=software, target_fps=15 if eco else 30)
            print(json.dumps(result), flush=True)
    finally:
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--seconds", type=int, default=6, help="Seconds per scene, excluding 1.5 s warmup")
    parser.add_argument("--stagger", action="store_true", help="Offset one cycle in the three-machine scene")
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--backend", choices=("default", "software", "both"), default="both")
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("--seconds must be positive")
    modes = ("default", "software") if args.backend == "both" else (args.backend,)
    with serve(args.entry) as base, sync_playwright() as p:
        for mode in modes:
            measure(p, base, args.channel, mode, args.seconds, args.stagger)
