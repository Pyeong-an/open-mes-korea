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

  function washers(data){
    const n=data.defective_parts, angles=data.rejected_parts_per_light;
    const cells=[];
    for(let ring=1;ring<=9;ring++){
      for(let col=1;col<=12;col++){
        const id=String(ring*100+col), value=angles[id];
        const tone=Math.ceil(5*value/n);
        cells.push(`<button type="button" class="tone${tone}" data-light="${id}" aria-label="조명 ${id}에서 ${value}개 불합격" aria-pressed="${id==="501"}">${value}</button>`);
      }
    }
    return `<p><b>같은 와셔의 조명만 바꾸면?</b><br>결함이 있는 와셔 ${n}개에 조명 ${data.views_per_part}개씩, 총 ${num(n*data.views_per_part)}장을 합성 와셔용 모델로 검사했습니다. 수량 단위는 와셔 한 개입니다.</p>
      ${metrics([["판정 바뀜",data.decision_changes+"개"],["항상 통과",data.never_rejected+"개"],["항상 불합격",data.always_rejected+"개"]])}
      <p>조명별 불합격 개수입니다. 위에서 아래로 높이 9단계, 왼쪽에서 오른쪽으로 방향 12개입니다. 칸을 선택하면 결과가 표시됩니다.</p>
      <div class="lightGrid">${cells.join("")}</div>
      <output id="lightResult" aria-live="polite">조명 501 · ${data.rejected_at_501} / ${n}개 불합격</output>
      <p>정상 부품은 없고 결함 종류가 다양합니다. 이 결과에서 정상 오탐률이나 방사형 균열의 검출률을 추정할 수 없습니다.</p>
      <p><a href="https://zenodo.org/records/7410513" target="_blank" rel="noreferrer">Honzátko 외 · CSEM-MISD v0.2.0</a>　CC BY-NC-ND 4.0</p>`;
  }

  window.showStudies=(data,original)=>{
    const sections=[["정류자 검사",()=>original]];
    if(data.washers)sections.push(["와셔 조명",()=>washers(data.washers)]);
    if(data.metro)sections.push(["압축기 경보",()=>metro(data.metro)]);
    const buttons=sections.map(([label],i)=>`<button type="button" aria-pressed="${i===0}">${label}</button>`);
    modal("공개 데이터 검증",`<div class="studyChoice">${buttons.join("")}</div><section id="studyDetail">${original}</section>`);
    const choices=[...document.querySelectorAll(".studyChoice button")];
    choices.forEach((btn,index)=>btn.onclick=()=>{
      choices.forEach(b=>b.setAttribute("aria-pressed",b===btn));
      $("studyDetail").innerHTML=sections[index][1]();
      $("modal").scrollTop=0;
    });
    $("studyDetail").onclick=event=>{
      const cell=event.target.closest("[data-light]");
      if(!cell)return;
      const previous=$("studyDetail").querySelector('[data-light][aria-pressed="true"]');
      if(previous)previous.setAttribute("aria-pressed","false");
      cell.setAttribute("aria-pressed","true");
      $("lightResult").textContent=`조명 ${cell.dataset.light} · ${cell.textContent} / ${data.washers.defective_parts}개 불합격`;
    };
  };
})();
