# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Per-hop timing of the double-tap -> post-it pipeline, without touching watch.py, the Pi or src/.

    uv run eval/e2e/hoplog.py record                 # leave running while Will does the taps; Ctrl-C to stop
    uv run eval/e2e/hoplog.py table [--n 20]         # latest session -> eval/e2e/out/{hops.csv,hops.json,hops.md}

record (read-only observer, Mac): its own SSH tunnel to the Pi recorder, polling only GET endpoints:
  /api/cam/taps   mic events; "tap" = the firmware's double tap               (Pi clock)
  /api/cam/snaps  saved stills, t = capture time, meta.trigger = "tap"           (Pi clock)
and on the Mac: new photos landing in the snaps folder (dashboard.py's download; file birth time), new lines in
postits/data/results.jsonl (reader end = at, start = at - seconds) and, if dashboard.py has the e2e patch
(eval/e2e/dashboard_shown.patch), postits/data/e2e_shown.jsonl (first time the read is served to the dashboard page,
which polls every 3 s). Pi clock offset: `ssh pi date +%s.%N` round trips (best of 7 by RTT, offset = pi - midpoint),
at the start and every 2 minutes; Pi times are corrected by the offset nearest in time.

Hops per tap-triggered still:
  tap -> snap          firmware double tap to still captured (includes watch.py's camera check and the still)
  snap -> upload       still captured on the Pi to the file on the Mac (dashboard.py syncer, polls every 5 s)
  upload -> read start queue wait in dashboard.py
  read                 reader call (start -> end)
  read -> shown        read logged to the dashboard page serving it (needs the patch; blank otherwise)
  tap -> read / tap -> shown  totals
"""
import argparse
import csv
import glob
import json
import os
import signal
import socket
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.abspath(os.path.join(HERE, "..", ".."))
DATA = os.path.join(BENCH, "postits", "data")
SNAPS = os.environ.get("POSTITS_SNAPS", os.path.join(BENCH, "data", "raw", "pi", "week1", "snaps"))
SESS = os.path.join(HERE, "sessions")
OUT = os.path.join(HERE, "out")
KEY = os.path.expanduser("~/.ssh/id_ed25519_bench")
SSH = ["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
# clock reads reuse one SSH connection, so the round trip is a few ms instead of a handshake (~0.7 s, asymmetric)
SSH_CM = SSH + ["-o", "ControlMaster=auto", "-o", "ControlPath=~/.ssh/cm-hoplog-%C", "-o", "ControlPersist=300"]


def clock_offset(pi, n=7):
    """(offset = pi - mac, rtt) from the round trip with the smallest RTT."""
    best = None
    subprocess.run(SSH_CM + [pi, "true"], capture_output=True, timeout=15)      # open the shared connection
    for _ in range(n):
        t0 = time.time()
        r = subprocess.run(SSH_CM + [pi, "date +%s.%N"], capture_output=True, text=True, timeout=10)
        t1 = time.time()
        try:
            tp = float(r.stdout.strip())
        except ValueError:
            continue
        cand = (t1 - t0, tp - (t0 + t1) / 2)
        if best is None or cand[0] < best[0]:
            best = cand
    if best is None:
        raise RuntimeError("could not read the Pi clock over SSH")
    return best[1], best[0]


def get(api, path):
    with urllib.request.urlopen(api + path, timeout=5) as r:
        return json.loads(r.read())


def birth(p):
    st = os.stat(p)
    return getattr(st, "st_birthtime", st.st_mtime)


def tail(path, pos):
    if not os.path.exists(path):
        return [], pos
    with open(path) as fh:
        fh.seek(pos)
        lines = fh.readlines()
        pos = fh.tell()
    out = []
    for l in lines:
        try:
            out.append(json.loads(l))
        except ValueError:
            pass
    return out, pos


def record(a):
    os.makedirs(SESS, exist_ok=True)
    path = os.path.join(SESS, datetime.now().strftime("%Y%m%d-%H%M%S") + ".jsonl")
    fh = open(path, "a")

    def log(kind, **kw):
        fh.write(json.dumps(dict(kind=kind, mac=time.time(), **kw)) + "\n")
        fh.flush()

    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    tun = subprocess.Popen(SSH + ["-N", "-L", "%d:127.0.0.1:8765" % port, a.pi])
    api = "http://127.0.0.1:%d" % port
    stop = []
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    for _ in range(50):
        try:
            get(api, "/api/cam/status")
            break
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    off, rtt = clock_offset(a.pi)
    log("offset", offset=off, rtt=rtt)
    print("recording to %s  (Pi clock offset %+.3f s, rtt %.0f ms). Ctrl-C to stop." % (os.path.relpath(path, BENCH), off, rtt * 1000))
    since = time.time() + off - 2
    seen_snaps, seen_files = set(), set()
    for s in get(api, "/api/cam/snaps?limit=50")["snaps"]:
        seen_snaps.add(s["file"])
    for p in glob.glob(os.path.join(SNAPS, "*", "snap-*.jpg")):
        seen_files.add(os.path.basename(p))
    rpos = os.path.getsize(os.path.join(DATA, "results.jsonl")) if os.path.exists(os.path.join(DATA, "results.jsonl")) else 0
    spos = os.path.getsize(os.path.join(DATA, "e2e_shown.jsonl")) if os.path.exists(os.path.join(DATA, "e2e_shown.jsonl")) else 0
    last_off, n_taps, n_snaps = time.time(), 0, 0
    while not stop:
        try:
            tj = get(api, "/api/cam/taps?since=%r" % since)
            for e in tj.get("events", []):
                since = max(since, e["at"])
                if e.get("type") in ("tap", "knock"):
                    log("mic", ev=e)
                    n_taps += e.get("type") == "tap"
            for s in get(api, "/api/cam/snaps?limit=20")["snaps"]:
                if s["file"] not in seen_snaps:
                    seen_snaps.add(s["file"])
                    log("snap", snap=s)
                    n_snaps += 1
        except Exception as e:  # noqa: BLE001
            log("error", error=str(e)[:200])
            if tun.poll() is not None:
                tun = subprocess.Popen(SSH + ["-N", "-L", "%d:127.0.0.1:8765" % port, a.pi])
        for p in glob.glob(os.path.join(SNAPS, "*", "snap-*.jpg")):
            n = os.path.basename(p)
            if n not in seen_files:
                seen_files.add(n)
                log("upload", file=n, birth=birth(p))
        rows, rpos = tail(os.path.join(DATA, "results.jsonl"), rpos)
        for r in rows:
            log("read", file=r.get("file"), ok=r.get("ok"), arm=r.get("arm"), model=r.get("model"), at=r.get("at"), seconds=r.get("seconds"))
        rows, spos = tail(os.path.join(DATA, "e2e_shown.jsonl"), spos)
        for r in rows:
            log("shown", **r)
        if time.time() - last_off > 120:
            try:
                off, rtt = clock_offset(a.pi, 5)
                log("offset", offset=off, rtt=rtt)
            except Exception as e:  # noqa: BLE001
                log("error", error="offset: %s" % e)
            last_off = time.time()
        sys.stdout.write("\r  double taps %d   new stills %d   " % (n_taps, n_snaps))
        sys.stdout.flush()
        time.sleep(a.every)
    try:
        off, rtt = clock_offset(a.pi, 5)
        log("offset", offset=off, rtt=rtt)
    except Exception:  # noqa: BLE001
        pass
    tun.terminate()
    print("\nsaved", os.path.relpath(path, BENCH))


def backfill(a):
    """A session from what already exists (for testing the table): taps from postits/data/fingers/mic.jsonl (watch.py
    --collect), stills from the Pi, photo birth times on the Mac, reads from results.jsonl. The clock offset is today's,
    not the one at the time, so treat the result as a check of the join, not as a measurement."""
    os.makedirs(SESS, exist_ok=True)
    path = os.path.join(SESS, "backfill.jsonl")
    off, rtt = clock_offset(a.pi)
    raw = subprocess.run(SSH + [a.pi, "curl -s 'localhost:8765/api/cam/snaps?limit=500'"], capture_output=True, text=True, timeout=30).stdout
    with open(path, "w") as fh:
        w = lambda **k: fh.write(json.dumps(k) + "\n")  # noqa: E731
        w(kind="offset", mac=time.time(), offset=off, rtt=rtt)
        for l in open(os.path.join(DATA, "fingers", "mic.jsonl")):
            e = json.loads(l)
            if e.get("type") == "tap":
                w(kind="mic", mac=e.get("local_t"), ev=e)
        for sn in json.loads(raw)["snaps"]:
            w(kind="snap", mac=None, snap=sn)
        for p in glob.glob(os.path.join(SNAPS, "*", "snap-*.jpg")):
            w(kind="upload", mac=None, file=os.path.basename(p), birth=birth(p))
        for r in json.loads("[" + ",".join(l for l in open(os.path.join(DATA, "results.jsonl")) if l.strip()) + "]"):
            w(kind="read", mac=None, file=r.get("file"), ok=r.get("ok"), arm=r.get("arm"), model=r.get("model"), at=r.get("at"), seconds=r.get("seconds"))
    print("wrote", os.path.relpath(path, BENCH))


def q(v, p):
    v = sorted(v)
    if not v:
        return None
    k = (len(v) - 1) * p
    i = int(k)
    return v[i] if i + 1 >= len(v) else v[i] + (v[i + 1] - v[i]) * (k - i)


MIN_TAP_TO_SNAP = 1.5
HOPS = [("tap_to_snap", "tap", "snap"), ("snap_to_upload", "snap", "upload"), ("upload_to_read_start", "upload", "read_start"),
        ("read", "read_start", "read_end"), ("read_to_shown", "read_end", "shown"),
        ("tap_to_read", "tap", "read_end"), ("tap_to_shown", "tap", "shown")]


def table(a):
    files = sorted(glob.glob(os.path.join(SESS, "2*.jsonl")))
    src = a.session or (files[-1] if files else None)
    if not src:
        sys.exit("no session recorded yet: run `record` first")
    ev = [json.loads(l) for l in open(src) if l.strip()]
    offs = [(e["mac"], e["offset"]) for e in ev if e["kind"] == "offset"]

    def to_mac(t_pi):
        m = min(offs, key=lambda o: abs((t_pi - o[1]) - o[0]))
        return t_pi - m[1]

    taps = [to_mac(e["ev"]["at"]) for e in ev if e["kind"] == "mic" and e["ev"].get("type") == "tap"]
    up = {e["file"]: e["birth"] for e in ev if e["kind"] == "upload"}
    reads = {}
    for e in ev:
        if e["kind"] == "read" and e.get("ok") and e["file"] not in reads and e.get("at"):
            end = datetime.fromisoformat(e["at"]).timestamp()   # whole seconds: the reader logs at= without fractions
            end = min(e["mac"], end + 1.0) if e.get("mac") else end + 0.5   # record mode saw the line within --every
            reads[e["file"]] = (end - (e.get("seconds") or 0), end, e.get("model"))
    shown = {}
    for e in ev:
        if e["kind"] == "shown":
            shown.setdefault(e["file"], e["shown_at"])
    rows = []
    for e in ev:
        if e["kind"] != "snap" or (e["snap"].get("meta") or {}).get("trigger") != a.trigger:
            continue
        s = e["snap"]
        t = {"snap": to_mac(s["t"])}
        prior = [x for x in taps if MIN_TAP_TO_SNAP < t["snap"] - x < 15]   # a still needs >= 1.5 s (hand must leave)
        if prior:
            t["tap"] = prior[-1]
        if s["file"] in up:
            t["upload"] = up[s["file"]]
        if s["file"] in reads:
            t["read_start"], t["read_end"], model = reads[s["file"]]
        else:
            model = ""
        if s["file"] in shown:
            t["shown"] = shown[s["file"]]
        row = {"snap": s["file"], "reader": model}
        for name, x, y in HOPS:
            row[name] = round(t[y] - t[x], 3) if x in t and y in t else ""
        rows.append(row)
    rows = rows[-a.n:]
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "hops.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["snap", "reader"] + [h[0] for h in HOPS])
        w.writeheader()
        w.writerows(rows)
    summ = {}
    for name, _, _ in HOPS:
        v = [r[name] for r in rows if r[name] != ""]
        summ[name] = {"n": len(v), "median": q(v, 0.5), "q1": q(v, 0.25), "q3": q(v, 0.75),
                      "min": min(v) if v else None, "max": max(v) if v else None}
    o = [x[1] for x in offs]
    res = {"session": os.path.relpath(src, BENCH), "rows": len(rows), "trigger": a.trigger,
           "pi_clock_offset_s": {"min": min(o), "max": max(o), "n": len(o)} if o else None, "hops": summ}
    json.dump(res, open(os.path.join(OUT, "hops.json"), "w"), indent=1)
    md = ["| hop | n | median (s) | IQR (s) |", "|---|---|---|---|"]
    for name, s in summ.items():
        md.append("| %s | %d | %s | %s |" % (name.replace("_", " "), s["n"], "%.2f" % s["median"] if s["n"] else "-",
                                           "%.2f–%.2f" % (s["q1"], s["q3"]) if s["n"] else "-"))
    open(os.path.join(OUT, "hops.md"), "w").write("\n".join(md) + "\n")
    print("%d %s-triggered stills from %s; Pi offset %s" % (len(rows), a.trigger, res["session"],
          ("%+.3f..%+.3f s" % (min(o), max(o))) if o else "?"))
    print("\n".join(md))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["record", "table", "backfill"])
    ap.add_argument("--pi", default="pi@deskpi.local")
    ap.add_argument("--every", type=float, default=0.5)
    ap.add_argument("--session")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--trigger", default="tap", help="table: which stills count (tap; 'manual' for testing)")
    a = ap.parse_args()
    {"record": record, "table": table, "backfill": backfill}[a.cmd](a)


if __name__ == "__main__":
    main()
