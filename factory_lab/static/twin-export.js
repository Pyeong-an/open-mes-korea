// Render a *confirmed* frame through the existing geometry builder without
// creating a second WebGL context or reading interpolated GPU state.
(() => {
  "use strict";
  const compact=x=>!x||Number.isInteger(x*1e6)&&Math.abs(x)<10?x:+x.toPrecision(7);
  function pack(doc,binary,length){
    doc.buffers=[{byteLength:length}];
    const data=new Blob([JSON.stringify(doc)]);
    const size=(data.size+3)&~3;
    const words=(...values)=>{
      const view=new DataView(new ArrayBuffer(4*values.length));
      values.forEach((x,i)=>view.setUint32(4*i,x,true));
      return view;
    };
    return new Blob([words(0x46546c67,2,28+size+length,size,0x4e4f534a),data,
      " ".repeat(size-data.size),words(length,0x004e4942),...binary],{type:"model/gltf-binary"});
  }

  function build({scene,frame,model,meshes:unit},meta,scale,angle,identify){
    const art=window.twinModels;
    const nodes=[],meshes=[],materials=[],accessors=[],bufferViews=[],binary=[];
    const geometry=new Map(),styles=new Map(),parts=new Map();
    let bytes=0;
    const yTurn=a=>[0,-Math.sin(a/2),0,Math.cos(a/2)];
    if(scene.routes)Object.assign(meta,{transport:frame.transport||"dedicated",links:scene.routes.links});
    const root={name:"Factory Lab",children:[],extras:meta};
    if(scale!==1)root.scale=[scale,scale,scale];
    if(angle)root.rotation=yTurn(angle*Math.PI/180);
    nodes.push(root);
    const doc={asset:{version:"2.0",generator:"Factory Lab"},scene:0,scenes:[{nodes:[0]}],
      nodes,meshes,materials,accessors,bufferViews};
    function view(array,byteStride){
      binary.push(array);
      const i=bufferViews.push({buffer:0,byteOffset:bytes,byteLength:array.byteLength,
        byteStride,target:byteStride?34962:34963})-1;
      bytes+=array.byteLength;
      return i;
    }
    function base(kind){
      if(!geometry.has(kind)){
        const {vertices,indices}=unit[kind];
        const a={bufferView:view(vertices,24),componentType:5126,count:vertices.length/6,type:"VEC3"};
        const attributes={POSITION:accessors.length,NORMAL:accessors.length+1};
        accessors.push({...a,min:[-.5,-.5,-.5],max:[.5,.5,.5]},{...a,byteOffset:12});
        const index=accessors.push({bufferView:view(indices),componentType:5121,count:indices.length,type:"SCALAR"})-1;
        geometry.set(kind,{attributes,indices:index});
      }
      return geometry.get(kind);
    }
    function style(rgb,fx){
      const key=rgb*16+fx;
      if(!styles.has(key)){
        const linear=c=>compact(c<.04045?c/12.92:((c+.055)/1.055)**2.4);
        const color=[16,8,0].map(b=>linear(((rgb>>b)&255)/255));
        const material={pbrMetallicRoughness:{baseColorFactor:[...color,fx===4?.34:1],
          metallicFactor:fx===1?.42:.08,roughnessFactor:.58}};
        if(fx===4)Object.assign(material,{alphaMode:"BLEND",doubleSided:true});
        if(fx===2)material.emissiveFactor=color;
        styles.set(key,materials.push(material)-1);
      }
      return styles.get(key);
    }
    let current,baked;
    // Axis-aligned boxes share their normals and indices. A repeated body
    // needs one position stream per part, instead of a transform per copy.
    const positions=new Map();
    function box(material,x,y,z,w,h,d){
      const {indices,attributes}=base("box"),v=unit.box.vertices;
      const key=[x,y,z,w,h,d].join();
      if(!positions.has(key)){
        const p=new Float32Array(v.length/2);
        for(let i=0,j=0;i<v.length;i+=6){
          p[j++]=x+w*v[i];p[j++]=y+h*v[i+1];p[j++]=z+d*v[i+2];
        }
        positions.set(key,accessors.push({bufferView:view(p,12),componentType:5126,count:p.length/3,type:"VEC3",
          min:[x-w/2,y-h/2,z-d/2].map(compact),max:[x+w/2,y+h/2,z+d/2].map(compact)})-1);
      }
      const POSITION=positions.get(key);
      baked.push({attributes:{POSITION,NORMAL:attributes.NORMAL},indices,material});
    }
    const g=model((_,shape)=>({push(x,y,z,a,b,c,d,e,f,h,i,j,rgb,fx){
      if(shape==="ao")return;
      const material=style(rgb,fx),round=shape==="cylinder",key=material*2+round;
      const axis=!(b||c||d||f||h||i);
      if(baked&&axis&&!round)return box(material,x,y,z,a,e,j);
      if(!parts.has(key)){
        const primitive={...base(round?"cylinder":"box"),material};
        parts.set(key,meshes.push({primitives:[primitive]})-1);
      }
      const mesh=parts.get(key);
      current.push(axis?{mesh,scale:[compact(a),compact(e),compact(j)],translation:[compact(x),compact(y),compact(z)]}:
        {mesh,matrix:[a,b,c,0,d,e,f,0,h,i,j,0,x,y,z,1].map(compact)});
    }}));
    const templates=new Map(),counts=new Map();
    for(const {s} of scene.entries)counts.set(s.kind,(counts.get(s.kind)||0)+1);
    function share(key,count,draw){
      if(!templates.has(key)){
        const list=current;
        current=[];
        if(count>=8)baked=[];
        draw();
        if(baked?.length)current.push({mesh:meshes.push({primitives:baked})-1});
        baked=null;
        templates.set(key,current);
        current=list;
      }
      current.push(...templates.get(key));
    }
    function group(node,draw){
      current=[];
      g.begin();
      draw();
      if(!current.length)return;
      root.children.push(nodes.push(node)-1);
      node.children=current.map(part=>nodes.push(part)-1);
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
        if(k!==1)node.scale=[k,k,k];
        if(scene.csv)art.record(g,entry);
        else{
          share(null,scene.entries.length,()=>art.housing(g));
          share(s.kind,counts.get(s.kind),()=>art.machine(g,entry,true));
          art.activity(g,entry,Math.min(1,Math.max(0,Number(m.progress)||0)),entry.selected);
        }
      });
    }
    group({name:"Material flow"},()=>art.loads(g,frame,scene,scene.loads));
    return pack(doc,binary,bytes);
  }

  window.openTwinExport=({snapshot,root,reviewing})=>{
    const {scene,frame}=snapshot;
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
