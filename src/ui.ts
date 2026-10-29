// Small touch-friendly confirmation dialog for anything that changes device settings.
export function confirmDialog(title: string, detail: string, okLabel = "Apply"): Promise<boolean> {
  return new Promise((resolve) => {
    const o = document.createElement("div");
    o.className = "modal";
    o.innerHTML = `<div class="card"><h2></h2><p></p><div class="row"><button class="no">Cancel</button><button class="yes primary"></button></div></div>`;
    o.querySelector("h2")!.textContent = title;
    o.querySelector("p")!.textContent = detail;
    o.querySelector(".yes")!.textContent = okLabel;
    const done = (v: boolean) => { o.remove(); resolve(v); };
    (o.querySelector(".no") as HTMLElement).onclick = () => done(false);
    (o.querySelector(".yes") as HTMLElement).onclick = () => done(true);
    document.body.append(o);
  });
}

// Hold-to-confirm for anything that makes the device transmit or move. A tap is not enough: the button must be held down.
export function holdConfirm(title: string, detail: string, okLabel = "Hold to confirm", holdMs = 1500): Promise<boolean> {
  return new Promise((resolve) => {
    const o = document.createElement("div");
    o.className = "modal";
    o.innerHTML = `<div class="card"><h2></h2><p></p><div class="holdbtn"><i></i><b></b></div><div class="row"><button class="no">Cancel</button></div></div>`;
    o.querySelector("h2")!.textContent = title;
    o.querySelector("p")!.textContent = detail;
    const btn = o.querySelector(".holdbtn") as HTMLElement, fill = btn.querySelector("i") as HTMLElement;
    (btn.querySelector("b") as HTMLElement).textContent = okLabel;
    let t = 0;
    const cancel = () => { clearTimeout(t); fill.style.transition = "width .15s"; fill.style.width = "0"; };
    btn.onpointerdown = () => { fill.style.transition = `width ${holdMs}ms linear`; fill.style.width = "100%"; t = window.setTimeout(() => { o.remove(); resolve(true); }, holdMs); };
    btn.onpointerup = btn.onpointerleave = btn.onpointercancel = cancel;
    (o.querySelector(".no") as HTMLElement).onclick = () => { clearTimeout(t); o.remove(); resolve(false); };
    document.body.append(o);
  });
}
