"use strict";

let diagnostics=false, pinned=0, lastRun="", lastCount=-1;
const num=n=>String(n).padStart(3,"0");
const picture=n=>"/inspection/"+state.run_id+"/"+n+".png";

function bindOrder() {
  $("orderButton").onclick=()=>{
    const o=state.order;
    if(!o) return startOrder();
    if(o.error) return control("retry_order",{run_id:state.run_id});
    orderReport();
  };
  $("repeat").onclick=startOrder;
  $("switchPanel").onclick=()=>{diagnostics=!diagnostics; render();};
  $("follow").onclick=()=>{pinned=0; renderOrder();};
  $("visionHelp").onclick=()=>showModal("AI 비전 검사",
    "<p>가상 카메라가 와셔 표면을 96 × 96 크기로 촬영합니다. 밝기 차이와 어두운 선의 연속성을 측정해, 합성 이미지 32장에서 학습한 양품·균열 두 그룹 중 어느 쪽에 가까운지 계산합니다.</p>"+
    "<p>균열 점수 50점 이상이면 분리합니다. 빨간 테두리는 모델이 찾은 위치입니다. 번호와 정답은 판정에 쓰이지 않습니다.</p>"+
    "<p>별도 합성 이미지 64장에서 균열 32개 중 31개를 잡았고 정상 32개는 모두 통과했습니다. 실제 카메라 성능은 검증하지 않았습니다.</p>");
}

async function startOrder() {
  if(!state || busy) return;
  $("orderButton").disabled=$("repeat").disabled=true;
  $("orderButton").textContent="작업지시 확인 중…";
  try { await control("start_order",{run_id:state.run_id}); }
  finally { renderOrder(); }
}

function orderReport() {
  const o=state.order, r=o.receipt;
  const yieldPct=o.checked?(100*o.good/o.checked).toFixed(1)+"%":"—";
  const extraTime=o.extra?state.tick-o.ticks[o.target-1]:0;
  const proof=!o.connected?"<p>독립 실행 중입니다. 이 주문은 로컬 시뮬레이션에만 기록됩니다.</p>":
    !r?"<p>작업지시 응답 대기 중입니다.</p>":
    `<p>MES 작업번호<br><code>${r.work_order_no}</code></p>`+
    (r.result_id?`<p>저장 확인 · 양품 ${r.good}개, 불량 ${r.rejected}개<br><code>${r.result_id}</code></p>`:
      "<p>MES가 작업지시를 진행 중으로 기록했습니다. 목표를 달성하면 최종 실적을 저장하고 다시 조회합니다.</p>");
  showModal(o.phase==="completed"?"생산 완료 보고서":"생산 현황",
    `<div class="summary">양품 달성 <b>${o.good} / ${o.target}개</b></div>
    <table><thead><tr><th>총검사</th><th>불량</th><th>추가 생산</th><th>양품률</th></tr></thead>
    <tbody><tr><td>${o.checked}개</td><td>${o.rejected}개</td><td>${o.extra}개</td><td>${yieldPct}</td></tr></tbody></table>
    <p>시뮬레이션 경과 ${clock(state.tick)} · 100번째 검사 이후 ${extraTime}초</p>`+
    (o.rejected?`<p>분리한 제품 · ${o.defects.map(n=>"#"+num(n)).join("　")}</p>`:"")+proof+
    `<a class="btn primary" href="/inspection/${state.run_id}/results.csv" download>제품별 검사 CSV 저장</a>`);
}

function viewPiece(index) {
  pinned=index;
  renderOrder();
  if(matchMedia("(max-width:790px)").matches) $("vision").scrollIntoView({block:"center"});
}

function updatePieces(o) {
  const grid=$("pieces");
  if(lastCount<0) {
    grid.replaceChildren();
    $("rejectTray").replaceChildren();
  }
  // Every rejected product opens one extra slot. Preserve keyboard focus
  // while the clock runs by updating buttons in place.
  for(let i=grid.childElementCount+1;i<=o.target+o.rejected;i++) {
    const button=document.createElement("button");
    button.disabled=true;
    button.textContent=i;
    button.title="검사 대기";
    button.onclick=()=>viewPiece(i);
    grid.append(button);
  }
  for(let i=Math.max(lastCount+1,1);i<=o.checked;i++) {
    const button=grid.children[i-1], reject=o.defects.includes(i);
    button.disabled=false;
    button.className=reject?"reject":"pass";
    button.title=`#${num(i)} · ${reject?"불량":"양품"} · ${o.scores[i-1]}점`;
    button.setAttribute("aria-label",button.title);
  }
  const tray=$("rejectTray");
  if(tray.querySelectorAll("button").length!==o.rejected || lastCount<0) {
    tray.replaceChildren();
    for(const i of o.defects) {
      const button=document.createElement("button");
      button.innerHTML=`<img alt="균열 와셔" src="${picture(i)}"><span>#${num(i)}</span>`;
      button.onclick=()=>viewPiece(i);
      tray.append(button);
    }
    if(!o.rejected) tray.textContent="분리된 제품이 없습니다.";
  }
  lastCount=o.checked;
}

function renderOrder() {
  const o=state.order, connected=state.mes.enabled;
  if(lastRun!==state.run_id) {
    lastRun=state.run_id;
    lastCount=-1;
    pinned=0;
    diagnostics=false;
  }
  const done=o?.phase==="completed", locked=!!o && o.phase!=="running";
  const vision=!!o && !diagnostics;
  $("orderStats").hidden=$("switchPanel").hidden=!o;
  $("repeat").hidden=!done;
  $("orderButton").disabled=$("repeat").disabled=false;
  $("orderError").hidden=!o?.error;
  $("vision").hidden=$("history").hidden=!vision;
  $("trends").hidden=$("inspector").hidden=vision;
  $("switchPanel").textContent=vision?"설비 진단":"비전 검사";
  $("reset").disabled=!!o&&!done;
  $("reset").title=$("reset").disabled?"생산 완료 후 초기화할 수 있습니다.":"시뮬레이션 초기화";
  $("pause").disabled=$("fault").disabled=locked;
  for(const button of document.querySelectorAll("[data-speed]")) button.disabled=locked;
  $("orderButton").classList.toggle("action",!o||done||!!o.error);
  $("orderTitle").textContent=!o?"와셔 비전 검사 · 양품 100개":
    o.error?"MES 확인 대기":done?(o.receipt?"MES 작업 완료":"모의 작업 완료"):
    o.checked>=o.target?"부족분 추가 생산":"와셔 생산 중";
  $("orderSub").textContent=o?(o.connected?"LAB-"+state.run_id.slice(0,8)+" · 최종 검사":"모의 검사 · 양품 100개"):
    "새 라인에서 균열을 찾아 분리하고, 부족한 수량만큼 더 생산합니다. 16배속으로 약 26초가 걸립니다.";
  $("orderButton").textContent=!o?(connected?"MES 작업지시 시작":"모의 작업 시작"):
    o.error?"같은 작업 재시도":done?"결과 보기":"생산 현황";
  $("report").textContent=o?"생산 보고서":"실험 결과";
  if(!o) return;
  if(locked) $("running").textContent=done?"작업 완료":"대기 중";
  if(o.error) $("orderError").textContent=o.error+" 연결 상태를 확인한 뒤 재시도하세요.";
  for(const key of ["good","checked","rejected","extra"]) $(key).textContent=o[key];
  $("pct").textContent=Math.floor(100*o.good/o.target)+"%";
  $("progress").value=o.good;
  $("downloadInspection").href="/inspection/"+state.run_id+"/results.csv";
  if(!vision) return;
  if(lastCount!==o.checked) updatePieces(o);
  const n=pinned||o.checked, reject=o.defects.includes(n);
  $("follow").hidden=!pinned;
  $("photo").hidden=!n;
  $("waiting").hidden=!!n;
  if(n && $("photo").getAttribute("src")!==picture(n)) $("photo").src=picture(n);
  $("cameraLabel").textContent=pinned?"검사 기록":"CAM 01";
  $("captureTime").textContent=n?clock(o.ticks[n-1]):"";
  $("decision").textContent=!n?"검사 대기":reject?"불량 · 균열 감지":"양품 · 균열 미검출";
  $("pieceNo").textContent=n?"#"+num(n):"";
  $("qualityScore").textContent=n?o.scores[n-1]+"점":"–";
  $("vision").classList.toggle("bad",reject);
  const active=$("pieces").querySelector(".current");
  if(active!==$("pieces").children[n-1]) {
    active?.classList.remove("current");
    $("pieces").children[n-1]?.classList.add("current");
  }
  $("batchNote").textContent=done?
    `양품률 ${(100*o.good/o.checked).toFixed(1)}%　·　추가 생산 ${o.extra}개　·　${o.receipt?"MES 실적 저장 확인":"로컬 모의 작업"}`:
    o.rejected?`불량 ${o.rejected}개 분리　·　양품 ${o.target-o.good}개 더 필요`:
    "불량이 발견되면 그 수량만큼 검사 칸이 늘어납니다.";
}
