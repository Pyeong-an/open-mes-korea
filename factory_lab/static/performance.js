"use strict";

(() => {
  const key = "lab.eco";
  const button = document.querySelector("#eco");
  const listeners = new Set();
  let eco = navigator.hardwareConcurrency <= 4 || navigator.deviceMemory <= 4 ||
            navigator.connection?.saveData === true;
  try {
    const saved = localStorage.getItem(key);
    if(saved !== null) eco = saved === "1";
  } catch { /* Preferences still work for this page. */ }
  function apply(value) {
    eco = value;
    button.setAttribute("aria-pressed", String(eco));
    button.title = "절전 모드 " + (eco ? "켜짐" : "꺼짐") + " · 화면 해상도와 갱신 빈도를 낮춥니다.";
    for(const listener of listeners) listener();
  }
  // The first frame repaints the entire display. While its key is unchanged,
  // only retain the region that moving objects or their labels can overwrite.
  function backdrop(target) {
    let bitmap, surface, previous=null, stored=null, left=0, top=0;
    function clear() {
      if(bitmap)bitmap.width=bitmap.height=0;
      bitmap=surface=null;
      previous=stored=null;
    }
    function paint(key, draw, bounds) {
      const {width,height}=target.canvas;
      if(key===null||width*height>1000000){
        clear();
        draw(target);
        return;
      }
      if(key!==previous){
        previous=key;
        draw(target);
        return;
      }
      if(key!==stored){
        // Copy at integer offsets after rasterizing on the full display.
        // Clipping the vector draw itself can change antialiased edges.
        draw(target);
        const [x0,y0,x1,y1]=bounds();
        left=Math.max(0,Math.floor(x0));
        top=Math.max(0,Math.floor(y0));
        const w=Math.min(width,Math.ceil(x1))-left;
        const h=Math.min(height,Math.ceil(y1))-top;
        if(w<=0||h<=0){clear();return;}
        if(!bitmap)bitmap=document.createElement("canvas");
        if(bitmap.width!==w)bitmap.width=w;
        if(bitmap.height!==h)bitmap.height=h;
        if(!surface)surface=bitmap.getContext("2d",{alpha:false});
        if(!surface){clear();return;}
        surface.drawImage(target.canvas,-left,-top);
        stored=key;
        return;
      }
      target.setTransform(1,0,0,1,0,0);
      target.drawImage(bitmap,left,top);
    }
    return {paint,clear};
  }
  window.labPower = {
    backdrop,
    get eco() { return eco; },
    get dpr() { return Math.min(window.devicePixelRatio || 1, eco ? 1 : 2); },
    get interval() { return eco ? 1000/15 : 1000/30; },
    onChange(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    }
  };
  button.onclick = () => {
    apply(!eco);
    try { localStorage.setItem(key, eco ? "1" : "0"); } catch {}
  };
  window.addEventListener("storage", event => {
    if(event.key === key) apply(event.newValue === "1");
  });
  apply(eco);
})();
