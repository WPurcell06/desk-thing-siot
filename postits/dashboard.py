# /// script
# requires-python = ">=3.10"
# dependencies = ["anthropic>=2.18", "pydantic>=2", "opencv-python-headless>=4.9", "numpy>=1.26"]
# ///
"""Post-it dashboard: every photo you take shows up here with what the model read, you correct it, and the
handwriting profile learns from your corrections. Runs on the Mac (127.0.0.1 only), never on the Pi.

  * sync    pulls new post-it stills from the Pi's recorder (SSH tunnel, same key as the deploy scripts)
  * read    reads each new photo twice: baseline (generic prompt) and personal (your learned style profile,
            built without that photo's own label, so the comparison stays fair)
  * label   your corrected transcription and items become ground truth (labels.jsonl)
  * tune    re-reads every labelled photo with the current profile and re-scores both arms
  * progress  error rate (CER) of baseline vs personal as the number of labelled notes grows

    uv run postits/dashboard.py                       # then open http://127.0.0.1:8791
    POSTITS_MODEL=ollama:qwen2.5vl:7b uv run postits/dashboard.py   # a local open model instead of Claude
"""
import argparse
import html
import json
import os
import queue
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluate  # noqa: E402
import extract  # noqa: E402
import style_profile as style  # noqa: E402
from common import (DATA, DEFAULT_SNAPS, LABELS, PROMPT_VERSION, RESULTS, append_jsonl, find_snaps,  # noqa: E402
                    items_to_lines, latest_by, lines_to_items, read_jsonl, spend)

ARMS = ("baseline", "personal")
BUDGET = float(os.environ.get("POSTITS_BUDGET_USD", "2"))   # Claude reads stop for the day past this much spend
TUNNELS = []                      # SSH tunnels to close on exit (Ctrl+C or kill)
RETRY_S = 120


# POSTITS_BACKLOG=0 (the NAS): only read photos taken from 10 min before start on. Default 1 keeps the eval behaviour
# of (re)reading every photo that has no good result for the current prompt version.
BACKLOG_AFTER = "" if os.environ.get("POSTITS_BACKLOG", "1") != "0" else \
    time.strftime("snap-%Y%m%d-%H%M%S", time.localtime(time.time() - 600))

class State:
    def __init__(self, snaps, pi, effort):
        self.snaps, self.pi, self.effort = snaps, pi, effort
        self.lock = threading.Lock()
        self.q = queue.Queue()
        self.queued = set()
        self.busy = None              # (file, arm) being read
        self.sync = {"ok": None, "msg": "not started", "at": None, "pulled": 0}
        self.backend = {"model": extract.MODEL, "ok": None, "msg": ""}
        self.client = None
        self.api = None               # recorder API base (through the tunnel) once the first sync has worked
        self.kick = threading.Event() # wakes the syncer straight after a snap
        self.failed = {}              # (file, arm) -> time of the last failed read: retried after RETRY_S, not in a loop
        self.pushed = {r.get("file") for r in read_jsonl(RESULTS)}   # reads already shown (or too old) for the kiosk

    # ---- data
    def photos(self):
        return find_snaps(self.snaps, "postit")

    def results(self):
        return latest_by([r for r in read_jsonl(RESULTS) if r.get("prompt") == PROMPT_VERSION],
                         lambda r: (r["file"], r["arm"]))

    def labels(self):
        return latest_by(read_jsonl(LABELS), lambda r: r["file"])

    # ---- reading
    def want(self, name, arm, force=False):
        if not force and time.time() - self.failed.get((name, arm), 0) < RETRY_S:
            return
        with self.lock:
            if (name, arm) in self.queued:
                return
            self.queued.add((name, arm))
        self.q.put((name, arm, force))

    def schedule_new(self):
        res = self.results()
        n_lab = len(self.labels())
        for path, _ in sorted(self.photos(), key=lambda ps: os.path.basename(ps[0]), reverse=True):   # newest first
            n = os.path.basename(path)
            if BACKLOG_AFTER and n[:20] < BACKLOG_AFTER:
                continue    # POSTITS_BACKLOG=0: photos from before this reader started are not re-read (no catch-up bill)
            if not (res.get((n, "baseline")) or {}).get("ok"):
                self.want(n, "baseline")
            if n_lab and not (res.get((n, "personal")) or {}).get("ok"):
                self.want(n, "personal")

    def reader(self):
        while True:
            name, arm, force = self.q.get()
            try:
                by = {os.path.basename(p): (p, s) for p, s in self.photos()}
                if name not in by:
                    continue
                if not force and (self.results().get((name, arm)) or {}).get("ok"):
                    continue
                self.busy = (name, arm)
                path, side = by[name]
                labels_all, results_all = read_jsonl(LABELS), read_jsonl(RESULTS)
                prof = ""
                if arm == "personal":
                    prof = style.as_prompt(style.build(labels_all, results_all, exclude=name))
                if not extract.MODEL.startswith("ollama:") and spend()["today"] >= BUDGET:
                    self.backend.update(ok=False, msg="daily API budget of $%.2f reached (POSTITS_BUDGET_USD)" % BUDGET)
                    self.failed[(name, arm)] = time.time()
                    continue
                if self.client is None and not extract.MODEL.startswith("ollama:"):
                    import anthropic
                    self.client = anthropic.Anthropic()
                try:
                    r = extract.read_one(self.client, path, side, prof, self.effort)
                except Exception as e:  # noqa: BLE001  (no credentials, network, rate limit)
                    r = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
                self.backend.update(ok=r.get("ok"), msg=r.get("error", ""))
                r.update(file=name, path=os.path.relpath(path), arm=arm, prompt=PROMPT_VERSION, effort=self.effort,
                         profile_labels=(style.build(labels_all, results_all, exclude=name)["n_labels"] if prof else 0),
                         meta=side.get("meta", {}), at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                append_jsonl(RESULTS, r)
                if not r.get("ok"):
                    self.failed[(name, arm)] = time.time()
                    time.sleep(2)
                else:
                    self.failed.pop((name, arm), None)
                    self.push_to_kiosk(r)
            finally:
                self.busy = None
                with self.lock:
                    self.queued.discard((name, arm))

    def push_to_kiosk(self, r):
        """First good read of a new photo goes to the recorder on the Pi, where the kiosk picks it up (GET /api/postit/reads)."""
        if r["file"] in self.pushed or not self.api:
            return
        self.pushed.add(r["file"])
        body = {k: r.get(k) for k in ("file", "out", "seconds", "model", "arm", "meta", "at")}
        try:                                       # what to add, decided here (postits/todos.py), not on the kiosk
            import todos
            body["todos"] = todos.normalize(r)
        except Exception as e:  # noqa: BLE001  (a bad reading still reaches the kiosk, without the to-do list)
            print("todos failed for %s: %s" % (r["file"], e), flush=True)
        body = json.dumps(body).encode()
        try:
            req = urllib.request.Request(self.api + "/api/postit/read", body, {"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=5).read()
        except Exception as e:  # noqa: BLE001  (old recorder without the endpoint, tunnel down): the kiosk just won't show it
            print("kiosk push failed for %s: %s" % (r["file"], e), flush=True)

    # ---- sync from the Pi
    def syncer(self):
        api, tun = None, None
        while True:
            try:
                if self.pi and (tun is None or tun.poll() is not None):
                    import watch
                    import socket
                    with socket.socket() as so:            # a free local port, so a stale tunnel can never block us
                        so.bind(("127.0.0.1", 0))
                        port = so.getsockname()[1]
                    try:
                        tun = watch.tunnel(self.pi, port)
                    except SystemExit as e:
                        raise RuntimeError(str(e))
                    TUNNELS.append(tun)
                    api = "http://127.0.0.1:%d" % port
                elif not self.pi:
                    api = "http://127.0.0.1:8765"
                with urllib.request.urlopen(api + "/api/cam/snaps?limit=200", timeout=10) as r:
                    snaps = json.loads(r.read())["snaps"]
                self.api = api
                pulled = 0
                for s in snaps:
                    if s.get("tag") != "postit":
                        continue
                    day = s["file"].split("-")[1]
                    d = os.path.join(self.snaps, day)
                    jp = os.path.join(d, s["file"])
                    if os.path.exists(jp):
                        continue
                    os.makedirs(d, exist_ok=True)
                    with urllib.request.urlopen(api + "/api/cam/snaps/" + urllib.parse.quote(s["file"]), timeout=30) as r:
                        data = r.read()
                    with open(jp + ".part", "wb") as fh:
                        fh.write(data)
                    os.replace(jp + ".part", jp)
                    with open(jp[:-4] + ".json", "w") as fh:
                        json.dump(s, fh, indent=1)
                    pulled += 1
                self.sync.update(ok=True, msg="up to date" if not pulled else "pulled %d new" % pulled,
                                 at=time.strftime("%H:%M:%S"), pulled=self.sync["pulled"] + pulled)
            except Exception as e:  # noqa: BLE001
                self.sync.update(ok=False, msg="%s: %s" % (type(e).__name__, e), at=time.strftime("%H:%M:%S"))
                if tun is not None:
                    tun.terminate()
                    tun = None
            self.schedule_new()
            self.kick.wait(5)
            self.kick.clear()

    # ---- scores
    def progress(self):
        labels = {k: v for k, v in self.labels().items() if not v.get("not_postit") and not v.get("dup_of")}
        res = self.results()
        rows = []
        for (f, arm), r in res.items():
            if f in labels and r.get("ok"):
                rows.append(dict(file=f, arm=arm, profile_labels=r.get("profile_labels", 0), **evaluate.score(r["out"], labels[f])))
        means = {}
        for arm in ARMS:
            rs = [r for r in rows if r["arm"] == arm]
            if rs:
                means[arm] = {k: (round(statistics.mean(r[k] for r in rs if k in r), 3) if any(k in r for r in rs) else None)
                              for k in ("cer", "wer", "exact_lines", "kind_acc", "done_acc", "due_acc", "action_acc", "plan_f1", "invented")}
                means[arm]["n"] = len(rs)
        # learning curve: personal CER grouped by how many labels its profile was built from
        curve = {}
        for r in rows:
            if r["arm"] == "personal" and "cer" in r:
                curve.setdefault(r["profile_labels"], []).append(r["cer"])
        curve = [[k, round(statistics.mean(v), 3), len(v)] for k, v in sorted(curve.items())]
        return {"n_labels": len(labels), "means": means, "curve": curve,
                "rows": sorted(rows, key=lambda r: (r["file"], r["arm"]))}


# Notes still worth writing: each sample covers a case the reader must handle. Ticked once a labelled note covers it.
ABBR = ("tmrw", "w/", " re ", "mtg", "asap", "fw", "&")
SAMPLES = [
    ("day", "Day list", "Heading 'Tues', then: email Dr Boyle re ethics / flash ESP fw / gym. Tick one.",
     lambda l, it: bool((l.get("meaning") or {}).get("for_date"))),
    ("times", "Times", "'Wed': 10am lecture / 2pm lab mtg w/ Tom / 6pm call home.",
     lambda l, it: any(i.get("action") == "event" for i in it)),
    ("deadline", "Deadline", "'SIOT report due Thu 10th!!' underlined, with 3 items under it.",
     lambda l, it: any(i.get("priority") == "high" for i in it)),
    ("crossed", "Crossed out", "5 to-dos, then strike through two of them.",
     lambda l, it: sum(bool(i.get("done")) for i in it) >= 2),
    ("sections", "Sections", "'Apptrak', a line, 3 items, a line across, then 'Uni' and 3 items.",
     lambda l, it: any(i.get("kind") == "divider" for i in it)),
    ("sub", "Sub-items", "'Radar ->' with two ↳ sub-points, one with its own ↳ under it.",
     lambda l, it: any((i.get("level") or 0) >= 1 for i in it)),
    ("abbr", "Abbreviations", "tmrw, w/, re, mtg, asap, fw, & across 4 items.",
     lambda l, it: sum(a in " %s " % l.get("transcription", "").lower() for a in ABBR) >= 3),
    ("info", "Not a to-do", "Info only: a made-up wifi password, a room number, a phone extension.",
     lambda l, it: (l.get("meaning") or {}).get("purpose") == "notes"),
    ("dates", "Mixed dates", "'Fri: hand in', 'Mon 14th: demo', 'next wk: retro'.",
     lambda l, it: len({i.get("due_iso") for i in it if i.get("due_iso")}) >= 2),
    ("undated", "No dates at all", "A plain to-do list with no day anywhere.",
     lambda l, it: not (l.get("meaning") or {}).get("for_date") and any(i.get("kind") == "todo" for i in it)
     and not any(i.get("due_iso") for i in it)),
    # round 2 (7 Dec benchmark): where the readers were weakest
    ("relday", "Relative days", "'tmrw: book room', 'Fri: hand in form', 'next wk: retro w/ Rhys' (no dates written as numbers).",
     lambda l, it: any(w in l.get("transcription", "").lower() for w in ("tmrw", "tomorrow", "next wk", "next week"))
     and len({i.get("due_iso") for i in it if i.get("due_iso")}) >= 2),
    ("both", "Task + event", "'Thu': 9am physio / email David re CAD / 3pm I+E mtg / finish slides.",
     lambda l, it: {"event", "task"} <= {i.get("action") or ("task" if i.get("kind") == "todo" else "info") for i in it}),
    ("ticks", "Ticks not strikes", "6 to-dos: tick 2, cross 1 out, leave 3. Different 'done' marks on one note.",
     lambda l, it: sum(bool(i.get("done")) for i in it) >= 3),
    ("wrapped", "Long wrapped lines", "3 to-dos, each long enough to run onto a 2nd line under itself (no dash on the 2nd line).",
     lambda l, it: len([x for x in l.get("transcription", "").splitlines() if x.strip()])
     >= len([i for i in it if i.get("kind") != "divider"]) + 3),
    ("deep", "Two levels deep", "'SIOT ->' / '  Radar ->' / '    breathing rate' / '    validate w/ Whoop' / '  Camera'.",
     lambda l, it: any((i.get("level") or 0) >= 2 for i in it)),
    ("mix", "Notes + to-dos", "'Ethics form' heading, 'ref: EE-2026-114', 'deadline Fri', then '[ ] sign it', '[ ] send to David'.",
     lambda l, it: "info" in {i.get("action") for i in it} and any(i.get("kind") == "todo" and i.get("action") in (None, "task") for i in it)),
    ("blank", "Blank note", "An empty post-it in view: the reader must return nothing.",
     lambda l, it: not l.get("transcription", "").strip() and not l.get("not_postit")),
    ("long", "Packed note", "10+ short items in small writing, filling the note.",
     lambda l, it: len([i for i in it if i.get("kind") == "todo"]) >= 10),
]
TARGET = 30


def coverage(labels):
    labs = [l for l in labels.values() if not l.get("not_postit") and not l.get("dup_of")]
    out = []
    for key, title, text, test in SAMPLES:
        hits = [l["file"] for l in labs if test(l, l.get("items") or [])]
        out.append({"key": key, "title": title, "text": text, "done": bool(hits), "by": hits[:3]})
    return {"samples": out, "n": len(labs), "target": TARGET,
            "extra": "Also vary (photo conditions, not checked automatically): lamp only vs daylight, a pink or blue note, "
                     "a red or pencil note, a title written sideways or diagonally, two notes in view at once, "
                     "a note partly under the keyboard, one written messily at an angle near the edge."}


PAGE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.html")).read() \
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.html")) else ""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, code=200, ctype="application/json"):
        b = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        st: State = self.server.st
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        f = q.get("f", [""])[0]
        if u.path == "/":
            return self.send(PAGE, ctype="text/html; charset=utf-8")
        if u.path == "/api/state":
            res, labels = st.results(), st.labels()
            photos = []
            for path, side in st.photos():
                n = os.path.basename(path)
                photos.append({"file": n, "t": side.get("t"), "trigger": (side.get("meta") or {}).get("trigger"),
                               "labelled": n in labels, "not_postit": bool((labels.get(n) or {}).get("not_postit")),
                               "arms": {a: (None if (n, a) not in res else ("ok" if res[(n, a)].get("ok") else "error")) for a in ARMS},
                               "queued": [a for a in ARMS if (n, a) in st.queued] + ([st.busy[1]] if st.busy and st.busy[0] == n else [])})
            photos.sort(key=lambda p: p["t"] or 0, reverse=True)
            return self.send({"photos": photos, "sync": st.sync, "backend": st.backend, "busy": st.busy, "spend": spend(), "budget": BUDGET,
                              "queue": st.q.qsize(), "progress": st.progress(), "todo": coverage(st.labels())})
        if u.path == "/api/photo":
            res, lab = st.results(), st.labels().get(f)
            prof = style.build(read_jsonl(LABELS), read_jsonl(RESULTS), exclude=f)
            out = {"file": f, "label": None, "arms": {}, "profile": style.as_prompt(prof), "profile_labels": prof["n_labels"]}
            for a in ARMS:
                r = res.get((f, a))
                if r:
                    out["arms"][a] = {"ok": r.get("ok"), "error": r.get("error"), "model": r.get("model"), "seconds": r.get("seconds"),
                                      "crop": r.get("crop"), "profile_labels": r.get("profile_labels"),
                                      "transcription": (r.get("out") or {}).get("transcription", ""),
                                      "items": items_to_lines((r.get("out") or {}).get("items", [])),
                                      "lines": (r.get("out") or {}).get("lines", []), "layout": (r.get("out") or {}).get("layout", ""),
                                      "meaning": {k: (r.get("out") or {}).get(k) for k in ("purpose", "for_date", "summary")}}
            if lab:
                out["label"] = {"transcription": lab["transcription"], "items": items_to_lines(lab.get("items", [])),
                                "not_postit": lab.get("not_postit", False), "meaning": lab.get("meaning") or {}}
            return self.send(out)
        if u.path == "/api/preview.jpg":
            if not st.api:
                return self.send({"error": "Pi not connected yet"}, 503)
            try:
                with urllib.request.urlopen(st.api + "/api/cam/frame.jpg", timeout=5) as r:
                    if r.status != 200:
                        return self.send(b"", 204, "image/jpeg")
                    return self.send(r.read(), ctype="image/jpeg")
            except Exception as e:  # noqa: BLE001
                return self.send({"error": str(e)}, 502)
        if u.path in ("/img", "/crop"):
            by = {os.path.basename(p): (p, sd) for p, sd in st.photos()}
            p, side = by.get(f, (None, {})) if u.path == "/img" else (os.path.join(DATA, "crops", os.path.basename(f)), {})
            if not p or not os.path.exists(p):
                return self.send({"error": "not found"}, 404)
            if (side.get("t") or 9e12) < extract.FLIP_BEFORE:      # taken before the firmware flip fix
                import cv2
                ok, buf = cv2.imencode(".jpg", cv2.flip(cv2.imread(p), 0))
                return self.send(buf.tobytes(), ctype="image/jpeg")
            with open(p, "rb") as fh:
                return self.send(fh.read(), ctype="image/jpeg")
        self.send({"error": "not found"}, 404)

    def do_POST(self):
        st: State = self.server.st
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if u.path == "/api/label":
            f = body.get("file", "")
            if f not in {os.path.basename(p) for p, _ in st.photos()}:
                return self.send({"error": "no such photo"}, 404)
            append_jsonl(LABELS, {"file": f, "transcription": body.get("transcription", "").replace("\r\n", "\n").strip(),
                                  "items": lines_to_items(body.get("items", "")), "not_postit": bool(body.get("not_postit")),
                                  "dup_of": body.get("dup_of") or None,
                                  "meaning": {"purpose": body.get("purpose") or None, "for_date": body.get("for_date") or None},
                                  "labelled_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
            return self.send({"ok": True, "n_labels": len(st.labels())})
        if u.path == "/api/snap":
            # full-res still from the laptop: same recorder call the kiosk makes (the servo stays where it is)
            if not st.api:
                return self.send({"ok": False, "error": "Pi not connected yet"}, 503)
            q = urllib.parse.urlencode({"tag": "postit", "trigger": "dashboard"})
            try:
                req = urllib.request.Request(st.api + "/api/cam/snap?" + q, method="POST")
                with urllib.request.urlopen(req, timeout=45) as r:
                    out = json.loads(r.read())
            except urllib.error.HTTPError as e:
                out = json.loads(e.read() or b"{}") or {"ok": False, "error": str(e)}
            except Exception as e:  # noqa: BLE001
                out = {"ok": False, "error": str(e)}
            st.kick.set()
            return self.send(out)
        if u.path == "/api/preview":
            if not st.api:
                return self.send({"ok": False}, 503)
            try:
                req = urllib.request.Request(st.api + "/api/cam/preview?on=%d" % (1 if body.get("on") else 0), method="POST")
                urllib.request.urlopen(req, timeout=5).read()
                return self.send({"ok": True})
            except Exception as e:  # noqa: BLE001
                return self.send({"ok": False, "error": str(e)}, 502)
        if u.path == "/api/reread":
            f, arm = body.get("file", ""), body.get("arm", "baseline")
            st.want(f, arm, force=True)
            return self.send({"ok": True})
        if u.path == "/api/tune":
            # re-read every labelled photo with today's profile (each held out of its own), then the curve updates
            labs = [k for k, v in st.labels().items() if not v.get("not_postit") and not v.get("dup_of")]
            for f in labs:
                st.want(f, "personal", force=True)
            return self.send({"ok": True, "queued": len(labs)})
        self.send({"error": "not found"}, 404)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pi", default="pi@deskpi.local", help="user@host of the Pi ('' = recorder API on this machine)")
    ap.add_argument("--snaps", default=DEFAULT_SNAPS, help="where post-it stills are kept (the nightly sync uses the same place)")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--no-sync", action="store_true", help="only read photos already on this machine")
    a = ap.parse_args()
    st = State(a.snaps, a.pi, a.effort)
    threading.Thread(target=st.reader, daemon=True).start()
    if a.no_sync:
        st.sync.update(ok=None, msg="sync off")
        threading.Thread(target=lambda: [st.schedule_new() or time.sleep(10) for _ in iter(int, 1)], daemon=True).start()
    else:
        threading.Thread(target=st.syncer, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    srv.st = st
    print("post-it dashboard: http://127.0.0.1:%d  (model %s, photos in %s)" % (a.port, extract.MODEL, a.snaps))
    import signal

    def bye(*_):
        for t in TUNNELS:
            t.terminate()
        os._exit(0)
    signal.signal(signal.SIGTERM, bye)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        bye()


if __name__ == "__main__":
    main()
