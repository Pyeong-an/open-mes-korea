"""Record the real offline UI with Korean captions. No external video assets."""
import argparse
from pathlib import Path
import subprocess

from playwright.sync_api import sync_playwright

from verify_twin_browser import ROOT, serve
from verify_twin_ui import painted, tick, tool, until

FPS = 15
CAPTION = """([label,text,selector,offset])=>{
  let caption=document.getElementById('film-caption');
  if(!caption){
    document.body.style.paddingBottom='920px';
    const ribbon=document.createElement('div');
    ribbon.style.cssText="position:fixed;top:0;left:0;width:100%;height:54px;z-index:2147483647;"+
      "display:flex;align-items:center;justify-content:space-between;padding:0 45px;box-sizing:border-box;"+
      "font:600 16px Segoe UI,Malgun Gothic,sans-serif;background:#0c3548;color:white;pointer-events:none";
    ribbon.innerHTML='<b>FACTORY LAB　<span style="color:#7aead3">3D</span></b><span>디지털 트윈　/　가상 생산 실험</span>';
    document.body.append(ribbon);
    caption=document.createElement('div');
    caption.id='film-caption';
    caption.style.cssText='position:fixed;bottom:0;left:0;width:100%;box-sizing:border-box;z-index:2147483647;'+
      'height:94px;display:flex;align-items:center;gap:24px;padding:0 45px;pointer-events:none;'+
      'font:600 22px Malgun Gothic,sans-serif;color:#f3fbff;background:#082b3b;letter-spacing:-0.6px';
    const badge=document.createElement('strong'), title=document.createElement('span');
    badge.style.cssText='font-size:17px;color:#70efcf;padding-right:24px;border-right:1px solid #42697a;';
    caption.append(badge,title);
    document.body.append(caption);
  }
  caption.children[0].textContent=label;
  caption.children[1].textContent=text;
  const rect=document.querySelector(selector).getBoundingClientRect();
  window.scrollBy({top:rect.top-offset,behavior:"instant"});
}"""


def film(page, base, sink, preview):
    total = 0

    def capture(n=1):
        nonlocal total
        jpeg = page.screenshot(type="jpeg", quality=93)
        sink.write(jpeg * n)
        total += n

    def title(label, text, selector=".tw", offset=68):
        page.evaluate(CAPTION, [label, text, selector, offset])
        page.wait_for_timeout(140)

    def hold(seconds):
        capture(round(FPS * seconds))

    def live(seconds):
        for _ in range(round(FPS * seconds)):
            capture()

    def orbit(delta):
        box = page.locator(".tw-canvas").first.bounding_box()
        x, y = box["x"] + box["width"] * .49, box["y"] + box["height"] * .75
        page.mouse.move(x, y)
        page.mouse.down()
        for i in range(1, 25):
            page.mouse.move(x + delta * i / 24, y + i * .7)
            capture()
        page.mouse.up()

    def seek(n):
        page.select_option(".tw-time select", str(n))
        tick(page, n)
        painted(page)

    page.goto(base + "/maintenance?twin=1")
    painted(page)
    page.click("#play")
    until(page, "Number(document.querySelector('.tw').dataset.tick)>1")
    title("01　가상 주문", "공급과 압입, 포장을 거쳐 양품 50개를 215초 안에 출하합니다.")
    live(2.5)
    orbit(-52)
    tool(page, "home")
    page.click("#play")
    page.wait_for_timeout(300)
    page.click("#skip")
    tick(page, 110)
    if preview:
        page.evaluate("document.querySelector('#film-caption').hidden=true")
        page.locator(".tw").screenshot(path=preview)
    title("02　위험 감지", "압입기의 진동이 정상 범위를 벗어났습니다. 110초에 정비 권고가 뜹니다.")
    page.evaluate("document.querySelector('#film-caption').hidden=false")
    hold(2)
    tool(page, "follow")
    hold(1.5)
    tool(page, "home")
    tool(page, "act")
    title("03　작업자 판단", "권고를 확인하고 가상 정비를 승인합니다. 승인 전에는 정비가 시작되지 않습니다.",
          "#decisions", 390)
    hold(1.8)
    page.click("[data-action=ack]")
    page.wait_for_selector("[data-action=approve]")
    hold(1.8)
    page.click("[data-action=approve]")
    until(page, "!document.querySelector('[data-action=approve]')")
    hold(1.4)
    page.click("#skip")
    tick(page, 211)
    tool(page, "history")
    page.wait_for_selector(".tw-time:visible")
    seek(81)
    title("04　기록 재생", "초기 징후는 81초에 나타났습니다. 아래 사건 목록으로 시점을 옮길 수 있습니다.")
    hold(3)
    seek(111)
    title("05　정비", "111초에 정비를 시작합니다. 압입기는 가공을 멈추고, AI는 판정을 보류합니다.")
    hold(2.2)
    for _ in range(9):
        tool(page, "forward")
        capture(3)
    tick(page, 120)
    title("06　복구", "120초에 정비가 끝납니다. 재가동한 뒤 새 측정값이 모이면 다시 판단합니다.")
    hold(1.8)
    for _ in range(12):
        tool(page, "forward")
        capture(3)
    tool(page, "live")
    page.click("[data-action=reveal]")
    page.wait_for_selector("#results table")
    title("07　정책 비교", "같은 모의 주문에서 즉시 승인하면 211초, 고장 후 수리하면 244초에 출하합니다.",
          "#results", 155)
    hold(4)
    page.goto(base + "/?twin=1")
    painted(page)
    page.click("#orderButton")
    until(page, "!!state.order")
    page.click('[data-speed="16"]')
    title("08　비전 검사", "별도 검사 주문입니다. 포장 순서에 따라 모의 부품 번호와 사진을 연결합니다.")
    live(4)
    until(page, "state.order?.phase==='completed'", 60)
    tool(page, "history")
    page.wait_for_selector(".tw-time:visible")
    for n in (17, 52, 88):
        option = page.locator(".tw-time option").filter(has_text=f"검사 #{n} ")
        page.select_option(".tw-time select", option.get_attribute("value"))
        until(page, "document.querySelector('.tw-photo img')?.naturalWidth>0")
        title("09　불량 추적", f"검사 #{n}의 균열을 확인합니다. 103개를 검사해 양품 100개를 채웠습니다.",
              ".tw", 68)
        hold(1.7)
    tool(page, "live")
    page.click("#rejectTray button:nth-child(2)")
    page.wait_for_selector('#photo[src$="/52.png"]')
    title("09　불량 추적", "52번 제품을 다시 열어 균열 위치와 검사 판정을 대조합니다.")
    hold(2.8)
    page.goto(base + "/studio?twin=1")
    painted(page)
    page.evaluate("install(presets[5])")
    tool(page, "top")
    title("10　공장 설계", "설비의 위치와 방향을 정합니다. 공정 순서는 아래 목록에서 바꿉니다.", ".tw-studio", 68)
    hold(1.5)
    tool(page, "rotate")
    hold(1.5)
    page.evaluate("""() => {
      const draft=structuredClone(cfg), points=[[0,1],[7,4],[7,1],[0,4],[8,2]];
      draft.stations.forEach((s,i)=>{[s.x,s.y]=points[i];});
      install(draft);
    }""")
    page.click(".tw-routes summary")
    title("11　운반 구간", "배치를 바꿔 교차하는 구간을 찾습니다. 편도 시간에는 대기와 우회가 빠져 있습니다.",
          ".tw-routes", 650)
    hold(3)
    page.click(".tw-routes summary")
    page.evaluate("install(presets[5])")
    tool(page, "home")
    page.click("#play")
    until(page, "!!plant && plant.tick>=1")
    title("12　병렬 생산", "자재와 재공품, 병렬 설비와 운반차의 상태를 같은 생산 시계로 확인합니다.", ".tw-studio", 68)
    live(3)
    orbit(63)
    title("13　장면 저장", "저장 창을 연 시점의 전체 배치를 상태와 함께 GLB 한 파일에 담습니다.", ".tw-studio", 68)
    tool(page, "export")
    page.wait_for_selector(".tw-export")
    hold(3)
    page.keyboard.press("Escape")
    page.wait_for_selector(".tw-export", state="detached")
    title("Factory Lab　3D", "가상 데이터 시연입니다. 실측 치수와 센서 연결은 현장 검증이 필요합니다.", ".tw-studio", 68)
    live(3)
    return total


def record(entry, channel, output, preview):
    from imageio_ffmpeg import get_ffmpeg_exe
    cmd = [get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-n",
           "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(FPS), "-i", "-",
           "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "3",
           "-crf", "17", "-movflags", "+faststart", str(output)]
    if output.exists() or (preview and preview.exists()):
        raise FileExistsError("Choose new paths for the video and screenshot.")
    with serve(entry) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        page = browser.new_page(viewport={"width": 1440, "height": 1024}, device_scale_factor=1)
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
            frames = film(page, base, encoder.stdin, preview)
            encoder.stdin.close()
            if encoder.wait(timeout=40):
                raise RuntimeError("Video encoding failed")
        browser.close()
        assert not errors, errors
        print(f"{frames} frames at {FPS} fps, {frames / FPS:.1f} s, {output.stat().st_size:,} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    record(args.entry, args.channel, args.output, args.preview)
