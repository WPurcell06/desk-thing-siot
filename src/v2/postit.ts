// Post-it read on the kiosk (the demo-video sequence). Double-tap the desk -> the camera board takes a still (postits/watch.py
// asks the recorder for it) -> the capsule shows "Reading post-it…" with the photo -> the reader on the Mac/NAS
// (postits/dashboard.py) pushes the result to the recorder (POST /api/postit/read) -> a card drops from the capsule with
// what it read -> press (or wait 8 s) adds it to GSD -> To-dos shows it with a NEW badge.
import { RECORDER_BASE, usingMock } from "../dataapi";
import { createTodo, isoLocal } from "../gsd";
import { esc } from "./util";
import { live, every, rec, poke } from "./live";
import { I } from "./icons";
import qrcode from "qrcode-generator";

interface Item { text: string; level: number; kind: string; done: boolean; due_iso: string | null; project: string | null; action?: string }
interface Out { is_postit: boolean; transcription: string; items: Item[]; summary: string; for_date: string | null; purpose?: string }
export interface Read { seq: number; file: string; out: Out; seconds?: number; model?: string; meta?: { trigger?: string } }
interface Draft { title: string; checklist: string[]; due: string | null; project: string | null }

/** Turn what the reader saw into one to-do. Crossed-out (done) lines are ignored everywhere. The title is the first open
 *  task, else the first open line; every other open line becomes a checklist step. null = nothing left to add. */
export function draft(o: Out): Draft | null {
  const open = (o.items ?? []).filter((i) => i.text?.trim() && !i.done);
  if (!open.length) return (o.items ?? []).length ? null : o.transcription?.trim() ? { title: o.transcription.split("\n")[0].trim(), checklist: [], due: o.for_date?.slice(0, 10) ?? null, project: null } : null;
  const top = open.find((i) => i.kind === "todo" || i.action === "task") ?? open[0];
  const clean = (t: string) => t.replace(/^[-•*]\s*/, "").replace(/[:\s]+$/, "").trim();
  const checklist = open.filter((i) => i !== top).map((i) => clean(i.text)).filter(Boolean);
  const due = open.map((i) => i.due_iso).find(Boolean) ?? o.for_date ?? null;
  return { title: clean(top.text), checklist, due: due ? due.slice(0, 10) : null, project: top.project ?? open.find((i) => i.project)?.project ?? null };
}
const shortDate = (iso: string) => { const d = new Date(iso + "T12:00:00"); return d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }); };

export interface PostitUI {
  live(text: string, sub: string, thumb: string | null, spin: boolean): void;   // capsule live activity
  done(text: string, ok?: boolean): void;                                     // capsule result, then back to normal
  added(id: string): void;                                                    // show To-dos with the new item
  modal(open: boolean): void;                                                 // scrim + input routing to this card
}

export function startPostits(host: HTMLElement, ui: PostitUI) {
  const el = document.createElement("div");
  el.className = "k-read";
  host.append(el);
  let snaps = -1, readSeq = -1, waiting: { file: string; at: number; url: string | null } | null = null;
  let cur: { read: Read; d: Draft; url: string | null; key: string } | null = null, f = 0, cdT = 0, cdStart = 0, touched = false;
  const recent = new Map<string, number>();                 // note title -> when it was added or discarded
  const norm = (t: string) => t.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  const ACTS = ["Add to To-dos", "Fix on phone", "Discard"];
  const AUTO_MS = 8000;

  const photo = async (file: string) => {
    if (usingMock) return null;
    try { const r = await fetch(`${RECORDER_BASE}/api/cam/snaps/${encodeURIComponent(file)}`); return r.ok ? URL.createObjectURL(await r.blob()) : null; } catch { return null; }
  };

  // 1) a new post-it photo on the recorder -> "Reading…"
  const onSnap = async (file: string) => {
    poke();
    const url = await photo(file);
    waiting = { file, at: Date.now(), url };
    ui.live("Reading post-it…", "snapped by the desk camera · reading on the NAS", url, true);
  };
  every(async () => {
    if (usingMock) return;
    const st = await rec<{ snaps: number; last_snap: string | null }>("/api/cam/status");
    if (snaps >= 0 && st.snaps > snaps && st.last_snap?.includes("postit")) await onSnap(st.last_snap);
    snaps = st.snaps;
  }, 1500);

  // 2) the read arrives
  every(async () => {
    if (waiting && Date.now() - waiting.at > 60000) { ui.done("Couldn't read that one", false); waiting = null; }
    if (usingMock) return;
    const r = await rec<{ seq: number; reads: Read[] }>(`/api/postit/reads?since=${Math.max(readSeq, 0)}`);
    if (readSeq < 0) { readSeq = r.seq; return; }                     // only reads that arrive after the kiosk started
    if (r.seq < readSeq) { readSeq = 0; return; }                     // the recorder restarted (seq back to 1): take its reads from the start next poll
    readSeq = r.seq;
    const latest = r.reads[r.reads.length - 1];
    if (latest) await show(latest);
  }, 1500);

  async function show(read: Read) {
    const url = waiting?.file === read.file ? waiting.url : await photo(read.file);
    waiting = null;
    poke();
    if (!read.out?.is_postit || !(read.out.items?.length || read.out.transcription)) {
      if (!cur) ui.done("No note in that photo", false);
      return;
    }
    const d = draft(read.out);
    if (!d) { if (!cur) ui.done("Nothing to add · it's all crossed out", false); return; }
    const key = norm(read.out.transcription || d.title);                // same note = same writing, not just the same first line
    // The same note again (a re-snap, or the dial heard as a double tap): never a second card or a second to-do.
    // Discarded or added in the last 2 min, or already on screen -> ignore it and leave whatever you chose alone.
    for (const [k, t] of recent) if (Date.now() - t > 120000) recent.delete(k);
    if (cur && cur.key === key) { ui.live("Read it", cur.d.title, cur.url, false); return; }
    if (recent.has(key)) { if (cur) ui.live("Read it", cur.d.title, cur.url, false); else ui.done("Same note as before · not saved again"); return; }
    const replacing = !!cur;
    cur = { read, d, url, key };
    f = 0;
    render();
    ui.live("Read it", cur.d.title, url, false);
    ui.modal(true);
    el.classList.add("on");
    cdStart = Date.now();
    clearTimeout(cdT);
    if (touched || replacing) { stopCountdown(); render(); stopCountdown(); return; }   // once you've used the dial, it waits for you
    cdT = window.setTimeout(() => act(0), AUTO_MS);
    requestAnimationFrame(() => { const b = el.querySelector<HTMLElement>(".cd b"); if (b) { b.style.transition = `width ${AUTO_MS}ms linear`; b.style.width = "0"; } });
  }

  function render() {
    if (!cur) return;
    const { d, read, url } = cur;
    const chips = [d.due ? `<span class="k-chip due">Due ${esc(shortDate(d.due))}</span>` : "", d.project ? `<span class="k-chip">${esc(d.project)}</span>` : "",
      d.checklist.length ? `<span class="k-chip">${d.checklist.length} step${d.checklist.length > 1 ? "s" : ""}</span>` : ""].join("");
    const t = read.file.match(/(\d{2})(\d{2})(\d{2})-postit/);
    el.innerHTML = `<div><div class="ph" style="${url ? `background-image:url(${url})` : ""}"></div><div class="cap2">${t ? `desk camera · ${t[1]}:${t[2]}:${t[3]}` : ""}</div></div>
      <div class="r"><div class="lbl"><span class="okmark" style="width:22px;height:22px;border-radius:50%;background:var(--k-amber);display:inline-flex;align-items:center;justify-content:center">${I.tick()}</span>READ FROM POST-IT</div>
        <h2>${esc(d.title)}</h2>${d.checklist.length ? `<div class="sub2">${d.checklist.map(esc).join(" · ")}</div>` : ""}
        <div class="k-chips">${chips}</div>
        <div class="k-acts">${ACTS.map((a, i) => `<span class="k-btn${i === 0 ? " pri" : ""}${i === 2 ? " danger" : ""}${i === f ? " k-foc" : ""}" data-i="${i}">${a}</span>`).join("")}</div>
        <div class="cd"><b style="width:${Math.max(0, 100 - ((Date.now() - cdStart) / AUTO_MS) * 100)}%"></b></div>
        <div class="fine"><span>${touched ? `press = ${ACTS[f]} · hold = discard` : `Adds itself in 8 s · turn = choose · hold = discard`}</span><span>${read.seconds ? `read in ${read.seconds.toFixed(1)} s` : ""}</span></div></div>`;
    el.querySelectorAll<HTMLElement>(".k-btn").forEach((b) => (b.onclick = () => act(+b.dataset.i!)));
  }

  function close() { el.classList.remove("on"); ui.modal(false); clearTimeout(cdT); touched = false; }

  async function act(i: number) {
    if (!cur) return;
    const { d, read } = cur, cur0key = cur.key;
    cur = null;
    close();
    recent.set(cur0key, Date.now());
    if (i === 2) { ui.done("Discarded · not saved"); return; }
    const id = await createTodo({
      title: d.title, deadline: d.due, tags: ["post-it"], notes: `From a post-it (${read.file}).${i === 1 ? " Check the wording." : ""}`,
      checklist: d.checklist.map((title) => ({ id: crypto.randomUUID?.() ?? String(Math.random()), title, done: false })),
      when: { kind: "date", date: isoLocal(new Date()).slice(0, 10), context: null },
    } as never);
    if (!id) { ui.done("Couldn't reach the Hub", false); return; }
    ui.done(i === 1 ? "Added · scan to fix it on your phone" : "Added to To-dos");
    ui.added(id);
    if (i === 1) showQr(id, d.title);
  }

  // "Fix on phone": a QR the iPhone camera opens straight into the app's edit screen (deskthing://task/<id>/edit)
  const qr = document.createElement("div"); qr.className = "k-qr"; host.appendChild(qr);
  let qrT = 0;
  const hideQr = () => { if (!qr.classList.contains("on")) return false; qr.classList.remove("on"); ui.modal(false); clearTimeout(qrT); return true; };
  function showQr(id: string, title: string) {
    const q = qrcode(0, "M"); q.addData(`deskthing://task/${encodeURIComponent(id)}/edit`); q.make();
    qr.innerHTML = `<div class="code">${q.createSvgTag({ cellSize: 9, margin: 2, scalable: true })}</div>
      <div class="r"><div class="lbl">FIX ON YOUR PHONE</div><h2>${esc(title)}</h2>
      <p>Point your iPhone camera at the code. It opens this to-do in Desk Thing, ready to edit.</p><div class="fine">Press or tap to close</div></div>`;
    qr.onclick = hideQr;
    ui.modal(true); qr.classList.add("on");
    clearTimeout(qrT); qrT = window.setTimeout(hideQr, 45000);
  }

  // dial while the card is up: turn picks a button (and stops the countdown), press acts, hold discards
  const stopCountdown = () => { clearTimeout(cdT); const b = el.querySelector<HTMLElement>(".cd b"); if (b) { b.style.transition = "none"; b.style.width = "0"; } };
  const dev = (e: KeyboardEvent) => {                         // browser: T simulates a double-tap and a read
    if (e.key !== "t" || !usingMock) return;
    onSnap("snap-20261209-154302-postit.jpg");
    setTimeout(() => show({ seq: 1, file: "snap-20261209-154302-postit.jpg", seconds: 6.2, out: { is_postit: true, transcription: "ask David re\nwhoop data - ok for report?\nby Fri!!", summary: "",
      for_date: null, items: [{ text: "Ask David if the Whoop data is OK for the report", level: 0, kind: "todo", done: false, due_iso: nextFri(), project: "SIOT report" }] } }), 3500);
  };
  document.addEventListener("keydown", dev);
  return {
    get open() { return !!cur || qr.classList.contains("on"); },
    turn(n: number) { if (hideQr()) return; touched = true; f = Math.max(0, Math.min(ACTS.length - 1, f + n)); stopCountdown(); render(); stopCountdown(); },
    press() { if (hideQr()) return; touched = true; act(f); },
    hold() { if (hideQr()) return; act(2); },
  };
}
function nextFri() { const d = new Date(); d.setDate(d.getDate() + ((5 - d.getDay() + 7) % 7 || 7)); return isoLocal(d).slice(0, 10); }
