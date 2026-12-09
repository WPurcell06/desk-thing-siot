// Camera aiming screen (replaces the old Post-it camera page). Live preview from the recorder, the dial turns the servo
// 1° a click, press snaps a test photo, hold goes back. Touch: the three saved positions, "Set as down", Snap, Done.
// No arming dialog: opening this screen turns the servo on, closing it leaves it holding position.
import { servoCall, Servo } from "../api";
import { RECORDER_BASE, usingMock } from "../dataapi";
import { live } from "./live";

const STEPS_PER_DEG = 1023 / 300;                         // SC09: 1024 steps over 300°
const SLOTS = ["down", "forward", "hidden"];
const deg = (p: number) => (p / STEPS_PER_DEG).toFixed(0);

export function startAim(host: HTMLElement, onClose: () => void, flash: (t: string, c?: string) => void) {
  const el = document.createElement("div");
  el.className = "k-aim";
  host.append(el);
  let open = false, target = 512, frameT = 0, lastUrl = "", jogBusy = false, jogAgain = false, f = 0;
  const sv = (): Servo | null => live.snap?.servo ?? null;
  const clampT = (p: number) => Math.round(Math.max(sv()?.min_pos ?? 0, Math.min(sv()?.max_pos ?? 1023, p)));
  const posOf = (n: string) => { const p = sv()?.presets?.[n]; return p == null ? null : clampT(p); };
  const BTNS = ["Snap test photo", ...SLOTS.map((s) => s[0].toUpperCase() + s.slice(1)), "Set as down", "Done"];

  async function prepare() {
    const s = sv();
    if (s?.mode === "detents") await servoCall("servo_detents", { on: false });
    if (s?.mode === "teach") await servoCall("servo_teach", { on: false });
    if (!s?.armed) await servoCall("servo_arm");
  }
  async function jog() {
    if (jogBusy) { jogAgain = true; return; }
    jogBusy = true;
    try { await prepare(); do { jogAgain = false; await servoCall("servo_move", { pos: target, speed: 400 }); await new Promise((r) => setTimeout(r, 60)); } while (jogAgain); }
    catch (e) { flash(`Servo: ${e}`, "#ff6961"); } finally { jogBusy = false; }
  }
  const rec = (path: string, method = "GET") => fetch(RECORDER_BASE + path, { method });
  async function frame() {
    if (!open) return;
    if (!usingMock) {
      try {                                                   // decode off-screen first, then swap: no blank flashes between frames
        const r = await rec("/api/cam/frame.jpg");
        if (r.status === 200) {
          const u = URL.createObjectURL(await r.blob()), img = new Image(); img.src = u; await img.decode();
          const pv = el.querySelector(".pv") as HTMLElement | null;
          if (pv) pv.style.backgroundImage = `url(${u})`;
          if (lastUrl) setTimeout(((o) => () => URL.revokeObjectURL(o))(lastUrl), 1000); lastUrl = u;
        }
      } catch { /* recorder busy or a torn frame: keep the last good one */ }
    }
    frameT = window.setTimeout(frame, 300);
  }
  async function snap() {
    flash("Snapping…");
    if (usingMock) { setTimeout(() => flash("Test photo saved"), 800); return; }
    try {
      await rec("/api/cam/preview?on=0", "POST");
      const r = await (await rec(`/api/cam/snap?tag=aimtest&servo=${sv()?.pos ?? target}`, "POST")).json();
      flash(r.ok ? "Test photo saved" : `Snap failed: ${r.error}`, r.ok ? undefined : "#ff6961");
    } catch (e) { flash(`Snap failed: ${e}`, "#ff6961"); }
    finally { if (open) rec("/api/cam/preview?on=1", "POST").catch(() => {}); }
  }
  async function act(i: number) {
    const b = BTNS[i];
    if (b === "Done") return close();
    if (b.startsWith("Snap")) return snap();
    if (b === "Set as down") {
      const down = clampT(sv()?.present ? sv()!.pos : target), old = sv()?.presets?.down ?? down;
      for (const n of SLOTS) { const p = sv()?.presets?.[n]; if (p != null) await servoCall("servo_preset", { name: n, pos: clampT(p + down - old) }); }  // keep the others where they were relative to down
      return flash(`Down saved at ${deg(down)}°`);
    }
    const p = posOf(b.toLowerCase());
    if (p == null) return flash("Aim straight down first, then Set as down");
    target = p; render(); jog();
  }
  function render() {
    const s = sv();
    el.innerHTML = `<div class="pv"${lastUrl ? ` style="background-image:url(${lastUrl})"` : ""}>${usingMock ? "<span>camera preview</span>" : ""}<i class="live">● LIVE</i></div>
      <div class="side"><div class="k-head" style="color:var(--k-amber)">Camera aim<i></i></div>
        <div class="ang"><b>${s?.present ? deg(s.pos) : deg(target)}°</b><span>${!s?.present ? "servo not found" : s.load > 300 && Math.abs(s.pos - target) > 8 ? "blocked, can't go further this way" : s.armed ? "servo on" : "servo off"}${live.snap?.servo && (live.snap.servo.volts ?? 5) < 4.5 ? " · low power" : ""}</span></div>
        <div class="k-note">Turn the dial to aim, 1° a click. Press to take a test photo. Hold to go back.</div>
        <div class="grid">${BTNS.map((b, i) => `<span class="k-btn${i === 0 ? " pri" : ""}${i === f ? " k-foc" : ""}${posOf(b.toLowerCase()) != null && s && Math.abs(s.pos - posOf(b.toLowerCase())!) <= 6 ? " on" : ""}" data-i="${i}">${b}</span>`).join("")}</div></div>`;
    el.querySelectorAll<HTMLElement>("[data-i]").forEach((x) => (x.onclick = () => { f = +x.dataset.i!; act(f); render(); }));
  }
  function close() {
    open = false; clearTimeout(frameT); el.classList.remove("on");
    if (!usingMock) rec("/api/cam/preview?on=0", "POST").catch(() => {});
    onClose();
  }
  let renderT = 0;
  return {
    get open() { return open; },
    show() {
      open = true; f = 0; target = sv()?.present ? sv()!.pos : target;
      render(); el.classList.add("on");
      if (!usingMock) rec("/api/cam/preview?on=1", "POST").catch(() => {});
      frame();
      clearInterval(renderT); renderT = window.setInterval(() => { if (open) { const a = el.querySelector(".ang b"); const s = sv(); if (a && s?.present) a.textContent = `${deg(s.pos)}°`; } else clearInterval(renderT); }, 250);
    },
    turn(n: number) { target = clampT(target + n * STEPS_PER_DEG); render(); jog(); },
    press() { snap(); },
    hold() { close(); },
  };
}
