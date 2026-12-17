"use strict";

// View adapters never create an order, generate a sensor value or advance a simulation.
(() => {
  const names = {"FEED-01":"부품 공급","PRESS-02":"압입 조립","PACK-03":"자동 포장"};
  const states = {ready:"준비",running:"가동",busy:"가동",stock:"자재 부족",starved:"투입 대기",blocked:"적체",
    hold:"보류",queued:"기사 대기",down:"정비",repair:"정비",idle:"대기",failed:"기능 정지",
    off:"비근무",rework:"재작업",done:"완료",unknown:"미확인",event:"기록"};
  const risks = {high:"위험",watch:"주의",low:"정상",unknown:"판단 보류"};
  const qualityLabels = {ok:"신호 유효",warmup:"표본 수집 중",time:"시각 오류",reversed:"시간 역전",
    duplicate:"시각 중복",gap:"표본 공백",unit:"단위 불일치",missing:"표본 누락",range:"범위 이상",stuck:"고정값"};
  const esc = s => String(s ?? "—").replaceAll("&","&amp;").replaceAll("<","&lt;")
    .replaceAll(">","&gt;").replaceAll('"',"&quot;");
  const unit = (v,u) => v==null ? "—" : v+" "+u;
  const channels = ["temp","vibration","noise","power"];
  const channelNames = ["온도","진동","소음","전력"];
  const serial = n => n > 0 ? (n<=4 ? "S"+n : "F"+(n-4)) : null;
  const copies = (n,start) => Array.from({length:n},(_,i)=>serial(start+i));
  function partFlow(a) {
    // Initial 2+2 WIP is downstream first. Each release advances a FIFO boundary.
    if(!a?.stations || !a.buffers) return null;
    const [,press,pack]=a.stations.map(s=>s.cycles);
    if(!Number.isSafeInteger(press)||!Number.isSafeInteger(pack)) return null;
    return {buffers:[copies(a.buffers[0],3+press),copies(a.buffers[1],1+pack)],last:serial(pack)};
  }
  const receipt = (d,care) => !d?.enabled ? "MES 미연결" :
    `MES ${care?"전체 정비":"현재 실행"} · ${d.error?"전송 오류 · ":""}수신 ${d.accepted??0} · 대기 ${(d.pending||0)+(d.unconfirmed||0)}`;
  function fixed(a,source,{playing=false,speed=1,selected="PRESS-02",delivery=null,mode="",version}={}) {
    const care=source==="maintenance", tick=a?.tick??0, o=a?.order;
    const buffers=a?.buffers || [], good=care?a?.summary?.good:o?.good;
    const parts=care?null:a?.parts||partFlow(a);
    const stations=(a?.stations||Object.keys(names).map(id=>({id,state:"ready"}))).map((s,i)=>{
      const r=s.result||{}, raw=care?s.values:channels.map(k=>s[k]);
      const units=care?s.units:["°C","mm/s","dBA","kW"];
      const risk=care?r.risk:({critical:"high",warning:"watch",normal:"low"})[s.status];
      const state=s.state||(s.running?"running":(i<2&&buffers[i]>=4?"blocked":"starved"));
      const phase=s.phase??0, trace=care?s.trace:a?.series?.[s.id]?.map(row=>row[a.keys.indexOf("score")]);
      const active=a?.active?.find(e=>e.equipment_id===s.id);
      const details=channelNames.map((n,j)=>[n,unit(raw?.[j],units?.[j]||"")]);
      details.push(["작업 횟수",unit(s.cycles,"회")],["공정 진행",s.phase==null?"—":Math.round(phase*100)+"%"]);
      if(parts&&i<2) details.push(["다음 대기열",parts.buffers[i].join(" · ")||"비어 있음"]);
      if(parts&&i===2&&parts.last) details.push(["최근 포장",parts.last]);
      if(active) details.push(["정비 이력",`${active.tick}초 · ${active.revision}차`]);
      return {id:s.id, name:s.name||names[s.id]||s.id,kind:["feed","press","pack"][i],x:1+i*3,y:2,
        rotation:0, state,progress:phase,cycles:s.cycles||0,queue:buffers[i]??0,risk:risk||"unknown",
        lanes:[{lane:1,state,progress:phase,cycles:s.cycles||0}],details,trace,score:care?r.score:s.score,
        note:[care?r.reason:s.reason,care?r.advice:s.advice,care?null:"정상 50점 미만 · 위험 80점 이상"].filter(Boolean).join(" · "),
        sampleTick:care?s.sample_tick:tick,quality:care?r.quality:(raw.every(Number.isFinite)?"ok":"missing")};
    });
    const latest=o?.latest;
    const summary=a?.summary, decisions=a?.active?.filter(e=>["open","acknowledged"].includes(e.status));
    const open=decisions?.find(e=>e.equipment_id===selected)||decisions?.[0];
    const notice=care ? (open?`${open.equipment_id} · 정비 판단이 필요합니다.`:
      a?.done?`관측 종료 · ${summary.shipped_s?summary.shipped_s+"초 출하":"미출하"}`:
      a?`납기 ${a.due}초 · 계획 정지 ${summary.planned_s}초 · 고장 정지 ${summary.corrective_s}초`:
      "새 주문을 시작하거나 다음 권고까지 진행하세요.") :
      (latest?`검사 #${latest.index} · ${serial(latest.index)} · ${latest.rejected?"불량 분리":"양품"}`:
        "결과물의 식별자는 초기 재공품 4개부터 선입선출로 계산합니다.");
    return {source,run_id:a?.run_id,version,tick,speed:care?speed:a?.speed||1,paused:care?!playing||!!a?.done:!!a?.paused,
      selected,lane:1,stations,buffers,parts,good,transfers:[],title:care?mode||"AI 예지보전":"비전 검사 라인",
      stats:care?[["양품",`${good??0} / ${a?.target||50}`],["공정 대기",unit(a?buffers[0]+buffers[1]:null,"개")],
        ["정비 요청",unit(a?.queue?.length,"건")],["기사 대기",unit(summary?.queue_s,"초")]]:
        [["공급",unit(a.fed,"개")],["포장",unit(a.produced,"개")],["양품",unit(good,"개")],["불량",unit(o?.rejected,"개")]],
      notice,meta:receipt(care?delivery:a?.mes,care),latest,active:open?.equipment_id,editable:false};
  }

  const iconPaths={
    home:"M3 9V4h5M16 4h5v5M21 15v5h-5M8 20H3v-5M8 12h8M12 8v8",
    top:"M3 4h18v16H3zM12 4v16M3 12h18",
    follow:"M12 2v5M12 17v5M2 12h5M17 12h5M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M13 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0",
    isolate:"M4 7 12 3l8 4v10l-8 4-8-4zM4 7l8 4 8-4M12 11v10",
    rotate:"M5 9a8 8 0 1 1 0 6M5 3v6h6",
    zoomIn:"M4 12h16M12 4v16",zoomOut:"M4 12h16",wide:"M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6",
    history:"M4 11a8 8 0 1 1 2 7M4 5v6h6M12 8v5l3 2"
  };
  const icon=k=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${iconPaths[k]}"/></svg>`;
  const tool=(k,text)=>`<button type="button" data-tw="${k}" title="${text}" aria-label="${text}">${icon(k)}</button>`;
  function markup(source){
    return `<div class="tw-bar"><div class="tw-seg">
      <button type="button" data-tw="lite" aria-pressed="true">경량 보기</button>
      <button type="button" data-tw="open" aria-pressed="false">${icon("isolate")}3D 트윈</button>
    </div><span class="tw-label"></span><div class="tw-options" hidden>
      <button type="button" data-tw="eco" aria-pressed="false">절전</button>
      <button type="button" data-tw="history" ${source==="csv"?"hidden":""}>${icon("history")}기록 재생</button>
      <button type="button" data-tw="export">GLB 저장</button>
      ${tool("wide","화면 확대")}</div></div>
    <div class="tw-message" role="status" hidden><span></span>
      <button type="button" data-tw="resync" hidden>새로고침</button></div>
    <div class="tw-main" hidden>
      <div class="tw-layout">
        <div class="tw-model">
          <div class="tw-canvas"></div>
          <div class="tw-stamp"><span></span><b></b></div>
          <div class="tw-tools">${tool("home","전체 보기")}${tool("top","위에서 보기")}
            ${tool("follow","선택 설비 따라가기")}${tool("isolate","선택 설비 분리 보기")}
            ${tool("zoomIn","확대")}${tool("zoomOut","축소")}${tool("rotate","설비 방향 회전")}</div>
          <div class="tw-tip"></div>
        </div>
        <div class="tw-detail">
          <div class="tw-focus"><select aria-label="3D 설비 및 호기 선택"></select><strong></strong></div>
          <div class="tw-score"></div>
          <div class="tw-values"></div>
          <div class="tw-explain"></div>
          <div class="tw-photo" hidden></div>
          <button type="button" data-tw="act" hidden></button>
        </div>
      </div>
      <div class="tw-summary"></div>
      <div class="tw-foot"><span></span><small></small></div>
      ${source==="studio"?'<details class="tw-routes"><summary></summary><small></small><ol></ol></details>':""}
      <div class="tw-time" hidden>
        <div><button type="button" data-tw="back" aria-label="이전 기록">◀</button>
        <button type="button" data-tw="play">재생</button>
        <button type="button" data-tw="forward" aria-label="다음 기록">▶</button>
        <input type="range" min="0" step="1" aria-label="기록 시점">
        <output></output></div>
        <div><select aria-label="사건으로 이동"></select>
        <span class="tw-range"></span><button type="button" data-tw="live">현재로 돌아가기</button></div>
      </div>
    </div>`;
  }

  const load=path=>new Promise((resolve,reject)=>{
    const s=document.createElement("script");
    s.src=path;s.onload=resolve;s.onerror=reject;document.head.append(s);
  });
  let loading,exporter;
  function renderer(){
    return loading??=Promise.all([load("/twin-models.js"),load("/twin-gl.js")])
      .catch(e=>{loading=null;throw e;});
  }
  function drawScore(s){
    if(s.score==null) return s.quality&&s.quality!=="ok"?'<span>신호 확인 중 · 판정 보류</span>':"";
    const trace=s.trace||[], ink=s.risk==="high"?"#c64326":s.risk==="watch"?"#ab6508":"#008a79";
    let d="",line=false;
    for(let i=0;i<trace.length;i++){
      const x=trace[i];
      if(!Number.isFinite(x)){line=false;continue;}
      d+=(line?"L":"M")+(i*220/Math.max(1,trace.length-1)).toFixed(1)+" "+(42-x*.39).toFixed(1);line=true;
    }
    return `<span>이상 점수 <b>${esc(s.score)}</b> / 100</span>
      ${d?`<svg viewBox="0 0 220 46" preserveAspectRatio="none" role="img" aria-label="이상 점수 추이">
      <path d="M0 22H220" stroke="#c2d3da" stroke-dasharray="3 4"/><path d="${d}" fill="none" stroke="${ink}" stroke-width="2"/></svg>`:""}`;
  }
  function mount(opt){
    const {source,host}=opt;
    const root=document.createElement("section");
    root.className="tw tw-"+source;
    root.setAttribute("aria-label","3D 디지털 트윈");
    root.innerHTML=markup(source);
    host.before(root);
    // Only permanent controls use this lookup. Rows and options are replaceable.
    const elements=Object.create(null);
    const find=q=>elements[q]??=root.querySelector(q),btn=k=>find('[data-tw="'+k+'"]');
    const main=find(".tw-main"), area=find(".tw-canvas"), selection=find(".tw-focus select");
    const range=find(".tw-time input"),marks=find(".tw-time select"),message=find(".tw-message");
    const render=(q,html)=>{const el=find(q); if(el._last!==html){el.innerHTML=html;el._last=html;}};
    const text=(q,value)=>{const el=find(q);if(el.textContent!==value) el.textContent=value;};
    const press=(n,value)=>{
      const el=btn(n);
      if(el.getAttribute("aria-pressed")!==String(value))el.setAttribute("aria-pressed",value);
    };
    function rows(q,values){
      const parent=find(q);
      let i=0;
      for(const [key,v] of values){
        let el=parent.children[i++];
        if(!el){
          el=document.createElement("div");
          el.append(document.createTextNode(""),document.createElement("b"));parent.append(el);
        }
        const label=key+(q===".tw-summary"?" ":""),value=String(v??"—");
        if(el.firstChild.data!==label)el.firstChild.data=label;
        if(el.lastChild.textContent!==value)el.lastChild.textContent=value;
      }
      while(parent.childElementCount>i)parent.lastChild.remove();
    }
    let lastRoutes,transport,exporting=false;
    function updateOptions(list){
      let i=0,changed=false;
      for(const s of list){
        for(const l of s.lanes){
          const prev=slots[i],n=s.lanes.length;
          if(!prev||prev[0]!==s.id||prev[1]!==l.lane||prev[2]!==s.name||prev[3]!==n){
            changed=true;
            slots[i]=[s.id,l.lane,s.name,n];
            selection.options[i]=new Option((s.name||s.id)+(n>1?" · "+l.lane+"호기":""),i);
          }
          i++;
        }
      }
      if(i!==slots.length){slots.length=selection.length=i;changed=true;}
      const active=slots[selection.selectedIndex];
      if(active?.[0]!==focused||active?.[1]!==selectedLane)
        selection.selectedIndex=slots.findIndex(([id,n])=>id===focused&&n===selectedLane);
      if(changed)lastRoutes=null;
    }
    const stamp=()=>new Date().toTimeString().slice(0,8);
    let stage=null, live=null, replay=null, shown=null, point=0, timer=0, loadId=0, last="", seq=0;
    let focused=null,selectedLane=1,slots=[],enabled=false,stale=false,pending=null,wide=false,locked=[];
    let eco=window.labPower?.eco??(navigator.hardwareConcurrency<=4||navigator.deviceMemory<=4);
    const locator=new URL(location.href);
    const started=source!=="csv"&&locator.searchParams.get("twin")==="1";
    function announce(value){
      message.hidden=!value&&!stale;
      message.querySelector("span").textContent=[stale||"",value].filter(Boolean).join(" ");
      btn("resync").hidden=!stale||source==="vision"||!!replay;
    }
    function choose(id,lane=1) {
      if(!shown||!shown.stations.some(s=>s.id===id)) return;
      focused=id;selectedLane=lane;
      if(!replay&&opt.select&&!stale)opt.select(id,lane);else paint();
    }
    selection.onchange=()=>{const row=slots[selection.selectedIndex];if(row) choose(row[0],row[1]);};
    function cameraState(){
      if(!stage)return;
      const stats=stage.stats();
      press("isolate",stats.isolated);
      press("follow",stats.following);
    }
    for(const type of ["pointerup","pointercancel","dblclick"])area.addEventListener(type,cameraState);
    function foot(){
      const timing=last&&source!=="csv"&&shown.run_id?"서버 확인 "+last:"";
      text(".tw-foot small",replay?"과거 기록 · 읽기 전용":(stale?"마지막 서버 확인 "+last:
        [shown.meta,timing].filter(Boolean).join(" · ")));
    }
    function paint(){
      if(!enabled||!stage||!shown) return;
      const list=shown.stations;
      const s=list.find(v=>v.id===focused)||list[0];
      focused=s?.id;
      const lane=s?.lanes?.find(l=>l.lane===selectedLane)||s?.lanes?.[0];
      selectedLane=lane?.lane||1;
      const edit=!!shown.editable&&!replay&&!stale;
      const frame={...shown,source,eco,selected:focused,lane:selectedLane,editable:edit,
        seek:!!replay||shown.seek,paused:!!replay||stale||document.hidden||shown.paused};
      stage.update(frame);
      cameraState();
      root.dataset.tick=frame.tick;
      root.dataset.mode=replay?"record":stale?"offline":edit?"draft":"live";
      press("eco",eco);
      btn("rotate").hidden=!edit||!opt.rotate;
      btn("history").disabled=!replay&&(!live?.run_id||!!pending||!!stale);
      btn("export").disabled=!!stale||!!pending||exporting;
      text('[data-tw="history"]',replay?"현재로":"기록 재생");
      text(".tw-label",frame.title||"");
      const mode=replay?"기록":stale?"갱신 필요":source==="csv"?"공정 기록":edit?"설계":!frame.run_id?"준비":frame.paused?"일시정지":"가동";
      text(".tw-stamp span",mode);
      text(".tw-stamp b",frame.timeLabel??(frame.tick+"초"));
      text(".tw-tip",edit?"설비 드래그로 이동 · 선택 후 방향 회전":source==="csv"?"사건 순서 · 위치 미측정":"예시 치수·동작　회전 · 휠 확대 · Shift+드래그 이동");
      updateOptions(list);
      const status=lane?.state??s?.state, risk=lane?.risk??s?.risk;
      const outdated=stale&&!replay;
      root.dataset.alarm=outdated?"unknown":status==="failed"?"high":risk||"unknown";
      text(".tw-focus strong",outdated?"확인 필요":(risks[risk]&&["watch","high"].includes(risk)?risks[risk]+" · ":"")+(states[status]||status||"—"));
      if(replay&&s?.score!=null&&!s.trace){
        // Build the 90-point trend only for the inspected station.
        const index=list.indexOf(s),trace=[];
        for(let j=Math.max(0,point-89);j<=point;j++){
          const group=replay.frames[j].stations;
          const v=group[index]?.id===s.id?group[index]:group.find(r=>r.id===s.id);
          trace.push(source==="vision"?v?.score:v?.result?.score);
        }
        s.trace=trace;
      }
      render(".tw-score",s?drawScore(s):"");
      const info=frame.inspectLane?.(s,lane)??lane;
      rows(".tw-values",info?.details||s?.details||[]);
      const sample=Number.isFinite(s?.sampleTick)?"표본 "+s.sampleTick+"초":"";
      const quality=outdated?"마지막 기록 · 최신 상태 미확인":qualityLabels[s?.quality];
      root.dataset.quality=outdated?"stale":s?.quality||"unknown";
      text(".tw-explain",[s?.id,sample,quality,info?.note||s?.note].filter(Boolean).join(" · "));
      const photo=find(".tw-photo");
      const inspection=replay&&source==="vision"&&frame.latest;
      if(inspection){
        const path="/inspection/"+encodeURIComponent(frame.run_id)+"/"+inspection.index+".png";
        render(".tw-photo",`<img alt="검사 기록" src="${path}"><span>#${esc(inspection.index)} · ${esc(inspection.tick)}초<br>${inspection.rejected?"불량 분리":"양품"}</span>`);
      }else if(!photo.hidden)render(".tw-photo","");
      photo.hidden=!inspection;
      const action=btn("act");
      action.hidden=!!replay||stale||!opt.inspect||(!frame.latest&&frame.active!==focused);
      text('[data-tw="act"]',source==="vision"?"검사 사진 보기":"정비 판단 보기");
      rows(".tw-summary",frame.stats||[]);
      const routes=source==="studio"&&stage.snapshot().scene.routes;
      if(routes&&(routes!==lastRoutes||transport!==frame.transport)){
        lastRoutes=routes;transport=frame.transport;
        const {links,pairs,passes}=routes;
        const docks=["입고",...list.map(s=>s.name),"출하"];
        text(".tw-routes summary",`운반 구간 ${links.length}개 · 교차·겹침 ${pairs}쌍 · 다른 공정 칸 통과 ${passes}구간`);
        const info=frame.transport==="crossing"?"교차 구간은 왕복이 끝날 때까지 출발을 기다립니다.":
          frame.transport==="shared"?"공용차가 수거하러 가는 빈 차 경로는 매번 달라집니다.":"전용차는 교차 구간에서도 독립적으로 움직입니다.";
        text(".tw-routes small",info+" 표기한 초는 직선 편도 기본값입니다. 대기·우회·통로 폭은 제외합니다.");
        render(".tw-routes ol",links.map((t,i)=>{
          const via=t.through.length?" · "+t.through.map(j=>esc(docks[j])).join(", ")+" 칸 통과":"";
          const cross=t.cross.length?" · "+t.cross.join(", ")+"번과 교차·겹침":"";
          return `<li>${esc(docks[i])} → ${esc(docks[i+1])} <b>${t.seconds}초</b>${cross}${via}</li>`;
        }).join(""));
      }
      text(".tw-foot span",frame.notice||"");
      foot();
      find(".tw-foot").title=frame.run_id?"실행 "+frame.run_id:"";
    }
    function update(frame){
      if(!frame||frame.source!==source||!Number.isFinite(frame.tick)) return;
      const same=live&&live.run_id===frame.run_id;
      if(same&&source!=="csv"&&live.run_id&&frame.tick<live.tick) return;
      const old=live;
      live=frame;
      if(!same){
        if(replay||pending) exitReplay();
        focused=null;selectedLane=1;
      }
      if(replay) return;
      if(!same||frame.selected!==old.selected||frame.lane!==old.lane){
        focused=frame.selected;selectedLane=frame.lane||1;
      }
      shown=frame;
      paint();
    }
    function setWide(next){
      wide=next;
      root.classList.toggle("tw-wide",next);
      press("wide",next);
      btn("wide").title=next?"화면 복귀":"화면 확대";
    }
    function stop(){
      clearTimeout(timer);timer=0;btn("play").textContent="재생";
    }
    function seek(i,eventIndex){
      if(!replay) return;
      point=Math.min(Math.max(0,i),replay.frames.length-1);
      range.value=String(point);
      const raw=replay.frames[point];
      shown=opt.replay(raw,replay.config);
      shown.version=replay.rev??replay.version;
      text(".tw-time output",raw.tick+"초");
      if(eventIndex!=null) marks.selectedIndex=eventIndex;
      else marks.value=String(raw.tick);
      if(point===replay.frames.length-1) stop();
      paint();
    }
    function play(){
      if(!replay||document.hidden) return stop();
      if(point>=replay.frames.length-1) seek(0);
      if(replay.frames.length<=1) return;
      btn("play").textContent="정지";
      timer=setTimeout(()=>{seek(point+1);if(timer) play();},250);
    }
    function lock(on){
      if(on){
        for(let el=root; el&&el.tagName!=="MAIN"; el=el.parentElement){
          for(const child of el.parentElement?.children||[]){
            if(child===el||child.inert) continue;
            child.inert=true;child.classList.add("tw-locked");locked.push(child);
          }
        }
      }else{
        for(const el of locked){el.inert=false;el.classList.remove("tw-locked");}
        locked=[];
      }
      opt.onReplay?.(on);
    }
    function exitReplay(){
      stop();seq++;pending?.abort();pending=null;
      if(replay){lock(false);marks.replaceChildren();}
      replay=null;
      if(stale)announce("");
      find(".tw-time").hidden=true;
      shown=live;focused=live?.selected;selectedLane=live?.lane||1;
      paint();
    }
    function invalidate(reason="서버 연결을 확인하세요. 마지막으로 받은 위치를 유지합니다."){
      stale=reason;
      if(pending)exitReplay();
      announce("");paint();
    }
    async function history(){
      if(replay) return exitReplay();
      if(!live?.run_id||pending||stale||!opt.replay) return;
      const id=++seq, run=live.run_id;
      let expiry;
      btn("history").disabled=true;
      btn("export").disabled=true;
      try{
        // Allow the pause command itself. Suppress further writes until replay ends.
        const ready=opt.pause?.();
        pending=new AbortController();
        if(await ready===false) throw Error("진행 중인 요청이 끝난 뒤 다시 시도하세요.");
        if(id!==seq) return;
        const abort=pending;
        expiry=setTimeout(()=>abort.abort(),20000);
        const response=await fetch("/api/twin?"+new URLSearchParams({source,run,compact:1}),{signal:abort.signal});
        const result=await response.json();
        if(id!==seq||live.run_id!==run) return;
        if(!response.ok||result.run_id!==run||result.source!==source||!Array.isArray(result.frames)||!result.frames.length)
          throw Error(result.error||"현재 실행의 보관 기록이 없습니다.");
        // A decision can replace the last frame without advancing the clock.
        if(result.last!==live.tick||(source==="studio"&&result.rev!==live.version)||
           (source==="maintenance"&&result.version!==live.version)){
          const reason="현재 화면과 기록의 시점 또는 변경 이력이 다릅니다. 최신 상태를 확인하세요.";
          if(opt.conflict)opt.conflict(reason);else invalidate(reason);
          return;
        }
        if(!Number.isSafeInteger(result.first)||result.first+result.frames.length-1!==result.last||
           result.frames.some((f,i)=>f?.run_id!==run||f.tick!==result.first+i||
             (source==="studio"&&f.plant?.tick!==f.tick)))
          throw Error("기록의 실행 또는 시각 순서가 맞지 않습니다.");
        pending=null;replay=result;
        lock(true);
        announce("");
        range.max=String(result.frames.length-1);
        marks.replaceChildren(new Option("사건 선택",""));
        for(const e of result.events) marks.add(new Option(`${e.tick}초 · ${e.station||""} ${e.message}`,String(e.tick)));
        marks.disabled=result.events.length===0;
        text(".tw-range",`${result.first}~ ${result.last}초 · ${result.frames.length}장면${result.truncated?" · 이전 기록 없음":""}${result.events_truncated?" · 일부 사건 생략":""}`);
        find(".tw-time").hidden=false;
        seek(result.frames.length-1);range.focus({preventScroll:true});
      }catch(e){
        if(id===seq){exitReplay();announce(e.name==="AbortError"?"기록 수신 시간이 초과되었습니다.":e.message||"기록을 읽을 수 없습니다.");}
      } finally {
        clearTimeout(expiry);
        if(id===seq){pending=null;paint();}
      }
    }
    range.oninput=()=>{stop();seek(Number(range.value));};
    marks.onchange=()=>{
      if(!replay||!marks.value) return;
      stop();
      const tick=Number(marks.value);
      const i=tick-replay.first;
      if(replay.frames[i]){seek(i,marks.selectedIndex);const e=replay.events[marks.selectedIndex-1];if(e?.station) choose(e.station,e.lane||1);}
    };
    function lost(){
      toggle(false);
      announce("3D 그래픽을 사용할 수 없어 경량 화면으로 전환했습니다. 진행 상태는 유지됩니다.");
    }
    async function toggle(next){
      if(enabled===next) return;
      const id=++loadId;
      enabled=next;
      announce("");
      press("open",next);press("lite",!next);
      if(!next){
        setWide(false);exitReplay();
        stage?.destroy();stage=live=shown=lastRoutes=null;area.replaceChildren();
        text(".tw-label","");
        main.hidden=true;find(".tw-options").hidden=true;
        host.classList.remove("tw-hide");root.classList.remove("tw-enabled");
        opt.onToggle?.(false);
        return;
      }
      try{
        text(".tw-label","3D 장면 준비 중");
        await renderer();
        if(id!==loadId||!enabled) return;
        host.classList.add("tw-hide");
        main.hidden=false;find(".tw-options").hidden=false;
        root.classList.add("tw-enabled");
        stage=window.createTwinGL(area,{select:choose,lost,
          move:(...args)=>{if(!replay&&!stale&&shown?.editable) opt.move?.(...args);}});
        opt.onToggle?.(true);
      }catch(e){ if(id===loadId) lost(); }
    }
    const actions={lite:()=>toggle(false),open:()=>toggle(true),home:()=>stage?.resetView(),
      top:()=>stage?.topView(),zoomIn:()=>stage?.zoomBy(1.2),zoomOut:()=>stage?.zoomBy(1/1.2),
      rotate:()=>{if(shown?.editable&&!replay&&!stale)opt.rotate?.(focused);},wide:()=>setWide(!wide),
      async export(){
        if(!stage||stale||pending||exporting||root.querySelector("dialog[open]"))return;
        exporting=btn("export").disabled=true;
        const view=stage, snapshot=view.snapshot(),reviewing=!!replay,request=seq;
        try{
          await (exporter??=load("/twin-export.js"));
          // The clock may advance while loading. A different run or mode invalidates the request.
          if(stage===view&&request===seq&&shown?.run_id===snapshot.frame?.run_id&&
             !stale&&!pending&&!root.closest("[hidden]")){
            announce("");window.openTwinExport({snapshot,root,reviewing});
          }
        }catch{
          exporter=null;
          announce("저장 도구를 불러오지 못했습니다. 다시 시도하세요.");
        }finally{
          exporting=false;btn("export").disabled=!!stale||!!pending;
        }
      },
      resync:()=>location.reload(),
      eco:()=>{if(window.labPower) document.getElementById("eco").click();else{eco=!eco;paint();}},
      act:()=>{setWide(false);if(!replay)opt.inspect?.(shown);},history,live:exitReplay,
      back:()=>{stop();seek(point-1);},forward:()=>{stop();seek(point+1);},play:()=>timer?stop():play()};
    root.addEventListener("click",e=>{
      const k=e.target.closest("[data-tw]")?.dataset.tw;
      if(!k)return;
      if(actions[k])actions[k]();
      else if(stage)stage.command(k);
      cameraState();
    });
    const visibility=()=>{if(document.hidden) stop();paint();};
    const escape=e=>{if(e.key==="Escape"&&wide&&!root.querySelector("dialog[open]"))setWide(false);};
    document.addEventListener("visibilitychange",visibility);
    document.addEventListener("keydown",escape);
    const off=window.labPower?.onChange(()=>{eco=window.labPower.eco;paint();});
    if(started) toggle(true);
    // Notify sibling tabs only of committed revisions. Never apply state or commands from peers.
    let channel;
    if(opt.peer&&window.BroadcastChannel){
      try{
        channel=new BroadcastChannel("factory-lab-revisions");
        channel.onmessage=({data})=>opt.peer(data?.source,data?.version);
      }catch{} // Origin storage restrictions must not break the stand-alone viewer.
    }
    const view={update,toggle,get enabled(){return enabled;},get reviewing(){return !!replay||!!pending;},
      changed(source,version){channel?.postMessage({source,version});},
      stale:invalidate,
      received(){
        last=stamp();
        if(stale){stale=false;announce("");paint();}
        else if(enabled&&shown)foot();
      },
      stats:()=>stage?.stats(),zoomBy:n=>stage?.zoomBy(n),resetView:()=>stage?.resetView(),
      destroy(){toggle(false);channel?.close();off?.();document.removeEventListener("visibilitychange",visibility);
        document.removeEventListener("keydown",escape);root.remove();}};
    return view;
  }
  window.mountTwin=mount;
  window.twinFixed=fixed;
})();
