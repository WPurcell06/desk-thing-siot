import type { Page } from "../main";
import { Snapshot, Servo, servoCall, isTauri, onEncoder } from "../api";
import { RECORDER_BASE, usingMock } from "../dataapi";
import { confirmDialog } from "../ui";

// Post-it capture: aim the camera with the servo, save fixed positions, take full-res stills.
// The recorder owns the XIAO, so the camera is driven through its local API; the servo through the app backend.
// The device and this page only capture: text extraction runs on the NAS/cloud (postits/ in the repo).
const STEPS_PER_DEG = 1023 / 300;                     // SC09: 1024 steps over 300 degrees
const deg = (pos: number) => pos / STEPS_PER_DEG;
// Only "down" is calibrated; the others are fixed offsets from it (degrees, + = increasing servo position)
const OFFSETS: Record<string, number> = { down: 0, forward: 90, hidden: -15 };
const SLOTS = ["hidden", "down", "forward"];
const SNAP_AT = ["down", "forward"];
const SPEED = 150;
const JOG_SPEED = 400;

interface SnapResult { ok: boolean; file?: string; w?: number; h?: number; bytes?: number; error?: string }

async function rec(path: string, method = "GET"): Promise<Response> {
  const c = new AbortController();
  const t = setTimeout(() => c.abort(), 40000);
  try { return await fetch(RECORDER_BASE + path, { method, signal: c.signal }); } finally { clearTimeout(t); }
}

export function postitPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <div class="camwrap"><img id="img" alt=""><div class="off" id="off"><div class="big">🗒️</div><div id="offtxt">Camera off · tap Aim to preview</div></div>
    <div class="live" id="live" style="display:none"><i></i>AIMING</div><div class="toast" id="toast"></div></div>
  <div class="side">
    <div style="display:none"><b id="ang"></b><b id="tgt"></b><b id="nsnap"></b></div>
    <canvas id="dial" width="440" height="250" style="width:100%;aspect-ratio:440/250;touch-action:none"></canvas>
    <div class="lbl" id="svst" style="text-align:center;margin-top:-6px">servo</div>
    <div class="row"><button data-d="-10">−10°</button><button data-d="-1">−1°</button><button data-d="1">+1°</button><button data-d="10">+10°</button><button id="aim">Aim</button></div>
    <div id="slots" style="display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:6px;font-size:15px"></div>
    <button id="snap" class="primary" style="height:44px;font-size:19px">📸 Snap post-it</button>
    <div class="row"><button id="snapall" style="flex:1">Snap down + forward</button><button id="stop" class="stop" style="flex:1">STOP · torque off</button></div>
    <div class="lbl" id="note"></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const img = $<HTMLImageElement>("#img"), dial = $<HTMLCanvasElement>("#dial");
  let sv: Servo | null = null, target = 512, aiming = false, aimTimer = 0, busy = false, snaps = 0, toastT = 0;
  let lastUrl = "";

  const note = (t: string) => { $("#note").textContent = t; };
  const toast = (t: string) => {
    const e = $("#toast"); e.textContent = t; e.style.opacity = "1";
    clearTimeout(toastT); toastT = window.setTimeout(() => (e.style.opacity = "0"), 5000);
  };
  const show = (url: string | null) => {
    if (lastUrl) URL.revokeObjectURL(lastUrl);
    lastUrl = url ?? "";
    if (url) img.src = url; else img.removeAttribute("src");
    $("#off").style.display = url ? "none" : "flex";
  };
  const clampT = (p: number) => Math.round(Math.max(sv?.min_pos ?? 0, Math.min(sv?.max_pos ?? 1023, p)));
  const setTarget = (p: number) => { target = clampT(p); render(); };

  // Jogging: every change of the target is sent to the servo at once (throttled), no separate Move button
  let jogBusy = false, jogAgain = false;
  const manual = async () => {                          // leave detent/teach mode: this page drives the servo directly
    if (sv?.mode === "detents") await servoCall("servo_detents", { on: false });
    if (sv?.mode === "teach") await servoCall("servo_teach", { on: false });
  };
  const jog = async () => {
    if (!sv?.present) { note(`No servo found${sv?.error ? `: ${sv.error}` : ""}.`); return; }
    if (jogBusy) { jogAgain = true; return; }
    jogBusy = true;
    try {
      await manual();
      if (!(await arm())) return;
      do { jogAgain = false; await servoCall("servo_move", { pos: target, speed: JOG_SPEED }); await new Promise((r) => setTimeout(r, 60)); } while (jogAgain);
      note("");
    } catch (e) { note(`Servo: ${e}`); } finally { jogBusy = false; }
  };
  // ---- dial: drag anywhere on it to set the target (the servo follows while you drag)
  const g = dial.getContext("2d")!;
  const W = 440, H = 250, CX = 220, CY = 130, R = 104;
  const toA = (pos: number) => ((pos / 1023) * 300 - 150) * (Math.PI / 180) - Math.PI / 2;      // 0 steps = 150° left of up
  const fromPointer = (e: PointerEvent) => {
    const r = dial.getBoundingClientRect();
    const x = (e.clientX - r.left) * (W / r.width) - CX, y = (e.clientY - r.top) * (H / r.height) - CY;
    const a = Math.max(-150, Math.min(150, Math.atan2(x, -y) * (180 / Math.PI)));
    return ((a + 150) / 300) * 1023;
  };
  let dragging = false;
  dial.onpointerdown = (e) => { try { dial.setPointerCapture(e.pointerId); } catch { /* synthetic */ } dragging = true; setTarget(fromPointer(e)); jog(); };
  dial.onpointermove = (e) => { if (dragging) { setTarget(fromPointer(e)); jog(); } };
  dial.onpointerup = dial.onpointercancel = () => { dragging = false; };
  const drawDial = () => {
    g.clearRect(0, 0, W, H); g.lineCap = "round"; g.textAlign = "center";
    g.lineWidth = 22; g.strokeStyle = "#1d2330"; g.beginPath(); g.arc(CX, CY, R, toA(0), toA(1023)); g.stroke();
    if (sv) { g.strokeStyle = "#2b3a52"; g.beginPath(); g.arc(CX, CY, R, toA(sv.min_pos), toA(sv.max_pos)); g.stroke(); }
    for (const n of SLOTS) {                           // calibrated positions as ticks
      const p = posOf(n); if (p == null) continue;
      const a = toA(p); g.strokeStyle = "#ffb020"; g.lineWidth = 3; g.beginPath();
      g.moveTo(CX + Math.cos(a) * (R - 16), CY + Math.sin(a) * (R - 16)); g.lineTo(CX + Math.cos(a) * (R + 16), CY + Math.sin(a) * (R + 16)); g.stroke();
      g.fillStyle = "#ffb020"; g.font = "13px system-ui"; g.fillText(n, CX + Math.cos(a) * (R + 30), CY + Math.sin(a) * (R + 30) + 4);
    }
    const ta = toA(target);
    g.fillStyle = "#4da3ff"; g.beginPath(); g.arc(CX + Math.cos(ta) * R, CY + Math.sin(ta) * R, 17, 0, 7); g.fill();
    if (sv?.present) {
      const pa = toA(sv.pos);
      g.strokeStyle = "#3ddc84"; g.lineWidth = 7; g.beginPath(); g.moveTo(CX, CY); g.lineTo(CX + Math.cos(pa) * (R - 28), CY + Math.sin(pa) * (R - 28)); g.stroke();
      g.fillStyle = "#e8ecf4"; g.beginPath(); g.arc(CX, CY, 9, 0, 7); g.fill();
      g.font = "bold 34px system-ui"; g.fillText(`${deg(sv.pos).toFixed(1)}°`, CX, CY + 52);
    }
    g.font = "15px system-ui"; g.fillStyle = "#4da3ff"; g.fillText(`target ${deg(target).toFixed(1)}°`, CX, CY + 76);
    dialRaf = requestAnimationFrame(drawDial);
  };
  let dialRaf = requestAnimationFrame(drawDial);

  // ---- the physical dial: each click jogs 1°, press for fine steps (one servo step, 0.3°) and again for 1°
  let fine = false;
  const offEnc = onEncoder((e) => {
    if (e.press) { fine = !fine; toast(fine ? "Dial: fine steps (0.3°)" : "Dial: 1° steps"); return; }
    if (e.turn) { setTarget(target + e.turn * (fine ? 1 : STEPS_PER_DEG)); jog(); }
  });
  el.querySelectorAll<HTMLElement>("[data-d]").forEach((b) => {
    let rep = 0;
    const step = () => { setTarget(target + +b.dataset.d! * STEPS_PER_DEG); jog(); };
    const stopRep = () => { clearTimeout(rep); rep = 0; };
    b.onpointerdown = (e) => {
      e.preventDefault(); step();
      const again = (ms: number) => { rep = window.setTimeout(() => { step(); again(120); }, ms); };
      if (sv?.armed) again(450);                       // hold to keep jogging (not while the turn-on dialog is up)
    };
    b.onpointerup = b.onpointerleave = b.onpointercancel = stopRep;
  });

  const arm = async () => {
    if (sv?.armed) return true;
    if (!(await confirmDialog("Turn the servo on?", "Torque on: the buttons on this page then move it straight away. Keep fingers and the camera cable clear. STOP is always available.", "Turn on"))) return false;
    await servoCall("servo_arm"); return true;
  };
  const moveTo = async (pos: number): Promise<boolean> => {
    if (!sv?.present) { note(`No servo found${sv?.error ? `: ${sv.error}` : ""}.`); return false; }
    try { await manual(); } catch (e) { note(`Servo: ${e}`); return false; }
    if (!(await arm())) return false;
    setTarget(pos);
    try { await servoCall("servo_move", { pos: target, speed: SPEED }); } catch (e) { note(`Servo: ${e}`); return false; }
    const t0 = performance.now();                      // wait until it has arrived and stopped (max 4 s)
    while (performance.now() - t0 < 4000) {
      await new Promise((r) => setTimeout(r, 120));
      if (sv && Math.abs(sv.pos - target) <= 6 && Math.abs(sv.speed) < 5) break;
    }
    await new Promise((r) => setTimeout(r, 300));       // let the mount stop wobbling before a still
    return true;
  };
  $("#stop").onclick = () => servoCall("servo_stop");

  // ---- positions: calibrate "down", forward/hidden follow (all three stored as presets in bench.presets.toml)
  const posOf = (name: string): number | null => {
    const d = sv?.presets["down"];
    return d == null ? null : clampT(d + OFFSETS[name] * STEPS_PER_DEG);
  };
  for (const name of SLOTS) {
    const b = document.createElement("button"); b.dataset.n = name;
    b.onclick = () => { const p = posOf(name); if (p != null) moveTo(p); else note("Not calibrated yet: jog to straight down and tap “Set down here”."); };
    $("#slots").append(b);
  }
  const cal = document.createElement("button");
  cal.textContent = "💾 Set down";
  cal.onclick = async () => {
    const down = clampT(sv?.present ? sv.pos : target);
    for (const name of SLOTS) await servoCall("servo_preset", { name, pos: clampT(down + OFFSETS[name] * STEPS_PER_DEG) });
    const lim = SLOTS.filter((n) => Math.abs(clampT(down + OFFSETS[n] * STEPS_PER_DEG) - (down + OFFSETS[n] * STEPS_PER_DEG)) > 1);
    toast(`Down set at ${deg(down).toFixed(1)}°` + (lim.length ? ` (${lim.join(", ")} clipped by the servo limits)` : ""));
  };
  $("#slots").append(cal);

  // ---- camera through the recorder
  const aimTick = async () => {
    if (!aiming) return;
    try {
      const r = await rec("/api/cam/frame.jpg");
      if (r.status === 200) { show(URL.createObjectURL(await r.blob())); $("#live").style.display = "flex"; }
      else $("#offtxt").textContent = "Camera starting…";
    } catch { note("Recorder not reachable on " + RECORDER_BASE); }
    aimTimer = window.setTimeout(aimTick, 300);
  };
  const setAim = async (on: boolean) => {
    aiming = on; clearTimeout(aimTimer);
    $("#aim").textContent = on ? "Aim ■" : "Aim";
    $("#aim").classList.toggle("sel", on);
    if (!on) { $("#live").style.display = "none"; if (!usingMock) rec("/api/cam/preview?on=0", "POST").catch(() => {}); return; }
    if (usingMock) { note("Mock mode: no camera."); return; }
    try { await rec("/api/cam/preview?on=1", "POST"); } catch { note("Recorder not reachable on " + RECORDER_BASE); }
    aimTick();
  };
  $("#aim").onclick = () => setAim(!aiming);

  const snap = async (position: string): Promise<boolean> => {
    note(`Capturing full-res still${position ? ` at ${position}` : ""}…`);
    const q = `tag=postit&servo=${sv?.pos ?? target}${position ? `&position=${position}` : ""}`;
    try {
      if (usingMock) { await new Promise((r) => setTimeout(r, 1200)); toast("Mock snap (no camera in the browser)"); snaps++; render(); return true; }
      const r: SnapResult = await (await rec(`/api/cam/snap?${q}`, "POST")).json();
      if (!r.ok) { note(`Snap failed: ${r.error}`); return false; }
      snaps++; ownSnap(); render();
      const jr = await rec(`/api/cam/snaps/${r.file}`);
      if (jr.ok) show(URL.createObjectURL(await jr.blob()));
      toast(`Saved ${r.file} (${r.w}×${r.h}, ${((r.bytes ?? 0) / 1024).toFixed(0)} KB)`);
      note("Synced to the NAS with the nightly copy; postits/ extracts the text.");
      return true;
    } catch (e) { note(`Snap failed: ${e}`); return false; }
  };
  const guard = async (fn: () => Promise<void>) => {
    if (busy) return; busy = true;
    el.querySelectorAll<HTMLButtonElement>("#snap,#snapall").forEach((b) => (b.disabled = true));
    const wasAiming = aiming;
    if (aiming) await setAim(false);
    try { await fn(); } finally {
      busy = false; el.querySelectorAll<HTMLButtonElement>("#snap,#snapall").forEach((b) => (b.disabled = false));
      if (wasAiming) setAim(true);
    }
  };
  $("#snap").onclick = () => guard(async () => { await snap(SLOTS.find((n) => { const p = posOf(n); return p != null && sv != null && Math.abs(sv.pos - p) <= 6; }) ?? ""); });
  $("#snapall").onclick = () => guard(async () => {
    const saved = SNAP_AT.filter((n) => posOf(n) != null);
    if (!saved.length) { note("Not calibrated yet: set down first."); return; }
    for (const n of saved) { if (!(await moveTo(posOf(n)!))) return; if (!(await snap(n))) return; }
    note(`Done: ${saved.length} position(s).`);
  });

  const render = () => {
    $("#tgt").textContent = `${deg(target).toFixed(0)}°`;
    $("#nsnap").textContent = String(snaps);
    el.querySelectorAll<HTMLElement>("#slots button[data-n]").forEach((b) => {
      const p = posOf(b.dataset.n!);
      b.textContent = p != null ? `${b.dataset.n} ${deg(p).toFixed(0)}°` : `${b.dataset.n} –`;
      b.classList.toggle("sel", p != null && sv != null && Math.abs(sv.pos - p) <= 6);
    });
  };
  // Photos taken by someone else (the gesture watcher, postits/watch.py): show them as they arrive
  let seenSnaps = -1, pollT = 0;
  const poll = async () => {
    if (!usingMock && !busy) {
      try {
        const st = await (await rec("/api/cam/status")).json() as { snaps: number; last_snap: string | null };
        if (seenSnaps >= 0 && st.snaps > seenSnaps && st.last_snap) {
          const jr = await rec(`/api/cam/snaps/${st.last_snap}`);
          if (jr.ok && !aiming) show(URL.createObjectURL(await jr.blob()));
          snaps += st.snaps - seenSnaps; render();
          toast(`Captured by gesture: ${st.last_snap}`);
        }
        seenSnaps = st.snaps;
      } catch { /* recorder not reachable; the buttons report it */ }
    }
    pollT = window.setTimeout(poll, 2000);
  };
  poll();
  const ownSnap = () => { seenSnaps += 1; };
  let first = true;
  render();
  setAim(true);                                        // calibrating needs the picture: preview on while the page is open
  if (!isTauri) note("Browser mock: servo simulated, camera calls skipped.");

  return {
    el,
    destroy() { offEnc(); cancelAnimationFrame(dialRaf); aiming = false; clearTimeout(aimTimer); clearTimeout(pollT); if (!usingMock) rec("/api/cam/preview?on=0", "POST").catch(() => {}); show(null); },
    update(s: Snapshot) {
      sv = s.servo;
      if (first && sv.present) { first = false; setTarget(sv.pos); }
      $("#ang").textContent = sv.present ? `${deg(sv.pos).toFixed(0)}°` : "–";
      $("#svst").textContent = !sv.present ? "servo: not found" : sv.error ? `servo: ${sv.error}` : `servo ${sv.armed ? "on" : "off (first jog turns it on)"} · ${sv.mode}`;
      render();
    },
  };
}
