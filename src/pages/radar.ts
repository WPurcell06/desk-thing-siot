import type { Page } from "../main";
import { Snapshot, Radar, xiaoCmd } from "../api";
import { confirmDialog } from "../ui";

const COL = { moving: "#ffb020", still: "#4da3ff", both: "#ffb020", none: "#555d6e" } as const;
const WINDOW_MS = 120_000;
interface Sample { t: number; state: Radar["state"]; dist: number; present: boolean }

export function radarPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <div style="display:flex;flex-direction:column;gap:12px">
    <canvas id="fan" width="800" height="400"></canvas>
    <canvas id="gates" width="800" height="96"></canvas>
    <canvas id="tl" width="800" height="80"></canvas>
  </div>
  <div class="side">
    <div class="state none" id="st">–</div>
    <div class="stats"><div class="stat" style="min-width:120px"><b id="d">–</b><span>distance</span></div>
      <div class="stat" style="min-width:120px"><b id="e">–</b><span>energy move / still</span></div></div>
    <div class="lbl" id="link"></div>
    <div class="lbl">Resolution</div><div class="row" id="b-res"></div>
    <div class="lbl">Max range (gates)</div><div class="row" id="b-range"></div>
    <div class="lbl">Sensitivity</div><div class="row" id="b-sens"></div>
    <div class="lbl">Absence timeout</div><div class="row" id="b-to"></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const fan = $<HTMLCanvasElement>("#fan").getContext("2d")!;
  const gates = $<HTMLCanvasElement>("#gates").getContext("2d")!;
  const tl = $<HTMLCanvasElement>("#tl").getContext("2d")!;
  const hist: Sample[] = [];
  let snap: Snapshot | null = null;
  let raf = 0;

  // ---- settings (each behind a confirmation) ----
  const timeout = () => snap?.xiao.cfg?.timeout_s ?? 5;
  const maxGate = () => snap?.xiao.cfg?.max_gate ?? 8;
  const apply = async (title: string, detail: string, cmds: string[]) => {
    if (!(await confirmDialog(title, detail))) return;
    for (const c of cmds) await xiaoCmd(c);
    await xiaoCmd("cfg?");
  };
  const mk = (id: string, items: [string, () => boolean, () => void][]) => {
    const row = $("#" + id);
    for (const [label, , fn] of items) { const b = document.createElement("button"); b.textContent = label; b.onclick = fn; row.append(b); }
    return () => items.forEach(([, sel], i) => row.children[i].classList.toggle("sel", sel()));
  };
  const gm = () => snap?.xiao.radar?.gate_m ?? snap?.xiao.cfg?.gate_m ?? 0.75;
  const sens = () => snap?.xiao.cfg?.sens_move?.[0];
  const refresh = [
    mk("b-res", [
      ["0.2 m fine", () => gm() === 0.2, () => apply("Switch to 0.2 m gates?", "Restarts the radar (about 3 s). Range drops to 1.8 m. Re-run calibration afterwards.", ["res 0.2"])],
      ["0.75 m wide", () => gm() === 0.75, () => apply("Switch to 0.75 m gates?", "Restarts the radar (about 3 s). Range grows to 6.75 m. Re-run calibration afterwards.", ["res 0.75"])],
    ]),
    mk("b-range", [3, 6, 8].map((n): [string, () => boolean, () => void] => [n === 8 ? "8 (full)" : String(n), () => maxGate() === n,
      () => apply(`Limit range to ${n} gates?`, `Targets beyond gate ${n} are ignored (${(n * gm()).toFixed(1)} m).`, [`set maxgate ${n} ${timeout()}`])])),
    mk("b-sens", ([["High", 25], ["Medium", 40], ["Low", 60]] as [string, number][]).map(([l, v]): [string, () => boolean, () => void] => [l, () => sens() === v,
      () => apply(`Set ${l.toLowerCase()} sensitivity?`, `Sets every gate's threshold to ${v} (lower = more sensitive). Overwrites any calibration.`, [`set sens all ${v} ${v}`])])),
    mk("b-to", [5, 30, 60].map((s): [string, () => boolean, () => void] => [`${s} s`, () => timeout() === s,
      () => apply(`Absence timeout ${s} s?`, "How long the radar holds presence after the last detection.", [`set maxgate ${maxGate()} ${s}`])])),
  ];

  // ---- drawing ----
  const fanDraw = (now: number) => {
    const c = fan, W = 800, H = 400, r = snap?.xiao.radar;
    c.clearRect(0, 0, W, H);
    const cx = W / 2, cy = H - 14, R = H - 34;
    const maxM = 9 * (r?.gate_m ?? gm());
    const px = (m: number) => (m / maxM) * R;
    // sweep (cosmetic: the sensor measures range only, not bearing)
    const a = Math.PI * (0.15 + 0.7 * (0.5 + 0.5 * Math.sin(now / 1400)));
    const g = c.createRadialGradient(cx, cy, 0, cx, cy, R);
    g.addColorStop(0, "#4da3ff00"); g.addColorStop(1, "#4da3ff30");
    c.fillStyle = g; c.beginPath(); c.moveTo(cx, cy); c.arc(cx, cy, R, -a - 0.12, -a + 0.12); c.closePath(); c.fill();
    // grid
    c.strokeStyle = "#2a3242"; c.lineWidth = 1; c.fillStyle = "#6b768a"; c.font = "13px system-ui";
    const step = maxM <= 2.5 ? 0.5 : 1;
    for (let m = step; m <= maxM + 0.01; m += step) {
      c.beginPath(); c.arc(cx, cy, px(m), Math.PI, 2 * Math.PI); c.stroke();
      c.fillText(`${m % 1 ? m.toFixed(1) : m} m`, cx + 4, cy - px(m) + 14);
    }
    for (const d of [0, 45, 90, 135, 180]) { const t = Math.PI * (d / 180); c.beginPath(); c.moveTo(cx, cy); c.lineTo(cx - Math.cos(t) * R, cy - Math.sin(t) * R); c.stroke(); }
    // max-gate limit
    const lim = snap?.xiao.cfg?.max_gate;
    if (lim && lim < 8) { c.strokeStyle = "#ff4d4d55"; c.setLineDash([6, 6]); c.beginPath(); c.arc(cx, cy, px(lim * (r?.gate_m ?? gm())), Math.PI, 2 * Math.PI); c.stroke(); c.setLineDash([]); }
    // trails: past ranges fade out over 4 s
    for (const s of hist) {
      const age = now - s.t; if (age > 4000 || !s.present || s.dist <= 0) continue;
      c.globalAlpha = 0.35 * (1 - age / 4000); c.strokeStyle = COL[s.state]; c.lineWidth = 4;
      c.beginPath(); c.arc(cx, cy, px(s.dist), -Math.PI / 2 - 0.2, -Math.PI / 2 + 0.2); c.stroke();
    }
    c.globalAlpha = 1;
    // blip: range arc + glow on the centre axis
    if (r?.presence && r.dist_cm > 0) {
      const d = px(r.dist_cm / 100), col = COL[r.state];
      const pulse = r.state === "still" ? 1 + 0.15 * Math.sin(now / 600) : 1 + 0.35 * Math.sin(now / 120);
      c.strokeStyle = col; c.lineWidth = 6; c.beginPath(); c.arc(cx, cy, d, -Math.PI / 2 - 0.35, -Math.PI / 2 + 0.35); c.stroke();
      const bx = cx, by = cy - d, rg = c.createRadialGradient(bx, by, 0, bx, by, 34 * pulse);
      rg.addColorStop(0, col); rg.addColorStop(1, col + "00");
      c.fillStyle = rg; c.beginPath(); c.arc(bx, by, 34 * pulse, 0, 7); c.fill();
      c.fillStyle = "#fff"; c.beginPath(); c.arc(bx, by, 6, 0, 7); c.fill();
    }
    c.fillStyle = "#e8ecf4"; c.beginPath(); c.arc(cx, cy, 7, 0, 7); c.fill();
    c.fillStyle = "#6b768a"; c.fillText("range only, no bearing", 10, 20);
  };

  const gatesDraw = () => {
    const c = gates, W = 800, H = 96, r = snap?.xiao.radar;
    c.clearRect(0, 0, W, H); c.fillStyle = "#151922"; c.fillRect(0, 0, W, H);
    c.font = "12px system-ui"; c.textAlign = "center";
    if (!r?.gate_move || !r.gate_still) { c.fillStyle = "#6b768a"; c.fillText("per-gate energy: waiting for engineering mode", W / 2, H / 2); c.textAlign = "left"; return; }
    const bw = W / 9;
    for (let i = 0; i < 9; i++) {
      const x = i * bw + bw / 2;
      const mv = r.gate_move[i] / 100 * (H - 26), st = r.gate_still[i] / 100 * (H - 26);
      c.fillStyle = COL.moving; c.fillRect(x - 24, H - 16 - mv, 22, mv);
      c.fillStyle = COL.still; c.fillRect(x + 2, H - 16 - st, 22, st);
      c.fillStyle = "#6b768a"; c.fillText(`${(i * (r.gate_m ?? 0.75)).toFixed(1)} m`, x, H - 3);
    }
    c.textAlign = "left";
  };

  const tlDraw = (now: number) => {
    const c = tl, W = 800, H = 80, maxM = 9 * gm();
    c.clearRect(0, 0, W, H); c.fillStyle = "#151922"; c.fillRect(0, 0, W, H);
    for (const s of hist) {
      const x = ((s.t - (now - WINDOW_MS)) / WINDOW_MS) * W;
      c.fillStyle = COL[s.state]; c.globalAlpha = s.present ? 0.9 : 0.25;
      const h = s.present ? 10 + (1 - Math.min(1, s.dist / 100 / maxM)) * (H - 30) : 4;
      c.fillRect(x, H - 14 - h, 3, h);
    }
    c.globalAlpha = 1; c.fillStyle = "#6b768a"; c.font = "12px system-ui";
    c.fillText("−2:00", 4, H - 2); c.fillText("−1:00", W / 2 - 14, H - 2); c.fillText("now", W - 28, H - 2);
    c.fillText("presence (height = closeness)", 4, 12);
  };

  const loop = () => {
    const now = Date.now();
    fanDraw(now); gatesDraw(); tlDraw(now);
    raf = requestAnimationFrame(loop);
  };
  loop();

  return {
    el,
    destroy: () => cancelAnimationFrame(raf),
    update(s: Snapshot) {
      snap = s;
      const x = s.xiao, r = x.radar, now = Date.now();
      const live = x.linked && r && x.radar_age_ms < 2000;
      $("#link").textContent = !x.linked ? `XIAO not connected (${x.error || x.port})` : !live ? "Linked, but no radar data" : `${x.fw} · gate ${(r!.gate_m ?? 0).toFixed(2)} m`;
      const st = $("#st");
      if (!live) { st.textContent = "No data"; st.className = "state none"; $("#d").textContent = "–"; $("#e").textContent = "–"; }
      else {
        const label = !r!.presence ? "Away" : r!.state === "moving" ? "Present: moving" : "Present: still";
        st.textContent = label; st.className = `state ${r!.presence ? (r!.state === "moving" ? "moving" : "still") : "none"}`;
        $("#d").textContent = r!.presence ? `${(r!.dist_cm / 100).toFixed(2)} m` : "–";
        $("#e").textContent = `${r!.energy_move} / ${r!.energy_still}`;
        if (!hist.length || now - hist[hist.length - 1].t >= 200) {
          hist.push({ t: now, state: r!.state, dist: r!.dist_cm, present: r!.presence });
          while (hist.length && now - hist[0].t > WINDOW_MS) hist.shift();
        }
      }
      refresh.forEach((f) => f());
    },
  };
}
