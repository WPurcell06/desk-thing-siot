// GSD To-dos page: the Today view (design: gsd-designs HubTodos.html). Only built into the kiosk when VITE_GSD_ENABLED=1.
import type { Page } from "../main";
import { go } from "../main";
import { onChange, state, longDate, hhmm, upcomingEvents, freeUntilNext } from "../gsd";
import { ICON, esc, calColour, rail, topBar, todoRow, fit, banner } from "./gsdui";

const SIDE_TITLES: Record<string, string> = { today: "Later today" };   // other groups keep the server's titles

export function todosPage(): Page {
  const el = document.createElement("div");
  el.className = "gsd";
  el.innerHTML = `<div class="g-main with-rail">
    <div class="g-top"></div>
    <div class="g-head"><h1>Today</h1><span class="g-date"></span><span class="g-review"></span></div>
    <div class="g-strip g-card"></div>
    <div class="g-cols">
      <section class="g-now" aria-label="Now"></section>
      <section class="g-card g-rest"></section>
    </div>
  </div><div class="g-banner" hidden></div>`;
  el.prepend(rail("todos"));
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const top = $(".g-top"), date = $(".g-date"), review = $(".g-review"), strip = $(".g-strip"), now = $(".g-now"), rest = $(".g-rest"), ban = $(".g-banner");

  function render() {
    const t = state.today, groups = t?.groups ?? [];
    topBar(top, () => "");
    date.textContent = longDate(new Date());
    const n = state.review.length;
    review.textContent = n ? `${n} to review` : "";

    const evs = upcomingEvents();
    strip.innerHTML = evs.length
      ? evs.map((e) => `<span><span class="t" style="color:${calColour(e.calendar)}">${e.all_day ? "All day" : hhmm(new Date(e.start))}</span>&nbsp; ${esc(e.title)}</span>`).join("")
      : `<span class="g-mut">${state.loadedAt ? "Nothing else on the calendar today" : "Loading…"}</span>`;

    // left: the pale blue "Now, at your desk" box
    const nowG = groups.find((g) => g.key === "now"), waiting = groups.find((g) => g.key === "at_desk");
    const free = freeUntilNext();
    now.innerHTML = `<div class="g-nowhead">${ICON.desk(20)}Now, at your desk<span class="r">${free ? `${free.mins} min free` : ""}</span></div>`;
    if (nowG?.items.length) {
      for (const td of nowG.items) now.append(todoRow(td, el));
    } else {
      const msg = !t ? "Loading…" : t.desk.state === "present" ? "Nothing waiting for the desk"
        : waiting?.items.length ? `${waiting.items.length} waiting for when you sit down` : "Nothing waiting for the desk";
      now.insertAdjacentHTML("beforeend", `<div class="g-empty">${esc(msg)}</div>`);
    }

    // right: every other group
    rest.replaceChildren();
    for (const g of groups) {
      if (g.key === "now" || !g.items.length) continue;
      const h = document.createElement("h2");
      h.className = "g-lbl";
      if (rest.childElementCount) h.style.marginTop = "12px";
      h.textContent = SIDE_TITLES[g.key] ?? g.title;
      rest.append(h);
      for (const td of g.items) rest.append(todoRow(td, el));
    }
    if (!rest.childElementCount) rest.innerHTML = `<h2 class="g-lbl">Later today</h2><div class="g-empty">${t ? "Nothing else today" : "Loading…"}</div>`;
    banner(ban);
    requestAnimationFrame(() => { fit(now); fit(rest); });
  }

  now.onclick = () => { if (state.today?.groups.some((g) => g.key === "now" && g.items.length)) go("now"); };   // tap the box: Now card
  const off = onChange(render);
  render();
  return { el, destroy: off };
}
