import type { Page } from "../main";
import { Snapshot, Radio, radioCall } from "../api";
import { holdConfirm } from "../ui";

// Controller for a BenQ ScreenBar Halo 2 through a TI CC2500. The lamp's remote sends 2-byte frames [function, value]. Learned by probing the real lamp (2026-10-29):
//  43 xx = off.  C2 ct = front light only at colour temperature ct (00 cool white .. 64 warm).  C3 ct = both lights at ct.  83 36 = back light only.
//  C5 b = brightness b with both lights on; C4 b = front light only at brightness b (4C dimmest .. FE brightest).  C6 b (back brightness) is UNVERIFIED.
// The second byte of the light frames is the colour temperature, so every light button carries the current colour slider value.
// Nothing transmits until the user has held the Arm button.
type Light = "off" | "front" | "back" | "both";
const SELECT: Record<Exclude<Light, "off">, number> = { front: 0xc2, back: 0x83, both: 0xc3 };
const BRIGHT: Record<Exclude<Light, "off">, number> = { front: 0xc4, back: 0xc6, both: 0xc5 };
const LABEL: Record<Light, string> = { off: "Off", front: "Front light", back: "Back light", both: "Both lights" };
const hx = (v: number) => v.toString(16).toUpperCase().padStart(2, "0");
const LIGHTS: [Light, string][] = [["off", "43 xx"], ["front", "C2 + colour"], ["back", "83 + colour"], ["both", "C3 + colour"]];
// Frames to experiment with (meaning not confirmed): the same states with another second byte, and neighbouring function bytes.
const TRY: [string, [number, number]][] = [
  ["E1 01", [0xe1, 0x01]], ["E1 02", [0xe1, 0x02]], ["E1 00", [0xe1, 0x00]], ["E1 03", [0xe1, 0x03]], ["C6 80", [0xc6, 0x80]], ["83 3A", [0x83, 0x3a]],
];
// The controller's own Favourite press sent C4 FE, D0 00, C8 E0 in one burst (its saved favourite, whose D0 / C8 frames are not decoded). The app keeps its
// OWN favourite instead (lights + brightness + colour, saved to bench.favourite.toml by the backend) and recalls it with frames we understand.


export function radioPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <div style="flex:1;display:flex;flex-direction:column;gap:12px;min-width:0">
    <div class="stat" style="display:flex;align-items:center;gap:14px;min-width:0"><i class="dot" id="dot"></i>
      <div style="flex:1;min-width:0"><b id="head" style="font-size:24px">–</b><span id="sub"></span></div>
      <button id="arm" style="min-height:56px;min-width:210px;font-size:18px">Arm transmit…</button></div>
    <div class="stat" style="display:flex;align-items:center;gap:14px;min-width:0;padding:10px 18px"><div style="flex:1;min-width:0"><b id="lamp-head" style="font-size:20px">Lamp state: unknown</b><span id="lamp-sub"></span></div>
      <button id="refresh" style="min-height:48px;min-width:130px;font-size:16px">Read lamp</button></div>
    <div class="dial"><div class="top"><b>Brightness</b><small id="b-raw"></small><small id="b-tgt"></small><span class="big" id="b-val">–</span></div>
      <div class="line"><button data-b="-1">−</button><div class="track" id="b-track"><div class="fill"></div><div class="thumb"></div></div><button data-b="1">+</button></div></div>
    <div class="dial"><div class="top"><b>Colour temperature</b><small id="c-raw"></small><small id="c-tgt"></small><span class="big" id="c-val">–</span></div>
      <div class="line"><button data-c="-1">Cooler</button><div class="track ct" id="c-track"><div class="thumb"></div></div><button data-c="1">Warmer</button></div></div>
    <div class="btns">
      ${LIGHTS.map(([k, f]) => `<button data-light="${k}">${LABEL[k]}<small>${f}</small></button>`).join("")}
      <button id="auto">Auto brightness<small id="auto-s">experimental · E1 01 next</small></button>
      <button id="fav">Favourite<small id="fav-s">not saved yet</small></button></div>
    <div class="toast2" id="toast"></div>
  </div>
  <div class="side" style="width:390px">
    <button id="favsave" style="min-height:56px;flex:none">Save current as favourite</button>
    <div class="lbl" id="favnote"></div>
    <div class="lbl">Try a captured frame (E1 01 / E1 02 = Auto brightness presses, which is on/off is unknown)</div>
    <div class="chips" id="chips"></div>
    <div class="lbl">Raw frame: function byte, value byte</div>
    <div class="rawrow" id="raw0"></div><div class="rawrow" id="raw1"></div>
    <button id="rawsend" class="primary" style="min-height:56px;flex:none">Send raw frame</button>
    <div class="lbl">Sent (each frame goes out 3 times)</div>
    <div class="lograw" id="log"></div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  let rd: Radio | null = null;
  let bFrac: number | null = null, cFrac: number | null = null;
  let lights: Light | null = null;                              // what we last asked for: the lamp's real state can't be read yet
  const target = (): Exclude<Light, "off"> => (lights && lights !== "off" ? lights : "both");
  const raw = [0xc5, 0xd0];
  let toastT = 0, touching = false, lastTouch = 0, lastPolls = -1;

  const toast = (msg: string) => { const t = $("#toast"); t.textContent = msg; t.style.opacity = "1"; clearTimeout(toastT); toastT = window.setTimeout(() => (t.style.opacity = "0"), 3500); };
  const arm = async () => {
    if (!(await holdConfirm("Allow this app to transmit?",
      `The Pi will send radio frames to your lamp (${(rd?.freq_mhz ?? 2405).toFixed(0)} MHz, about ${rd?.power_dbm ?? -20} dBm) whenever you touch a control. This stays on until you disarm or close the app.`, "Hold to arm transmit"))) return false;
    await radioCall("radio_arm", { on: true });
    if (rd) rd.armed = true;                                    // the next snapshot confirms it; don't ask again in the meantime
    return true;
  };
  const send = async (bytes: number[], quiet = false) => {
    lastTouch = Date.now();
    try {
      if (!rd?.armed && !(await arm())) return;
      await radioCall("radio_send", { payload: bytes });
    } catch (e) { if (!quiet) toast(String(e)); }
  };

  // slider: send while dragging (at most 4 times a second) and once on release
  const slider = (track: HTMLElement, get: () => number | null, set: (f: number) => void, fire: (f: number) => void) => {
    let drag = false, last = 0;
    const move = (e: PointerEvent) => {
      const r = track.getBoundingClientRect();
      const f = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      set(f);
      if (Date.now() - last > 250) { last = Date.now(); fire(f); }
    };
    track.onpointerdown = (e) => { drag = true; touching = true; lastTouch = Date.now(); track.setPointerCapture(e.pointerId); move(e); };
    track.onpointermove = (e) => { if (drag) move(e); };
    track.onpointerup = (e) => { if (!drag) return; drag = false; touching = false; lastTouch = Date.now(); move(e); const f = get(); if (f !== null) fire(f); };
  };
  const bByte = (f: number) => Math.round((rd?.b_min ?? 0x4c) + f * ((rd?.b_max ?? 0xfe) - (rd?.b_min ?? 0x4c)));
  const cByte = (f: number) => Math.round((rd?.ct_min ?? 0x00) + f * ((rd?.ct_max ?? 0x64) - (rd?.ct_min ?? 0x00)));
  const showB = () => { const f = bFrac ?? 0; $("#b-track .fill").setAttribute("style", `width:${f * 100}%`); $("#b-track .thumb").setAttribute("style", `left:${f * 100}%`);
    $("#b-val").textContent = bFrac === null ? "–" : `${Math.round(f * 100)}%`; $("#b-raw").textContent = bFrac === null ? "" : `${hx(BRIGHT[target()])} ${hx(bByte(f))}`; };
  const showC = () => { const f = cFrac ?? 0; $("#c-track .thumb").setAttribute("style", `left:${f * 100}%`);
    $("#c-val").textContent = cFrac === null ? "–" : f < 0.34 ? "Cool" : f < 0.67 ? "Neutral" : "Warm"; $("#c-raw").textContent = cFrac === null ? "" : `${hx(SELECT[target()])} ${hx(cByte(f))}`; };
  slider($("#b-track"), () => bFrac, (f) => { bFrac = f; showB(); }, (f) => send([BRIGHT[target()], bByte(f)], true));
  slider($("#c-track"), () => cFrac, (f) => { cFrac = f; showC(); }, (f) => send([SELECT[target()], cByte(f)], true));
  el.querySelectorAll<HTMLElement>("[data-b]").forEach((b) => (b.onclick = () => { bFrac = Math.max(0, Math.min(1, (bFrac ?? 0.5) + Number(b.dataset.b) * 0.05)); showB(); send([BRIGHT[target()], bByte(bFrac)]); }));
  el.querySelectorAll<HTMLElement>("[data-c]").forEach((b) => (b.onclick = () => { cFrac = Math.max(0, Math.min(1, (cFrac ?? 0.5) + Number(b.dataset.c) * 0.05)); showC(); send([SELECT[target()], cByte(cFrac)]); }));
  const showTarget = () => { const t = `→ ${LABEL[target()].toLowerCase()}`; $("#b-tgt").textContent = t; $("#c-tgt").textContent = t; };
  el.querySelectorAll<HTMLElement>("[data-light]").forEach((b) => (b.onclick = () => {
    const l = b.dataset.light as Light;
    lights = l;
    el.querySelectorAll<HTMLElement>("[data-light]").forEach((x) => x.classList.toggle("sel", x === b));
    showTarget(); showB(); showC();
    send(l === "off" ? [0x43, 0x3a] : [SELECT[l], cFrac === null ? 0x24 : cByte(cFrac)]);
  }));
  showTarget();
  const frameFor = (l: Light, b: number, c: number): [number, number][] => l === "off" ? [[0x43, 0x3a]] : [[SELECT[l], c], [BRIGHT[l], b]];
  $("#fav").onclick = async () => {
    const f = rd?.favourite;
    if (!f) { toast("No favourite saved yet: set the lamp how you like it, then tap 'Save current as favourite'."); return; }
    const l = f.lights as Light; lights = l; showTarget();
    el.querySelectorAll<HTMLElement>("[data-light]").forEach((x) => x.classList.toggle("sel", x.dataset.light === l));
    for (const fr of frameFor(l, f.brightness, f.colour)) { await send([...fr]); await new Promise((r) => setTimeout(r, 450)); }   // one at a time: the backend is busy ~50 ms per frame
  };
  $("#favsave").onclick = async () => {
    // prefer what the lamp itself reported (the truth); fall back to the sliders
    const l = lights ?? "both", lamp = rd?.lamp;
    const b = lamp?.brightness ?? (bFrac === null ? null : bByte(bFrac)), c = lamp?.colour ?? (cFrac === null ? null : cByte(cFrac));
    if (b === null || c === null) { toast("The lamp's state isn't known yet: tap 'Read lamp' or move the sliders first."); return; }
    try { await radioCall("radio_fav_save", { lights: l, brightness: b, colour: c }); toast(`Saved: ${LABEL[l].toLowerCase()}, brightness ${hx(b)}, colour ${hx(c)}`); } catch (e) { toast(String(e)); }
  };
  // Auto brightness: the controller sent E1 01 on one press and E1 02 on the next; which one switches it on is not known, so this alternates like the controller does
  const AUTO: [number, number][] = [[0xe1, 0x01], [0xe1, 0x02]]; let autoIdx = 0;
  $("#auto").onclick = () => { send([...AUTO[autoIdx]]); autoIdx = (autoIdx + 1) % AUTO.length; $("#auto-s").textContent = `experimental · ${AUTO[autoIdx].map(hx).join(" ")} next`; };
  $("#refresh").onclick = () => { radioCall("radio_poll").catch((e) => toast(String(e))); };
  $("#arm").onclick = async () => { if (rd?.armed) { await radioCall("radio_arm", { on: false }); rd.armed = false; } else await arm(); };
  $("#chips").replaceChildren(...TRY.map(([label, b]) => { const c = document.createElement("button"); c.textContent = label; c.onclick = () => send([...b]); return c; }));

  for (const i of [0, 1]) {
    const row = $(`#raw${i}`);
    row.innerHTML = `<button data-d="-16">−16</button><button data-d="-1">−1</button><b id="rv${i}">${hx(raw[i])}</b><button data-d="1">+1</button><button data-d="16">+16</button>`;
    row.querySelectorAll<HTMLElement>("button").forEach((b) => (b.onclick = () => { raw[i] = (raw[i] + Number(b.dataset.d) + 256) % 256; $(`#rv${i}`).textContent = hx(raw[i]); }));
  }
  $("#rawsend").onclick = () => send([...raw]);

  return {
    el,
    update(s: Snapshot) {
      rd = s.radio;
      const r = rd, dot = $("#dot");
      const armBtn = $("#arm");
      armBtn.textContent = r.armed ? "Armed · tap to disarm" : "Arm transmit…";
      armBtn.style.background = r.armed ? "#5a3b00" : "";
      if (!r.enabled) { dot.className = "dot"; $("#head").textContent = "Awaiting hardware"; $("#sub").textContent = "Radio is disabled in bench.toml ([radio] enabled = false)."; }
      else if (!r.present) { dot.className = `dot ${r.error ? "err" : ""}`; $("#head").textContent = r.error ? "No answer" : "Not detected"; $("#sub").textContent = r.error || "Check the six wires and that the board is on 3V3."; }
      else { dot.className = `dot ${r.armed ? "warn" : "ok"}`; $("#head").textContent = `${r.chip} · ${r.armed ? "armed" : "ready, not armed"}`;
        $("#sub").textContent = `Lamp ${r.address} · ${r.freq_mhz.toFixed(0)} MHz · ${r.power_dbm} dBm · ${r.sent} sent`; }
      const fv = r.favourite;
      $("#fav-s").textContent = fv ? `${LABEL[fv.lights as Light].toLowerCase()} · ${Math.round(Math.max(0, Math.min(1, (fv.brightness - r.b_min) / (r.b_max - r.b_min))) * 100)}% · colour ${fv.colour}` : "not saved yet";
      $("#favnote").textContent = `Saves: ${LABEL[lights ?? "both"].toLowerCase()} + the lamp's brightness and colour as last read. Lights can't be read from the lamp yet, so pick the light button first.`;
      const l = r.lamp, pct = (v: number, lo: number, hi: number) => Math.round(Math.max(0, Math.min(1, (v - lo) / (hi - lo))) * 100);
      if (l.known) {
        const b = l.brightness, c = l.colour;
        $("#lamp-head").textContent = `Lamp: ${b === null ? "brightness ?" : `brightness ${pct(b, r.b_min, r.b_max)}%`} · ${c === null ? "colour ?" : `colour ${pct(c, r.ct_min, r.ct_max)}% warm`}`;
        $("#lamp-sub").textContent = `raw FB ${b === null ? "??" : hx(b)} · FC ${c === null ? "??" : hx(c)} · flags FA ${l.flags === null ? "??" : hx(l.flags)} · read ${l.age_s < 0 ? "never" : Math.round(l.age_s) + " s ago"}${l.error ? " · " + l.error : ""}`;
        if (l.polls !== lastPolls) {                                            // a fresh reading: move the sliders to the lamp's real values unless the user is mid-touch
          lastPolls = l.polls;
          if (!touching && Date.now() - lastTouch > 2500) {
            if (b !== null) { bFrac = Math.max(0, Math.min(1, (b - r.b_min) / (r.b_max - r.b_min))); showB(); }
            if (c !== null) { cFrac = Math.max(0, Math.min(1, (c - r.ct_min) / (r.ct_max - r.ct_min))); showC(); }
          }
        }
      } else { $("#lamp-head").textContent = "Lamp state: unknown"; $("#lamp-sub").textContent = l.error || "Reading the lamp…"; }
      $("#log").innerHTML = r.log.length ? r.log.slice(0, 10).map((l) => `<div class="${l.ok ? "ok" : "bad"}">${l.ok ? "✓" : "✗"} <b>${l.t}</b>  ${l.payload}  pid ${l.pid}${l.note ? "  " + l.note : ""}</div>`).join("") : "Nothing sent yet.";
    },
  };
}
