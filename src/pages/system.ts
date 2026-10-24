import type { Page } from "../main";
import type { Snapshot } from "../api";

export function systemPage(): Page {
  const el = document.createElement("div");
  el.className = "page";
  el.innerHTML = `<div class="stats"></div><pre class="log"></pre>`;
  const stats = el.querySelector(".stats")!, log = el.querySelector(".log")!;
  return {
    el,
    update({ sys: s, logs }: Snapshot) {
      const up = Math.floor(s.uptime_s);
      const items: [string, string][] = [
        ["CPU temp", `${s.cpu_temp.toFixed(1)} °C`], ["CPU load", `${(s.cpu_load * 100).toFixed(0)} %`],
        ["RAM", `${s.ram_used_mb.toFixed(0)} / ${s.ram_total_mb.toFixed(0)} MB`],
        ["Throttled", `${s.throttled}${s.undervolt ? " UNDER-VOLTAGE" : ""}`],
        ["IP", s.ip], ["Wi-Fi", `${s.ssid} ${s.rssi} dBm`],
        ["Uptime", `${Math.floor(up / 3600)}h ${Math.floor(up / 60) % 60}m`], ["App RSS", `${s.app_rss_mb.toFixed(0)} MB`],
      ];
      stats.innerHTML = items.map(([k, v]) => `<div class="stat"><b>${v}</b><span>${k}</span></div>`).join("");
      log.textContent = logs.join("\n");
    },
  };
}
