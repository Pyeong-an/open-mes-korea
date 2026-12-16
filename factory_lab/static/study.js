"use strict";

// Results are aggregate JSON shipped with the runtime. No input records leave this page.
(() => {
  function metrics(rows) {
    return '<div class="studyStats">'+rows.map(([label,value])=>
      `<div><span>${label}</span><strong>${value}</strong></div>`).join("")+'</div>';
  }

  function metro(data){
    const s=data.summary;
    const shortTime=t=>escapeHtml(t.slice(5,16).replace("T"," "));
    const rows=data.events.map(e=>`<tr><td>${shortTime(e.start)}</td><td>${shortTime(e.end)}</td>
      <td>${e.delay_minutes==null?"미감지":num(e.delay_minutes)+"분 후"}</td></tr>`);
    const offset=data.sensitivity.find(row=>row.report_offset_hours===1);
    return `<p><b>지하철 압축기 고장을 감지할 수 있을까?</b><br>
      실제 센서 ${num(s.rows)}행에서 저장조 압력과 모터 전류의 5분 평균을 구했습니다. 시간순으로 학습과 기준 설정을 마친 뒤 이후 구간의 경보를 고장 보고와 비교했습니다.</p>
      ${metrics([["감지한 보고",s.detected+" / "+s.events+"건"],["첫 경보 지연 중앙값",s.median_delay_minutes==null?"—":num(s.median_delay_minutes)+"분"],["보고 밖 경보",s.false_alarms+"건"]])}
      <table><thead><tr><th>보고 시작</th><th>보고 종료</th><th>첫 경보</th></tr></thead>
      <tbody>${rows.join("")}</tbody></table>
      <p>보고 밖 유효 관측 ${num(s.outside_hours)}시간 동안 경보는 100시간당 ${num(s.false_alarms_per_100h)}건입니다. 미보고 고장이 있을 수 있어 이 수치를 오경보율로 확정할 수 없습니다.</p>
      <p>${offset?`보고 시각을 한 시간 뒤로 옮기면 감지 건수가 ${offset.detected}건이 됩니다. `:""}기록의 시간대가 명시되지 않았습니다. 이 규칙은 가상 조립라인의 5-NN과 별도로 평가했습니다.</p>
      <p><a href="https://doi.org/10.24432/C5VW3R" target="_blank" rel="noreferrer">UCI · MetroPT-3</a>　CC BY 4.0</p>`;
  }

  function multilight(data){
    const a=data.macro.single_501, b=data.macro.multi_108;
    const filtered=data.sensitivity;
    const percent=x=>(x*100).toFixed(2)+"%";
    const test=data.stats.Test;
    return `<p><b>와셔 표면의 1%만 살펴본다면 결함을 얼마나 찾을까?</b><br>
      훈련 폴더 ${data.stats.Train.parts}개로 결함의 위치를 찾는 모델을 학습했습니다. 시험용 와셔 ${test.parts}개는 각각 조명 한 방향과 108방향을 비교했습니다.</p>
      <table><thead><tr><th>부품별 평균</th><th>한 방향</th><th>108방향</th></tr></thead><tbody>
        <tr><td>결함 위치 순위 AP</td><td>${a.ap.toFixed(4)}</td><td>${b.ap.toFixed(4)}</td></tr>
        <tr><td>찾은 결함 비율</td><td>${percent(a.recall)}</td><td>${percent(b.recall)}</td></tr>
        <tr><td>선택 영역 내 결함 비율</td><td>${percent(a.precision)}</td><td>${percent(b.precision)}</td></tr>
      </tbody></table>
      <p>AP는 실제 결함 픽셀이 검토 순서에서 얼마나 앞에 놓였는지 보여 줍니다. ${test.parts}개 중 ${data.multi_ap_wins}개에서 108방향을 종합했을 때 AP가 높아졌습니다.</p>
      <p>그래도 우선순위가 높은 약 1%의 표면만 보면 <b>결함 픽셀의 평균 ${percent(1-b.recall)}를 놓칩니다.</b> 이 실험은 부품의 합격 여부를 판단하지 않습니다. 합성 검사기와 독립된 연구 결과입니다.</p>
      <p>훈련 폴더 두 개는 같은 사진에 결함 표시가 달랐습니다. 둘 다 제외한 ${filtered.train_parts}개로 학습해도 찾은 결함 픽셀은 한 방향 ${percent(filtered.macro.single_501.recall)}, 108방향 ${percent(filtered.macro.multi_108.recall)}였습니다.</p>
      <p><a href="https://zenodo.org/records/7410513" target="_blank" rel="noreferrer">Honzátko 외 · CSEM-MISD v0.2.0</a>　CC BY-NC-ND 4.0</p>`;
  }

  function lightResult(data,id){
    return `조명 ${id} · 최고 ${data.max_score_per_light[id]}점 · ${data.rejected_parts_per_light[id]} / ${data.defective_parts}개 불합격`;
  }
  function washers(data){
    const n=data.defective_parts, angles=data.max_score_per_light;
    const cells=[];
    for(let ring=1;ring<=9;ring++){
      for(let col=1;col<=12;col++){
        const id=String(ring*100+col), value=angles[id];
        const tone=Math.min(5,Math.ceil(value/10));
        cells.push(`<button type="button" class="tone${tone}" data-light="${id}" aria-label="${lightResult(data,id)}" aria-pressed="${id==="501"}">${value}</button>`);
      }
    }
    return `<label class="studySplit">와셔 집합
        <select id="washerGroup"><option value="Test">시험용 18개</option><option value="Train" ${data.split==="Train"?"selected":""}>훈련 폴더 32개</option></select>
      </label>
      <p><b>${num(data.images)}장 중 ${num(data.rejected_images)}장 불합격</b> · ${data.split==="Train"?"훈련 폴더 32개 중 2개는 사진이 같습니다. 폴더 기준으로 집계했습니다.":`결함이 있는 와셔 ${n}개를 각각 ${data.views_per_part}가지 조명에서 촬영했습니다.`} 합성 와셔용 모델의 기준은 그대로 유지했습니다.</p>
      ${metrics([["판정 바뀜",data.decision_changes+"개"],["항상 통과",data.never_rejected+"개"],["항상 불합격",data.always_rejected+"개"]])}
      <p>칸마다 조명별 최고 점수를 표시합니다. 위에서 아래로 높이 9단계, 왼쪽에서 오른쪽으로 방향 12개입니다. 50점 이상이면 불합격입니다.</p>
      <div class="lightGrid">${cells.join("")}</div>
      <output id="lightResult" aria-live="polite">${lightResult(data,"501")}</output>
      <p>공식 파일에 든 시험용 18개와 훈련 폴더 32개를 따로 집계했습니다. 정상 부품이 없고 결함 종류가 다양해 정상 오탐률이나 방사형 균열 검출률은 알 수 없습니다.</p>
      <p><a href="https://zenodo.org/records/7410513" target="_blank" rel="noreferrer">Honzátko 외 · CSEM-MISD v0.2.0</a>　CC BY-NC-ND 4.0</p>`;
  }

  window.showStudies=(data,original)=>{
    const sections=[["정류자 검사",()=>original]];
    if(data.washers)sections.push(["와셔 조명",()=>washers(data.washers)]);
    if(data.multilight)sections.push(["결함 위치",()=>multilight(data.multilight)]);
    if(data.metro)sections.push(["압축기 경보",()=>metro(data.metro)]);
    const buttons=sections.map(([label],i)=>`<button type="button" aria-pressed="${i===0}">${label}</button>`);
    modal("공개 데이터 검증",`<div class="studyChoice">${buttons.join("")}</div><section id="studyDetail">${original}</section>`);
    const choices=[...document.querySelectorAll(".studyChoice button")];
    choices.forEach((btn,index)=>btn.onclick=()=>{
      choices.forEach(b=>b.setAttribute("aria-pressed",b===btn));
      $("studyDetail").innerHTML=sections[index][1]();
      $("modal").scrollTop=0;
    });
    const group=()=> $("washerGroup").value==="Train"?data.washers.supplement:data.washers;
    $("studyDetail").onchange=event=>{
      if(event.target.id!=="washerGroup")return;
      $("studyDetail").innerHTML=washers(group());
      $("washerGroup").focus({preventScroll:true});
    };
    $("studyDetail").onclick=event=>{
      const cell=event.target.closest("[data-light]");
      if(!cell)return;
      const previous=$("studyDetail").querySelector('[data-light][aria-pressed="true"]');
      if(previous)previous.setAttribute("aria-pressed","false");
      cell.setAttribute("aria-pressed","true");
      $("lightResult").textContent=lightResult(group(),cell.dataset.light);
    };
  };
})();
