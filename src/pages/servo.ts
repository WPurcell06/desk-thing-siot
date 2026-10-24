import type { Page } from "../main";
import { Snapshot, Servo, servoCall, mockNod, isTauri } from "../api";
import { confirmDialog } from "../ui";

// SC09: 1024 steps over 300 degrees. The gauge spans -150..+150 degrees from straight up.
const deg = (pos: number) => (pos * 300) / 1023;
const toAngle = (pos: number) => ((pos / 1023) * 300 - 150) * (Math.PI / 180) - Math.PI / 2;
const SPEEDS: [string, number][] = [["Slow", 100], ["Medium", 200], ["Fast", 300]];
const NAMES = ["forward", "down", "back"];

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
    <div class="row" id="b-mode"><button data-m="manual">Manual</button><button data-m="detents">Detents</button></div>
    <div id="sec-manual" class="sec">
      <div class="row"><button id="go" class="primary" style="flex:2">Move to target</button><button id="scan">Scan IDs</button></div>
      <div class="lbl">Speed</div><div class="row" id="b-speed"></div>
      <div class="lbl">Presets (tap to go; Save stores the current target)</div>
      <div class="row" id="b-pre"></div><div class="row" id="b-save"></div>
    </div>
    <div id="sec-detents" class="sec" hidden>
      <div class="state" id="dstate" style="font-size:34px">–</div>
      <div class="lbl" id="dinfo"></div>
      <div class="lbl">Nod the horn toward the next position, or tap one to snap there</div>
      <div class="row" id="b-det"></div>
      <button id="teach">Teach positions…</button>
    </div>
    <div id="sec-teach" class="sec" hidden>
      <div class="lbl">Torque is OFF. Move the horn by hand to each position, then tap its name to save it.</div>
      <div class="row" id="b-tsave"></div>
      <button id="tdone" class="primary">Done</button>
    </div>
    <button id="stop" class="stop">STOP · torque off</button>
    <div class="lbl" id="note"></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const cv = $<HTMLCanvasElement>("#gauge");
  const g = cv.getContext("2d")!;
  let sv: Servo | null = null;
  let target = 520, speed = 100, raf = 0, dragging = false;
  const CX = 300, CY = 300, R = 230;

  const posFromPointer = (e: PointerEvent) => {
    const r = cv.getBoundingClientRect();
    const x = (e.clientX - r.left) * (600 / r.width) - CX, y = (e.clientY - r.top) * (580 / r.height) - CY;
    const a = Math.max(-150, Math.min(150, Math.atan2(x, -y) * (180 / Math.PI)));   // 0 = straight up, clockwise positive
    const p = Math.round(((a + 150) / 300) * 1023);
    return sv && sv.mode === "manual" ? Math.max(sv.min_pos, Math.min(sv.max_pos, p)) : p;
  };
  const mode = () => sv?.mode ?? "manual";
  cv.onpointerdown = (e) => { try { cv.setPointerCapture(e.pointerId); } catch { /* synthetic pointer */ } dragging = true; onDrag(e); };
  cv.onpointermove = (e) => { if (dragging) onDrag(e); };
  cv.onpointerup = cv.onpointercancel = () => { dragging = false; };
  const onDrag = (e: PointerEvent) => {
    if (mode() === "manual") target = posFromPointer(e);
    else if (!isTauri && mode() === "detents") mockNod(posFromPointer(e));    // browser mock: dragging stands in for a hand nodding the horn
  };

  const draw = () => {
    g.clearRect(0, 0, 600, 580); g.lineCap = "round";
    g.lineWidth = 26; g.strokeStyle = "#1d2330"; g.beginPath(); g.arc(CX, CY, R, toAngle(0), toAngle(1023)); g.stroke();
    if (sv && mode() === "manual") { g.strokeStyle = "#2b3a52"; g.beginPath(); g.arc(CX, CY, R, toAngle(sv.min_pos), toAngle(sv.max_pos)); g.stroke(); }
    g.fillStyle = "#6b768a"; g.font = "13px system-ui"; g.textAlign = "center";
    for (const p of [0, 256, 512, 768, 1023]) { const a = toAngle(p); g.fillText(`${deg(p).toFixed(0)}°`, CX + Math.cos(a) * (R + 36), CY + Math.sin(a) * (R + 36) + 4); }
    if (mode() === "manual") {
      const ta = toAngle(target);
      g.strokeStyle = "#4da3ff"; g.lineWidth = 3; g.setLineDash([6, 6]); g.beginPath(); g.moveTo(CX, CY); g.lineTo(CX + Math.cos(ta) * R, CY + Math.sin(ta) * R); g.stroke(); g.setLineDash([]);
      g.fillStyle = "#4da3ff"; g.beginPath(); g.arc(CX + Math.cos(ta) * R, CY + Math.sin(ta) * R, 22, 0, 7); g.fill();
      g.fillStyle = "#04101f"; g.font = "bold 13px system-ui"; g.fillText("GO", CX + Math.cos(ta) * R, CY + Math.sin(ta) * R + 5);
    } else if (sv) {                                    // detent notches: the current one lit, labelled outside the ring
      sv.detents.forEach((d, i) => {
        const a = toAngle(d.pos), cur = mode() === "detents" && i === sv!.detent_idx, x = CX + Math.cos(a) * R, y = CY + Math.sin(a) * R;
        g.strokeStyle = cur ? "#ffb020" : "#3a4660"; g.lineWidth = cur ? 5 : 3; g.beginPath();
        g.moveTo(CX + Math.cos(a) * (R - 26), CY + Math.sin(a) * (R - 26)); g.lineTo(CX + Math.cos(a) * (R + 22), CY + Math.sin(a) * (R + 22)); g.stroke();
        g.fillStyle = cur ? "#ffb020" : "#3a4660"; g.beginPath(); g.arc(x, y, cur ? 13 : 9, 0, 7); g.fill();
        g.fillStyle = cur ? "#ffb020" : "#8b95a8"; g.font = `${cur ? "bold " : ""}16px system-ui`;
        g.fillText(d.name, CX + Math.cos(a) * (R - 62) - Math.sin(a) * 40, CY + Math.sin(a) * (R - 62) + Math.cos(a) * 40 + 5);   // inside the ring (never clips), shifted along the ring so the needle can't cross it
      });
    }
    if (sv?.present) {
      const pa = toAngle(sv.pos);
      g.strokeStyle = sv.detent_state === "snap" && mode() === "detents" ? "#ffb020" : "#3ddc84"; g.lineWidth = 8;
      g.beginPath(); g.moveTo(CX, CY); g.lineTo(CX + Math.cos(pa) * (R - 34), CY + Math.sin(pa) * (R - 34)); g.stroke();
      g.fillStyle = "#e8ecf4"; g.beginPath(); g.arc(CX, CY, 12, 0, 7); g.fill();
      g.textAlign = "center"; g.font = "bold 44px system-ui"; g.fillText(`${deg(sv.pos).toFixed(0)}°`, CX, CY + 110);
      g.font = "16px system-ui"; g.fillStyle = "#8b95a8";
      g.fillText(mode() === "manual" ? `target ${deg(target).toFixed(0)}° (${target})` : mode() === "teach" ? "torque off: move it by hand" : `${sv.detents[sv.detent_idx]?.name ?? ""} · ${sv.detent_state}`, CX, CY + 140);
    } else {
      g.fillStyle = "#8b95a8"; g.font = "22px system-ui"; g.textAlign = "center"; g.fillText(sv?.enabled ? "No servo" : "Servo disabled", CX, CY + 100);
    }
    raf = requestAnimationFrame(draw);
  };
  draw();

  // ---- manual mode ----
  const arm = async (title: string, detail: string, ok: string) => {
    if (sv?.armed) return true;
    if (!(await confirmDialog(title, detail, ok))) return false;
    await servoCall("servo_arm"); return true;
  };
  const go = async (pos: number, label: string) => {
    if (!sv?.present || mode() !== "manual") return;
    if (!(await arm("Move the servo?", `It will go to ${deg(pos).toFixed(0)}° (${label}) at ${speed} steps/s with torque enabled. Keep fingers and cables clear of the horn. STOP is always available.`, "Move"))) return;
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

  // ---- modes ----
  el.querySelectorAll<HTMLElement>("#b-mode button").forEach((b) => (b.onclick = async () => {
    if (!sv?.present) return;
    if (b.dataset.m === "detents" && mode() !== "detents") {
      if (!(await arm("Switch on detents?", "The servo will lock into its positions with torque on and SNAP quickly to the next one when you nod the horn. Keep clear of pinch points. STOP is always available.", "Switch on"))) return;
      await servoCall("servo_detents", { on: true });
    } else if (b.dataset.m === "manual" && mode() !== "manual") {
      await servoCall("servo_detents", { on: false });
      await servoCall("servo_teach", { on: false });
    }
  }));
  $("#teach").onclick = async () => {
    if (await confirmDialog("Teach positions?", "Torque goes OFF so you can move the horn by hand to each position. You then tap a name to save the horn's current position for it.", "Free the servo")) await servoCall("servo_teach", { on: true });
  };
  $("#tdone").onclick = () => servoCall("servo_teach", { on: false });
  for (const n of NAMES) {
    const b = document.createElement("button"); b.dataset.n = n; b.textContent = `Save ${n}`;
    b.onclick = () => servoCall("servo_save", { name: n }); $("#b-tsave").append(b);
  }

  return {
    el,
    destroy: () => cancelAnimationFrame(raf),
    update(s: Snapshot) {
      sv = s.servo;
      const m = sv.mode;
      $("#power").textContent = `Pi power: ${s.sys.undervolt ? "UNDER-VOLTAGE now" : "OK"} (get_throttled ${s.sys.throttled})`;
      $("#power").style.color = s.sys.undervolt ? "var(--warn)" : "var(--dim)";
      el.querySelectorAll("#b-mode button").forEach((b) => b.classList.toggle("sel", (b as HTMLElement).dataset.m === (m === "teach" ? "detents" : m)));
      $("#sec-manual").hidden = m !== "manual"; $("#sec-detents").hidden = m !== "detents"; $("#sec-teach").hidden = m !== "teach";
      if (!sv.present) {
        for (const id of ["pos", "volts", "temp", "load"]) $("#" + id).textContent = "–";
        $("#note").textContent = sv.error || (!sv.enabled ? "Disabled in bench.toml." : "No reply.");
        return;
      }
      $("#pos").textContent = `${sv.pos}`; $("#volts").textContent = sv.volts.toFixed(1); $("#temp").textContent = String(sv.temp); $("#load").textContent = String(sv.load);
      if (m === "detents") {
        const d = sv.detents[sv.detent_idx];
        $("#dstate").textContent = sv.detent_state === "snap" ? `Snapping → ${d?.name}` : `Locked: ${d?.name}`;
        $("#dstate").className = `state ${sv.detent_state === "snap" ? "moving" : "still"}`;
        $("#dinfo").textContent = `off by ${sv.detent_err >= 0 ? "+" : ""}${sv.detent_err} steps · holding at ${sv.detent_tq / 10}% torque`;
        const row = $("#b-det");
        if (row.childElementCount !== sv.detents.length) {
          row.replaceChildren(...sv.detents.map((dd, i) => { const b = document.createElement("button"); b.dataset.i = String(i); b.onclick = () => servoCall("servo_goto_detent", { idx: i }); return b; }));
        }
        sv.detents.forEach((dd, i) => { const b = row.children[i] as HTMLElement; b.textContent = dd.name; b.classList.toggle("sel", i === sv!.detent_idx); });
        $("#note").textContent = sv.error;
      } else if (m === "teach") {
        $("#note").textContent = `horn at ${sv.pos} (${deg(sv.pos).toFixed(0)}°): ${sv.detents.map((dd) => `${dd.name} ${dd.pos}`).join(" · ")}`;
      } else {
        $("#note").textContent = sv.error || (sv.scan ? `IDs found: ${sv.scan.join(", ") || "none"}` : sv.armed ? "Moves armed (STOP disarms)." : "Moves are locked until you confirm the first one.");
      }
    },
  };
}
