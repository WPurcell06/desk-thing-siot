// The five home views. Each is one big card; on the home row the dial moves between them. Press opens a view, then the
// dial moves a white focus ring inside it and press acts on what is focused. Hold (in the shell) goes back.
import { state as gsd, duePhrase, upcomingEvents, hhmm, complete, patchTodo, Todo, isoLocal, MONTHS } from "../gsd";
import { radioCall, isTauri } from "../api";
import { esc, calColour } from "./util";
import { live, mins } from "./live";
import { hub, DeskSession } from "./hub";

export interface Ctx {
  flash(text: string, colour?: string): void;     // short message in the capsule
  focus(title: string, minutes: number): void;    // start a focus timer (capsule live activity)
  close(): void;                                  // leave the open view (back to the home row)
  newIds: Map<string, number>;                     // to-do ids added from post-its -> time added (NEW badge)
}
export interface View {
  id: string; label: string; colour: string; el: HTMLElement;
  render(open: boolean): void;
  turn?(n: number): void; press?(): void; enter?(): void;
}

const card = (id: string) => { const el = document.createElement("section"); el.className = "k-card"; el.dataset.view = id; return el; };
const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));
const ago = (ms: number) => { const m = mins(ms); return m < 1 ? "just now" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };

/** To-dos in the order the Today view gives them, Now first. */
export function todayTodos(): Todo[] {
  const order = ["now", "today", "at_desk", "evening"];
  const g = [...(gsd.today?.groups ?? [])].sort((a, b) => (order.indexOf(a.key) + 9) % 9 - (order.indexOf(b.key) + 9) % 9);
  const seen = new Set<string>();
  return g.flatMap((x) => x.items).filter((t) => t.status === "open" && !seen.has(t.id) && seen.add(t.id));
}
/** Open to-dos due in the next 14 days (after today), soonest first, each with its day label. */
export function upcomingTodos(): (Todo & { dayLabel: string })[] {
  const seen = new Set(todayTodos().map((t) => t.id)), tom = isoLocal(new Date(Date.now() + 864e5)).slice(0, 10);
  return gsd.upcoming.flatMap((g) => g.items.filter((t) => t.status === "open" && !seen.has(t.id) && seen.add(t.id))
    .map((t) => ({ ...t, dayLabel: g.key === tom ? "Tomorrow" : (g.title ?? g.key).split(" ").slice(0, 3).join(" ") })));
}
// The Now task, same rule as the app: the one you picked on the kiosk (kept until done), else highest priority, then
// soonest due, among tasks that fit the forecast's longest likely block (block_length.hi_min). Canvas deadlines are read-only.
let pinned = localStorage.getItem("dt.now") ?? "";
const dueAt = (t: Todo) => (t.deadline ? Date.parse(t.deadline.length <= 10 ? t.deadline + "T23:59" : t.deadline) : Infinity);
export const readOnly = (t: Todo) => (t.source_ref ?? "").startsWith("canvas:");
function rankedTodos(): Todo[] {
  const hi = hub.forecast?.block_length?.hi_min ?? Infinity;
  const fits = (t: Todo) => !t.estimate_min || t.estimate_min <= hi;
  const soon = upcomingTodos().filter((t) => dueAt(t) - Date.now() < 48 * 3600e3);       // due in the next 48 h counts too
  return [...todayTodos(), ...soon].filter((t) => !readOnly(t))
    .sort((a, b) => Number(fits(b)) - Number(fits(a)) || (b.priority ?? 0) - (a.priority ?? 0) || dueAt(a) - dueAt(b));
}
const nowTodo = (): Todo | null => [...todayTodos(), ...upcomingTodos()].find((t) => t.id === pinned) ?? rankedTodos()[0] ?? null;
/** Up to two other tasks you could switch to from the Now card. */
const alternatives = (cur: Todo | null): Todo[] => rankedTodos().filter((t) => t.id !== cur?.id).slice(0, 2);

// ---------------------------------------------------------------- Now
export function nowView(ctx: Ctx): View {
  const el = card("now");
  let f = 0, busy = false;
  const ACTS = ["Done", "Focus 25", "Later"];
  const n = () => ACTS.length + alternatives(nowTodo()).length;
  const v: View = {
    id: "now", label: "Now", colour: "var(--k-blue)", el,
    enter() { f = 0; },
    render(open) {
      const td = nowTodo();
      if (!td) {
        const ev = upcomingEvents().find((e) => !e.all_day);
        const dl = [...todayTodos(), ...upcomingTodos()].filter((t) => t.deadline).sort((a, b) => dueAt(a) - dueAt(b))[0];
        el.innerHTML = `<div class="k-head" style="color:var(--k-blue)">Now</div><h1 class="k-big">${gsd.loadedAt ? "Nothing for the desk right now" : "Loading your day…"}</h1>
          <div class="k-note">${ev ? `Next: ${esc(ev.title)}${new Date(ev.start).toDateString() === new Date().toDateString() ? "" : " tomorrow"} at ${hhmm(new Date(ev.start))}` : "Write a post-it and double-tap the desk to add one."}</div>
          ${dl ? `<div class="k-next"><span>Next deadline</span><b>${esc(dl.title)}</b><i>${esc(duePhrase(dl.deadline!))}${readOnly(dl) ? " · Canvas" : ""}</i></div>` : ""}`;
        return;
      }
      const due = td.deadline ? duePhrase(td.deadline) : "";
      const block = live.present ? Date.now() - live.since : 0, frac = clamp(block / (45 * 60000), 0.02, 1);
      const alts = alternatives(td);
      const steps = td.checklist.slice(0, 3).map((c) => `<div class="k-step${c.done ? " done" : ""}"><i></i>${esc(c.title)}</div>`).join("");
      el.innerHTML = `<div class="k-head" style="color:var(--k-blue)">Now<i>${td.tags.includes("post-it") ? "from a post-it" : "from Desk Thing"}</i></div>
        <h1 class="k-big">${esc(td.title)}</h1>
        <div class="k-meta">${td.estimate_min ? `<span>${td.estimate_min} min</span>` : ""}${due ? `<span class="k-due${due.startsWith("Due ") && !/today|tomorrow|Overdue/.test(due) ? " calm" : ""}">${esc(due)}</span>` : ""}${td.priority && td.priority >= 2 ? `<span class="hi">${td.priority >= 3 ? "Urgent" : "High priority"}</span>` : td.priority === 1 ? `<span>Low priority</span>` : ""}</div>
        <div class="k-steps">${steps}</div>
        <div class="k-prog"><div class="rail"><b style="width:${frac * 100}%"></b></div>
          <div class="lbls"><span>${live.present ? `Started ${hhmm(new Date(live.since))}` : "Not at the desk"}</span><span>${live.present ? `${ago(block)} into this block` : ""}</span></div></div>
        <div class="k-acts">${open ? ACTS.map((a, i) => `<span class="k-btn${i === 0 ? " pri" : ""}${i === f ? " k-foc" : ""}" data-i="${i}">${a}</span>`).join("")
          : `<span class="k-hint">Press to open <span>· Done · Focus 25 · Later${alts.length ? " · or switch" : ""}</span></span>`}</div>
        ${alts.length ? `<div class="k-alts"><span>Or work on</span>${alts.map((t, k) => `<span class="k-alt${open && f === ACTS.length + k ? " k-foc" : ""}" data-i="${ACTS.length + k}">${esc(t.title)}</span>`).join("")}</div>` : ""}`;
      el.querySelectorAll<HTMLElement>("[data-i]").forEach((b) => (b.onclick = () => { f = +b.dataset.i!; v.press!(); }));
    },
    turn(d) { f = clamp(f + d, 0, n() - 1); v.render(true); },
    async press() {
      const td = nowTodo(); if (!td || busy) return;
      if (f >= ACTS.length) {                                   // switch the Now task to one of the alternatives
        const alt = alternatives(td)[f - ACTS.length]; if (!alt) return;
        pinned = alt.id; localStorage.setItem("dt.now", pinned);
        f = 0; ctx.flash(`Now: ${alt.title.length > 28 ? alt.title.slice(0, 27) + "…" : alt.title}`); v.render(true);
        return;
      }
      busy = true;
      try {
        if (f === 0) { ctx.flash("Done ✓"); ctx.close(); if (!(await complete(td.id))) ctx.flash("Couldn't reach the Hub", "#ff6961"); }
        if (f === 1) { ctx.focus(td.title, 25); ctx.close(); }
        if (f === 2) {
          ctx.close();
          const ok = await patchTodo(td.id, { when: { kind: "evening", date: isoLocal(new Date()).slice(0, 10), context: null } });
          ctx.flash(ok ? "Moved to this evening" : "Couldn't reach the Hub", ok ? undefined : "#ff6961");
        }
      } finally { busy = false; }
    },
  };
  return v;
}

// ---------------------------------------------------------------- Body
export function bodyView(): View {
  const el = card("body");
  const wave = (bpm: number | null) => {
    const cycles = bpm ? clamp(bpm / 2.5, 3, 9) : 6, w = 800, h = 90, pts: string[] = [];
    for (let x = 0; x <= w; x += 8) pts.push(`${x},${(h / 2 - (bpm ? 34 : 4) * Math.sin((x / w) * cycles * 2 * Math.PI)).toFixed(1)}`);
    return `<svg class="k-wave" viewBox="0 0 ${w} ${h}"><polyline points="${pts.join(" ")}" fill="none" stroke="${bpm ? "#64d2ff" : "#3a3a3c"}" stroke-width="3" stroke-linecap="round"/></svg>`;
  };
  return {
    id: "body", label: "Body", colour: "var(--k-cyan)", el,
    render() {
      const b = live.breath, age = b == null ? 0 : mins(Date.now() - live.breathAt);
      const note = b == null ? (live.present ? "Sit still for a minute and the radar measures your breathing." : "Measured by the radar while you sit at the desk.")
        : `${b < 12 ? "Slow and steady." : b > 20 ? "Quick. Maybe stand up and stretch for a minute." : "Steady."} ${age < 1 ? "Measured just now." : `Measured ${age} min ago.`}`;
      el.innerHTML = `<div class="k-head" style="color:var(--k-cyan)">Body<i>radar · live while you sit still</i></div>
        <div class="k-bnum">${b == null ? `<b class="wait">${live.present ? "Measuring…" : "Away"}</b>` : `<b>${b.toFixed(1)}</b><span>breaths / min</span>`}</div>${wave(b)}
        <div class="k-note">${note}</div>
        <div class="k-stats">
          <div><b>${live.hr != null ? Math.round(live.hr) : "–"}</b><span>heart rate · Whoop</span></div>
          <div><b>${live.dist != null ? `${live.dist} cm` : "–"}</b><span>from the radar</span></div>
          <div><b>${live.present ? ago(Date.now() - live.since) : "–"}</b><span>at the desk</span></div></div>`;
    },
  };
}

// ---------------------------------------------------------------- To-dos
export function todosView(ctx: Ctx): View {
  const el = card("todos");
  let f = 0, open = false;
  const ticked = new Set<string>();
  const v: View = {
    id: "todos", label: "To-dos", colour: "var(--k-orange)", el,
    enter() { f = 0; },
    render(o) {
      open = o;
      const base = todayTodos(), up = upcomingTodos(), all: (Todo & { dayLabel?: string })[] = [...base.filter((t) => ctx.newIds.has(t.id)), ...base.filter((t) => !ctx.newIds.has(t.id)), ...up], fresh = [...ctx.newIds.keys()].filter((id) => all.some((t) => t.id === id)).length;
      for (const [id, t] of ctx.newIds) if (Date.now() - t > 10 * 60000) ctx.newIds.delete(id);
      f = clamp(f, 0, Math.max(0, all.length - 1));
      const first = open ? clamp(f - 2, 0, Math.max(0, all.length - 5)) : 0;
      const rows = all.slice(first, first + 5).map((t, k) => {
        const i = first + k, isNew = ctx.newIds.has(t.id), pi = t.tags.includes("post-it");
        const sub = [t.dayLabel ? `${t.dayLabel}` : "", readOnly(t) ? "Canvas" : "", t.priority && t.priority >= 2 ? (t.priority >= 3 ? "Urgent" : "High priority") : "", t.estimate_min ? `~${t.estimate_min} min` : "", pi ? "Post-it" : "", t.deadline && !t.dayLabel ? duePhrase(t.deadline) : "", t.when.kind === "evening" ? "This evening" : ""].filter(Boolean).join(" · ") || (t.when.kind === "context" ? "At your desk" : "Today");
        return `<div class="k-row${open && i === f ? " k-foc" : ""}${isNew && !(open && i === f) ? " new" : ""}${ticked.has(t.id) ? " ticked" : ""}" data-i="${i}">
          <i class="c"></i><div class="t"><b>${esc(t.title)}</b><span class="${pi ? "pi" : ""}">${esc(sub)}</span></div>${isNew ? `<span class="k-badge">NEW</span>` : ""}</div>`;
      }).join("");
      el.innerHTML = `<div class="k-head" style="color:var(--k-orange)">To-dos<i>${all.length ? `${base.length} today${up.length ? ` · ${up.length} upcoming` : ""}` : ""}${fresh ? ` · ${fresh} new from post-its` : ""}</i></div>
        <div class="k-list">${rows || `<div class="k-empty">${gsd.loadedAt ? "All clear for the next two weeks." : "Loading…"}</div>`}</div>
        <div class="k-small" style="margin-top:12px">${open ? "Press = tick · Hold = back" : "Press to open, then turn to pick and press to tick"}</div>`;
      el.querySelectorAll<HTMLElement>(".k-row").forEach((r) => (r.onclick = () => { if (!open) return; f = +r.dataset.i!; v.press!(); }));
    },
    turn(n) { f += n; v.render(true); },
    async press() {
      const base = todayTodos(), t = [...base.filter((x) => ctx.newIds.has(x.id)), ...base.filter((x) => !ctx.newIds.has(x.id)), ...upcomingTodos()][f];
      if (!t || ticked.has(t.id)) return;
      if (readOnly(t)) { ctx.flash("Canvas deadline · tick it off in Canvas"); return; }
      ticked.add(t.id); v.render(true);
      const ok = await complete(t.id);
      setTimeout(() => { ticked.delete(t.id); v.render(open); }, 900);
      if (!ok) ctx.flash("Couldn't reach the Hub", "#ff6961");
    },
  };
  return v;
}

// ---------------------------------------------------------------- Coming up
export function comingView(): View {
  const el = card("coming");
  let f = 0;
  const v: View = {
    id: "coming", label: "Calendar", colour: "var(--k-red)", el,
    enter() { f = 0; },
    render(open) {
      // Today's and tomorrow's events (macOS Calendar, pushed to the Hub by the Mac), plus tasks due in that window.
      const now = new Date(), t0 = new Date(now); t0.setHours(0, 0, 0, 0);
      const end = new Date(t0); end.setDate(end.getDate() + 2);
      type Item = { day: number; at: number; when: string; title: string; sub: string; colour: string };
      const items: Item[] = gsd.events.filter((e) => Date.parse(e.end) > +now && Date.parse(e.start) < +end).map((e) => {
        const s = new Date(e.start);
        const notes = !e.all_day && hub.meetings.some((m) => Date.parse(m.start) < Date.parse(e.end) && Date.parse(m.end) > +s);   // Granola notes overlap
        const sub = e.location ?? (e.attendees > 1 ? `${e.attendees} people` : e.calendar);
        return { day: s < t0 ? 0 : Math.floor((+s - +t0) / 864e5), at: e.all_day ? 0 : +s, when: e.all_day ? "All day" : hhmm(s), title: e.title,
          sub: notes ? `${sub} · Meeting notes` : sub, colour: calColour(e.calendar) };
      });
      for (const t of [...todayTodos(), ...upcomingTodos()]) if (t.deadline) {
        const d = new Date(t.deadline.length <= 10 ? t.deadline + "T23:59" : t.deadline);
        if (d < end) items.push({ day: Math.max(0, Math.floor((+d - +t0) / 864e5)), at: +d, when: t.deadline.length <= 10 ? "Due" : hhmm(d), title: t.title, sub: "Task deadline", colour: "var(--k-orange)" });
      }
      items.sort((a, b) => a.day - b.day || a.at - b.at);
      f = clamp(f, 0, Math.max(0, items.length - 1));
      const first = open ? clamp(f - 2, 0, Math.max(0, items.length - 5)) : 0;
      let lastDay = -1;
      const rows = items.slice(first, first + 5).map((e, k) => {
        const hdr = e.day !== lastDay ? `<div class="k-day">${e.day === 0 ? "Today" : "Tomorrow"}</div>` : ""; lastDay = e.day;
        return hdr + `<div class="k-row k-ev${open && first + k === f ? " k-foc" : ""}"><span class="when">${e.when}</span><i class="bar" style="background:${e.colour}"></i>
          <div class="t"><b>${esc(e.title)}</b><span>${esc(e.sub)}</span></div></div>`;
      }).join("");
      el.innerHTML = `<div class="k-head" style="color:var(--k-red)">Calendar<i>today and tomorrow</i></div><div class="k-list">${rows || `<div class="k-empty">Nothing on today or tomorrow.</div>`}</div>`;
    },
    turn(n) { f += n; v.render(true); },
  };
  return v;
}

// ---------------------------------------------------------------- Lamp (radio straight from the Pi: no arming step for the user)
const B_FRONT_BACK = 0xc5, OFF = [0x43, 0x3a], ON_BOTH = 0xc3;
let armed = false;
export async function lampSend(bytes: number[]) {
  if (!armed && isTauri) { await radioCall("radio_arm", { on: true }); armed = true; }
  await radioCall("radio_send", { payload: bytes });
}
export const lamp = { frac: 0.7, on: true, touched: 0 };
export function syncLamp() {
  const r = live.snap?.radio; if (!r?.lamp.known || Date.now() - lamp.touched < 4000) return;
  if (r.lamp.brightness != null) lamp.frac = clamp((r.lamp.brightness - r.b_min) / (r.b_max - r.b_min), 0, 1);
  if (r.lamp.on != null) lamp.on = r.lamp.on;
}
let lampT = 0;
export function lampBrightness(delta: number) {
  lamp.frac = clamp(lamp.frac + delta, 0, 1); lamp.on = true; lamp.touched = Date.now();
  clearTimeout(lampT);
  lampT = window.setTimeout(() => {                                       // a fast spin becomes one frame
    const r = live.snap?.radio, lo = r?.b_min ?? 0x4c, hi = r?.b_max ?? 0xfe;
    lampSend([B_FRONT_BACK, Math.round(lo + lamp.frac * (hi - lo))]).catch((e) => console.warn("lamp", e));
  }, 120);
}
export function lampToggle() {
  lamp.on = !lamp.on; lamp.touched = Date.now();
  const c = live.snap?.radio.lamp.colour ?? 0x24;
  lampSend(lamp.on ? [ON_BOTH, c] : OFF).catch((e) => console.warn("lamp", e));
}
export function lampView(): View {
  const el = card("lamp");
  const v: View = {
    id: "lamp", label: "Lamp", colour: "var(--k-amber)", el,
    render(open) {
      syncLamp();
      const p = Math.round(lamp.frac * 100), a = lamp.on ? lamp.frac : 0, R = 130, C = 2 * Math.PI * R * 0.75;
      el.innerHTML = `<div class="k-head" style="color:var(--k-amber)">Lamp<i>${live.snap?.radio.lamp.known ? `answered ${Math.round(live.snap.radio.lamp.age_s)} s ago` : "front + back"}</i></div>
        <div class="k-lamp"><svg viewBox="0 0 300 300"><g transform="rotate(135 150 150)">
          <circle cx="150" cy="150" r="${R}" fill="none" stroke="#2c2c2e" stroke-width="22" stroke-linecap="round" stroke-dasharray="${C} 999"/>
          <circle cx="150" cy="150" r="${R}" fill="none" stroke="#ffd60a" stroke-width="22" stroke-linecap="round" stroke-dasharray="${C * a} 999" style="transition:stroke-dasharray .2s"/></g></svg>
          <div class="v"><b>${lamp.on ? `${p}%` : "Off"}</b><span>${open ? "Turn = brightness · Press = on/off · Hold = back" : "Press, then turn the dial to dim"}</span></div></div>`;
      el.onclick = () => { if (open) v.press!(); };
    },
    turn(n) { lampBrightness(n * 0.04); v.render(true); },
    press() { lampToggle(); v.render(true); },
  };
  return v;
}

// ---------------------------------------------------------------- Focus (live forecast + today's sessions, as in the app)
const hm = (m: number) => (m < 60 ? `${Math.round(m)} min` : `${Math.floor(m / 60)} h ${String(Math.round(m % 60)).padStart(2, "0")}`);
const scoreCol = (s: number | null) => (s == null ? "var(--k-dim)" : s >= 70 ? "var(--k-green)" : s >= 50 ? "var(--k-amber)" : "var(--k-red)");
const ring = (sc: number | null) => { const c = 2 * Math.PI * 22, v = sc == null ? 0 : sc / 100;
  return `<svg class="k-ring" viewBox="0 0 56 56"><circle cx="28" cy="28" r="22" stroke="#ffffff1a"/><circle cx="28" cy="28" r="22" stroke="${scoreCol(sc)}" stroke-dasharray="${c * v} ${c}" transform="rotate(-90 28 28)"/><text x="28" y="34" text-anchor="middle">${sc == null ? "–" : Math.round(sc)}</text></svg>`; };
function sessionRow(s: DeskSession, foc: boolean) {
  const a = new Date(s.start), b = new Date(s.end), t = s.tasks_completed ?? [];
  return `<div class="k-row k-sess${foc ? " k-foc" : ""}"><span class="when">${hhmm(a)}–${hhmm(b)}</span>
    <div class="t"><b>${hm(s.minutes)} · ${s.tasks_completed == null ? "no task data" : `${t.length} task${t.length === 1 ? "" : "s"} done`}${s.missing?.length ? ` · ${s.missing!.length} part missing` : ""}</b><span>${t.length ? esc(t.map((x) => x.title).join(" · ")) : s.tasks_completed == null ? "No task data for this session" : "No tasks finished"}</span></div>
    ${ring(s.focus_score)}</div>`;
}
export function focusView(): View {
  const el = card("focus");
  let f = 0;
  const v: View = {
    id: "focus", label: "Focus", colour: "var(--k-green)", el,
    enter() { f = 0; },
    render(open) {
      const fc = hub.forecast, ss = [...hub.sessions].reverse();
      const upd = fc?.computed_at ? mins(Date.now() - Date.parse(fc.computed_at)) : null;
      const head = `<div class="k-head" style="color:var(--k-green)">Focus<i>${fc?.available ? `forecast · ${upd! < 1 ? "just now" : `${upd} min ago`}${fc.stale ? " · stale" : ""}` : ""}</i></div>`;
      if (open) {
        f = clamp(f, 0, Math.max(0, ss.length - 1));
        const first = clamp(f - 2, 0, Math.max(0, ss.length - 5));
        el.innerHTML = head + `<div class="k-small" style="margin:-6px 0 10px">Today's sessions · focus score 0–100</div><div class="k-list">${ss.slice(first, first + 5).map((s, k) => sessionRow(s, first + k === f)).join("") || `<div class="k-empty">No sessions yet today.</div>`}</div>`;
        return;
      }
      if (!fc?.available) { el.innerHTML = head + `<h1 class="k-big">Forecast warming up</h1><div class="k-note">It appears once the Mac has a few minutes of today's activity.</div>`; return; }
      const inBlock = !!fc.in_block && live.present, bl = fc.block_length, scored = hub.sessions.filter((s) => s.focus_score != null);
      const avg = scored.length ? Math.round(scored.reduce((a, s) => a + s.focus_score!, 0) / scored.length) : null;
      el.innerHTML = head + `<h1 class="k-big">${inBlock ? "You're in a focus block" : live.present ? "Between blocks" : "Away from the desk"}</h1>
        <div class="k-note">${bl ? `${inBlock ? "This block" : "Next block"} likely <b>${Math.round(bl.median_min)} min</b> (${Math.round(bl.lo_min)}–${Math.round(bl.hi_min)}).` : ""}
        ${fc.hazard_15m != null ? ` ${Math.round(fc.hazard_15m * 100)}% chance ${inBlock ? "it ends" : "a focus block starts"} in the next 15 min.` : ""}</div>
        ${bl ? `<div class="k-range"><i style="left:${(bl.lo_min / 120) * 100}%;width:${((Math.min(bl.hi_min, 120) - bl.lo_min) / 120) * 100}%"></i><b style="left:${(Math.min(bl.median_min, 120) / 120) * 100}%"></b><span>0</span><span>1 h</span><span>2 h</span></div>` : ""}
        <div class="k-stats">
          <div><b>${fc.deep_work_minutes_today != null ? hm(fc.deep_work_minutes_today) : "–"}</b><span>deep work today</span>${fc.desk_minutes != null && fc.away_minutes != null ? `<span class="split">at desk ${hm(fc.desk_minutes)} · elsewhere ${hm(fc.away_minutes)}</span>` : ""}</div>
          <div><b>${hub.sessions.length}</b><span>sessions today</span></div>
          <div><b style="color:${scoreCol(avg)}">${avg ?? "–"}</b><span>average focus score</span></div></div>
        <div class="k-small" style="margin-top:14px">Press to see today's sessions</div>`;
    },
    turn(n) { f += n; v.render(true); },
  };
  return v;
}

// ---------------------------------------------------------------- Desk time (radar presence, back to day one)
export function deskView(): View {
  const el = card("desk");
  return {
    id: "desk", label: "Desk time", colour: "var(--k-blue)", el,
    render() {
      // Same chart as the app's Insights: at desk (light) with focused inside (dark), 7-day average line, grey = no data.
      const days = hub.days.filter((d) => d.source === "radar" && d.present_minutes != null);
      const byDate = new Map(hub.days.map((d) => [d.date, d]));
      const N = 35, W = 800, H = 200, bw = W / N, cal: { date: string; d?: typeof hub.days[0] }[] = [];
      for (let i = N - 1; i >= 0; i--) { const dt = new Date(Date.now() - i * 864e5); const k = isoLocal(dt).slice(0, 10); cal.push({ date: k, d: byDate.get(k) }); }
      const ok = (x?: typeof hub.days[0]) => x && x.source === "radar" && x.present_minutes != null;
      const max = Math.max(360, ...cal.filter((c) => ok(c.d)).map((c) => c.d!.present_minutes!));
      const y = (m: number) => H - (m / max) * H;
      const bars = cal.map((c, i) => {
        const x = i * bw + 2, w = Math.max(2, bw - 4);
        if (!ok(c.d)) return c.d ? `<rect x="${x}" y="${H - 6}" width="${w}" height="6" rx="2" fill="#3a3a3c"/>` : "";
        const p = c.d!.present_minutes!, fm = Math.min(c.d!.focused_minutes ?? 0, p);
        return `<rect x="${x}" y="${y(p)}" width="${w}" height="${H - y(p)}" rx="3" fill="#0a84ff55"/>` + (fm ? `<rect x="${x}" y="${y(fm)}" width="${w}" height="${H - y(fm)}" rx="3" fill="#0a84ff"/>` : "");
      }).join("");
      const avgPts = cal.map((c, i) => {
        const win = cal.slice(Math.max(0, i - 6), i + 1).filter((z) => ok(z.d));
        return win.length >= 3 ? `${(i + 0.5) * bw},${y(win.reduce((a, z) => a + z.d!.present_minutes!, 0) / win.length).toFixed(1)}` : null;
      }).filter(Boolean).join(" ");
      const grid = [0, 5, 10].filter((h) => h * 60 <= max).map((h) => `<line x1="0" x2="${W}" y1="${y(h * 60)}" y2="${y(h * 60)}" stroke="#ffffff14"/><text x="${W - 2}" y="${y(h * 60) - 4}" text-anchor="end" fill="#8e8e93" font-size="13">${h} h</text>`).join("");
      const lbls = cal.map((c, i) => (i % 7 === 0 ? `<text x="${i * bw + 2}" y="${H + 20}" fill="#8e8e93" font-size="13">${+c.date.slice(8)} ${MONTHS[+c.date.slice(5, 7) - 1].slice(0, 3)}</text>` : "")).join("");
      const today = days[days.length - 1], wk = days.slice(-7), avg = wk.length ? wk.reduce((a, d) => a + d.present_minutes!, 0) / wk.length : 0;
      const total = days.reduce((a, d) => a + d.present_minutes!, 0);
      el.innerHTML = `<div class="k-head" style="color:var(--k-blue)">Time at desk<i>${days.length ? `avg ${hm(avg)} a day` : ""}</i></div>
        ${days.length ? `<svg class="k-chart" viewBox="0 0 ${W} ${H + 26}">${grid}${bars}${avgPts ? `<polyline points="${avgPts}" fill="none" stroke="#fff" stroke-width="2.5" stroke-linejoin="round"/>` : ""}${lbls}</svg>
        <div class="k-legend"><span><i style="background:#0a84ff55"></i>at desk</span><span><i style="background:#0a84ff"></i>focused</span><span><i style="background:#fff;height:3px;vertical-align:3px"></i>7-day avg</span><span><i style="background:#3a3a3c"></i>no data</span></div>
        <div class="k-stats">
          <div><b>${today && today.date === isoLocal(new Date()).slice(0, 10) ? hm(today.present_minutes!) : "–"}</b><span>today</span></div>
          <div><b>${Math.round(total / 60)} h</b><span>in ${days.length} days</span></div>
          <div><b>${hm(days.reduce((a, d) => a + (d.focused_minutes ?? 0), 0) / Math.max(1, days.length))}</b><span>focused a day</span></div></div>`
        : `<h1 class="k-big">${hub.at ? "No history yet" : "Loading…"}</h1><div class="k-note">Time at the desk appears here once the Mac has sent it to the Hub.</div>`}`;
    },
  };
}
