// GSD Now card: full-screen takeover for the first "now" to-do (design: gsd-designs Hub.html). Only built with VITE_GSD_ENABLED=1.
// v1: Done completes the to-do through the API. Focus 25 min and Later are visual only (they show a note, nothing is changed),
// and the checklist is shown read-only.
import type { Page } from "../main";
import { go } from "../main";
import { onChange, state, hhmm, upcomingEvents, freeUntilNext, duePhrase, complete } from "../gsd";
import { ICON, esc, calColour, topBar, todoRow, fit, banner, toast } from "./gsdui";

export function nowCardPage(): Page {
  const el = document.createElement("div");
  el.className = "gsd";
  el.innerHTML = `<div class="g-main">
    <div class="g-top"></div>
    <div style="display:flex;gap:22px;margin-top:16px;flex:1;min-height:0">
      <section class="g-now g-nowcard" aria-label="Now"></section>
      <div class="g-side">
        <section class="g-card g-also" aria-label="Also at your desk"></section>
        <section class="g-card g-coming" aria-label="Coming up" style="flex:1"></section>
        <button class="g-revbtn glass" hidden></button>
      </div>
    </div>
  </div><div class="g-banner" hidden></div>`;
  const $ = <T extends HTMLElement>(s: string) => el.querySelector(s) as T;
  const top = $(".g-top"), card = $(".g-nowcard"), also = $(".g-also"), coming = $(".g-coming"), rev = $(".g-revbtn"), ban = $(".g-banner");
  let busy = false;

  function render() {
    const nowItems = state.today?.groups.find((g) => g.key === "now")?.items ?? [];
    const free = freeUntilNext();
    topBar(top, () => (free ? `${free.mins} min free before ${free.title}` : ""));
    const x = document.createElement("button");
    x.className = "g-x glass";
    x.setAttribute("aria-label", "Back to To-dos");
    x.innerHTML = ICON.close();
    x.onclick = () => go("todos");
    top.append(x);

    const td = nowItems[0];
    if (!td) {
      card.innerHTML = `<div class="g-nowhead">${ICON.desk(22)}Now</div><h1 class="g-big">${state.loadedAt ? "Nothing for the desk right now" : "Loading…"}</h1>
        <div class="g-btns"><button class="g-btn pri b-back">Back to To-dos</button></div>`;
      (card.querySelector(".b-back") as HTMLElement).onclick = () => go("todos");
    } else {
      const why = td.deadline ? duePhrase(td.deadline) : td.when?.kind === "context" ? "At my desk" : "";
      const steps = (td.checklist ?? []).map((c) => `<div class="g-step${c.done ? " done" : ""}"><i>${c.done ? ICON.tick() : ""}</i><span>${esc(c.title)}</span></div>`).join("");
      card.innerHTML = `<div class="g-nowhead">${ICON.desk(22)}Now</div>
        <h1 class="g-big">${esc(td.title)}</h1>
        ${why ? `<p class="g-why"><span class="g-dot" style="background:${td.deadline ? "#E5484D" : "#0A66D8"}"></span>${esc(why)}</p>` : ""}
        <div class="g-steps">${steps}</div>
        <div class="g-btns"><button class="g-btn pri b-done">Done</button><button class="g-btn glass b-focus">Focus 25 min</button><button class="g-btn glass b-later">Later</button></div>`;
      const done = card.querySelector(".b-done") as HTMLButtonElement;
      done.onclick = async () => {
        if (busy) return;
        busy = true; done.textContent = "Done ✓";
        const ok = await complete(td.id);
        busy = false;
        if (!ok) { done.textContent = "Done"; toast(el, "Could not reach GSD, so it is not ticked. Try again."); }
      };
      (card.querySelector(".b-focus") as HTMLElement).onclick = () => toast(el, "Focus timer is not in this version yet");
      (card.querySelector(".b-later") as HTMLElement).onclick = () => toast(el, "Later is not in this version yet");
    }

    also.hidden = nowItems.length < 2;
    also.innerHTML = `<h2 class="g-lbl">Also at your desk</h2>`;
    for (const o of nowItems.slice(1)) also.append(todoRow(o, el));

    const evs = upcomingEvents();
    coming.innerHTML = `<h2 class="g-lbl">Coming up</h2><div style="margin-top:6px"></div>`;
    const list = coming.lastElementChild as HTMLElement;
    for (const e of evs) {
      const sub = e.location ? `${ICON.pin()}${esc(e.location)}` : e.attendees > 1 ? `${ICON.people()}${e.attendees} people` : "";
      list.insertAdjacentHTML("beforeend", `<div class="g-row g-ev"><span class="g-dot" style="background:${calColour(e.calendar)}"></span>
        <div class="g-txt"><b>${e.all_day ? "All day" : hhmm(new Date(e.start))} ${esc(e.title)}</b>${sub ? `<div class="g-sub"><span>${sub}</span></div>` : ""}</div></div>`);
    }
    if (!evs.length) list.innerHTML = `<div class="g-empty">Nothing else today</div>`;

    const n = state.review.length, meetings = new Set(state.review.map((a) => a.meeting?.title).filter(Boolean));
    rev.hidden = !n;
    rev.innerHTML = `<span class="n">${n}</span><span class="l">To review${meetings.size === 1 ? ` from ${esc([...meetings][0]!)}` : ""}</span>${ICON.chev()}`;
    banner(ban);
    requestAnimationFrame(() => { if (!also.hidden) fit(also); fit(coming); });
  }

  rev.onclick = () => toast(el, "Review the proposed to-dos in the phone app for now");
  const off = onChange(render);
  render();
  return { el, destroy: off };
}
