import type { Page } from "../main";
import { Snapshot, Servo, servoCall, isTauri } from "../api";
import { RECORDER_BASE, usingMock } from "../dataapi";
import { confirmDialog } from "../ui";

// Post-it capture: aim the camera with the servo, save fixed positions, take full-res stills.
// The recorder owns the XIAO, so the camera is driven through its local API; the servo through the app backend.
// The device and this page only capture: text extraction runs on the NAS/cloud (postits/ in the repo).
const STEPS_PER_DEG = 1023 / 300;                     // SC09: 1024 steps over 300 degrees
const deg = (pos: number) => pos / STEPS_PER_DEG;
const SLOTS = ["cam-1", "cam-2", "cam-3", "cam-4"];
const SPEED = 150;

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
    <div class="stats">
      <div class="stat" style="min-width:130px"><b id="ang">–</b><span>servo now</span></div>
      <div class="stat" style="min-width:130px"><b id="tgt">–</b><span>target</span></div>
      <div class="stat" style="min-width:90px"><b id="nsnap">0</b><span>snaps</span></div></div>
    <input id="slider" type="range" min="0" max="1023" step="1" style="width:100%;height:44px">
    <div class="row"><button data-d="-10">−10°</button><button data-d="-1">−1°</button><button data-d="1">+1°</button><button data-d="10">+10°</button></div>
    <div class="row"><button id="move" class="primary" style="flex:2">Move servo</button><button id="aim">Aim (live)</button></div>
    <div class="lbl">Saved positions · tap to go · <label><input type="checkbox" id="savemode"> tap saves the target here</label></div>
    <div class="row" id="slots"></div>
    <button id="snap" class="primary" style="height:60px;font-size:20px">📸 Snap post-it</button>
    <div class="row"><button id="snapall" style="flex:1">Snap all saved</button><button id="stop" class="stop" style="flex:1">STOP · torque off</button></div>
    <div class="lbl" id="note"></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const img = $<HTMLImageElement>("#img"), slider = $<HTMLInputElement>("#slider");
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
  const setTarget = (p: number) => { target = clampT(p); slider.value = String(target); render(); };

  slider.oninput = () => setTarget(+slider.value);
  el.querySelectorAll<HTMLElement>("[data-d]").forEach((b) => (b.onclick = () => setTarget(target + +b.dataset.d! * STEPS_PER_DEG)));

  const arm = async () => {
    if (sv?.armed) return true;
    if (!(await confirmDialog("Move the servo?", `It will turn to ${deg(target).toFixed(0)}° with torque on. Keep fingers and the camera cable clear. STOP is always available.`, "Move"))) return false;
    await servoCall("servo_arm"); return true;
  };
  const moveTo = async (pos: number): Promise<boolean> => {
    if (!sv?.present) { note("No servo."); return false; }
    if (sv.mode !== "manual") { note("Servo is in detent mode: switch to Manual on the Servo page."); return false; }
    if (!(await arm())) return false;
    setTarget(pos);
    await servoCall("servo_move", { pos: target, speed: SPEED });
    const t0 = performance.now();                      // wait until it has arrived and stopped (max 4 s)
    while (performance.now() - t0 < 4000) {
      await new Promise((r) => setTimeout(r, 120));
      if (sv && Math.abs(sv.pos - target) <= 6 && Math.abs(sv.speed) < 5) break;
    }
    await new Promise((r) => setTimeout(r, 300));       // let the mount stop wobbling before a still
    return true;
  };
  $("#move").onclick = () => moveTo(target);
  $("#stop").onclick = () => servoCall("servo_stop");

  // ---- slots (servo presets named cam-1..cam-4, stored by the backend in bench.presets.toml)
  for (const name of SLOTS) {
    const b = document.createElement("button"); b.dataset.n = name;
    b.onclick = async () => {
      if (($("#savemode") as HTMLInputElement).checked) {
        if (await confirmDialog(`Save ${deg(target).toFixed(0)}° as ${name}?`, "Stored in bench.presets.toml on the Pi.", "Save")) {
          await servoCall("servo_preset", { name, pos: target }); ($("#savemode") as HTMLInputElement).checked = false;
        }
      } else {
        const p = sv?.presets[name]; if (p != null) moveTo(p); else note(`${name} is empty: tick “tap saves” and tap it to store the target.`);
      }
    };
    $("#slots").append(b);
  }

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
    $("#aim").textContent = on ? "Stop aiming" : "Aim (live)";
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
  $("#snap").onclick = () => guard(async () => { await snap(SLOTS.find((n) => sv?.presets[n] === sv?.pos) ?? ""); });
  $("#snapall").onclick = () => guard(async () => {
    const saved = SLOTS.filter((n) => sv?.presets[n] != null);
    if (!saved.length) { note("No saved positions yet."); return; }
    for (const n of saved) { if (!(await moveTo(sv!.presets[n]))) return; if (!(await snap(n))) return; }
    note(`Done: ${saved.length} position(s).`);
  });

  const render = () => {
    $("#tgt").textContent = `${deg(target).toFixed(0)}°`;
    $("#nsnap").textContent = String(snaps);
    el.querySelectorAll<HTMLElement>("#slots button").forEach((b) => {
      const p = sv?.presets[b.dataset.n!];
      b.textContent = p != null ? `${b.dataset.n} · ${deg(p).toFixed(0)}°` : `${b.dataset.n} · empty`;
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
  if (!isTauri) note("Browser mock: servo simulated, camera calls skipped.");

  return {
    el,
    destroy() { aiming = false; clearTimeout(aimTimer); clearTimeout(pollT); if (!usingMock) rec("/api/cam/preview?on=0", "POST").catch(() => {}); show(null); },
    update(s: Snapshot) {
      sv = s.servo;
      if (first && sv.present) { first = false; setTarget(sv.pos); }
      $("#ang").textContent = sv.present ? `${deg(sv.pos).toFixed(0)}°` : "–";
      render();
    },
  };
}
