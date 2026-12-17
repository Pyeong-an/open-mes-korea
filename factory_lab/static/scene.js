// Orthographic, metre-scale line. Canvas keeps the demo offline and usable without a GPU.
// X runs along the belt, Y is height and positive Z faces the operator.
window.createFactoryScene = function createFactoryScene(host, select) {
  const layer = document.createElement("div");
  layer.style.cssText = "position:absolute;inset:0;overflow:hidden;isolation:isolate";
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "display:block;width:100%;height:100%;touch-action:none;cursor:grab";
  canvas.setAttribute("aria-label", "가상 조립 라인 · 드래그로 회전, 두 번 클릭으로 시점 초기화");
  canvas.setAttribute("role", "img");
  layer.append(canvas);
  host.append(layer);
  const display = canvas.getContext("2d", { alpha: false });
  const backdrop = window.labPower.backdrop(display);
  let g = display;
  const { cos, sin, PI, min, max, abs, hypot } = Math;
  const clamp = (x, lo, hi) => min(hi, max(lo, x));
  const paint = "#e9eff1", light = "#fafbf8", metal = "#b2c4cf", zinc = "#7894a7";
  const navy = "#263f55", dark = "#172e40", teal = "#0caaa6", wood = "#c79761";
  const colors = { normal: "#08af99", warning: "#f3a321", critical: "#e45c43" };
  const states = { normal: "정상", warning: "주의", critical: "위험" };
  const centers = [-4.8, 0, 4.8], feederX=-5.91;
  const labels = centers.map(() => {
    const button = document.createElement("button");
    button.type = "button";
    button.style.cssText = "position:absolute;display:flex;align-items:center;gap:6px;line-height:1.3;font-family:inherit;" +
      "font-weight:700;white-space:nowrap;border:1px solid;border-radius:8px;box-shadow:0 3px 9px #172e4019;" +
      "cursor:pointer;transform:translate(-50%,-100%);transition:background .18s,color .18s;visibility:hidden";
    const dot = document.createElement("span");
    dot.style.cssText = "height:7px;width:7px;border-radius:50%";
    const title = document.createElement("span");
    button.append(dot, title);
    button.onclick = () => select(button.dataset.id);
    layer.append(button);
    return { button, dot, title };
  });
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let state, selected, width, height, dpr, ox, oy, scale, sy, cy, sp, cp;
  let yaw = -0.36, pitch = 0.48, zoom = 1, panX = 0, panY = 0;
  let dirty = true, raf, lastTime, visible = true;
  const cycles = [0,0,0], phase = [0,0,0], rate = [0,0,0];
  const hit = [];
  function project(x, y, z) {
    return [x * cy - z * sy, (x * sy + z * cy) * sp - y * cp];
  }
  const line = (a, b, color, size) => {
    g.strokeStyle = color;
    g.lineWidth = size;
    g.beginPath(); g.moveTo(...a); g.lineTo(...b); g.stroke();
  };
  function face(points, color) {
    g.fillStyle = color;
    g.beginPath();
    for (const p of points) g.lineTo(...p);
    g.closePath(); g.fill();
  }
  // Adjust ambient and cool reflected light on each face of a painted part.
  const shades = new Map();
  function shade(color, gain) {
    const key = color + gain;
    if (!shades.has(key)) {
      const c = parseInt(color.slice(1), 16);
      const rgb = [c >> 16, c >> 8 & 255, c & 255].map((k, i) =>
        Math.round(k * gain + ((gain > 1 ? 255 - k : 16 + i * 32) * abs(gain - 1))));
      shades.set(key, "rgb(" + rgb.join(",") + ")");
    }
    return shades.get(key);
  }
  // Boxes are specified by horizontal centre, bottom, depth centre and dimensions.
  function box(x, y, z, w, h, d, color, edge = false) {
    const l = x - w / 2, r = x + w / 2, f = z + d / 2, b = z - d / 2;
    const sx = sy < 0 ? l : r, t = y + h;
    face([project(sx,y,b),project(sx,y,f),project(sx,t,f),project(sx,t,b)], shade(color, sy < 0 ? .79 : .7));
    face([project(l,y,f),project(r,y,f),project(r,t,f),project(l,t,f)], shade(color,.95));
    face([project(l,t,f),project(r,t,f),project(r,t,b),project(l,t,b)], shade(color,1.13));
    if (edge) line(project(l,t,f),project(r,t,f),"#ffffff9c",.022);
  }
  // The gradient is in rod-local coordinates, independent of arm pose.
  const finishes = new Map(), shadows = new Map();
  // An orthographic cylinder projects to a rectangle with two elliptical ends.
  function rod(a, b, r, color) {
    const [x,y] = project(...a), [u,v] = project(...b);
    const depth = ([i,j,k]) => (i*sy + k*cy)*cp + j*sp;
    const dz = depth(b) - depth(a), length = hypot(u-x, v-y);
    const cap = r * abs(dz) / hypot(dz, length);
    g.save();
    g.translate(x,y); g.rotate(Math.atan2(v-y,u-x));
    const key = color + "/" + r;
    let steel = finishes.get(key);
    if (!steel) {
      steel = g.createLinearGradient(0,-r,0,r);
      for (const [p,k] of [[0,.59],[.29,1.13],[.5,1.04],[.95,.72],[1,.66]]) steel.addColorStop(p,shade(color,k));
      finishes.set(key,steel);
    }
    g.fillStyle = steel;
    g.beginPath();
    g.ellipse(0,0,cap,r,0,PI/2,3*PI/2);
    g.ellipse(length,0,cap,r,0,-PI/2,PI/2);
    g.fill();
    if (cap > .001) {
      g.fillStyle = shade(color, a[1] === b[1] ? .92 : 1.1);
      g.beginPath(); g.ellipse(dz>0?length:0,0,cap,r,0,0,PI*2); g.fill();
    }
    g.restore();
  }
  const post = (x,y,z,r,h,c) => rod([x,y,z],[x,y+h,z],r,c);
  function shadow(x,y,z,w,d,alpha=.24) {
    g.save();
    g.translate(...project(x,y,z));
    g.transform(cy,sy*sp,-sy,cy*sp,0,0); g.scale(w,d);
    let fade = shadows.get(alpha);
    if (!fade) {
      fade = g.createRadialGradient(0,0,.2,0,0,1);
      fade.addColorStop(0,"rgba(16,42,59,"+alpha+")"); fade.addColorStop(1,"rgba(16,42,59,0)");
      shadows.set(alpha,fade);
    }
    g.fillStyle = fade; g.fillRect(-1,-1,2,2); g.restore();
  }
  function ground() {
    for (let i=-24; i<=24; i++) {
      line(project(i,-.17,-24),project(i,-.17,24),"#7a93a51b",.013);
      line(project(-24,-.17,i),project(24,-.17,i),"#7a93a51b",.013);
    }
    shadow(.18,-.17,.25,11,4.9,.21);
    box(0,-.2,0,15.9,.18,5.42,"#d6e1e8",true);
    for (let i=-7; i<=7; i++) line(project(i,0,-2.7),project(i,0,2.7),"#819cad31",.014);
    for (let i=-2; i<=2; i++) line(project(-7.95,0,i),project(7.95,0,i),"#819cad31",.014);
    for (const z of [-2.48,2.44]) {
      line(project(-7.7,0,z),project(7.7,0,z),"#ffffffcc",.055);
      for (const x of [-2.7,2.1]) for (let j=0; j<3; j++) {
        const p=x+j*.29;
        line(project(p,0,z-.15),project(p+.13,0,z),"#6f94a7",.058);
        line(project(p,0,z+.15),project(p+.13,0,z),"#6f94a7",.058);
      }
    }
    centers.forEach((x,i) => {
      const station = state.stations[i];
      const active = station.id === selected;
      const accent = colors[station.status];
      if (active || station.status !== "normal") {
        const a = 1.96, d = 2.15;
        face([project(x-a,0,-d),project(x+a,0,-d),project(x+a,0,d),project(x-a,0,d)],accent+"18");
        for (const side of [-1,1]) for (const sign of [-1,1]) {
          const corner=project(x+side*a,0,sign*d);
          line(corner,project(x+side*(a-.74),0,sign*d),accent,.085);
          line(corner,project(x+side*a,0,sign*(d-.77)),accent,.085);
        }
      }
      shadow(x+.16,0,0,2.5,2.57,.34);
    });
    shadow(.14,0,.28,10,1.12,.24);
  }
  function cabinet(x,z,w,h,d,n) {
    for (const dx of [-w*.4,w*.4]) for (const dz of [-d*.38,d*.38]) {
      post(x+dx,0,z+dz,.11,.15,dark);
    }
    const f=z+d/2;
    box(x,.13,z,w-.14,.16,d-.1,navy);
    box(x,.26,z,w,h-.3,d,paint);
    box(x,h-.1,z,w+.055,.1,d+.04,navy,true);
    box(x,.26,f+.01,w,.065,.025,teal);
    box(x,.32,f+.01,.02,h-.43,.02,zinc);
    for (const sign of [-1,1]) {
      box(x+sign*.12,.46,f+.05,.045,.18,.05,navy);
      if (!n || sign===1) for (let i=0;i<4;i++) box(x+sign*w*.34,.39+i*.048,f+.026,w*.16,.022,.018,zinc);
    }
    if (!n) return;
    g.save(); g.translate(...project(x-w*.43,h-.21,f+.03)); g.transform(cy,sy*sp,0,cp,0,0);
    g.scale(.01,.01); g.fillStyle=navy; g.font="bold 28px Arial"; g.textBaseline="top";
    g.fillText("0"+n,0,0); g.restore();
  }
  function beacon(x,y,z,station) {
    post(x,y,z,.032,.3,zinc); post(x,y+.26,z,.081,.4,navy);
    ["normal","warning","critical"].forEach((s,i) => {
      post(x,y+.29+i*.118,z,.083,.098,s===station.status ? colors[s] : "#536574");
    });
  }
  function monitor(x,z,c,t) {
    post(x,0,z,.19,.08,dark); post(x,.08,z,.053,1.38,zinc);
    box(x,1.14,z,.7,.58,.16,navy,true);
    box(x,1.29,z+.088,.58,.36,.02,"#102638");
    for (let i=0;i<8;i++) box(x-.22+i*.062,1.33,z+.102,.038,.06+.17*abs(sin(i*2+t*PI*2)),.01,c);
    box(x-.2,1.19,z+.1,.17,.045,.02,metal);
    rod([x+.2,1.22,z+.08],[x+.2,1.22,z+.16],.045,"#cf5445");
  }
  function beltBase() {
    for (const x of [-7.16,-2.55,2.55,7.16]) {
      for (const z of [-.24,.78]) {
        post(x,0,z,.123,.1,navy); box(x,.1,z,.128,.71,.125,metal,true);
      }
      box(x,.28,.27,.08,.09,1.04,zinc);
    }
    box(0,.72,.27,15.18,.21,1.28,navy);
    box(0,.93,.27,15.12,.07,1.15,"#385165");
  }
  function belt() {
    for (let i=0; i<56; i++) {
      const x=-7.53+(i+(phase[0]*8)%1)*.27;
      line(project(x,1,-.27),project(x,1,.81),"#526b7b",.03);
    }
    for (const z of [-.34,.88]) {
      box(0,.83,z,15.22,.19,.09,metal,true);
      box(0,.89,z+.05,15.19,.044,.015,zinc);
    }
    for (let i=-7;i<=7;i++) box(i,.79,.943,.12,.234,.06,navy);
    for (const x of [-7.32,7.32,-2.5,2.5]) box(x,.84,.99,.24,.14,.05,teal);
  }
  function part(x,y,z,assembled) {
    box(x,y,z,.76,.072,.75,zinc);
    post(x,y+.072,z,.305,.13,metal);
    post(x,y+.19,z,.25,.052,navy);
    post(x,y+.235,z,.23,.055,light);
    post(x,y+.29,z,.143,.012,dark);
    if (assembled) post(x,y+.29,z,.13,.126,teal);
  }
  function carton(x,y,z) {
    box(x,y,z,.88,.66,.77,"#dca971",true);
    box(x,y+.24,z,.886,.43,.162,"#edc995");
    box(x+.11,y+.23,z+.393,.37,.27,.008,light);
    for (let i=0;i<6;i++) box(x+.005+.037*i,y+.335,z+.4,i%2?.015:.027,.11,.006,navy);
  }
  // Two links of fixed length. Solve the elbow in a plane through the shoulder
  // and wrist, pitched slightly sideways to clear the feed magazine.
  function robot(station,t) {
    const f = (1 + cos(t*2*PI))/2;
    const lift = sin(t*2*PI)**2;
    const a = [-6.21,1.56,-1.13], b = [-4.8+f*(feederX+4.8),1.8+.63*lift,.27];
    const v = b.map((x,i)=>x-a[i]), d = hypot(...v);
    const m = (d*d + 1.5**2 - 1.76**2)/(2*d);
    const side = [-.31,1,0], proj = (v[1]-.31*v[0])/(d*d);
    const up = side.map((x,i)=>x-proj*v[i]);
    const bend = Math.sqrt(1.5**2-m*m)/hypot(...up);
    const elbow = a.map((x,i)=>x+m*v[i]/d+bend*up[i]);
    post(a[0],.92,a[2],.52,.17,navy);
    post(a[0],1.09,a[2],.4,.14,metal);
    post(a[0],1.23,a[2],.32,.36,teal);
    rod(a,elbow,.245,teal);
    function joint([x,y,z]) {
      rod([x,y,z-.26],[x,y,z+.27],.32,navy);
      rod([x,y,z+.27],[x,y,z+.3],.225,teal);
      rod([x,y,z+.3],[x,y,z+.31],.11,metal);
    }
    joint(a);
    rod(elbow,b,.192,light);
    joint(elbow);
    const [x,y,z]=b;
    post(x,y-.23,z,.138,.29,teal);
    post(x,y-.29,z,.185,.082,navy);
    box(x,y-.36,z,.59,.074,.22,metal);
    for (const s of [-1,1]) box(x+s*.245,y-.55,z,.07,.21,.12,navy);
    if (t > .04 && t < .46) part(x,y-.8,z,false);
    beacon(-6.97,.94,-1.51,station);
  }
  function press(station,t) {
    const drop = t < .72 ? sin(t*PI/.72)**4 : 0;
    for (const x of [-1.19,1.19]) {
      post(x,.95,.92,.105,1.89,metal);
      post(x,.97,.92,.173,.14,navy);
    }
    post(0,1.96-.54*drop,.27,.22,.97,metal);
    post(0,1.91-.54*drop,.27,.36,.15,navy);
    box(0,1.875-.54*drop,.27,1.39,.134,.79,zinc,true);
    post(0,2.52,.27,.324,.23,navy);
    box(0,2.69,0,2.92,.21,2.23,navy);
    box(0,2.88,0,2.93,.38,2.22,light,true);
    box(0,2.9,1.12,2.93,.083,.02,teal);
    box(0,3.26,0,2.71,.043,1.99,metal,true);
    box(0,3.296,-.25,1.04,.17,.75,navy,true);
    for (let i=0;i<7;i++) box(-.38+i*.123,3.46,-.24,.048,.026,.54,zinc);
    for (let i=0;i<5;i++) box(-1.2+.065*i,3.045,1.12,.035,.131,.037,navy);
    const c=colors[station.status];
    box(1,3.074,1.13,.61,.075,.05,c);
    beacon(1.16,3.26,-.67,station);
    // Tinted transparent splash guards, leaving the tooling in view.
    for (const s of [-1,1]) {
      const x=s*.9;
      face([project(x-.47,1.12,1.09),project(x+.47,1.12,1.09),
        project(x+.47,2.69,1.09),project(x-.47,2.69,1.09)],"#50bebd3a");
      line(project(x-.47,1.12,1.09),project(x-.47,2.69,1.09),"#d8fcffbc",.025);
      line(project(x-.39,1.15,1.09),project(x+.23,2.66,1.09),"#ffffff47",.125);
      box(s*1.357,.98,1.105,.133,1.72,.115,light,true);
    }
    monitor(1.54,1.56,c,t);
  }
  function packer(station,t) {
    const drop=t < .73 ? sin(t*PI/.73)**2 : 0;
    for (const x of [4.1,5.47]) {
      post(x,1.02,1,.063,1.48,metal);
      post(x,1.13,1,.085,.25,navy);
    }
    for (const x of [4.61,4.99]) post(x,2.01-drop*.31,.27,.054,.71,metal);
    box(4.8,1.98-.31*drop,.27,1.16,.24,1.04,teal,true);
    box(4.8,2.42,.19,2.03,.094,1.96,navy,true);
    box(4.8,2.51,.19,2,.32,1.93,light,true);
    box(4.8,2.828,.1,1.24,.072,1.14,zinc);
    box(4.8,2.89,.07,.116,.5,.11,navy);
    rod([4.8,3.25,-.28],[4.8,3.25,.3],.39,wood);
    rod([4.8,3.25,.3],[4.8,3.25,.36],.16,light);
    rod([4.8,3.25,.36],[4.8,3.25,.4],.085,navy);
    box(4.8,2.584,1.162,1.41,.121,.022,teal);
    beacon(5.64,2.81,-.51,station);
    monitor(state.order?3.96:3.42,1.5,colors[station.status],t);
  }
  // In order mode the last conveyor has a camera before the sealing head.
  // Its indicator follows the last classified image, not the maintenance alarm.
  function inspectionCamera(order) {
    const x=3.08, z=.27;
    const signal=order.latest?.rejected?"#fd6543":order.checked?"#13d7b0":"#84a8cb";
    box(2.48,2.52,-.68,1.44,.13,.2,metal,true);
    box(x,2.52,-.17,.17,.13,1.17,navy,true);
    box(x,2.11,z,.53,.44,.48,"#296992",true);
    box(x,2.37,z+.25,.4,.085,.025,signal);
    for(let i=0;i<4;i++) box(x-.16+.065*i,2.2,z+.25,.034,.095,.025,navy);
    post(x,1.97,z,.155,.14,dark);
    post(x,1.94,z,.227,.08,metal);
    post(x,1.91,z,.21,.048,signal);
    const lens=project(x,1.91,z);
    const field=[[3.02,-.12],[3.87,-.12],[3.87,.66],[3.02,.66]].map(([u,v])=>project(u,1.11,v));
    face([lens,field[0],field[3],field[2]],signal+"26");
    face([lens,field[2],field[1],field[0]],signal+"16");
    const scan=3.45-.42*cos(phase[2]*2*PI);
    line(project(scan,1.12,-.12),project(scan,1.12,.66),signal,.038);
  }
  function rejectTray(order) {
    const x=2.81, z=1.87, orange="#da583b";
    shadow(x,0,z,1.38,.78,.37);
    // Sloped diversion chute between the belt and the sorting pockets.
    const chute=(dx,end)=>project((end?x:3.11)+dx,end ? .55 : 1.03,end?1.52:.94);
    face([chute(-.4,0),chute(.4,0),chute(.4,1),chute(-.4,1)],metal);
    for(const sign of [-1,1]) line(chute(sign*.4,0),chute(sign*.4,1),zinc,.065);
    box(x,.012,z,1.76,.16,.76,navy);
    box(x,.17,z,1.85,.23,.81,orange,true);
    box(x,.4,z,1.76,.028,.72,dark);
    for(const sign of [-1,1]) {
      box(x+sign*.89,.4,z,.067,.154,.82,orange,true);
      box(x+sign*.29,.429,z,.04,.07,.71,zinc);
    }
    box(x,.4,z-.38,1.84,.146,.064,orange,true);
    for(let i=0;i<min(3,order.rejected);i++) {
      const cx=x+(i-1)*.58;
      post(cx,.43,z,.242,.109,metal);
      post(cx,.538,z,.226,.037,light);
      post(cx,.575,z,.132,.009,navy);
      post(cx,.584,z,.093,.002,dark);
    }
    box(x,.398,z+.38,1.84,.1,.069,orange,true);
    g.save(); g.translate(...project(x,.245,z+.419)); g.transform(cy,sy*sp,0,cp,0,0);
    g.scale(.01,.01); g.fillStyle=light; g.font="bold 20px Arial"; g.textAlign="center";
    g.fillText("NG  "+String(order.rejected).padStart(2,"0"),0,0); g.restore();
  }
  // Reconcile the two finite buffers with the animated hand-over. A part stays
  // visible until its interpolated cycle reaches the next integer.
  function workpieces() {
    const shift=phase.map(t=>(1-cos(PI*clamp((t-.71)/.29,0,1)))/2);
    const lag=state.stations.map((s,i)=>(s.cycles??Math.floor(cycles[i]))-Math.floor(cycles[i]));
    const count=[0,1].map(i=>clamp((state.buffers?.[i]??2)-lag[i]+lag[i+1],0,4));
    const distance = i=>4.8 - (count[i] ? (count[i]-shift[i+1])*1.15 : 0);
    function item(x,assembled,packed) {
      shadow(x,1,.27,.79,.74,.47);
      if (packed) carton(x,1,.27);
      else part(x,1,.27,assembled);
    }
    if (phase[0]<.25 || phase[0]>.54) item(feederX-1.16,false,false);
    if (phase[0]<=.04 || phase[0]>=.25) {
      const reload=phase[0]<=.04?1:clamp((phase[0]-.25)/.28,0,1);
      item(feederX-1.16*(1-reload),false,false);
    }
    if (phase[0]>=.46) item(-4.8+shift[0]*distance(0),false,false);
    for (const i of [1,2]) {
      for (let n=count[i-1]-1;n>=0;n--) {
        const dx=n ? 1.15*(shift[i]-n) : shift[i]*(i===1 ? distance(1) : 2.21);
        // A rejected piece is already in the side tray during the visual hand-over.
        if(i===2&&!n&&lag[2]>0&&state.order?.latest?.rejected) continue;
        item(centers[i]+dx,i===2 || (!n&&phase[i]>.36), i===2&&!n&&phase[i]>.31);
      }
    }
  }
  function drawBase(surface) {
    g=surface;
    g.setTransform(dpr,0,0,dpr,0,0);
    const bg=g.createLinearGradient(0,0,0,height);
    bg.addColorStop(0,"#f3f7fa"); bg.addColorStop(1,"#e3ebf1");
    g.fillStyle=bg; g.fillRect(0,0,width,height);
    g.translate(ox,oy); g.scale(scale,scale);
    ground();
    cabinet(-5.84,-1.18,2.73,.95,1.3);
    for (let i=0;i<3;i++) post(-4.82,.95,-1.53+i*.37,.138,.24,metal);
    box(0,.85,-.88,2.66,1.9,.46,navy);
    box(0,1.16,-.64,2.28,1.51,.07,zinc);
    for (const x of [-1.2,1.2]) box(x,.89,-.76,.21,1.92,.7,light,true);
    cabinet(5.09,-1.31,2.62,1.08,.97);
    for(let i=0; i<7; i++) box(5.27,1.09+i*.066,-1.32,1.43,.05,.85,wood,true);
    box(4.8,.79,-.62,1.8,1.93,.21,metal);
    centers.forEach((x,i)=>cabinet(x,0,2.91,.865,2.49,i+1));
    if(state.order) {
      box(1.91,0,-.68,.47,.09,.45,navy);
      box(1.91,.09,-.68,.173,2.49,.18,metal,true);
      box(1.91,2.43,-.68,.27,.24,.23,navy);
    }
    beltBase();
    g=display;
  }
  function drawLine() {
    const [s1,s2,s3]=state.stations;
    belt();
    workpieces();
    robot(s1,phase[0]);
    press(s2,phase[1]);
    if(state.order) inspectionCamera(state.order);
    packer(s3,phase[2]);
    if(state.order) rejectTray(state.order);
    monitor(-3.45,1.46,colors[s1.status],phase[0]);
    // An outbound pallet, offset from the belt.
    shadow(6.86,0,1.59,1.86,1.0);
    for (const x of [6.36,6.91,7.45]) box(x,0,1.64,.115,.122,1.08,wood);
    for (let i=0;i<4;i++) box(6.91,.12,1.26+i*.265,1.74,.065,.211,"#dfba82");
    const good=state.order?.good??3;
    if(good>=1) carton(6.49,.18,1.64);
    if(good>=2) carton(7.35,.18,1.64);
    if(good>=3) carton(6.92,.845,1.64);
  }
  function movingBounds() {
    // Project the moving line, shadows and pallet (|x| <= 9, |z| <= 3,
    // height <= 4) and include the 22px label leaders and their dots.
    const reach=(9*abs(sy)+3*cy)*sp;
    const span=(9*cy+3*abs(sy))*scale+4;
    // Label leaders can start at the clamped screen edge after a pan.
    return [min(width-62,ox-span)*dpr,(oy-scale*(reach+4*cp)-26)*dpr,
            max(62,ox+span)*dpr,(oy+scale*reach+4)*dpr];
  }
  function draw() {
    const mini=width<530;
    cy=cos(yaw); sy=sin(yaw); sp=sin(pitch); cp=cos(pitch);
    const floorWidth=15.9*cy+5.42*abs(sy);
    const top=max(3.93*cp+.9*sp,3.5*cp+(5.78*abs(sy)+cy)*sp);
    const bottom=(7.95*abs(sy)+2.71*cy)*sp+.28;
    const pad = mini ? 40 : 47;
    scale=min((width-16)/floorWidth,(height-pad-12)/(top+bottom))*zoom;
    ox=width/2+panX; oy=(height+pad-8+(top-bottom)*scale)/2+panY;
    const key=drag||state.paused||!visible||document.hidden?null:[dpr,width,height,ox,oy,scale,yaw,pitch,!!state.order,
      ...state.stations.map(s=>(s.id===selected?"*":"")+s.status)].join(",");
    backdrop.paint(key,drawBase,movingBounds);
    g.setTransform(dpr,0,0,dpr,0,0);
    g.translate(ox,oy); g.scale(scale,scale);
    drawLine();
    g.setTransform(dpr,0,0,dpr,0,0);
    centers.forEach((x,i) => {
      const s=state.stations[i], active=s.id===selected;
      const [ax,ay]=project(i===0?-5.64:x,i===0?3.14:3.57,i===0?-.94:0);
      const anchor=ox+ax*scale, target=oy+ay*scale;
      const [mx,my]=project(i===0?-5.19:x,1.52,0);
      hit[i]=[ox+mx*scale,oy+my*scale];
      const {button,dot,title}=labels[i];
      const bx=clamp(anchor,mini?41:58,width-(mini?41:58)), by=max(mini?33:40,target-(mini?14:22));
      const color=colors[s.status];
      if (dirty) {
        title.textContent=s.name; button.dataset.id=s.id;
        button.title=s.id+" · "+states[s.status];
        button.setAttribute("aria-pressed",String(active));
        button.setAttribute("aria-label",s.name+" "+states[s.status]);
        Object.assign(button.style,{
          left:bx+"px",top:by+"px",background:active?navy:"#fffffff5",color:active?"white":navy,
          borderColor:active?navy:"#c8d4de",fontSize:mini?"10px":"12px",padding:mini?"5px 7px":"7px 11px",
          visibility:anchor<0||anchor>width||target<0||by>height?"hidden":"visible"
        });
        dot.style.background=color; dot.style.boxShadow="0 0 0 3px "+color+"20";
      }
      if (target>by) {
        line([bx,by],[anchor,target],active?teal:"#8194a8",1);
        g.fillStyle=color; g.beginPath(); g.arc(anchor,target,2.8,0,PI*2); g.fill();
      }
    });
    dirty=false;
  }
  function frame(now) {
    raf=0;
    if (!visible || document.hidden || !state || width<30 || height<90) return;
    const moving=!reduced.matches&&!state.paused&&state.stations.some((s,i)=>
      s.running && rate[i]>0 && (!Number.isFinite(s.cycles) || cycles[i]<s.cycles+s.phase));
    if (moving && lastTime && now-lastTime+.8>=window.labPower.interval) {
      state.stations.forEach((s,i)=>{
        const target = Number.isFinite(s.cycles) ? s.cycles+s.phase : Infinity;
        cycles[i]=min(target,cycles[i]+rate[i]*(now-lastTime));
        phase[i]=cycles[i]%1;
      });
      lastTime=now; draw();
    } else if (dirty) draw();
    if (moving) {
      if (!lastTime) lastTime=now;
      raf=requestAnimationFrame(frame);
    } else lastTime=0;
  }
  function invalidate() {
    if (!visible || document.hidden) {
      backdrop.clear();lastTime=0;
      cancelAnimationFrame(raf);raf=0;
      return;
    }
    dirty=true;
    if (!raf) raf=requestAnimationFrame(frame);
  }
  function resize() {
    const w=layer.clientWidth,h=layer.clientHeight;
    if(width===w&&height===h&&dpr===window.labPower.dpr)return;
    backdrop.clear();
    width=w; height=h;
    dpr=window.labPower.dpr;
    canvas.width=width*dpr; canvas.height=height*dpr;
    // Resizing clears the bitmap. Paint once even if the user is scrolled
    // down to the inspection history when the viewport changes.
    if(state && width>=30 && height>=90) { dirty=true; draw(); }
    invalidate();
  }
  const resizeWatch=new ResizeObserver(resize);
  const unsubscribe=window.labPower.onChange(resize);
  resizeWatch.observe(layer);
  const viewWatch=new IntersectionObserver(([e])=>{visible=e.isIntersecting;invalidate();});
  viewWatch.observe(layer);
  function resetView() { yaw=-.36; pitch=.48; zoom=1; panX=panY=0; invalidate(); }
  function zoomBy(factor) { zoom=clamp(zoom*factor,.71,2.5); if(zoom<=1)panX=panY=0; invalidate(); }
  let drag;
  canvas.onpointerdown=e=>{
    canvas.setPointerCapture(e.pointerId); canvas.style.cursor="grabbing";
    drag={x:e.clientX,y:e.clientY,yaw,pitch,panX,panY,pan:e.shiftKey||zoom>1.2};
  };
  canvas.onpointermove=e=>{
    if(!drag) return;
    const dx=e.clientX-drag.x, dy=e.clientY-drag.y;
    if(drag.pan){
      panX=clamp(drag.panX+dx,-width*.52,width*.52);
      panY=clamp(drag.panY+dy,-height*.51,height*.51);
    } else {
      yaw=clamp(drag.yaw+dx*.006,-.75,.75);
      pitch=clamp(drag.pitch+dy*.005,.21,.86);
    }
    invalidate();
  };
  canvas.onpointerup=e=>{
    if(drag&&hypot(e.clientX-drag.x,e.clientY-drag.y)<5) {
      const r=canvas.getBoundingClientRect();
      const dist=hit.map(([x,y])=>hypot(x-e.clientX+r.left,y-e.clientY+r.top));
      if(min(...dist)<2.17*scale)select(state.stations[dist.indexOf(min(...dist))].id);
    }
    drag=null; canvas.style.cursor="grab";
  };
  canvas.onpointercancel=()=>{drag=null; canvas.style.cursor="grab";};
  canvas.ondblclick=resetView;
  canvas.onwheel=e=>{e.preventDefault(); zoomBy(Math.exp(-e.deltaY*.0013));};
  document.addEventListener("visibilitychange",invalidate);
  reduced.addEventListener("change",invalidate);
  resize();
  return {
    zoomBy,resetView,
    update(next,focus){
      next.stations.forEach((s,i)=>{
        if (Number.isFinite(s.cycles) && Number.isFinite(s.phase)) {
          const target=s.cycles+s.phase;
          if (!state||next.run_id!==state.run_id||next.paused||!s.running||reduced.matches||target<cycles[i]||target-cycles[i]>1) {
            cycles[i]=target;
          }
          if (!state||next.tick!==state.tick||state.paused!==next.paused||next.speed!==state.speed) {
            // At high speed multiple ticks may arrive in the same poll.
            const ticks=state?max(1,next.tick-state.tick):1;
            rate[i]=(target-cycles[i])*(next.speed||1)/(1000*ticks);
          }
        } else rate[i]=s.running?(next.speed||1)/4000:0;
        phase[i]=cycles[i]%1;
      });
      state=next; selected=focus; invalidate();
    },
    destroy(){
      backdrop.clear();
      unsubscribe();
      cancelAnimationFrame(raf);resizeWatch.disconnect();viewWatch.disconnect();
      document.removeEventListener("visibilitychange",invalidate);
      reduced.removeEventListener("change",invalidate);
      layer.remove();
    }
  };
};
