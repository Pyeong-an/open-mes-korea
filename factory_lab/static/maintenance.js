"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? "—").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
  const labels = {
    running:"가동", queued:"정비 대기", repair:"정비 중", failed:"기능 정지", starved:"부품 대기", blocked:"후공정 대기", stock:"자재 부족",
    ready:"준비", normal:"정상", hold:"판단 보류", warning:"이상 감지", critical:"위험 높음", anomaly:"이상 감지", stop:"정지 후 요청",
    forecast:"사전 권고", open:"확인 요청", acknowledged:"확인함", approved:"승인", deferred:"보류", rejected:"기각",
    repairing:"정비 시작", recovered:"재가동", closed:"종료", onset:"열화 시작", missing:"누락", stuck:"고정값", unit:"단위 불일치",
    range:"범위 이상", reversed:"시간 역전", duplicate:"중복", gap:"공백", spike:"일시적 튐", slow:"느린 마모", fast:"빠른 열화",
    intermittent:"간헐 이상", sudden:"급정지", operator:"내 결정", reactive:"고장 후 수리", periodic:"24개 주기", level:"단순 센서 기준", predictive:"AI 권고 즉시 승인"
  };
  const name = v => esc(labels[v] || v);
  const station = {"FEED-01":"공급", "PRESS-02":"압입", "PACK-03":"포장"};
  const tabs = ["live","cycle","history","evidence"];
  let data, cycle, busy = false, playing = false, timer, tab;
  let focus="PRESS-02", activeId, requestId=0, invalid=false, newest=0, cycleInvalid=false;
  function conflict(reason){
    invalid=true;
    pause();
    twin?.stale(reason);
    $("live").querySelectorAll("button:not(.tw button)").forEach(b=>b.disabled=true);
  }
  function changedCycle(){
    cycleInvalid=true;
    $("alert").textContent="다른 탭에서 설계 실험이 변경되었습니다. 새로고침해 주세요.";
    $("alert").hidden=false;
    $("cycle").querySelectorAll("button:not([data-action=reload])").forEach(b=>b.disabled=true);
  }
  const twin=window.mountTwin?.({
    source:"maintenance",host:$("floor"),pause:()=>{pause();return !busy;},
    conflict,
    peer(source,version){
      if(source==="studio"&&tab==="cycle"&&typeof version==="string"&&version!==cycle?.rev)changedCycle();
      if(source!=="maintenance"||!Number.isSafeInteger(version))return;
      newest=Math.max(newest,version);
      if(data&&newest>data.version&&!invalid)conflict("다른 탭에서 정비 실험이 변경되었습니다.");
    },
    onToggle(enabled){
      if(enabled){$("floor").replaceChildren();updateTwin();}
      else if(data)renderFloor(data.experiment);
    },
    select(id){focus=id;updateTwin();},
    replay:raw=>window.twinFixed(raw,"maintenance",{selected:focus}),
    inspect(frame){
      const ev=data.experiment?.active.find(e=>e.equipment_id===frame.active);
      if(!ev||frame.run_id!==data.experiment.run_id)return;
      const row=$("decisions").querySelector('[data-event="'+ev.event_id+'"]');
      row?.scrollIntoView({block:"center"});
      row?.querySelector("button:enabled")?.focus({preventScroll:true});
    }
  });
  function updateTwin(){
    if(!twin?.enabled||!data||tab!=="live")return;
    const x=data.experiment, ev=x?.active.find(e=>["open","acknowledged"].includes(e.status));
    if(activeId!==ev?.event_id&&ev)focus=ev.equipment_id;
    activeId=ev?.event_id;
    const mode=x?Array.from($("mode").options).find(o=>o.value===x.mode).textContent:"첫 주문 준비";
    twin.update(window.twinFixed(x,"maintenance",{selected:focus,mode,playing,
      speed:Number($("speed").value),delivery:data.delivery,version:data.version}));
  }
  const api = async (path, body) => {
    const options=body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{};
    const r = await fetch("/api/"+path,{...options,signal:AbortSignal.timeout(15000)});
    const result = await r.json();
    if (!r.ok) throw new Error(result.error || "다시 시도해 주세요.");
    return result;
  };
  const badge = status => `<span class="pill ${esc(status)}">${name(status)}</span>`;
  function plot(trace, status) {
    const color = ["critical","failed"].includes(status) ? "#d45130" : status==="warning" ? "#bb7100" : "#048d80";
    let d="", pen=false;
    trace.forEach((v,i)=>{
      if (v==null){pen=false;return;}
      d += (pen?"L":"M")+((90-trace.length+i)*3.4).toFixed(1)+" "+(72-.66*v).toFixed(2);
      pen=true;
    });
    return `<svg class="plot" role="img" aria-label="최근 90초 이상 점수" viewBox="0 0 303 78" preserveAspectRatio="none">
      <path d="M0 6H303 M0 39H303 M0 72H303" stroke="#dae5ea" stroke-dasharray="4 3"/>
      <path d="${d}" stroke="${color}" stroke-width="2.2" fill="none" vector-effect="non-scaling-stroke"/></svg>`;
  }
  function card(s){
    const r=s.result || {status:"hold"};
    const cells = ["온도","진동","소음","전력"].map((n,i)=>`<div><small>${n}</small> <strong>${esc(s.values?.[i])}</strong> <small>${esc(s.units?.[i])}</small></div>`).join("");
    return `<article class="machine ${r.recommend||s.state==="failed"?"hot":""}">
      <div class="flex"><h3>${station[s.id]}</h3><code>${esc(s.id)}</code><span class="right">${badge(r.status)}</span></div>
      <div class="caption"><span>${name(s.state)} · ${s.cycles}개</span><span>이상 점수 <b>${esc(r.score)}</b> / 100</span></div>
      ${plot(s.trace,r.status)}<div class="readings">${cells}</div>
      ${r.quality && r.quality!=="ok"?`<small>${esc(r.reason)}</small>`:""}</article>`;
  }
  function assessment(check){
    if(!check) return "";
    const label=check.can_approve?"고위험 지속":check.risk==="unknown"?"판단 보류":"고위험 기준 미충족";
    return `<p class="recheck"><b>${check.tick}초 재확인 · ${label}</b>　${esc(check.reason)}</p>`;
  }
  function request(e, isCycle=false) {
    const r=e.evidence;
    const check=e.review, stale=check && !check.can_approve;
    const prior=r.source==="forecast" && (!check || stale || check.tick!==r.sample_tick);
    const button = (a,n,primary="")=>`<button class="${primary}" data-action="${a}">${n}</button>`;
    let controls="";
    if(e.status==="open") controls=button("ack","권고 확인","primary");
    if(e.status==="acknowledged") controls=(stale?'<button disabled>승인 불가</button>':button("approve","가상 정비 승인","primary"))+button("defer","10초 보류")+
      '<input aria-label="기각 사유" placeholder="기각 사유 입력" maxlength="160">'+button("reject","기각");
    const schedule=e.status==="deferred"?`${e.revisit}초에 재검토`:e.start?`${e.start}초 시작 · ${e.finish}초 완료 예정`:
      stale?"현재 권고를 보류하거나 기각할 수 있습니다.":!isCycle&&controls?`지금 승인하면 ${data.experiment.next_start}초부터 작업 가능`:"";
    return `<article class="action" data-event="${esc(e.event_id)}">
      <strong>${esc(e.equipment_id)} · ${e.lane}호기　${prior?r.sample_tick+"초 당시 권고":r.source==="forecast"?"30초 내 정지 위험 높음":r.source==="stop"?"기능 정지 확인":"수동 점검 요청"}</strong>　${badge(e.status)}
      <p>${esc(r.reason)}${r.duration_s?" · "+r.duration_s+"초 지속":""}　${esc(r.advice)}</p>
      ${prior?assessment(check):""}
      <p>${esc(schedule)}　정비 ${r.duration}초 · ${esc(e.model)}</p>
      ${controls?`<div class="flex">${controls}</div>`:""}</article>`;
  }
  function results(x){
    if(!x.done) return "";
    if(!x.report) return '<div class="panel"><h2>관측 종료</h2><p>내 결정과 네 정책을 같은 조건으로 다시 계산합니다.</p><div class="flex"><button class="primary" data-action="reveal">정답 공개 및 정책 비교</button></div></div>';
    const p=x.report.policies, failures=p.reactive.timeline.filter(r=>r[2]==="failed");
    const rows=Object.entries(p).map(([k,r])=>`<tr><td>${name(k)}</td><td>${r.good}</td><td><i style="width:${Math.round((r.shipped_s||x.end)/3)}px"></i> ${r.shipped_s??"미출하"}</td>
      <td>${r.delay_s}${r.incomplete?"+":""}</td><td>${r.failures}</td><td>${r.corrective_s}</td><td>${r.planned_s}</td><td>${r.queue_s}</td><td>${r.healthy_service}</td></tr>`).join("");
    const batch=x.report.batch, audit=batch.audit;
    const truth=p.reactive.timeline.filter(r=>["failed","onset"].includes(r[2]) && r[3]!=="sudden").map(([t,s,k,kind])=>
      `${esc(s)} · ${t}초 ${kind?name(kind):name(k)}`).join("　");
    const lead=failures.map(([t,s],i)=>{
      const prev=failures.slice(0,i).reverse().find(row=>row[1]===s)?.[0]||0;
      const forecast = x.first.find(([at,sid,type])=>sid===s&&type==="forecast"&&at>prev&&at<t);
      const recovery=p.operator.timeline.find(([at,sid,type])=>sid===s&&type==="recovered"&&at>prev);
      const timing=recovery?` · 내 주문 ${recovery[0]}초 재가동`:"";
      return (forecast?`${esc(s)} 권고는 비교 주문 정지 ${t-forecast[0]}초 전`:`${esc(s)} 사전 권고 없음`)+timing;
    }).join(" · ");
    return `<section class="panel"><h2>같은 주문, 다른 정비 결정</h2><p>고장 후 수리 기준　${truth||"기능 정지 없음"} · 시드 ${x.report.seed}</p>
      <p>${lead}</p><div class="scroll"><table><thead><tr><th>정책</th><th>양품</th><th>출하(초)</th><th>지연</th><th>고장</th><th>고장 정지</th><th>계획 정지</th><th>기사 대기</th><th>정상 설비 정비</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p>정지와 대기는 설비별 초를 합산합니다. 기사 대기는 정지에 포함됩니다. +는 관측 종료까지의 최소 지연입니다. 내 결정 외 네 정책은 즉시 승인을 가정합니다. 단순 센서 기준은 부하 대비 진동과 소음의 최근 평균에 고정 기준을 적용합니다.</p>
      <h3>별도 가상 주문 ${audit.orders}건에서 납기를 지킨 건수</h3>
      <p>즉시 승인 시 <b>단순 센서 기준 ${audit.level_0}건 · AI ${audit.logistic_0}건</b>으로 AI의 우위는 확인되지 않았습니다. AI 권고를 20초 뒤 검토하면 ${audit.logistic_20}건, 별도 시험에서 고른 주기 정비는 ${audit.selected_periodic}건입니다.</p>
      <details><summary>초기 실험 ${batch.orders}건의 복구 시간과 납기</summary><p>위 비교와 다른 주문입니다. 고장 후 수리는 ${batch.means.reactive.on_time}건, 24개 주기 정비는 ${batch.means.periodic.on_time}건, 권고 즉시 승인은 ${batch.means.predictive.on_time}건이 납기를 지켰습니다. 전조가 있던 ${batch.with_precursor}건 중 ${batch.restored_before_stop}건은 비교 주문의 정지 전에 복구됐고 ${batch.restored_at_stop}건은 같은 시각, ${batch.restored_later}건은 그보다 늦었습니다. 두 실험은 승인 즉시 설비를 멈춥니다. 센서 편향은 별도 실험에만 포함됩니다.</p></details></section>`;
  }
  function renderFloor(x){
    if(!x){
      $("floor").innerHTML='<div class="panel"><h2>압입기가 멈추기 전에 점검할 수 있을까요?</h2><p>양품 50개를 215초 안에 출하하는 주문입니다. 재생하거나 다음 권고까지 진행하세요. 새 권고가 도착하면 자동으로 멈춥니다.</p></div>'+
        '<div class="grid">'+Object.keys(station).map(id=>card({id,state:"ready",cycles:0,trace:[]})).join("")+'</div>';
      return;
    }
    const mode=Array.from($("mode").options).find(o=>o.value===x.mode).textContent;
    const progress=`<div class="bar"><div><small>${esc(mode)}</small><b><em>${x.tick}</em>초</b> <span>/ ${x.end}초</span></div>
      <div><small>양품 · 납기 ${x.due}초</small><b>${x.summary.good}</b><span>/ ${x.target}개</span></div>
      <div><small>고장 정지</small><b>${x.summary.corrective_s}</b><span>초</span></div>
      <div><small>계획 정지</small><b>${x.summary.planned_s}</b><span>초</span></div>
      <div><small>기사 1명 · 작업</small><b>${x.queue.length}건</b><span>대기 ${x.summary.queue_s}초</span></div></div>`;
    $("floor").innerHTML=progress+'<div class="grid">'+x.stations.map(card).join("")+'</div>';
  }
  function render(){
    const x=data.experiment, d=data.delivery;
    $("connection").textContent=(d.enabled?`MES · 전체 정비 수신 ${d.accepted} / 대기 ${d.pending}`:"로컬 실험")+(d.durable?" · 자동 저장":" · 임시");
    if(tab!=="live")return;
    updateTwin();
    $("play").textContent=playing?"Ⅱ 일시정지":"▶ 재생";
    $("play").disabled=$("skip").disabled=!!x?.done;
    $("start").disabled=playing;
    if(!twin?.enabled)renderFloor(x);
    if(!x){$("decisions").replaceChildren();$("results").replaceChildren();return;}
    const last=x.first.slice(-6).map(([t,s,k])=>`${t}초 ${esc(s)} · ${name(k)}`).reverse().join("　");
    $("decisions").innerHTML=x.active.map(e=>request(e)).join("")+
      `<div class="panel"><div class="flex"><h3>${x.done?"관측 종료":x.active.length?"정비 판단 중":"최근 신호"}</h3><small class="right">${esc(x.model)} · 1초 간격 · 차트 최근 90초</small></div>
      <p>${last||"새 권고가 도착하면 자동으로 멈춥니다. 계속 진행하면 현재 권고를 미처리 상태로 둡니다."}</p></div>`;
    $("results").innerHTML=results(x);
  }
  function renderCycle(){
    $("cycle").innerHTML=`<div class="panel"><div class="flex"><h2>공장 설계 · ${cycle.tick}초</h2><a class="link" href="/studio">설계와 생산으로 이동 ↗</a><button class="right" data-action="reload">새로고침</button></div>
      <p>부품마다 센서가 기록됩니다. 1초 모델은 보류하고 호기별 측정값을 보고 직접 점검을 요청할 수 있습니다. 승인한 작업은 설계의 정비 대기열에 들어갑니다.</p>
      ${cycle.machines.length?"":"<p>공장 설계에서 운영 설정을 켜고 생산을 시작하세요. 센서값을 보려면 카메라를 켜세요.</p>"}</div>`+
      cycle.active.map(e=>request(e,true)).join("")+
      cycle.machines.map((m,i)=>{
        const s=m.sample, active=cycle.active.some(e=>e.equipment_id===m.equipment_id&&e.lane===m.lane);
        return `<div class="panel" id="lane-${i}" tabindex="-1"><div class="flex"><h3>${esc(m.name)} · ${esc(m.equipment_id)}</h3>${badge("hold")}
          <button class="right" data-action="propose" data-index="${i}" ${active||m.blocked||cycle.complete?"disabled":""}>점검 요청</button></div>
          <p>${s?`${s.tick}초 측정 · 직전 간격 ${esc(m.gap)}초 · 진동 ${s.vibration} mm/s · 기존 이상 점수 ${s.score}`:"센서 표본 없음"}</p></div>`;
      }).join("");
  }
  function focusMachine(){
    const q=new URLSearchParams(location.search);
    if(!q.has("run"))return;
    const i=cycle.machines.findIndex(m=>m.equipment_id===q.get("equipment")&&m.lane===Number(q.get("lane")));
    if(q.get("run")!==cycle.run_id||i<0){
      $("alert").textContent="선택한 실행 또는 호기가 바뀌었습니다. 공장 설계에서 다시 선택하세요.";
      $("alert").hidden=false;
      $("cycle").querySelectorAll("button:not([data-action=reload])").forEach(b=>b.disabled=true);
      return;
    }
    const panel=$("lane-"+i);
    panel.focus({preventScroll:true});
    panel.scrollIntoView({block:"center"});
  }
  function history(){
    const err=data.delivery.error;
    $("history").innerHTML=`<div class="panel"><div class="flex"><h2>최근 변경 40건</h2><button data-action="reload" class="right">전송 상태 갱신</button></div>
      <p>${esc(err||"실험과 설계의 권고 및 결정 이력입니다. 초 단위 시각은 각 실행의 시작 기준입니다.")}</p>`+
      data.history.slice().reverse().map(e=>`<div class="log"><time>${e.tick}초</time><b>${esc(e.equipment_id)} · ${e.lane}호기</b>${badge(e.status)}
        <details><summary>${esc(e.reason || e.evidence.reason)}</summary>
        <p>${esc(e.evidence.reason)} · ${esc(e.evidence.advice)}　${esc(e.model)}</p>
        ${assessment(e.assessment)}
        <small>실행 ${esc(e.run_id)} · 사건 ${esc(e.event_id)} · 변경 ${e.revision}${e.status==="deferred"?" · 재검토 "+e.revisit+"초":""}</small></details></div>`).join("")+"</div>";
  }

  function pause(){
    clearTimeout(timer);
    const changed=playing;
    playing=false;
    if(changed)updateTwin();
    $("play").textContent="▶ 재생";
    $("start").disabled=invalid;
  }
  async function openTab(){
    pause();
    const id=++requestId;
    tab=tabs.includes(location.hash.slice(1))?location.hash.slice(1):"live";
    for(const id of tabs){
      $(id).hidden=tab!==id;
      const a=document.querySelector('a[href="#'+id+'"]');
      if(id===tab) a.setAttribute("aria-current","page"); else a.removeAttribute("aria-current");
    }
    window.scrollTo(0,0);
    $("alert").hidden=true;
    // Don't let a prior tab's controls submit while reopening an older revision.
    $("live").inert=true;
    if(tab==="cycle")$("cycle").replaceChildren();
    if(tab==="history")$("history").replaceChildren();
    try{
      const screen=tab;
      const view=await api(tab==="history"?"maintenance":"maintenance?history=0");
      if(screen!==tab||id!==requestId) return;
      data=view;
      invalid=false;
      twin?.received();
      if(data.experiment) $("mode").value=data.experiment.mode;
      render();
      if(tab==="live")$("live").inert=false;
      if(newest>data.version)conflict("다른 탭에서 정비 실험이 변경되었습니다.");
      if(tab==="cycle"){
        cycleInvalid=false;
        const result=await api("studio-care");
        if(id!==requestId)return;
        cycle=result;
        renderCycle();
        focusMachine();
        if(cycleInvalid)changedCycle();
      }else if(tab==="history") history();
      else if(tab==="evidence"){
        const {studies}=await api("evidence");
        if(id!==requestId)return;
        $("evidence").innerHTML=studies.map(s=>`<article class="panel"><h2>${esc(s.name)}</h2>
        <p><strong>${esc(s.result)}</strong></p><p>${esc(s.limit)}</p>
          <p><a class="link" target="_blank" rel="noreferrer" href="${esc(s.source)}">자료 및 출처 ↗</a></p></article>`).join("")+
          '<p class="foot">각 자료의 측정 간격과 정답이 달라 합성 라인의 30초 예측 성적과 합산하지 않습니다.</p>';
      }
    }catch(e){
      if(id!==requestId)return;
      if(tab==="live"){
        $("live").inert=false;
        conflict("정비 실험을 다시 불러오세요.");
      }
      fail(e);
      $("alert").insertAdjacentHTML("beforeend",' <button data-action="reload">다시 시도</button>');
    }
  }
  function fail(e){
    pause();
    if(e instanceof TypeError||e.name==="TimeoutError")twin?.stale();
    $("alert").textContent=e.message;
    $("alert").hidden=false;
  }
  async function send(body){
    if(busy || !data || twin?.reviewing || (tab==="cycle"?cycleInvalid:invalid)) return;
    const id=++requestId;
    busy=true;
    $("alert").hidden=true;
    try{
      if(tab==="cycle"){
        const result=await api("studio-care",{...body,rev:cycle.rev});
        twin?.changed("studio",result.rev);
        if(id!==requestId)return openTab();
        cycle=result;
        renderCycle();
        if(cycleInvalid)changedCycle();
      }else{
        const old=data.experiment;
        const result=await api("maintenance",{...body,version:data.version,history:false});
        if(body.action!=="reveal")twin?.changed("maintenance",result.version);
        if(id!==requestId||tab!=="live")return openTab();
        if(invalid||newest>result.version)return;
        data=result;
        twin?.received();
        const x=data.experiment;
        if(x.done || x.active.some(e=>e.status==="open"&&!old?.active.some(v=>v.event_id===e.event_id&&v.revision===e.revision))) pause();
        render();
        if(tab==="live" && !playing && matchMedia("(max-width:760px)").matches) {
          if(x.done) $("results").scrollIntoView({block:"nearest"});
          else if(x.active.length&&!twin?.enabled) $("decisions").scrollIntoView({block:"nearest"});
        }
      }
    }catch(e){
      const mode=$("mode").value;
      await openTab();
      $("mode").value=mode;
      fail(e);
    }finally{busy=false;}
  }
  async function begin(){
    const replace=!!data.experiment&&!data.experiment.done;
    if(replace&&!confirm("현재 주문을 중단하고 새로 시작할까요? 지금까지의 정비 이력은 남습니다.")) return;
    await send({action:"start",mode:$("mode").value,replace});
  }
  async function run(){
    if(!playing||tab!=="live") return;
    const speed=Number($("speed").value);
    await send({action:"advance",seconds:Math.max(1,speed/4)});
    if(playing) timer=setTimeout(run,1000/Math.min(speed,4));
  }
  $("start").onclick=()=>{if(data) begin();};
  $("play").onclick=async()=>{
    if(playing) return pause();
    if(!data||busy||invalid||twin?.reviewing) return;
    if(!data.experiment) await begin();
    if(!data.experiment || tab!=="live" || invalid || document.hidden) return;
    playing=true;
    run();
  };
  $("skip").onclick=async()=>{
    pause();
    if(!data||busy||invalid||twin?.reviewing) return;
    if(!data.experiment) await begin();
    if(data.experiment && tab==="live") await send({action:"advance",seconds:275});
  };
  document.addEventListener("click",async event=>{
    const b=event.target.closest("[data-action]");
    if(!b||busy) return;
    const action=b.dataset.action;
    pause();
    if(action==="reload") return openTab();
    if(!data) return;
    if(action==="reveal") return send({action});
    if(action==="propose"){
      const {equipment_id,lane}=cycle.machines[Number(b.dataset.index)];
      return send({action,equipment_id,lane});
    }
    const el=b.closest("[data-event]");
    const ev=(tab==="cycle"?cycle:data.experiment).active.find(e=>e.event_id===el.dataset.event);
    if(!ev) return;
    const {equipment_id,lane,event_id,revision}=ev;
    const body={action,equipment_id,lane,event_id,revision};
    if(action==="reject"){
      body.reason=el.querySelector("input").value.trim();
      if(!body.reason) return fail(new Error("기각 사유를 입력하세요."));
    }
    if(action==="defer") body.delay=10;
    await send(body);
  });
  document.addEventListener("visibilitychange",()=>{if(document.hidden) pause();});
  window.addEventListener("hashchange",openTab);
  openTab();
})();
