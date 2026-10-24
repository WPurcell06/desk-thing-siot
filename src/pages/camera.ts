import type { Page } from "../main";
import { Snapshot, Frame, xiaoCmd, onFrame, onSnap } from "../api";

// The camera runs only while this page is open: it is switched on at entry and always off on exit.
export function cameraPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <div class="camwrap"><img id="img" alt=""><div class="off" id="off"><div class="big">📷✕</div><div>Camera off</div></div>
    <div class="live" id="live"><i></i>LIVE</div><div class="toast" id="toast"></div></div>
  <div class="side">
    <div class="stats">
      <div class="stat" style="min-width:110px"><b id="fps">–</b><span>FPS</span></div>
      <div class="stat" style="min-width:110px"><b id="size">–</b><span>frame size</span></div>
      <div class="stat" style="min-width:110px"><b id="res">–</b><span>resolution</span></div></div>
    <button id="priv" class="big-btn"></button>
    <div class="lbl">Resolution</div><div class="row" id="b-res"></div>
    <div class="lbl">Brightness / contrast</div>
    <div class="row"><button data-k="bright" data-d="-1">B −</button><button data-k="bright" data-d="1">B +</button>
      <button data-k="contrast" data-d="-1">C −</button><button data-k="contrast" data-d="1">C +</button></div>
    <button id="snap" class="primary">Snapshot (full-res)</button>
    <div class="lbl" id="note"></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const img = $<HTMLImageElement>("#img");
  let on = true, res = "qvga", bright = 0, contrast = 0, snap: Snapshot | null = null;
  let times: number[] = [], toastT = 0;

  const setOn = (v: boolean) => {
    on = v;
    xiaoCmd(v ? "cam on" : "cam off");
    if (v) { xiaoCmd(`cam res ${res}`); }
    else { times = []; img.removeAttribute("src"); }
    render();
  };
  const render = () => {
    $("#off").style.display = on ? "none" : "flex";
    $("#live").style.display = on ? "flex" : "none";
    const p = $("#priv"); p.textContent = on ? "Turn camera OFF (privacy)" : "Camera is OFF — tap to turn on";
    p.classList.toggle("is-off", !on);
    if (!on) { $("#fps").textContent = "–"; $("#size").textContent = "–"; }
    el.querySelectorAll("#b-res button").forEach((b) => b.classList.toggle("sel", (b as HTMLElement).dataset.r === res));
  };
  for (const r of ["qvga", "vga", "svga"]) {
    const b = document.createElement("button"); b.textContent = r.toUpperCase(); b.dataset.r = r;
    b.onclick = () => { res = r; if (on) xiaoCmd(`cam res ${r}`); render(); };
    $("#b-res").append(b);
  }
  el.querySelectorAll<HTMLElement>("[data-k]").forEach((b) => (b.onclick = () => {
    if (!on) return;
    const k = b.dataset.k!, d = +b.dataset.d!;
    const v = Math.max(-2, Math.min(2, (k === "bright" ? bright : contrast) + d));
    if (k === "bright") bright = v; else contrast = v;
    xiaoCmd(`cam ${k} ${v}`);
    $("#note").textContent = `brightness ${bright}, contrast ${contrast}`;
  }));
  $("#priv").onclick = () => setOn(!on);
  $("#snap").onclick = () => { if (!on) return; $("#note").textContent = "capturing full-res still…"; xiaoCmd("snap"); };

  const offFrame = onFrame((f: Frame) => {
    if (!on) return;
    img.src = f.src;
    if ($("#note").textContent === "waiting for camera…") $("#note").textContent = "";
    const now = performance.now(); times.push(now); while (times.length && now - times[0] > 2000) times.shift();
    $("#fps").textContent = times.length > 1 ? ((times.length - 1) / ((now - times[0]) / 1000)).toFixed(1) : "–";
    $("#size").textContent = `${(f.len / 1024).toFixed(1)} KB`;
    $("#res").textContent = `${f.w}×${f.h}`;
  });
  const offSnap = onSnap((s) => {
    const t = $("#toast"); t.textContent = `Saved ${s.path} (${s.w}×${s.h}, ${(s.len / 1024).toFixed(0)} KB)`; t.style.opacity = "1";
    clearTimeout(toastT); toastT = window.setTimeout(() => (t.style.opacity = "0"), 4000);
    $("#note").textContent = "";
  });

  setOn(true);
  return {
    el,
    update(s: Snapshot) {
      snap = s;
      const x = s.xiao;
      if (!x.linked) $("#note").textContent = `XIAO not connected (${x.error || x.port})`;
      else if (on && x.cam_on === false && times.length === 0) $("#note").textContent = "waiting for camera…";
    },
    destroy() { offFrame(); offSnap(); xiaoCmd("cam off"); void snap; },
  };
}
