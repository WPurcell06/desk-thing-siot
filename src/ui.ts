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
