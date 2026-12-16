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
  // Keep one opaque, unscaled background only after a view repeats. Larger
  // displays and camera gestures draw the original vectors directly.
  function backdrop(target) {
    let bitmap, surface, previous=null, stored=null;
    function clear() {
      if(bitmap)bitmap.width=bitmap.height=0;
      bitmap=surface=null;
      previous=stored=null;
    }
    function paint(key, draw) {
      const {width,height}=target.canvas;
      if(bitmap&&(bitmap.width!==width||bitmap.height!==height))clear();
      if(key===null||key!==previous||width*height>1000000){
        previous=key;
        draw(target);
        return;
      }
      if(!bitmap){
        bitmap=document.createElement("canvas");
        bitmap.width=width;
        bitmap.height=height;
        surface=bitmap.getContext("2d",{alpha:false});
      }
      if(!surface){draw(target);return;}
      if(key!==stored){
        draw(surface);
        stored=key;
      }
      target.setTransform(1,0,0,1,0,0);
      target.drawImage(bitmap,0,0);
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
