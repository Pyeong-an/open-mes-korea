"use strict";

// WebGL2 renderer for the fixed cell, configurable plant and recorded events.
// The source owns every counter, position and clock. No polling or commands here.
window.createTwinGL = function createTwinGL(host, {select, move, lost}) {
  const art = window.twinModels, {sin,cos,abs,PI,min,max,hypot}=Math;
  const clamp=(n,a,b)=>min(b,max(a,n)), mix=(a,b,t)=>a+(b-a)*t;
  const root=document.createElement("div"), canvas=document.createElement("canvas");
  root.style.cssText="position:absolute;inset:0;overflow:hidden;isolation:isolate";
  canvas.style.cssText="width:100%;height:100%;display:block;touch-action:none;cursor:grab";
  canvas.setAttribute("role","img");
  canvas.setAttribute("aria-label","3D 공장 · 드래그로 회전 · Shift와 드래그로 이동 · 휠로 확대 · 두 번 눌러 초기화");
  // Stopped machines may display the last frame for hours, including while
  // the browser composites a full-page snapshot, without a continuous RAF.
  const gl=canvas.getContext("webgl2",{alpha:false,antialias:true,preserveDrawingBuffer:true,powerPreference:"low-power"});
  if(!gl) throw new Error("WebGL 2를 지원하지 않습니다.");
  // Cap fill cost only on CPU rasterizers. Text, controls and picking keep
  // their CSS resolution. Do not retain or transmit a device identifier.
  const info=gl.getExtension("WEBGL_debug_renderer_info");
  const software=/swiftshader|llvmpipe|software|basic render|swrast/i.test(
    gl.getParameter(info?info.UNMASKED_RENDERER_WEBGL:gl.RENDERER));
  const free=[], tracked=(kind,object)=>{
    if(!object)throw new Error("그래픽 자원 부족");
    free.push(()=>gl["delete"+kind](object));
    return object;
  };
  const base=`#version 300 es
    layout(location=0) in vec3 pos;
    layout(location=1) in vec3 normal;
    layout(location=2) in vec4 a;
    layout(location=3) in vec4 b;
    layout(location=4) in vec4 c;
    layout(location=5) in vec2 paint;
    uniform mat4 projection;
    mat3 axes(){return mat3(a.xyz,b.xyz,c.xyz);}
    vec3 world(){return axes()*pos+vec3(a.w,b.w,c.w);}
  `;
  const vert=base+`
    uniform mat4 sun;
    out vec3 n;
    out vec3 w;
    out vec3 local;
    out vec3 projected;
    flat out vec4 material;
    void main(){
      n=normalize(axes()*normal);
      w=world();
      local=pos;
      uvec3 channels=(uvec3(uint(paint.x))>>uvec3(16,8,0))&255u;
      material=vec4(vec3(channels)/255.,paint.y);
      projected=(sun*vec4(w,1.)).xyz*.5+.5;
      gl_Position=projection*vec4(w,1.);
    }
  `;
  const frag=`#version 300 es
    precision highp float;
    uniform highp sampler2DShadow shadowMap;
    uniform vec3 eye;
    uniform vec3 light;
    uniform float cell;
    in vec3 n;
    in vec3 w;
    in vec3 local;
    in vec3 projected;
    flat in vec4 material;
    out vec4 outColor;
    void main(){
      float mode=material.w;
      vec3 col=material.rgb;
      if(mode<0.){
        vec2 q=abs(local.xz)*2.;
        float r=dot(q*q,q*q);
        outColor=vec4(.04,.113,.178,-mode*(1.-smoothstep(.04,.86,r)));
        return;
      }
      if(mode==2.){outColor=vec4(col,1.);return;}
      vec3 normal=normalize(n);
      float incidence=dot(normal,light);
      float shadow=projected.x<=0.||projected.y<=0.||projected.x>=1.||projected.y>=1.?1.:
         texture(shadowMap,projected-vec3(0.,0.,.0005+.001*(1.-max(0.,incidence))));
      vec3 lightRGB=vec3(.648,.694,.738)+normal.y*.062+vec3(.38,.344,.283)*max(0.,incidence)*shadow;
      lightRGB+=vec3(.04,.057,.063)*max(0.,dot(normal,vec3(.694,.481,-.536)));
      if(mode==3.&&normal.y>.5) {
        vec2 scaled=w.xz/cell+vec2(.5);
        vec2 grid=abs(fract(scaled)-.5)/max(fwidth(scaled),vec2(.0001));
        col=mix(col,vec3(.524,.63,.674),.56*(1.-smoothstep(.0,.88,min(grid.x,grid.y))));
        col+=.017*max(0.,1.-.005*dot(w.xz,w.xz));
      }
      if(mode==6.&&fract((local.x+.5)*8.+(local.z+local.y)*.884)<.45)col=vec3(.14,.19,.224);
      float facing=max(0.,dot(normal,eye));
      float fresnel=pow(1.-min(1.,facing),4.);
      if(mode==4.){outColor=vec4(col*.78+.24,.122+fresnel*.35);return;}
      float h=max(0.,dot(normal,normalize(eye+light)));
      float spec=pow(h,32.)*(.09+mode*.017)*shadow;
      if(mode==1.) {
        vec3 ray=reflect(-eye,normal);
        spec+=.079*smoothstep(.24,.58,ray.y)+.15*pow(max(0.,1.-abs(ray.y+.09)),8.)+.094*fresnel;
      }
      vec3 radiance=col*lightRGB+spec+fresnel*.049;
      if(mode!=3.)radiance*=.834+.166*smoothstep(.0,.64,w.y);
      radiance=clamp(radiance,vec3(.0),vec3(1.12));
      radiance-=max(radiance-.928,vec3(0.))*.64;
      outColor=vec4(radiance,1.);
    }
  `;
  function program(v,f){
    const id=tracked("Program",gl.createProgram());
    for(const [type,src] of [[gl.VERTEX_SHADER,v],[gl.FRAGMENT_SHADER,f]]){
      const shader=gl.createShader(type);
      gl.shaderSource(shader,src);
      gl.compileShader(shader);
      if(!gl.getShaderParameter(shader,gl.COMPILE_STATUS))throw new Error(gl.getShaderInfoLog(shader));
      gl.attachShader(id,shader);
      gl.deleteShader(shader);
    }
    gl.linkProgram(id);
    if(!gl.getProgramParameter(id,gl.LINK_STATUS))throw new Error(gl.getProgramInfoLog(id));
    const u={id};
    for(const name of ["projection","sun","light","eye","cell","shadowMap"])
      u[name]=gl.getUniformLocation(id,name);
    return u;
  }
  const surface=program(vert,frag);
  const depth=program(base+"void main(){gl_Position=projection*vec4(world(),1.);}",
    "#version 300 es\nprecision mediump float;void main(){}");
  // Share indexed corners across all draws, including the GLB writer.
  function mesh(cylinder){
    const v=[], indices=[];
    if(cylinder){
      v.push(0,-.5,0,0,-1,0, 0,.5,0,0,1,0);
      for(let j=0;j<16;j++){
        const u=cos(j*PI/8),z=sin(j*PI/8);
        // Cap normals and radial normals differ at the same position.
        for(const side of [-1,1]){
          v.push(u/2,side/2,z/2, u,0,z, u/2,side/2,z/2, 0,side,0);
        }
        const a=2+j*4,b=2+((j+1)%16)*4;
        indices.push(a,a+2,b,b,a+2,b+2, 0,a+1,b+1, 1,b+3,a+3);
      }
    }else{
      for(let a=0;a<3;a++)for(const i of [-1,1]){
        const n=[0,0,0];n[a]=i;
        const offset=v.length/6;
        for(let j=0;j<4;j++){
          const p=[0,0,0];p[a]=i*.5;p[(a+1)%3]=i*((j&1)-.5);p[(a+2)%3]=(j>>1)-.5;
          v.push(...p,...n);
        }
        for(const j of [0,1,2,1,3,2])indices.push(offset+j);
      }
    }
    const vertices=new Float32Array(v), order=new Uint8Array(indices);
    function buffer(target,data){
      const buf=tracked("Buffer",gl.createBuffer());
      gl.bindBuffer(target,buf);
      gl.bufferData(target,data,gl.STATIC_DRAW);
      return buf;
    }
    return {vertices,indices:order,buf:buffer(gl.ARRAY_BUFFER,vertices),
      elements:buffer(gl.ELEMENT_ARRAY_BUFFER,order)};
  }
  const box=mesh(false),round=mesh(true),meshes={box,cylinder:round};
  let drawCalls=0,instances=0;
  function batch(mesh){
    const vao=tracked("VertexArray",gl.createVertexArray());
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,mesh.elements);
    const data=tracked("Buffer",gl.createBuffer());
    for(let i=0;i<6;i++){
      const per=i>=2;
      gl.bindBuffer(gl.ARRAY_BUFFER,per?data:mesh.buf);
      gl.vertexAttribPointer(i,i===5?2:per?4:3,gl.FLOAT,false,per?56:24,per?(i-2)*16:i*12);
      gl.enableVertexAttribArray(i);
      if(per)gl.vertexAttribDivisor(i,1);
    }
    // Static layers live on the GPU between bakes. Retain staging capacity
    // only for the moving layers that upload again on the next frame.
    const pool={values:null,count:0,allocated:0};
    pool.push=(x,y,z,xx,xy,xz,yx,yy,yz,zx,zy,zz,rgb,effect)=>{
      let i=pool.count*14,v=pool.values;
      if(!v||i===v.length){
        v=new Float32Array(i?i*2:max(14*8,pool.allocated/4));
        if(i)v.set(pool.values);
        pool.values=v;
      }
      v[i++]=xx;v[i++]=xy;v[i++]=xz;v[i++]=x;
      v[i++]=yx;v[i++]=yy;v[i++]=yz;v[i++]=y;
      v[i++]=zx;v[i++]=zy;v[i++]=zz;v[i++]=z;
      // Any 24-bit RGB value is exactly representable by a float32.
      v[i++]=rgb;v[i]=effect;
      pool.count++;
    };
    pool.upload=fixed=>{
      if(!pool.count&&!pool.allocated)return;
      const used=pool.count*14;
      gl.bindBuffer(gl.ARRAY_BUFFER,data);
      if(fixed){
        pool.allocated=used*4;
        if(used)gl.bufferData(gl.ARRAY_BUFFER,pool.values,gl.STATIC_DRAW,0,used);
        else gl.bufferData(gl.ARRAY_BUFFER,0,gl.STATIC_DRAW);
        pool.values=null;
      }else if(used){
        if(pool.allocated<pool.values.byteLength){
          pool.allocated=pool.values.byteLength;
          gl.bufferData(gl.ARRAY_BUFFER,pool.allocated,gl.DYNAMIC_DRAW);
        }
        gl.bufferSubData(gl.ARRAY_BUFFER,0,pool.values,0,used);
      }
    };
    pool.draw=()=>{
      if(!pool.count)return;
      gl.bindVertexArray(vao);
      gl.drawElementsInstanced(gl.TRIANGLES,mesh.indices.length,gl.UNSIGNED_BYTE,0,pool.count);
      drawCalls++; instances+=pool.count;
    };
    return pool;
  }

  function model(factory=batch){
    const boxes=factory(box,"box"), cylinders=factory(round,"cylinder");
    const ao=factory(box,"ao"),tint=factory(box,"tint");
    const layers=[boxes,cylinders,ao,tint];
    let X,Z,k,C,S;
    const m={
      layers,
      begin(x=0,z=0,scale=1,yaw=0,low=false){
        X=x;Z=z;k=scale;C=cos(yaw)*scale;S=sin(yaw)*scale;m.low=low;
      },
      b(x,y,z,w,h,d,color,fx=0,yaw=0){
        const u=yaw?C*cos(yaw)-S*sin(yaw):C, v=yaw?C*sin(yaw)+S*cos(yaw):S;
        (fx<0?ao:fx===4?tint:boxes).push(X+C*x-S*z,k*y,Z+S*x+C*z,
          u*w,0,v*w,0,k*h,0,-v*d,0,u*d,color,fx);
      },
      ao(x,z,w,d,alpha,y=.027){m.b(x,y,z,w,.0008,d,0,-alpha);},
      c(x,y,z,r,h,color,axis=1,fx=1){
        const px=X+C*x-S*z,pz=Z+S*x+C*z,u=C*2*r,v=S*2*r;
        if(axis===1)cylinders.push(px,k*y,pz,u,0,v,0,k*h,0,-v,0,u,color,fx);
        if(axis===2)cylinders.push(px,k*y,pz,u,0,v,-S*h,0,C*h,0,-k*2*r,0,color,fx);
        if(axis===0)cylinders.push(px,k*y,pz,0,-k*2*r,0,C*h,0,S*h,-v,0,u,color,fx);
      },
      r(x,y,z,a,b,c,r,color){
        const dx=(a-x)*C-(c-z)*S, dz=(a-x)*S+(c-z)*C, dy=k*(b-y);
        const h=hypot(dx,dy,dz),w=hypot(dx,dz),d=2*r*k;
        if(w<1e-6)return m.c(x,(b+y)/2,z,r,abs(b-y),color);
        const A=dz*d/w,B=-dx*d/w;
        cylinders.push(X+C*x-S*z+dx/2,k*y+dy/2,Z+S*x+C*z+dz/2,
          A,0,B,dx,dy,dz,-B*dy/h,(B*dx-A*dz)/h,A*dy/h,color,0);
      },
      clear(){for(const layer of layers)layer.count=0;},
      upload(fixed){for(const layer of layers)layer.upload(fixed);},
      draw(){boxes.draw();cylinders.draw();},
      shade(){ao.draw();tint.draw();}
    };
    return m;
  }
  const building=model(),motion=model();
  const fb=tracked("Framebuffer",gl.createFramebuffer()),shadow=tracked("Texture",gl.createTexture());
  gl.bindTexture(gl.TEXTURE_2D,shadow);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_COMPARE_MODE,gl.COMPARE_REF_TO_TEXTURE);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_COMPARE_FUNC,gl.LEQUAL);
  gl.bindFramebuffer(gl.FRAMEBUFFER,fb);
  gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.TEXTURE_2D,shadow,0);
  gl.drawBuffers([gl.NONE]);
  gl.readBuffer(gl.NONE);
  gl.bindFramebuffer(gl.FRAMEBUFFER,null);
  gl.enable(gl.CULL_FACE);
  gl.enable(gl.DEPTH_TEST);
  gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);

  let frame,scene,projection,sunMap,modeKey="",geometry="",frames=0;
  let width=0,height=0,px=1,texture=0,raf=0,dirty=true,rebuild=true;
  let bakedScale=0,shadowBakes=0,visibleMachines=0;
  let home=true,shift=0,previousTick=0;
  let running=true,visible=true,started=0,duration=0;
  let yaw=-.317,pitch=.533,zoom=1,target=[0,.58,0],panX=0,panY=0;
  let following=false,isolated=false,drag=null,pinch=null;
  const pointers=new Map(), buttons=new Map(), media=matchMedia("(prefers-reduced-motion: reduce)");
  function coords(frame,previous){
    const fixed=frame.source==="maintenance"||frame.source==="vision";
    const csv=frame.source==="csv", entries=[],layout=[];
    for(const [idx,s] of frame.stations.entries()){
      const x=fixed?(idx-1)*4.55:(s.x-4.5)*2.4,z=fixed?0:(s.y-2.5)*2.4;
      const lanes=s.lanes?.length?s.lanes:[s],count=lanes.length;
      const a=(s.rotation||0)*PI/180,C=cos(a),S=sin(a);
      layout.push({x,z,queue:s.queue});
      for (const [i,m] of lanes.entries()){
        const k=fixed?1:count===1?.894:.462;
        const dx=count>=3?((i%2)-.5)*1.083:0,dz=count>1?(((count===2?i:i>>1)-.5)*.932):0;
        const lane=m.lane||1, selected=s.id===frame.selected&&lane===(frame.lane||1);
        const key=s.id+"/"+lane;
        // A fixed-line workpiece leaves its input FIFO only when its cycle
        // completes. The in-process part is still the head of that buffer.
        const held=idx>0&&frame.buffers?.[idx-1]>0&&m.progress>0;
        const h=csv?(selected?1.941:["event","hold"].includes(m.state)?1.495:1.085):
          s.kind==="press"?3.12:s.kind==="pack"?2.68:2.59;
        // Determine interpolation continuity once per sample. Do not keep
        // a previous frame or interpolate between different workpieces.
        const prev=previous?.entries[entries.length],p=clamp(Number(m.progress)||0,0,1);
        const q=prev?.key===key&&prev.m.serial===m.serial&&prev.m.cycles===m.cycles&&
          (m.state==="busy"||m.state==="running"||m.state==="rework")&&
          prev.m.state===m.state&&prev.m.progress<p?prev.m.progress:p;
        entries.push({s,m,key,lane,selected,k,a,C,S,p,q,h:h*k,status:art.stateOf(s,m),
          x:x+dx*C-dz*S,z:z+dx*S+dz*C,
          hasPart:fixed?(idx===0?m.progress>0&&!!frame.tick:held):
            !!(m.serial!=null||["busy","blocked","rework","hold"].includes(m.state))});
      }
    }
    // Plant links connect the same coordinates as the deck. Empty returns
    // and pickup approaches aim at the source, not the loaded destination.
    const trips=frame.transfers||[];
    const loads=trips.map(tr=>{
      const x=(tr.x-4.5)*2.4,z=(tr.y-2.5)*2.4;
      const start=layout[tr.source]||{x:-13.2,z:1.2};
      const end=layout[tr.dest]||{x:13.2,z:1.2};
      const aim=tr.qty?end:start,origin=tr.qty?start:end;
      const here=hypot(aim.x-x,aim.z-z)<1e-6?origin:{x,z};
      return {x,z,qty:tr.qty,kind:tr.kind,angle:Math.atan2(aim.z-here.z,aim.x-here.x)};
    });
    // Keep the exact snapshot positions untouched by intermediate draws.
    let moving;
    if(previous)for(const [i,tr] of trips.entries()){
      const j=tr.trip_id==null?-1:previous.trips.findIndex(a=>a.trip_id===tr.trip_id&&
        a.phase===tr.phase&&a.qty===tr.qty&&a.serial===tr.serial);
      if(j<0)continue;
      const {x,z}=previous.loads[j];
      if(x===loads[i].x&&z===loads[i].z)continue;
      moving??=loads.slice();
      moving[i]={...loads[i],x0:x,z0:z};
    }
    // Include full-height stock shelves in sight and selection checks. Unlike
    // machines they may block a click but never receive it.
    const obstacles=fixed||csv?entries:entries.concat(art.racks);
    return {fixed,csv,entries,layout,trips,loads,moving,obstacles,width:fixed?14.76:29.09,depth:fixed?5.14:16.32};
  }

  function camera(angle,elev,xScale,yScale,look,dx=0,dy=0){
    const u=sin(angle),v=cos(angle),s=sin(elev),c=cos(elev);
    const eye=[u*c,s,v*c],right=[v,0,-u],up=[-u*s,c,-v*s];
    const mat=new Float32Array(16);
    mat[12]=dx;mat[13]=dy;mat[15]=1;
    for(let j=0;j<3;j++) {
      mat[4*j]=right[j]*xScale;
      mat[4*j+1]=up[j]*yScale;
      // Cover the opposite corner of the plant when focusing an edge lane.
      mat[4*j+2]=-eye[j]/32;
      for(let i=0;i<3;i++)mat[12+i]-=mat[4*j+i]*look[j];
    }
    return {mat,right,up,eye};
  }
  function project(x,y,z){
    const m=projection.mat;
    return [(1+m[0]*x+m[4]*y+m[8]*z+m[12])*width/2,
      (1-m[1]*x-m[5]*y-m[9]*z-m[13])*height/2,
      m[2]*x+m[6]*y+m[10]*z+m[14]];
  }
  const selected=()=>scene?.entries.find(e=>e.selected);
  function compose(){
    if(home) {
      const narrow=width<560&&height>width*.66;
      yaw=narrow?-1.124:scene.fixed?-.317:-.242;
      pitch=narrow?.8:scene.fixed?.553:.713;
    }
    const sel=selected();
    if(following&&sel)target=[sel.x,sel.k*1.288,sel.z];
    const a=abs(cos(yaw)),b=abs(sin(yaw));
    const w=scene.width*a+scene.depth*b;
    const d=(scene.width*b+scene.depth*a)*sin(pitch)+3.117*cos(pitch);
    // Reserve the right-hand camera toolbar on compact displays.
    shift=width<565?-24:0;
    px=min(max(1,width-12+shift*2)/w,(height-25)/d)*zoom*.954;
    projection=camera(yaw,pitch,px*2/width,px*2/height,target,(panX+shift)*2/width,-panY*2/height);
  }
  function level(e,scale=px){return e.k*scale<(frame.eco?58:36);}
  function included(e){return !isolated||e.selected;}
  function visibilityPass(){
    visibleMachines=0;
    for(const e of scene.entries){
      // Conservative relative to the complete tool sweep and selection marks.
      const [x,y]=project(e.x,1.5*e.k,e.z),r=2.5*px*e.k;
      e.inView=included(e)&&x>=-r&&y>=-r&&x<=width+r&&y<=height+r;
      if(e.inView)visibleMachines++;
      if(!scene.csv&&included(e)&&level(e)!==level(e,bakedScale))rebuild=true;
    }
  }
  function rebuildScene(){
    building.clear();
    building.begin(0,0,1,0,false);
    art.deck(building,scene,isolated);
    for(const e of scene.entries){
      if(!included(e))continue;
      building.begin(e.x,e.z,e.k,e.a,level(e));
      if(scene.csv)art.record(building,e,"building");
      else art.machine(building,e);
    }
    building.upload(true);

    // Bake occlusion from the fixed geometry. Articulated tools are lit against it.
    const size=frame.eco?768:1536;
    gl.bindTexture(gl.TEXTURE_2D,shadow);
    if(texture!==size){
      gl.texImage2D(gl.TEXTURE_2D,0,frame.eco?gl.DEPTH_COMPONENT16:gl.DEPTH_COMPONENT24,
        size,size,0,gl.DEPTH_COMPONENT,frame.eco?gl.UNSIGNED_SHORT:gl.UNSIGNED_INT,null);
      texture=size;
    }
    const mapSize=1.068*hypot(scene.width,scene.depth);
    sunMap=camera(-.85,1.023,2/mapSize,2/mapSize,[0,0,0]);
    gl.bindFramebuffer(gl.FRAMEBUFFER,fb);
    gl.viewport(0,0,size,size);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.useProgram(depth.id);
    gl.uniformMatrix4fv(depth.projection,false,sunMap.mat);
    gl.enable(gl.POLYGON_OFFSET_FILL);gl.polygonOffset(1.26,1);
    building.draw();
    gl.disable(gl.POLYGON_OFFSET_FILL);
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);
    bakedScale=px;shadowBakes++;
    rebuild=false;
  }
  function animate(t){
    motion.clear();
    motion.begin(0,0,1,0,!!frame.eco);
    let active=false;
    for(const e of scene.entries){
      if(!e.inView)continue;
      motion.begin(e.x,e.z,e.k,e.a,level(e));
      if(scene.csv){art.record(motion,e,"motion");continue;}
      if(e.p!==e.q)active=true;
      art.activity(motion,e,t<1?mix(e.q,e.p,t):e.p,e.selected);
    }
    motion.begin(0,0,1,0,!!frame.eco);
    if(!isolated){
      const {moving,loads}=scene;
      if(moving&&t<1){
        for(let i=0;i<moving.length;i++){
          const tr=moving[i];
          if(tr===loads[i])continue;
          tr.x=mix(tr.x0,loads[i].x,t);
          tr.z=mix(tr.z0,loads[i].z,t);
        }
        active=true;
      }
      art.loads(motion,frame,scene,t<1&&moving||loads);
    }
    if(drag?.machine&&drag.cell)art.corners(motion,(drag.cell[0]-4.5)*2.4,(drag.cell[1]-2.5)*2.4,
      2.358,2.358,drag.invalid?0xff4428:0x04d2a1,.142);
    motion.upload();
    return active;
  }
  function label(e){
    const b=document.createElement("button");
    b.type="button";
    b.style.cssText="position:absolute;left:0;top:0;box-sizing:border-box;display:block;height:26px;min-height:0;"+
      "padding:0 8px;border-radius:7px;white-space:nowrap;letter-spacing:0;font:bold 12px/24px system-ui,sans-serif;"+
      "cursor:pointer;overflow:hidden;text-overflow:ellipsis;box-shadow:0 3px 10px #0c20331a";
    const id=e.s.id,lane=e.lane;
    b.addEventListener("click",()=>select(id,lane));
    buttons.set(e.key,b);
    root.append(b);
    return b;
  }
  function rank(e){
    if(e.selected)return 4;
    if(e.status[0]===0xff4131)return 3;
    if(e.status[2]==="!"||["queued","down","repair","repairing","hold"].includes(e.m.state))return 2;
    return e.m.state==="event"?1:0;
  }
  function labels(){
    const used=new Set(),placed=[];
    const sorted=scene.entries.slice().sort((a,b)=>rank(b)-rank(a));
    for (const e of sorted) {
      if(!e.inView)continue;
      if(!rank(e)&&((e.lane>1&&e.k*px<43)||width<460&&!scene.fixed))continue;
      const [x,y]=project(e.x,e.h,e.z);
      if(x<0||y>height||x>width||y< -55)continue;
      // A label floating on a nearer machine is actively misleading. Use the
      // same oriented hit volumes as pointer selection, without GPU readback.
      if(cast(e.x,e.h*.63,e.z,projection.eye)!==e)continue;
      const [color,status,symbol]=e.status;
      const compact=width<595||(!scene.fixed&&px*e.k<53&&!e.selected);
      const wide=compact?min(103,width/3-6):min(169,width*.275);
      const lift=sin(pitch)*px*e.k*(scene.csv?.59:.86);
      const top=clamp(y-31-lift,x-wide/2<min(161,width*.36)?51:5,height-(x-wide/2<270?66:30));
      const left=clamp(x-wide/2,4,width-wide-4+(top<273?-56:0));
      if(x<left-4||x>left+wide+4)continue;
      if(placed.some(b=>left<b[0]+b[2]&&left+wide>b[0]&&abs(b[1]-top)<28))continue;
      placed.push([left,top,wide]);
      const b=buttons.get(e.key)||label(e);
      used.add(e.key);
      const name=e.s.name+(e.s.lanes?.length>1?" "+e.lane:"");
      const text=symbol+" "+name+(compact||scene.csv?"":" · "+status);
      const value=[text,status,wide,e.selected,color].join("|");
      if(b.dataset.content!==value){
        b.dataset.content=value;
        b.textContent=text;b.title=name+" · "+status;
        b.setAttribute("aria-label",b.title);
        b.setAttribute("aria-pressed",String(e.selected));
        b.style.maxWidth=wide+"px";
        b.style.color=e.selected?"#fff":"#163849";
        b.style.background=e.selected?"#143444":"#fffffff2";
        b.style.border="1px solid "+(e.selected?"#0b2937":"#bccdd4");
        b.style.borderLeft="4px solid #"+color.toString(16).padStart(6,"0");
      }
      b.style.transform="translate("+Math.round(left+wide/2)+"px,"+Math.round(top)+"px) translateX(-50%)";
    }
    for (const [key,b] of buttons)if(!used.has(key)){b.remove();buttons.delete(key);}
  }

  function render(now){
    raf=0;
    if(!running||!visible||document.hidden||!scene||width<35||height<45)return;
    if(dirty){compose();visibilityPass();}
    if(rebuild)rebuildScene();
    const ratio=duration?clamp((now-started)/duration,0,1):1;
    const moving=animate(ratio);
    gl.viewport(0,0,canvas.width,canvas.height);
    gl.clearColor(.897,.93,.947,1);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    gl.useProgram(surface.id);
    gl.uniformMatrix4fv(surface.projection,false,projection.mat);
    gl.uniformMatrix4fv(surface.sun,false,sunMap.mat);
    gl.uniform3fv(surface.light,sunMap.eye);
    gl.uniform3fv(surface.eye,projection.eye);
    gl.uniform1f(surface.cell,scene.fixed?1.136:2.4);
    gl.uniform1i(surface.shadowMap,0);
    building.draw(); motion.draw();
    gl.depthMask(false);gl.enable(gl.BLEND);
    building.shade();motion.shade();
    gl.disable(gl.BLEND);gl.depthMask(true);
    if(dirty)labels();
    frames++;dirty=false;
    if(moving&&ratio<1)raf=requestAnimationFrame(render);
    else duration=0;
  }
  function request(){
    dirty=true;
    if(!raf&&running&&visible&&!document.hidden)raf=requestAnimationFrame(render);
  }
  function resize(){
    width=host.clientWidth;height=host.clientHeight;
    const budget=software?(frame?.eco?380000:450000):(frame?.eco?550000:2100000);
    const dpr=min(devicePixelRatio||1,frame?.eco?1:2,Math.sqrt(budget/max(1,width*height)));
    const w=max(1,Math.round(width*dpr)),h=max(1,Math.round(height*dpr));
    if(canvas.width!==w||canvas.height!==h) {
      if(canvas.width!==w)canvas.width=w;
      if(canvas.height!==h)canvas.height=h;
      dirty=true;
      // ResizeObserver runs after animation callbacks. Draw in this same
      // presentation frame before the cleared default buffer reaches screen.
      cancelAnimationFrame(raf);raf=0;
      render(performance.now());
    }else request();
  }
  function resetView(){
    home=true;zoom=1;
    target=[0,scene?.fixed?.564:.72,0];
    panX=panY=0;
    if(isolated)rebuild=true;
    isolated=following=false;request();
  }
  function update(next){
    if(!running)return;
    const key=JSON.stringify([next.source,next.run_id]);
    const reset=key!==modeKey;
    const shape=JSON.stringify([next.source,!!next.eco,next.stations.map(s=>
      [s.id,s.x,s.y,s.kind,s.rotation,s.lanes?.length]),isolated&&[next.selected,next.lane]]);
    const changed=shape!==geometry;
    const dt=next.tick-previousTick;
    previousTick=next.tick;
    if(frame&&!changed&&!reset&&!next.paused&&!next.seek&&!media.matches&&dt>0&&dt<=4){
      started=performance.now();
      duration=clamp(1000*dt/max(.25,next.speed||1),46,940);
    }else duration=0;
    if(reset||changed)rebuild=true;
    geometry=shape;modeKey=key;
    const retarget=following&&(changed||frame.selected!==next.selected||frame.lane!==next.lane);
    const routes=next.source==="studio"?(changed?art.routes(next.stations):scene.routes):null;
    frame=next;scene=coords(next,duration?scene:null);scene.routes=routes;
    if(reset){drag=pinch=null;pointers.clear();resetView();}
    else if(retarget)focus(frame.selected,frame.lane);
    if(changed)resize();else request();
  }
  // Prefer the operator side. In a bank of parallel machines, check several
  // sight lines to the working area before choosing a side and elevation.
  function viewpoint(e){
    const face=-e.a;
    if(isolated||scene.fixed||scene.csv)return [face-.317,.419];
    let best=-1,pose;
    for(const tilt of [.419,.81,1.23]){
      for(const offset of [-.317,.317,-.93,.93,-1.65,1.65,PI-.317,PI+.317]){
        const angle=face+offset;
        const eye=[sin(angle)*cos(tilt),sin(tilt),cos(angle)*cos(tilt)];
        let score=0;
        for(const dx of [0,-.68,.68])for(const y of [.74,1.45,2]){
          if(cast(e.x+dx*e.k*e.C,y*e.k,e.z+dx*e.k*e.S,eye)===e)score++;
        }
        if(score>best){best=score;pose=[angle,tilt];}
        if(score===9)return pose;
      }
    }
    return pose;
  }
  function focus(id,lane=1){
    if(!scene)return;
    const e=scene.entries.find(e=>e.s.id===id&&e.lane===lane);
    if(!e)return;
    const old=following;
    following=home=false;
    zoom=1;panX=panY=0;
    target=[e.x,1.28*e.k,e.z];
    [yaw,pitch]=viewpoint(e);
    compose();
    zoom=clamp(min(width/4.14,height/4.44)/(px*e.k),1,18);
    following=old;
    request();
  }
  function topView(){
    resetView();home=false;yaw=0;pitch=PI/2;request();
  }
  function zoomBy(factor,x=width/2+shift,y=height/2,dx=0,dy=0){
    const next=clamp(zoom*factor,.53,18);
    if(!following){
      panX+=dx+(x-width/2-shift-panX)*(1-next/zoom);
      panY+=dy+(y-height/2-panY)*(1-next/zoom);
    }
    zoom=next;request();
  }
  function command(kind){
    const e=selected();
    if(!e)return;
    if(kind==="rotate"){home=false;yaw+=PI/2;request();return;}
    if(kind==="isolate"){
      if(isolated)return resetView();
      isolated=true;following=true;rebuild=true;
    }else if(kind==="follow"){
      following=!following;
      if(!following)return;
    }else return;
    focus(e.s.id,e.lane);
  }

  // Orthographic selection ray: test oriented bounding boxes, nearest hit wins.
  function ray(x,y){
    const u=(x-width/2-panX-shift)/px,v=(height/2+panY-y)/px;
    return target.map((t,i)=>t+projection.right[i]*u+projection.up[i]*v);
  }
  function pick(x,y){
    return cast(...ray(x,y),projection.eye);
  }
  function cast(x,y,z,[ex,ey,ez]){
    const px=x+52*ex,py=y+52*ey,pz=z+52*ez;
    let hit=null,depth=Infinity;
    for(const e of scene.obstacles){
      if(!included(e))continue;
      // Camera elevation is strictly positive. Clip vertically first.
      let a=max(0,(py-e.h)/ey),b=min(depth,py/ey);
      if(a>b)continue;
      const {C,S}=e,u=px-e.x,v=pz-e.z;
      for(let i=0;i<2&&a<=b;i++){
        const o=i?v*C-u*S:u*C+v*S,d=i?S*ex-C*ez:-C*ex-S*ez;
        const r=i?e.d||.829*e.k:e.w||1.115*e.k;
        if(abs(d)<1e-8){
          if(abs(o)>r)b=-1;
        }else{
          const enter=(-r-o)/d,leave=(r-o)/d;
          a=max(a,min(enter,leave));b=min(b,max(enter,leave));
        }
      }
      if(a<=b){depth=a;hit=e;}
    }
    return hit?.s?hit:null;
  }
  function cell(x,y){
    const [a,h,c]=ray(x,y),[u,v,w]=projection.eye;
    return [Math.round((a-h*u/v)/2.4+4.5),Math.round((c-h*w/v)/2.4+2.5)];
  }
  function position(ev){
    const rect=canvas.getBoundingClientRect();
    return [ev.clientX-rect.left,ev.clientY-rect.top];
  }
  function spread(){
    const [a,b]=pointers.values();
    return {x:(a[0]+b[0])/2,y:(a[1]+b[1])/2,gap:max(1,hypot(a[0]-b[0],a[1]-b[1]))};
  }
  canvas.onpointerdown=ev=>{
    if(!projection)return;
    canvas.setPointerCapture(ev.pointerId);
    const [x,y]=position(ev);
    pointers.set(ev.pointerId,[x,y]);
    if(pointers.size>=2){pinch=spread();drag=null;return;}
    const hit=pick(x,y),pan=ev.shiftKey||ev.button!==0;
    drag={x,y,left:panX,top:panY,machine:hit&&frame.editable&&!pan,hit,pan,angle:yaw,tilt:pitch};
    canvas.style.cursor="grabbing";
  };
  canvas.onpointermove=ev=>{
    if(!projection)return;
    const [x,y]=position(ev);
    if(!pointers.has(ev.pointerId)){
      canvas.style.cursor=pick(x,y)?"pointer":"grab";return;
    }
    pointers.set(ev.pointerId,[x,y]);
    if(pointers.size>=2){
      const next=spread();
      zoomBy(next.gap/pinch.gap,pinch.x,pinch.y,next.x-pinch.x,next.y-pinch.y);
      pinch=next;return;
    }
    if(!drag)return;
    const dx=x-drag.x,dy=y-drag.y;
    if(!drag.moved&&hypot(dx,dy)<4)return;
    drag.moved=true;
    if(drag.machine){
      drag.cell=cell(x,y);
      const [u,v]=drag.cell;
      drag.invalid=u<0||u>9||v<0||v>5||frame.stations.some(s=>
        s.id!==drag.hit.s.id&&s.x===u&&s.y===v);
    }else if(drag.pan){
      panX=drag.left+dx;panY=drag.top+dy;following=false;
    }else{
      home=false;yaw=drag.angle-dx*.009;pitch=clamp(drag.tilt+dy*.006,.126,PI/2);
    }
    request();
  };
  canvas.onpointerup=ev=>{
    const d=drag;
    drag=null;pointers.delete(ev.pointerId);canvas.style.cursor="grab";
    pinch=pointers.size>=2?spread():null;
    if(!d)return;
    if(d.machine&&d.cell&&!d.invalid&&frame.editable)move?.(d.hit.s.id,...d.cell);
    else if(!d.moved&&d.hit)select(d.hit.s.id,d.hit.lane);
    request();
  };
  canvas.onpointercancel=canvas.onlostpointercapture=ev=>{
    if(!pointers.delete(ev.pointerId))return;
    drag=null;pinch=pointers.size>=2?spread():null;canvas.style.cursor="grab";request();
  };
  root.onwheel=ev=>{
    const delta=ev.deltaY*(ev.deltaMode===1?16:ev.deltaMode===2?height:1);
    ev.preventDefault();zoomBy(Math.exp(-clamp(delta,-240,240)*.0018),...position(ev));
  };
  canvas.oncontextmenu=ev=>ev.preventDefault();
  canvas.ondblclick=resetView;
  const lostContext=ev=>{
    ev.preventDefault();
    if(running){destroy();lost?.();}
  };
  canvas.addEventListener("webglcontextlost",lostContext);
  root.append(canvas);host.append(root);
  const resizeObserver=new ResizeObserver(resize);
  resizeObserver.observe(host);
  const intersection=new IntersectionObserver(([e])=>{
    visible=e.isIntersecting;
    visibility();
  });
  intersection.observe(host);
  function visibility(){
    if(document.hidden||!visible){
      cancelAnimationFrame(raf);raf=0;duration=0;
    }else request();
  }
  document.addEventListener("visibilitychange",visibility);
  function stats(){
    return {frames,drawCalls,instances,machines:scene?.entries.length||0,width:canvas.width,height:canvas.height,
      resources:free.length,software,active:!!raf,visible,following,isolated,visibleMachines,shadowBakes,
      shadowBits:texture===768?16:24,stagingBytes:motion.layers.reduce((n,l)=>n+(l.values?.byteLength||0),0),
      bufferBytes:[...building.layers,...motion.layers].reduce((n,l)=>n+l.allocated,0)};
  }
  function destroy(){
    if(!running)return;
    running=false;
    cancelAnimationFrame(raf);raf=0;
    document.removeEventListener("visibilitychange",visibility);
    canvas.removeEventListener("webglcontextlost",lostContext);
    resizeObserver.disconnect();intersection.disconnect();
    buttons.clear();pointers.clear();root.remove();
    gl.bindVertexArray(null);gl.useProgram(null);
    for (const release of free.splice(0).reverse()) release();
    if(!gl.isContextLost())gl.getExtension("WEBGL_lose_context")?.loseContext();
    scene=frame=null;
  }
  resize();
  return {update,resetView,topView,focus,zoomBy,command,destroy,stats,
    snapshot:()=>({scene,frame,model,meshes})};
};
