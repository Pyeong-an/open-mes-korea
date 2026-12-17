"use strict";

const $ = id => document.getElementById(id);
const icons = {
  chevron:"m6 9 6 6 6-6",right:"m9 6 6 6-6 6",close:"M6 6l12 12M6 18 18 6",
  download:"M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  clock:"M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2",
  info:"M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 11v6m0-10v.4",
  pause:"M8 5v14M16 5v14",play:"M7 4l12 8L7 20z",
  reset:"M4 11a8 8 0 1 1 2 6M4 5v6h6",drag:"M3 12h18M12 3v18M9 6l3-3 3 3m-6 12 3 3 3-3M6 9l-3 3 3 3m12-6 3 3-3 3",
  plus:"M5 12h14M12 5v14",minus:"M5 12h14",
  fit:"M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5",
  vibration:"M2 12h3l3-8 4 16 4-14 3 6h3",
  temp:"M9 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0M12 9v8",
  noise:"M3 10v4M7 6v12m5-15v18m5-14v10m4-7v4",
  power:"M14 2 4 14h7l-1 8 10-12h-7z",
  fault:"m12 3 10 17H2zM12 9v4m0 3v.4",repair:"M4 13l5 5L20 6"
};
const icon = key => '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="'+icons[key]+'"/></svg>';
document.querySelectorAll("[data-icon]").forEach(el => el.outerHTML=icon(el.dataset.icon));
const metrics = {temp:["온도","°C"],vibration:["진동","mm/s"],noise:["소음","dBA"],power:["전력","kW"]};
const labels = {normal:"정상",warning:"주의",critical:"위험"};
const palette = ["#536dc5","#008c80","#c67a24"];
const clock = t => [Math.floor(t/3600), Math.floor(t/60)%60,t%60].map(v=>String(v).padStart(2,"0")).join(":");
const fixed = (k,v) => v.toFixed(k==="vibration"||k==="power"?2:1);
let state, selected="PRESS-02", hover=null, busy=false, requestId=0;
const scene = window.createFactoryScene($("scene"), select);
const twinView=window.mountTwin?.({
  source:"vision",host:$("scene"),select,
  pause:async()=>{
    if(busy||!state)return false;
    const run=state.run_id;
    if(!state.paused) await control("pause",{value:true});
    return state.run_id===run&&state.paused;
  },
  replay:raw=>window.twinFixed(raw,"vision",{selected}),
  inspect(frame){
    if(!frame.latest||state.run_id!==frame.run_id)return;
    diagnostics=false;
    viewPiece(frame.latest.index);
    $("vision").scrollIntoView({block:"nearest"});
  },
  onToggle(on){if(state)on?updateTwin():scene.update(state,selected);}
});
const modal = $("modal");
const waitingForState=["pause","fault","all","report","mes","reset"];
for(const id of waitingForState)$(id).disabled=true;

function select(id) {
  selected=id;
  if(state?.order) diagnostics=true;
  render();
}
for (const [k,[name,unit]] of Object.entries(metrics)) {
  const b=document.createElement("button");
  b.className="reading";
  b.title=name+" 추이 보기";
  b.innerHTML='<span class="row">'+icon(k)+name+'</span><b id="'+k+'">–</b><small>'+unit+'</small>';
  b.onclick=()=>{ $("metric").value=k; render(); };
  $("readings").append(b);
}

function showModal(title, html) {
  $("modalTitle").textContent=title;
  $("content").innerHTML=html;
  modal.showModal();
}
$("close").onclick=()=>modal.close();
modal.onclose=()=>{if(!modal.open)$("content").replaceChildren();};
modal.onclick=e=>{if(e.target===modal && !modal.matches(":hover")) modal.close();};
const viewport=()=>twinView?.enabled?twinView:scene;
$("home").onclick=()=>viewport().resetView();
$("minus").onclick=()=>viewport().zoomBy(1/1.2);
$("plus").onclick=()=>viewport().zoomBy(1.2);
$("metric").onchange=render;
$("pause").onclick=()=>control("pause",{value:!state.paused});
document.querySelectorAll("[data-speed]").forEach(b=>b.onclick=()=>control("speed",{value:Number(b.dataset.speed)}));
$("reset").onclick=()=>{
  showModal("라인을 처음부터 다시 실행할까?",
    "<p>현재 화면의 측정값과 이벤트가 초기화됩니다. 이미 MES로 보낸 데이터는 남아 있습니다.</p>"+
    '<button class="btn primary" id="confirm">새 시뮬레이션 시작</button>');
  $("confirm").onclick=()=>{modal.close(); control("reset");};
};
$("fault").onclick=()=>{
  const row=state.stations.find(s=>s.id===selected);
  control(row.fault?"repair":"inject",{station:selected});
};
$("ai").onclick=()=>showModal("AI 이상 점수는 어떻게 계산할까?",
  "<p>설비별로 정상 운전 데이터를 학습한 뒤 온도·진동·소음·전력이 가장 비슷한 정상 표본 5개와 지금 값을 비교합니다. 고장 주입 여부는 모델에 알려주지 않습니다.</p>"+
  "<p><b>50점부터 주의, 80점부터 위험</b>입니다. 점수는 정상과의 거리를 나타내며 고장 확률이 아닙니다. 최근 점수 추세로 위험 기준 도달 시간을 추정합니다.</p>"+
  "<p>모든 수치는 가상 설비에서 생성됩니다. 실제 장비 수명이나 정비 시점은 이 실험으로 판단할 수 없습니다.</p>");
$("all").onclick=()=>showModal("최근 이벤트 · 최대 50건","<ol>"+eventRows(state.events)+"</ol>");
$("report").onclick=()=>{
  if(state.order) return orderReport();
  const gap=state.nominal-state.produced;
  const rows=state.stations.map(s=>{
    const trial=state.trials[s.id];
    if(!trial) return "";
    const delay=v=>v===null?"—":v+"초";
    return "<tr><th>"+s.name+"</th><td>"+clock(trial.onset)+"</td><td>"+delay(trial.detected)+
      "</td><td>"+delay(trial.critical)+"</td><td>"+(trial.repaired===null?"진행 중":"완료")+"</td></tr>";
  }).join("");
  showModal("실험 결과 · "+clock(state.tick),
    "<p>같은 시간 동안 마모 없이 가동했다면 <b>"+state.nominal+"개</b>, 이번 실험에서는 <b>"+state.produced+"개</b>를 포장했습니다.</p>"+
    '<div class="summary">정상 라인 대비 생산 차이 <b>'+(gap?"−"+gap:0)+"개</b></div>"+
    (rows?'<table><thead><tr><th>설비</th><th>마모 시작</th><th>첫 감지</th><th>위험</th><th>정비</th></tr></thead><tbody>'+rows+
    "</tbody></table><p>각 설비의 최근 마모 시작부터 이상 점수 50점과 80점까지 걸린 시뮬레이션 시간입니다. — 표시는 아직 기준에 이르지 않았다는 뜻입니다.</p>":
    "<p>설비를 고르고 베어링 마모를 재현하면 이곳에서 첫 감지까지 걸린 시간을 비교할 수 있습니다.</p>")+
    "<p>표시된 생산 차이는 현재 실행 전체의 누적값입니다. 정상 라인은 동일한 초기 재고와 포장 주기 4초를 기준으로 계산합니다.</p>");
};
$("mes").onclick=()=>{
  const m=state.mes;
  showModal("Open MES Korea · 수집 상태", (m.enabled?
    '<p>'+(m.durable?'DB 저장 확인':'HTTP 접수')+' <b>'+m.accepted.toLocaleString()+'건</b> · 전송 대기 '+m.pending+'건 · 미확인 '+m.unconfirmed+'건</p>'+
    (m.durable?
     "<p>측정값 15건을 한 번에 저장합니다. 영수증이 확인될 때까지 로컬에 보관하고 다시 보냅니다. 이전 실행을 포함한 보관 건수는 "+m.backlog.toLocaleString()+"건입니다.</p>":
     "<p>임시 모드에서는 HTTP 202로 수집 큐의 접수만 확인합니다. 저장 결과는 PostgreSQL에서 별도로 검증합니다.</p>")+
    (m.error?"<p>최근 전송 오류 · "+m.error+"</p>":""):
    "<p>현재 가상공장만 실행 중입니다. 측정값은 외부로 전송되지 않습니다.</p>"+
    "<p>로컬 MES를 시작한 뒤 <code>python factory_lab/server.py --mes</code>로 서버를 다시 실행하세요.</p>")+
    "<p>실행 ID<br><code>"+state.run_id+"</code></p>");
};

function eventRows(events) {
  return events.map(e=>{
    const s=state.stations.find(v=>v.id===e.station);
    return '<li class="event '+e.kind+'"><i class="dot"></i>'+(s?"<b>"+s.name+"</b>":"")+e.message+"<time>"+clock(e.tick)+"</time></li>";
  }).join("");
}
function change(id,html) {
  if($(id).innerHTML!==html) $(id).innerHTML=html;
}
function updateTwin(){twinView.update(window.twinFixed(state,"vision",{selected}));}
function render() {
  if(!state) return;
  const s=state.stations.find(v=>v.id===selected);
  $("time").textContent=clock(state.tick);
  $("wip").textContent=state.buffers[0]+state.buffers[1];
  $("produced").textContent=(state.order?.good??state.produced).toLocaleString();
  $("running").textContent=state.paused?"일시정지":"가동 중";
  $("line").classList.toggle("stopped",state.paused);
  change("pause",state.order?.phase==="completed"?icon("repair")+"완료":state.paused?icon("play")+"재생":icon("pause")+"일시정지");
  document.querySelectorAll("[data-speed]").forEach(b=>b.setAttribute("aria-pressed",Number(b.dataset.speed)===state.speed));
  const m=state.mes;
  $("mes").className=m.enabled?(m.error?"bad":m.accepted?"ok":""):"";
  $("mesText").textContent=!m.enabled?"MES 미연결":m.error?"전송 오류":m.accepted?"MES 연결됨":"연결 중";
  $("stationName").textContent=s.name;
  $("sid").textContent=s.id+(s.running?"":" · 공정 대기");
  $("inspector").dataset.state=s.status;
  $("statusText").textContent=labels[s.status];
  $("score").textContent=fixed("score",s.score);
  $("meter").setAttribute("aria-valuenow",s.score);
  $("meter").firstElementChild.style.width=s.score+"%";
  for(const k of Object.keys(metrics)) {
    $(k).textContent=fixed(k,s[k]);
    $(k).parentNode.classList.toggle("active",$("metric").value===k);
  }
  const forecast=s.eta>0?"위험 기준까지 약 "+s.eta+"초 · ":"";
  $("reason").textContent=s.reason;
  $("advice").textContent=s.fault && s.status==="normal"?"마모를 재현하고 있습니다. 점수 변화를 관찰하세요.":forecast+s.advice;
  $("fault").classList.toggle("repair",s.fault);
  change("fault",s.fault?icon("repair")+"가상 정비 실행":icon("fault")+"베어링 마모 재현");
  if(!$("legend").childElementCount) {
    state.stations.forEach((item,i)=>{
      const b=document.createElement("button");
      b.onclick=()=>select(item.id);
      b.innerHTML='<i style="background:'+palette[i]+'"></i>'+item.name;
      $("legend").append(b);
    });
  }
  [...$("legend").children].forEach((el,i)=>el.setAttribute("aria-pressed",state.stations[i].id===selected));
  // Keep repeated buffer waits in the full log so alerts stay visible here.
  const highlights=state.events.filter(e=>e.kind!=="system"||!e.station);
  renderOrder();
  change("events",eventRows(highlights.slice(0,5))+(!state.order && state.events.length<3?
    '<li class="hint"><b>마모를 재현해 보세요</b>설비를 선택하고 마모를 시작하면 센서 변화와 AI가 감지한 시점이 이곳에 기록됩니다.</li>':""));
  if(twinView?.enabled)updateTwin();else scene.update(state,selected);
  draw();
}

const canvas=$("plot"), ctx=canvas.getContext("2d");
function draw() {
  if(!state) return;
  const w=canvas.clientWidth,h=canvas.clientHeight,r=window.labPower.dpr;
  if(!w||!h) return;
  if(canvas.width!==Math.round(w*r)||canvas.height!==Math.round(h*r)){
    canvas.width=Math.round(w*r);canvas.height=Math.round(h*r);
  }
  ctx.setTransform(r,0,0,r,0,0);
  ctx.clearRect(0,0,w,h);
  const key=$("metric").value,pos=state.keys.indexOf(key),score=key==="score";
  const values=state.stations.map(s=>state.series[s.id].map(row=>row[pos]));
  const n=values[0].length, span=Math.max(15,n-1);
  const max=score?100:Math.max(1,Math.ceil(Math.max(...values.flat())*1.1));
  const x=i=>34+(w-48)*i/span, y=v=>9+(h-34)*(1-v/max);
  function line(x0,y0,x1,y1,color){
    ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=1;
    ctx.moveTo(x0,y0);ctx.lineTo(x1,y1);ctx.stroke();
  }
  ctx.font="11px Consolas, monospace";
  ctx.textAlign="right";
  for(const v of (score?[0,25,50,80,100]:[0,max/4,max/2,max*.75,max])){
    const a=score && (v===80||v===50);
    const color=v===80?"#d55e47":"#c78320";
    ctx.setLineDash(a?[4,4]:[]);
    line(x(0),y(v),x(span),y(v),a?color+"89":"#e3eaf0");
    ctx.fillStyle=a?color:"#667e91";
    ctx.fillText(+v.toFixed(2),26,y(v)+3);
  }
  ctx.setLineDash([]);ctx.fillStyle="#657c90";
  const sections=w<470?3:5;
  for(let i=0;i<=sections;i++){
    const k=Math.round(i*span/sections);
    ctx.textAlign=i===0?"left":i===sections?"right":"center";
    const tick=state.tick-n+1+k;
    ctx.fillText(clock(tick).slice(tick>=3600?0:3),x(k),h-4);
  }
  const trial=state.trials[selected];
  if(trial) {
    for(const [tick,label,color] of [[trial.onset,"마모","#955800"],[trial.repaired,"정비","#08756e"]]){
      const point=tick-(state.tick-n+1);
      if(tick===null || point<0) continue;
      ctx.setLineDash([3,3]);
      line(x(point),9,x(point),h-24,color+"88");
      ctx.setLineDash([]); ctx.fillStyle=color;
      const left=x(point)>w-36 || (label==="정비" && x(point)>72);
      ctx.textAlign=left?"right":"left";
      ctx.fillText(label,x(point)+(left?-4:4),label==="정비"?34:20);
    }
  }
  values.forEach((arr,i)=>{
    const focused=selected===state.stations[i].id;
    ctx.strokeStyle=ctx.fillStyle=palette[i];ctx.lineWidth=focused?2.4:1.6;
    ctx.lineJoin="round";ctx.beginPath();
    arr.forEach((v,j)=>ctx.lineTo(x(j),y(v)));ctx.stroke();
    ctx.beginPath();ctx.arc(x(n-1),y(arr[n-1]),focused?3.6:2.6,0,2*Math.PI);ctx.fill();
  });
  const tip=$("tooltip");
  tip.hidden=hover===null;
  if(!tip.hidden){
    const j=Math.max(0,Math.min(n-1,Math.round((hover-34)*span/Math.max(1,w-48))));
    line(x(j),9,x(j),h-24,"#8095a7");
    tip.innerHTML=clock(state.tick-n+1+j)+values.map((arr,i)=>
      "<div>"+state.stations[i].name+"　<b>"+fixed(key,arr[j])+"</b></div>").join("");
    tip.style.left=Math.max(0,Math.min(w-tip.offsetWidth,x(j)+12))+"px";
  }
}
let hoverFrame=0;
function moveTip(x){
  hover=x;
  if(!hoverFrame)hoverFrame=requestAnimationFrame(()=>{hoverFrame=0;draw();});
}
canvas.onpointermove=e=>moveTip(e.offsetX);
canvas.onpointerleave=()=>moveTip(null);
new ResizeObserver(draw).observe(canvas);

let revision="", pollTimer, polling=false;
async function refresh(command) {
  const ticket=++requestId, previous=state;
  try {
    const cursor=previous&&revision?"?run="+previous.run_id+"&after="+previous.tick:"";
    const response=await fetch(command?"/api/control":"/api/state"+cursor,command?
      {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(command),signal:AbortSignal.timeout(15000)}:
      {headers:revision?{"X-Lab-Revision":revision}:{},signal:AbortSignal.timeout(5000)});
    if(ticket!==requestId) return;
    if(response.status===204){twinView?.received();return;}
    if(!response.ok) throw Error("HTTP "+response.status);
    const data=await response.json();
    if(ticket!==requestId) return;
    if(data.series_from!==undefined){
      if(data.run_id!==previous?.run_id||data.series_from!==previous.tick) throw Error("Invalid chart cursor");
      for(const id of Object.keys(data.series)){
        data.series[id]=previous.series[id].concat(data.series[id]).slice(-120);
      }
    }
    if(!state)for(const id of waitingForState)$(id).disabled=false;
    revision=response.headers.get("X-Lab-Revision")||"";
    $("error").hidden=true;
    state=data;
    twinView?.received();
    const restored=$("recoveryNote");
    restored.textContent=data.storage_error||(data.restored?
      (data.order?.phase==="completed"?"완료된 작업 기록을 복원했습니다.":"마지막 저장 지점에서 복원했습니다. 작업 상태를 확인한 뒤 이어서 진행하세요."):"");
    restored.hidden=!restored.textContent;
    render();
  } catch(error) {
    if(ticket!==requestId) return;
    revision="";
    twinView?.stale();
    $("error").textContent="데이터를 갱신하지 못했습니다. 로컬 서버를 확인해 주세요.";
    $("error").hidden=false;
    $("mesText").textContent="연결 확인 필요";
    $("mes").className="bad";
    if(state&&!twinView?.enabled) scene.update({...state,paused:true},selected);
    console.warn("상태 수신 중단",error);
  }
}
async function control(action,options={}) {
  if(busy || !state || twinView?.reviewing) return;
  busy=true;
  try {await refresh({action,run_id:state.run_id,...options});}
  finally {busy=false;schedulePoll();}
}
function schedulePoll(immediate=false) {
  clearTimeout(pollTimer);
  if(document.hidden||busy||polling) return;
  const eco=window.labPower.eco;
  const delay=!revision?1200:state.paused?(eco?3500:1800):
    Math.max(eco?250:100,(eco?1000:650)/state.speed);
  pollTimer=setTimeout(poll,immediate?0:delay);
}
async function poll() {
  if(busy||document.hidden||polling) return;
  polling=true;
  try {await refresh();}
  finally {polling=false;schedulePoll();}
}
document.addEventListener("visibilitychange",()=>schedulePoll(true));
window.labPower.onChange(()=>{draw();schedulePoll();});
bindOrder();
poll();
