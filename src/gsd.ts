// Client for the GSD to-do API on the NAS (contract: gsd/docs/api-contract.md), used by the To-dos and Now pages.
//
// Off by default. The pages exist only in a build made with VITE_GSD_ENABLED=1, so the deployed kiosk is unchanged until then.
// To turn them on, create .env.local in the repo root (git-ignored by *.env.local) and rebuild:
//     VITE_GSD_ENABLED=1
//     VITE_GSD_URL=http://nas.local:8787
//     VITE_GSD_TOKEN=<hub scope token from: gsd-token create --name desk-hub --scope hub>
// The token ends up inside the built bundle (dist/ and the Pi binary), so use a hub-scope token only, never an app or agent one.
// In a plain browser (pnpm dev) with no VITE_GSD_URL the pages run on built-in sample data instead.
//
// Live updates: GET /api/events is server-sent events, but EventSource cannot send the bearer header, so this reads the stream
// with fetch and a ReadableStream reader and parses it here. ": hb" comments (every 20 s) only feed the watchdog. After any
// drop it reconnects with backoff, calls GET /api/sync?since=<cursor> and reloads the views.
import { isTauri } from "./api";

export const GSD_ENABLED = import.meta.env.VITE_GSD_ENABLED === "1";
const BASE = (import.meta.env.VITE_GSD_URL || "").replace(/\/+$/, "").replace(/\/api$/, "");
const TOKEN = import.meta.env.VITE_GSD_TOKEN || "";
export const GSD_MOCK = !BASE && !isTauri;

export interface ChecklistItem { id: string; title: string; done: boolean }
export interface When { kind: "none" | "date" | "evening" | "someday" | "context"; date?: string | null; context?: string | null }
export interface Todo {
  id: string; title: string; notes: string; checklist: ChecklistItem[]; tags: string[]; when: When; deadline: string | null;
  status: "open" | "completed" | "cancelled"; order: number;
  priority?: number | null; estimate_min?: number | null; source?: string; source_ref?: string | null; completed_at?: string | null;
}
export interface Desk { state: "present" | "away" | "unknown"; since: string; last_frame_at: string | null; distance_cm: number | null }
export interface Group { key: "now" | "today" | "evening" | "at_desk" | string; title: string; items: Todo[] }
export interface TodayView { view: "today"; date: string; desk: Desk; groups: Group[] }
export interface CalEvent { event_id: string; calendar: string; title: string; start: string; end: string; all_day: boolean; location: string | null; attendees: number }
export interface ActionItem { id: string; meeting: { title: string; start: string; note_url: string; event_id: string | null }; text: string; state: string }

export interface GsdState {
  today: TodayView | null;
  upcoming: Group[];                                     // view=upcoming: one group per day, due within 14 days
  events: CalEvent[];
  review: ActionItem[];
  apiOk: boolean;          // the last request reached the API
  streamUp: boolean;       // the event stream is connected
  downSince: number;       // ms timestamp when the API or the stream was last lost (0 while fine)
  loadedAt: number;        // ms timestamp of the last good load of the Today view
  error: string;
}
export const state: GsdState = { today: null, upcoming: [], events: [], review: [], apiOk: true, streamUp: false, downSince: 0, loadedAt: 0, error: "" };

const subs = new Set<() => void>();
export function onChange(cb: () => void): () => void {
  subs.add(cb);
  start();
  return () => { subs.delete(cb); };
}
const emit = () => subs.forEach((cb) => { try { cb(); } catch (e) { console.error("gsd render", e); } });

/** Banner text when the data on screen may be out of date, or "" when all is well. */
export function staleReason(): string {
  if (GSD_MOCK) return "";
  const t = state.loadedAt ? ` Showing what was loaded at ${hhmm(new Date(state.loadedAt))}.` : "";
  if (!BASE || !TOKEN) return "GSD is not configured: set VITE_GSD_URL and VITE_GSD_TOKEN and rebuild.";
  if (!state.apiOk) return `Can't reach GSD on the NAS.${t}`;
  if (!state.streamUp && state.downSince && Date.now() - state.downSince > 10000) return `Live updates lost, reconnecting.${t}`;
  if (state.today?.desk.state === "unknown") return "Desk sensor is not reporting, so desk to-dos may be in the wrong place.";
  return "";
}

// ---------- HTTP ----------

class HttpError extends Error { constructor(public status: number, msg: string) { super(msg); } }

/** GET any Desk Thing Hub route with the kiosk's token (forecast, desk history, sessions...). */
export const hubGet = <T>(path: string) => req<T>("GET", path);
async function req<T>(method: string, path: string, body?: unknown, ms = 8000): Promise<T> {
  const c = new AbortController();
  const t = setTimeout(() => c.abort(), ms);
  const headers: Record<string, string> = { Authorization: `Bearer ${TOKEN}`, Accept: "application/json" };
  if (method !== "GET") { headers["X-Op-Id"] = uuid(); if (body !== undefined) headers["Content-Type"] = "application/json"; }
  try {
    const r = await fetch(BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: c.signal });
    if (!r.ok) {
      let msg = `HTTP ${r.status}`;
      try { const j = await r.json(); if (j?.error?.message) msg += `: ${j.error.message}`; } catch { /* not JSON */ }
      throw new HttpError(r.status, msg);
    }
    const text = await r.text();
    setApi(true);
    return (text ? JSON.parse(text) : null) as T;
  } catch (e) {
    // an HTTP error means the API answered; only network failures and timeouts mark it unreachable
    if (!(e instanceof HttpError)) setApi(false, String(e));
    throw e;
  } finally { clearTimeout(t); }
}

function setApi(ok: boolean, err = "") {
  if (ok === state.apiOk && !err) return;
  state.apiOk = ok;
  state.error = err;
  if (!ok && !state.downSince) state.downSince = Date.now();
  if (ok && state.streamUp) state.downSince = 0;
  emit();
}

function uuid(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  const b = Array.from({ length: 16 }, () => Math.floor(Math.random() * 256));
  b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
  const h = b.map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

// lists may come bare or wrapped ({"events": [...]}, {"items": [...]}); accept either
function list<T>(x: unknown, ...keys: string[]): T[] {
  if (Array.isArray(x)) return x as T[];
  for (const k of keys) { const v = (x as Record<string, unknown> | null)?.[k]; if (Array.isArray(v)) return v as T[]; }
  return [];
}

// ---------- loading ----------

async function loadToday() {
  if (GSD_MOCK) { state.today = mock.today(); state.loadedAt = Date.now(); return; }
  const [t, u] = await Promise.all([req<TodayView>("GET", "/api/todos?view=today"), req<{ groups: Group[] }>("GET", "/api/todos?view=upcoming").catch(() => null)]);
  state.today = t; if (u) state.upcoming = u.groups ?? [];
  state.loadedAt = Date.now();
}
async function loadEvents() {
  if (GSD_MOCK) { state.events = mock.events; return; }
  const d0 = new Date(); d0.setHours(0, 0, 0, 0);
  const d1 = new Date(d0); d1.setDate(d1.getDate() + 2);          // today and tomorrow (Calendar card)
  const q = `from=${encodeURIComponent(isoLocal(d0))}&to=${encodeURIComponent(isoLocal(d1))}`;
  state.events = list<CalEvent>(await req("GET", `/api/calendar/events?${q}`), "events", "items")
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start));
}
async function loadReview() {
  if (GSD_MOCK) { state.review = mock.review; return; }
  state.review = list<ActionItem>(await req("GET", "/api/action-items?state=proposed"), "action_items", "items")
    .filter((a) => !a.state || a.state === "proposed");
}

let pending: Partial<Record<"today" | "events" | "review", boolean>> = {};
let reloadTimer = 0;
/** Reload some views soon; several calls within 300 ms become one round of requests. */
export function reload(what: ("today" | "events" | "review")[] = ["today", "events", "review"]) {
  for (const w of what) pending[w] = true;
  clearTimeout(reloadTimer);
  reloadTimer = window.setTimeout(async () => {
    const p = pending; pending = {};
    const jobs: Promise<void>[] = [];
    if (p.today) jobs.push(loadToday());
    if (p.events) jobs.push(loadEvents());
    if (p.review) jobs.push(loadReview());
    const res = await Promise.allSettled(jobs);
    for (const r of res) if (r.status === "rejected") console.warn("gsd load", r.reason);
    emit();
  }, 300);
}

/** Tick a to-do. Resolves true when the API accepted it. */
export async function complete(id: string): Promise<boolean> {
  try {
    if (GSD_MOCK) mock.complete(id);
    else await req("POST", `/api/todos/${encodeURIComponent(id)}/complete`);
    reload(["today"]);
    return true;
  } catch (e) {
    console.warn("gsd complete", e);
    return false;
  }
}

/** Make a new to-do (upsert by id). Resolves the id, or null when the API refused or could not be reached. */
export async function createTodo(t: Partial<Todo> & { title: string }): Promise<string | null> {
  const id = t.id ?? uuid();
  const body = { notes: "", checklist: [], tags: [], when: { kind: "date", date: isoLocal(new Date()).slice(0, 10), context: null },
    deadline: null, status: "open", order: 0, source: "api", ...t, id };
  try {
    if (GSD_MOCK) mock.add(body as Todo);
    else await req("POST", "/api/todos", body);
    reload(["today"]);
    return id;
  } catch (e) { console.warn("gsd create", e); return null; }
}

/** Change some fields of a to-do (e.g. move it to this evening). */
export async function patchTodo(id: string, fields: Partial<Todo>): Promise<boolean> {
  try {
    if (GSD_MOCK) mock.patch(id, fields);
    else await req("PATCH", `/api/todos/${encodeURIComponent(id)}`, fields);
    reload(["today"]);
    return true;
  } catch (e) { console.warn("gsd patch", e); return false; }
}

// ---------- event stream ----------

let started = false;
let cursor: string | null = null;
function start() {
  if (started) return;                         // the v2 kiosk always uses GSD (sample data in a browser with no API set)
  started = true;
  reload();
  setInterval(() => reload(), 120000);        // safety net, and rolls Today over at midnight
  setInterval(emit, 20000);                   // clock, "min free", banner timing
  if (GSD_MOCK) { state.streamUp = true; return; }
  if (BASE && TOKEN) stream();
}

async function catchUp() {
  try {
    const q = cursor ? `?since=${encodeURIComponent(cursor)}` : "";
    const r = await req<{ cursor: string; todos?: unknown[] }>("GET", `/api/sync${q}`, undefined, 20000);
    cursor = r?.cursor ?? cursor;
  } catch (e) { console.warn("gsd sync", e); }
  reload();
}

async function stream() {
  let backoff = 2000;
  for (;;) {
    const c = new AbortController();
    let last = Date.now();
    const dog = setInterval(() => { if (Date.now() - last > 50000) c.abort(); }, 5000);   // heartbeats come every 20 s
    try {
      const r = await fetch(BASE + "/api/events", { headers: { Authorization: `Bearer ${TOKEN}`, Accept: "text/event-stream" }, signal: c.signal });
      if (!r.ok || !r.body) throw new Error(`events: HTTP ${r.status}`);
      state.streamUp = true; state.downSince = 0; backoff = 2000;
      setApi(true);
      emit();
      catchUp();
      const rd = r.body.getReader(), dec = new TextDecoder();
      let buf = "", ev = "message", data: string[] = [];
      for (;;) {
        const { value, done } = await rd.read();
        if (done) break;
        last = Date.now();
        buf += dec.decode(value, { stream: true });
        const lines = buf.split(/\r\n|\r|\n/);
        buf = lines.pop() ?? "";
        for (const line of lines) {
          if (line === "") { if (data.length) handle(ev, data.join("\n")); ev = "message"; data = []; continue; }
          if (line.startsWith(":")) continue;                         // ": hb" and other comments
          const i = line.indexOf(":");
          const field = i < 0 ? line : line.slice(0, i);
          let val = i < 0 ? "" : line.slice(i + 1);
          if (val.startsWith(" ")) val = val.slice(1);
          if (field === "event") ev = val; else if (field === "data") data.push(val);
        }
      }
      throw new Error("events: stream closed");
    } catch (e) {
      console.warn("gsd stream", e);
      if (e instanceof TypeError) setApi(false, String(e));      // fetch could not connect at all: the API is unreachable
    } finally { clearInterval(dog); }
    if (state.streamUp || !state.downSince) {
      state.streamUp = false; state.downSince = state.downSince || Date.now(); emit();
      setTimeout(emit, 10500);                                    // the "live updates lost" banner waits 10 s for a quick reconnect
    }
    await new Promise((res) => setTimeout(res, backoff));
    backoff = Math.min(backoff * 2, 30000);
  }
}

function handle(type: string, raw: string) {
  let data: unknown;
  try { data = JSON.parse(raw); } catch { return; }
  if (type === "desk") {
    if (state.today) state.today.desk = data as Desk;
    emit();
    reload(["today"]);                 // the server regroups now / at_desk when the desk changes
  } else if (type === "todo") reload(["today"]);
  else if (type === "action_item") reload(["review"]);
}

// ---------- formatting ----------

const pad = (n: number) => String(n).padStart(2, "0");
export const hhmm = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
export function isoLocal(d: Date): string {
  const off = -d.getTimezoneOffset(), s = off >= 0 ? "+" : "-", a = Math.abs(off);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}${s}${pad(Math.floor(a / 60))}:${pad(a % 60)}`;
}
export const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
export const longDate = (d: Date) => `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;

/** "Due today", "Due Wednesday", "Overdue since 20 Nov", "Due 3 Dec". */
export function duePhrase(deadline: string): string {
  const [y, m, d] = deadline.split("-").map(Number);
  const due = new Date(y, m - 1, d), today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((due.getTime() - today.getTime()) / 86400000);
  const short = `${d} ${MONTHS[m - 1].slice(0, 3)}`;
  if (days < 0) return `Overdue since ${short}`;
  if (days === 0) return "Due today";
  if (days === 1) return "Due tomorrow";
  if (days < 7) return `Due ${DAYS[due.getDay()]}`;
  return `Due ${short}`;
}

/** Today's events that have not ended yet, all-day ones first. */
export function upcomingEvents(): CalEvent[] {
  const now = Date.now();
  const eod = new Date(); eod.setHours(23, 59, 59, 999);
  return state.events.filter((e) => Date.parse(e.end) > now && Date.parse(e.start) <= +eod).sort((a, b) => Number(b.all_day) - Number(a.all_day) || Date.parse(a.start) - Date.parse(b.start));
}

/** Free time before the next timed event today, for example "40 min free before Design review". */
export function freeUntilNext(): { mins: number; title: string } | null {
  const now = Date.now();
  const next = state.events.find((e) => !e.all_day && Date.parse(e.start) > now);
  if (!next) return null;
  return { mins: Math.round((Date.parse(next.start) - now) / 60000), title: next.title };
}

// ---------- sample data for browser development (no API configured) ----------

const mock = (() => {
  const at = (h: number, m = 0) => { const d = new Date(); d.setHours(h, m, 0, 0); return isoLocal(d); };
  const todayStr = isoLocal(new Date()).slice(0, 10);
  const later = (days: number) => { const d = new Date(); d.setDate(d.getDate() + days); return isoLocal(d).slice(0, 10); };
  const td = (id: string, title: string, when: When, extra: Partial<Todo> = {}): Todo =>
    ({ id, title, notes: "", checklist: [], tags: [], when, deadline: null, status: "open", order: 0, ...extra });
  let todos: [string, Todo][] = [
    ["now", td("t1", "Draft slides for design review", { kind: "context", context: "at_desk" }, { checklist: [
      { id: "c1", title: "Outline", done: true }, { id: "c2", title: "Screens from Figma", done: false }, { id: "c3", title: "Open questions slide", done: false }] })],
    ["now", td("t2", "Reply to Sam about the budget", { kind: "context", context: "at_desk" })],
    ["today", td("t3", "Book train to Bristol", { kind: "date", date: todayStr })],
    ["today", td("t4", "Pay the electricity bill", { kind: "date", date: todayStr }, { deadline: later(2) })],
    ["today", td("t5", "Send notes to the team", { kind: "date", date: todayStr })],
    ["evening", td("t6", "Water the plants", { kind: "evening", date: todayStr })],
  ];
  const titles: Record<string, string> = { now: "Now, at your desk", today: "Today", evening: "This evening", at_desk: "When you're at your desk" };
  const h = new Date().getHours();
  return {
    today(): TodayView {
      const groups: Group[] = [];
      for (const key of ["now", "today", "evening", "at_desk"]) {
        const items = todos.filter(([k]) => k === key).map(([, t]) => t);
        if (items.length) groups.push({ key, title: titles[key], items });
      }
      return { view: "today", date: todayStr, desk: { state: "present", since: isoLocal(new Date(Date.now() - 52 * 60000)), last_frame_at: null, distance_cm: 72 }, groups };
    },
    complete(id: string) { todos = todos.filter(([, t]) => t.id !== id); },
    add(t: Todo) { todos.splice(todos.findIndex(([k]) => k === "today"), 0, ["today", t]); },
    patch(id: string, f: Partial<Todo>) { todos = todos.map(([k, t]) => t.id === id ? [f.when?.kind === "evening" ? "evening" : k, { ...t, ...f }] : [k, t]); },
    events: [
      { event_id: "e1", calendar: "Work", title: "Design review", start: at(Math.min(h + 1, 22)), end: at(Math.min(h + 2, 23)), all_day: false, location: "Room 4", attendees: 5 },
      { event_id: "e2", calendar: "Personal", title: "1:1 with Sam", start: at(Math.min(h + 3, 22), 30), end: at(Math.min(h + 3, 22), 59), all_day: false, location: null, attendees: 2 },
    ] as CalEvent[],
    review: [1, 2, 3].map((i) => ({ id: `a${i}`, meeting: { title: "Design sync", start: at(9), note_url: "", event_id: null }, text: `Action ${i}`, state: "proposed" })) as ActionItem[],
  };
})();
