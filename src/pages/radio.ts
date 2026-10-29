import type { Page } from "../main";
import { Snapshot, Radio, radioCall } from "../api";
import { holdConfirm } from "../ui";

// Controller for a BenQ ScreenBar Halo 2 through a TI CC2500. The lamp's remote sends 2-byte frames. CONFIRMED on the real lamp (probe, 2026-10-29):
// C2 36 = on, front light only; 83 36 = back light only; 82 36 = both lights; 43 3A / 43 36 = off. The first byte selects the light state, so these
// are absolute commands. The second byte (36 / 3A) made no visible difference there. C5 xx and C3 xx are the brightness and colour-temperature dial
// values. Nothing transmits until the user has held the Arm button.
const FN_BRIGHTNESS = 0xc5, FN_COLOUR = 0xc3;
const hx = (v: number) => v.toString(16).toUpperCase().padStart(2, "0");
const LIGHTS: [string, string, [number, number]][] = [["off", "Off", [0x43, 0x3a]], ["front", "Front light", [0xc2, 0x36]], ["back", "Back light", [0x83, 0x36]], ["both", "Both lights", [0x82, 0x36]]];
// Frames to experiment with (meaning not confirmed): the same states with another second byte, and neighbouring function bytes.
const TRY: [string, [number, number]][] = [
  ["C2 10", [0xc2, 0x10]], ["C2 49", [0xc2, 0x49]], ["C4 80", [0xc4, 0x80]], ["C6 80", [0xc6, 0x80]], ["FF 00", [0xff, 0x00]], ["83 3A", [0x83, 0x3a]],
];

export function radioPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <div style="flex:1;display:flex;flex-direction:column;gap:12px;min-width:0">
    <div class="stat" style="display:flex;align-items:center;gap:14px;min-width:0"><i class="dot" id="dot"></i>
      <div style="flex:1;min-width:0"><b id="head" style="font-size:24px">–</b><span id="sub"></span></div>
      <button id="arm" style="min-height:56px;min-width:210px;font-size:18px">Arm transmit…</button></div>
    <div class="dial"><div class="top"><b>Brightness</b><small id="b-raw"></small><span class="big" id="b-val">–</span></div>
      <div class="line"><button data-b="-1">−</button><div class="track" id="b-track"><div class="fill"></div><div class="thumb"></div></div><button data-b="1">+</button></div></div>
    <div class="dial"><div class="top"><b>Colour temperature</b><small id="c-raw"></small><span class="big" id="c-val">–</span></div>
      <div class="line"><button data-c="-1">Cooler</button><div class="track ct" id="c-track"><div class="thumb"></div></div><button data-c="1">Warmer</button></div></div>
    <div class="btns">
      ${LIGHTS.map(([k, n, f]) => `<button data-light="${k}">${n}<small>${f.map(hx).join(" ")} · confirmed</small></button>`).join("")}
      <button class="nope" disabled>Auto / Favourite<small>frames not found yet</small></button></div>
    <div class="toast2" id="toast"></div>
  </div>
  <div class="side" style="width:390px">
    <div class="lbl">Try a captured frame (meaning not confirmed)</div>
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
  const raw = [FN_BRIGHTNESS, 0xd0];
  let toastT = 0;

  const toast = (msg: string) => { const t = $("#toast"); t.textContent = msg; t.style.opacity = "1"; clearTimeout(toastT); toastT = window.setTimeout(() => (t.style.opacity = "0"), 3500); };
  const arm = async () => {
    if (!(await holdConfirm("Allow this app to transmit?",
      `The Pi will send radio frames to your lamp (${(rd?.freq_mhz ?? 2405).toFixed(0)} MHz, about ${rd?.power_dbm ?? -20} dBm) whenever you touch a control. This stays on until you disarm or close the app.`, "Hold to arm transmit"))) return false;
    await radioCall("radio_arm", { on: true });
    if (rd) rd.armed = true;                                    // the next snapshot confirms it; don't ask again in the meantime
    return true;
  };
  const send = async (bytes: number[], quiet = false) => {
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
    track.onpointerdown = (e) => { drag = true; track.setPointerCapture(e.pointerId); move(e); };
    track.onpointermove = (e) => { if (drag) move(e); };
    track.onpointerup = (e) => { if (!drag) return; drag = false; move(e); const f = get(); if (f !== null) fire(f); };
  };
  const bByte = (f: number) => Math.round((rd?.b_min ?? 0x59) + f * ((rd?.b_max ?? 0xfe) - (rd?.b_min ?? 0x59)));
  const cByte = (f: number) => Math.round((rd?.ct_min ?? 0x01) + f * ((rd?.ct_max ?? 0x49) - (rd?.ct_min ?? 0x01)));
  const showB = () => { const f = bFrac ?? 0; $("#b-track .fill").setAttribute("style", `width:${f * 100}%`); $("#b-track .thumb").setAttribute("style", `left:${f * 100}%`);
    $("#b-val").textContent = bFrac === null ? "–" : `${Math.round(f * 100)}%`; $("#b-raw").textContent = bFrac === null ? "" : `${hx(FN_BRIGHTNESS)} ${hx(bByte(f))}`; };
  const showC = () => { const f = cFrac ?? 0; $("#c-track .thumb").setAttribute("style", `left:${f * 100}%`);
    $("#c-val").textContent = cFrac === null ? "–" : f < 0.34 ? "Cool" : f < 0.67 ? "Neutral" : "Warm"; $("#c-raw").textContent = cFrac === null ? "" : `${hx(FN_COLOUR)} ${hx(cByte(f))}`; };
  slider($("#b-track"), () => bFrac, (f) => { bFrac = f; showB(); }, (f) => send([FN_BRIGHTNESS, bByte(f)], true));
  slider($("#c-track"), () => cFrac, (f) => { cFrac = f; showC(); }, (f) => send([FN_COLOUR, cByte(f)], true));
  el.querySelectorAll<HTMLElement>("[data-b]").forEach((b) => (b.onclick = () => { bFrac = Math.max(0, Math.min(1, (bFrac ?? 0.5) + Number(b.dataset.b) * 0.05)); showB(); send([FN_BRIGHTNESS, bByte(bFrac)]); }));
  el.querySelectorAll<HTMLElement>("[data-c]").forEach((b) => (b.onclick = () => { cFrac = Math.max(0, Math.min(1, (cFrac ?? 0.5) + Number(b.dataset.c) * 0.05)); showC(); send([FN_COLOUR, cByte(cFrac)]); }));
  el.querySelectorAll<HTMLElement>("[data-light]").forEach((b) => (b.onclick = () => {
    const l = LIGHTS.find(([k]) => k === b.dataset.light)!;
    el.querySelectorAll<HTMLElement>("[data-light]").forEach((x) => x.classList.toggle("sel", x === b));      // what we last asked for: the lamp's real state can't be read yet
    send([...l[2]]);
  }));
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
      $("#log").innerHTML = r.log.length ? r.log.slice(0, 10).map((l) => `<div class="${l.ok ? "ok" : "bad"}">${l.ok ? "✓" : "✗"} <b>${l.t}</b>  ${l.payload}  pid ${l.pid}${l.note ? "  " + l.note : ""}</div>`).join("") : "Nothing sent yet.";
    },
  };
}
