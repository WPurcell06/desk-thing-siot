// Client for the recorder's local data service (hub/recorder_api.py), with a mock for browser development.
// The kiosk never opens the sensors for this page: the recorder owns them and the kiosk only reads.
import { isTauri } from "./api";

export interface VarInfo { name: string; group: "radar" | "gates" | "light" | "lamp" | "system"; label: string; unit: string }
export interface SeriesResult { end: number; step: number; n: number; series: Record<string, (number | null)[]> }
export interface RecStatus {
  run_id?: string; recording?: boolean; uptime_s?: number; condition?: string; radar_gap?: boolean; mqtt_host?: string | null;
  counters?: Record<string, number>; rates?: Record<string, number>;
  throttled?: { hex: string; under_voltage_now: boolean; throttled_now: boolean; under_voltage_seen: boolean } | null;
  last?: Record<string, { t: number; v: number }>;
}

const params = new URLSearchParams(location.search);
const BASE = params.get("api") || "http://127.0.0.1:8765";
export const RECORDER_BASE = BASE;   // the recorder also serves the camera (POST /api/cam/snap etc.)
export const forceMock = params.get("mock") === "1";
export let usingMock = !isTauri && !params.has("api");      // in a plain browser the default is mock data; ?api=http://pi:8765 uses a real recorder

async function get<T>(path: string, ms = 1500): Promise<T> {
  const c = new AbortController();
  const t = setTimeout(() => c.abort(), ms);
  try {
    const r = await fetch(BASE + path, { signal: c.signal });
    if (!r.ok) throw new Error(String(r.status));
    return await r.json() as T;
  } finally { clearTimeout(t); }
}

export const GROUPS: { id: VarInfo["group"]; label: string }[] = [
  { id: "radar", label: "Radar" }, { id: "gates", label: "Gates" }, { id: "light", label: "Light" }, { id: "lamp", label: "Lamp" }, { id: "system", label: "System" },
];

const MOCK_VARS: VarInfo[] = [
  ["presence", "radar", "Presence", "0/1"], ["state_code", "radar", "State code", "code"],
  ["dist_cm", "radar", "Distance", "cm"], ["energy_move", "radar", "Moving energy", ""], ["energy_still", "radar", "Still energy", ""],
  ["dist_move_cm", "radar", "Moving distance", "cm"], ["dist_still_cm", "radar", "Still distance", "cm"],
  ["lux", "light", "Illuminance", "lux"], ["lamp_on", "lamp", "Lamp on", "0/1"], ["lamp_brightness", "lamp", "Lamp brightness", "0-255"], ["lamp_cct", "lamp", "Lamp colour temperature", "K"], ["cct", "light", "Colour temperature", "K"], ["x", "light", "Chromaticity x", ""],
  ["y", "light", "Chromaticity y", ""], ["ch1", "light", "Channel 1", "counts"],
  ["temp_c", "system", "CPU temperature", "C"], ["load1", "system", "Load (1 min)", ""], ["mem_available_mb", "system", "Memory available", "MB"],
  ["disk_free_gb", "system", "Disk free", "GB"], ["under_voltage", "system", "Under-voltage now", "0/1"], ["throttled", "system", "Throttled now", "0/1"],
  ...Array.from({ length: 9 }, (_, i): [string, string, string, string] => [`gate_still_${i}`, "gates", `Still gate ${i}`, ""]),
  ...Array.from({ length: 9 }, (_, i): [string, string, string, string] => [`gate_move_${i}`, "gates", `Moving gate ${i}`, ""]),
].map(([name, group, label, unit]) => ({ name, group, label, unit } as VarInfo));

function mockValue(name: string, t: number): number | null {
  const s = (p: number, ph = 0) => Math.sin((t + ph) / p);
  const n = (k: number) => (Math.sin(t * 12.9898 + k) * 43758.5453) % 1;       // cheap deterministic noise
  const here = s(180) > -0.35;                                                   // away for a while each cycle
  switch (name) {
    case "presence": return here ? 1 : 0;
    case "state_code": return !here ? 0 : s(40) > 0.5 ? 2 : 1;
    case "dist_cm": return here ? 85 + 6 * s(25) + 2 * n(1) : 0;
    case "energy_still": return here ? 78 + 8 * s(31) + 4 * n(2) : 3 + Math.abs(2 * n(3));
    case "energy_move": return here ? (s(40) > 0.5 ? 70 : 12) + 6 * n(4) : 2 + Math.abs(n(5));
    case "dist_move_cm": return here ? 90 + 10 * s(20) : 0;
    case "dist_still_cm": return here ? 84 + 3 * s(30) : 0;
    case "lux": return 32 + 12 * s(900) + (t % 600 > 300 ? 70 : 0) + 0.6 * n(6);
    case "cct": return 3800 + 60 * s(500) + 15 * n(7);
    case "x": return 0.399 + 0.004 * s(500);
    case "y": return 0.402 + 0.003 * s(700);
    case "ch1": return 1000 + 300 * s(900) + 20 * n(8);
    case "temp_c": return 49 + 2.5 * s(400) + 0.2 * n(9);
    case "load1": return 0.6 + 0.2 * s(150) + 0.05 * n(10);
    case "mem_available_mb": return 730 + 6 * s(300);
    case "disk_free_gb": return 116.3;
    case "under_voltage": case "throttled": return 1;
    default:
      if (name.startsWith("gate_")) {
        const i = Number(name.slice(-1)), kind = name.includes("still") ? 80 : 60;
        return Math.max(0, (here ? kind * Math.exp(-((i - 2) ** 2) / 2.2) : 4) + 3 * n(11 + i));
      }
      return null;
  }
}

function mockSeries(names: string[], seconds: number): SeriesResult {
  const now = Math.floor(Date.now() / 1000);
  const step = Math.max(1, Math.ceil(seconds / 300));
  const n = Math.ceil(seconds / step);
  const start = now - n * step + 1;
  const series: Record<string, (number | null)[]> = {};
  for (const nm of names) series[nm] = Array.from({ length: n }, (_, i) => mockValue(nm, start + i * step));
  return { end: now, step, n, series };
}

export async function getVariables(): Promise<VarInfo[]> {
  if (!usingMock) {
    try { return (await get<{ variables: VarInfo[] }>("/api/variables")).variables; } catch { /* fall through to mock */ }
  }
  return MOCK_VARS;
}

export async function getSeries(names: string[], seconds: number): Promise<SeriesResult> {
  if (!usingMock) {
    try { return await get<SeriesResult>(`/api/series?vars=${names.join(",")}&seconds=${seconds}`); } catch { /* recorder not running */ }
    if (isTauri) {   // the real kiosk never shows invented data
      const now = Math.floor(Date.now() / 1000), n = Math.ceil(seconds / Math.max(1, Math.ceil(seconds / 300)));
      return { end: now, step: Math.max(1, Math.ceil(seconds / 300)), n, series: Object.fromEntries(names.map((k) => [k, Array(n).fill(null)])) };
    }
    usingMock = true;
  }
  return mockSeries(names, seconds);
}

export async function getStatus(): Promise<RecStatus & { mock: boolean; reachable: boolean }> {
  if (!usingMock && !forceMock) {
    try { return { ...(await get<RecStatus>("/api/status")), mock: false, reachable: true }; } catch { /* recorder not running */ }
    if (isTauri) return { recording: false, mock: false, reachable: false, last: {}, rates: {} };
    usingMock = true;
  }
  const now = Date.now() / 1000;
  const last: Record<string, { t: number; v: number }> = {};
  for (const v of MOCK_VARS) { const x = mockValue(v.name, Math.floor(now)); if (x !== null) last[v.name] = { t: now, v: x }; }
  return {
    run_id: "mock-run", recording: true, uptime_s: now % 86400, condition: "mock data", mqtt_host: "nas.local", radar_gap: false,
    counters: {}, rates: { radar: 9.6, light: 10, health: 0.1 },
    throttled: { hex: "0x50005", under_voltage_now: true, throttled_now: true, under_voltage_seen: true }, last, mock: true, reachable: false,
  };
}
