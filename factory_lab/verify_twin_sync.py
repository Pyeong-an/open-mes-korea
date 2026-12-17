"""Optional Edge regression checks for source time, revision conflicts and replay races."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from verify_twin_browser import ROOT, serve
from verify_twin_ui import painted, tick, tool, until


def refresh(page):
    tool(page, "resync")
    page.wait_for_selector('.tw[data-mode="live"] canvas')
    assert page.locator(".tw-message").is_hidden()


def care(operator, peer, url):
    operator.goto(url + "/maintenance?twin=1")
    painted(operator)
    operator.click("#skip")
    tick(operator, 110)
    peer.goto(url + "/maintenance")
    peer.wait_for_selector("[data-action=ack]")
    tool(operator, "history")
    operator.wait_for_selector(".tw-time:visible")
    tool(operator, "back")
    tick(operator, 109)
    peer.click("[data-action=ack]")
    operator.wait_for_selector('.tw-message:has-text("다른 탭")')
    tick(operator, 109)  # the recording must not move under the observer's cursor
    tool(operator, "live")
    tick(operator, 110)
    assert operator.locator(".tw").get_attribute("data-quality") == "stale"
    assert "신호 유효" not in operator.inner_text(".tw-explain")
    assert operator.locator("#skip").is_disabled()
    refresh(operator)
    operator.wait_for_selector("[data-action=defer]")
    # A different client without BroadcastChannel can change decisions at the same tick.
    assert peer.evaluate("""async () => {
        const get=await (await fetch('/api/maintenance?history=0')).json();
        const {event_id, revision, lane, equipment_id}=get.experiment.active[0];
        const response=await fetch('/api/maintenance',{method:'POST',
          headers:{'Content-Type':'application/json'},body:JSON.stringify({
            action:'defer',delay:10,version:get.version,event_id,revision,lane,equipment_id})});
        return response.ok && (await response.json()).experiment.tick===110;
    }""")
    tool(operator, "history")
    operator.wait_for_selector('.tw-message:has-text("변경 이력")')
    assert operator.locator(".tw-time").is_hidden()
    refresh(operator)
    print("PASS same-tick peer changes, isolated replay and server revision mismatch", flush=True)


def quality(page):
    page.select_option("#mode", "quality")
    page.once("dialog", lambda d: d.accept())
    page.click("#start")
    tick(page, 1)
    assert "서버 확인" in page.inner_text(".tw-foot small")
    page.click("#skip")
    until(page, "Number(document.querySelector('.tw').dataset.tick)>110")
    tool(page, "history")
    page.wait_for_selector(".tw-time:visible")
    for at, sample, code in [(21, 21, "missing"), (39, 39, "stuck"), (59, 59, "range"),
                             (76, 76, "unit"), (93, 92, "duplicate"), (94, 94, "gap"),
                             (109, 106, "reversed")]:
        page.select_option(".tw-time select", str(at))
        tick(page, at)
        assert page.locator(".tw").get_attribute("data-quality") == code
        assert f"표본 {sample}초" in page.inner_text(".tw-explain")
        assert "판정 보류" in page.inner_text(".tw-score")
    tool(page, "live")
    print("PASS sample and simulation clocks and all seven collection faults", flush=True)


def reopen_outdated(page, expected_tick):
    tool(page, "lite")
    tool(page, "open")
    page.wait_for_selector(".tw-studio canvas")
    until(page, "studioView.stats()?.frames > 0", seconds=3)
    assert page.locator(".tw-studio").get_attribute("data-mode") == "offline"
    assert page.locator(".tw-studio").get_attribute("data-tick") == str(expected_tick)
    assert page.locator(".tw-studio [data-tw=export]").is_disabled()
    assert page.locator(".tw-studio [data-tw=history]").is_disabled()
    assert page.locator(".tw-studio [data-tw=resync]").is_visible()


def studio(operator, peer, url):
    operator.goto(url + "/studio?twin=1")
    painted(operator)
    tool(operator, "rotate")
    local = operator.evaluate("cfg.stations[0].facing")
    peer.goto(url + "/studio")
    until(peer, "!!studioView")
    assert peer.evaluate("""async () => {
        if(!await act("start",{config:presets[3]}))return false;
        toggle(false);render(false);
        return act('advance',{seconds:21});
    }""")
    operator.wait_for_selector('.tw-message:has-text("설계는 파일로")')
    reopen_outdated(operator, 0)
    assert operator.evaluate("cfg.stations[0].facing") == local
    assert not operator.evaluate("act('start',{config:cfg})")
    refresh(operator)
    tick(operator, 21)
    operator.click("#cycleSignal")
    operator.wait_for_selector('.tw-values:has-text("표본 경과")')
    peer.goto(url + "/maintenance#cycle")
    peer.locator("[data-action=propose]:enabled").first.click()
    operator.wait_for_selector('.tw-message:has-text("다른 탭")')
    reopen_outdated(operator, 21)
    assert operator.locator("#cycleSignal").is_disabled()
    assert operator.locator("#cycleSignal + a").is_hidden()
    assert not operator.evaluate("act('advance',{seconds:1})")
    refresh(operator)
    assert operator.evaluate("act('advance',{seconds:1})")
    peer.wait_for_selector('#alert:has-text("다른 탭")')
    assert not peer.locator("#cycle [data-action=ack]:enabled").count()
    print("PASS draft preservation and bidirectional Studio / maintenance invalidation", flush=True)


def history(page, url):
    page.goto(url + "/?twin=1")
    painted(page)
    until(page, "state?.tick>1")
    # Simulate headers arriving on time, then the body hanging until aborted.
    page.evaluate("""() => {
        const real=fetch, later=setTimeout;
        window.fetch=(path,options)=>{
            if(!path.startsWith('/api/twin?'))return real(path,options);
            window.fetch=real;
            return Promise.resolve({ok:true,json:()=>new Promise((_,reject)=>
                options.signal.addEventListener('abort',()=>reject(options.signal.reason)))});
        };
        window.setTimeout=(fn,delay,...args)=>later(fn,delay===20000?100:delay,...args);
    }""")
    tool(page, "history")
    page.wait_for_selector('.tw-message:has-text("초과")')
    assert page.evaluate("state.paused&&!twinView.reviewing")

    def unordered(route):
        response = route.fetch()
        data = response.json()
        data["frames"][1]["tick"] = data["frames"][0]["tick"]
        route.fulfill(json=data)

    page.route("**/api/twin?*", unordered, times=1)
    tool(page, "history")
    page.wait_for_selector('.tw-message:has-text("시각 순서")')
    tool(page, "history")
    page.wait_for_selector(".tw-time:visible")
    tool(page, "live")
    print("PASS replay body timeout, unordered frames rejected, retry succeeded", flush=True)


def verify(entry, channel):
    with serve(entry) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        context = browser.new_context(reduced_motion="reduce")
        operator, peer = context.new_page(), context.new_page()
        errors = []
        for page in (operator, peer):
            page.set_default_timeout(12000)
            page.on("pageerror", lambda e: errors.append(str(e)))
        context.on("request", lambda r: None if r.url.startswith(url + "/") else errors.append(r.url))
        care(operator, peer, url)
        quality(operator)
        studio(operator, peer, url)
        history(operator, url)
        browser.close()
        assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    verify(args.entry, args.channel)
