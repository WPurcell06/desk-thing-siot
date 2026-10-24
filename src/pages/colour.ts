import type { Page } from "../main";
import type { Snapshot } from "../api";

// CIE 1931 2-degree spectral locus (nm -> x, y), every 10 nm from 380 to 700.
const LOCUS: [number, number][] = [[.1741,.0050],[.1738,.0049],[.1733,.0048],[.1726,.0048],[.1714,.0051],[.1689,.0069],[.1644,.0109],[.1566,.0177],[.1440,.0297],[.1241,.0578],[.0913,.1327],[.0454,.2950],[.0082,.5384],[.0139,.7502],[.0743,.8338],[.1547,.8059],[.2296,.7543],[.3016,.6923],[.3731,.6245],[.4441,.5547],[.5125,.4866],[.5752,.4242],[.6270,.3725],[.6658,.3340],[.6915,.3083],[.7079,.2920],[.7190,.2809],[.7260,.2740],[.7300,.2700],[.7320,.2680],[.7334,.2666],[.7347,.2653]];
const WINDOW_MS = 120_000;

// Kim et al. cubic approximation of the Planckian locus (1667-25000 K).
function planck(T: number): [number, number] {
  const x = T <= 4000 ? -0.2661239e9 / T ** 3 - 0.2343589e6 / T ** 2 + 0.8776956e3 / T + 0.179910
                      : -3.0258469e9 / T ** 3 + 2.1070379e6 / T ** 2 + 0.2226347e3 / T + 0.240390;
  const y = T <= 2222 ? -1.1063814 * x ** 3 - 1.3481102 * x ** 2 + 2.18555832 * x - 0.20219683
          : T <= 4000 ? -0.9549476 * x ** 3 - 1.37418593 * x ** 2 + 2.09137015 * x - 0.16748867
                      : 3.081758 * x ** 3 - 5.8733867 * x ** 2 + 3.75112997 * x - 0.37001483;
  return [x, y];
}

// Approximate on-screen colour of a chromaticity at a given brightness (0..1), via linear sRGB.
function swatch(x: number, y: number, bright: number): string {
  const Y = 1, X = (x * Y) / y, Z = ((1 - x - y) * Y) / y;
  let r = 3.2406 * X - 1.5372 * Y - 0.4986 * Z, g = -0.9689 * X + 1.8758 * Y + 0.0415 * Z, b = 0.0557 * X - 0.204 * Y + 1.057 * Z;
  const m = Math.max(r, g, b, 1e-6); [r, g, b] = [r, g, b].map((v) => Math.max(0, v / m) * bright);
  const f = (v: number) => Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055));
  return `rgb(${f(r)},${f(g)},${f(b)})`;
}

interface Pt { t: number; lux: number; x: number | null; y: number | null }

export function colourPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <canvas id="cie" width="480" height="560"></canvas>
  <div class="side" style="width:auto;flex:1">
    <div id="sw" class="swatch"></div>
    <div class="stats">
      <div class="stat" style="min-width:120px"><b id="lux">–</b><span>lux</span></div>
      <div class="stat" style="min-width:120px"><b id="cct">–</b><span>CCT (K)</span></div>
      <div class="stat" style="min-width:120px"><b id="xy">–</b><span>CIE x, y</span></div></div>
    <canvas id="spark" width="720" height="130"></canvas>
    <div class="row"><button id="cover" class="primary">Cover test</button><div class="lbl" id="note" style="flex:2">Point it at a lamp, then try the cover test.</div></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const cie = $<HTMLCanvasElement>("#cie").getContext("2d")!;
  const sp = $<HTMLCanvasElement>("#spark").getContext("2d")!;
  const hist: Pt[] = [];
  let cur: Pt | null = null, raf = 0, status = "";
  let test: { base: number; min: number; end: number } | null = null;

  const W = 480, H = 560, PX = (x: number) => 40 + (x / 0.8) * (W - 60), PY = (y: number) => H - 40 - (y / 0.9) * (H - 60);
  const drawCie = () => {
    const c = cie; c.clearRect(0, 0, W, H); c.fillStyle = "#151922"; c.fillRect(0, 0, W, H);
    c.strokeStyle = "#2a3242"; c.lineWidth = 1; c.fillStyle = "#6b768a"; c.font = "12px system-ui";
    for (let v = 0; v <= 0.8; v += 0.1) { c.beginPath(); c.moveTo(PX(v), PY(0)); c.lineTo(PX(v), PY(0.9)); c.stroke(); c.fillText(v.toFixed(1), PX(v) - 8, H - 22); }
    for (let v = 0; v <= 0.9; v += 0.1) { c.beginPath(); c.moveTo(PX(0), PY(v)); c.lineTo(PX(0.8), PY(v)); c.stroke(); c.fillText(v.toFixed(1), 8, PY(v) + 4); }
    // horseshoe, filled with approximate colours via a clip
    c.save(); c.beginPath(); LOCUS.forEach(([x, y], i) => (i ? c.lineTo(PX(x), PY(y)) : c.moveTo(PX(x), PY(y)))); c.closePath(); c.clip();
    for (let gx = 0; gx <= 0.8; gx += 0.02) for (let gy = 0.02; gy <= 0.9; gy += 0.02) { c.fillStyle = swatch(gx, gy, 0.55); c.fillRect(PX(gx), PY(gy + 0.02), PX(0.02) - PX(0) + 1, PY(0) - PY(0.02) + 1); }
    c.restore();
    c.strokeStyle = "#e8ecf4"; c.lineWidth = 1.5; c.beginPath(); LOCUS.forEach(([x, y], i) => (i ? c.lineTo(PX(x), PY(y)) : c.moveTo(PX(x), PY(y)))); c.closePath(); c.stroke();
    // Planckian locus with labels
    c.strokeStyle = "#fff"; c.lineWidth = 2; c.beginPath();
    for (let T = 1700; T <= 20000; T *= 1.05) { const [x, y] = planck(T); T === 1700 ? c.moveTo(PX(x), PY(y)) : c.lineTo(PX(x), PY(y)); }
    c.stroke(); c.fillStyle = "#fff";
    for (const T of [2700, 4000, 6500]) { const [x, y] = planck(T); c.beginPath(); c.arc(PX(x), PY(y), 3, 0, 7); c.fill(); c.fillText(`${T} K`, PX(x) + 6, PY(y) - 6); }
    // trail + current
    const now = Date.now(); let last: Pt | null = null;
    for (const p of hist) {
      if (p.x == null || p.y == null || now - p.t > 20000) continue;
      c.globalAlpha = 0.6 * (1 - (now - p.t) / 20000); c.fillStyle = "#fff"; c.beginPath(); c.arc(PX(p.x), PY(p.y), 3, 0, 7); c.fill(); last = p;
    }
    c.globalAlpha = 1;
    if (cur && cur.x != null && cur.y != null) {
      const pulse = 1 + 0.2 * Math.sin(now / 250);
      c.strokeStyle = "#000"; c.lineWidth = 3; c.beginPath(); c.arc(PX(cur.x), PY(cur.y), 9 * pulse, 0, 7); c.stroke();
      c.strokeStyle = "#fff"; c.lineWidth = 2; c.stroke();
    }
    void last;
  };

  const drawSpark = () => {
    const c = sp, w = 720, h = 130, now = Date.now(); c.clearRect(0, 0, w, h); c.fillStyle = "#151922"; c.fillRect(0, 0, w, h);
    const ly = (lux: number) => h - 22 - (Math.log10(Math.max(lux, 0.1)) + 1) / 6 * (h - 36); // 0.1 .. 100k lux
    c.strokeStyle = "#2a3242"; c.fillStyle = "#6b768a"; c.font = "12px system-ui";
    for (const v of [1, 100, 10000]) { c.beginPath(); c.moveTo(0, ly(v)); c.lineTo(w, ly(v)); c.stroke(); c.fillText(`${v} lx`, 6, ly(v) - 3); }
    c.fillText("−2:00", 6, h - 5); c.fillText("−1:00", w / 2 - 14, h - 5); c.fillText("now", w - 30, h - 5);
    c.lineWidth = 2; c.beginPath(); let first = true;
    for (const p of hist) { const x = ((p.t - (now - WINDOW_MS)) / WINDOW_MS) * w; first ? c.moveTo(x, ly(p.lux)) : c.lineTo(x, ly(p.lux)); first = false; }
    c.strokeStyle = "#4da3ff"; c.stroke();
  };

  const loop = () => { drawCie(); drawSpark(); raf = requestAnimationFrame(loop); };
  loop();

  $("#cover").onclick = () => {
    if (!cur) return;
    test = { base: cur.lux, min: cur.lux, end: Date.now() + 8000 };
    $("#note").textContent = `Cover the sensor now (${cur.lux.toFixed(0)} lx before)…`;
  };

  return {
    el,
    destroy: () => cancelAnimationFrame(raf),
    update(s: Snapshot) {
      const c = s.colour, now = Date.now();
      if (!c.present) {
        cur = null;
        $("#sw").style.background = "#222"; $("#sw").textContent = c.error || "Sensor not detected";
        for (const id of ["lux", "cct", "xy"]) $("#" + id).textContent = "–";
        $("#note").textContent = c.enabled ? "Check wiring: VIN pin 1, SDA pin 3, SCL pin 5, GND pin 9." : "Disabled in bench.toml.";
        return;
      }
      cur = { t: now, lux: c.lux, x: c.x, y: c.y };
      if (!hist.length || now - hist[hist.length - 1].t >= 500) { hist.push(cur); while (hist.length && now - hist[0].t > WINDOW_MS) hist.shift(); }
      const bright = Math.min(1, 0.2 + 0.8 * (Math.log10(c.lux + 1) / 3.5));
      const sw = $("#sw");
      sw.style.background = c.x != null && c.y != null ? swatch(c.x, c.y, bright) : "#050505";
      sw.textContent = c.x == null ? "Too dark" : "";
      $("#lux").textContent = c.lux >= 100 ? c.lux.toFixed(0) : c.lux.toFixed(1);
      $("#cct").textContent = c.cct ? c.cct.toFixed(0) : "–";
      $("#xy").textContent = c.x != null ? `${c.x.toFixed(3)}, ${c.y!.toFixed(3)}` : "–";
      if (test) {
        test.min = Math.min(test.min, c.lux);
        if (now > test.end) {
          const ok = test.min < Math.max(test.base * 0.3, 1);
          status = ok ? `PASS: ${test.base.toFixed(0)} → ${test.min.toFixed(1)} lx when covered` : `FAIL: lux only fell ${test.base.toFixed(0)} → ${test.min.toFixed(1)}`;
          (window as any).benchResults = { ...(window as any).benchResults, colour: { pass: ok, note: status, at: new Date().toISOString() } };
          $("#note").textContent = status; test = null;
        }
      }
    },
  };
}
