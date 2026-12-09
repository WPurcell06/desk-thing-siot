// Shared pieces of the GSD hub pages: icons, the glass tab rail, the status bar, to-do rows, the stale banner and a toast.
import "../gsd.css";
import { go } from "../main";
import { Todo, state, hhmm, duePhrase, staleReason, complete } from "../gsd";

const svg = (d: string, size = 28, sw = 2) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
export const ICON = {
  home: (s = 28) => svg('<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/>', s),
  todos: (s = 28) => svg('<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>', s),
  capture: (s = 28) => svg('<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>', s),
  desk: (s = 17) => svg('<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>', s),
  cal: (s = 17) => svg('<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/>', s),
  flag: (s = 17) => svg('<path d="M4 22V4a1 1 0 0 1 1-1h13l-3 5 3 5H5"/>', s),
  list: (s = 17) => svg('<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2"/>', s),
  tick: (s = 17) => svg('<path d="M5 12l5 5 9-10"/>', s, 3.2),
  chev: (s = 20) => svg('<path d="M9 6l6 6-6 6"/>', s, 2.4),
  close: (s = 26) => svg('<path d="M6 6l12 12M18 6L6 18"/>', s, 2.4),
  pin: (s = 17) => svg('<path d="M12 22s7-6.2 7-12a7 7 0 0 0-14 0c0 5.8 7 12 7 12z"/><circle cx="12" cy="10" r="2.5"/>', s),
  people: (s = 17) => svg('<circle cx="9" cy="8" r="3.5"/><path d="M2 20c0-3.5 3-6 7-6s7 2.5 7 6"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M22 20c0-3-2-5.2-5-5.8"/>', s),
};

export const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]!));

const PALETTE = ["#E5484D", "#30A46C", "#0A66D8", "#F76B15", "#8E4EC6", "#12A594"];
/** A steady colour per calendar name (the API sends no calendar colours). */
export function calColour(name: string): string {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

/** The floating glass capsule on the left edge. Capture is shown but has no page in v1. */
export function rail(current: "todos" | "home"): HTMLElement {
  const nav = document.createElement("nav");
  nav.className = "g-rail glass";
  nav.innerHTML = `<button data-go="home" aria-label="Home">${ICON.home()}</button>`
    + `<button data-go="todos" aria-label="To-dos">${ICON.todos()}</button>`
    + `<button data-go="capture" aria-label="Capture (not in v1)" class="g-off">${ICON.capture()}</button>`;
  nav.querySelector(`[data-go="${current}"]`)?.setAttribute("aria-current", "page");
  nav.onclick = (e) => {
    const b = (e.target as HTMLElement).closest("button");
    const to = b?.dataset.go;
    if (to === "home") go("data");                 // the kiosk's existing start page
    else if (to === "todos" && current !== "todos") go("todos");
    else if (to === "capture") toast(nav.parentElement!, "Capture is not in this version yet");
  };
  return nav;
}

/** Status line: desk state, a detail, the clock. */
export function topBar(el: HTMLElement, detail: () => string) {
  const d = state.today?.desk;
  const mins = d?.since ? Math.max(0, Math.round((Date.now() - Date.parse(d.since)) / 60000)) : 0;
  const [colour, label] = d?.state === "present" ? ["#1F9D55", "At your desk"] : d?.state === "away" ? ["#8E8E93", "Away"] : ["#F5A524", "Desk unknown"];
  const sub = detail() || (d?.state === "present" ? `${mins} min at the desk` : d?.state === "away" && d.since ? `since ${hhmm(new Date(d.since))}` : "");
  el.innerHTML = `<span class="g-dot" style="background:${colour}"></span><b>${label}</b><span class="g-mut">${esc(sub)}</span><span class="g-clock">${hhmm(new Date())}</span>`;
}

/** Second line under a to-do title: checklist progress, deadline, or where it waits. */
function subline(t: Todo): string {
  const bits: string[] = [];
  if (t.checklist?.length) bits.push(`${ICON.list()}${t.checklist.filter((c) => c.done).length} of ${t.checklist.length} steps`);
  if (t.deadline) bits.push(`${ICON.flag()}${esc(duePhrase(t.deadline))}`);
  else if (t.when?.kind === "context" && t.when.context === "at_desk" && !t.checklist?.length) bits.push(`${ICON.desk()}At my desk`);
  return bits.length ? `<div class="g-sub">${bits.map((b) => `<span>${b}</span>`).join("")}</div>` : "";
}

/** One to-do row with a round checkbox that ticks it through the API. */
export function todoRow(t: Todo, host: HTMLElement): HTMLElement {
  const row = document.createElement("div");
  row.className = "g-row";
  row.innerHTML = `<button class="g-chk" aria-label="Complete"></button><div class="g-txt"><div class="g-title">${esc(t.title)}</div>${subline(t)}</div>`;
  const chk = row.querySelector(".g-chk") as HTMLButtonElement;
  chk.onclick = async (e) => {
    e.stopPropagation();
    if (row.classList.contains("done")) return;
    row.classList.add("done");
    chk.innerHTML = ICON.tick();
    if (!(await complete(t.id))) {
      row.classList.remove("done");
      chk.innerHTML = "";
      toast(host, "Could not reach GSD, so it is not ticked. Try again.");
    }
  };
  return row;
}

/** Hide rows that do not fit (the kiosk cannot scroll) and add "+ N more". */
export function fit(box: HTMLElement) {
  box.querySelector(".g-more")?.remove();
  const rows = Array.from(box.querySelectorAll<HTMLElement>(".g-row, .g-lbl"));
  rows.forEach((r) => (r.hidden = false));
  const bottom = box.getBoundingClientRect().bottom - 16;
  const over = (lim: number) => rows.filter((r) => r.getBoundingClientRect().bottom > lim);
  let cut = over(bottom);
  if (cut.length) cut = over(bottom - 30);               // leave room for the "+ N more" line
  cut.forEach((r) => (r.hidden = true));
  const shown = rows.filter((r) => !r.hidden);
  if (shown.length && shown[shown.length - 1].classList.contains("g-lbl")) shown[shown.length - 1].hidden = true;   // no orphan heading
  const hidden = cut.filter((r) => r.classList.contains("g-row")).length;
  if (hidden) {
    const m = document.createElement("div");
    m.className = "g-more";
    m.textContent = `+ ${hidden} more`;
    box.append(m);
  }
}

/** The stale banner, kept at the bottom so it never pushes the layout. */
export function banner(el: HTMLElement) {
  const why = staleReason();
  el.hidden = !why;
  el.innerHTML = why ? `<span class="g-dot" style="background:#F5A524"></span>${esc(why)}` : "";
}

let toastTimer = 0;
export function toast(host: HTMLElement, text: string) {
  let t = host.querySelector<HTMLElement>(".g-toast");
  if (!t) { t = document.createElement("div"); t.className = "g-toast glass"; host.append(t); }
  t.textContent = text;
  t.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => t!.classList.remove("on"), 2600);
}
