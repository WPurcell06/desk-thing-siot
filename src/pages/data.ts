import type { Page } from "../main";
import { GROUPS, VarInfo, SeriesResult, RecStatus, getVariables, getSeries, getStatus } from "../dataapi";

const COLOURS = ["#4da3ff", "#ffb020", "#3ddc84", "#c792ea", "#ff6b6b", "#5fd3e6"];
const BINARY = new Set(["presence", "under_voltage", "throttled"]);
const WINDOWS: [string, number][] = [["1 min", 60], ["5 min", 300], ["30 min", 1800], ["3 h", 10800]];
const MAX_SELECTED = 6;

function fmt(v: number | null | undefined, name: string): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (BINARY.has(name)) return v >= 0.5 ? "yes" : "no";
  const a = Math.abs(v);
  return a >= 1000 ? v.toFixed(0) : a >= 100 ? v.toFixed(0) : a >= 10 ? v.toFixed(1) : v.toFixed(2);
}

export function dataPage(): Page {
  const el = document.createElement("div");
  el.className = "datapage";
  el.innerHTML = `
  <nav class="dmenu">
    <div class="dtabs" id="tabs"></div>
    <div class="dsub" id="sub" hidden></div>
    <div class="dvars" id="vars"></div>
    <div class="dhint" id="hint"></div>
  </nav>
  <section class="dmain">
    <div class="dbar">
      <div class="dwin" id="wins"></div>
      <button id="live" class="dpill">Live</button>
      <div class="dstatus" id="pills"></div>
    </div>
    <canvas id="cv" width="956" height="580"></canvas>
  </section>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const cv = $<HTMLCanvasElement>("#cv");
  const ctx = cv.getContext("2d")!;

  let vars: VarInfo[] = [];
  let group: VarInfo["group"] = "radar";
  let gateKind: "still" | "move" = "still";
  let selected: string[] = ["presence", "energy_still", "energy_move", "lux"];
  let seconds = 300;
  let live = true;
  let data: SeriesResult | null = null;
  let status: (RecStatus & { mock: boolean; reachable: boolean }) | null = null;
  let timer = 0;
  let busy = false;

  const colourOf = (name: string) => COLOURS[selected.indexOf(name) % COLOURS.length];

  // ---------- left menu ----------
  function drawTabs() {
    const tabs = $("#tabs");
    tabs.replaceChildren();
    for (const g of GROUPS) {
      const b = document.createElement("button");
      b.className = "dtab" + (g.id === group ? " on" : "");
      b.textContent = g.label;
      const n = selected.filter((s) => vars.find((v) => v.name === s)?.group === g.id).length;
      if (n) { const c = document.createElement("i"); c.textContent = String(n); b.append(c); }
      b.onclick = () => { group = g.id; drawMenu(); };
      tabs.append(b);
    }
  }
  function drawMenu() {
    drawTabs();
    const sub = $("#sub");
    sub.hidden = group !== "gates";
    if (group === "gates") {
      sub.replaceChildren();
      for (const k of ["still", "move"] as const) {
        const b = document.createElement("button");
        b.className = "dtab" + (gateKind === k ? " on" : "");
        b.textContent = k === "still" ? "Still" : "Moving";
        b.onclick = () => { gateKind = k; drawMenu(); };
        sub.append(b);
      }
    }
    const list = $("#vars");
    list.replaceChildren();
    for (const v of vars.filter((x) => x.group === group && (group !== "gates" || x.name.startsWith("gate_" + gateKind)))) {
      const on = selected.includes(v.name);
      const b = document.createElement("button");
      b.className = "dvar" + (on ? " on" : "");
      b.dataset.name = v.name;
      const last = status?.last?.[v.name]?.v;
      b.innerHTML = `<i style="background:${on ? colourOf(v.name) : "transparent"};border-color:${on ? colourOf(v.name) : "#566"}"></i><span></span><em></em>`;
      (b.querySelector("span") as HTMLElement).textContent = v.label;
      (b.querySelector("em") as HTMLElement).textContent = fmt(last, v.name) + (v.unit && !BINARY.has(v.name) && v.unit !== "code" ? " " + v.unit : "");
      b.onclick = () => toggle(v.name);
      list.append(b);
    }
    $("#hint").textContent = `${selected.length} of ${MAX_SELECTED} shown. Tap to add or remove.`;
  }
  function toggle(name: string) {
    const i = selected.indexOf(name);
    if (i >= 0) { if (selected.length > 1) selected.splice(i, 1); }
    else if (selected.length < MAX_SELECTED) selected.push(name);
    else { $("#hint").textContent = `Already showing ${MAX_SELECTED}. Remove one first.`; return; }
    drawMenu();
    refresh(true);
  }
  function updateValues() {
    el.querySelectorAll<HTMLElement>(".dvar").forEach((b) => {
      const v = vars.find((x) => x.name === b.dataset.name);
      if (!v) return;
      (b.querySelector("em") as HTMLElement).textContent = fmt(status?.last?.[v.name]?.v, v.name) + (v.unit && !BINARY.has(v.name) && v.unit !== "code" ? " " + v.unit : "");
    });
  }

  // ---------- top bar ----------
  const wins = $("#wins");
  for (const [label, s] of WINDOWS) {
    const b = document.createElement("button");
    b.className = "dpill" + (s === seconds ? " on" : "");
    b.textContent = label;
    b.onclick = () => { seconds = s; wins.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); refresh(true); };
    wins.append(b);
  }
  const liveBtn = $<HTMLButtonElement>("#live");
  liveBtn.onclick = () => { live = !live; liveBtn.textContent = live ? "Live" : "Paused"; liveBtn.classList.toggle("warn", !live); if (live) refresh(true); };
  liveBtn.classList.add("on");

  function drawPills() {
    const p = $("#pills");
    p.replaceChildren();
    const add = (text: string, cls: string) => { const s = document.createElement("span"); s.className = "pill " + cls; s.textContent = text; p.append(s); };
    if (!status) return;
    if (status.mock) add("MOCK DATA", "warn");
    else if (!status.reachable) add("NO RECORDER", "err");
    else add(status.recording ? `REC ${status.run_id}` : "NOT RECORDING", status.recording ? "ok" : "err");
    const r = status.rates;
    if (r && !status.mock) add(`radar ${r.radar?.toFixed(1)} Hz · light ${r.light?.toFixed(1)} Hz`, "dim");
    if (status.radar_gap) add("RADAR GAP", "err");
    if (status.throttled?.under_voltage_now) add("UNDER-VOLTAGE", "err");
    else if (status.throttled?.under_voltage_seen) add("under-voltage seen", "warn");
  }

  // ---------- chart ----------
  function draw() {
    const W = cv.width, H = cv.height;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#151922";
    ctx.fillRect(0, 0, W, H);
    if (!data) { ctx.fillStyle = "#8b95a8"; ctx.font = "20px system-ui"; ctx.fillText("Loading…", 24, 40); return; }
    if (status && !status.mock && !status.reachable) {
      ctx.fillStyle = "#8b95a8"; ctx.font = "600 22px system-ui";
      ctx.fillText("The recorder is not running.", 24, 44);
      ctx.font = "16px system-ui";
      ctx.fillText("Start it with: sudo systemctl start desk-recorder   (steps in hub/deploy/RECORDER.md)", 24, 74);
      return;
    }
    const rows = selected.length, left = 150, right = 12, top = 6, axis = 24;
    const rh = (H - top - axis) / rows;
    const n = data.n, x0 = left, x1 = W - right;
    const xAt = (i: number) => x0 + (i / Math.max(1, n - 1)) * (x1 - x0);
    selected.forEach((name, r) => {
      const y0 = top + r * rh, y1 = y0 + rh - 6;
      const vals = data!.series[name] || [];
      const nums = vals.filter((v): v is number => v !== null);
      const binary = BINARY.has(name);
      let lo = nums.length ? Math.min(...nums) : 0, hi = nums.length ? Math.max(...nums) : 1;
      if (binary) { lo = 0; hi = 1; }
      if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
      const pad = binary ? 0 : (hi - lo) * 0.1;
      lo -= pad; hi += pad;
      const yAt = (v: number) => y1 - ((v - lo) / (hi - lo)) * (y1 - y0 - 8) - 4;
      const col = colourOf(name);
      // row background and label
      ctx.fillStyle = r % 2 ? "#171c27" : "#131720";
      ctx.fillRect(0, y0, W, rh - 4);
      const info = vars.find((v) => v.name === name);
      ctx.fillStyle = col; ctx.fillRect(0, y0, 4, rh - 4);
      ctx.font = "600 15px system-ui"; ctx.fillStyle = "#e8ecf4";
      ctx.fillText((info?.label || name).slice(0, 18), 14, y0 + 22);
      const lastv = [...vals].reverse().find((v) => v !== null);
      ctx.font = "700 26px system-ui"; ctx.fillStyle = col;
      ctx.fillText(fmt(lastv ?? null, name), 14, y0 + 54);
      ctx.font = "13px system-ui"; ctx.fillStyle = "#8b95a8";
      if (info?.unit && !binary && info.unit !== "code") ctx.fillText(info.unit, 14, y0 + 72);
      if (!binary && nums.length) ctx.fillText(`${fmt(Math.min(...nums), name)} to ${fmt(Math.max(...nums), name)}`, 14, y0 + (info?.unit ? 90 : 72));
      // grid
      ctx.strokeStyle = "#232a38"; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x0, y1); ctx.lineTo(x1, y1); ctx.stroke();
      // series
      ctx.strokeStyle = col; ctx.fillStyle = col + "33"; ctx.lineWidth = 2;
      if (binary) {
        // one solid block per run of "on" samples
        let runStart = -1;
        const cell = (x1 - x0) / n;
        for (let i = 0; i <= n; i++) {
          const on = i < n && vals[i] !== null && vals[i] !== undefined && (vals[i] as number) >= 0.5;
          if (on && runStart < 0) runStart = i;
          if (!on && runStart >= 0) { ctx.fillRect(xAt(runStart), y0 + 6, Math.max(2, (i - runStart) * cell), y1 - y0 - 8); runStart = -1; }
        }
      } else {
        ctx.beginPath();
        let pen = false;
        for (let i = 0; i < n; i++) {
          const v = vals[i];
          if (v === null || v === undefined) { pen = false; continue; }
          if (!pen) { ctx.moveTo(xAt(i), yAt(v)); pen = true; } else ctx.lineTo(xAt(i), yAt(v));
        }
        ctx.stroke();
      }
    });
    // time axis
    ctx.font = "13px system-ui"; ctx.fillStyle = "#8b95a8";
    const ticks = 5;
    for (let k = 0; k <= ticks; k++) {
      const secAgo = Math.round(((ticks - k) / ticks) * seconds);
      const label = k === ticks ? "now" : secAgo >= 3600 ? `-${(secAgo / 3600).toFixed(1)} h` : secAgo >= 120 ? `-${Math.round(secAgo / 60)} min` : `-${secAgo} s`;
      const x = x0 + (k / ticks) * (x1 - x0);
      ctx.textAlign = k === 0 ? "left" : k === ticks ? "right" : "center";
      ctx.fillText(label, x, H - 6);
    }
    ctx.textAlign = "left";
  }

  // ---------- data loop ----------
  async function refresh(force = false) {
    if (busy || (!live && !force)) return;
    busy = true;
    try {
      const [s, d] = await Promise.all([getStatus(), getSeries(selected, seconds)]);
      status = s;
      if (live || force) data = d;
      drawPills(); updateValues(); draw();
    } finally { busy = false; }
  }

  getVariables().then((v) => { vars = v; drawMenu(); refresh(true); });
  timer = window.setInterval(() => refresh(false), 1000);
  drawMenu();
  draw();
  return { el, destroy() { clearInterval(timer); } };
}
