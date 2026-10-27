import { go } from "../main";
import type { Page } from "../main";
import type { Snapshot } from "../api";

export function homePage(): Page {
  const el = document.createElement("div");
  el.className = "grid";
  const tiles = new Map<string, HTMLElement>();
  const routable = new Set(["touch", "system", "radar", "camera", "colour", "servo", "radio"]);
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
          el.append(n); tiles.set(t.id, n);
        }
        n.querySelector("i")!.className = `dot ${t.status === "off" ? "" : t.status}`;
        n.querySelector("span")!.textContent = t.name;
        n.querySelector(".val")!.textContent = t.headline;
      }
    },
  };
}
