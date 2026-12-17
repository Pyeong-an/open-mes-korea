"""Exercise a normal operator's workflow, replay isolation and failure handling in Edge."""
import argparse
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from verify_twin_browser import ROOT, serve


def until(page, expr, seconds=10):
    deadline = monotonic() + seconds
    while not page.evaluate(expr):
        if monotonic() >= deadline:
            raise AssertionError((expr, page.locator("body").inner_text()[:420]))
        page.wait_for_timeout(80)


def tool(page, name):
    page.click(f'[data-tw="{name}"]')


def tick(page, n):
    page.wait_for_selector(f'.tw[data-tick="{n}"]')


def painted(page):
    page.wait_for_selector(".tw-canvas canvas")
    until(page, """() => {
      const gl=document.querySelector('.tw-canvas canvas').getContext('webgl2');
      const p=new Uint8Array(4);
      gl.readPixels(5,5,1,1,gl.RGBA,gl.UNSIGNED_BYTE,p);
      return p[1]>0 && gl.getError()===0;
    }""")


def guide(page, url, requests):
    page.goto(url + "/maintenance")
    page.wait_for_selector("#floor .machine")
    assert not any("/twin-gl" in path or "/twin-models" in path for _, path in requests)
    tool(page, "open")
    painted(page)
    page.click("#skip")
    tick(page, 110)
    assert "위험" in page.inner_text(".tw-focus strong")
    assert "정상 범위" in page.inner_text(".tw-explain")
    for name in ("wide", "zoomIn", "zoomOut", "follow", "isolate", "top", "home"):
        tool(page, name)
    page.keyboard.press("Escape")
    assert not page.locator(".tw-wide").count()
    page.select_option(".tw-focus select", "0")
    assert page.locator("[data-tw=act]").is_hidden()
    page.select_option(".tw-focus select", "1")
    tool(page, "act")
    page.click("[data-action=ack]")
    page.click("[data-action=approve]")
    page.wait_for_selector("#decisions .action")
    page.click("#skip")
    tick(page, 211)
    assert "125초" not in page.inner_text("#results")
    page.click("[data-action=reveal]")
    page.wait_for_selector("#results table")
    result = page.inner_text("#results")
    assert all(k in result for k in ("125초", "211", "244", "시드 42")), result
    posts = requests.count(("POST", "/api/maintenance"))
    assert posts == 6, requests
    tool(page, "history")
    page.wait_for_selector(".tw-time:visible")
    assert page.evaluate("document.querySelector('#skip').closest('[inert]')!==null")
    assert page.locator(".tw-time select option[value='110']").count() >= 3
    for n in (81, 110, 111, 120):
        page.select_option(".tw-time select", str(n))
        tick(page, n)
        painted(page)
        if n <= 110:
            assert page.locator(".tw-score path").count()
        else:
            assert "정비" in page.inner_text(".tw-detail")
    tool(page, "back")
    tick(page, 119)
    tool(page, "forward")
    tick(page, 120)
    tool(page, "play")
    until(page, "Number(document.querySelector('.tw').dataset.tick)>120")
    tool(page, "play")
    assert posts == requests.count(("POST", "/api/maintenance"))
    tool(page, "live")
    tick(page, 211)
    page.select_option("#mode", "drift")
    page.click("#start")
    tick(page, 1)
    page.click("#skip")
    tick(page, 79)
    page.click("[data-action=ack]")
    page.click("[data-action=defer]")
    page.wait_for_selector("#decisions .deferred")
    page.click("#skip")
    tick(page, 89)
    page.click("[data-action=ack]")
    page.wait_for_selector("#decisions button:disabled")
    assert "승인 불가" in page.inner_text("#decisions")
    page.reload()
    tool(page, "open")
    tick(page, 89)
    print("PASS guide, same-tick approval, replay lock, recovery and stale drift", flush=True)


def mobile(page, url):
    page.goto(url + "/maintenance?twin=1")
    painted(page)
    for w in (320, 375, 768, 1280):
        page.set_viewport_size({"width": w, "height": 850})
        page.wait_for_timeout(150)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), w
        assert page.evaluate("""() => Array.from(document.querySelectorAll('.tw button,.tw select'))
            .every(el=>!el.clientWidth||el.getBoundingClientRect().right<=innerWidth+1)"""), w
        if w == 320:
            page.tap("[data-tw=top]")
            page.tap("[data-tw=home]")
            page.focus(".tw-focus select")
            page.keyboard.press("Home")
            page.keyboard.press("Enter")
            assert page.input_value(".tw-focus select") == "0"
            tool(page, "history")
            page.wait_for_selector(".tw-time:visible")
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            tool(page, "live")
    page.evaluate("""document.querySelector('.tw canvas').getContext('webgl2')
        .getExtension('WEBGL_lose_context').loseContext()""")
    page.wait_for_selector("#floor .machine")
    assert "경량" in page.inner_text(".tw-message")
    tool(page, "open")
    painted(page)
    page.once("dialog", lambda d: d.accept())
    page.select_option("#mode", "pair")
    page.click("#start")
    tick(page, 1)
    page.click("#skip")
    tick(page, 92)
    page.click("#skip")
    tick(page, 97)
    for index, station in (("0", "FEED-01"), ("1", "PRESS-02")):
        page.select_option(".tw-focus select", index)
        tool(page, "act")
        assert station in page.evaluate("document.activeElement.closest('.action').innerText")
    page.add_init_script("""const get=HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext=function(t,...args){
          return t==='webgl2'?null:get.call(this,t,...args);
        };""")
    page.reload()
    page.wait_for_selector(".tw-message:visible")
    assert page.is_visible("#floor") and page.locator(".tw canvas").count() == 0
    print("PASS responsive touch, keyboard, WebGL loss, reopen and unsupported graphics", flush=True)


def vision(page, url, requests):
    page.goto(url + "/?twin=1")
    painted(page)
    until(page, "!!state")
    page.click("#pause")
    until(page, "state.paused")
    n = page.evaluate("state.tick")
    page.wait_for_timeout(250)
    count = page.evaluate("twinView.stats().frames")
    page.wait_for_timeout(1050)
    assert page.evaluate("state.tick") == n and page.evaluate("twinView.stats().frames") == count
    before = len(requests)
    for speed in (2, 4, 16, 1):
        page.click(f'[data-speed="{speed}"]')
        until(page, f"state.speed==={speed}")
    assert requests[before:].count(("POST", "/api/control")) == 4
    page.evaluate("""() => {
      const f=window.twinFixed(state,'vision');
      twinView.update(f);twinView.update({...f,tick:f.tick-1});
      twinView.update({...f,source:'studio',tick:f.tick+2});
    }""")
    tick(page, n)
    # Let the existing poll time out. No extra 3D poll or user action is needed for recovery.
    page.evaluate("""() => {
      const original=window.fetch;
      window.fetch=(path,opts)=>{
        if(!path.startsWith('/api/state'))return original(path,opts);
        window.fetch=original;
        return new Promise((resolve,reject)=>opts.signal.addEventListener('abort',()=>reject(opts.signal.reason)));
      };
    }""")
    page.wait_for_selector('.tw[data-mode="offline"]', timeout=12000)
    page.wait_for_selector('.tw[data-mode="live"]')
    tick(page, n)
    page.click("#orderButton")
    until(page, "!!state.order")
    page.click('[data-speed="16"]')
    until(page, "state.order?.phase==='completed'", 60)
    tick(page, 410)
    assert page.evaluate("state.order.good===100&&state.order.defects.join()==='17,52,88'")
    page.select_option(".tw-focus select", "2")
    tool(page, "act")
    page.wait_for_selector('#photo[src$="/103.png"]')
    before = len(requests)
    tool(page, "history")
    page.wait_for_selector(".tw-time:visible")
    for i in (17, 52, 88):
        option = page.locator(".tw-time option").filter(has_text=f"검사 #{i} ")
        page.select_option(".tw-time select", option.get_attribute("value"))
        page.wait_for_selector(f'.tw-photo img[src$="/{i}.png"]')
        until(page, "document.querySelector('.tw-photo img').naturalWidth>0")
        assert f"F{i-4}" in page.inner_text(".tw-foot") and "불량" in page.inner_text(".tw-photo")
    assert all(method == "GET" for method, _ in requests[before:])
    tool(page, "live")
    tick(page, 410)
    print("PASS idle, speeds, stale/reordered input, reconnect, all 3 reject images and FIFO", flush=True)


def verify(entry, channel):
    with serve(entry) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        errors, requests = [], []
        for case in ("care", "mobile", "vision"):
            page = browser.new_page(has_touch=case == "mobile", reduced_motion="reduce")
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda e: errors.append(e.text) if e.type == "error" else None)

            def log(req):
                if not req.url.startswith(url + "/"):
                    errors.append(req.url)
                requests.append((req.method, urlsplit(req.url).path))

            page.on("request", log)
            try:
                if case == "care":
                    guide(page, url, requests)
                elif case == "mobile":
                    mobile(page, url)
                else:
                    vision(page, url, requests)
            finally:
                page.close()
                assert not errors, errors[:6]
        browser.close()
        print("PASS all browser requests stayed on loopback", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    verify(args.entry, args.channel)
