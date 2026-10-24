import type { Page } from "../main";
import { Snapshot, Servo, servoCall } from "../api";
import { confirmDialog } from "../ui";

// SC09: 1024 steps over 300 degrees. The gauge spans -150..+150 degrees from straight up.
const deg = (pos: number) => (pos * 300) / 1023;
const toAngle = (pos: number) => ((pos / 1023) * 300 - 150) * (Math.PI / 180) - Math.PI / 2;
const SPEEDS: [string, number][] = [["Slow", 100], ["Medium", 200], ["Fast", 300]];

export function servoPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <canvas id="gauge" width="600" height="580"></canvas>
  <div class="side" style="width:auto;flex:1">
    <div class="stats">
      <div class="stat" style="min-width:110px"><b id="pos">–</b><span>position</span></div>
      <div class="stat" style="min-width:90px"><b id="volts">–</b><span>volts</span></div>
      <div class="stat" style="min-width:90px"><b id="temp">–</b><span>°C</span></div>
      <div class="stat" style="min-width:90px"><b id="load">–</b><span>load</span></div></div>
    <div class="lbl" id="power"></div>
    <div class="row"><button id="go" class="primary" style="flex:2">Move to target</button>
      <button id="scan">Scan IDs</button></div>
    <div class="lbl">Speed</div><div class="row" id="b-speed"></div>
    <div class="lbl">Presets (tap to go; Save stores the current target)</div>
    <div class="row" id="b-pre"></div><div class="row" id="b-save"></div>
    <button id="stop" class="stop">STOP · torque off</button>
    <div class="lbl" id="note"></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const g = $<HTMLCanvasElement>("#gauge").getContext("2d")!;
  let sv: Servo | null = null, snap: Snapshot | null = null;
  let target = 520, speed = 100, raf = 0, dragging = false;
  const CX = 300, CY = 300, R = 230;

  const posFromPointer = (e: PointerEvent) => {
    const r = $<HTMLCanvasElement>("#gauge").getBoundingClientRect();
    const x = (e.clientX - r.left) * (600 / r.width) - CX, y = (e.clientY - r.top) * (580 / r.height) - CY;
    let a = Math.atan2(x, -y) * (180 / Math.PI);            // 0 = straight up, clockwise positive
    a = Math.max(-150, Math.min(150, a));
    const p = Math.round(((a + 150) / 300) * 1023);
    return sv ? Math.max(sv.min_pos, Math.min(sv.max_pos, p)) : p;
  };
  const cv = $<HTMLCanvasElement>("#gauge");
  cv.onpointerdown = (e) => { cv.setPointerCapture(e.pointerId); dragging = true; target = posFromPointer(e); };
  cv.onpointermove = (e) => { if (dragging) target = posFromPointer(e); };
  cv.onpointerup = cv.onpointercancel = () => { dragging = false; };

  const draw = () => {
    g.clearRect(0, 0, 600, 580); g.lineCap = "round";
    const a0 = toAngle(0), a1 = toAngle(1023);
    g.lineWidth = 26; g.strokeStyle = "#1d2330"; g.beginPath(); g.arc(CX, CY, R, a0, a1); g.stroke();
    if (sv) {
      g.strokeStyle = "#2b3a52"; g.beginPath(); g.arc(CX, CY, R, toAngle(sv.min_pos), toAngle(sv.max_pos)); g.stroke();
    }
    g.fillStyle = "#6b768a"; g.font = "13px system-ui"; g.textAlign = "center";
    for (const p of [0, 256, 512, 768, 1023]) {
      const a = toAngle(p); g.fillText(`${deg(p).toFixed(0)}°`, CX + Math.cos(a) * (R + 36), CY + Math.sin(a) * (R + 36) + 4);
    }
    // target handle
    const ta = toAngle(target);
    g.strokeStyle = "#4da3ff"; g.lineWidth = 3; g.setLineDash([6, 6]); g.beginPath(); g.moveTo(CX, CY); g.lineTo(CX + Math.cos(ta) * R, CY + Math.sin(ta) * R); g.stroke(); g.setLineDash([]);
    g.fillStyle = "#4da3ff"; g.beginPath(); g.arc(CX + Math.cos(ta) * R, CY + Math.sin(ta) * R, 22, 0, 7); g.fill();
    g.fillStyle = "#04101f"; g.font = "bold 13px system-ui"; g.fillText("GO", CX + Math.cos(ta) * R, CY + Math.sin(ta) * R + 5);
    // actual position needle
    if (sv?.present) {
      const pa = toAngle(sv.pos);
      g.strokeStyle = "#3ddc84"; g.lineWidth = 8; g.beginPath(); g.moveTo(CX, CY); g.lineTo(CX + Math.cos(pa) * (R - 34), CY + Math.sin(pa) * (R - 34)); g.stroke();
      g.fillStyle = "#e8ecf4"; g.beginPath(); g.arc(CX, CY, 12, 0, 7); g.fill();
      g.font = "bold 44px system-ui"; g.fillText(`${deg(sv.pos).toFixed(0)}°`, CX, CY + 110);
      g.font = "16px system-ui"; g.fillStyle = "#8b95a8"; g.fillText(`target ${deg(target).toFixed(0)}° (${target})`, CX, CY + 140);
    } else {
      g.fillStyle = "#8b95a8"; g.font = "22px system-ui"; g.fillText(sv?.enabled ? "No servo" : "Servo disabled", CX, CY + 100);
    }
    raf = requestAnimationFrame(draw);
  };
  draw();

  const go = async (pos: number, label: string) => {
    if (!sv?.present) return;
    if (!sv.armed) {
      const ok = await confirmDialog("Move the servo?", `It will go to ${deg(pos).toFixed(0)}° (${label}) at ${speed} steps/s with torque enabled. Keep fingers and cables clear of the horn. STOP is always available.`, "Move");
      if (!ok) return;
      await servoCall("servo_arm");
    }
    await servoCall("servo_move", { pos, speed });
  };
  $("#go").onclick = () => go(target, "target");
  $("#scan").onclick = () => { $("#note").textContent = "scanning IDs 0-253…"; servoCall("servo_scan"); };
  $("#stop").onclick = () => servoCall("servo_stop");
  for (const [l, v] of SPEEDS) {
    const b = document.createElement("button"); b.textContent = `${l} ${v}`; b.dataset.v = String(v);
    b.onclick = () => { speed = Math.min(v, sv?.max_speed ?? v); render(); }; $("#b-speed").append(b);
  }
  for (const n of ["desk", "user", "parked"]) {
    const b = document.createElement("button"); b.textContent = n[0].toUpperCase() + n.slice(1); b.dataset.n = n;
    b.onclick = () => { const p = sv?.presets[n]; if (p != null) { target = p; go(p, n); } }; $("#b-pre").append(b);
    const sb = document.createElement("button"); sb.textContent = `Save → ${n}`; sb.style.fontSize = "14px";
    sb.onclick = async () => { if (await confirmDialog(`Save ${deg(target).toFixed(0)}° as "${n}"?`, "Stored in bench.presets.toml on the Pi.", "Save")) servoCall("servo_preset", { name: n, pos: target }); };
    $("#b-save").append(sb);
  }
  const render = () => el.querySelectorAll("#b-speed button").forEach((b) => b.classList.toggle("sel", (b as HTMLElement).dataset.v === String(speed)));
  render();

  return {
    el,
    destroy: () => cancelAnimationFrame(raf),
    update(s: Snapshot) {
      snap = s; sv = s.servo;
      const t = s.sys.throttled;
      $("#power").textContent = `Pi power: ${s.sys.undervolt ? "UNDER-VOLTAGE now" : "OK"} (get_throttled ${t})`;
      $("#power").style.color = s.sys.undervolt ? "var(--warn)" : "var(--dim)";
      if (!sv.present) {
        for (const id of ["pos", "volts", "temp", "load"]) $("#" + id).textContent = "–";
        $("#note").textContent = !sv.enabled ? "Disabled in bench.toml." : sv.echo === false
          ? "No echo: the Pi can't hear the data line. Check pin 10 (GPIO15) → servo data, pin 8 (GPIO14) → 1 kΩ → same line." : "No reply. Check servo power (V+ pin 4, GND pin 14), ID and baud.";
      } else {
        $("#pos").textContent = `${sv.pos}`; $("#volts").textContent = sv.volts.toFixed(1); $("#temp").textContent = String(sv.temp); $("#load").textContent = String(sv.load);
        $("#note").textContent = sv.scan ? `IDs found: ${sv.scan.join(", ") || "none"}` : sv.armed ? "Moves armed (STOP disarms)." : "Moves are locked until you confirm the first one.";
      }
      void snap;
    },
  };
}
