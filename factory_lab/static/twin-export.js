// Render a *confirmed* frame through the existing geometry builder without
// creating a second WebGL context or reading interpolated GPU state.
(() => {
  "use strict";
  const compact=x=>Number(x.toPrecision(7));
  function pack(doc,binary){
    const length=binary.reduce((n,a)=>n+a.byteLength,0);
    doc.buffers=[{byteLength:length}];
    const data=new TextEncoder().encode(JSON.stringify(doc));
    const size=(data.length+3)&~3;
    const out=new Uint8Array(28+size+length),w=new DataView(out.buffer);
    const word=(i,v)=>w.setUint32(i,v,true);
    word(0,0x46546c67); word(4,2); word(8,out.length);
    word(12,size); word(16,0x4e4f534a);
    out.set(data,20); out.fill(32,20+data.length,20+size);
    word(20+size,length); word(24+size,0x004e4942);
    let offset=28+size;
    for(const array of binary){
      out.set(new Uint8Array(array.buffer,array.byteOffset,array.byteLength),offset);
      offset+=array.byteLength;
    }
    return new Blob([out],{type:"model/gltf-binary"});
  }

  function build({scene,frame,model,vertices},meta,scale,angle,identify){
    const art=window.twinModels;
    const {nodes,meshes,materials,accessors,bufferViews}={
      nodes:[], meshes:[], materials:[], accessors:[], bufferViews:[]
    };
    const binary=[],geometry=new Map(),styles=new Map(),parts=new Map();
    const yTurn=a=>[0,-Math.sin(a/2),0,Math.cos(a/2)];
    if(scene.routes)Object.assign(meta,{transport:frame.transport||"dedicated",links:scene.routes.links});
    const root={name:"Factory Lab",children:[],extras:meta};
    if(scale!==1)root.scale=[scale,scale,scale];
    if(angle)root.rotation=yTurn(angle*Math.PI/180);
    nodes.push(root);
    const doc={asset:{version:"2.0",generator:"Factory Lab"},scene:0,scenes:[{nodes:[0]}],
      nodes,meshes,materials,accessors,bufferViews};
    function attributes(shape){
      if(geometry.has(shape))return geometry.get(shape);
      const v=vertices(shape==="cylinder");
      const a={bufferView:bufferViews.length,componentType:5126,count:v.length/6,type:"VEC3"};
      bufferViews.push({buffer:0,byteOffset:binary.reduce((n,b)=>n+b.byteLength,0),
        byteLength:v.byteLength,byteStride:24,target:34962});
      binary.push(v);
      const attr={POSITION:accessors.length,NORMAL:accessors.length+1};
      accessors.push({...a,min:[-.5,-.5,-.5],max:[.5,.5,.5]},{...a,byteOffset:12});
      geometry.set(shape,attr);
      return attr;
    }
    function part(shape,rgb,fx){
      const kind=shape==="tint"?"box":shape;
      const style=rgb*16+fx,key=style*2+(kind==="box");
      if(parts.has(key))return parts.get(key);
      if(!styles.has(style)){
        const linear=c=>compact(c<.04045?c/12.92:((c+.055)/1.055)**2.4);
        const color=[16,8,0].map(b=>linear(((rgb>>b)&255)/255));
        const material={pbrMetallicRoughness:{baseColorFactor:[...color,shape==="tint"?.34:1],
          metallicFactor:fx===1?.42:.08,roughnessFactor:.58}};
        if(shape==="tint")Object.assign(material,{alphaMode:"BLEND",doubleSided:true});
        if(fx===2)material.emissiveFactor=color;
        styles.set(style,materials.push(material)-1);
      }
      const primitive={attributes:attributes(kind),material:styles.get(style)};
      const mesh=meshes.push({primitives:[primitive]})-1;
      parts.set(key,mesh);
      return mesh;
    }

    let current;
    // The AO layer contains translucent contact shadows, not physical parts.
    const g=model((_,shape)=>({push(x,y,z,a,b,c,d,e,f,h,i,j,rgb,fx){
      if(shape==="ao")return;
      const matrix=[a,b,c,0,d,e,f,0,h,i,j,0,x,y,z,1].map(compact);
      current.children.push(nodes.push({mesh:part(shape,rgb,fx),matrix})-1);
    }}));
    function group(node,draw){
      current=node;
      node.children=[];
      const index=nodes.push(node)-1;
      g.begin();
      draw();
      if(node.children.length)root.children.push(index);
      else nodes.pop();
    }
    group({name:"Floor"},()=>art.deck(g,scene));
    for(const entry of scene.entries){
      const {s,m,lane,x,z,k,a}=entry;
      const station=frame.stations.indexOf(s)+1;
      const ref=scene.csv?s.id:"S"+station;
      const extras={station:ref,lane,state:m.state,selected:entry.selected};
      if(!scene.csv){
        if(identify)extras.stationId=s.id;
        Object.assign(extras,{kind:s.kind,cycles:m.cycles,progress:m.progress,risk:m.risk??s.risk,
          quality:s.quality,sampleTick:m.sampleTick??s.sampleTick,score:m.score??s.score});
      }
      const node={name:ref+"-"+lane,extras,translation:[x,0,z]};
      if(a)node.rotation=yTurn(a);
      group(node,()=>{
        g.begin(0,0,k,0,false);
        if(scene.csv)art.record(g,entry);
        else{
          art.machine(g,entry);
          art.activity(g,entry,Math.min(1,Math.max(0,Number(m.progress)||0)),entry.selected);
        }
      });
    }
    group({name:"Material flow"},()=>art.loads(g,frame,scene,scene.loads));
    return pack(doc,binary);
  }

  window.openTwinExport=({stage,root,reviewing,stale})=>{
    if(stale||root.querySelector("dialog.tw-export"))return;
    const snapshot=stage.snapshot(),{scene,frame}=snapshot;
    if(!scene?.entries.length)return;
    const [a,b]=scene.layout;
    const length=b&&!scene.csv?Math.hypot(a.x-b.x,a.z-b.z):0;
    const row=scene.csv?frame.row:undefined;
    const mode=scene.csv?"events":reviewing?"history":frame.editable?"design":!frame.run_id?"preview":
      frame.paused?"paused":"simulation";
    const stamp=scene.csv?row+"행":frame.tick+"초";
    const d=document.createElement("dialog");
    d.className="tw-export";
    d.setAttribute("aria-label","3D 장면 저장");
    d.innerHTML=`<form>
      <strong>3D 장면 저장</strong><p></p>
      <section><label><span>첫 두 공정 중심 간 거리 (m)</span>
        <input name="span" type="number" min="0.01" max="10000" step="any"></label>
      <label><span>배치 회전 (°)</span><input name="turn" type="number" min="-360" max="360" value="0" required step="any"></label>
      <small>거리 입력 시 전체를 같은 비율로 조정합니다. 기계 형상과 이동 경로는 예시입니다.</small>
      <label><input type="checkbox" name="ids"> 설비 ID와 실행 ID 포함</label></section>
      <small></small><div role="alert"></div>
      <footer><button type="button">취소</button><button type="submit">GLB 저장</button></footer>
    </form>`;
    const form=d.querySelector("form"),{span,turn,ids}=form.elements;
    const title={events:"공정 기록",history:"과거 기록",design:"설계",preview:"준비",paused:"일시정지",simulation:"가동"};
    form.querySelector("p").textContent=title[mode]+" · "+stamp+" · "+scene.entries.length+
      (scene.csv?"개 지점":"대")+" · GLB 2.0";
    form.querySelector("section").hidden=scene.csv;
    span.closest("label").hidden=!length;
    span.placeholder="예시 "+compact(length);
    form.querySelector("form > small").textContent=scene.csv?
      "현재 페이지의 지점 배치와 행 번호만 담습니다. 지점명·절대 시각은 제외되며 위치는 임의입니다.":
      "저장 창을 연 시점의 전체 장면과 설비별 상태를 이 기기에 저장합니다. 공유 전 배치와 생산 정보가 포함되어도 되는지 확인하세요.";
    d.onclose=()=>d.remove();
    form.querySelector("button").onclick=()=>d.close();
    form.onsubmit=ev=>{
      ev.preventDefault();
      if(!form.reportValidity())return;
      const measured=!!length&&span.value!=="", angle=scene.csv?0:turn.valueAsNumber;
      const scale=measured?span.valueAsNumber/length:1;
      const identify=!scene.csv&&ids.checked;
      const meta={source:frame.source,mode,tick:scene.csv?undefined:frame.tick,row,
        runId:identify?frame.run_id:undefined,version:identify?frame.version:undefined,
        geometry:"illustrative",scale:measured?"user-reference":"illustrative",
        referenceMeters:measured?span.valueAsNumber:undefined,yawDegrees:angle};
      try{
        const file=build(snapshot,meta,scale,angle,identify);
        const url=URL.createObjectURL(file);
        try{
          const link=document.createElement("a");
          link.href=url;link.download=`factory-${frame.source}-${mode}-${row??frame.tick}.glb`;
          link.click();
        }finally{setTimeout(()=>URL.revokeObjectURL(url),3000);}
        d.close();
      }catch{
        form.querySelector("[role=alert]").textContent="장면을 저장할 수 없습니다. 창을 닫고 다시 시도하세요.";
      }
    };
    root.append(d);
    d.showModal();
  };
})();
