"use strict";

(() => {
  const dialog=document.createElement("dialog");
  dialog.id="replayViewer";
  dialog.setAttribute("aria-labelledby","rpTitle");
  dialog.innerHTML=`
    <header class="row"><h2 id="rpTitle">공정 기록 재생</h2>
      <button type="button" id="rpClose" aria-label="재생 창 닫기">×</button></header>
    <div class="rpTools">
      <button id="rpOpen" class="btn">CSV 열기</button>
      <input type="file" accept=".csv,text/csv" hidden id="rpFile">
      <button id="rpDemo" class="btn">합성 예시</button><span id="rpSource"></span>
    </div>
    <p class="rpInfo">DASCEN-LF 원본 형식 · UTF-8, 640 KiB 이하. 이 PC에서만 분석하며 MES와 설계 실험에는 반영하지 않습니다.</p>
    <div id="rpNotice" role="status"></div>
    <section id="rpView" hidden>
      <div class="rpPanel">
        <div class="row"><b id="rpTime"></b><span id="rpCount"></span></div>
        <input type="range" id="rpSlider" aria-label="이벤트 위치" min="1" step="1" value="1">
        <div class="rpTools">
          <button class="btn green" id="rpPlay">재생</button>
          <button class="btn" id="rpPrev">이전 건</button>
          <button class="btn" id="rpNext">다음 건</button>
          <select id="rpRate" aria-label="기록 재생 배속">
            <option value="1">1×</option><option value="8" selected>8×</option>
            <option value="64">64×</option><option value="256">256×</option>
          </select>
          <label><input type="checkbox" id="rpCompress" checked> 긴 간격 10초로 줄이기</label>
        </div>
        <div id="rpTies" hidden>
          <div class="rpTools">
            <b id="rpTiePosition"></b>
            <button class="btn" id="rpTieFirst" aria-label="같은 시각 첫 건">첫 건</button>
            <button class="btn" id="rpTieLast" aria-label="같은 시각 끝 건">끝 건</button>
            <span class="rpInfo">원본 행 순서로 표시하며 실제 선후 관계는 알 수 없습니다.</span>
          </div>
        </div>
        <div class="rpTotals">
          <div>생성<b id="rpGeneration"></b></div><div>진입<b id="rpEntry"></b></div>
          <div>이탈<b id="rpExit"></b></div><div>검토 대상<b id="rpReview"></b></div>
        </div>
      </div>
      <div id="rpScene" hidden></div>
      <div class="rpTools">
        <b>최근 기록</b><select id="rpFilter" aria-label="찾을 이벤트"></select>
        <button id="rpFind" class="btn">다음 찾기</button>
      </div>
      <div class="rpGrid"><table><thead><tr><th>원본 행</th><th>주문</th><th>부품</th><th>지점</th><th>이벤트</th><th>검토 사유</th></tr></thead>
        <tbody id="rpRows"></tbody></table></div>
      <p class="rpInfo" id="rpDetail"></p>
      <details><summary id="rpQuality"></summary><p id="rpFlags"></p>
        <p>시각 역행은 파일 정렬 순서의 영향일 수 있습니다. 주문·부품·태그·지점이 같은 진입과 이탈을 대조합니다. 생성 직후의 이탈도 진입 짝이 없을 수 있어 사람이 확인해야 합니다. 원본 행을 삭제하거나 보충하지 않습니다.</p>
      </details>
    </section>
    <details><summary>공개 기록 가져오기</summary>
      <p>전체 소스가 있는 저장소 루트에서 아래 명령을 실행하고 다운로드한 CSV 한 개를 엽니다. 마지막 버퍼 이후의 시간은 실제 출하 시간으로 해석할 수 없습니다.</p>
      <code>python factory_lab/replay.py --download ../dascen-lf</code>
      <p><a href="https://doi.org/10.5281/zenodo.23282222" target="_blank" rel="noreferrer">TUM · Jordan 외, DASCEN-LF</a> · CC BY 4.0</p>
    </details>`;
  document.body.append(dialog);
  const $=key=>document.getElementById("rp"+key);
  const kinds={Generation:"생성",Entry:"진입",Exit:"이탈"};
  const flags={reversed:"시각 역행",duplicate:"동일 행",test:"시험 표기",zero:"수량 0",unexpected:"주문 범위 밖",
               repeat:"연속 진입",noEntry:"진입 짝 없음",noExit:"이탈 짝 없음"};
  const fmt=new Intl.NumberFormat("ko-KR").format;
  let events=[],ties=[],pos=-1,timer=0,run=0,due=0,counts,scene;
  // Four 16-bit cumulative counts per 64 rows, at most 752 bytes for a 6,000-row file.
  const keys=["Generation","Entry","Exit","Review"];
  let prefixes, pending;
  function draw(index) {
    if(pos<0||index<pos||index-pos>64){
      const block=Math.floor(index/64);
      pos=block*64-1;
      counts={};
      for(let i=0;i<4;i++)counts[keys[i]]=prefixes[block*4+i];
    }
    for(;pos<index;){
      const row=events[++pos];
      counts[row.kind]++;
      if(row.flags.length)counts.Review++;
    }
    for(const [key,value] of Object.entries(counts))$(key).textContent=fmt(value);
    const current=events[pos];
    $("Time").textContent=current.timestamp;
    $("Count").textContent=fmt(pos+1)+" / "+fmt(events.length)+"건";
    $("Slider").value=String(pos+1);
    $("Prev").disabled=pos===0;
    $("Next").disabled=pos===events.length-1;
    const tie=ties[pos];
    const position=tie?"같은 시각 "+fmt(pos-tie.first+1)+" / "+fmt(tie.last-tie.first+1)+"건":"이 시각 한 건";
    $("TiePosition").textContent=position;
    $("TieFirst").disabled=!tie||pos===tie.first;
    $("TieLast").disabled=!tie||pos===tie.last;
    $("Detail").textContent="태그 "+current.tag+" · 수량 "+fmt(current.qty)+" · 시간순으로 정렬한 이벤트 건수입니다.";
    const body=$("Rows");
    while(body.rows.length>pos+1)body.deleteRow(-1);
    for(let i=pos;i>=0&&i>pos-6;i--){
      const r=events[i], tr=body.rows[pos-i]||body.insertRow();
      let j=0;
      for(const value of [r.source,r.order,r.part,r.station,kinds[r.kind],r.flags.map(f=>flags[f]).join(" · ")||"—"]){
        const td=tr.cells[j]||tr.insertCell();
        if(td.firstChild)td.firstChild.data=String(value);else td.textContent=value;
        j++;
      }
      tr.classList.toggle("rpCheck",!!r.flags.length);
    }
    scene?.update(pos,counts,tie?position:"");
    $("Play").textContent=timer?"일시정지":pos===events.length-1?"다시 재생":"재생";
    $("Play").disabled=events.length<2;
  }
  function stop(){
    clearTimeout(timer);
    timer=0;
    $("Play").textContent=pos===events.length-1?"다시 재생":"재생";
  }
  function delay(index){
    const gap=events[index+1].ms-events[index].ms;
    return Math.min(gap,$("Compress").checked?10000:Infinity)/Number($("Rate").value);
  }
  function pulse(){
    const now=performance.now();
    let next=pos;
    while(next+1<events.length&&due<=now){
      if(++next+1<events.length)due+=delay(next);
    }
    timer=next+1<events.length?setTimeout(pulse,Math.max(35,Math.min(60000,due-now))):0;
    if(next!==pos)draw(next);
  }
  function start(){
    if(events.length<2||document.hidden)return;
    if(pos===events.length-1)draw(0);
    $("Play").textContent="일시정지";
    due=performance.now()+delay(pos);
    pulse();
  }
  function jump(index){
    stop();
    draw(index);
  }
  $("Play").onclick=()=>timer?stop():start();
  $("Prev").onclick=()=>jump(Math.max(0,pos-1));
  $("Next").onclick=()=>jump(Math.min(events.length-1,pos+1));
  $("TieFirst").onclick=()=>jump(ties[pos].first);
  $("TieLast").onclick=()=>jump(ties[pos].last);
  $("Slider").oninput=()=>jump(Number($("Slider").value)-1);
  $("Rate").onchange=$("Compress").onchange=()=>{if(timer){stop();start();}};
  $("Find").onclick=()=>{
    const flag=$("Filter").value;
    for(let step=1;step<=events.length;step++){
      const index=(pos+step)%events.length, reasons=events[index].flags;
      if(flag==="ties"?ties[index]?.first===index:flag?reasons.includes(flag):reasons.length){jump(index);break;}
    }
  };
  function display(data,source){
    events=data.events;
    pos=-1;
    // Elapsed time is normalized by the parser. Equal instants can have
    // different spellings and offsets. Ties are not data-quality warnings.
    prefixes=new Uint16Array(4*Math.ceil(events.length/64));
    const totals={Generation:0,Entry:0,Exit:0,Review:0};
    for(let i=0;i<events.length;i++){
      if(i%64===0)for(let j=0;j<4;j++)prefixes[i/16+j]=totals[keys[j]];
      const row=events[i];
      totals[row.kind]++;
      if(row.flags.length)totals.Review++;
    }
    ties=new Array(events.length);
    let groups=0;
    for(let first=0;first<events.length;){
      let end=first+1;
      while(end<events.length&&events[end].ms===events[first].ms)end++;
      if(end>first+1){
        ties.fill({first,last:end-1},first,end);
        groups++;
      }
      first=end;
    }
    $("Ties").hidden=!groups;
    const s=data.summary;
    $("Source").textContent=data.scenario?"DASCEN-LF · 시나리오 "+data.scenario.slice(0,2)+" · 원본 일치":source;
    $("Slider").max=String(events.length);
    $("Quality").textContent=`전체 ${fmt(s.rows)}건 · 주문 표기 ${fmt(s.orders)}종 · 검토 대상 ${fmt(s.review)}건`;
    const entries=Object.entries(s.flags);
    $("Filter").replaceChildren(new Option("모든 검토 대상",""));
    $("Filter").options[0].disabled=!s.review;
    for(const [flag,n] of entries)$("Filter").add(new Option(flags[flag]+" "+fmt(n),flag));
    if(groups)$("Filter").add(new Option("같은 시각 "+fmt(groups)+"묶음","ties"));
    if(groups&&!s.review)$("Filter").value="ties";
    $("Find").disabled=$("Filter").disabled=!s.review&&!groups;
    $("Flags").textContent=entries.map(([k,v])=>flags[k]+" "+fmt(v)+"건").join(" · ")||"표시할 항목이 없습니다.";
    $("View").hidden=false;
    scene??=window.createCsvTwin?.($("Scene"),flags);
    scene?.reset(events,run,$("Source").textContent);
    draw(0);
  }
  async function load(file){
    const request=++run;
    stop();
    pending?.abort();
    pending=new AbortController();
    const timeout=setTimeout(()=>{if(request===run)pending.abort();},30000);
    $("View").hidden=true;
    $("Notice").textContent="기록을 확인하고 있습니다.";
    $("Source").textContent="";
    try{
      if(file&&file.size>640*1024)throw Error("640 KiB 이하의 파일을 선택하세요.");
      const command=file?{action:"parse",csv:new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer())}:{action:"sample"};
      if(run!==request)return;
      const response=await fetch("/api/replay",{signal:pending.signal,method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(command)});
      const data=await response.json();
      if(run!==request)return;
      if(!response.ok)throw Error(data.error||"기록 형식을 확인하세요.");
      $("Notice").textContent="";
      display(data,file?file.name:"합성 예시 · 40건");
    }catch(error){
      if(run===request){
        events=[];ties=[];prefixes=null;pos=-1;
        scene?.destroy();scene=null;
        $("Rows").replaceChildren();
        $("Notice").textContent=error.name==="AbortError"?"기록 조회 시간이 초과되었습니다.":
          error instanceof TypeError?"UTF-8 파일과 로컬 서버 상태를 확인하세요.":error.message;
      }
    }finally{
      clearTimeout(timeout);
      if(run===request)pending=null;
    }
  }
  document.getElementById("replay").addEventListener("click",async()=>{
    if(busy&&!await busy)return;
    if(document.querySelector("dialog[open]")||studioView?.reviewing)return;
    if(playing){toggle(false);render();}
    dialog.showModal();
    load();
  });
  $("Open").onclick=()=>$("File").click();
  $("File").onchange=event=>{
    const file=event.target.files[0];
    event.target.value="";
    if(file)load(file);
  };
  $("Demo").onclick=()=>load();
  $("Close").onclick=()=>dialog.close();
  document.addEventListener("visibilitychange",()=>{if(document.hidden)stop();});
  dialog.onclose=()=>{
    if(dialog.open)return;
    pending?.abort();pending=prefixes=null;
    run++;stop();events=[];ties=[];pos=-1;
    scene?.destroy();scene=null;
    $("Rows").replaceChildren();
    $("Source").textContent=$("Detail").textContent=$("Time").textContent="";
    $("View").hidden=true;
  };
})();
