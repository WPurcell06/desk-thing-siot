import { go } from "../main";
import type { Page } from "../main";
import type { Snapshot } from "../api";

export function homePage(): Page {
  const el = document.createElement("div");
  el.className = "grid";
  const tiles = new Map<string, HTMLElement>();
  const routable = new Set(["touch", "system", "radar", "camera", "colour", "servo", "radio"]);
  // Post-it camera: not a device, so it has no backend tile; a fixed tile at the end of the grid
  const pt = document.createElement("div");
  pt.className = "tile";
  pt.innerHTML = `<div class="name"><i class="dot ok"></i><span>Post-it camera</span></div><div class="val">Aim · save positions · snap</div>`;
  pt.onclick = () => go("postit");
  el.append(pt);
  return {
    el,
    update(s: Snapshot) {
      for (const t of s.tiles) {
        let n = tiles.get(t.id);
        if (!n) {
          n = document.createElement("div");
          n.className = "tile";
          n.innerHTML = `<div class="name"><i class="dot"></i><span></span></div><div class="val"></div>`;
          n.onclick = () => routable.has(t.id) && go(t.id);
          el.insertBefore(n, pt); tiles.set(t.id, n);
        }
        n.querySelector("i")!.className = `dot ${t.status === "off" ? "" : t.status}`;
        n.querySelector("span")!.textContent = t.name;
        n.querySelector(".val")!.textContent = t.headline;
      }
    },
  };
}
