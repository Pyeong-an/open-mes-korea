"use strict";

// Each dialog takes a stable snapshot. Only explicit actions mutate the plant.
(() => {
  const text=escapeHtml;
  const qualityLabels={scrap:"바로 폐기",rework:"자동 재작업",hold:"판정 보류"};
  const trafficLabels={dedicated:"전용 이송차",crossing:"교차로 통제",shared:"공용 이송차 1대"};
  const defaults={shift:28800,rest:0,paid:true,quality:"scrap",rework_time:20,rework_cost:0,
    success_pct:80,transport:"dedicated",pm_every:0,pm_time:30,warehouse:0,pickup:0,receipts:[],stops:[]};

  function field(label,id,value,min,max){
    return `<label>${label}<input type="number" id="${id}" value="${value}" min="${min}" max="${max}" step="1" required></label>`;
  }
  function select(label,id,options,current){
    const rows=Object.entries(options).map(([k,v])=>
      `<option value="${text(k)}"${k===String(current)?" selected":""}>${text(v)}</option>`);
    return `<label>${label}<select id="${id}">${rows.join("")}</select></label>`;
  }
  const value=id=>$(id).valueAsNumber;
  const button=(id,label,primary=false)=>`<button type="button" id="${id}" class="btn${primary?" green":""}">${label}</button>`;
  const fail=error=>{
    const target=$("opsError");
    if(!target)return;
    target.textContent=error.message||error;
    target.hidden=false;
    target.scrollIntoView({block:"nearest"});
  };
  const title=(n,caption)=>`<h3><span>${n}</span>${caption}</h3>`;
  const grid=html=>`<div class="opGrid">${html}</div>`;
  const names=list=>Object.fromEntries(list.map((item,i)=>[i,item.name]));
  const details=(caption,html,open=false)=>`<details ${open?"open":""}><summary>${caption}</summary>${html}</details>`;
  const errorBox='<div id="opsError" role="alert" hidden></div>';
  function dialog(caption,html) {
    modal(caption,`<section id="opsPanel">${html}</section>`);
    $("modal").scrollTop=0;
  }

  function machineList(edit=false){
    return cfg.stations.flatMap((s,i)=>{
      const configured=cfg.ops?.parallel?.[s.id];
      const count=edit?Number($("opSize"+i).value):Number.isInteger(configured)?configured:1;
      return Array.from({length:count},(_,n)=>({
        key:i+"."+(n+1),name:s.name+(count>1?" "+(n+1)+"호기":"")
      }));
    });
  }
  function stopOptions(selected){
    const options=machineList(true);
    const invalid=selected&&!options.some(o=>o.key===selected);
    return (invalid?'<option value="" selected disabled>다시 선택</option>':"")+
      options.map(o=>`<option value="${o.key}"${selected===o.key?" selected":""}>${text(o.name)}</option>`).join("");
  }
  function reservation(stop,line={}){
    const box=document.createElement("div");
    box.className="opBooking";
    const index=stop?cfg.stations.findIndex(s=>s.id===line.id):line.index;
    const options=stop?stopOptions(line.id?index+"."+(line.lane||1):null):cfg.materials.map((s,i)=>
      `<option value="${i}"${index===i?" selected":""}>${text(s.name)}</option>`).join("");
    box.innerHTML=`<label>${stop?"설비":"자재"}<select required>${options}</select></label>
      <label>시각(초)<input type="number" required min="${stop?0:1}" max="31536000" value="${line.at??30}"></label>
      <label>${stop?"수리(초)":"수량"}<input type="number" required min="1" max="${stop?86400:100000000}" value="${stop?(line.duration??60):(line.qty??25)}"></label>
      <button type="button" aria-label="${stop?"정지":"입고"} 예약 삭제">×</button>`;
    box.querySelector("button").onclick=()=>box.remove();
    const container=$(stop?"opStops":"opReceipts");
    if(container.childElementCount>=32)return fail("종류별 예약은 32건까지 가능합니다.");
    container.append(box);
    return box;
  }
  function reservations(stop){
    return [...$(stop?"opStops":"opReceipts").children].map(el=>{
      const [index,lane]=el.querySelector("select").value.split(".").map(Number);
      const [at,amount]=[...el.querySelectorAll("input")].map(node=>Number(node.value));
      return stop?{at,id:cfg.stations[index].id,lane,duration:amount}:{at,index,qty:amount};
    });
  }
  function configure() {
    const c={...defaults,...cfg.ops};
    const capacity=cfg.stations.map((s,i)=>select(text(s.name)+" · "+num(s.cycle)+"초","opSize"+i,
      {1:"1대",2:"2대 병렬",3:"3대 병렬",4:"4대 병렬"},c.parallel?.[s.id]||1)).join("");
    const repair=grid(field("예방정비 주기(개)","opPm",c.pm_every,0,10000)+field("정비 시간(초)","opPmTime",c.pm_time,1,86400));
    const shift=grid(field("연속 근무(초)","opShift",c.shift,1,86400)+field("휴무(초)","opRest",c.rest,0,604800));
    const quality=grid(field("재작업(초)","opRework",c.rework_time,1,3600)+field("재검사 통과율(%)","opPct",c.success_pct,0,100)+
      field("건당 비용(원)","opCost",c.rework_cost,0,10000000));
    dialog("생산 운영 설정",`<form id="opForm">
      <div class="opBanner"><b>${text(cfg.name)} · 목표 ${num(cfg.target)}개</b>
      <span>적용하면 자재 입고부터 완제품 출하까지 LOT별 이력을 기록합니다.</span></div>
      ${title("01","품질과 물류")}
      ${grid(select("첫 검사 불합격","opQuality",qualityLabels,c.quality)+select("운반 방식","opTransport",trafficLabels,c.transport))}
      <div id="opPolicy"></div>
      ${cfg.product==="washer"?`<label class="opCheck"><input type="checkbox" id="opCamera"${c.camera?" checked":""}>합성 와셔 사진으로 판정</label>
      <p>검사 설비가 있는 주문 100개까지 지원합니다. 불량 확률로 사진에 균열을 만들고, 모델이 사진만 보고 판정합니다. LOT 추적에서 사진과 설비 신호를 확인하세요.</p>`:""}
      <div id="opReworkBlock">${quality}<p>검사대에서 재작업한 뒤 같은 부품을 한 번 더 검사합니다. 다시 실패하면 폐기합니다.</p></div>
      ${grid(field("완제품 창고 용량(개)","opWarehouse",c.warehouse,0,10000)+field("출하 주기(초)","opPickup",c.pickup,0,86400))}
      <p>용량 0은 무제한입니다. 창고가 차면 마지막 공정의 이송이 막힙니다. 주기마다 재고 전량을 출하하며 주기 0은 목표 달성 즉시 출하합니다.</p>
      ${title("02","공정별 설비 수")}
      <div class="opCapacity">${capacity}</div>
      <p>각 공정의 대기열에서 빈 설비로 하나씩 나눠 보냅니다. 앞선 부품이 작업을 마치면 투입 순서대로 한 이송차에 합류합니다. 설비별 작업 시간과 전력은 설계값을 따릅니다.</p>
      ${title("03","근무와 정비")}
      ${shift}
      <label class="opCheck"><input id="opPaid" type="checkbox"${c.paid?" checked":""}>근무 중 자재 부족으로 멈춘 시간에도 급여 지급</label>
      ${repair}
      <p>휴무 0초는 연속 가동입니다. 주기 0개는 예방정비를 끕니다. 정비 담당자 한 명이 요청 순서대로 근무 시간에만 작업합니다.</p>
      ${title("04","예정된 입고와 고장")}
      <p>생산 시작 후 경과한 초를 입력하세요. 교대·휴무 중에도 자재는 입고됩니다.</p>
      <div id="opReceipts"></div>${button("opAddReceipt","＋ 입고 예약")}
      <div id="opStops"></div>${button("opAddStop","＋ 설비 정지 예약")}
      ${errorBox}
      <div class="opButtons">${cfg.ops?button("opDisable","설정 해제"):""}<button class="btn green" id="opApply">운영 설정 적용</button></div>
      </form>`);
    for(const row of c.receipts)reservation(false,row);
    for(const row of c.stops)reservation(true,row);
    for(const node of document.querySelectorAll(".opCapacity select")){
      node.onchange=()=>{
        for(const choice of $("opStops").querySelectorAll("select")){
          choice.innerHTML=stopOptions(choice.value||"invalid");
        }
      };
    }
    $("opAddReceipt").onclick=()=>reservation(false)?.querySelector("select").focus();
    $("opAddStop").onclick=()=>reservation(true)?.querySelector("select").focus();
    const refresh=()=>{
      const quality=$("opQuality").value;
      $("opReworkBlock").hidden=quality==="scrap";
      for(const input of $("opReworkBlock").querySelectorAll("input")){
        if(quality==="scrap"&&!input.validity.valid)input.value=input.defaultValue;
        input.disabled=quality==="scrap";
      }
      const rejected={hold:"판정까지 시계를 멈추고 재작업 또는 폐기를 선택합니다.",scrap:"폐기한 수량만큼 새로 투입합니다.",rework:"처음 불합격한 부품을 모두 재작업합니다."};
      const traffic={dedicated:"구간별 차가 서로 독립적으로 움직입니다.",crossing:"경로가 겹치거나 교차하면 먼저 진입한 차가 돌아올 때까지 기다립니다.",shared:"차 한 대가 이전 위치에서 다음 수거 장소까지 빈 차로 이동합니다."};
      $("opPolicy").textContent=rejected[quality]+" "+traffic[$("opTransport").value];
    };
    $("opQuality").onchange=$("opTransport").onchange=refresh;
    refresh();
    if($("opDisable"))$("opDisable").onclick=()=>{
      modify(()=>{delete cfg.ops;});
      $("modal").close();
      note("기본 운반과 검사 방식으로 돌아왔습니다.");
    };
    $("opForm").onsubmit=async event=>{
      event.preventDefault();
      const ops={shift:value("opShift"),rest:value("opRest"),paid:$("opPaid").checked,
        parallel:Object.fromEntries(cfg.stations.map((s,i)=>[s.id,Number($("opSize"+i).value)])),
        warehouse:value("opWarehouse"),pickup:value("opPickup"),
        camera:!!$("opCamera")?.checked,
        quality:$("opQuality").value,transport:$("opTransport").value,
        rework_time:value("opRework"),rework_cost:value("opCost"),success_pct:value("opPct"),
        pm_every:value("opPm"),pm_time:value("opPmTime"),
        receipts:reservations(false),stops:reservations(true)};
      $("opApply").disabled=true;
      try{
        const checked=await valid({...cfg,ops});
        if(!event.target.isConnected||!$("modal").open)return;
        modify(()=>{cfg.ops=checked.ops;});
        $("modal").close();
        note("운영 설정 적용 · "+qualityLabels[ops.quality]+" · "+trafficLabels[ops.transport]+" · LOT 추적");
      }catch(error){
        if(event.target.isConnected){
          $("opApply").disabled=false;
          fail(error);
        }
      }
    };
  }

  function facts(list){
    return `<div class="opFacts">${list.map(([label,val])=>`<div><span>${label}</span><b>${val}</b></div>`).join("")}</div>`;
  }
  function rows(headers,list){
    return `<div class="opTable"><table><thead><tr>${headers.map(x=>`<th>${x}</th>`).join("")}</tr></thead>
      <tbody>${list.map(values=>`<tr>${values.map(x=>`<td>${text(String(x))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  const serial=x=>x?"#"+x:"—";
  const span=row=>row.first===row.last?serial(row.first):serial(row.first)+"~"+serial(row.last);
  function cameraView({camera,lots,shipments,stations,scrap}){
    if(!camera?.inspections.length)return;
    const root=$("opCameraView"), list=camera.inspections;
    const options=list.map((p,i)=>[i,serial(p.serial)+(p.recheck?" 재검사":"")+" · "+(p.rejected?"불합격":"통과")]);
    const first=list.findIndex(p=>p.rejected);
    root.innerHTML=`<h3>합성 비전 검사 · ${list.length}회</h3>
      <p>재검사 포함 오탐 ${camera.false_positive}회 · 균열 누락 ${camera.missed}회</p>
      ${select("검사 기록","opInspect",Object.fromEntries(options),first<0?list.length-1:first)}
      <div id="opInspection"></div>`;
    const choose=$("opInspect");
    const name=p=>(stations.find(s=>s.id===p.station)?.name||p.station)+(p.lane?" "+p.lane+"호기":"");
    async function inspect(){
      const index=Number(choose.value), p=list[index], n=p.serial;
      const input=lots.filter(l=>l.first&&l.first<=n&&l.last>=n);
      const out=scrap.includes(n)?"폐기":shipments.find(s=>s.first<=n&&s.last>=n)?.id||"미출하";
      const signals=camera.samples.filter(s=>s.serial===n);
      $("opInspection").innerHTML=`<div class="opExam">
        <img id="opPhoto" width="96" height="96" alt="${serial(n)} 합성 와셔 사진">
        <p>${text(name(p))} · ${clock(p.tick)}<br>
        생성 조건　${p.cracked?"균열 있음":"균열 없음"}<br>
        모델 판정　${p.rejected?"불합격":"통과"} · ${p.score}점<br>
        ${input.map(l=>l.id).join(" / ")} → ${out}</p></div>`+
        (signals.length?rows(["완료 시각","설비","°C","mm/s","dBA","kW","이상 점수"],
        signals.map(s=>[clock(s.tick),name(s),s.temp,s.vibration,s.noise,s.power,s.score]))+
        "<p>같은 부품이 공급·프레스·포장 공정을 마칠 때의 합성 센서 표본입니다.</p>":"");
      const photo=$("opPhoto");
      try{
        const result=await request({action:"image",rev:session.rev,index});
        if(photo.isConnected)photo.src=result.image;
      }catch(e){if(photo.isConnected)photo.alt=e.message;}
    }
    choose.onchange=inspect;
    inspect();
  }
  async function trace(owner){
    owner.disabled=true;
    try{
      const report=(await request({action:"trace",rev:session.rev})).trace;
      if(!owner.isConnected||!$("modal").open)return;
      const {lots,shipments,stations,scrap,reworked}=report;
      dialog("LOT 추적",`<div class="opBanner"><b>${text(cfg.name)} · ${num(plant.shipped)}개 출하</b>
       <span>자재와 출하 번호는 이 실험에만 적용됩니다. 출하 번호의 투입 순번에서 폐기한 부품은 제외됩니다.</span></div>
       ${lots.length?select("자재 LOT 또는 출하 LOT 선택","opLot",Object.fromEntries(
          [...lots,...shipments].map(l=>[l.id,l.name?l.id+" · "+l.name:l.id+" · 출하 "+num(l.qty)+"개"])),lots[0].id):"<p>입고 기록이 없습니다.</p>"}
       <div id="opMapping"></div>
       <div id="opCameraView"></div>${errorBox}
       ${details("공정별 실적",rows(["공정","처리","합격","재작업","폐기"],stations.map(s=>[s.name,s.processed,s.good,s.rework,s.scrap]))+
         "<p>고유 부품 수 기준입니다. 합격 수에 재검사를 통과한 제품도 포함됩니다.</p>",true)}
       ${details("부품별 처리 이력",`<p>재작업　${reworked.map(serial).join(", ")||"없음"}</p><p>폐기　${scrap.map(serial).join(", ")||"없음"}</p>`)}
       <div class="opButtons">${button("opBack","운영 현황") + button("opTraceFile","이력 JSON 저장",true)}</div>`);
      cameraView(report);
      const inputLookup=new Map(lots.map(l=>[l.id,l]));
      function navigate(){
        const id=$("opLot").value;
        const lot=inputLookup.get(id);
        if(lot){
          const children=shipments.map(s=>[s,s.inputs.find(input=>input.id===id)]).filter(([,i])=>i);
          $("opMapping").innerHTML=facts([["입고",num(lot.qty)],["투입",num(lot.used)],["잔량",num(lot.remaining)]])+
            `<p>${clock(lot.received_at)} 입고 · 투입 순번 ${span(lot)} · 제품당 ${lot.per_unit}개</p>`+
            (children.length?rows(["출하 LOT","부품 순번","연결 자재 수"],children.map(([s,input])=>[s.id,span(s),input.qty])):"<p>연결된 출하품이 없습니다.</p>");
        }else{
          const lot=shipments.find(item=>item.id===id);
          $("opMapping").innerHTML=`<p>${clock(lot.tick)} 출하 · ${num(lot.qty)}개 · 투입 순번 ${span(lot)}</p>`+
            rows(["자재 LOT","자재","사용량"],lot.inputs.map(input=>[input.id,inputLookup.get(input.id).name,input.qty]));
        }
      }
      if($("opLot")){
        $("opLot").onchange=navigate;
        navigate();
      }
      $("opTraceFile").onclick=()=>download("lots-"+session.run_id.slice(0,8),{run_id:session.run_id,...report});
      $("opBack").onclick=live;
    }catch(error){
      if(!owner.isConnected||!$("modal").open)return;
      owner.disabled=false;
      if($("opsError"))fail(error);else { $("modal").close();note(error.message,true); }
    }
  }

  function lanes(stations){
    const states={busy:"가동",blocked:"합류 대기",idle:"투입 대기",done:"완료",rework:"재작업",
      hold:"판정 보류",off:"휴무",down:"정비 중"};
    return stations.filter(s=>s.lanes).map(s=>{
      const cards=s.lanes.map(l=>{
        const pct=Math.round(100*l.progress);
        return `<div class="opLane" data-state="${l.state}">
          <b>${l.lane}호기 · ${l.serial?serial(l.serial):states[l.state]}</b>
          <progress max="100" value="${pct}" aria-label="${l.lane}호기 작업 진도"></progress>
          <span>${l.serial?states[l.state]+" · 작업 "+pct+"%":num(l.cycles)+"개 처리"}</span>
          <span>가동률 ${l.utilization}%</span></div>`;
      });
      return `<section class="opCell"><h3>${text(s.name)} · 병렬 ${cards.length}대</h3>
        <div class="opLanes">${cards.join("")}</div>
        <p>${s.merge.length?"합류 순서　"+s.merge.map(serial).join(" → "):"합류 대기 부품 없음"} · 투입 대기 ${s.queue}개</p></section>`;
    }).join("");
  }
  function live(){
    const p=plant,o=p.ops,c=cfg.ops;
    if(!o){
      dialog("기본 방식으로 생산 중","<p>다음 실험에서는 설계 화면에서 운영 설정을 먼저 적용하세요. 근무와 정비, 검사 보류, 입고 예약, 운반과 LOT 추적을 함께 사용할 수 있습니다.</p>");
      return;
    }
    const complete=p.status==="completed";
    const quality=o.hold?`<div class="opHold"><b>#${o.hold} · 첫 검사 불합격</b>
      ${c.camera?`<div class="opExam"><img id="opHoldPhoto" width="96" height="96" alt="보류한 와셔">
      <p>외관 검사에서 균열을 감지했습니다. 빨간 테두리가 모델의 의심 부위입니다.</p></div>`:""}
      <p>재작업 시간 ${num(c.rework_time)}초 · 비용 ${won(c.rework_cost)}<br>재검사에서 다시 실패하면 폐기합니다. 폐기한 수량만큼 새 부품을 투입합니다.</p>
      <div class="opButtons">${button("opReworkNow","재작업 후 재검사",true)+button("opDiscard","폐기")}</div></div>`:"";
    const pending=o.repairs.map(r=>[cfg.stations[r.index].name+(r.lane?" "+r.lane+"호기":""),r.preventive?"예방":"수리",r.seconds+"초"]);
    const station=rows(["설비","처리","정지","정지 중 대기"],p.stations.flatMap((s,i)=>
      s.lanes?s.lanes.map(l=>[s.name+" "+l.lane+"호기",l.cycles+"개",l.down+"초",l.queued+"초"]):
      [[s.name,s.cycles+"개",o.down[i]+"초",o.queued[i]+"초"]]));
    const machines=Object.fromEntries(machineList().map(m=>[m.key,m.name]));
    const repairs=(pending.length?rows(["배정 순서","종류","남은 시간"],pending):"")+
       station+"<p>정지 시간에는 정비 대기가 포함됩니다. 휴무 시간은 제외합니다.</p>"+
       (complete?"":grid(select("정지할 설비","opMachine",machines,Math.max(0,cfg.stations.findIndex(s=>s.id===selected))+".1")+
          field("수리(초)","opDuration",30,1,86400))+button("opRepair","지금 고장 모의"));
    const pendingReceipts=o.receipts.map(r=>[cfg.materials[r.index].name,clock(r.at),r.qty]);
    const receipts=(pendingReceipts.length?rows(["자재","입고 시각","수량"],pendingReceipts):"")+
      (complete?"":select("입고할 자재","opMaterial",names(cfg.materials),Math.max(0,p.materials.findIndex(m=>m.needed)))+
        grid(field("입고 수량","opQty",25,1,100000000)+field("몇 초 뒤 입고","opDelay",60,1,31536000))+
        button("opPlan","입고 예약")+
        (p.status==="waiting"&&!o.hold?grid(field("대기 시간(초)","opWait",3600,1,86400)+button("opWaitNow","시간만 추가")):""));
    const status=complete?"출하 완료":o.hold?"품질 보류":o.off?"휴무":o.starved?"입고 대기":"생산 일시정지";
    dialog("생산 운영 현황",`<div class="opBanner"><b>${status} · ${clock(p.tick)}</b>
      <span>${qualityLabels[c.quality]} · ${trafficLabels[c.transport]} · ${num(o.trips)}회 배차</span></div>
      ${quality}${errorBox}
      ${facts([["근무",clock(o.on_time)],["휴무",clock(o.off_time)],["유급",clock(o.paid_time)],
        ["입고 대기",num(o.stock_wait)+"초"],["고장 / 예방",o.failures+" / "+o.preventive],["정비 작업",num(o.technician)+"초"]])}
      <p>첫 불합격 ${num(o.failed)}개 · 재작업 ${num(o.reworked)}개 · 재검사 통과 ${num(o.saved)}개 · 폐기 ${num(p.rejected)}개</p>
      <p>첫 검사 통과율 ${o.first_yield==null?"—":o.first_yield+"%"} · 입고·폐기가 끝난 부품의 양품률 ${o.final_yield==null?"—":o.final_yield+"%"} · 재작업 비용 ${won(o.rework_cost)}</p>
      <p>완제품 ${num(p.finished)}개 / ${c.warehouse?num(c.warehouse)+"개":"무제한"} · 창고가 가득 찬 시간 ${num(o.full_time)}초 · ${c.pickup?num(c.pickup)+"초마다 출하":"목표 달성 시 출하"}</p>
      ${button("opTrace",`LOT 추적 · 자재 ${o.lot_count}건 / 출하 ${o.shipment_count}건`,true)}
      ${lanes(p.stations)}
      ${details("정비와 설비별 정지",repairs,Boolean(!o.hold&&!o.starved))}
      ${!complete||pendingReceipts.length?details("자재 입고와 대기",receipts,Boolean(o.starved)):""}
      ${p.status==="running"?'<p>이 창을 열면 생산을 잠시 멈춥니다. 닫은 뒤 계속 생산을 누르세요.</p>':""}`);
    if($("opHoldPhoto")){
      const photo=$("opHoldPhoto");
      request({action:"image",index:o.camera_count-1,rev:session.rev})
        .then(result=>{if(photo.isConnected)photo.src=result.image;})
        .catch(e=>{if(photo.isConnected)photo.alt=e.message;});
    }
    $("opTrace").onclick=()=>trace($("opTrace"));
    function action(id,params){
      const el=$(id);
      if(!el)return;
      el.onclick=async()=>{
        if(busy)return;
        const ok=await act("ops",params());
        if(!el.isConnected||!$("modal").open)return;
        if(!ok)return fail($("note").textContent||"작업을 처리하지 못했습니다.");
        if(id==="opWaitNow"||(plant.status==="waiting"&&!plant.ops.hold))return live();
        $("modal").close();
      };
    }
    action("opReworkNow",()=>({kind:"resolve",decision:"rework"}));
    action("opDiscard",()=>({kind:"resolve",decision:"scrap"}));
    action("opRepair",()=>{
      const [index,lane]=$("opMachine").value.split(".").map(Number);
      return {kind:"repair",index,lane,duration:value("opDuration")};
    });
    action("opPlan",()=>({kind:"plan",index:Number($("opMaterial").value),qty:value("opQty"),delay:value("opDelay")}));
    action("opWaitNow",()=>({kind:"wait",seconds:value("opWait")}));
  }
  async function open(){
    if(!cfg)return;
    if(!plant)return configure();
    if(busy&&!await busy)return;
    if($("modal").open&&$("back"))return;
    if(playing){toggle(false);render(false);}
    if(plant)live();
  }
  window.labOps={open,trace};
  $("ops").onclick=open;
})();
