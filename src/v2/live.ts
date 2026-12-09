// Live desk state for the v2 kiosk: presence from the recorder (radar), Wi-Fi from the app backend, and the power state
// (awake -> dim after 30 s of radar absence -> backlight off after 2 min). Everything that polls asks `pace()` how often:
// fast while someone is at the desk, slow (30 s) once the screen is dimmed or off.
import { subscribe, isTauri, Snapshot } from "../api";
import { RECORDER_BASE, usingMock } from "../dataapi";

export type Power = "awake" | "dim" | "off";
export const DIM_AFTER_S = 30;
export const OFF_AFTER_S = 120;
export const SLOW_MS = 30000;

export const live = {
  present: true,            // radar says someone is at the desk
  radarOk: false,           // a fresh radar value arrived recently
  dist: null as number | null,
  lastSeen: Date.now(),     // last time the radar (or a touch/dial) said someone is here
  since: Date.now(),        // start of the current "here" or "away" spell
  recorderOk: false,
  power: "awake" as Power,
  snap: null as Snapshot | null,
  breath: null as number | null,   // breaths/min from the last accepted window (hub/derived.py), null if none in 5 min
  breathAt: 0,                     // ms time of that window
  hr: null as number | null,       // live heart rate (Whoop broadcast via the Pi), null when stale
  last: {} as Record<string, { t: number; v: number }>,   // the recorder's latest value of every variable
};

const subs = new Set<() => void>();
export const onLive = (cb: () => void) => { subs.add(cb); return () => subs.delete(cb); };
const emit = () => subs.forEach((cb) => { try { cb(); } catch (e) { console.error("live", e); } });

/** Poll interval for anything optional: `fast` while awake, 30 s otherwise. */
export const pace = (fast: number) => (live.power === "awake" ? fast : Math.max(fast, SLOW_MS));

/** Run fn now and again after pace(fast) each time; returns a stop function. */
export function every(fn: () => Promise<void> | void, fast: number): () => void {
  let t = 0, stopped = false;
  const tick = async () => {
    try { await fn(); } catch (e) { console.warn("poll", e); }
    if (!stopped) t = window.setTimeout(tick, pace(fast));
  };
  tick();
  return () => { stopped = true; clearTimeout(t); };
}

export async function rec<T>(path: string, init: RequestInit = {}, ms = 2500): Promise<T> {
  const c = new AbortController();
  const t = setTimeout(() => c.abort(), ms);
  try {
    const r = await fetch(RECORDER_BASE + path, { ...init, signal: c.signal });
    if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
    return (await r.json()) as T;
  } finally { clearTimeout(t); }
}

async function screen(on: boolean) {
  if (!isTauri) return;
  try { const { invoke } = await import("@tauri-apps/api/core"); await invoke("screen_set", { on }); } catch (e) { console.warn("screen_set", e); }
}

function setPower(p: Power) {
  if (p === live.power) return;
  const was = live.power;
  live.power = p;
  if (p === "off") screen(false);
  if (was === "off") screen(true);
  emit();
}

// "Sleep now" from the control panel: off until you touch the screen or the dial, or leave and come back. Without this
// the radar (which still sees you sitting there) would wake it again 2 s later.
let manualOff = false;
export function sleepNow() { manualOff = true; setPower("dim"); }   // the Away screen (clock), held until you touch it
export const sleeping = () => manualOff;

/** Someone touched the screen or the dial: they are here. */
export function poke() {
  manualOff = false;
  live.lastSeen = Date.now();
  if (!live.present) { live.present = true; live.since = Date.now(); }
  setPower("awake");
}

// ---- presence: the recorder's latest radar value. Cheap (loopback) so it keeps a 2 s pace even when away, which is what
// lets the screen wake as soon as you sit down; the slow-down applies to everything else.
let mockAway = false, streak = 0;
async function checkPresence() {
  let here: boolean | null = null;
  if (usingMock) {
    here = !mockAway; live.radarOk = true; live.recorderOk = false; live.dist = here ? 81 : null;
  } else {
    try {
      const st = await rec<{ now: number; last: Record<string, { t: number; v: number }> }>("/api/status");
      live.recorderOk = true;
      live.last = st.last ?? {};
      const p = st.last?.presence, d = st.last?.dist_cm;
      live.radarOk = !!p && st.now - p.t < 10;
      if (live.radarOk) { here = p!.v > 0; live.dist = here && d ? Math.round(d.v) : null; }
    } catch { live.recorderOk = false; live.radarOk = false; }
    if (here === null) {                                   // recorder down: the app's own radar link, if it has one
      const r = live.snap?.xiao.radar;
      if (r && live.snap!.xiao.radar_age_ms < 3000) { live.radarOk = true; here = r.presence; live.dist = here ? r.dist_cm : null; }
    }
  }
  const now = Date.now();
  // Waking from away needs ~6 s of steady presence: overnight the radar blips "present" in an empty room for a sample or
  // two, which kept switching the backlight back on. Touch and the dial still wake it at once (poke()).
  streak = here === true ? streak + 1 : 0;
  if (here === true && live.power !== "awake" && streak < 3) here = null;
  if (here === true) {
    if (!live.present) { live.present = true; live.since = now; manualOff = false; }
    live.lastSeen = now;
  } else if (here === false && live.present && now - live.lastSeen > 5000) {
    live.present = false; live.since = live.lastSeen;      // away counts from the last time we saw you
  }
  // no radar at all: never blank the screen on a guess
  const gone = live.radarOk ? (now - live.lastSeen) / 1000 : 0;
  // Away keeps the display on with the screensaver (the Away clock); the panel is never switched off for absence.
  if (manualOff) { setPower("dim"); emit(); return; }
  setPower(gone >= DIM_AFTER_S ? "dim" : "awake");
  emit();
}

// Breathing + heart rate: the desk-derived service on the Pi (127.0.0.1:8766). Breathing counts only when the window was
// accepted (calibrated MAE 1.7 /min); the last accepted value is kept for 5 min so it doesn't flicker while you type.
const DERIVED = new URLSearchParams(location.search).get("derived") || "http://127.0.0.1:8766";
async function checkDerived() {
  if (usingMock) { live.breath = live.present ? 14.8 : null; live.breathAt = Date.now(); live.hr = live.present ? 72 : null; return; }
  const c = new AbortController(), t = setTimeout(() => c.abort(), 2500);
  try {
    const d = await (await fetch(DERIVED + "/api/derived/latest", { signal: c.signal })).json() as
      { now: number; hr?: { t: number; bpm: number }; breath?: { t: number; rate_bpm: number; accepted: boolean } };
    live.hr = d.hr && d.now - d.hr.t < 30 ? d.hr.bpm : null;
    if (d.breath?.accepted) { live.breath = d.breath.rate_bpm; live.breathAt = d.breath.t * 1000; }
  } catch { live.hr = null; } finally { clearTimeout(t); }
  if (live.breath != null && Date.now() - live.breathAt > 5 * 60000) live.breath = null;
}

export function startLive() {
  every(checkDerived, 10000);
  subscribe((s) => { live.snap = s; });
  setInterval(checkPresence, 2000);
  checkPresence();
  setInterval(emit, 15000);                                // clock and "N min" texts
  if (!isTauri) {
    // browser dev: A toggles away, starting 27 s into the absence so the dim shows within seconds
    document.addEventListener("keydown", (e) => { if (e.key === "a") { mockAway = !mockAway; if (!mockAway) poke(); else live.lastSeen = Date.now() - 27000; } });
  }
}

export const mins = (ms: number) => Math.max(0, Math.round(ms / 60000));
