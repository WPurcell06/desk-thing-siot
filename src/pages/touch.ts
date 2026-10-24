import type { Page } from "../main";

const COLOURS = ["#4da3ff", "#3ddc84", "#ffb020", "#ff4d4d", "#c77dff", "#2ee6d6", "#ff7ab6", "#d0ff4d", "#fff", "#aaa"];

export function touchPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.innerHTML = `<div class="row"><div class="stat"><b id="n">0</b><span>fingers</span></div>
  <div class="stat"><b id="xy">–</b><span>last x, y</span></div><div class="stat"><b id="fps">–</b><span>FPS</span></div>
  <div class="stat"><b id="acc">–</b><span>corner error px</span></div><button id="clr">Clear</button><button id="corners">Corner test</button></div>
  <canvas width="1248" height="520"></canvas>`;
  const cv = el.querySelector("canvas")!, ctx = cv.getContext("2d")!;
  const $ = (id: string) => el.querySelector("#" + id)!;
  const active = new Map<number, string>();
  const last = new Map<number, [number, number]>();
  let frames = 0, t0 = performance.now(), raf = 0;
  let targets: [number, number][] = [], errs: number[] = [];

  const pos = (e: PointerEvent): [number, number] => {
    const r = cv.getBoundingClientRect();
    return [(e.clientX - r.left) * (cv.width / r.width), (e.clientY - r.top) * (cv.height / r.height)];
  };
  const drawTargets = () => {
    ctx.strokeStyle = "#ffb020"; ctx.lineWidth = 3;
    if (targets.length) { const [x, y] = targets[0]; ctx.beginPath(); ctx.arc(x, y, 28, 0, 7); ctx.moveTo(x - 40, y); ctx.lineTo(x + 40, y); ctx.moveTo(x, y - 40); ctx.lineTo(x, y + 40); ctx.stroke(); }
  };
  cv.onpointerdown = (e) => {
    cv.setPointerCapture(e.pointerId);
    const c = COLOURS[e.pointerId % COLOURS.length]; active.set(e.pointerId, c);
    const p = pos(e); last.set(e.pointerId, p);
    if (targets.length) {
      errs.push(Math.hypot(p[0] - targets[0][0], p[1] - targets[0][1])); targets.shift();
      if (!targets.length) $("acc").textContent = (errs.reduce((a, b) => a + b, 0) / errs.length).toFixed(1);
      ctx.fillStyle = "#151922"; ctx.fillRect(0, 0, cv.width, cv.height); drawTargets();
    }
    $("n").textContent = String(active.size);
  };
  cv.onpointermove = (e) => {
    const c = active.get(e.pointerId); if (!c) return;
    const p = pos(e), l = last.get(e.pointerId)!;
    ctx.strokeStyle = c; ctx.lineWidth = 6; ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(l[0], l[1]); ctx.lineTo(p[0], p[1]); ctx.stroke();
    last.set(e.pointerId, p); $("xy").textContent = `${p[0] | 0}, ${p[1] | 0}`;
  };
  const up = (e: PointerEvent) => { active.delete(e.pointerId); $("n").textContent = String(active.size); };
  cv.onpointerup = up; cv.onpointercancel = up;
  const clear = () => { ctx.fillStyle = "#151922"; ctx.fillRect(0, 0, cv.width, cv.height); drawTargets(); };
  ($("clr") as HTMLElement).onclick = () => { targets = []; clear(); };
  ($("corners") as HTMLElement).onclick = () => {
    const m = 50, w = cv.width, h = cv.height;
    targets = [[m, m], [w - m, m], [w - m, h - m], [m, h - m]]; errs = []; $("acc").textContent = "…"; clear();
  };
  clear();
  const loop = () => {
    frames++; const now = performance.now();
    if (now - t0 >= 1000) { $("fps").textContent = String(frames); frames = 0; t0 = now; }
    raf = requestAnimationFrame(loop);
  };
  loop();
  return { el, destroy: () => cancelAnimationFrame(raf) };
}
