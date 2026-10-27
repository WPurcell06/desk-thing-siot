import type { Page } from "../main";
import { Snapshot, radioCall } from "../api";
import { confirmDialog } from "../ui";

// Holtek BM5602-60-1 (BC5602 inside). Read-only from this screen, plus ONE confirmed write: the GIO pin setup.
// The app never transmits and the backend refuses writes outside IO1-IO3.
const WIRING: [string, string, string, string][] = [
  ["VSS", "#444", "Black", "pin 20 · GND"],
  ["VDD", "#e24b4a", "Red", "pin 17 · 3V3 only"],
  ["GIO1", "#378adc", "Blue", "pin 21 · GPIO9 MISO"],
  ["CSN", "#3ddc84", "Green", "pin 24 · GPIO8 CE0"],
  ["SCK", "#ffd23f", "Yellow", "pin 23 · GPIO11 SCLK"],
  ["GIO2", "#3ddc84", "Green", "pin 22 · GPIO25 (IRQ)"],
  ["SDIO", "#378adc", "Blue", "pin 19 · GPIO10 MOSI"],
];
const hex = (v: number, n = 2) => "0x" + v.toString(16).toUpperCase().padStart(n, "0");
const IO1_GIO1_SDO_GIO2_IRQ = 0x40 | (0b101 << 3) | 0b001;     // keep PADDS reset (01), GIO2 = IRQ, GIO1 = SDO

export function radioPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.style.flexDirection = "row";
  el.innerHTML = `
  <div style="flex:1;display:flex;flex-direction:column;gap:10px;min-width:0">
    <div class="stat" style="display:flex;align-items:center;gap:14px"><i class="dot" id="dot"></i>
      <div><b id="head" style="font-size:26px">–</b><span id="sub"></span></div></div>
    <div class="lbl">Registers (common bank). Green = matches the datasheet power-on value, amber = differs, grey = changes by itself</div>
    <div id="regs" class="regs"></div>
    <div class="row"><button id="pm">−</button><div class="stat" style="min-width:150px;text-align:center"><b id="paddr">0x10</b><span>raw peek</span></div><button id="pp">+</button>
      <button id="peek" class="primary" style="flex:1">Read register</button><div class="stat" style="min-width:170px"><b id="pval">–</b><span id="pname"></span></div></div>
  </div>
  <div class="side" style="width:400px">
    <div class="lbl">Wiring (module edge row, left to right)</div>
    <div id="wiring"></div>
    <button id="gio1">Route data-out to GIO1…</button>
    <div class="lbl" id="note"></div>
    <div class="lbl">Receive and transmit are switched off in this test suite: the app only reads registers.</div>
  </div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  $("#wiring").innerHTML = WIRING.map(([n, c, w, p], i) => `<div class="wire"><i style="background:${c}"></i><b>${i + 1} ${n}</b><span>${w} → ${p}</span></div>`).join("");
  let addr = 0x10, snap: Snapshot | null = null;
  const names = new Map<number, string>();

  const setAddr = (a: number) => { addr = Math.max(0, Math.min(0x3f, a)); $("#paddr").textContent = hex(addr); };
  $("#pm").onclick = () => setAddr(addr - 1);
  $("#pp").onclick = () => setAddr(addr + 1);
  $("#peek").onclick = () => radioCall("radio_peek", { addr });
  $("#gio1").onclick = async () => {
    const io1 = snap?.radio.regs.find((r) => r.addr === 6)?.value ?? 0x40;
    const ok = await confirmDialog("Write the radio's pin setup?",
      `Register IO1 (0x06): ${hex(io1)} → ${hex(IO1_GIO1_SDO_GIO2_IRQ)}. GIO1 becomes the SPI data-out (the wire on pin 21) and GIO2 becomes the interrupt output (pin 22). This only changes pin functions: nothing is transmitted. The setting survives until the radio is power-cycled.`, "Write IO1");
    if (ok) await radioCall("radio_write", { addr: 6, val: IO1_GIO1_SDO_GIO2_IRQ });
  };

  return {
    el,
    update(s: Snapshot) {
      snap = s;
      const r = s.radio;
      const dot = $("#dot");
      if (!r.enabled) { dot.className = "dot"; $("#head").textContent = "Awaiting hardware"; $("#sub").textContent = "Radio is disabled in bench.toml ([radio] enabled = false)."; $("#regs").replaceChildren(); return; }
      if (!r.present) { dot.className = `dot ${r.error ? "err" : ""}`; $("#head").textContent = r.error ? "No answer" : "Not detected"; $("#sub").textContent = r.error || "Check the seven wires below, and that VDD is on 3V3."; $("#regs").replaceChildren(); return; }
      const good = r.match_ok + 3 >= r.match_total;
      dot.className = `dot ${good ? "ok" : "warn"}`;
      $("#head").textContent = `BC5602 · chip version ${r.chip_version}`;
      $("#sub").textContent = `${r.match_ok} of ${r.match_total} stable registers match the datasheet power-on values · ${r.three_wire ? "3-wire (SDIO)" : "4-wire (GIO1)"}`;
      const grid = $("#regs");
      if (grid.childElementCount !== r.regs.length) {
        grid.replaceChildren(...r.regs.map((g) => { const d = document.createElement("div"); d.className = "reg"; d.onclick = () => { setAddr(g.addr); radioCall("radio_peek", { addr: g.addr }); }; return d; }));
      }
      r.regs.forEach((g, i) => {
        names.set(g.addr, g.name);
        const d = grid.children[i] as HTMLElement;
        d.className = `reg ${g.volatile ? "vol" : g.matches ? "ok" : "diff"}`;
        d.innerHTML = `<span>${g.name} <em>${hex(g.addr)}</em></span><b>${hex(g.value)}</b>${g.matches || g.volatile ? "" : `<small>reset ${hex(g.reset)}</small>`}`;
      });
      if (r.peek) { $("#pval").textContent = hex(r.peek[1]); $("#pname").textContent = `${names.get(r.peek[0]) ?? "register"} ${hex(r.peek[0])}`; }
      $("#note").textContent = r.last_write;
    },
  };
}
