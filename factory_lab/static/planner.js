"use strict";

// The planner uses a copy of the design. It never dispatches the planned lots.
(() => {
  const dialog = document.createElement("dialog");
  dialog.id = "planDialog";
  dialog.setAttribute("aria-labelledby","plHeading");
  document.body.append(dialog);
  const el = id => dialog.querySelector("#"+id);
  const letters = "ABCDEFGHIJKLMNO";
  const colors = ["#09786d","#3862ab","#a45221","#7754ab","#a72d67","#296684","#496837","#886220"];
  const color = i => colors[i % colors.length];
  const badge = i => `<b class="plBadge" style="background:${color(i)}">${letters[i]}</b>`;
  const seconds = t => t===null ? "—" : num(t)+"초";
  const field = (label,key,value,min,max) =>
    `<label>${label}<input type="number" min="${min}" max="${max}" step="1" required data-plan="${key}" value="${value}"></label>`;
  let recipes, orders, setup=15, workers=0, capacity={}, study={runs:100,seed:0,due:175};
  let mode, sequence=0, latest, previousLine, pending;
  const reasons={stock:"자재 부족 · 입고 필요",inspection:"검사 판정 대기",limit:"모의 시간 한도 도달"};
  const imported=[];

  function example(){
    const quantities=[20,10,5,8], dates=[600,460,160,290];
    return [0,2,3,1].map((recipe,i)=>({recipe, quantity:quantities[i], release:0, due:dates[i]}));
  }
  function entry(row,i){
    const config=recipes[row.recipe];
    const deliveries=config.ops?.receipts||[];
    const receiptFields=deliveries.map((item,k)=>`<label>${escapeHtml(config.materials[item.index].name)} ${num(item.qty)}개 입고(초)
      <input data-receipt="${k}" type="number" min="1" max="31536000" step="1" required value="${row.arrivals?.[k]??item.at}"></label>`);
    const options=recipes.map((p,k)=>
      `<option value="${k}" ${k===row.recipe?"selected":""}>${k>presets.length?"파일 · ":k?"예제 · ":"설계 · "}${escapeHtml(p.name)}</option>`);
    return `<div class="plOrder" role="group" aria-label="주문 ${letters[i]}">
      ${badge(i)}<label>제품<select data-plan="recipe">${options.join("")}</select></label>
      ${field("수량(개)","quantity",row.quantity,1,10000)}
      ${field("시작(초)","release",row.release,0,31536000)}
      ${field("납기(초)","due",row.due,1,31536000)}
      <button type="button" data-delete="${i}" aria-label="주문 ${letters[i]} 삭제" ${orders.length===1?"disabled":""}>×</button>
      ${deliveries.length?`<div class="plDelivery">${receiptFields.join("")}</div>`:""}
    </div>`;
  }
  function scheduleFields(){
    return `<p>시작과 납기는 계획 기준 시각부터, 예약 입고는 주문 시작부터 센 초입니다. 주문마다 배정된 재고와 운영 설정을 사용합니다.</p>
      <div class="plShortcuts">
        <button type="button" id="plCurrent" class="btn">현재 설계 한 건</button>
        <button type="button" id="plExample">예제 복원</button>
      </div>
      <div id="plOrders">${orders.map(entry).join("")}</div>
      <div class="plControls">
        <button type="button" id="plAdd" class="btn" ${orders.length===15?"disabled":""}>＋ 주문 추가</button>
        <button type="button" id="plLoad" class="btn" ${orders.length===15||imported.length>=12?"disabled":""}>설계 불러오기</button>
        <input type="file" hidden id="plFile" accept=".json,application/json">
        ${field("품목 교체(초)","setup",setup,0,86400)}
        <label>공용 작업자<select data-plan="workers">
          ${Array.from({length:16},(_,n)=>`<option value="${n}" ${n===workers?"selected":""}>${n?n+"명":"제한 없음"}</option>`).join("")}
        </select></label>
      </div>
      <details id="plMachines"><summary>공용 설비 대수 · 작업자 배정 방식</summary>
        <div class="plGrid">${Object.keys(kinds).map(k=>field(kinds[k],k,capacity[k]??1,1,4)).join("")}</div>
        <p>작업자 제한 없이 주문 한 건을 계산하면 현재 설계의 개별 부품 흐름을 그대로 재현합니다. 여러 주문이나 공용 작업자 수를 지정하면 공정마다 한 묶음씩 처리합니다. 한 사람이 품목 교체부터 가공 종료까지 한 설비를 맡습니다. 모든 작업자가 모든 설비를 다룰 수 있다고 가정합니다.</p>
      </details>`;
  }
  function comparisonFields(){
    return `<p><b>${escapeHtml(recipes[0].name)} · ${num(recipes[0].target)}개</b> 주문을 현재 배치와 직선 배치에서 같은 난수 시드로 반복합니다. 설비와 자재는 시작 조건을 적용합니다.</p>
      <div class="plGrid">
        ${field("반복 횟수","runs",study.runs,1,1000)}
        ${field("시작 시드","seed",study.seed,0,2147483647)}
        ${field("출하 납기(초)","due",study.due,1,31536000)}
      </div>`;
  }
  function sync(){
    const read = node=>Object.fromEntries([...node.querySelectorAll("[data-plan]")].map(x=>[x.dataset.plan,Number(x.value)]));
    if(mode==="schedule"){
      orders=[...dialog.querySelectorAll(".plOrder")].map(node=>({
        ...read(node),arrivals:[...node.querySelectorAll("[data-receipt]")].map(x=>Number(x.value))
      }));
      ({setup,workers}=read(el("plForm")));
      capacity=read(el("plMachines"));
    } else study=read(el("plForm"));
  }
  function renderForm(){
    invalidate();
    el("plSchedule").setAttribute("aria-pressed",mode==="schedule");
    el("plCompare").setAttribute("aria-pressed",mode==="compare");
    el("plFields").innerHTML=mode==="schedule"?scheduleFields():comparisonFields();
    el("plRun").textContent=mode==="schedule"?"납기 최적화":"배치 비교 실행";
  }
  function invalidate(){
    ++sequence;
    pending?.abort();pending=null;
    latest=null;
    el("plSave").hidden=true;
    el("plRun").disabled=false;
    el("plNotice").textContent="";
    el("planResult").replaceChildren();
  }

  function metric(name,baseline,optimized){
    return `<div><span>${name}</span><strong><small>${baseline} →</small> ${optimized}</strong></div>`;
  }
  function chart(plan,byWorker){
    const length=Math.max(latest.result.optimized.makespan,latest.result.baseline.makespan);
    const pos = value => 100*value/length+"%";
    const lanes=new Map();
    // Keep the same resource rows when switching between plans.
    if(byWorker){
      for(let n=1;n<=latest.result.workers;n++)lanes.set("작업자 "+n,[]);
    }else{
      for(const kind of Object.keys(kinds)){
        for(let slot=0;slot<latest.result.capacity[kind];slot++){
          if([latest.result.baseline,latest.result.optimized].some(p=>
            p.timeline.some(s=>s.kind===kind&&s.slot===slot))){
            lanes.set(kinds[kind]+" "+(slot+1),[]);
          }
        }
      }
    }
    const descriptions=[];
    plan.timeline.forEach((step,i)=>{
      const machine=kinds[step.kind]+" "+(step.slot+1);
      const worker=step.worker==null?"":"작업자 "+(step.worker+1);
      const key=byWorker?worker:machine;
      const duration=step.end-step.start;
      const label=letters[step.order];
      const setupTime=step.processing-step.start;
      const title=`${label} · ${step.name} · ${machine}${worker?" · "+worker:""} · ${seconds(step.start)}~ ${seconds(step.end)} · 교체 ${seconds(step.change)} · 가공 ${seconds(step.work)} · 배정 대기 ${seconds(step.start-step.ready)} · 예방정비 ${seconds(step.preventive)} · 휴무·수리 ${seconds(step.interrupted)}`;
      descriptions.push(title);
      lanes.get(key).push(`<button class="plBar" type="button" data-step="${i}" title="${escapeHtml(title)}" aria-label="${escapeHtml(title)}"
          style="left:${pos(step.start)};width:${pos(duration)};background:${color(step.order)}">
          <i style="width:${setupTime*100/duration}%"></i><b>${label}</b></button>`);
    });
    el("plChart").innerHTML=`<div class="plLanes">
        <div class="plLane"><b>${byWorker?"공용 작업자":"공용 설비"}</b><div class="plScale"><span>0초</span><span>${seconds(length/2)}</span><span>${seconds(length)}</span></div></div>
        ${[...lanes].map(([key,bars])=>`<div class="plLane"><b>${key}</b><div class="plTrack">${bars.join("")}</div></div>`).join("")}
      </div>`;
    const describe=event=>{
      const target=event.target.closest("[data-step]");
      if(target)el("plTiming").textContent=descriptions[target.dataset.step];
    };
    el("plChart").onfocusin=el("plChart").onclick=el("plChart").onpointerover=describe;
    el("plTiming").textContent="막대는 휴무와 정비를 포함한 예약 구간입니다. 사선은 품목 교체가 끝날 때까지입니다. 막대를 선택해 세부 시간을 보세요.";
  }
  function lineReport(job){
    const t=job.trial;
    const key=JSON.stringify([orders[0].recipe,job.name,job.quantity,job.release,job.due]);
    const prior=previousLine?.key===key?previousLine.job:null;
    previousLine={key,job};
    const change=prior?.completion!=null&&job.completion!=null?job.completion-prior.completion:null;
    const delta=change===null?"":`<p>이전 출하 ${seconds(prior.completion)} → 이번 출하 ${seconds(job.completion)} · <b>${change?seconds(Math.abs(change))+(change>0?" 늦어짐":" 빨라짐"):"변동 없음"}</b></p>`;
    const result=job.reason?`출하 미확정 · ${reasons[job.reason]}`:
      `${seconds(job.completion)} 출하 · ${job.delay?seconds(job.delay)+" 지연":"납기 준수"}`;
    const box=(title,value)=>`<div><span>${title}</span><strong>${value}</strong></div>`;
    el("planResult").innerHTML=`<div class="plLine">
      <p class="${job.reason?"plPending":"plFinding"}">${escapeHtml(job.name)} ${num(job.quantity)}개 · 납기 ${seconds(job.due)}
        <strong class="${job.delay?"plLate":""}">${result}</strong></p>
      ${delta}
      <div class="plStats">
        ${box("경과 시간",seconds(t.elapsed))}${box("재고 소진 대기",seconds(t.stock_wait))}
        ${box("휴무",seconds(t.off))}${box("정비 작업",seconds(t.service))}
      </div>
      <p>예약 입고 ${t.receipts}건 · 자재 투입 ${num(t.started)}세트 · 재검사 ${t.rechecks}건 · 폐기 ${t.rejected}개 · 고장 ${t.failures}건 · 예방정비 ${t.preventive}건</p>
      <p>단독 주문은 설계의 개별 부품 흐름으로 계산합니다. 공용 설비 대수는 적용하지 않습니다. 정비 중에도 다른 공정이 가동될 수 있어 각 시간을 더한 값과 경과 시간은 다릅니다.</p>
    </div>`;
  }
  function scheduleReport(data){
    const {baseline:a,optimized:b,priority,candidates}=data;
    if(data.mode==="line")return lineReport(b.jobs[0]);
    const pending=b.unconfirmed?`<p class="plPending">출하 미확정 ${b.unconfirmed}건 · 미확정 주문은 자원 배정과 납기 평가에서 제외합니다.</p>`:"";
    const details=b.jobs.filter(j=>!j.reason).map(j=>
      `<li>${letters[j.order]} · 투입 ${num(j.trial.started)}세트 · 폐기 ${j.trial.rejected}개 · 전체 자재 확보 ${seconds(j.material_ready)} · 단독 출하 ${seconds(j.trial.completion)} · 단독 휴무 ${seconds(j.trial.off)} · 정비 ${seconds(j.trial.service)}</li>`);
    const rows=b.jobs.map((job,i)=>{
      const earlier=a.jobs[i];
      return `<tr class="plRowJob"><td>${badge(i)} ${escapeHtml(job.name)}</td>
        <td>${seconds(job.due)}</td><td>${seconds(earlier.completion)}</td>
        <td>${seconds(job.completion)}</td>
        <td class="${job.reason||job.delay?"plLate":"plOk"}">${reasons[job.reason]||(job.delay?seconds(job.delay)+" 지연":"준수")}</td></tr>`;
    });
    const table=`<div class="plScroll"><table><thead><tr><th>주문</th><th>납기</th><th>선착순 출하</th><th>추천 출하</th><th>추천 결과</th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
    if(!b.timeline.length){
      el("planResult").innerHTML=pending+table;
      return;
    }
    const summary=priority?"선택한 우선순위 "+priority.map(i=>letters[i]).join(" → "):"선착순 유지";
    el("planResult").innerHTML=`${pending}<div class="plStats">
        ${metric("지연 주문",a.late+"건",b.late+"건")}
        ${metric("누적 지연",seconds(a.tardiness),seconds(b.tardiness))}
        ${metric(b.unconfirmed?"배정분 출하":"전체 출하",seconds(a.makespan),seconds(b.makespan))}
        ${metric("교체 시간 합계",seconds(a.setup),seconds(b.setup))}
      </div>
      <p><b>${summary}</b> · ${num(candidates)}가지 규칙 중 지연 건수, 총 지연, 전체 출하 시간, 교체 시간 순서로 평가합니다. 가능한 작업은 바로 시작하므로 우선순위와 실제 시작 순서는 다를 수 있습니다.</p>
      ${details.length?`<details class="plConditions"><summary>일괄 처리에 반영한 현장 운영 · ${details.length}건</summary><ul>${details.join("")}</ul>
        <p>설계마다 한 번씩 단독 실행해 소요 자재와 가공 시간을 확인합니다. 한 묶음의 자재가 모두 준비된 뒤 공용 설비에 배정하며 근무 시간과 수리 예약을 반영합니다. 운반차와 창고를 주문 간에 공유하지 않습니다.</p></details>`:""}
      <div class="plViews">
        <div id="plSwitch"><button id="plBase" aria-pressed="false">선착순</button><button id="plBest" aria-pressed="true">추천 일정</button></div>
        ${data.workers?`<div><button id="plByMachine" aria-pressed="true">설비별</button><button id="plByWorker" aria-pressed="false">작업자별 · ${data.workers}명</button></div>`:""}
      </div>
      <div id="plChart"></div><p id="plTiming" aria-live="polite"></p>
      ${table}`;
    let byWorker=false, useBest=true;
    function choose(){
      el("plBase").setAttribute("aria-pressed",!useBest);
      el("plBest").setAttribute("aria-pressed",useBest);
      if(data.workers){
        el("plByMachine").setAttribute("aria-pressed",!byWorker);
        el("plByWorker").setAttribute("aria-pressed",byWorker);
      }
      chart(useBest?b:a,byWorker);
    }
    el("plBase").onclick=()=>{useBest=false;choose();};
    el("plBest").onclick=()=>{useBest=true;choose();};
    if(data.workers){
      el("plByMachine").onclick=()=>{byWorker=false;choose();};
      el("plByWorker").onclick=()=>{byWorker=true;choose();};
    }
    choose();
  }

  function comparisonReport(data){
    const {current:a,straight:b,paired,wins,savings,due,runs,seed,limit}=data;
    function row(name,stat){
      return `<tr><td>${name}</td><td>${num(stat.completed)}회</td><td>${num(stat.incomplete)}회</td>
        <td>${seconds(stat.median)}</td><td>${seconds(stat.p95)}</td>
        <td><b>${num(stat.on_time_pct)}%</b></td></tr>`;
    }
    const message=paired?
      `함께 완주한 ${num(paired)}쌍 중 ${num(wins)}쌍에서 직선 배치가 빨랐습니다. 직선 배치 시 ${savings===0?"시간 차이 중앙값은 0초입니다.":seconds(Math.abs(savings))+" "+(savings>0?"단축":"지연")+"됐습니다(중앙값)."}`:
      "두 배치에서 함께 완료한 주문이 없습니다.";
    const values=data.samples.flat().filter(t=>t!==null);
    let plot="";
    if(values.length){
      const max=Math.max(...values);
      function curve(index){
        const times=data.samples.map(pair=>pair[index]).filter(t=>t!==null).sort((x,y)=>x-y);
        const points=times.map((t,k)=>"H"+(t*500/max).toFixed(2)+"V"+(100-100*(k+1)/runs).toFixed(2));
        return `<path d="M0 100 ${points.join(" ")} H500" stroke="${index?colors[0]:colors[1]}" fill="none" stroke-width="2.5" vector-effect="non-scaling-stroke"/>`;
      }
      plot=`<p><b>누적 출하 완료율</b> · <span style="color:${colors[1]}">● 현재</span>　<span style="color:${colors[0]}">● 직선</span>　납기 ${seconds(due)}</p>
        <div class="plPlot">
          <svg role="img" aria-label="시간에 따른 누적 출하 완료율" viewBox="0 0 500 100" preserveAspectRatio="none">
          ${curve(0)}${curve(1)}
          ${due<=max?`<path d="M${due*500/max} 0V100" stroke="#b65334" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>`:""}
          </svg>
          <span>100%</span><span>0%</span>
        </div>
        <div class="plScale plBounds"><span>0초</span><span>${seconds(max/2)}</span><span>${seconds(max)}</span></div>`;
    }
    el("planResult").innerHTML=`<p class="plFinding">${message}</p>${plot}
      <div class="plScroll"><table><thead><tr><th>배치</th><th>완료</th><th>미완료</th><th>중앙값</th><th>P95</th><th>납기 준수</th></tr></thead>
      <tbody>${row("현재",a)}${row("직선",b)}</tbody></table></div>
      <p>시드 ${num(seed)}~ ${num(seed+runs-1)} · P95는 완료한 실험 중 95%가 출하를 마친 시간입니다. 미완료도 전체 납기 준수율의 분모에 포함합니다.</p>
      ${a.incomplete+b.incomplete?`<p class="plLate">자재 소진, 수동 판정 대기 또는 ${seconds(limit)} 한도로 미완료된 실험이 있습니다. 초기 재고와 운전 조건을 확인하세요.</p>`:""}`;
  }
  async function calculate(){
    sync();
    invalidate();
    const ticket=sequence;
    const command=mode==="schedule"?{action:mode,setup,workers,capacity,orders:orders.map(({recipe,arrivals,...fields})=>{
      const config=clone(recipes[recipe]);
      config.ops?.receipts?.forEach((item,k)=>{item.at=arrivals[k]??item.at;});
      return {...fields,config};
    })}:
      {action:mode,config:recipes[0],...study};
    el("plRun").disabled=true;
    el("plNotice").textContent="계산 중…";
    try{
      const body=JSON.stringify(command);
      if(new Blob([body]).size>65536)throw Error("설계 용량이 64KB를 넘습니다. 주문을 나누어 주세요.");
      pending=new AbortController();
      const response=await fetch("/api/plan",{signal:pending.signal,method:"POST",headers:{"Content-Type":"application/json"},body});
      const result=await response.json();
      if(!response.ok)throw Error(result.error||"계산에 실패했습니다.");
      if(ticket!==sequence)return;
      latest={command,result};
      if(mode==="schedule")scheduleReport(result);
      else comparisonReport(result);
      el("plNotice").textContent="";
      el("plSave").hidden=false;
    }catch(error){
      if(ticket===sequence)el("plNotice").textContent=error.message;
    }finally{
      if(ticket===sequence){pending=null;el("plRun").disabled=false;}
    }
  }
  async function importDesign(event){
    invalidate();
    if(event.target.dataset.plan==="recipe"){
      const index=[...dialog.querySelectorAll(".plOrder")].indexOf(event.target.closest(".plOrder"));
      sync();
      orders[index].arrivals=[];
      renderForm();
      dialog.querySelectorAll(".plOrder select")[index].focus();
      return;
    }
    if(event.target.id!=="plFile")return;
    const file=event.target.files[0];
    event.target.value="";
    if(!file)return;
    const ticket=sequence;
    try{
      if(file.size>200000)throw Error("200KB 이하의 설계 파일을 선택하세요.");
      const data=JSON.parse(await file.text());
      const recipe=await valid(data?.config||data);
      if(ticket!==sequence)return;
      sync();
      imported.push(recipe);
      recipes.push(recipe);
      orders.push({recipe:recipes.length-1,quantity:recipe.target,release:0,due:600});
      renderForm();
      dialog.querySelector(".plOrder:last-child select").focus();
    }catch(error){
      if(ticket===sequence)el("plNotice").textContent=error instanceof SyntaxError?"설계 JSON 형식을 확인하세요.":error.message;
    }
  }
  function open(){
    if(!cfg||!presets)return note("설계를 불러온 뒤 다시 시도해 주세요.",true);
    if(orders&&JSON.stringify(cfg)!==JSON.stringify(recipes[0])){
      for(const row of orders)if(row.recipe===0)row.arrivals=[];
    }
    previousLine=null;
    recipes=clone([cfg,...presets,...imported]);
    if(!orders)orders=example();
    mode="schedule";
    dialog.innerHTML=`<div class="plHead">
      <h2 id="plHeading">생산계획</h2>
      <button id="plSchedule">다품종 일정</button><button id="plCompare">반복 실험</button>
      <button id="plClose" aria-label="생산계획 닫기">×</button></div>
      <div class="plBody">
        <form id="plForm">
          <div id="plFields"></div>
          <div class="plActions">
            <button id="plRun" class="btn green" type="submit"></button>
            <button type="button" class="btn" id="plSave" hidden>결과 저장</button>
            <span id="plNotice" role="status"></span>
          </div>
        </form>
        <div id="planResult"></div>
        <p class="plFoot">계획 계산은 생산 명령을 보내거나 MES에 저장하지 않습니다.</p>
      </div>`;
    el("plClose").onclick=()=>dialog.close();
    el("plSave").onclick=()=>{if(latest)download("factory-"+mode,latest);};
    el("plForm").onsubmit=e=>{e.preventDefault();calculate();};
    el("plFields").oninput=invalidate;
    el("plFields").onchange=importDesign;
    el("plFields").onclick=e=>{
      const btn=e.target.closest("button");
      if(!btn)return;
      if(btn.id==="plLoad"){el("plFile").click();return;}
      sync();
      const expanded=el("plMachines").open;
      if(btn.id==="plCurrent"){
        orders=[{recipe:0,quantity:recipes[0].target,release:0,due:900}];
        workers=0;
        capacity={};
        setup=15;
        renderForm();
        calculate();
        return;
      }
      if(btn.id==="plExample"){orders=example();setup=15;workers=0;capacity={};}
      else if(btn.id==="plAdd")orders.push({recipe:0,quantity:recipes[0].target,release:0,due:600});
      else if(btn.dataset.delete!==undefined)orders.splice(Number(btn.dataset.delete),1);
      renderForm();
      el("plMachines").open=expanded;
      if(btn.id==="plAdd")dialog.querySelector(".plOrder:last-child select").focus();
    };
    function select(view){
      if(mode===view)return;
      sync();
      mode=view;
      renderForm();
      dialog.scrollTop=0;
    }
    el("plSchedule").onclick=()=>select("schedule");
    el("plCompare").onclick=()=>select("compare");
    renderForm();
    dialog.showModal();
    dialog.scrollTop=0;
    if(el("plForm").checkValidity())calculate();
  }
  dialog.onclose=()=>{
    if(dialog.open||!el("plForm"))return;
    sync();invalidate();
    previousLine=null;
    dialog.replaceChildren();
  };
  $("planner").onclick=open;
})();
