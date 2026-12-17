"use strict";

// Both adapters are read-only. Studio remains the sole owner of the production clock.
// CSV positions are diagram coordinates, never inferred transport paths.
(() => {
  if(!window.mountTwin)return;
  const careLabels = {open:"점검 요청",acknowledged:"확인",deferred:"보류",queued:"정비 대기",repairing:"정비 중"};
  const transport = {dedicated:"전용",shared:"공용",crossing:"교차 통제"};
  const total = values => values.reduce((sum,x)=>sum+x,0);
  const units = n => num(n)+"개";

  // Details are only requested for the visible inspector, including lane changes in replay.
  function laneInfo(s,lane,p,care,history) {
    const index=s.index;
    const ops=p?.ops, number=lane.lane;
    const detail=[["공정",kinds[s.kind]+" · "+s.cycle+"초"],["위치",s.x+" × "+s.y+" · "+(s.facing||0)+"°"]];
    if(!p)return {details:detail,note:"설계 미리보기 · 장비 크기는 예시입니다."};
    const sample=care?.machines?.find(m=>m.equipment_id===s.id&&m.lane===number);
    const event=care?.active?.find(e=>e.equipment_id===s.id&&e.lane===number);
    const service=ops?.repairs?.find(r=>r.index===index&&(r.lane||1)===number);
    const received=sample?.sample;
    const queued=lane.queued??ops?.queued?.[index];
    const down=lane.down??ops?.down?.[index];
    detail.push(["처리 · 가동률",units(lane.cycles)+" · "+lane.utilization+"%"],
      ["공정 대기열",s.queue+" / "+s.buffer+"개"]);
    if(lane.serial!=null)detail.push(["작업 부품","#"+lane.serial]);
    if(s.merge?.length)detail.push(["합류 순서",s.merge.map(n=>"#"+n).join(" → ")]);
    for(const t of p.transfers){
      if(t.source!==index&&t.dest!==index)continue;
      const label=t.source===index?"출구 운반차":"입구 운반차";
      const payload=t.serial==null?units(t.qty):"#"+t.serial;
      detail.push([label,t.qty?payload+" 이송":t.reserved?"픽업 이동":"빈 차 복귀"]);
    }
    if(queued!=null)detail.push(["정비 정지 · 그중 대기",num(down)+"초 · "+num(queued)+"초"]);
    if(service){
      const position=ops.repairs.indexOf(service);
      const job=service.preventive?"예방정비":"수리";
      detail.push([position?job+" 대기 · "+(position+1)+"번째":job+(ops.off?" 중단":" 중"),"남은 작업 "+num(service.seconds)+"초"]);
    }
    if(event)detail.push(["점검 처리",careLabels[event.status]||event.status]);
    let note=history?"기록된 설비 상태 · 해당 시점의 센서값은 제공되지 않습니다.":
      !ops?"호기별 센서 기록 없음 · 운영 설정 미적용":"호기별 표본 미확인 · 1초 주기 예측 보류";
    if(received){
      detail.push(["표본 시각",num(received.tick)+"초 · #"+received.serial],
        ["표본 경과",num(p.tick-received.tick)+"초"],
        ["직전 표본 간격",sample.gap==null?"미확인":num(sample.gap)+"초"],
        ["온도 · 진동",received.temp+" °C · "+received.vibration+" mm/s"],
        ["소음 · 전력",received.noise+" dBA · "+received.power+" kW"],
        ["이상 점수",received.score+" / 100"]);
      note="부품 완료 시점의 불규칙 표본 · 1초 주기 예측 보류";
    }else if(sample)note="이 호기의 센서 표본 없음 · 예측 보류";
    return {details:detail,note};
  }

  function productionNotice(p,stations){
    if(!p)return "설비를 끌어서 이동하고 90°씩 회전하세요. 공정 순서는 아래 목록에서 확인할 수 있습니다.";
    const ops=p.ops, messages=[];
    if(ops?.hold)messages.push("#"+ops.hold+" 검사 보류 · 재작업 또는 폐기");
    if(ops?.reworking)messages.push("#"+ops.reworking+" 재작업");
    if(ops?.off)messages.push("비근무 시간");
    if(ops?.warehouse_full)messages.push("완제품 창고 포화");
    if(ops?.repairs.length>1){
      const waiting=ops.repairs[1],station=stations[waiting.index];
      messages.push("정비 대기 선두 · "+station.name+" "+(waiting.lane||1)+"호기 · "+(ops.off?"휴무 중":"기사가 앞선 작업 처리 중"));
    }
    if(ops?.starved||(p.status==="waiting"&&!ops?.hold))messages.push("자재 입고 대기");
    const receipt=ops?.receipts?.[0];
    if(receipt)messages.push(p.materials[receipt.index].name+" "+units(receipt.qty)+" 입고 예정 "+clock(receipt.at));
    let longest=0,who="",fullest;
    for(const s of stations){
      if(s.queue&&(!fullest||s.queue>fullest.queue))fullest=s;
      for(const l of s.lanes){
        if(l.queued>longest){
          longest=l.queued;
          who=s.name+" "+l.lane+"호기";
        }
      }
    }
    if(longest)messages.push("누적 기사 대기 최장 · "+who+" "+num(longest)+"초");
    if(fullest)messages.push("최대 대기열 · "+fullest.name+" "+units(fullest.queue));
    if(p.shipped)messages.push((p.shipped<p.target?"분할 출하 ":"출하 ")+units(p.shipped));
    return messages.join("　")||(ops?"정비 기사 대기 "+num(total(ops.queued))+"초 · 자재 대기 "+num(ops.stock_wait)+"초":"모의 운반 위치 · 실제 기계 치수와 이동 경로는 미확인");
  }

  function studioFrame(raw,config,{id,lane,paused,speed,care,history=false}){
    const p=raw.plant, ops=p?.ops;
    const stations=config.stations.map((spec,i)=>{
      const s=p?.stations[i]||spec;
      const n=config.ops?.parallel?.[spec.id];
      let lanes=s.lanes;
      if(!p)lanes=Array.from({length:Number.isInteger(n)&&n>=2&&n<=4?n:1},(_,j)=>({lane:j+1,state:"idle",progress:0,cycles:0}));
      else if(!lanes)lanes=[{lane:1,state:s.state,progress:s.progress,cycles:s.cycles,
        serial:s.serial,utilization:s.utilization,queued:ops?.queued?.[i],down:ops?.down?.[i]}];
      else if(Array.isArray(lanes[0]))lanes=lanes.map(([lane,serial,cycles,state,progress,down,queued,utilization])=>
        ({lane,serial,cycles,state,progress,down,queued,utilization}));
      if(care)lanes=lanes.map(l=>{
        const sample=care.machines?.find(m=>m.equipment_id===spec.id&&m.lane===l.lane)?.sample;
        return sample?{...l,sampleTick:sample.tick,score:sample.score}:l;
      });
      return {...spec,...s,index:i,lanes,rotation:spec.facing||0,risk:"unknown"};
    });
    const picked=stations.find(s=>s.id===id)||stations[0];
    const transfers=(p?.transfers||[]).map(t=>({
      ...t,trip_id:t.trip,phase:t.qty?"loaded":t.reserved?"pickup":"return"
    }));
    const counts={loaded:0,pickup:0,return:0};
    for(const t of transfers)counts[t.phase]++;
    const fleet=transport[config.ops?.transport]||"전용";
    const stats=p?[
      ["재공",units(p.wip)],["완제품 재고",units(p.finished)],["출하",units(p.shipped)],
      [fleet+" 운반차",counts.loaded+" 적재 · "+counts.pickup+" 배차 · "+counts.return+" 복귀"]
    ]:[
      ["공정",stations.length+"곳"],["설비",total(stations.map(s=>s.lanes.length))+"대"],
      ["목표",units(config.target)],["운반",fleet]
    ];
    const mes=raw.receipt?"MES 실적 수신 확인":raw.mes?"MES 실적 미전송":"독립 실행";
    return {
      source:"studio",transport:config.ops?.transport,run_id:raw.run_id,version:raw.rev,tick:p?.tick??0,paused:paused||p?.status!=="running",
      speed,selected:picked.id,lane:picked.lanes.some(l=>l.lane===lane)?lane:1,
      editable:!p&&!history,stations,buffers:[],transfers,materials:p?.materials||config.materials,
      shipped:p?.shipped??0,good:p?.good??0,rejected:p?.rejected??0,finished:p?.finished??0,
      inspectLane:(s,l)=>laneInfo(s,l,p,care,history),
      title:config.name,stats,notice:productionNotice(p,stations),
      meta:history?"설계 실험 기록":!p?"10 × 6 격자 · 설계 미리보기":mes+" · 시드 "+config.seed
    };
  }

  function totals(p){
    return {shipped:p.shipped,serviceWait:p.ops?total(p.ops.queued):null,stockWait:p.ops?.stock_wait??null};
  }

  window.createStudioTwin=()=>{
    let key=null,slot=1,run=null,care=null,requestId=0,reviewing=false,invalid=false,revision;
    const host=$("floor"),feet=host.nextElementSibling;
    const actions=document.createElement("div");
    actions.className="labTools";
    actions.style.cssText="padding:10px 14px;margin:0";
    actions.innerHTML='<button id="cycleSignal">호기별 측정 확인</button><a class="btn" href="/maintenance#cycle">정비 요청</a>';
    actions.hidden=true;
    feet.after(actions);

    function pause(){
      if(playing){toggle(false);render();}
      return busy;
    }
    function syncActions(enabled){
      actions.hidden=!enabled||!plant?.ops||reviewing;
      if(actions.hidden)return;
      const link=actions.querySelector("a");
      link.hidden=playing||plant.status==="completed"||invalid;
      if(!link.hidden)link.href="/maintenance?"+new URLSearchParams({
        run,equipment:selected,lane:key===selected?slot:1
      })+"#cycle";
      $("cycleSignal").disabled=!!care||invalid;
      put("cycleSignal",care?"측정 확인됨":playing?"멈추고 측정 확인":"호기별 측정 확인");
    }
    function rotate(id){
      const s=cfg.stations.find(s=>s.id===id);
      if(!s||plant||reviewing)return;
      modify(()=>{
        selected=id;tab="equipment";
        s.facing=((s.facing||0)+90)%360;
      });
    }
    function replay(raw,config){
      return studioFrame(raw,raw.config||config||cfg,{id:selected,lane:slot,paused:true,speed:1,history:true});
    }
    const view=window.mountTwin({
      source:"studio",host,select:selectStation,move:moveStation,rotate,pause,replay,
      conflict:stale,
      peer(source,version){
        if(!invalid&&source==="studio"&&typeof version==="string"&&version!==session.rev)
          stale("다른 탭에서 설계 실험이 변경되었습니다.");
      },
      onReplay(active){
        reviewing=active;
        if(active)pause();
        syncActions(view.enabled);
      },
      onToggle(enabled){
        feet.hidden=enabled;
        if(enabled)update();else{syncActions(false);updateFloor();}
      }
    });
    function stale(reason){
      invalid=true;
      requestId++;
      care=null;
      pause();
      syncActions(view.enabled);
      view.stale(!plant?(reason||"서버 연결을 확인하세요.")+" 현재 설계는 파일로 저장한 뒤 새로고침하세요.":reason);
    }
    function update(){
      if(run!==session.run_id){
        run=session.run_id;key=null;slot=1;
      }
      if(care&&care.rev!==session.rev)care=null;
      // A reopened renderer still needs the last local frame during a revision conflict.
      if(invalid){
        if(playing)toggle(false);
      }else if(revision!==session.rev){
        revision=session.rev;
        view.received?.();
      }
      if(!view.enabled)return;
      syncActions(true);
      view.update(studioFrame(session,cfg,{
        id:selected,lane:key===selected?slot:1,care,paused:!playing,speed:Number($("speed").value)
      }));
    }

    // Read historical cycle-end evidence only on explicit request, never poll 1 Hz.
    $("cycleSignal").onclick=async()=>{
      if(await pause()===false)return;
      if(view.reviewing||invalid||!view.enabled||!plant?.ops)return;
      const request=++requestId,rev=session.rev;
      $("cycleSignal").disabled=true;
      try{
        const response=await fetch("/api/studio-care",{signal:AbortSignal.timeout(15000)});
        const data=await response.json();
        if(request!==requestId||session.rev!==rev||view.reviewing||!view.enabled)return;
        if(!response.ok)throw Error(data.error||"정비 상태를 읽을 수 없습니다.");
        if(data.run_id!==run||data.rev!==rev||data.tick!==plant.tick){
          stale("다른 탭에서 설계 실험이 변경되었습니다.");
          return;
        }
        care=data;
        view.received?.();
        update();
      }catch(error){
        if(request===requestId&&session.rev===rev){
          if(error instanceof TypeError||error.name==="TimeoutError")stale();
          note(error.message,true);
        }
      }finally{
        if(request===requestId)syncActions(view.enabled);
      }
    };
    function comparison(previous){
      const old=previous||historyRows.find(item=>item.id!==run);
      if(!old)return "";
      const current=totals(plant);
      const diff=(a,b)=>a==null||b==null?"—":(a>b?"+":"")+num(a-b);
      const basis=previous?"같은 초기 조건 · 시드 "+cfg.seed:
        "초기 조건이 달라 직접 비교할 수 없습니다. 이전 시드 "+escapeHtml(old.cfg.seed)+" · 이번 시드 "+cfg.seed;
      const changes=previous?
        "출하 "+diff(current.shipped,old.shipped??old.good)+"개"+
        (current.serviceWait!=null&&old.serviceWait!=null?
          " · 정비 대기 "+diff(current.serviceWait,old.serviceWait)+"초 · 자재 대기 "+diff(current.stockWait,old.stockWait)+"초":""):"";
      return "<p>"+basis+"<br>"+changes+"</p>";
    }
    return {
      get enabled(){return view.enabled;},
      get reviewing(){return view.reviewing;},
      get invalid(){return invalid;},
      changed(rev){view.changed("studio",rev);},
      select(id,lane){key=id;slot=lane;},
      stats:()=>view.stats(),update,stale,totals,comparison
    };
  };

  // CSV provides discrete named events, no physical layout or telemetry.
  // Stable event indexes make arbitrary seeks independent of prior play order.
  window.createCsvTwin=(host,flags)=>{
    const labels={Generation:"생성",Entry:"진입",Exit:"이탈"};
    let events=[],sites=[],positions=new Map(),source,runId,pos=-1,counts,picked,tie,cache=[];
    const view=window.mountTwin({
      source:"csv",host,compact:true,
      select(id){picked=id;paint();},
      onToggle(on){if(on)paint();else release();}
    });
    function reset(rows,run,name){
      events=rows;source=name;runId="csv-"+run;
      release();pos=-1;picked=null;
    }
    function release(){sites=[];positions.clear();cache=[];}
    function indexSites(){
      events.forEach((row,index)=>{
        let site=positions.get(row.station);
        if(!site){
          site={id:"site"+sites.length,name:row.station,order:sites.length,indices:[]};
          positions.set(row.station,site);
          sites.push(site);
        }
        site.indices.push(index);
      });
    }
    function latest(site){
      let low=0,high=site.indices.length;
      while(low<high){
        const mid=(low+high)>>1;
        if(site.indices[mid]<=pos)low=mid+1;
        else high=mid;
      }
      return events[site.indices[low-1]];
    }
    function paint(){
      if(pos<0||!view.enabled)return;
      if(!sites.length)indexSites();
      const current=events[pos],site=positions.get(current.station);
      picked??=site.id;
      // Large files page by the active event instead of dropping locations.
      const page=Math.floor(site.order/60)*60,group=sites.slice(page,page+60);
      const cols=Math.min(10,Math.ceil(Math.sqrt(group.length*1.6)));
      const rows=Math.ceil(group.length/cols);
      const stations=group.map((s,i)=>{
        const event=latest(s);
        // At a shared instant highlight only records reached by this seek.
        const state=event?.ms===current.ms?(event.flags.length?"hold":"event"):"idle";
        const prev=cache[i];
        if(prev?.site===s&&prev.event===event&&prev.row.state===state)return prev.row;
        const details=event?[
          ["이벤트",labels[event.kind]+" · 원본 "+event.source+"행"],
          ["시각",event.timestamp],["주문",event.order],["부품",event.part],
          ["태그",event.tag],["수량",units(event.qty)],
          ["검토 사유",event.flags.map(f=>flags[f]).join(" · ")||"없음"]
        ]:[["이벤트","이 시각까지 기록 없음"]];
        const note="선택한 시점까지의 마지막 기록 · 위치와 기계 상태는 미측정";
        const row={id:s.id,name:s.name,kind:"marker",rotation:0,
          x:Math.round(4.5+(i%cols-(cols-1)/2)*Math.min(3,9/Math.max(1,cols-1))),
          y:Math.round(2.5+(Math.floor(i/cols)-(rows-1)/2)*Math.min(2,5/Math.max(1,rows-1))),
          state,progress:0,cycles:0,queue:0,risk:"unknown",details,note,
          lanes:[{lane:1,state,progress:0,cycles:0,details,note}]};
        cache[i]={site:s,event,row};
        return row;
      });
      const range=sites.length>60?" · 지점 "+(page+1)+"~"+(page+group.length)+" / "+sites.length:"";
      view.update({
        source:"csv",run_id:runId,row:current.source,tick:current.ms/1000,timeLabel:current.timestamp,paused:true,seek:true,speed:1,
        selected:picked,lane:1,editable:false,stations,buffers:[],transfers:[],materials:[],
        title:"공정 기록",meta:source+range,
        notice:(tie?tie+" · 현재 행까지의 지점을 강조합니다. 원본 순서이며 실제 선후 관계는 미확인입니다. ":"")+
          "지점은 첫 등장 순서로 배치한 도식입니다. 실제 위치·이동 경로·센서값은 제공되지 않습니다.",
        stats:[["현재 행",current.source],["시각",current.timestamp],["이벤트",labels[current.kind]],["검토 대상",counts.Review+"건"]]
      });
    }
    return {
      reset,
      update(index,totals,position){
        pos=index;counts=totals;tie=position;picked=null;
        paint();
      },
      destroy(){view.destroy();events=sites=[];positions.clear();}
    };
  };
})();
