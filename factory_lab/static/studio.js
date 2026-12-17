"use strict";
const $=id=>document.getElementById(id);
const num=new Intl.NumberFormat("ko-KR",{maximumFractionDigits:2}).format;
function put(id,text) {
  const node=$(id);
  if(node.textContent!==text)node.textContent=text;
}
const won=v=>num(v)+"원";
const clock=t=>[Math.floor(t/3600),Math.floor(t/60)%60,t%60].map(n=>String(n).padStart(2,"0")).join(":");
const escapeHtml=value=>String(value).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const clone=value=>JSON.parse(JSON.stringify(value));
const kinds={feed:"소재 공급",cut:"절단",press:"프레스",assemble:"조립",inspect:"검사",pack:"포장"};
const states={idle:"유휴",starved:"투입 대기",busy:"작업 중",blocked:"이송 대기",done:"완료",
              down:"정비 중",off:"비근무",hold:"품질 보류",rework:"재작업"};
const profiles={feed:[3,1.8],cut:[6,5.2],press:[5,8.4],assemble:[8,3.8],inspect:[3,.8],pack:[4,2.6]};
const statusLabels={running:"생산 중",completed:"출하 완료",waiting:"입고 대기"};
let cfg,session,plant,presets,selected,tab="equipment",historyRows=[],undo=[];
let playing=false,busy=null,elapsed=0,lastTime=0,timer;
let studioView, designRevision=0;
const floor=window.createPlantFloor($("floor"),{select:selectStation,move:moveStation});

function note(message,alert=false) {
  $("notice").hidden=!message;
  $("notice").classList.toggle("alert",alert);
  $("note").textContent=message||"";
}
$("dismiss").onclick=()=>note("");
function modal(title,html) {
  $("modalTitle").textContent=title;
  $("content").innerHTML=html;
  if(!$("modal").open) $("modal").showModal();
}
$("close").onclick=()=>$("modal").close();
function storage(key,value) {
  try {
    if(value!==undefined) localStorage.setItem("lab.studio."+key,JSON.stringify(value));
    else return JSON.parse(localStorage.getItem("lab.studio."+key));
  } catch {note("브라우저에 저장할 수 없습니다. 설계 파일을 내려받으세요.",true);}
}
function download(name,data) {
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
  a.download=name+".json";
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),5000);
}
async function request(command) {
  const options=command?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(command)}:{};
  const response=await fetch("/api/studio",{...options,signal:AbortSignal.timeout(30000)});
  const data=await response.json();
  if(!response.ok) throw new Error(data.error||"실험을 갱신하지 못했습니다.");
  // Configuration is immutable during a run. Keep full snapshots for export
  // even when the server only sends changes to each station and material.
  if(command?.compact && data.plant && (data.compact || !data.config)){
    data.config=cfg;
    for(const key of ["stations","materials"]){
      const rows=data.plant[key];
      for(let i=0;i<rows.length;i++)rows[i]={...cfg[key][i],...rows[i]};
    }
  }
  return data;
}
async function valid(config){return (await request({action:"validate",config})).config;}
function install(config,id) {
  designRevision++;
  cfg=clone(config);
  selected=id&&cfg.stations.some(s=>s.id===id)?id:cfg.stations[0].id;
  tab="equipment";
  storage("draft",cfg);
  render(true);
}
function remember() {
  designRevision++;
  undo.push({cfg:clone(cfg),selected});
  if(undo.length>40)undo.shift();
}
function modify(action,full=true) {
  if(plant||busy||studioView?.reviewing)return;
  remember();
  action();
  storage("draft",cfg);
  render(full);
}
function selectStation(id,lane=1) {
  if(!cfg.stations.some(s=>s.id===id))return;
  studioView?.select(id,lane);
  selected=id;tab="equipment";
  render(true);
}
function moveStation(id,x,y) {
  if(plant||!Number.isInteger(x)||!Number.isInteger(y)||x<0||x>9||y<0||y>5)return;
  if(cfg.stations.some(s=>s.x===x&&s.y===y&&s.id!==id)){
    note("빈 칸으로 옮겨 주세요.",true);render(false);return;
  }
  const station=cfg.stations.find(s=>s.id===id);
  if(!station)return;
  modify(()=>{Object.assign(station,{x,y});selected=id;tab="equipment";});
}
$("undo").onclick=()=>{
  if(plant||busy)return;
  const before=undo.pop();
  if(before)install(before.cfg,before.selected);
};
$("straight").onclick=()=>modify(()=>{
  cfg.stations.forEach((s,i)=>{
    s.x=Math.round((i+1)*11/(cfg.stations.length+1))-1;
    s.y=3;
  });
});
$("add").onclick=()=>{
  const options=Object.entries(kinds).map(([key,label])=>`<button class="btn" data-add="${key}">${label}<span>· ${profiles[key][0]}초</span></button>`);
  modal("설비 추가","<p>선택한 공정 다음에 추가합니다. 위치는 배치도에서 옮길 수 있습니다.</p>"+options.join(""));
  document.querySelectorAll("[data-add]").forEach(button=>button.onclick=()=>{
    $("modal").close();
    const kind=button.dataset.add, [cycle,kw]=profiles[kind];
    const index=cfg.stations.findIndex(s=>s.id===selected);
    const slots=Array.from({length:60},(_,i)=>({x:i%10,y:Math.floor(i/10)}))
      .filter(p=>!cfg.stations.some(s=>s.x===p.x&&s.y===p.y));
    const near=p=>Math.hypot(p.x-cfg.stations[index].x,p.y-cfg.stations[index].y);
    const {x,y}=slots.sort((a,b)=>near(a)-near(b))[0];
    modify(()=>{
      selected="s"+crypto.randomUUID().slice(0,8);
      cfg.stations.splice(index+1,0,{id:selected,kind,name:kinds[kind],cycle,kw,x,y,buffer:3});
      tab="equipment";
    });
  });
};
$("out").onclick=()=>floor.zoomBy(1/1.18);
$("in").onclick=()=>floor.zoomBy(1.18);
$("fit").onclick=()=>floor.resetView();
$("preset").onchange=e=>{
  if(e.target.value==="custom"||plant||busy||!cfg)return;
  const config=presets[Number(e.target.value)];
  remember();install(config);floor.resetView();
};
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{tab=b.dataset.tab;render(true);});

function field(label,key,value,wide=false,text=false) {
  return `<label class="${wide?"wide":""}">${label}
    <input data-key="${key}" value="${escapeHtml(value)}" ${plant?"disabled":""}
    ${text?'type="text" maxlength="30"':'type="number" min="0" step="'+(key==="kw"?"0.1":"1")+'"'}></label>`;
}
function equipmentPanel() {
  const i=cfg.stations.findIndex(s=>s.id===selected),s=cfg.stations[i];
  const options=Object.entries(kinds).map(([k,n])=>`<option value="${k}" ${k===s.kind?"selected":""}>${n}</option>`).join("");
  return `<div class="row top"><div><div class="eyebrow">STATION ${String(i+1).padStart(2,"0")}</div>
    <h2>${escapeHtml(s.name)}</h2></div><span class="tag">${i+1} / ${cfg.stations.length}</span></div>
    <div class="fieldGrid">
    ${field("설비 이름","name",s.name,true,true)}
    <label class="wide">유형<select data-key="kind">${options}</select></label>
    ${field("작업 시간 (초)","cycle",s.cycle)}${field("대기 공간 (개)","buffer",s.buffer)}
    ${field("가로 위치 (0~9)","x",s.x)}${field("세로 위치 (0~5)","y",s.y)}
    ${field("가동 전력 (kW)","kw",s.kw,true)}</div>
    <div class="commands">
      <button id="earlier" class="btn" ${i===0?"disabled":""}>← 앞으로</button>
      <button id="later" class="btn" ${i===cfg.stations.length-1?"disabled":""}>뒤로 →</button>
      <button id="remove" class="remove" ${cfg.stations.length===1?"disabled":""}>설비 삭제</button>
    </div><p class="explain">이송차는 격자 한 칸을 1초에 이동합니다. 공정 순서를 유지한 채 설비를 옮겨 운반 시간을 비교해 보세요.</p>`;
}
function productPanel() {
  return `<div class="fieldGrid">${field("제품명","name",cfg.name,true,true)}
    ${field("목표 양품 (개)","target",cfg.target)}${field("판매 단가 (원)","price",cfg.price)}
    ${field("불량 확률 (%)","defect_pct",cfg.defect_pct)}${field("난수 시드","seed",cfg.seed)}
    ${field("인건비 (원/시간)","labor_per_hour",cfg.labor_per_hour)}${field("전력 단가 (원/kWh)","power_per_kwh",cfg.power_per_kwh)}
    ${field("불량 한 개당 처리비 (원)","scrap_cost",cfg.scrap_cost,true)}
    </div><p class="explain">첫 검사 공정에서 불량을 판정합니다. 검사 설비가 없으면 마지막 공정에서 판정합니다. 시드를 유지하면 같은 불량 순서로 비교할 수 있습니다.</p>`;
}
function stockPanel() {
  return cfg.materials.map((m,i)=>`<div class="stockItem" data-material="${i}">
      <div class="row">자재 ${i+1}<button class="remove" data-del="${i}" ${cfg.materials.length===1?"disabled":""}>삭제</button></div>
      <div class="fieldGrid">${field("자재 이름","name",m.name,true,true)}</div>
      <div class="fieldGrid subfields">${field("개당 소요","per_unit",m.per_unit)}
        ${field("초기 재고","stock",m.stock)}${field("단가 (원)","cost",m.cost)}</div>
    </div>`).join("")+
    `<button class="btn" id="newMaterial" ${cfg.materials.length>=8?"disabled":""}>＋ 자재 추가</button>
    <p class="explain">제품을 하나 투입할 때 모든 자재가 소요됩니다. 재고가 부족하면 생산 중에도 입고할 수 있습니다.</p>`;
}
function liveStock() {
  return plant.materials.map((m,i)=>`<div class="stockItem">
    <div class="row"><b>${escapeHtml(m.name)}</b><strong id="balance${i}"></strong></div>
    <p id="usage${i}"></p><p id="need${i}" class="lack"></p>
    <div class="row"><input aria-label="자재 ${i+1} 입고량" id="qty${i}" type="number" min="1" value="${Math.max(m.per_unit,m.needed)}">
    <button class="btn" data-receive="${i}">입고</button></div></div>`).join("")+
    `<div class="stockItem"><div class="row"><b>출하 가능</b><strong id="available"></strong></div>
    <div class="row"><input type="number" min="1" value="1" id="dispatch" aria-label="부분 출하량"><button class="btn" id="ship">출하</button></div></div>
    <p class="explain">${cfg.ops?.pickup?cfg.ops.pickup+"초마다 창고의 완제품을 모두 출하합니다.":"목표 수량에 도달하면 남은 완제품을 자동 출하합니다."}</p>`;
}
function setupPanel() {
  const panel=$("panel");
  panel.innerHTML=tab==="product"?productPanel():tab==="stock"?(plant?liveStock():stockPanel()):plant?liveEquipment():equipmentPanel();
  panel.querySelectorAll("[data-key]").forEach(input=>input.onchange=()=>{
    const material=input.closest("[data-material]");
    const source=material?cfg.materials[Number(material.dataset.material)]:
      tab==="product"?cfg:cfg.stations.find(s=>s.id===selected);
    const key=input.dataset.key;
    const next=input.type==="number"?input.valueAsNumber:input.value.trim();
    if(next===""||(input.type==="number"&&!Number.isFinite(next))){
      input.value=source[key];return;
    }
    if(key==="x"||key==="y"){
      const limit=key==="x"?9:5;
      if(!Number.isInteger(next)||next<0||next>limit){note("배치 범위 안의 정수 좌표를 입력하세요.",true);input.value=source[key];return;}
      const pos={...source,[key]:next};
      moveStation(pos.id,pos.x,pos.y);
      input.value=source[key];
      return;
    }
    modify(()=>{source[key]=next;},false);
    if(tab==="equipment")panel.querySelector("h2").textContent=source.name;
  });
  if(!plant&&tab==="equipment") {
    const i=cfg.stations.findIndex(s=>s.id===selected);
    const reorder=d=>modify(()=>{const [s]=cfg.stations.splice(i,1);cfg.stations.splice(i+d,0,s);});
    $("earlier").onclick=()=>reorder(-1);
    $("later").onclick=()=>reorder(1);
    $("remove").onclick=()=>modify(()=>{
      const [removed]=cfg.stations.splice(i,1);
      if(cfg.ops?.parallel)delete cfg.ops.parallel[removed.id];
      if(cfg.ops?.stops)cfg.ops.stops=cfg.ops.stops.filter(s=>s.id!==removed.id);
      selected=cfg.stations[Math.max(0,i-1)].id;
    });
  }
  if(tab!=="stock")return;
  if(!plant) {
    panel.querySelectorAll("[data-del]").forEach(b=>b.onclick=()=>modify(()=>{
      const i=Number(b.dataset.del);
      cfg.materials.splice(i,1);
      // Reservations refer to material positions. Never deliver a deleted material to its neighbour.
      if(cfg.ops?.receipts)cfg.ops.receipts=cfg.ops.receipts.filter(r=>r.index!==i)
        .map(r=>r.index>i?{...r,index:r.index-1}:r);
    }));
    $("newMaterial").onclick=()=>{
      modify(()=>cfg.materials.push({name:"자재 "+(cfg.materials.length+1),per_unit:1,stock:cfg.target,cost:100}));
      panel.scrollTop=panel.scrollHeight;
    };
  } else {
    panel.querySelectorAll("[data-receive]").forEach(b=>b.onclick=()=>{
      const i=Number(b.dataset.receive);
      act("receive",{index:i,qty:$("qty"+i).valueAsNumber});
    });
    $("ship").onclick=()=>act("ship",{qty:$("dispatch").valueAsNumber||0});
  }
}

function liveEquipment() {
  const s=plant.stations.find(s=>s.id===selected);
  return `<div class="row top"><h2>${escapeHtml(s.name)}</h2><span class="tag" id="activeState"></span></div>
      <div class="tile"><div class="row">작업 완료 <b id="activeCount"></b></div>
        <div class="row">공정 대기 <b id="activeQueue"></b></div>
        <div class="row">작업 주기 <b>${s.cycle}초</b></div></div>
      <p class="explain">설비별 가동률 · 경과 시간 대비 작업 시간</p>`+
      plant.stations.map((item,i)=>`<div class="lineStatus">
        <div class="row"><strong>${escapeHtml(item.name)}</strong><span id="util${i}"></span></div>
        <div class="bar"><i id="utilBar${i}"></i></div></div>`).join("");
}
function livePanel() {
  if(tab==="equipment"){
    const s=plant.stations.find(s=>s.id===selected);
    put("activeState",states[s.state]);
    put("activeCount",num(s.cycles)+"개");
    put("activeQueue",s.queue+" / "+s.buffer);
    plant.stations.forEach(({utilization},i)=>{
      const pct=utilization+"%";
      if($("util"+i).textContent!==pct){
        $("util"+i).textContent=pct;
        $("utilBar"+i).style.width=pct;
      }
    });
  }
  if(tab==="stock"){
    plant.materials.forEach((m,i)=>{
      put("balance"+i,num(m.stock)+"개");
      put("usage"+i,`입고 ${num(m.received)}개 · 사용 ${num(m.used)}개 · 개당 ${m.per_unit}개 소요`);
      put("need"+i,m.needed?`목표까지 최소 ${num(m.needed)}개 부족`:"");
    });
    put("available",num(plant.finished)+"개");
    if($("ship").disabled!==!plant.finished)$("ship").disabled=!plant.finished;
    if(plant.status==="completed")document.querySelectorAll("[data-receive]").forEach(b=>b.disabled=true);
  }
}
function compare() {
  $("compare").innerHTML=historyRows.length?
    `<table><thead><tr><th>제품</th><th>설비</th><th>양품</th><th>불량</th><th>운반 거리</th><th>소요 시간</th><th>총비용</th><th>손익</th><th>설계</th></tr></thead><tbody>`+
    historyRows.map((row,i)=>`<tr><td>${escapeHtml(row.cfg.name)}</td><td>${row.cfg.stations.length}대</td>
      <td>${num(row.good)}</td><td>${num(row.rejected)}</td><td>${num(row.distance)}칸</td><td>${clock(row.tick)}</td>
      <td>${won(row.total)}</td><td class="${row.profit<0?"negative":""}">${won(row.profit)}</td>
      <td><button data-load="${i}" ${plant&&plant.status!=="completed"?"disabled":""}>불러오기</button></td></tr>`).join("")+
    "</tbody></table>":"<p>첫 실험을 마치면 여기에서 설비 배치에 따른 운반 거리, 시간, 손익을 비교할 수 있습니다.</p>";
  $("compare").querySelectorAll("[data-load]").forEach(b=>b.onclick=async()=>{
    try {
      const ticket=++designRevision, rev=session.rev;
      const config=await valid(historyRows[Number(b.dataset.load)].cfg);
      if(ticket!==designRevision||rev!==session.rev||busy||plant&&plant.status!=="completed")return;
      if(plant && !await act("edit"))return;
      remember();install(config);window.scrollTo(0,0);
    } catch(e){note(e.message,true);}
  });
}
function saveRow() {
  if(historyRows.some(row=>row.id===session.run_id))return;
  const {good,rejected,distance,tick,economics:{total,profit}}=plant;
  historyRows.unshift({id:session.run_id,cfg:clone(cfg),good,rejected,distance,tick,total,profit,
    ...studioView?.totals(plant)});
  historyRows.length=Math.min(8,historyRows.length);
  storage("history",historyRows);
}
const costFields=[["자재비","material","#128c80"],["인건비","labor","#597ccd"],["전력비","energy","#eca148"],["불량 처리비","scrap","#d46752"]];
const instructions=[{message:"설비를 끌어서 이동하거나 공정 순서를 바꿔보세요.",tick:0},
  {message:"제품·원가에서 목표 수량과 불량 확률을 조정할 수 있습니다.",tick:0}];
let lastEvents;
function paintStats() {
  const p=plant||{},e=p.economics||{};
  put("clock",clock(p.tick||0));
  if(!$("good").firstChild){
    $("good").append(document.createTextNode(""),document.createElement("small"));
    $("stack").innerHTML=costFields.map(([,key,color])=>`<div id="bar-${key}" style="background:${color}"></div>`).join("");
    $("costs").innerHTML=costFields.map(([label,key,color])=>`<span><i style="background:${color}"></i>${label}<b id="cost-${key}"></b></span>`).join("");
  }
  const good=num(p.good||0),target="/ "+num(cfg.target)+"개";
  if($("good").firstChild.data!==good)$("good").firstChild.data=good;
  if($("good").lastChild.textContent!==target)$("good").lastChild.textContent=target;
  put("wip",num(p.wip||0)+"개");
  put("ng",num(p.rejected||0)+"개");
  $("ng").classList.toggle("bad",!!p.rejected);
  put("shipped",num(p.shipped||0)+"개");
  put("unit",p.good?won(e.unit_cost):"—");
  put("profit",won(e.profit||0));
  const sign=e.profit<0?"neg":"pos";
  if($("profit").className!==sign)$("profit").className=sign;
  put("sales",won(e.sales||0));
  put("total",won(e.total||0));
  put("energy",(e.kwh||0).toFixed(3)+" kWh");
  put("rate",e.sales?"이익률 "+num(e.margin_pct)+"%":"첫 출하 후 이익률 표시");
  for(const [,key] of costFields){
    const n=e[key]||0,bar=$("bar-"+key);
    if(bar.hidden!==!n)bar.hidden=!n;
    // Relative flex weights keep the proportions without changing every
    // segment's style when just one cost increases.
    if(n&&bar.style.flexGrow!==String(n))bar.style.flexGrow=String(n);
    put("cost-"+key,won(n));
  }
  const events=p.events||instructions;
  if(lastEvents?.length!==events.length||events.some((e,i)=>{
    const prev=lastEvents[i];
    return e.tick!==prev.tick||e.message!==prev.message||e.kind!==prev.kind;
  })){
    $("events").innerHTML=events.map(event=>`<li class="${event.kind||"system"}">${escapeHtml(event.message)}<time>${clock(event.tick)}</time></li>`).join("");
    lastEvents=events;
  }
}
function render(full=false) {
  const editable=!plant,done=plant?.status==="completed",waiting=plant?.status==="waiting";
  const hold=plant?.ops?.hold;
  for(const id of ["ops","planner","replay"])$(id).disabled=false;
  $("ops").querySelector("span").textContent=cfg.ops?"LOT 추적 · 적용 중":"교대 · 정비 · LOT";
  $("persistence").dataset.save=String(session.durable);
  put("persistence",!session.durable?"임시 실행":session.restored?"복원 완료":plant?"저장됨":"자동 저장");
  $("preset").disabled=!editable;
  const match=presets.findIndex(p=>p.product===cfg.product&&p.name===cfg.name);
  $("preset").value=match<0?"custom":String(match);
  $("productName").textContent=cfg.name;
  $("status").textContent=editable?"설계 중":hold?"품질 보류":plant.status==="running"&&!playing?"일시정지":statusLabels[plant.status];
  $("status").className="badge"+(waiting?" wait":editable?"":" run");
  $("undo").disabled=!editable||!undo.length;
  $("straight").disabled=!editable||cfg.stations.length>10;
  $("add").disabled=!editable||cfg.stations.length>=12;
  $("play").textContent=editable?"생산 시작":hold?"보류 판정":waiting?"입고하기":done?"결과 보기":playing?"일시정지":"계속 생산";
  $("play").dataset.action=editable?"start":waiting?"stock":done?"receipt":playing?"pause":"play";
  $("play").disabled=false;
  $("edit").hidden=editable;
  $("skip").hidden=editable||waiting||done;
  $("speed").disabled=waiting||done;
  $("export").disabled=!plant;
  $("files").disabled=!!plant;
  document.querySelectorAll("[data-tab]").forEach(b=>b.setAttribute("aria-pressed",b.dataset.tab===tab));
  if(full||editable) {
    $("route").innerHTML=cfg.stations.map((s,i)=>`<button data-id="${escapeHtml(s.id)}" aria-pressed="${s.id===selected}"><b>${i+1}</b>${escapeHtml(s.name)}</button>`).join("<span>→</span>");
    $("route").querySelectorAll("button").forEach(b=>b.onclick=()=>selectStation(b.dataset.id));
  }
  if(editable){
    put("hint","설비 드래그로 이동 · 빈 곳을 끌어서 화면 이동");
    const path=[{x:-1,y:3},...cfg.stations,{x:10,y:3}];
    const length=path.slice(1).reduce((d,s,i)=>d+Math.hypot(s.x-path[i].x,s.y-path[i].y),0);
    put("distance","편도 "+num(length)+"칸");
  }
  if(full){setupPanel();compare();}
  progress();
}
function updateFloor(){
  floor.update(cfg,plant?{...plant,paused:!playing,speed:Number($("speed").value)}:null,selected,!plant);
}
function progress() {
  if(plant){
    put("hint",`검사 ${plant.inspected}개 · 투입 ${plant.started}개 · 완제품 재고 ${plant.finished}개`);
    put("distance","누적 운반 "+num(plant.distance)+"칸");
    livePanel();
  }
  if(!studioView?.enabled)updateFloor();
  studioView?.update();
  paintStats();
}
function toggle(on){
  playing=on;
  elapsed=0;lastTime=performance.now();
  schedule();
}
async function act(action,fields={}) {
  // A button press can arrive during an automatic advance. Apply it with
  // the returned revision, and never replay a command in a different run.
  const run=session.run_id;
  while(busy){
    if(!await busy||session.run_id!==run)return false;
  }
  if(studioView?.reviewing||studioView?.invalid)return false;
  busy=sendAction(action,fields);
  try{return await busy;}
  finally{busy=null;schedule();}
}
async function sendAction(action,fields) {
  try {
    const before=plant?.status;
    if(action==="advance")fields.compact=true;
    session=await request({action,...fields,rev:session.rev});
    studioView?.changed(session.rev);
    plant=session.plant;
    if(action==="start"){
      cfg=session.config;storage("draft",cfg);
      tab="equipment";toggle(true);
    }
    if(["receive","ops"].includes(action)&&before==="waiting"&&plant.status==="running")toggle(true);
    if(action!=="advance")note("");
    if(!plant||plant.status!=="running") toggle(false);
    const transitioned=before!==plant?.status;
    if(plant?.status==="waiting"&&(transitioned||action==="ops"||action==="receive")){
      if(plant.ops?.hold)note("검사 보류 제품이 있습니다. 보류 판정에서 재작업 또는 폐기를 선택하세요.",true);
      else {tab="stock";note("자재가 부족해 생산이 멈췄습니다. 자재·출하에서 필요한 양을 입고하세요.",true);}
    }
    if(plant?.status==="completed"&&transitioned)saveRow();
    if(!transitioned&&action==="advance")progress();
    else render(true);
    if(plant?.status==="completed"&&(transitioned||action==="publish"))results();
    return true;
  } catch(e){
    toggle(false);note(e.message,true);render(false);
    if(e instanceof TypeError||e instanceof SyntaxError||e.name==="TimeoutError"||e.message.includes("다른 탭"))
      studioView?.stale(e.message.includes("다른 탭")?e.message:undefined);
    return false;
  }
}
// Sleep until the simulation can move a full second, batching ticks at
// higher speeds without reducing simulated time or polling a paused tab.
function schedule(){
  clearTimeout(timer);
  if(!playing||document.hidden||busy||studioView?.reviewing||plant?.status!=="running")return;
  const delay=Math.max(window.labPower?.eco?250:105,(1-elapsed)*1000/Number($("speed").value));
  timer=setTimeout(pulse,Math.max(1,Math.ceil(lastTime+delay-performance.now())));
}
function pulse(){
  if(!playing||document.hidden||busy||studioView?.reviewing||plant?.status!=="running")return;
  const now=performance.now();
  elapsed+=Math.min(1250,now-lastTime)*Number($("speed").value)/1000;
  lastTime=now;
  if(elapsed>=1){
    const seconds=Math.min(3600,Math.floor(elapsed));
    elapsed-=seconds;
    act("advance",{seconds});
  }else schedule();
}
function resetClock(){
  lastTime=performance.now();
  schedule();
}
document.addEventListener("visibilitychange",resetClock);
$("speed").onchange=resetClock;
window.labPower?.onChange(schedule);
$("play").onclick=()=>{
  if(studioView?.reviewing||studioView?.invalid)return;
  if(!plant)return act("start",{config:cfg});
  if(plant.status==="completed")return results();
  if(plant.ops?.hold)return $("ops").click();
  if(plant.status==="waiting"){
    tab="stock";render(true);$("panel").scrollIntoView({block:"center"});return;
  }
  toggle(!playing);render();
};
$("skip").onclick=()=>act("advance",{seconds:3600});
$("edit").onclick=()=>{
  toggle(false);render();
  if(plant.status==="completed")return act("edit");
  modal("설계로 돌아갈까요?","<p>진행 중인 수량과 입출고 기록은 사라집니다. 설비 배치와 시작 조건은 그대로 남습니다.</p><button class='btn green' id='cancelRun'>실험 종료</button>");
  $("cancelRun").onclick=()=>{$("modal").close();act("edit");};
};
function exportResult(){
  download("factory-result-"+session.run_id.slice(0,8),{run_id:session.run_id,config:cfg,plant,receipt:session.receipt});
}
$("export").onclick=exportResult;
function fieldComparison() {
  // Rounded P10/P50/P90 from industrial/signals.json, applied once to the whole line.
  const stops=[["하위 10% 경계",60],["중앙값",90],["상위 10% 경계",390]];
  const rows=stops.map(([label,seconds])=>{
    const labor=Math.round(((plant.ops?.paid_time??plant.tick)+seconds)*cfg.labor_per_hour/3600);
    return `<tr><td>${label}</td><td>${seconds}초</td><td>${clock(plant.tick+seconds)}</td><td>${won(labor-plant.economics.labor)}</td></tr>`;
  });
  return `<details id="fieldCheck"><summary>실측 시간 비교 · 라인 정지 영향</summary>
    <p>모의 시작부터 마지막 양품 출하까지 <b>${num(plant.tick)}초</b>입니다. ${plant.ops?`이 중 근무 중의 자재 대기는 ${num(plant.ops.stock_wait)}초입니다. 휴무 시간은 대기에서 제외합니다.`:"자재 부족으로 멈춘 동안은 포함되지 않습니다."}</p>
    <label class="row" for="actualTime">같은 주문의 실측 시간(초)
      <input type="number" id="actualTime" min="0.001" step="any" inputmode="decimal" autocomplete="off" placeholder="초 단위 입력"></label>
    <output id="timeRatio" for="actualTime" aria-live="polite"></output>
    ${plant.ops?`<label class="row" for="actualWait">실측 자재 대기(초)
      <input type="number" id="actualWait" min="0" step="any" inputmode="decimal" autocomplete="off" placeholder="선택"></label>
      <output id="waitRatio" for="actualTime actualWait" aria-live="polite"></output>`:""}
    <p>입력값은 이 창에서만 계산합니다. 저장하거나 전송하지 않습니다.</p>
    <b>생산 중 라인 전체가 한 번 멈춘다면?</b>
    <div class="stopTable"><table><thead><tr><th>정지 길이</th><th>정지</th><th>출하까지</th><th>추가 인건비</th></tr></thead>
    <tbody>${rows.join("")}</tbody></table></div>
    <p>공개 <a href="https://zenodo.org/records/18146866" target="_blank" rel="noreferrer">병입 라인 정지 1,388건</a>에서 초 단위로 반올림한 예시입니다. 작업 인력이 대기하고 재가동 비용은 없다고 가정합니다. 실험 결과와 MES 기록에는 반영하지 않습니다.</p>
    <small>David, Monson &amp; Soares Junior (2026) · CC BY 4.0</small></details>`;
}
function showRatio() {
  const input=$("actualTime"), measured=input.valueAsNumber;
  let text="";
  if(!input.validity.valid||measured<=0)text="0보다 큰 실측 시간을 입력하세요.";
  else if(Number.isFinite(measured)){
    const ratio=plant.tick/measured;
    const difference=Math.round(Math.abs(ratio-1)*10000)/100;
    const direction=ratio===1?"같음":(difference?num(difference)+"%":"0.01% 미만")+(ratio>1?" 더 김":" 더 짧음");
    text="모의 ÷ 실측 "+(ratio<.005?"0.005 미만":num(ratio))+" · 모의 시간이 "+direction;
  }
  $("timeRatio").textContent=text;
  const wait=$("actualWait");
  if(!wait)return;
  let detail="";
  if(!wait.validity.valid||wait.valueAsNumber>measured)detail="대기는 0초부터 전체 실측 시간까지 입력하세요.";
  else if(Number.isFinite(wait.valueAsNumber)){
    if(input.validity.valid&&measured>0){
      const sim=plant.ops.stock_wait/plant.tick*100, actual=wait.valueAsNumber/measured*100;
      detail=`자재 대기 비중　모의 ${num(sim)}% · 실측 ${num(actual)}% · 차이 ${num(sim-actual)}%p`;
    }else detail="전체 실측 시간을 먼저 입력하세요.";
  }
  $("waitRatio").textContent=detail;
}
$("modal").addEventListener("close",()=>{
  // Drop trace tables, images and handlers that retain the full lot report.
  if(!$("modal").open)$("content").replaceChildren();
});
function results() {
  const e=plant.economics,r=session.receipt;
  const signature=c=>JSON.stringify({...c,stations:c.stations.map(({x,y,facing,...s})=>s)});
  const previous=historyRows.find(row=>row.id!==session.run_id&&row.cfg.stations.length===cfg.stations.length&&signature(cfg)===signature(row.cfg));
  const delta=n=>(n>0?"+":"")+num(n);
  const comparison=previous?`<p>같은 생산 조건의 직전 실험 대비<br>시간 <b>${delta(plant.tick-previous.tick)}초</b> · 운반 <b>${delta(plant.distance-previous.distance)}칸</b> · 손익 <b>${delta(e.profit-previous.profit)}원</b></p>`:"";
  const rows=[["총투입 / 불량",plant.started+"개 / "+plant.rejected+"개"],["양품 출하",plant.shipped+"개"],
    ["시간 / 이송 거리",clock(plant.tick)+" / "+num(plant.distance)+"칸"],["매출 / 비용",won(e.sales)+" / "+won(e.total)]];
  modal("출하 완료 · "+cfg.name,rows.map(([k,v])=>`<div class="row">${k}<b>${v}</b></div>`).join("")+
    `<div class="summary">실험 손익 <b>${won(e.profit)}</b></div>`+comparison+(studioView?.comparison(previous)||"")+fieldComparison()+
    (r?`<p>MES 저장 확인 · 양품 ${r.good}개, 불량 ${r.rejected}개</p><code>${r.work_order_no}</code>`+
      (r.trace?`<p>자재 LOT ${r.trace.lots}건 · 출하 LOT ${r.trace.shipments}건 · 공정 ${r.trace.stations}개 저장</p>`:""):
    session.mes?"<p>원하면 이 실험의 품목과 최종 실적을 로컬 MES에 한 번만 기록할 수 있습니다.</p><button class='btn green' id='publish'>MES에 실적 저장</button>":
    "<p>독립 실행 모드입니다. 이 결과는 로컬 실험으로만 남습니다.</p>")+
    (plant.ops?"<button class='btn' id='showTrace'>"+(cfg.ops.camera?"검사 사진과 LOT 보기":"LOT 추적")+"</button>":"")+
    "<button class='btn' id='download'>실험 결과 저장</button><button class='btn' id='back'>배치 바꿔 다시 실험</button>");
  if($("showTrace"))$("showTrace").onclick=()=>window.labOps.trace($("showTrace"));
  $("actualTime").oninput=showRatio;
  if($("actualWait"))$("actualWait").oninput=showRatio;
  if($("publish"))$("publish").onclick=async()=>{
    $("publish").disabled=true;
    if(!await act("publish"))$("modal").close();
  };
  $("download").onclick=exportResult;
  $("back").onclick=()=>{$("modal").close();act("edit");};
}

$("files").onclick=()=>{
  if(!cfg||busy||plant)return;
  modal("설계 파일","<p>최근 편집 내용은 현재 브라우저에 자동 저장됩니다. 다른 기기에서 이어서 작업하려면 설계 파일을 저장하세요.</p>"+
    "<button class='btn green' id='saveFile'>설계 JSON 저장</button><button class='btn' id='loadFile'>설계 또는 결과 파일 열기</button>"+
    "<button class='btn' id='restore'>선택한 제품의 기본 설계 복원</button>");
  $("saveFile").onclick=async()=>{
    const button=$("saveFile");
    try{
      const design=await valid(cfg);
      if(button.isConnected&&$("modal").open){download("factory-"+design.product,design);$("modal").close();}
    }catch(e){if(button.isConnected&&$("modal").open){$("modal").close();note(e.message,true);}}
  };
  $("loadFile").onclick=()=>$("import").click();
  $("restore").onclick=()=>{
    $("modal").close();remember();install(presets.find(p=>p.product===cfg.product&&p.name===cfg.name)||presets.find(p=>p.product===cfg.product)||presets[0]);
  };
};
$("import").onchange=async e=>{
  const file=e.target.files[0]; if(!file)return;
  e.target.value="";$("modal").close();
  const ticket=++designRevision, rev=session.rev;
  try{
    if(file.size>200000)throw new Error("200 KB 이하의 설계 파일을 선택하세요.");
    const data=JSON.parse(await file.text());
    const config=await valid(data?.config||data);
    if(ticket!==designRevision||rev!==session.rev||busy||plant)return;
    remember();install(config);note("설계를 불러왔습니다.");
  }catch(err){if(ticket===designRevision&&!plant)note(err.message,true);}
};

$("study").onclick=async()=>{
  try{
    const data=await (await fetch("/api/industrial")).json();
    if(!data.models)throw new Error("산업 이미지 평가 결과가 없습니다.");
    function table(set){
      const cells=[["기존 와셔용",set.models.washer],["정류자용",set.models.surface]];
      return "<table><thead><tr><th>모델</th><th>검출</th><th>누락</th><th>오탐</th><th>재현율</th></tr></thead><tbody>"+
        cells.map(([name,m])=>`<tr><td>${name}</td><td>${m.tp}</td><td>${m.fn}</td><td>${m.fp}</td><td>${num(m.recall*100)}%</td></tr>`).join("")+"</tbody></table>";
    }
    window.showStudies(data,
      `<p>실제 정류자 ${data.items}개를 여러 방향에서 촬영한 사진 ${data.images}장 중 ${data.positive}장에 결함이 보입니다. 같은 부품의 사진이 학습과 평가에 섞이지 않도록 부품별로 5회 교차 검증했습니다.</p>`+
      table(data)+
      "<p><b>모델 설계 중 살펴본 부품 10개를 제외한 집계</b><br>나머지 319장의 교차 검증 예측 중 결함이 보이는 사진은 42장입니다.</p>"+
      table(data.unseen_at_design)+
      "<p>판정 단위는 사진 한 장입니다. 이 평가는 실제 와셔 생산라인의 성능을 입증하지 않습니다. 공장 설계에서는 설정한 확률로 불량을 만들고, 합성 카메라를 켜면 와셔 사진을 판정합니다.</p>"+
      '<p><a href="https://www.vicos.si/resources/kolektorsdd/" target="_blank" rel="noreferrer">ViCoS · KolektorSDD</a>　CC BY-NC-SA 4.0</p>');
  }catch(e){note(e.message,true);}
};

async function init() {
  const workspace=document.querySelector(".workspace");
  workspace.inert=true;
  try{
    session=await request();
    presets=session.presets;
    $("preset").innerHTML=presets.map((p,i)=>`<option value="${i}">${escapeHtml(p.name)}</option>`).join("")+
      '<option disabled value="custom">사용자 설계</option>';
    const rows=storage("history");
    if(Array.isArray(rows))historyRows=rows.filter(r=>r&&typeof r.cfg?.name==="string"&&Array.isArray(r.cfg.stations)&&Number.isFinite(r.tick)).slice(0,8);
    plant=session.plant;
    let config=session.config;
    if(!config&&location.hash==="#recheck"){
      config=clone(presets.find(p=>p.ops?.camera)||presets[0]);
      note("생산 시작 → 빠른 진행으로 7번 와셔를 확인하세요. 보류 판정에서 재작업 또는 폐기를 선택할 수 있습니다.");
    }
    if(!config&&location.hash==="#delay"){
      config=clone(presets.find(p=>p.ops?.receipts?.length)||presets[1]);
      note("하우징이 71초에 소진되고 1시간 뒤에 입고됩니다. 생산 시작 → 빠른 진행 두 번으로 출하 시각을 확인하세요.");
    }
    if(!config&&location.hash==="#parallel"){
      config=clone(presets.find(p=>p.ops?.parallel?.s3===3)||presets[1]);
      note("볼트 체결 설비 3대가 나눠 처리하고 투입 순서대로 합류합니다. 현장 운영에서 대수를 바꿔 보세요.");
    }
    if(!config) {
      const draft=storage("draft");
      try{config=draft?await valid(draft):clone(presets[0]);}
      catch{config=clone(presets[0]);note("저장된 설계가 유효하지 않아 첫 예제를 열었습니다.",true);}
    }
    if(plant?.status==="waiting")tab="stock";
    cfg=config;selected=cfg.stations[0].id;
    studioView=window.createStudioTwin?.();
    if(plant?.status==="completed")saveRow();
    if(session.restored&&plant?.status!=="completed")note("마지막 저장 지점에서 복원했습니다. 수량을 확인한 뒤 생산을 이어 가세요.");
    render(true);
    workspace.inert=false;
    if(location.hash==="#study")$("study").click();
  }catch(e){note(e.message,true);}
}
init();
