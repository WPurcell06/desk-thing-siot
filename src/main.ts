import "./style.css";
import { subscribe, isTauri, Snapshot } from "./api";
import { homePage } from "./pages/home";
import { touchPage } from "./pages/touch";
import { systemPage } from "./pages/system";

export interface Page { el: HTMLElement; update?(s: Snapshot): void; destroy?(): void }
const pages: Record<string, { title: string; make: () => Page }> = {
  home: { title: "Desk Hub Bench", make: homePage },
  touch: { title: "Touch test", make: touchPage },
  system: { title: "System", make: systemPage },
};

const app = document.getElementById("app")!;
app.innerHTML = `<header><button id="back" hidden>‹ Home</button><h1 id="title"></h1>
<span class="mock" ${isTauri ? "hidden" : ""}>MOCK</span></header><main id="main"></main>`;
const main = document.getElementById("main")!;
const back = document.getElementById("back") as HTMLButtonElement;
let cur: Page | null = null;
let last: Snapshot | null = null;

export function go(id: string) {
  const p = pages[id] ?? pages.home;
  cur?.destroy?.();
  main.replaceChildren();
  cur = p.make();
  main.append(cur.el);
  document.getElementById("title")!.textContent = p.title;
  back.hidden = id === "home";
  if (last) cur.update?.(last);
}
back.onclick = () => go("home");
(window as any).go = go;
subscribe((s) => { last = s; cur?.update?.(s); });
go("home");
