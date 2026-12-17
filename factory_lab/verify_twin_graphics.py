"""Offline renderer regressions on the assets actually served by the lab."""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from verify_twin_browser import ROOT, serve


SETUP = """async () => {
  const host = document.querySelector("#fixture");
  window.check = (value, reason) => { if (!value) throw Error(reason); };
  window.frame = () => new Promise(resolve => requestAnimationFrame(resolve));
  window.picks = [];
  window.stage = createTwinGL(host, {select:(id,lane)=>picks.push([id,lane]),
    lost(){throw Error("Lost WebGL context");}});
  const kinds = ["feed","press","inspect","pack","assemble","cut"];
  window.data = {
    source:"studio",run_id:"graphics",tick:0,paused:true,selected:"M0",lane:1,
    stations:Array.from({length:12}, (_,i)=>({
      id:"M"+i,name:"Cell "+i,kind:kinds[i%6],x:1+i%6,y:1+3*Math.floor(i/6),rotation:i%4*90,
      lanes:Array.from({length:4},(_,j)=>({lane:j+1,state:i===8&&j===2?"down":"idle"}))
    }))
  };
  stage.update(data);
  await frame();await frame();
  check(stage.stats().visibleMachines===48,"missing lane in overview");
  check(host.querySelector('[aria-label^="Cell 8 3"]'),"down lane suppressed by idle neighbours");
  const labels=Array.from(host.querySelectorAll("button"),b=>b.getBoundingClientRect());
  labels.forEach((a,i)=>{
    check(a.left>=0&&a.top>=0&&a.right<=host.clientWidth&&a.bottom<=host.clientHeight,
      "offscreen label");
    check(labels.slice(i+1).every(b=>b.right<=a.left||a.right<=b.left||
      b.bottom<=a.top||a.bottom<=b.top),"overlapping labels");
  });
  const before=stage.stats().shadowBakes;
  for(let i=0;i<4;i++){stage.zoomBy(1.01);await frame();}
  check(stage.stats().shadowBakes===before,"rebaked shadows for same detail");
  stage.command("follow");await frame();
  const focused=stage.stats();
  check(focused.shadowBakes===before+1,"missed detail boundary");
  check(focused.visibleMachines>0&&focused.visibleMachines<48,"did not cull motion");
  return focused.visibleMachines;
}"""

MOTION = """async () => {
  const art=window.twinModels;
  const draws=[], trips=[];
  const activity=art.activity,loads=art.loads;
  art.activity=(g,e,p,s)=>{draws.push([e.key,p]);activity(g,e,p,s);};
  art.loads=(g,f,scene,t)=>{trips.push(t);loads(g,f,scene,t);};
  function update(tick,serial,progress,x,qty=1,seek=false){
    const lane={lane:1,serial,cycles:1,state:"busy",progress};
    stage.update({...data,run_id:"motion",paused:false,tick,seek,
      stations:[{...data.stations[0],x:5,y:3,lanes:[lane]}],
      transfers:[{source:-1,dest:0,x,y:3,qty,trip_id:"1",serial,kind:"raw"}]});
  }
  update(0,1,.1,0);
  await frame();
  update(1,1,.5,1);
  await frame();
  check(draws.at(-1)[1]>=.1&&draws.at(-1)[1]<.5,"missing same-part interpolation");
  check(trips.at(-1)[0].x < -8.4,"missing same-trip interpolation");
  const {scene,model,meshes}=stage.snapshot();
  const near=(a,b)=>Math.abs(a-b)<1e-5;
  check(near(scene.loads[0].x,-8.4)&&near(scene.loads[0].angle,0),"snapshot lagged display clock");
  update(2,2,.75,2);
  await frame();
  check(draws.at(-1)[1]===.75&&near(trips.at(-1)[0].x,-6),"interpolated across different parts");
  update(3,2,1,3,0,true);
  await frame();
  check(draws.at(-1)[1]===1&&near(Math.abs(trips.at(-1)[0].angle),Math.PI),"return angle or seek");
  update(4,2,1,2,0);
  await frame();
  check(draws.at(-1)[1]===1,"full extension wrapped back to zero");
  art.activity=activity;art.loads=loads;
  // The same primitives are used for GLB export, without creating extra GPU buffers.
  const resources=stage.stats().resources;
  const boxes=[];
  const sink=model((mesh,name)=>({push(...values){if(name==="box")boxes.push(values);}}));
  sink.begin();
  for(const state of ["idle","event","hold"])art.record(sink,{m:{state}},"motion");
  check(boxes[1][7]===boxes[2][7]&&boxes[1][7]>boxes[0][7],"same-time CSV bars hidden");
  for(const [name,count,size] of [["box",24,36],["cylinder",66,192]]){
    const {vertices:v,indices:idx}=meshes[name];
    check(v.length===6*count&&idx.length===size&&Math.max(...idx)<count,"wrong indexed layout");
    for(let i=0;i<size;i+=3){
      const a=idx[i]*6,b=idx[i+1]*6,c=idx[i+2]*6;
      const u=[0,1,2].map(k=>v[b+k]-v[a+k]),w=[0,1,2].map(k=>v[c+k]-v[a+k]);
      const d=v[a+3]*(u[1]*w[2]-u[2]*w[1])+v[a+4]*(u[2]*w[0]-u[0]*w[2])
              +v[a+5]*(u[0]*w[1]-u[1]*w[0]);
      check(d>0,"inverted triangle or degenerate face");
    }
  }
  update(5,2,1,2,0);
  await frame();
  const frozen=stage.stats();
  await frame();await frame();
  check(!frozen.active&&frozen.frames===stage.stats().frames,"stationary transition kept drawing");
  check(frozen.shadowBits===24&&frozen.stagingBytes<frozen.bufferBytes,"retained static staging buffers");
  stage.update({...data,eco:true});
  await frame();
  check(stage.stats().shadowBits===16,"eco shadow format");
  check(stage.stats().resources===resources,"snapshot allocated GPU objects");
  const gl=document.querySelector("canvas").getContext("webgl2");
  check(gl.getError()===gl.NO_ERROR,"WebGL error");
  stage.destroy();
  check(stage.stats().resources===0&&!document.querySelector("canvas"),"cleanup failed");
}"""


def pinch(page, x, y):
    """Send two simultaneous touches through Chromium, then tap the same point."""
    cdp = page.context.new_cdp_session(page)
    try:
        for event, gap in (("touchStart", 20), ("touchMove", 45), ("touchMove", 95), ("touchEnd", 0)):
            points = [{"x": x + i * gap, "y": y, "id": i + 1} for i in (-1, 1)] if gap else []
            cdp.send("Input.dispatchTouchEvent", {"type": event, "touchPoints": points})
            page.evaluate("frame()")
        assert not page.evaluate("picks")
        assert page.evaluate("stage.stats().visibleMachines") < 48
        page.touchscreen.tap(x, y)
        assert page.evaluate("picks") == [["M0", 1]]
    finally:
        cdp.detach()


def verify(entry, channel):
    with serve(entry) as url, sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel=channel)
        page = browser.new_page(viewport={"width": 1000, "height": 600}, has_touch=True,
                                reduced_motion="no-preference")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_content('<div id="fixture" style="position:absolute;inset:0"></div>')
        for name in ("twin-models.js", "twin-gl.js"):
            response = page.request.get(url + "/" + name)
            assert response.ok, name
            page.add_script_tag(content=response.text())
        count = page.evaluate(SETUP)
        # A rack and three neighbouring feeders can obstruct the back lane.
        for i in range(48):
            machine, lane = f"M{i // 4}", i % 4 + 1
            page.evaluate("""async ([selected,lane])=>{
                stage.update({...data, selected,lane});await frame();picks.length=0;
            }""", [machine, lane])
            page.mouse.click(500, 300)
            assert page.evaluate("picks") == [[machine, lane]], (machine, lane)
        print(f"PASS 48 lanes, alert priority, follow picks, {count} motion bounds in view, cached shadows")
        page.evaluate("async ()=>{stage.command('isolate');await frame();}")
        assert page.evaluate("stage.stats().visibleMachines") == 1
        page.evaluate("async ()=>{stage.topView();await frame();}")
        # Orthographic grid centre of M0, lane 1. Keep that point under the cursor.
        scale = min(988 / 29.09, 575 / 16.32) * .954
        cursor = (500 + (-3.5 * 2.4 - .5415) * scale, 300 + (-1.5 * 2.4 - .466) * scale)
        page.mouse.move(*cursor)
        for _ in range(3):
            page.mouse.wheel(0, -240)
            page.evaluate("frame()")
        page.mouse.click(*cursor)
        assert page.evaluate("picks.at(-1)") == ["M0", 1]
        page.evaluate("async ()=>{stage.topView();await frame();picks.length=0;}")
        pinch(page, *cursor)
        page.evaluate(MOTION)
        assert not errors, errors
        browser.close()
        print("PASS wheel and pinch zoom, cycle, serial, transfer, CSV, CPU geometry, WebGL cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    verify(args.entry, args.channel)
