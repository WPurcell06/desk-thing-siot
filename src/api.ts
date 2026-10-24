// Backend abstraction: Tauri events on the Pi, simulated devices in a browser.
export type Status = "ok" | "warn" | "err" | "off";
export interface Tile { id: string; name: string; status: Status; headline: string }
export interface SysInfo {
  cpu_temp: number; cpu_load: number; ram_used_mb: number; ram_total_mb: number;
  throttled: string; undervolt: boolean; ip: string; ssid: string; rssi: number;
  uptime_s: number; app_rss_mb: number;
}
export interface Snapshot { tiles: Tile[]; sys: SysInfo; logs: string[] }
type Cb = (s: Snapshot) => void;

export const isTauri = "__TAURI_INTERNALS__" in window;

export async function subscribe(cb: Cb): Promise<void> {
  if (isTauri) {
    const { listen } = await import("@tauri-apps/api/event");
    await listen<Snapshot>("bench://snapshot", (e) => cb(e.payload));
    return;
  }
  document.body.classList.add("dev");
  const t0 = performance.now();
  const logs: string[] = ["mock mode: simulated devices"];
  setInterval(() => {
    const t = (performance.now() - t0) / 1000;
    const dist = 1.5 + Math.sin(t / 3) * 1.1;
    const sys: SysInfo = {
      cpu_temp: 52 + Math.sin(t / 5) * 4, cpu_load: 0.3 + Math.abs(Math.sin(t / 7)) * 0.4,
      ram_used_mb: 240 + Math.sin(t) * 5, ram_total_mb: 906, throttled: "0x0", undervolt: false,
      ip: "192.0.2.10", ssid: "mock-wifi", rssi: -55, uptime_s: t + 3600, app_rss_mb: 95,
    };
    const tiles: Tile[] = [
      { id: "xiao", name: "XIAO link", status: "off", headline: "Not connected" },
      { id: "radar", name: "Radar", status: "off", headline: `${dist.toFixed(2)} m (mock)` },
      { id: "camera", name: "Camera", status: "off", headline: "Off" },
      { id: "colour", name: "Colour sensor", status: "off", headline: "Awaiting wiring" },
      { id: "servo", name: "Servo", status: "off", headline: "Awaiting wiring" },
      { id: "radio", name: "Radio", status: "off", headline: "Awaiting hardware" },
      { id: "touch", name: "Touch", status: "ok", headline: "Multi-touch test" },
      { id: "system", name: "System", status: "ok", headline: `${sys.cpu_temp.toFixed(0)} °C` },
    ];
    if (logs.length > 30) logs.shift();
    cb({ tiles, sys, logs: [...logs] });
  }, 100);
}
