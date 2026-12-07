import "./style.css";
import { subscribe, isTauri, Snapshot } from "./api";
import { homePage } from "./pages/home";
import { touchPage } from "./pages/touch";
import { systemPage } from "./pages/system";
import { radarPage } from "./pages/radar";
import { cameraPage } from "./pages/camera";
import { colourPage } from "./pages/colour";
import { servoPage } from "./pages/servo";
import { radioPage } from "./pages/radio";
import { dataPage } from "./pages/data";
import { postitPage } from "./pages/postit";

export interface Page { el: HTMLElement; update?(s: Snapshot): void; destroy?(): void }
// bare: full-screen page without the kiosk header (the GSD pages bring their own navigation)
const pages: Record<string, { title: string; make: () => Page; bare?: boolean }> = {
  data: { title: "Data collection", make: dataPage },
  home: { title: "Devices", make: homePage },
  touch: { title: "Touch test", make: touchPage },
  system: { title: "System", make: systemPage },
  radar: { title: "Radar", make: radarPage },
  camera: { title: "Camera", make: cameraPage },
  colour: { title: "Colour sensor", make: colourPage },
  servo: { title: "Servo", make: servoPage },
  radio: { title: "Radio", make: radioPage },
  postit: { title: "Post-it camera", make: postitPage },
};

const app = document.getElementById("app")!;
app.innerHTML = `<header><button id="back" hidden>‹ Devices</button><h1 id="title"></h1><button id="devices" hidden>Devices ›</button><button id="sleep">Sleep</button>
<span class="mock" ${isTauri ? "hidden" : ""}>MOCK</span></header><main id="main"></main>`;
const main = document.getElementById("main")!;
const back = document.getElementById("back") as HTMLButtonElement;
const devices = document.getElementById("devices") as HTMLButtonElement;
const header = app.querySelector("header") as HTMLElement;
let todosBtn: HTMLButtonElement | null = null;
// Screen sleep: the button turns the backlight off and covers the page; a tap anywhere turns it back on.
const veil = document.createElement("div");
veil.id = "veil"; veil.hidden = true; veil.textContent = "Tap to wake";
document.body.append(veil);
let slept = 0;
async function screen(on: boolean) {
  if (!isTauri) return;
  try { const { invoke } = await import("@tauri-apps/api/core"); await invoke("screen_set", { on }); } catch (e) { console.error("screen_set", e); }
}
document.getElementById("sleep")!.onclick = async () => { slept = Date.now(); veil.hidden = false; await screen(false); };
const wake = (e: Event) => { e.preventDefault(); e.stopPropagation(); if (Date.now() - slept < 700) return; veil.hidden = true; screen(true); };
veil.addEventListener("pointerdown", wake);
let curId = "data";
let cur: Page | null = null;
let last: Snapshot | null = null;

export function go(id: string) {
  const p = pages[id] ?? pages.data;
  curId = pages[id] ? id : "data";
  cur?.destroy?.();
  main.replaceChildren();
  cur = p.make();
  main.append(cur.el);
  document.getElementById("title")!.textContent = p.title;
  header.style.display = p.bare ? "none" : "";
  if (todosBtn) todosBtn.hidden = curId !== "data";
  back.hidden = curId === "data";
  back.textContent = curId === "home" ? "‹ Data" : "‹ Devices";
  devices.hidden = curId !== "data";
  if (last) cur.update?.(last);
}
back.onclick = () => go(curId === "home" ? "data" : "home");
devices.onclick = () => go("home");
(window as any).go = go;
subscribe((s) => { last = s; cur?.update?.(s); });
go("data");

// GSD to-do pages (src/gsd.ts): only in a build made with VITE_GSD_ENABLED=1. Without it this block is dropped at build time
// and the kiosk is exactly as before. With it, a "To-dos" button joins the header on the start page.
if (import.meta.env.VITE_GSD_ENABLED === "1") {
  Promise.all([import("./pages/todos"), import("./pages/nowcard")]).then(([t, n]) => {
    pages.todos = { title: "To-dos", make: t.todosPage, bare: true };
    pages.now = { title: "Now", make: n.nowCardPage, bare: true };
    todosBtn = document.createElement("button");
    todosBtn.id = "todos";
    todosBtn.textContent = "To-dos ›";
    todosBtn.hidden = curId !== "data";
    todosBtn.onclick = () => go("todos");
    devices.before(todosBtn);
  }).catch((e) => console.error("gsd pages", e));
}

// WebKitGTK ignores user-scalable/touch-action for its pinch-zoom; cancel touch + gesture events.
// Only cancel moves and multi-finger starts so single taps still produce clicks.
document.addEventListener("touchmove", (e) => e.preventDefault(), { passive: false });
document.addEventListener("touchstart", (e) => { if (e.touches.length > 1) e.preventDefault(); }, { passive: false });
for (const g of ["gesturestart", "gesturechange", "gestureend", "contextmenu", "wheel", "dblclick"])
  document.addEventListener(g, (e) => e.preventDefault(), { passive: false });
document.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && "+-=0".includes(e.key)) e.preventDefault(); });
