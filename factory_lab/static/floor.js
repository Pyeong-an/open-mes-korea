// Factory Lab layout viewport. Coordinates (x,y) are floor cells, z is elevation.
// All machine details are projected in world space; labels stay readable at any zoom.
window.createPlantFloor = function createPlantFloor(host, {select, move}) {
  const {cos, sin, PI, abs, hypot, min, max} = Math;
  const clamp = (x, a, b) => min(b, max(a, x));
  const el = document.createElement("div");
  el.style.cssText = "position:absolute;inset:0;isolation:isolate;overflow:hidden;touch-action:none";
  const prevPosition = host.style.position;
  if (getComputedStyle(host).position === "static") host.style.position = "relative";
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "display:block;height:100%;width:100%;cursor:grab";
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "공장 배치도. 설비를 선택하고 편집할 때 끌거나 방향키로 옮기세요.");
  host.append(el); el.append(canvas);
  const display = canvas.getContext("2d", {alpha:false});
  const backdrop = window.labPower.backdrop(display);
  let ctx = display;
  const mobileMotion = matchMedia("(prefers-reduced-motion: reduce)");
  const light="#f6fbfc", steel="#acbfce", gray="#7891a4", navy="#29445a",
        ink="#1c3348", teal="#12b6a4", sand="#dfa56a", gold="#ffb332";
  const signals={busy:"#08b39b",blocked:"#f4952b",starved:"#8394a8",idle:"#8496ab",done:"#3c79da",
                 down:"#cb4736",off:"#657186",hold:"#b86622",rework:"#8757bc"};
  const status={busy:"가동",blocked:"적체",starved:"투입 대기",idle:"대기",done:"완료",
                down:"정비 중",off:"비근무",hold:"품질 보류",rework:"재작업"};
  const raw = {x:-1,y:3}, shipping = {x:10,y:3};
  // Orthographic projection. The camera looks across the front left corner.
  const C=cos(.33), S=sin(.33), P=sin(.74), Q=cos(.74);
  const project = (x,y,z=0) => [x*C+y*S, (y*C-x*S)*P-z*Q];
  const depth = ({x,y}) => y*C-x*S;
  let width,height,dpr,scale,originX,originY,panX=0,panY=0,zoom=1;
  let config,state,selected,editable,drag,hover=null,visible=true,raf=0,last=0;
  let stations=[], buttons=[], hits=[], motion=null, dirty=true, labelsDirty=true;
  const screen = (x,y,z=0) => {
    const [u,v] = project(x-4.5,y-2.5,z);
    return [originX+scale*u,originY+scale*v];
  };
  function cell(px,py) {
    const a=(px-originX)/scale,b=(py-originY)/scale/P;
    return {x:clamp(Math.round(a*C-b*S+4.5),0,9), y:clamp(Math.round(a*S+b*C+2.5),0,5)};
  }
  const shades=new Map();
  function tint(col,k) {
    let palette=shades.get(col);
    if(!palette){palette=new Map();shades.set(col,palette);}
    if(!palette.has(k)){
      const value=parseInt(col.slice(1),16);
      const rgb=[value>>16,(value>>8)&255,value&255].map((n,i)=>
        Math.round(k*n+(k>1?255-n:8+i*30)*abs(k-1)));
      palette.set(k,"rgb("+rgb.join(",")+")");
    }
    return palette.get(k);
  }
  function face(x0,y0,x1,y1,x2,y2,x3,y3,col) {
    ctx.beginPath();
    ctx.moveTo(x0,y0);ctx.lineTo(x1,y1);ctx.lineTo(x2,y2);ctx.lineTo(x3,y3);
    ctx.closePath();ctx.fillStyle=col;ctx.fill();
  }
  function segment(a,b) {
    ctx.moveTo(a[0]*C+a[1]*S,(a[1]*C-a[0]*S)*P-(a[2]||0)*Q);
    ctx.lineTo(b[0]*C+b[1]*S,(b[1]*C-b[0]*S)*P-(b[2]||0)*Q);
  }
  function line(a,b,col,w=.02) {
    ctx.beginPath();segment(a,b);
    ctx.strokeStyle=col;ctx.lineWidth=w;ctx.stroke();
  }
  // Project the base once. The lid is the same four corners shifted up,
  // so a cuboid doesn't need a new array for every corner and face.
  function box(x,y,z,w,d,h,col) {
    const l=x-w/2,b=y-d/2,rise=h*Q;
    const x0=l*C+b*S,y0=(b*C-l*S)*P-z*Q;
    const x1=x0+d*S,y1=y0+d*C*P;
    const x2=x1+w*C,y2=y1-w*S*P;
    const x3=x0+w*C,y3=y0-w*S*P;
    if(!h)return face(x0,y0,x1,y1,x2,y2,x3,y3,col);
    face(x0,y0,x1,y1,x1,y1-rise,x0,y0-rise,tint(col,.72));
    face(x1,y1,x2,y2,x2,y2-rise,x1,y1-rise,tint(col,.94));
    face(x0,y0-rise,x1,y1-rise,x2,y2-rise,x3,y3-rise,tint(col,1.12));
  }
  function tile(x,y,w,d,col,z=0) {
    box(x,y,z,w,d,0,col);
  }
  const fades=new Map();
  function shadow(x,y,w,d,a=.35) {
    ctx.save();ctx.translate(...project(x,y));ctx.transform(C,-S*P,S,C*P,0,0);ctx.scale(w,d);
    if(!fades.has(a)){
      const fade=ctx.createRadialGradient(0,0,.14,0,0,1);
      fade.addColorStop(0,"rgba(23,53,78,"+a+")");fade.addColorStop(1,"rgba(23,53,78,0)");
      fades.set(a,fade);
    }
    ctx.fillStyle=fades.get(a);ctx.fillRect(-1,-1,2,2);ctx.restore();
  }
  function post(x,y,z,r,h,col) {
    const [a,b]=project(x,y,z),top=b-Q*h;
    const highlight=ctx.createLinearGradient(a-r,0,a+r,0);
    highlight.addColorStop(0,tint(col,.66));highlight.addColorStop(.55,col);
    highlight.addColorStop(1,tint(col,.76));
    ctx.fillStyle=highlight;ctx.beginPath();
    ctx.ellipse(a,b,r,r*P,0,0,PI);ctx.ellipse(a,top,r,r*P,0,PI,2*PI);ctx.fill();
    ctx.fillStyle=tint(col,1.17);ctx.beginPath();ctx.ellipse(a,top,r,r*P,0,0,2*PI);ctx.fill();
  }
  function label(x,y,z,s,size,col) {
    ctx.save();ctx.translate(...project(x,y,z));ctx.transform(C,-S*P,0,Q,0,0);
    ctx.scale(.01,.01);ctx.fillStyle=col;ctx.font="bold "+(size*100)+"px Arial";
    ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(s,0,0);ctx.restore();
  }
  function local(x,y,draw,k=1){
    ctx.save();ctx.translate(...project(x,y));ctx.scale(k,k);draw();ctx.restore();
  }
  function carton(x,y,z,k=1){
    box(x,y,z,.4*k,.38*k,.34*k,sand);
    box(x,y,z+.07*k,.406*k,.08*k,.276*k,"#f0c790");
    box(x-.04*k,y+.19*k,z+.11*k,.18*k,.01*k,.11*k,light);
    for(let i=0;i<4;i++)line([x+(-.1+i*.04)*k,y+.2*k,z+.13*k],
      [x+(-.1+i*.04)*k,y+.2*k,z+.2*k],ink,.014*k);
  }
  function pallet(x,y,z){
    for(const j of [-.35,0,.35])box(x+j,y,z,.11,.74,.1,"#bd8855");
    for(let i=0;i<4;i++)box(x,y-.31+i*.2,z+.1,.97,.15,.045,"#efc692");
  }
  function warehouse(){
    for(const y of [.13,1.6]){
      shadow(-1.1,y,1.1,1);
      for(const x of [-1.55,-.65])for(const j of [-.62,.62])box(x,y+j,0,.075,.075,1.47,navy);
      for(const z of [.1,.76]){
        box(-1.1,y,z,.98,1.37,.09,"#fa9625");
        for(const j of [-.4,0,.4])for(const x of [-.88,-1.32]){
          if(z>.5&&x< -1&&j===.4&&y>1)continue;
          carton(x,y+j,z+.1,.98);
        }
      }
      for(const j of [-.66,.66])box(-1.1,y+j,1.42,.98,.075,.08,gold);
      for(const x of [-1.55,-.65])box(x,y+.62,0,.075,.075,1.47,navy);
      for(const x of [-1.55,-.65])box(x,y+.62,0,.1,.1,.24,gold);
    }
    shadow(-1.04,3.01,.9,.77);
    pallet(-1.04,3,0);
    for(const y of [2.85,3.17])for(const x of [-.84,-1.25]){
      post(x,y,.14,.173,.33,steel);post(x,y,.46,.115,.02,ink);
    }
    // A parked amber forklift, forks towards the receiving rack.
    const x=-1.04;
    shadow(x,4.66,1.02,1.34);
    for(const dx of [-.22,.22])box(x+dx,3.86,.07,.09,.85,.055,ink);
    box(x,4.88,.16,.78,1.04,.38,gold);
    for(const j of [4.52,5.18])for(const dx of [-.37,.37])box(x+dx,j,.04,.13,.32,.33,ink);
    box(x,4.99,.54,.45,.19,.29,navy);
    for(const dx of [-.29,.29])for(const y of [4.5,5.12])box(x+dx,y,.51,.05,.05,.57,navy);
    box(x,4.82,1.07,.79,.86,.09,gold);
    for(const dx of [-.25,.25])box(x+dx,4.26,.055,.076,.12,1.32,ink);
    box(x,4.24,1.22,.61,.13,.09,ink);
    box(x,5.4,.23,.54,.04,.07,"#de5e32");
  }
  function shippingBay(count){
    // Loading dock with a white box van and glazed cab.
    const x=10.11;
    shadow(x,.96,1.06,2.27);
    box(x,1,.19,1.06,2.63,.17,navy);
    for(const y of [.22,1.91])for(const dx of [-.5,.5])box(x+dx,y,.03,.15,.43,.44,ink);
    box(x,.58,.37,1.12,1.86,1.25,light);
    box(x-.568,.59,.62,.02,1.85,.18,teal);
    box(x,1.93,.38,1.09,.88,.52,teal);
    box(x,1.91,.9,1.04,.78,.4,navy);
    for(const dx of [-.49,.49])box(x+dx,2.28,.84,.07,.07,.49,teal);
    box(x,1.89,1.3,1.12,.95,.082,teal);
    box(x,2.385,.48,.53,.035,.27,ink);
    for(const dx of [-.39,.39])box(x+dx,2.39,.58,.19,.045,.13,"#fff9cb");
    box(x,2.41,.28,1.12,.09,.13,navy);
    for(const y of [3.3,4.52]){
      shadow(x,y,.88,.8);
      pallet(x,y,0);
      const pieces=min(6,max(0,count-(y>4?6:0)));
      for(let i=0;i<pieces;i++)carton(x+(i%2?-.21:.21),y+(i%4>=2?.2:-.2),.15+.35*Math.floor(i/4));
    }
  }
  // Small scale-independent paths avoid retaining another canvas bitmap.
  const gridX=new Path2D(),gridY=new Path2D();
  for(let j=-26;j<=26;j++){
    gridX.moveTo(...project(j,-26));gridX.lineTo(...project(j,26));
    gridY.moveTo(...project(-26,j));gridY.lineTo(...project(26,j));
  }
  const tiles=[new Path2D(),new Path2D()],centres=new Path2D();
  for(let x=0;x<10;x++)for(let y=0;y<6;y++){
    tiles[(x+y)%2].rect(x-.488,y-.488,.976,.976);
    centres.rect(x-.0275,y-.0275,.055,.055);
  }
  function ground(){
    ctx.strokeStyle="#7899ac18";ctx.lineWidth=.014;
    ctx.stroke(gridX);ctx.stroke(gridY);
    shadow(4.5,2.87,9,5,.28);
    box(4.5,2.45,-.22,12.84,6.89,.2,"#b7cad7");
    box(4.5,2.45,-.05,12.84,6.89,.06,"#dce7ed");
    for(const x of [-1.17,10.17])tile(x,2.59,1.36,6.44,"#cbdbe4");
    ctx.save();ctx.transform(C,-S*P,S,C*P,0,0);
    ctx.fillStyle="#e2ebf0";ctx.fill(tiles[0]);
    ctx.fillStyle="#e6eef2";ctx.fill(tiles[1]);
    if(editable){ctx.fillStyle="#7392a863";ctx.fill(centres);}
    ctx.restore();
    for(const x of [-.49,9.49]){
      for(const y of [.86,4.93])tile(x,y,.055,y<2?3.06:1.62,"#ffffff");
      for(let j=0;j<8;j++)line([x-.08,2.49+j*.19],[x+.08,2.6+j*.19],j%2?navy:gold,.094);
    }
    for(const x of [1,4,7])for(let j=0;j<3;j++){
      const i=x+j*.21;
      line([i,5.58],[i+.09,5.68],gray,.038);line([i,5.78],[i+.09,5.68],gray,.038);
    }
    line([-.4,5.49],[9.4,5.49],"#ffffff",.047);
    // Rear industrial facade, spaced columns and translucent glazing.
    box(4.5,-.87,0,12.84,.125,1.31,"#dbe7ed");
    for(let i=0;i<6;i++){
      const x=-.85+i*2.14;
      box(x,-.78,.48,1.85,.032,.68,gray);
      for(let j=0;j<4;j++) {
        const p=x-.67+j*.45;
        box(p,-.755,.53,.414,.018,.58,"#b3d1df");
        line([p-.204,-.735,.84],[p+.204,-.735,.84],"#8caabb",.025);
      }
    }
    box(4.5,-.767,.17,12.84,.05,.08,"#54b6b9");
    for(let i=0;i<7;i++)box(-1.85+i*2.12,-.75,0,.099,.25,1.43,gray);
    box(4.5,-.84,1.32,12.91,.22,.075,"#a4bac7");
  }
  function route(a,b){
    const dx=b.x-a.x,dy=b.y-a.y,length=hypot(dx,dy);
    if(!length) return;
    const point=(at,across=0)=>[a.x+(dx*at-dy*across)/length,a.y+(dy*at+dx*across)/length];
    const ends=[point(.2),point(length-.2)];
    ctx.lineCap="butt";
    line(...ends,"#a6bac8",.47);
    line(...ends,"#c9d8e1",.425);
    line(...ends,"#ecf5f8",.34);
    ctx.beginPath();
    for(let i=.47;i<length-.32;i+=.19)segment(point(i,-.135),point(i,.135));
    ctx.strokeStyle="#a3baca";ctx.lineWidth=.022;ctx.stroke();
    const n=max(1,Math.round(length/1.45));
    for(let i=0;i<n;i++){
      const p=length*(i+.5)/n;
      line(point(p-.14),point(p+.14),"#ecf5f8",.295);
      line(point(p-.08,-.13),point(p+.063),"#31897f",.044);
      line(point(p-.08,.13),point(p+.063),"#31897f",.044);
    }
  }

  function motorLamp(x,y,z,colour) {
    post(x,y,z,.025,.19,ink);
    post(x,y,z+.18,.066,.24,navy);
    post(x,y,z+.23,.07,.145,colour);
  }
  function part(x,y,z){
    post(x,y,z,.19,.11,steel);
    post(x,y,z+.105,.151,.026,light);
    post(x,y,z+.13,.09,.015,ink);
  }
  function robot(t,colour){
    // Two-link arm with fixed link lengths and a moving vertical gripper.
    const f=(1-cos(2*PI*t))/2;
    const a=[-.47,-.27,.95],b=[-.07+.56*f,.12,1.15+.18*sin(2*PI*t)**2];
    const v=b.map((p,i)=>p-a[i]), distance=hypot(...v);
    const up=v.map((p,i)=>(i===2?1:0)-p*v[2]/(distance*distance));
    const bend=Math.sqrt(.62*.62-distance*distance/4)/hypot(...up);
    const mid=a.map((p,i)=>p+v[i]/2+up[i]*bend);
    post(-.47,-.27,.62,.24,.111,ink);
    post(-.47,-.27,.73,.19,.24,colour);
    ctx.lineCap="round";
    line(a,mid,navy,.257); line(a,mid,colour,.21);
    line(mid,b,ink,.193); line(mid,b,light,.146);
    for(const p of [a,mid,b]){
      const [u,w]=project(...p);
      for(const [r,c] of [[.146,navy],[.094,colour],[.044,light]]){
        ctx.beginPath();ctx.arc(u,w,r,0,PI*2);ctx.fillStyle=c;ctx.fill();
      }
    }
    ctx.lineCap="butt";
    const [x,y,z]=b;
    post(x,y,z-.22,.065,.19,ink);
    box(x,y,z-.27,.27,.12,.07,colour);
    for(const s of [-.115,.115])box(x+s,y,z-.4,.039,.095,.14,ink);
    if(t>.075&&t<.47)part(x,y,z-.485);
  }
  const rollers=new Path2D();
  for(let i=0;i<13;i++){
    const x=-.716+i*.118;
    rollers.moveTo(...project(x,-.082,.67));rollers.lineTo(...project(x,.34,.67));
  }
  function equipment(kind,t,busy,colour,index){
    const paint=kind==="cut"||kind==="assemble"?gold:teal;
    const travel=busy?(1-cos(t*2*PI))/2:0;
    // Bolted cabinet, two access doors and a row of support rollers.
    for(const x of [-.56,.56])for(const y of [-.34,.34])post(x,y,.015,.085,.09,ink);
    box(0,0,.092,1.34,.91,.09,navy);
    box(0,0,.18,1.37,.95,.35,light);
    box(0,.48,.17,1.37,.04,.053,paint);
    line([0,.483,.225],[0,.483,.53],steel,.018);
    for(const x of [-.064,.064])box(x,.49,.34,.027,.026,.12,ink);
    for(let j=0;j<4;j++)box(.47,.48,.27+j*.05,.235,.035,.022,gray);
    label(-.4,.497,.36,String(index+1).padStart(2,"0"),.182,navy);
    box(0,0,.522,1.48,1.05,.095,navy);
    box(.02,.126,.619,1.59,.438,.049,ink);
    const shift=((t*4)%1)*.082;
    ctx.save();ctx.translate(C*shift,-S*P*shift);
    ctx.strokeStyle=gray;ctx.lineWidth=.065;ctx.stroke(rollers);ctx.restore();
    if(kind==="feed"){
      box(-.16,-.23,.63,.96,.51,.13,navy);
      for(let i=0;i<3;i++)post(-.464+i*.32,-.228,.747,.144,.58-i*.11,steel);
      for(let i=0;i<3;i++)post(-.464+i*.32,-.228,1.317-i*.11,.075,.019,ink);
      for(const x of [-.68,.37])box(x,-.223,.7,.068,.5,.69,teal);
      box(-.15,-.43,1.39,1.14,.113,.087,teal);
      for(const x of [-.54,.01,.54])part(x+.09*travel,.18,.676);
    }else if(kind==="assemble"){
      part(.43,.14,.676);
      robot(t,paint);
    }else if(kind==="press"){
      for(const x of [-.51,.51]){
        box(x,-.24,.62,.18,.33,.94,steel);
        post(x,.24,.64,.065,.8,steel);
      }
      part(0,.18,.674);
      box(0,0,1.306-.29*travel,.27,.3,.41,navy);
      box(0,.053,1.234-.29*travel,.8,.6,.105,teal);
      box(0,-.023,1.47,1.39,.94,.282,light);
      box(0,.458,1.48,1.39,.043,.09,teal);
      box(0,.46,1.619,.44,.056,.086,navy);
      post(0,-.046,1.75,.21,.13,teal);
      post(0,-.046,1.88,.149,.06,navy);
    }else if(kind==="cut"){
      box(0,-.26,.645,1.1,.38,.79,steel);
      box(0,-.208,1.2,1.17,.35,.26,paint);
      box(.09,.126,.68,1.47,.28,.092,steel);
      const [u,v]=project(0,.1,1.12-.224*travel);
      ctx.save();ctx.translate(u,v);ctx.transform(C,-S*P,0,Q,0,0);
      ctx.rotate(t*PI*4);
      for(const [r,c] of [[.395,gray],[.33,light],[.118,navy],[.06,gold]]){
        ctx.fillStyle=c;ctx.beginPath();ctx.arc(0,0,r,0,2*PI);ctx.fill();
      }
      for(let i=0;i<14;i++){
        ctx.rotate(PI/7);
        ctx.fillStyle=ink;ctx.fillRect(0,.34,.054,.075);
      }
      ctx.restore();
      box(0,.209,1.12-.224*travel,.89,.2,.433,paint);
      for(let i=0;i<4;i++)line([-.326+.18*i,.321,1.19-.224*travel],
        [-.248+.18*i,.321,1.43-.224*travel],ink,.077);
    }else if(kind==="inspect"){
      box(0,-.34,.622,.153,.14,.974,steel);
      box(0,-.054,1.529,.21,.79,.12,navy);
      box(0,.115,1.3,.474,.45,.34,teal);
      post(0,.115,1.16,.15,.17,ink);
      post(0,.115,1.112,.123,.05,"#5ef1e0");
      part(0,.12,.672);
      face(...project(-.1,.12,1.115),...project(.1,.12,1.115),...project(.36,.12,.704),
        ...project(-.36,.12,.704),"#38f8d77a");
      line([-.3,-.048+.31*travel,.829],[.3,-.048+.31*travel,.829],"#10e2c4",.038);
      // A pass/fail monitor.
      box(.4,.407,.542,.06,.067,.362,ink);
      box(.4,.406,.78,.49,.1,.409,navy);
      box(.4,.463,.85,.423,.037,.28,ink);
      for(let i=0;i<5;i++)box(.255+i*.074,.487,.89,.041,.024,
        .065+.13*abs(sin(3*t+i)),teal);
    }else{
      box(-.53,-.218,.625,.128,.224,.822,steel);
      box(.53,-.218,.625,.128,.224,.822,steel);
      box(0,-.218,1.457,1.31,.46,.159,teal);
      box(0,.055,1.372-.19*travel,.20,.60,.19,navy);
      const [u,v]=project(.07,-.114,1.789);
      for(const [r,c] of [[.257,sand],[.13,light],[.083,navy]]){
        ctx.fillStyle=c;ctx.beginPath();ctx.arc(u,v,r,0,PI*2);ctx.fill();
      }
      carton(.6*(t-.5),.16,.68,1.28);
    }
    if(kind!=="inspect")motorLamp(.645,-.348,.76,colour);
    else motorLamp(-.566,-.39,.756,colour);
  }
  function vehicle({kind,qty}){
    shadow(0,0,.54,.45);
    box(0,0,.036,.537,.391,.11,ink);
    box(0,0,.128,.642,.458,.129,gold);
    box(0,0,.252,.541,.413,.05,navy);
    box(0,.233,.157,.252,.029,.047,"#fff2ba");
    if(!qty)return;
    if(kind==="raw")post(0,0,.3,.18,.246,steel);
    else if(kind==="finished")carton(0,0,.3,.93);
    else part(0,0,.3);
  }
  function frameMark(x,y,k,colour) {
    tile(x,y,1.68*k,1.32*k,colour+"19");
    for(const a of [-1,1])for(const b of [-1,1]){
      const v=[x+.84*k*a,y+.66*k*b];
      line(v,[x+.47*k*a,v[1]],colour,.055);
      line(v,[v[0],y+.38*k*b],colour,.055);
    }
  }
  function density(i) {
    const {x,y}=stations[i];
    const near=stations.some((s,j)=>i!==j&&max(abs(s.x-x),abs(s.y-y))===1);
    return near||x===0||x===9?.68:1;
  }
  function laneCount(s) {
    const count=config.ops?.parallel?.[s.id];
    return Number.isInteger(count)&&count>=2&&count<=4?count:1;
  }
  // Each group keeps one moving/selection target and one shared shuttle dock.
  const positions={
    2:[[-.435,0],[.435,0]],
    3:[[-.445,-.37],[.445,-.37],[0,.43]],
    4:[[-.445,-.37],[.445,-.37],[-.445,.41],[.445,.41]]
  };
  function bank(s,info,prev,ratio,count) {
    const row=positions[count], z=count===2?.535:.462;
    box(0,0,.012,1.73,1.4,.053,"#c8dce5");
    for(const [i,[x,y]] of row.entries()){
      const lane=info.lanes?.[i], shade=editable?teal:signals[lane?.state]||gray;
      line([-.85,0,.067],[x,y,.067],shade,.056);
      line([.85,0,.067],[x,y,.067],shade,.056);
    }
    // Orthographic depth order, from the back right corner.
    for(const i of (count===2?[1,0]:count===3?[1,0,2]:[1,0,3,2])){
      const [x,y]=row[i],lane=info.lanes?.[i],prior=prev?.lanes?.[i];
      const shade=editable?teal:signals[lane?.state]||gray;
      let phase=lane?.progress||0;
      if(prior&&prior.serial===lane?.serial&&phase>=prior.progress){
        phase=prior.progress+(phase-prior.progress)*ratio;
      }
      const running=lane?.state==="busy"||lane?.state==="rework";
      local(x,y,()=>equipment(s.kind,phase,running,shade,i),z);
    }
  }
  function invalid(i,x,y){
    return stations.some((s,j)=>i!==j&&s.x===x&&s.y===y);
  }
  function badge(text,x,y) {
    const [px,py]=screen(x,y);
    ctx.fillStyle="#577285";ctx.font="600 "+(width<550?9:11)+"px 'Malgun Gothic',sans-serif";
    ctx.textAlign="center";ctx.textBaseline="middle";
    ctx.fillText(text,px,py);
  }

  function placeLabels(layout){
    const small=width<600, used=[];
    const outlines=layout.map((s,i)=>{
      const [cx,cy]=screen(s.x,s.y,.75),r=scale*density(i);
      return {cx,cy,r};
    });
    const sorted=layout.map((_,i)=>i).sort((a,b)=>Number(layout[b].id===selected)-Number(layout[a].id===selected));
    hits=[];
    for(const i of sorted){
      const s=layout[i],b=buttons[i],k=density(i);
      const level=({feed:1.42,cut:1.65,assemble:1.93,press:1.92,inspect:1.68,pack:2.08})[s.kind]||1.6;
      const [x,y]=screen(s.x,s.y,level*k);
      const active=s.id===selected,hot=active||hover===i;
      const anchor=screen(s.x,s.y,.68*k);
      hits.push({i,x:anchor[0],y:anchor[1],z:depth(s),radius:max(16,scale*k*.86)});
      const compact=small||stations.length>8;
      const count=laneCount(s), multiple=count>1;
      const labelWidth=(compact?(hot?76:28):min(133,(s.name.length*11+37)))+(multiple?24:0);
      // Anchor labels above their machine, avoiding nearby equipment whenever
      // space allows. The actual machine remains a drag target as well.
      let bx,by,best=Infinity;
      for(const shift of [0,-26,26,-48,48,-72,72]){
        for(let step=0;step<4;step++){
          const u=clamp(x+shift,labelWidth*.5+3,width-labelWidth*.5-3);
          const v=max(26,y-(small?6:12)-step*27);
          let cost=abs(u-x)+abs(y-v);
          for(const l of used){
            if(abs(l.y-v)<27&&abs(l.x-u)<(l.w+labelWidth)*.5+3)cost+=500;
          }
          outlines.forEach(({cx,cy,r},j)=>{
            if(i!==j&&abs(cy-v+12)<.87*r+12&&abs(cx-u)<.74*r+labelWidth*.5)cost+=82;
          });
          if(cost<best){best=cost;bx=u;by=v;}
        }
      }
      const show=x>=0&&x<width&&anchor[1]>0&&anchor[1]<height+40;
      if(show)used.push({x:bx,y:by,w:labelWidth});
      b.lead={bx,by,x,y,show,hot};
      b.current=null;
      const visibleText=(compact&&!hot?String(i+1):s.name)+(multiple?" ×"+count:"");
      if(b.caption.textContent!==visibleText)b.caption.textContent=visibleText;
      if(b.track.childElementCount!==(multiple?count:0)){
        b.track.replaceChildren();
        if(multiple)for(let j=0;j<count;j++){
          const meter=document.createElement("i");
          meter.style.cssText="flex:1;background:"+teal+";height:4px;border-radius:2px";
          b.track.append(meter);
        }
      }
      b.node.setAttribute("aria-pressed",String(active));
      b.node.dataset.station=s.id;
      Object.assign(b.node.style,{left:bx+"px",top:by+"px",visibility:show?"visible":"hidden",
        color:hot?"#fff":ink,background:hot?navy:"#fffffffa",borderColor:hot?navy:"#c6d7e1",
        fontSize:small?"10px":"12px",maxWidth:labelWidth+"px",cursor:editable?"grab":"pointer",
        padding:compact?"4px 5px":"6px 9px",paddingBottom:multiple?"9px":compact?"4px":"6px",zIndex:hot?3:1});
    }
    hits.sort((a,b)=>b.z-a.z);
  }
  function drawLabels(layout){
    // Collision avoidance depends on layout and camera, not on animation.
    if(labelsDirty){placeLabels(layout);labelsDirty=false;}
    for(let i=0;i<buttons.length;i++){
      const b=buttons[i],{bx,by,x,y,show,hot}=b.lead;
      const current=state?.stations?.[i]?.state||"idle";
      const hue=editable?teal:(signals[current]||gray);
      if(show&&by<y){
        ctx.lineWidth=1;ctx.strokeStyle=hot?"#00867b":"#748e9d";
        ctx.beginPath();ctx.moveTo(bx,by);ctx.lineTo(x,y);ctx.stroke();
        ctx.fillStyle=hue;ctx.beginPath();ctx.arc(x,y,2.35,0,2*PI);ctx.fill();
      }
      const lanes=state?.stations?.[i]?.lanes;
      const summary=lanes?.map(l=>l.lane+"호기 "+(l.serial?"#"+l.serial+" ":"")+
        status[l.state]+" "+Math.round(l.progress*100)+"%").join(", ")||"";
      if(b.current!==current+summary){
        b.current=current+summary;
        b.dot.style.background=hue;
        Array.from(b.track.children).forEach((meter,j)=>{
          const lane=lanes?.[j], shade=signals[lane?.state]||teal;
          const fill=lane?max(6,Math.round(lane.progress*100)):100;
          meter.style.background=lane?.state==="busy"||lane?.state==="rework"?
            `linear-gradient(to right,${shade} ${fill}%,#bfcfd6 ${fill}%)`:shade;
        });
        const count=laneCount(layout[i]);
        b.node.title=(i+1)+". "+layout[i].name+(count>1?" · 병렬 "+count+"대":"")+
          " · "+(editable?"드래그로 이동":summary||status[current]||"대기");
        b.node.setAttribute("aria-label",b.node.title);
      }
    }
  }
  function prepareLabels(){
    while(buttons.length>stations.length)buttons.pop().node.remove();
    while(buttons.length<stations.length){
      const i=buttons.length,node=document.createElement("button");
      const caption=document.createElement("span"),dot=document.createElement("i");
      node.type="button";
      node.style.cssText="position:absolute;transform:translate(-50%,-100%);border:1px solid;"+
        "font-weight:600;font-family:inherit;display:flex;gap:5px;align-items:center;"+
        "white-space:nowrap;border-radius:7px;box-shadow:0 2px 6px #1d3f5620;line-height:1.1";
      caption.style.cssText="text-overflow:ellipsis;overflow:hidden;min-width:0";
      dot.style.cssText="width:6px;height:6px;border-radius:50%;flex:none";
      const track=document.createElement("span");
      track.style.cssText="position:absolute;bottom:2px;left:6px;right:6px;display:flex;gap:2px";
      node.append(dot,caption,track);el.append(node);
      node.onclick=e=>{if(!e.detail)select(stations[i].id);};
      node.onkeydown=e=>{
        const delta={ArrowUp:[0,-1],ArrowDown:[0,1],ArrowLeft:[-1,0],ArrowRight:[1,0]}[e.key];
        if(!editable||!delta||e.ctrlKey||e.altKey)return;
        e.preventDefault();
        const s=stations[i],x=s.x+delta[0],y=s.y+delta[1];
        if(x>=0&&x<10&&y>=0&&y<6&&!invalid(i,x,y)) move(s.id,x,y);
      };
      buttons.push({node,dot,caption,track});
    }
  }
  function drawFloor(surface,layout,moving,cartons){
    ctx=surface;
    ctx.setTransform(dpr,0,0,dpr,0,0);
    const bg=ctx.createLinearGradient(0,0,0,height);
    bg.addColorStop(0,"#f4f8fa");bg.addColorStop(1,"#dfe9f1");
    ctx.fillStyle=bg;ctx.fillRect(0,0,width,height);
    ctx.save();ctx.translate(...screen(0,0));ctx.scale(scale,scale);
    ground();
    const routePts=[raw,...layout,shipping];
    for(let j=1;j<routePts.length;j++)route(routePts[j-1],routePts[j]);
    if(moving){
      for(let x=0;x<10;x++)for(let y=0;y<6;y++)
        tile(x,y,.95,.95,invalid(drag.index,x,y)?"#db514c20":"#ffffff43");
      tile(drag.cell.x,drag.cell.y,.97,.97,drag.valid?"#06b69e55":"#ec482266");
    }
    for(const [i,s] of layout.entries()){
      const k=density(i);
      const highlighted=s.id===selected||hover===i||(moving&&drag.index===i);
      if(highlighted)frameMark(s.x,s.y,k,moving&&drag.index===i&&!drag.valid?"#ef543b":"#008e7d");
      shadow(s.x+.095,s.y+.08,1.31*k,1.08*k,.36);
    }
    warehouse();shippingBay(cartons);
    ctx.restore();
    ctx=display;
  }
  function movingBounds(){
    // The front-left and back-right cells bound the whole lattice, including
    // shuttles at either dock. Allow 1 cell below and 2.5 above for machinery.
    const rear=screen(9,0)[1],front=screen(0,5)[1];
    const leads=max(26,rear-2.08*scale*Q-12-3*27);
    const top=min(rear-2.5*scale,leads,screen(10.12,5.33)[1]-16);
    const bottom=max(front+scale,screen(-1.07,5.55)[1]+16);
    // Include both dock badges and the largest sideways label displacement.
    const span=max(6.6*scale+20,(4.5*C+2.5*S)*scale+86);
    return [(originX-span)*dpr,(top-4)*dpr,(originX+span)*dpr,(bottom+4)*dpr];
  }
  function sameLeg(a,b){
    return a.source===b.source&&a.dest===b.dest&&a.qty===b.qty&&a.reserved===b.reserved&&a.trip===b.trip;
  }
  function draw(now){
    const moving=drag?.changed&&drag.index>=0, layout=moving?stations.slice():stations;
    if(moving)layout[drag.index]={...layout[drag.index],...drag.cell};
    const cartons=editable?10:min(12,state?.finished??0);
    // Only depth-sorted machines and shuttles move between simulation updates.
    // A rounded-up fractional DPR leaves a partially painted edge pixel.
    // Preserve the live canvas's compositing there rather than copying a fresh pixel.
    const partialEdge=canvas.width>width*dpr||canvas.height>height*dpr;
    const idle=state?.paused||state?.status!=="running";
    const key=idle||editable||drag||partialEdge?null:[dpr,width,height,originX,originY,scale,selected,hover,
      cartons,...layout.map(s=>s.id+":"+s.x+":"+s.y)].join(",");
    backdrop.paint(key,surface=>drawFloor(surface,layout,moving,cartons),movingBounds);
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.save();ctx.translate(...screen(0,0));ctx.scale(scale,scale);
    const objects=[];
    const ratio=motion?clamp((now-motion.start)/motion.duration,0,1):1;
    for(const [i,s] of layout.entries()){
      const info=state?.stations?.[i]||{}, k=density(i);
      const c=editable?teal:signals[info.state]||gray;
      const prev=motion?.prev.stations?.[i];
      const count=laneCount(s);
      if(count>1){
        objects.push({z:depth(s)+(moving&&drag.index===i?30:0),
          draw:()=>local(s.x,s.y,()=>bank(s,info,prev,ratio,count),k)});
        continue;
      }
      let phase=info.progress||0;
      if(prev&&prev.cycles===info.cycles&&phase>=prev.progress){
        phase=prev.progress+(phase-prev.progress)*ratio;
      }
      objects.push({z:depth(s)+(moving&&drag.index===i?30:0),
        draw:()=>local(s.x,s.y,()=>equipment(s.kind,phase,info.state==="busy",c,i),k)});
    }
    for(const v of (state?.transfers||[])){
      const prev=motion?.prev.transfers?.find(p=>sameLeg(p,v));
      const x=prev?prev.x+(v.x-prev.x)*ratio:v.x;
      const y=prev?prev.y+(v.y-prev.y)*ratio:v.y;
      // At a loading port the machine housing occludes its shuttle.
      const docked=layout.some(s=>hypot(x-s.x,y-s.y)<.76);
      objects.push({z:docked?-20:depth({x,y})+.23,draw:()=>local(x,y,()=>vehicle(v))});
    }
    objects.sort((a,b)=>a.z-b.z).forEach(obj=>obj.draw());
    ctx.restore();
    badge("입고",-1.07,5.55);badge("출하",10.12,5.33);
    drawLabels(layout);
  }
  function render(now){
    raf=0;
    if(!config||!visible||document.hidden||width<40||height<50)return;
    if(!last||now-last+.8>=(window.labPower?.interval??31)){
      draw(now);last=now;dirty=false;
      if(motion&&now>=motion.start+motion.duration)motion=null;
    }
    if(motion||dirty)raf=requestAnimationFrame(render);
  }
  function invalidate(layout=true){
    dirty=true;
    if(layout)labelsDirty=true;
    if(visible&&!document.hidden&&!raf)raf=requestAnimationFrame(render);
  }
  function visibility(){
    if(visible&&!document.hidden)invalidate(false);
    else{
      backdrop.clear();
      cancelAnimationFrame(raf);raf=0;motion=null;
    }
  }
  function fit(){
    scale=min((width-12)/14.54,(height-22)/9.36)*zoom;
    panX=clamp(panX,-width*.7,width*.7);panY=clamp(panY,-height*.7,height*.7);
    originX=width/2+panX;originY=height/2+.76*scale+panY;
    invalidate();
  }
  function resize(){
    const next=window.labPower?.dpr??min(devicePixelRatio||1,2);
    const w=el.clientWidth,h=el.clientHeight;
    if(next===dpr&&w===width&&h===height)return;
    backdrop.clear();
    dpr=next;width=w;height=h;
    const pixelWidth=Math.round(width*dpr),pixelHeight=Math.round(height*dpr);
    if(canvas.width!==pixelWidth)canvas.width=pixelWidth;
    if(canvas.height!==pixelHeight)canvas.height=pixelHeight;
    last=0;
    fit();
  }
  function resetView(){zoom=1;panX=panY=0;fit();}
  function zoomBy(factor,x=width/2,y=height/2){
    const next=clamp(zoom*factor,.75,3.6);
    panX=(panX+width/2-x)*next/zoom+x-width/2;
    panY=(panY+height/2-y)*next/zoom+y-height/2;
    zoom=next;fit();
  }
  function point(e){
    const r=canvas.getBoundingClientRect();
    return [e.clientX-r.left,e.clientY-r.top];
  }
  function pick(e,x,y){
    const button=e.target.closest("[data-station]");
    if(button)return stations.findIndex(s=>s.id===button.dataset.station);
    return hits.find(p=>hypot(x-p.x,y-p.y)<p.radius)?.i??-1;
  }
  el.onpointerdown=e=>{
    if(!config||drag||e.button!==0)return;
    const [x,y]=point(e);
    const index=pick(e,x,y),s=stations[index],centre=s?screen(s.x,s.y):[x,y];
    drag={id:e.pointerId,index,x,y,panX,panY,dx:centre[0]-x,dy:centre[1]-y,changed:false};
    el.setPointerCapture(e.pointerId);
    canvas.style.cursor="grabbing";
  };
  el.onpointermove=e=>{
    if(!config)return;
    const [x,y]=point(e);
    if(!drag){
      const i=pick(e,x,y);
      if(i!==hover){
        hover=i;canvas.style.cursor=i>=0&&!editable?"pointer":"grab";invalidate();
      }
      return;
    }
    if(e.pointerId!==drag.id)return;
    const dx=x-drag.x,dy=y-drag.y;
    if(!drag.changed&&hypot(dx,dy)<4)return;
    drag.changed=true;
    if(editable&&drag.index>=0){
      const next=cell(x+drag.dx,y+drag.dy);
      if(drag.cell?.x===next.x&&drag.cell.y===next.y)return;
      drag.cell=next;
      drag.valid=!invalid(drag.index,drag.cell.x,drag.cell.y);
      canvas.style.cursor=drag.valid?"grabbing":"not-allowed";
      invalidate();
    } else {
      drag.index=-1;panX=drag.panX+dx;panY=drag.panY+dy;fit();
    }
  };
  function release(e){
    if(!drag||drag.id!==e.pointerId)return;
    const {index,cell,changed,valid}=drag;
    drag=null;hover=-1;canvas.style.cursor="grab";invalidate();
    if(e.type!=="pointerup"||index<0)return;
    const s=stations[index];
    if(!changed)select(s.id);
    else if(editable&&valid&&(s.x!==cell.x||s.y!==cell.y))move(s.id,cell.x,cell.y);
  }
  el.onpointerup=el.onpointercancel=el.onlostpointercapture=release;
  el.onpointerleave=()=>{if(hover>=0){hover=-1;invalidate();}};
  el.onwheel=e=>{
    if(!width||drag)return;
    e.preventDefault();zoomBy(Math.exp(-e.deltaY*.0016),...point(e));
  };
  el.ondblclick=resetView;
  const sizeObserver=new ResizeObserver(resize);
  const viewObserver=new IntersectionObserver(entries=>{
    const next=entries[entries.length-1].isIntersecting;
    if(visible!==next){visible=next;visibility();}
  });
  sizeObserver.observe(el);viewObserver.observe(el);
  document.addEventListener("visibilitychange",visibility);
  const unsubscribe=window.labPower?.onChange(resize);
  resize();
  return {
    resetView,zoomBy,
    update(nextConfig,nextState,active,allowEdit){
      const now=performance.now();
      if(config!==nextConfig||!visible||document.hidden||nextState?.paused||nextState?.status!=="running"||!state||mobileMotion.matches){
        motion=null;
      }else if(nextState.tick<state.tick){
        motion=null;
      }else if(nextState.tick>state.tick){
        const changed=nextState.stations.some((s,i)=>{
          const prev=state.stations[i];
          return prev&&(s.cycles===prev.cycles&&s.progress>prev.progress||
            s.lanes?.some((lane,j)=>lane.serial&&lane.serial===prev.lanes?.[j]?.serial&&lane.progress>prev.lanes[j].progress));
        })||nextState.transfers?.some(v=>state.transfers?.some(p=>
          sameLeg(p,v)&&(p.x!==v.x||p.y!==v.y)));
        motion=changed?{start:now,duration:clamp(1000*(nextState.tick-state.tick)/(nextState.speed||1),50,450),
          prev:{stations:state.stations,transfers:state.transfers}}:null;
      }
      const next=nextConfig.stations;
      const layout=allowEdit||editable!==allowEdit||config!==nextConfig||selected!==active;
      if(drag&&((editable&&!allowEdit)||next.length!==stations.length))drag=null;
      if(next.length!==stations.length){hover=-1;motion=null;}
      config=nextConfig;state=nextState;stations=next;selected=active;editable=allowEdit;
      if(buttons.length!==next.length)prepareLabels();
      invalidate(layout);
    },
    destroy(){
      backdrop.clear();
      cancelAnimationFrame(raf);sizeObserver.disconnect();viewObserver.disconnect();
      document.removeEventListener("visibilitychange",visibility);
      if(typeof unsubscribe==="function")unsubscribe();
      host.style.position=prevPosition;el.remove();
    }
  };
};
