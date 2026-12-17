"""Check delayed work, retained UI resources and large random CSV seeks on local Edge."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess

from playwright.sync_api import sync_playwright

from verify_twin_browser import ROOT, serve

# Read the raw API events, then seek with the public slider. Each sample is one
# synchronous batch, excluding CSV parsing, layout and GPU presentation time.
SEEK = """() => {
 const slider=$("rpSlider"),move=i=>{
   slider.value=i;slider.dispatchEvent(new Event("input"));
 };
 let seed=837;
 const steps=Array.from({length:300},()=>1+((seed=seed*16807%2147483647)%6000));
 const pump=()=>{
    const start=performance.now();
    for(const i of steps)move(i);
    return (performance.now()-start)*1000/steps.length;
 };
 pump();
 const times=Array.from({length:7},pump);
 const el=$("rpRows"), original=el.rows[0];
 for(const n of [1,2,64,65,5999,6000,63,24,...steps]){
   move(n);
   const count=k=>Number($("rp"+k).textContent.replaceAll(",",""));
   const g=Math.ceil(n/3),e=Math.floor((n+1)/3),x=Math.floor(n/3);
   if(count("Generation")!==g||count("Entry")!==e||count("Exit")!==x||
      count("Review")!==0||el.rows.length!==Math.min(6,n)||
      [...el.rows].some((r,j)=>Number(r.cells[0].textContent)!==n+1-j))
        throw Error("Replay mismatch at "+n);
 }
 return {times,reuse:original===el.rows[0]};
}"""


def replay(page, base, original):
    if original:
        raw = subprocess.check_output(
            ["git", "show", "8273c66:factory_lab/static/replay.js"], cwd=ROOT)
        page.route("**/replay.js", lambda route: route.fulfill(body=raw, content_type="application/javascript"))
    if not original:
        hold = []
        page.route("**/api/studio", lambda route: hold.append(route), times=1)
    page.goto(base + "/studio")
    if not original:
        page.wait_for_selector(".workspace[inert]")
        assert hold
        hold[0].continue_()
        page.wait_for_selector(".workspace:not([inert])")
        active = page.get_attribute("#eco", "aria-pressed")
        page.click("#eco")
        assert page.get_attribute("#eco", "aria-pressed") != active
        page.click("#eco")
    page.click("#replay")
    page.wait_for_selector("#rpView:visible")
    rows = ["fauf,materialnummer,menge,arbeitsstation,eventtyp,zustand,zeitstempel,tag_id"]
    for i in range(6000):
        kind = ("Generation", "Entry", "Exit")[i % 3]
        minute, sec = divmod(i // 3, 60)
        rows.append(f"A,B,1,C,{kind},,2025-01-01 00:{minute:02}:{sec:02}+00,T{i//3}")
    data = "\n".join(rows).encode()
    page.set_input_files("#rpFile", dict(name="large.csv", mimeType="text/csv", buffer=data))
    page.wait_for_selector('#rpSlider[max="6000"]')
    stats = page.evaluate(SEEK)
    print(json.dumps(dict(script="previous" if original else "current", reuse=stats["reuse"],
                          median_us=round(statistics.median(stats["times"]), 2), samples=stats["times"])))
    if original:
        return
    assert stats["reuse"]
    page.evaluate("""()=>{
        $("rpSlider").value="1";
        $("rpSlider").dispatchEvent(new Event("input"));
        $("rpRate").value="1";
        $("rpPlay").click();
        if($("rpPlay").textContent!=="일시정지"||$("rpSlider").value!=="3")throw Error("tie");
        $("rpPlay").click();
        $("rpClose").click();
    }""")
    page.wait_for_selector("#rpRows:empty", state="attached")


def studio(page):
    page.click("#planner")
    page.wait_for_selector("#plSave:visible")
    page.fill('.plOrder:first-child [data-plan=quantity]', "7")
    page.click("#plClose")
    page.wait_for_selector("#planDialog:empty", state="attached")
    page.click("#planner")
    assert page.input_value('.plOrder:first-child [data-plan=quantity]') == "7"
    page.click("#plClose")
    page.wait_for_selector("#planDialog:empty", state="attached")

    # Delay a valid import until after production has actually started.
    file = json.dumps(page.evaluate("presets[1]")).encode()
    page.evaluate("""()=>{
        const check=valid;
        window.resume=null;
        valid=async c=>{
          const result=await check(c);
          await new Promise(ok=>window.resume=ok);
          return result;
        };
    }""")
    page.set_input_files("#import", dict(name="plant.json", mimeType="application/json", buffer=file))
    page.wait_for_function("()=>!!window.resume")
    assert page.evaluate("""async ()=>{
        const before=cfg.name;
        if(!await act("start",{config:cfg}))return false;
        toggle(false);render();
        window.resume();
        await new Promise(r=>setTimeout(r,20));
        return cfg.name===before&&cfg.name===session.config.name&&plant.tick===0;
    }""")
    page.click("#ops")
    page.wait_for_selector("#opsPanel")
    page.click("#close")
    page.wait_for_selector("#content:empty", state="attached")
    print("PASS plan cleanup, retained draft, delayed import and closed operations panel")


def vision(page, base):
    hold = []
    page.route("**/api/state", lambda route: hold.append(route), times=1)
    page.goto(base + "/")
    page.wait_for_selector("#pause:disabled")
    assert hold
    hold[0].continue_()
    page.wait_for_selector("#pause:enabled")
    assert page.evaluate("""async ()=>{
        await control("pause",{value:true});
        await new Promise(requestAnimationFrame);
        const canvas=$("plot"), real=draw;
        let calls=0;
        draw=()=>{calls++;real();};
        for(let i=0;i<120;i++)canvas.dispatchEvent(new PointerEvent('pointermove',{clientX:i}));
        await new Promise(requestAnimationFrame);
        draw=real;
        return calls===1;
    }""")
    print("PASS delayed startup and coalesced pointer events")


def maintenance(page, base):
    # A slow reread and a late response from a hidden tab must not enable
    # decisions from an older experiment.
    page.goto(base + "/maintenance")
    page.wait_for_selector("#floor .machine")
    page.click("#skip")
    page.wait_for_selector("[data-action=ack]")
    page.click("a[href='#history']")
    page.wait_for_selector("#history [data-action=reload]")
    page.route("**/api/maintenance", lambda route: route.abort(), times=1)
    page.click("#history [data-action=reload]")
    page.click("#alert [data-action=reload]")
    page.wait_for_selector("#history [data-action=reload]")
    hold = []
    page.route("**/api/maintenance?history=0", lambda route: hold.append(route), times=1)
    with page.expect_request("**/api/maintenance?history=0"):
        page.click("a[href='#live']")
    page.wait_for_selector("#live[inert]")
    assert hold
    hold[0].continue_()
    page.wait_for_selector("#live:not([inert]) [data-action=ack]")
    page.click("[data-action=ack]")
    page.wait_for_selector("[data-action=defer]")
    def stale(route):
        state = route.fetch().json()
        review = state["experiment"]["active"][0]["review"]
        review.update(can_approve=False, risk="unknown", reason="측정 재검토")
        route.fulfill(json=state)

    page.route("**/api/maintenance?history=0", stale, times=1)
    page.reload()
    page.wait_for_selector("#live .recheck:has-text('판단 보류')")
    assert not page.locator("#live [data-action=approve]").count()
    print("PASS maintenance delayed switch, retry and stale same-tick advice")


def verify(entry, baseline):
    with serve(entry) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        try:
            for original in ([True, False] if baseline else [False]):
                page = browser.new_page(reduced_motion="reduce")
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.set_default_timeout(12000)
                replay(page, base, original)
                if not original:
                    studio(page)
                    vision(page, base)
                    maintenance(page, base)
                assert not errors, errors
                page.close()
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--baseline", action="store_true", help="Compare replay.js from trusted 8273c66")
    args = parser.parse_args()
    verify(args.entry, args.baseline)
