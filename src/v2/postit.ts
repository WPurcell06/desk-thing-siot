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
export interface Read { seq: number; file: string; out: Out; todos?: NasTodos; seconds?: number; model?: string; meta?: { trigger?: string } }
interface Draft { title: string; checklist: string[]; due: string | null; project: string | null; time?: string | null; priority?: string | null; srcId?: string }
/** Contract v1 (postits/todos.py on the NAS): the server decides the to-dos; the kiosk shows and saves exactly these. */
interface NasTodo { id: string; title: string; due: string | null; time: string | null; priority: string | null; project: string | null; kind: string; checklist: string[] }
interface NasTodos { version: number; note_id: string; summary?: string; todos: NasTodo[]; skipped: unknown[] }
const fromNas = (t: NasTodo): Draft => ({ title: t.title, checklist: t.checklist ?? [], due: t.due, project: t.project, time: t.time, priority: t.priority, srcId: t.id });
/** What the card shows for a list: the one to-do itself, or "3 to-dos" with every title underneath. */
function summarise(list: Draft[]): Draft {
  if (list.length === 1) return list[0];
  const same = <K extends "due" | "project">(k: K) => list.every((x) => x[k] === list[0][k]) ? list[0][k] : null;
  return { title: `${list.length} to-dos`, checklist: list.map((x) => (x.time ? `${x.title} ${x.time}` : x.title)), due: same("due"), project: same("project") };
}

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
/** 64-bit FNV-1a of a string as hex: the same writing always gives the same key, whichever photo it came from. */
function fnv(str: string) { let h = 0xcbf29ce484222325n; for (const c of new TextEncoder().encode(str)) h = BigInt.asUintN(64, (h ^ BigInt(c)) * 0x100000001b3n); return h.toString(16).padStart(16, "0"); }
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
  let cur: { read: Read; d: Draft; list: Draft[]; url: string | null; key: string } | null = null, f = 0, cdT = 0, cdStart = 0, touched = false;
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
    let list: Draft[], key: string;
    if (read.todos) {                                                    // NAS decided: show exactly its to-dos
      list = (read.todos.todos ?? []).map(fromNas);
      key = read.todos.note_id;
      if (!list.length) { if (!cur) ui.done(read.todos.summary ? `Nothing to add · ${read.todos.summary}` : "Nothing to add", false); return; }
    } else {                                                             // older reader: work it out here
      if (!read.out?.is_postit || !(read.out.items?.length || read.out.transcription)) { if (!cur) ui.done("No note in that photo", false); return; }
      const one = draft(read.out);
      if (!one) { if (!cur) ui.done("Nothing to add · it's all crossed out", false); return; }
      list = [one];
      key = norm(read.out.transcription || one.title);                  // same note = same writing, not just the same first line
    }
    const d = summarise(list);
    // The same note again (a re-snap, or the dial heard as a double tap): never a second card or a second to-do.
    // Discarded or added in the last 2 min, or already on screen -> ignore it and leave whatever you chose alone.
    for (const [k, t] of recent) if (Date.now() - t > 120000) recent.delete(k);
    if (cur && cur.key === key) { ui.live("Read it", cur.d.title, cur.url, false); return; }
    if (recent.has(key)) { if (cur) ui.live("Read it", cur.d.title, cur.url, false); else ui.done("Same note as before · not saved again"); return; }
    const replacing = !!cur;
    cur = { read, d, list, url, key };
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
    const chips = [d.due ? `<span class="k-chip due">Due ${esc(shortDate(d.due))}${d.time ? ` · ${esc(d.time)}` : ""}</span>` : d.time ? `<span class="k-chip due">${esc(d.time)}</span>` : "", d.priority === "high" ? `<span class="k-chip due">High priority</span>` : "", d.project ? `<span class="k-chip">${esc(d.project)}</span>` : "",
      d.checklist.length && cur.list.length === 1 ? `<span class="k-chip">${d.checklist.length} step${d.checklist.length > 1 ? "s" : ""}</span>` : ""].join("");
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
    const { d, read, list } = cur, cur0key = cur.key;
    cur = null;
    close();
    recent.set(cur0key, Date.now());
    if (i === 2) { ui.done(list.length > 1 ? `Discarded all ${list.length} · not saved` : "Discarded · not saved"); return; }
    const ids: string[] = [], today = isoLocal(new Date()).slice(0, 10);
    for (const t of list) {
      const id = await createTodo({
        title: t.title, deadline: t.due, tags: ["post-it"], ...(t.priority === "high" ? { priority: 2 } : {}),
        source: "postit", source_ref: `postit:${t.srcId ?? "tx-" + fnv(cur0key)}`,   // Hub de-dupes on (source, source_ref)
        notes: `From a post-it (${read.file}).${t.time ? ` At ${t.time}.` : ""}${t.project ? ` ${t.project}.` : ""}${i === 1 ? " Check the wording." : ""}`,
        checklist: t.checklist.map((title) => ({ id: crypto.randomUUID?.() ?? String(Math.random()), title, done: false })),
        // Today only if it's due today or earlier; a later due date stays unscheduled (the deadline puts it in Upcoming); undated -> Someday
        when: t.due && t.due <= today ? { kind: "date", date: today, context: null } : { kind: t.due ? "none" : "someday", date: null, context: null },
        ...(t.srcId ? { id: `postit-${t.srcId}`.slice(0, 64) } : {}),   // stable id: the Hub upserts by id, so a retry can't double-add
      } as never);
      if (id) ids.push(id);
    }
    if (!ids.length) { ui.done("Couldn't reach the Hub", false); return; }
    const n = ids.length < list.length ? ` (${list.length - ids.length} failed)` : "";
    ui.done(i === 1 ? `Added${n} · scan to fix it on your phone` : ids.length > 1 ? `Added ${ids.length} to To-dos${n}` : "Added to To-dos");
    ui.added(ids[0]);
    if (i === 1) showQr(ids[0], list.length > 1 ? `${list[0].title} (+${list.length - 1} more)` : d.title);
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
    if (e.key === "y" && usingMock) {                        // browser: Y = a contract-v1 read with three to-dos
      const f2 = `snap-20261209-${Date.now() % 1e6}-postit.jpg`; onSnap(f2);
      setTimeout(() => show({ seq: 2, file: f2, seconds: 5.1, out: { is_postit: true, transcription: "Mon\ngym 5pm\nOat milk\nlaundry", summary: "", for_date: null, items: [] },
        todos: { version: 1, note_id: "pn_demo" + f2, todos: ["gym", "Oat milk", "laundry"].map((t, k) => ({ id: `pn_demo-${k}`, title: t, due: "2026-12-14", time: k ? null : "5pm", priority: null, project: null, kind: "task", checklist: [] })), skipped: [] } }), 2500);
      return;
    }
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
