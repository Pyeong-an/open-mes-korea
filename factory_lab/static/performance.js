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
  window.labPower = {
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
