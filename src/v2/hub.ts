// Desk Thing Hub data shared with the iOS app: live forecast (A3 models, computed on the Mac), daily time at the desk
// since day one, and focus sessions with their scores and the tasks finished in them. Same routes and wording as the app.
import { hubGet, GSD_MOCK } from "../gsd";
import { pace } from "./live";

export interface Forecast {
  available: boolean; stale: boolean; in_block: boolean | null; hazard_15m: number | null;
  block_length: { median_min: number; lo_min: number; hi_min: number } | null; deep_work_minutes_today: number | null; desk_minutes?: number | null; away_minutes?: number | null; computed_at: string | null;
}
export interface DeskDay { date: string; present_minutes: number | null; focused_minutes: number | null; source: string; sessions: number | null }
export interface DeskSession {
  start: string; end: string; minutes: number; focus_score: number | null; components: Record<string, number | null>; missing?: string[];
  tasks_completed: { title: string; completed_at: string; source?: string }[] | null;
}
export interface Meeting { meeting_id: string; title: string; start: string; end: string; url: string }
export const hub = { meetings: [] as Meeting[], forecast: null as Forecast | null, days: [] as DeskDay[], sessions: [] as DeskSession[], at: 0 };
const subs = new Set<() => void>();
export const onHub = (f: () => void) => subs.add(f);

const iso = (d: Date) => d.toISOString();
function mock() {
  const days: DeskDay[] = [];
  for (let i = 34; i >= 0; i--) {
    const d = new Date(Date.now() - i * 864e5), wk = d.getDay() % 6 === 0;
    const p = wk ? 60 + (i * 37) % 120 : 240 + (i * 53) % 260;
    days.push({ date: d.toISOString().slice(0, 10), present_minutes: p, focused_minutes: Math.round(p * (0.45 + ((i * 7) % 30) / 100)), source: "radar", sessions: 3 });
  }
  const t0 = new Date(); t0.setHours(9, 12, 0, 0);
  const s = (h: number, m: number, len: number, score: number, tasks: string[]): DeskSession => {
    const a = new Date(t0); a.setHours(h, m); const b = new Date(+a + len * 60000);
    return { start: iso(a), end: iso(b), minutes: len, focus_score: score, components: {}, tasks_completed: tasks.map((title) => ({ title, completed_at: iso(b) })) };
  };
  hub.days = days;
  hub.sessions = [s(9, 12, 74, 82, ["Wilson intervals for the tap trials"]), s(11, 0, 48, 64, []), s(14, 5, 96, 88, ["Results §4 draft", "Timing table"]), s(16, 30, 35, 51, [])];
  hub.forecast = { available: true, stale: false, in_block: true, hazard_15m: 0.18, block_length: { median_min: 48.8, lo_min: 22.5, hi_min: 101 }, deep_work_minutes_today: 271, computed_at: iso(new Date()) };
}

async function load() {
  if (GSD_MOCK) { mock(); } else {
    const since = new Date(); since.setHours(4, 0, 0, 0); if (since > new Date()) since.setDate(since.getDate() - 1);
    const [f, h, s] = await Promise.allSettled([
      hubGet<Forecast>("/api/forecast"),
      hubGet<{ days: DeskDay[] }>("/api/desk/history"),
      hubGet<{ sessions: DeskSession[] }>(`/api/desk/sessions?from=${encodeURIComponent(since.toISOString())}`),
    ]);
    const d0 = new Date(); d0.setHours(0, 0, 0, 0); const d2 = new Date(+d0 + 2 * 864e5);
    try { hub.meetings = (await hubGet<{ meetings: Meeting[] }>(`/api/meetings?from=${encodeURIComponent(d0.toISOString())}&to=${encodeURIComponent(d2.toISOString())}`)).meetings ?? []; } catch { /* route not deployed yet */ }
    if (f.status === "fulfilled") hub.forecast = f.value;
    if (h.status === "fulfilled") hub.days = h.value.days ?? [];
    if (s.status === "fulfilled") hub.sessions = s.value.sessions ?? [];
  }
  hub.at = Date.now();
  subs.forEach((f) => f());
}
export function startHub() {
  const tick = async () => { try { await load(); } catch (e) { console.warn("hub", e); } setTimeout(tick, pace(60000)); };
  tick();
}
