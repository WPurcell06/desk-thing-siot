// Desk Thing kiosk v2 shell: status capsule (top left), clock, the view carousel driven by the dial, the control panel the
// capsule expands into, the post-it card, and the away / screen-off states. Design: Figma "Kiosk v2 · Desk Thing".
//
// Dial: turn = move, press = open / act, hold 0.6 s = back. On the home row hold opens the control panel. Touch works
// everywhere (tap = press). In a browser: arrow keys turn, Enter presses, Escape holds, A = away, T = post-it demo.
import "./v2.css";
import { onEncoder, isTauri } from "../api";
import { onChange as onGsd, state as gsd, hhmm, reload as reloadGsd } from "../gsd";
import { onHub, startHub } from "./hub";
import { live, onLive, startLive, poke, mins, sleepNow, sleeping } from "./live";
import { I, GREEN, AMBER, RED, GREY } from "./icons";
import { View, Ctx, nowView, bodyView, todosView, comingView, lampView, focusView, deskView, lamp, lampToggle, syncLamp } from "./views";
import { startPostits } from "./postit";
import { startAim } from "./aim";

const root = document.createElement("div");
root.id = "dt";
document.body.append(root);
root.innerHTML = `
  <div class="k-track"></div>
  <div class="k-strip"></div><div class="k-tip">Turn or swipe · press to open · hold to go back</div>
  <div class="k-clock"><b></b><span></span></div>
  <div class="k-scrim"></div>
  <div class="k-cap"></div>
  <div class="k-panel"></div>
  <div class="k-away"><b></b><span></span></div>
  <div class="k-off"></div>`;
const $ = <T extends HTMLElement>(s: string) => root.querySelector(s) as T;
const track = $(".k-track"), strip = $(".k-strip"), cap = $(".k-cap"), panel = $(".k-panel"), scrim = $(".k-scrim"), away = $(".k-away"), off = $(".k-off");

// ------------------------------------------------------------------ capsule
type CapMode = { kind: "idle" } | { kind: "live"; text: string; sub: string; thumb: string | null; spin: boolean }
  | { kind: "flash"; text: string; colour: string; until: number } | { kind: "focus"; title: string; end: number };
let capMode: CapMode = { kind: "idle" }, focusMode: CapMode | null = null, flashT = 0;
const icon = (ok: boolean | null, f: (c?: string) => string) => f(ok == null ? GREY : ok ? "#fff" : RED);
function capsule() {
  const m = capMode;
  cap.classList.toggle("live", m.kind === "live");
  if (m.kind === "live") {
    cap.innerHTML = `<div class="thumb" style="${m.thumb ? `background-image:url(${m.thumb})` : ""}"></div><span style="width:24px;height:24px;flex:none;color:#fff">${I.cam()}</span>
      <div class="stack"><span class="txt"></span><span class="sub"></span></div>${m.spin ? `<i class="spin"></i>` : `<span class="okmark">${I.tick()}</span>`}`;
    cap.querySelector(".txt")!.textContent = m.text; cap.querySelector(".sub")!.textContent = m.sub;
    return;
  }
  let dot = GREEN, text: string;
  if (m.kind === "flash") { dot = m.colour; text = m.text; }
  else if (m.kind === "focus") { const left = Math.max(0, m.end - Date.now()); dot = AMBER; text = `Focus · ${Math.ceil(left / 60000)} min left`; }
  else if (!live.radarOk) { dot = GREY; text = "Desk Thing"; }
  else if (live.present) text = `Working · ${mins(Date.now() - live.since)} min`;
  else { dot = GREY; text = `Away · ${mins(Date.now() - live.since)} min`; }
  const sys = live.snap?.sys, wifi = isTauri ? (sys ? !!sys.ssid : null) : true;
  const nas = gsd.loadedAt ? gsd.apiOk : null;
  cap.innerHTML = `<i class="dot" style="background:${dot}"></i><span class="txt"></span><i class="bar"></i>
    <span class="ic">${icon(wifi, I.wifi)}${icon(nas, I.nas)}${live.radarOk ? I.radar(live.present ? GREEN : "#fff") : I.radar(GREY)}</span>`;
  cap.querySelector(".txt")!.textContent = text;
}
cap.onclick = () => { poke(); openPanel(!panelOpen); };
function flash(text: string, colour = AMBER, ms = 2600) {
  clearTimeout(flashT);
  capMode = { kind: "flash", text, colour, until: Date.now() + ms };
  capsule();
  flashT = window.setTimeout(() => { capMode = focusMode ?? { kind: "idle" }; capsule(); }, ms);
}
function startFocus(title: string, minutes: number) {
  focusMode = { kind: "focus", title, end: Date.now() + minutes * 60000 };
  capMode = focusMode; capsule();
}
setInterval(() => {
  if (focusMode?.kind === "focus" && Date.now() > focusMode.end) { focusMode = null; flash("Focus done · take a break", GREEN, 8000); }
  else if (capMode.kind === "focus") capsule();
}, 10000);

// ------------------------------------------------------------------ views + carousel
const ctx: Ctx = { flash, focus: startFocus, close: () => closeView(), newIds: new Map() };
const views: View[] = [nowView(ctx), focusView(), todosView(ctx), comingView(), deskView(), bodyView(), lampView()];
views.forEach((v) => track.append(v.el));
strip.innerHTML = views.map((v) => `<span>${v.label}</span>`).join("");
strip.querySelectorAll<HTMLElement>("span").forEach((s, i) => (s.onclick = () => { poke(); closeView(); goTo(i); }));
let cur = 0, opened = false;
function goTo(i: number) {
  cur = (i + views.length) % views.length;
  track.style.transform = `translateX(${200 - cur * (880 + 24)}px)`;
  views.forEach((v, k) => { v.el.classList.toggle("cur", k === cur); v.el.classList.toggle("open", k === cur && opened); });
  strip.querySelectorAll("span").forEach((s, k) => s.classList.toggle("on", k === cur));
  renderViews();
}
function renderViews() { views.forEach((v, k) => v.render(k === cur && opened)); }
function openView() { const v = views[cur]; if (!v.turn && !v.press) return; opened = true; v.enter?.(); goTo(cur); }
function closeView() { opened = false; goTo(cur); }
views.forEach((v, k) => v.el.addEventListener("click", () => { poke(); if (k !== cur) { closeView(); goTo(k); } else if (!opened) openView(); }, true));

// ------------------------------------------------------------------ control panel
let panelOpen = false, pf = 0;
type Tile = { name: string; sub: () => string; ok: () => boolean | null; icon: (c?: string) => string; act?: () => void };
const tiles: Tile[] = [
  { name: "Wi-Fi", icon: I.wifi, ok: () => (isTauri ? !!live.snap?.sys.ssid : true),
    sub: () => { const s = live.snap?.sys; return !isTauri ? "browser preview" : s?.ssid ? `${s.ssid} · ${s.rssi > -60 ? "strong" : s.rssi > -72 ? "ok" : "weak"} (${s.rssi} dBm)` : "not connected"; } },
  { name: "Hub (NAS)", icon: I.nas, ok: () => (gsd.loadedAt ? gsd.apiOk : null),
    sub: () => (!gsd.loadedAt ? "connecting…" : gsd.apiOk ? `Connected · updated ${hhmm(new Date(gsd.loadedAt))}${gsd.streamUp ? " · live" : ""}` : "Can't reach the NAS") },
  { name: "Radar", icon: I.radar, ok: () => live.radarOk,
    sub: () => (!live.radarOk ? "no data from the recorder" : live.present ? `Present · ${live.dist ?? "–"} cm` : "Nobody at the desk") },
  { name: "Post-it camera", icon: I.cam, ok: () => (live.recorderOk || !isTauri ? true : null), sub: () => "Double-tap the desk · press to aim", act: () => { openPanel(false); aim.show(); } },
  { name: "Lamp", icon: I.lamp, ok: () => lamp.on, sub: () => (lamp.on ? `${Math.round(lamp.frac * 100)}% · press to turn off` : "Off · press to turn on"), act: () => lampToggle() },
  { name: "Screen", icon: I.moon, ok: () => null, sub: () => "Sleep now · touch to wake", act: () => { openPanel(false); sleepNow(); } },
];
function renderPanel() {
  if (!panelOpen) return;
  syncLamp();
  const st = live.present ? `Working · ${mins(Date.now() - live.since)} min` : `Away · ${mins(Date.now() - live.since)} min`;
  panel.innerHTML = `<div class="top"><i style="background:${live.present ? GREEN : GREY}"></i><div><b>${st}</b><span>${live.dist ? `Seated ${live.dist} cm from the radar · ` : ""}checking every ${live.power === "awake" ? "1–2 s" : "30 s"}</span></div></div>
    <div class="k-tiles">${tiles.map((t, i) => { const ok = t.ok(); return `<div class="k-tile${i === pf ? " k-foc" : ""}${t.name === "Lamp" && lamp.on ? " lit" : ""}" data-i="${i}">
      ${t.icon(t.name === "Lamp" && lamp.on ? AMBER : "#fff")}<em style="background:${ok == null ? GREY : ok ? (t.name === "Lamp" ? AMBER : GREEN) : RED}"></em>
      ${t.name === "Lamp" && lamp.on ? `<div class="lvl"><b style="width:${lamp.frac * 100}%"></b></div>` : ""}<b>${t.name}</b><span>${t.sub()}</span></div>`; }).join("")}</div>
    <div class="foot"><span>Turn to move · Press to use · Hold to close</span></div>`;
  panel.querySelectorAll<HTMLElement>(".k-tile").forEach((t) => (t.onclick = () => { pf = +t.dataset.i!; tiles[pf].act?.(); renderPanel(); }));
}
function openPanel(on: boolean) {
  panelOpen = on; panel.classList.toggle("on", on); scrim.classList.toggle("on", on || modal);
  if (on) { pf = 0; renderPanel(); }
}
scrim.onclick = () => { if (panelOpen) openPanel(false); };

// ------------------------------------------------------------------ post-its
let modal = false;
const postits = startPostits(root, {
  live: (text, sub, thumb, spin) => { clearTimeout(flashT); capMode = { kind: "live", text, sub, thumb, spin }; capsule(); },
  done: (text, ok = true) => flash(text, ok ? AMBER : RED, 3500),
  added: (id) => { ctx.newIds.set(id, Date.now()); opened = false; goTo(views.findIndex((v) => v.id === "todos")); },
  modal: (on) => { modal = on; if (on) openPanel(false); scrim.classList.toggle("on", on || panelOpen); },
});

// ------------------------------------------------------------------ camera aim
const aim = startAim(root, () => scrim.classList.toggle("on", panelOpen || modal), (t, c) => flash(t, c ?? AMBER));

// ------------------------------------------------------------------ input: dial, keys, touch
const tip = $(".k-tip");
const HOLD_MS = 600;
let holdT = 0, held = false, downAt = 0;
function turn(n: number) {
  if (wake()) return;
  if (postits.open) return postits.turn(n);
  if (aim.open) return aim.turn(n);
  if (panelOpen) { pf = Math.max(0, Math.min(tiles.length - 1, pf + n)); return renderPanel(); }
  if (opened) return views[cur].turn?.(n);
  closeView(); goTo(cur + n);
  tip.style.opacity = "0";
}
function click() {
  if (postits.open) return postits.press();
  if (aim.open) return aim.press();
  if (panelOpen) { tiles[pf].act?.(); return renderPanel(); }
  if (opened) return views[cur].press?.();
  openView();
}
function hold() {
  if (postits.open) return postits.hold();
  if (aim.open) return aim.hold();
  if (panelOpen) return openPanel(false);
  if (opened) return closeView();
  openPanel(true);
}
/** Any input while dimmed/off only wakes the screen. */
function wake(): boolean { const was = live.power; poke(); return was !== "awake"; }
function down() { if (wake()) { held = true; return; } held = false; downAt = Date.now(); clearTimeout(holdT); holdT = window.setTimeout(() => { held = true; hold(); }, HOLD_MS); }
function up() { clearTimeout(holdT); if (!held && Date.now() - downAt < HOLD_MS) click(); held = true; }
onEncoder((e) => { if (e.turn) turn(e.turn); if (e.press) down(); if ((e as { release?: boolean }).release) up(); });
document.addEventListener("keydown", (e) => {
  if (e.repeat) return;
  if (e.key === "ArrowRight" || e.key === "ArrowDown") turn(1);
  else if (e.key === "ArrowLeft" || e.key === "ArrowUp") turn(-1);
  else if (e.key === "Enter" || e.key === " ") { wake() || click(); }
  else if (e.key === "Escape" || e.key === "Backspace") { wake() || hold(); }
});
root.addEventListener("pointerdown", () => { if (live.power !== "awake") poke(); }, true);

// Touch gestures: swipe left/right = next/previous card, swipe down = back (or the control panel from the home row,
// like pulling down the Dynamic Island), swipe up = open the card / close the panel. A swipe never also counts as a tap.
const SWIPE = 70;
let sx = 0, sy = 0, st = 0, swallow = false;
root.addEventListener("pointerdown", (e) => { sx = e.clientX; sy = e.clientY; st = Date.now(); }, true);
root.addEventListener("pointerup", (e) => {
  const dx = e.clientX - sx, dy = e.clientY - sy;
  if (Date.now() - st > 800 || Math.max(Math.abs(dx), Math.abs(dy)) < SWIPE || live.power !== "awake") return;
  swallow = true; setTimeout(() => (swallow = false), 350); poke();
  if (Math.abs(dx) > Math.abs(dy) * 1.3) {
    if (postits.open || aim.open || panelOpen) return;
    closeView(); goTo(cur + (dx < 0 ? 1 : -1)); tip.style.opacity = "0";
  } else if (dy > 0) hold();
  else if (panelOpen) openPanel(false);
  else if (!opened && !postits.open && !aim.open) openView();
}, true);
root.addEventListener("click", (e) => { if (swallow) { e.stopPropagation(); e.preventDefault(); swallow = false; } }, true);
away.onclick = off.onclick = () => poke();
setTimeout(() => (tip.style.opacity = "0"), 60000);

// WebKitGTK pinch-zoom and stray gestures 
document.addEventListener("touchmove", (e) => e.preventDefault(), { passive: false });
document.addEventListener("touchstart", (e) => { if (e.touches.length > 1) e.preventDefault(); }, { passive: false });
for (const g of ["gesturestart", "gesturechange", "gestureend", "contextmenu", "dblclick"]) document.addEventListener(g, (e) => e.preventDefault(), { passive: false });
if (!isTauri) document.body.classList.add("dev");

// ------------------------------------------------------------------ presence, power, clock
function tick() {
  const d = new Date();
  $(".k-clock b").textContent = hhmm(d);
  $(".k-clock span").textContent = d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  away.classList.toggle("on", live.power !== "awake");
  off.classList.toggle("on", live.power === "off");
  if (live.power !== "awake") {
    (away.querySelector("b") as HTMLElement).textContent = hhmm(d);
    const ev = gsdNext();
    (away.querySelector("span") as HTMLElement).textContent = ev ?? (sleeping() ? "Sleeping · touch or turn the dial to wake" : live.radarOk ? `Away ${mins(Date.now() - live.since)} min` : "");
  }
  if (capMode.kind !== "live" && capMode.kind !== "flash") capsule();
  renderPanel();
}
function gsdNext(): string | null {
  const now = Date.now(), e = gsd.events.find((x) => !x.all_day && Date.parse(x.start) > now);
  if (!e) return null;
  const s = new Date(e.start), day = s.toDateString() === new Date().toDateString() ? "" : s.toDateString() === new Date(Date.now() + 864e5).toDateString() ? " tomorrow" : ` ${s.toLocaleDateString("en-GB", { weekday: "short" })}`;
  return `Next: ${e.title}${day} at ${hhmm(s)}`;
}
let lastPower = live.power;
onLive(() => {
  if (live.power !== lastPower) {                       // coming back: close what was open, land on Now
    if (lastPower !== "awake" && live.power === "awake") { opened = false; openPanel(false); goTo(0); }
    lastPower = live.power;
  }
  tick();
  if (live.power === "awake" && !opened) renderViews();
  else if (opened && views[cur].id === "body") views[cur].render(true);
});
onGsd(() => { if (live.power === "awake") renderViews(); capsule(); });
onHub(() => { if (live.power === "awake") renderViews(); });
startHub();
// To-dos feel live: besides the Hub's event stream, re-fetch every 5 s while the screen is on
setInterval(() => { if (!sleeping() && document.visibilityState !== "hidden" && live.present !== false) reloadGsd(["today"]); }, 5000);

startLive();
goTo(0);
tick();
setInterval(tick, 1000);
