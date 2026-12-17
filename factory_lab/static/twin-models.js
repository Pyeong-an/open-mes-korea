"use strict";

// Parametric models in local shop coordinates. X is the direction of the belt,
// Y is up, +Z is the operator side. Dimensions are illustrative, never telemetry.
window.twinModels = (() => {
  const white = 0xf6fbfc, enamel = 0xe3edf0, alloy = 0xaabbc3, bright = 0xdfebee;
  const steel = 0x617687, dark = 0x2a4152, ink = 0x15273a, black = 0x0b1822;
  const ocean = 0x008080, mint = 0x30bcae, yellow = 0xffbf32, amber = 0xf47a18;
  const orange = 0xff5d32, cyan = 0x54f2ff, paper = 0xe3aa67, pine = 0xc18850;
  const {sin, cos, PI, max, min, hypot} = Math;
  const both = [-1, 1];

  function stateOf(s, m) {
    const risk=m.risk??s.risk;
    if (risk === "high" || m.state === "failed") return [0xff4131, "위험", "!"];
    if (risk === "watch") return [0xffad11, "주의", "!"];
    switch (m.state) {
      case "queued": return [0xff9335, "정비 대기", "Ⅱ"];
      case "repair": case "repairing": case "down": return [0xe67cff, "정비 중", "+"];
      case "hold": return [0xf39d20, "보류", "Ⅱ"];
      case "rework": return [0xbc84fe, "재작업", "↻"];
      case "off": return [alloy, "비근무", "–"];
      case "stock": return [yellow, "자재 부족", "!"];
      case "blocked": return [yellow, "적체", "Ⅱ"];
      case "starved": return [0x849eb0, "투입 대기", "Ⅱ"];
      case "done": return [0x46befe, "완료", "✓"];
      case "event": return [cyan, "선택 기록", "◆"];
      case "unknown": return [alloy, "미확인", "?"];
      case "busy": case "running": return [0x29f7ad, "가동", "▶"];
      default: return [alloy, "대기", "–"];
    }
  }

  function carton({b, low}, x, y, z, k) {
    b(x,y+.19*k,z,.5*k,.38*k,.42*k,paper);
    b(x,y+.194*k,z,.085*k,.39*k,.428*k,0xfad7a2);
    if (!low) {
      b(x+.14*k,y+.22*k,z+.212*k,.16*k,.105*k,.007*k,white);
      for (let i=0; i<4; i++) b(x+(.09+i*.029)*k,y+.22*k,z+.217*k,.014*k,.065*k,.006*k,dark);
    }
  }
  function part({c,low}, x,y,z,k) {
    c(x,y+.036*k,z,.192*k,.072*k,bright);
    if (!low) {
      c(x,y+.077*k,z,.13*k,.012*k,dark);
      c(x,y+.088*k,z,.111*k,.018*k,alloy);
      c(x,y+.098*k,z,.073*k,.006*k,ink);
    }
  }
  function pallet({b},x,z,k) {
    for (let i=-1; i<=1; i++) b(x+i*.39*k,.064*k,z,.127*k,.128*k,.88*k,pine);
    for (let i=-2; i<=2; i++) b(x,.14*k,z+i*.18*k,1.08*k,.045*k,.153*k,paper);
  }
  function edge({b},x,z,w,d,color,t=.05,y=.016) {
    for (const i of both) {
      b(x+i*w/2,y,z,t,.009,d,color,2);
      b(x,y,z+i*d/2,w+t,.009,t,color,2);
    }
  }
  function corners({b},x,z,w,d,color,t=.06) {
    for (const i of both) for (const j of both) {
      b(x+i*w*.5,.041,z+j*(d*.5-.18),t,.015,.36,color,2);
      b(x+i*(w*.5-.18),.041,z+j*d*.5,.36,.015,t,color,2);
    }
  }
  function arrow({b},x,z,angle,k,color) {
    // Horizontal bevel-faced chevron, pointing along the rotation.
    for (const i of both) {
      const dx=-.052*k, dz=.085*k*i;
      b(x+cos(angle)*dx-sin(angle)*dz,.032,z+sin(angle)*dx+cos(angle)*dz,
        .234*k,.012,.063*k,color,2,angle-.75*i);
    }
  }

  function belt(g,x,length,rollers=true) {
    const {b,c,low}=g;
    b(x,.755,0,length,.13,.72,dark);
    b(x,.846,0,length,.06,.59,ink);
    for (const i of both) {
      b(x,.825,i*.34,length,.124,.07,steel,1);
      b(x,.89,i*.34,length,.035,.072,bright,1);
    }
    if (rollers && !low) {
      const n=Math.floor(length/.154);
      for (let i=0;i<n;i++) c(x+((i+.5)/n-.5)*length,.843,0,.06,.60,alloy,2);
    } else b(x,.886,0,length,.03,.59,steel);
  }

  function hmi({b,c,low},x,z) {
    b(x,.935,z,.074,.65,.075,steel);
    b(x,1.25,z,.397,.39,.16,enamel);
    b(x,1.28,z+.085,.351,.259,.026,ink);
    if (!low) {
      for (let i=0;i<3;i++) {
        b(x-.046,1.21+.06*i,z+.1,.185,.032,.012,0x1f4858,2);
        b(x-.09+.021*i,1.21+.06*i,z+.112,.086+.04*i,.032,.012,i===2?yellow:mint,2);
      }
      b(x+.103,1.272,z+.106,.052,.138,.01,ocean,2);
      c(x+.125,1.115,z+.1,.046,.036,yellow,2,0);
      c(x+.125,1.115,z+.127,.031,.03,orange,2,0);
      for (let j=0;j<3;j++) c(x-.12+j*.065,1.115,z+.09,.02,.027,j===2?mint:dark,2,0);
    }
  }

  const lightHeight=kind=>kind==="press"?2.53:kind==="feed"?1.31:kind==="pack"?2.09:1.98;
  function beacon(model,kind) {
    const height=lightHeight(kind);
    model.c(.843,height-.149,-.51,.049,.793,steel);
    model.c(.843,height+.172,-.51,.105,.074,dark);
    for(let i=0;i<3;i++) model.c(.843,height+.26+.115*i,-.51,.089,.1,[0x16584f,0x795938,0x713039][i],1,0);
    model.c(.843,height+.56,-.51,.089,.045,black);
  }
  function housing(g) {
    const {b,low}=g;
    g.ao(.03,0,3.65,2.83,.39);
    b(0,.129,0,1.82,.235,1.24,dark);
    b(0,.445,0,2.066,.51,1.39,enamel);
    b(0,.213,0,2.09,.075,1.403,ocean);
    b(0,.72,0,2.16,.093,1.48,steel,1);
    b(0,.778,0,2.13,.026,1.47,enamel);
    belt(g,0,2.20,false);
    if (low) return;
    for(const i of both) {
      b(.208,.459,i*.7,.018,.43,.015,alloy);
      for (const j of both) {
        b(.798*j,.093,.557*i,.23,.168,.213,ink);
        b(.474*j+.1,.613,i*.716,.14,.03,.042,dark);
        b(1.035*j,.47,i*.5,.025,.32,.057,alloy);
      }
      for(let j=0;j<4;j++) b(i*1.041,.347+.073*j,0,.028,.03,.474,dark);
    }
    b(-.78,.545,.703,.28,.13,.026,dark);
    b(-.814,.566,.719,.15,.019,.008,mint,2);
    for(let i=0;i<4;i++) b(-.877+.047*i,.513,.72,.021,.034,.008,white);
  }
  function backplate({b,low},height,color) {
    b(0,height-.127,-.036,2.045,.26,1.35,color);
    b(0,height+.014,-.036,2.086,.056,1.397,bright);
    b(0,height-.172,.646,2.049,.102,.04,ocean);
    b(0,height-.264,.46,1.753,.043,.088,cyan,2);
    for(const i of both) {
      b(.893*i,(height+.638)/2,-.544,.25,height-.576,.276,enamel);
      b(.983*i,(height+.638)/2,-.394,.053,height-.576,.053,steel);
    }
    if(low) return;
    b(-.48,height+.056,-.179,.702,.083,.816,steel,1);
    for(let i=0;i<6;i++) b(-.75+i*.109,height+.1,-.176,.056,.017,.72,ink);
    b(.71,height-.157,.67,.424,.133,.013,ink);
    for(let i=0;i<5;i++) b(.552+i*.067,height-.16,.69,.024,.098,.012,i<2?white:yellow);
  }
  function press(g) {
    const {b,c,low}=g;
    backplate(g,2.437,white);
    b(0,1.339,-.606,1.68,1.115,.153,ink);
    b(0,.92,0,.892,.143,.753,dark);
    b(0,1.002,0,.663,.047,.605,alloy,1);
    for(const i of both) {
      b(i*.77,1.494,.559,.135,1.499,.137,yellow);
      if(!low) {
        b(i*.77,1.489,.639,.048,1.328,.021,ink);
        for(const j of both) {
          c(i*.573,1.462,j*.365,.055,1.442,bright);
          c(i*.573,.882,j*.365,.091,.182,steel);
        }
        b(i*.66,1.414,.536,.055,1.19,.063,steel);
      }
    }
    c(0,2.443,0,.317,.372,dark);
    c(0,2.63,0,.308,.058,alloy);
    c(0,2.678,0,.182,.079,ocean,1,0);
    if(!low) {
      // Hydraulic lines, body ribs and anchor bolts.
      for(const i of both){
        b(.305*i,1.427,-.518,.055,1.037,.077,steel);
        for(const j of both)c(i*.449,2.482,j*.377,.046,.089,alloy);
      }
      g.r(.27,2.56,.011,.526,2.578,.016,.036,ink);
      g.r(.526,2.578,.016,.552,2.457,.027,.036,ink);
      b(0,2.115,.502,1.67,.101,.227,yellow,6);
      b(-.7,1.517,-.08,.03,1.171,.88,0x61bcc5,4);
      b(.7,1.517,-.08,.03,1.171,.88,0x61bcc5,4);
      b(0,1.504,.503,1.31,1.091,.015,0x61bcc5,4);
    }
    hmi(g,.917,.86);
  }
  function feeder(g) {
    const {b,c,low}=g;
    // Revolving vibratory bowl and a robot on a separate plinth.
    b(-.492,.467,.175,.932,.913,.945,alloy);
    c(-.492,.967,.175,.476,.369,dark);
    c(-.492,1.217,.175,.624,.169,alloy);
    c(-.492,1.308,.175,.621,.069,bright);
    c(-.492,1.345,.175,.549,.012,steel);
    c(-.492,1.413,.175,.201,.133,enamel);
    if(!low) {
      for(const i of both) c(-.492,1.038+i*.054,.175,.482,.03,mint);
      b(.022,1.151,.296,.676,.045,.225,bright,1);
      for (const i of both) b(.022,1.187,.296+i*.108,.676,.087,.018,alloy,1);
    }
    c(.39,1.03,-.426,.271,.473,ink);
    c(.39,1.271,-.426,.251,.133,amber,1,0);
    hmi(g,.825,.718);
  }
  function bridge(g,kind) {
    const {b,c,low}=g;
    const pack=kind==="pack", cut=kind==="cut";
    backplate(g,pack?2.058:1.94,pack?ocean:enamel);
    for (const i of both) {
      b(i*.811,1.348,.489,.115,1.19,.121,alloy,1);
      b(i*.811,1.342,.553,.053,1.02,.02,ink);
      b(i*.814,.862,.505,.162,.202,.17,ocean);
    }
    if(pack) {
      b(.13,1.28,-.591,1.25,1.05,.104,dark);
      c(.53,2.262,-.066,.265,.302,paper,2,0);
      c(.53,2.262,.099,.129,.04,enamel,2);
      c(.53,2.262,.138,.058,.08,dark,2);
      b(.421,2.06,.151,.097,.563,.092,dark);
      if(!low) {
        // Two vertical feed rolls.
        for (const i of both) c(i*.623,1.426,.26,.097,.865,bright);
        b(-.409,1.74,-.048,.33,.18,.515,alloy);
        c(-.409,1.58,.163,.086,.141,ink);
        c(-.409,1.51,.163,.069,.025,cyan,1,2);
      }
    } else if (cut) {
      b(0,1.311,-.547,1.78,1.063,.158,steel);
      b(0,1.213,.47,1.392,.684,.037,0x4da2bd,4);
      b(0,1.641,.47,1.449,.174,.217,yellow,6);
    } else if(kind==="inspect") {
      b(0,1.15,-.518,1.332,.762,.145,ink);
      c(0,1.746,0,.274,.313,dark);
      c(0,1.515,0,.187,.221,bright);
      c(0,1.355,0,.156,.125,ink);
      c(0,1.29,0,.122,.031,cyan,1,2);
      for (const i of both) {
        b(i*.638,1.319,0,.065,.49,.516,ocean);
        b(i*.596,1.32,0,.023,.416,.475,cyan,2);
      }
    } else {
      for(const i of both) c(0,1.623,i*.202,.058,1.573,bright,0);
      b(-.482,1.964,-.19,.263,.241,.213,ocean);
    }
    hmi(g,-.878,.735);
  }

  function machine(g,entry,bare=false) {
    const {kind}=entry.s;
    if(!bare)housing(g);
    beacon(g,kind);
    if(kind==="feed") feeder(g);
    else if(kind==="press") press(g);
    else bridge(g,kind);
  }

  function record(g,e,layer){
    if(layer!=="motion"){
      g.ao(0,0,3.2,3.2,.41);
      g.b(0,.262,0,1.83,.523,1.67,0x3c5667);
      g.b(0,.579,0,1.825,.114,1.654,0xf1f7fc);
    }
    if(layer==="building")return;
    const present=e.m.state==="event"||e.m.state==="hold";
    const h=e.selected?1.306:present?.86:.45;
    g.b(0,.635+h/2,0,1.133,h,1.093,e.selected?0x079e9a:present?0x3688c0:0x8299a9);
    if(e.selected)corners(g,0,0,2.2,2.1,0xe6ac32);
  }

  const warnings=[0xffad11,yellow,0xff9335,0xf39d20];
  function activity(g,e,p,selected) {
    const {b,c,r,low}=g, {kind}=e.s, [color]=e.status;
    const work=p<.23? p/.23 : p>.77? (1-p)/.23 : 1;
    const step=(1-cos(2*PI*max(0,min(1,(p-.23)/.54))))/2;
    const progressX=p<.5?work-1:1-work;
    const active=e.hasPart;
    const light=lightHeight(kind);
    const index=color===0xff4131?2:warnings.includes(color)?1:0;
    c(.843,light+.26+.115*index,-.51,.103,.104,color,1,2);
    b(0,.699,.749,1.966,.041,.022,color,2);
    if (selected||index===2) corners(g,0,0,2.405,2.068,index===2?orange:mint,.113);
    if(kind==="press") {
      const y=1.657-step*.374;
      c(0,(y+2.191)/2,0,.134,2.191-y,bright);
      b(0,y,0,1.288,.188,.82,yellow);
      b(0,y-.101,0,.795,.088,.636,dark);
      b(0,y,.421,1.016,.119,.027,yellow,6);
      if(active) part(g,progressX,.905+.123*work,0,1);
    } else if(kind==="feed") {
      if (!low) for(let j=0;j<10;j++) {
        const a=(j+p)*PI/5;
        c(-.492+.401*cos(a),1.374,.175+.401*sin(a),.102,.051,enamel);
      }
      // Two fixed-length links. Solve the elbow-up triangle in the vertical
      // plane through the shoulder and wrist as the gripper picks and places.
      const u=.5-.5*cos(2*PI*p), wx=-.496+.978*u, wz=.171-.145*u;
      const wy=mixHeight(u);
      const dx=wx-.39, dy=wy-1.36, dz=wz+.426, d=hypot(dx,dy,dz),radius=hypot(dx,dz);
      const along=(d*d+.686**2-.929**2)/(2*d),rise=Math.sqrt(max(0,.686**2-along*along));
      const span=(along*radius-rise*dy)/(d*radius);
      const jx=.39+span*dx, jy=1.36+(along*dy+rise*radius)/d, jz=-.426+span*dz;
      r(.39,1.36,-.426,jx,jy,jz,.153,amber);
      r(jx,jy,jz,wx,wy,wz,.125,amber);
      joint(g,.39,1.36,-.426);
      joint(g,jx,jy,jz);
      joint(g,wx,wy,wz);
      c(wx,wy-.193,wz,.101,.241,dark);
      hClaw(g,wx,wy-.349,wz,p>.54?.128:.077);
      if(active){
        if(p<=.5)part(g,wx,wy-.548,wz,.83);
        else part(g,.482+.985*(p-.5),.915,.026,.83);
      }
    } else if(kind==="pack") {
      if(active) carton(g,progressX,.907,0,1.088);
      const y=1.712-.217*step;
      b(.044,y,0,.58,.139,.654,paper);
      b(.044,y-.105,0,.668,.082,.65,steel,1);
      c(.044,(1.929+y)/2,0,.079,1.929-y,bright);
    } else if(kind==="cut") {
      if(active) b(progressX,.938,0,.86,.068,.45,bright,1);
      b(0,1.461-.281*step,0,.123,.438,.795,alloy,1);
      b(0,1.24-.281*step,0,.078,.039,.786,ink);
    } else if(kind==="inspect") {
      if(active) {
        part(g,progressX,.921,0,1.066);
        b(.341*sin(2*PI*p),1.057,0,.023,.025,.639,cyan,2);
      }
    } else {
      const x=.373*cos(2*PI*p), y=1.362-.116*step;
      b(x,1.629,0,.316,.232,.487,ocean);
      c(x,y,0,.126,.301,steel);
      c(x,y-.243,0,.042,.193,bright);
      if(active) part(g,progressX,.908,0,1.124);
    }
  }
  const mixHeight=u=>2.043-.58*u+1.77*u*(1-u);
  function joint({c,low},x,y,z) {
    c(x,y,z,.184,.335,amber,2,0);
    if(!low){
      c(x,y,z+.163,.118,.042,dark,2);
      c(x,y,z+.198,.087,.034,alloy,2);
    }
  }
  function hClaw(g,x,y,z,a) {
    g.b(x,y,z,.238,.073,.08,ink);
    for(const i of both) g.b(x+i*a,y-.067,z,.036,.117,.046,steel);
  }

  const racks=[-4.68,-1.75].map(z=>({x:-13.2,z,C:1,S:0,w:.93,d:1.32,h:2.9}));
  // Same directed links and grid as plant._Shuttle. Common berths are
  // independent, apart from collinear overlap (plant_ops.conflicts).
  function routes(stations){
    const points=[[-1,3],...stations.map(s=>[s.x,s.y]),[10,3]];
    const side=([x,y],[u,v],[a,b])=>(u-x)*(b-y)-(v-y)*(a-x);
    function crosses(a,b,c,d){
      const x=side(a,b,c),y=side(a,b,d);
      if(!x&&!y){
        const k=a[0]===b[0]?1:0;
        return Math.max(Math.min(a[k],b[k]),Math.min(c[k],d[k]))<
          Math.min(Math.max(a[k],b[k]),Math.max(c[k],d[k]));
      }
      return b!==c&&x*y<=0&&side(c,d,a)*side(c,d,b)<=0;
    }
    // Clip against the open unit cell. A tangent at a corner doesn't enter.
    function enters(a,b,p){
      let lo=0,hi=1;
      for(let k=0;k<2;k++){
        const length=b[k]-a[k],center=p[k]-a[k];
        if(!length){if(center)return false;continue;}
        const t=center/length,r=.5/Math.abs(length);
        lo=Math.max(lo,t-r);hi=Math.min(hi,t+r);
      }
      return hi-lo>1e-9;
    }
    const links=points.slice(1).map((b,i)=>{
      const a=points[i],through=[];
      for(let j=1;j<points.length-1;j++){
        if(j!==i&&j!==i+1&&enters(a,b,points[j]))through.push(j);
      }
      const seconds=Math.ceil(Math.sqrt((a[0]-b[0])**2+(a[1]-b[1])**2));
      return {seconds,through,cross:[]};
    });
    let pairs=0;
    for(let i=0;i<links.length;i++)for(let j=i+1;j<links.length;j++){
      if(crosses(points[i],points[i+1],points[j],points[j+1])){
        links[i].cross.push(j+1);links[j].cross.push(i+1);pairs++;
      }
    }
    return {links,pairs,passes:links.filter(t=>t.through.length).length};
  }

  function deck(g,scene,isolated=false) {
    const {b,c,ao}=g, {width:w,depth:d,fixed,csv}=scene;
    // Cast concrete table with expansion joints and high-contrast safety margins.
    ao(.18,.29,w*1.32,d*1.67,.225,-.383);
    b(0,-.256,0,w-.136,.206,d-.136,0x899dab);
    b(0,-.146,0,w,.155,d,0xa6b6bd);
    b(0,-.051,0,w+.005,.093,d+.006,0xcbd8dd,csv?0:3);
    edge(g,0,0,w-.327,d-.327,white,.05);
    if(csv||isolated)return;
    if(fixed) {
      edge(g,0,0,w-.968,3.403,yellow,.075);
      // Floor traffic arrows and marked operator aisle.
      for(let x=-6;x<=6;x+=3) for(let j=0;j<2;j++) arrow(g,x+.246*j,2.116,0,1.07,white);
      for(const i of both) {
        belt(g,i*2.275,2.54);
        for(const j of both) {
          const x=i*2.277+j*.888;
          ao(x,0,.856,1.556,.305);
          for(const a of both) {
            b(x,.381,a*.295,.092,.769,.09,steel,1);
            b(x,.06,a*.295,.19,.119,.235,dark);
          }
          b(x,.256,0,.089,.063,.683,alloy);
          c(x,.772,.421,.151,.232,dark,2);
          c(x,.772,.548,.106,.036,ocean,2,0);
        }
        for(let j=0;j<2;j++) arrow(g,i*2.275+j*.246,.816,0,1.19,ocean);
        belt(g,i*6.139,1.031);
        b(i*6.332,.366,0,.294,.681,.692,dark);
        for(const z of both) {
          b(i*6.958,.296,z*1.295,.085,.573,.084,yellow);
          b(i*6.958,.426,z*1.295,.087,.077,.086,ink);
        }
      }
      // Inspection exit and side reject tray, separate from unfinished work.
      b(6.277,.487,.782,.644,.854,.695,steel);
      b(6.277,.965,.782,.674,.151,.742,ink);
      b(6.277,1.045,.782,.56,.021,.598,0x874535);
      b(6.277,.906,1.168,.617,.082,.037,orange);
      for(const i of both)b(6.277+i*.309,1.078,.782,.057,.115,.722,orange);
      for (const e of scene.entries) {
        edge(g,e.x,e.z,2.382,2.124,0x90aeb4,.041,.017);
        b(e.x,.032,-1.99,1.69,.018,.306,0x8fa3ac,6);
      }
    } else {
      for (const i of both) {
        b(i*12,.008,0,.079,.012,14.25,yellow);
        b(i*12+i*.25,.008,0,.082,.012,14.25,white);
      }
      const route=[[-13.2,1.2],...scene.layout.map(e=>[e.x,e.z]),[13.2,1.2]];
      route.slice(1).forEach(([x,z],i)=>{
        const [x0,z0]=route[i], length=Math.hypot(x-x0,z-z0), angle=Math.atan2(z-z0,x-x0);
        const link=scene.routes?.links[i];
        const color=link?.through.length?0xd45834:link?.cross.length?0xe6a231:0x95b4bd;
        b((x+x0)/2,.012,(z+z0)/2,length,.013,.32,color,0,angle);
        arrow(g,(x+x0)/2,(z+z0)/2,angle,1.55,ocean);
      });
      // Stock shelving and the outbound staging lanes are fixed location landmarks.
      for (const {z} of racks) {
        ao(-13.2,z,3.55,4.55,.385);
        for(const i of both)for(const j of both)b(-13.2+i*.85,1.45,z+j*1.24,.14,2.9,.14,steel);
        for(const y of [.16,1.39,2.71]) b(-13.2,y,z,1.812,.135,2.628,amber);
        for(const i of both)for(const j of both)b(-13.2+i*.85,.228,z+j*1.24,.16,.452,.16,yellow);
      }
      for(let i=0;i<3;i++) {
        const z=1.2+i*1.974;
        edge(g,13.2,z,1.92,1.85,white,.073);
        pallet(g,13.2,z,1.39);
      }
      edge(g,-13.2,1.2,2.21,2.135,white,.076);
      pallet(g,-13.2,1.2,1.486);
      for(let j=-3;j<=3;j++) arrow(g,j*3.1,7.62,0,2,white);
      // Distinguish the receiving area and shipping dock without inventing movements.
      for (const x of [-13.2,13.2]) {
        b(x,.029,6.287,1.862,.025,.327,yellow,6);
        for (const i of both) c(x+.941*i,.478,6.287,.082,.921,yellow,1,0);
      }
    }
  }

  function loads(g,f,scene,transfers) {
    if(scene.csv) return;
    if(scene.fixed){
      for(let i=0;i<2;i++){
        const n=min(8,(f.buffers?.[i]||0)-Number(scene.entries[i+1]?.hasPart||false));
        for(let j=0;j<n;j++) {
          const x=(i-.5)*4.55+(.5-(j+.5)/n)*2.336;
          part(g,x,.909,0,min(1,6/n));
        }
      }
      if(f.latest) {
        if(f.latest.rejected)part(g,6.277,1.062,.782,1.09);
        else carton(g,6.218,.906,0,1.074);
      }
      return;
    }
    for(const group of scene.layout) {
      const n=min(5,group.queue||0);
      for(let i=0;i<n;i++) part(g,group.x+(i-(n-1)/2)*.32,.055,group.z+.973,.77);
    }
    const n=min(12,max(0,f.finished||0));
    for(let j=0;j<n;j++) carton(g,13.2+(j%2-.5)*.687,.23,1.2+Math.floor(j/4)*1.974+(Math.floor(j/2)%2-.5)*.61,1.328);
    const m=min(16,(f.materials||[]).reduce((n,x)=>n+(x.stock||0),0));
    for(let j=0;j<m;j++) carton(g,-13.2+(j%2-.5)*.767,.228+Math.floor(j/4)%2*1.23,
      -4.68+Math.floor(j/8)*2.93+(Math.floor(j/2)%2-.5)*1.04,1.472);
    const low=g.low;
    for(const tr of transfers){
      // Face the active leg, with a white leading light and a red tail.
      g.begin(tr.x,tr.z,1,tr.angle,low);
      g.ao(0,0,2.31,1.83,.411);
      g.b(0,.189,0,1.037,.232,.617,ink);
      g.b(0,.324,0,1.137,.163,.724,yellow);
      g.b(0,.417,0,.983,.06,.628,steel);
      for(const i of both)for(const j of both)g.c(.316*i,.119,.295*j,.111,.099,dark,2);
      if (tr.qty) {
        if(tr.kind==="finished")carton(g,0,.448,0,1.327);
        else part(g,0,.45,0,1.442);
      }
      for (const i of both) g.b(.541*i,.36,0,.074,.109,.375,i>0?white:orange,2);
    }
    if(transfers.length)g.begin(0,0,1,0,low);
  }

  return {routes, deck, housing, machine, record, activity, loads, corners, stateOf, racks};
})();
