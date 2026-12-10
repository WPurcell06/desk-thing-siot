# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Breathing-rate calibration page for the desk radar (user calibration, ~22 min).

Runs on the Mac, like postits/watch.py. Opens an SSH tunnel to the recorder API on the Pi, serves a local page
(default http://127.0.0.1:8794) with a breathing pacer, breath-holds, tap-on-inhale and live radar / Whoop views,
and logs every block and tap with Mac time plus the estimated Pi (radar) clock to
data/raw/breath/breath-YYYYMMDD-HHMMSS.jsonl. The radar's own 10 Hz frames are already recorded on the Pi; the
analysis cuts them by these block times.

    uv run tools/breath_cal.py --pi pi@deskpi.local
    uv run tools/breath_cal.py --api http://127.0.0.1:8765 --no-whoop      # recorder already tunnelled, no Whoop
    uv run tools/breath_cal.py --fake                                       # no Pi: synthetic radar and HR, for testing

Nothing is sent to the radar or the recorder: this only reads /api/status and /api/series.
"""
import argparse
import collections
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATES = ["gate_move_%d" % i for i in range(9)]
RADAR_VARS = GATES + ["energy_move", "dist_cm", "presence"]


class Log:
    def __init__(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        self.path = os.path.join(out_dir, "breath-%s.jsonl" % datetime.now().strftime("%Y%m%d-%H%M%S"))
        self.fh = open(self.path, "a", buffering=1)
        self.lock = threading.Lock()
        self.offset = None  # pi_clock - mac_clock, seconds

    def write(self, event, **kw):
        t = time.time()
        rec = {"t": round(t, 3), "t_pi": round(t + self.offset, 3) if self.offset is not None else None,
               "iso": datetime.now().astimezone().isoformat(timespec="milliseconds"), "event": event}
        rec.update(kw)
        with self.lock:
            self.fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        return rec


class Recorder:
    """Reads the recorder API (or fakes it)."""

    def __init__(self, api, fake, log):
        self.api, self.fake, self.log = api.rstrip("/"), fake, log
        self.ok, self.rtt, self.err = False, None, ""
        self.t0 = time.time()

    def get(self, path, timeout=4):
        with urllib.request.urlopen(self.api + path, timeout=timeout) as r:
            return json.loads(r.read())

    def sync_clock(self):
        if self.fake:
            self.log.offset, self.ok, self.rtt = 0.0, True, 0.0
            return
        try:
            best = None
            for _ in range(5):
                a = time.time()
                st = self.get("/api/status")
                b = time.time()
                if best is None or b - a < best[0]:
                    best = (b - a, st["now"] - (a + b) / 2)
            self.rtt, self.log.offset, self.ok, self.err = best[0], best[1], True, ""
            self.log.write("clock", offset_s=round(best[1], 4), rtt_s=round(best[0], 4))
        except Exception as e:  # noqa: BLE001
            self.ok, self.err = False, str(e)

    def series(self, seconds):
        if self.fake:
            return self._fake_series(seconds)
        q = "/api/series?vars=%s&seconds=%d" % (",".join(RADAR_VARS), seconds)
        return self.get(q)

    def _fake_series(self, seconds):
        end = int(time.time())
        n = int(seconds)
        rate = FAKE["rate"] / 60.0
        out = {k: [] for k in RADAR_VARS}
        for i in range(n):
            t = end - n + 1 + i
            br = 0 if FAKE["hold"] else math.sin(2 * math.pi * rate * t)
            for g in range(9):
                amp = 12 if g == 4 else 3
                out["gate_move_%d" % g].append(round(20 + amp * br + random.gauss(0, 2), 1))
            out["energy_move"].append(40.0)
            out["dist_cm"].append(80.0)
            out["presence"].append(1.0)
        return {"end": end, "step": 1, "n": n, "series": out}


FAKE = {"rate": 12.0, "hold": False}


class Whoop:
    """Follows the Whoop logger's newest whoop-*.jsonl on the Pi over SSH (heart rate only, ~1 Hz)."""

    def __init__(self, host, key, fake, log):
        self.host, self.key, self.fake, self.log = host, key, fake, log
        self.hr = collections.deque(maxlen=900)  # (t_pi, bpm)
        self.state, self.last_seq = "starting", None
        self.gate_m = 0.2 if fake else None   # radar gate size, from the newest raw radar frame on the Pi
        self.radar_t = None
        if fake or host:
            threading.Thread(target=self.run, daemon=True).start()
        else:
            self.state = "off"

    def run(self):
        if self.fake:
            self.state = "fake"
            while True:
                t = time.time()
                bpm = 68 + (6 if not FAKE["hold"] else 0) * math.sin(2 * math.pi * FAKE["rate"] / 60 * t)
                self._add(t, round(bpm))
                time.sleep(1)
        remote = ('while true; do f=$(ls -t ~/bench-data/*/whoop-*.jsonl 2>/dev/null | head -1); '
                  '[ -n "$f" ] && tail -n 2 "$f"; '
                  'r=$(ls -t ~/bench-data/*/radar-*.jsonl 2>/dev/null | head -1); [ -n "$r" ] && tail -n 1 "$r"; '
                  'sleep 1; done')
        while True:
            cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=10"]
            if self.key:
                cmd += ["-i", self.key]
            cmd += [self.host, remote]
            try:
                self.state = "connecting"
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                for line in p.stdout:
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if m.get("source") == "radar":
                        g = (m.get("value") or {}).get("gate_m")
                        if g and g != self.gate_m:
                            self.log.write("gate_m", gate_m=g, t_sensor=m.get("ts_sensor"))
                        self.gate_m, self.radar_t = g or self.gate_m, m.get("ts_sensor")
                        continue
                    if m.get("seq") == self.last_seq or m.get("source") != "whoop":
                        continue
                    if self.last_seq is not None and isinstance(m.get("seq"), int) and m["seq"] < self.last_seq:
                        continue
                    self.last_seq = m.get("seq")
                    if m.get("signal") == "hr":
                        self._add(m.get("ts_sensor"), (m.get("value") or {}).get("bpm"))
                    elif m.get("signal") == "status":
                        self.state = (m.get("value") or {}).get("state", self.state)
                p.wait()
            except Exception:  # noqa: BLE001
                pass
            self.state = "ssh dropped, retrying"
            time.sleep(3)

    def _add(self, t, bpm):
        if t is None or bpm is None or getattr(self, 'no_hr', False):
            return
        self.hr.append((t, bpm))
        self.state = "live"
        self.log.write("whoop_hr", t_sensor=t, bpm=bpm)


def tunnel(host, key, local_port):
    cmd = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-L",
           "%d:127.0.0.1:8765" % local_port, host]
    if key:
        cmd[1:1] = ["-i", key]
    p = subprocess.Popen(cmd)
    time.sleep(2.0)
    if p.poll() is not None:
        sys.exit("SSH tunnel to %s failed" % host)
    return p


def make_handler(rec, whoop, log, page):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj, ctype="application/json"):
            body = obj if isinstance(obj, bytes) else json.dumps(obj, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path == "/":
                    return self._send(200, page, "text/html; charset=utf-8")
                if u.path == "/state":
                    hr = whoop.hr[-1] if whoop.hr else None
                    return self._send(200, {"recorder": rec.ok, "err": rec.err, "rtt": rec.rtt, "offset": log.offset,
                                            "whoop": whoop.state, "hr": hr, "gate_m": whoop.gate_m, "log": os.path.relpath(log.path, ROOT),
                                            "fake": rec.fake})
                if u.path == "/radar":
                    return self._send(200, rec.series(int(q.get("seconds", ["60"])[0])))
                if u.path == "/whoop":
                    s = float(q.get("seconds", ["120"])[0])
                    now = time.time() + (log.offset or 0)
                    return self._send(200, {"hr": [[round(t - now, 1), b] for t, b in whoop.hr if t >= now - s]})
                self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                self._send(502, {"error": str(e)})

        def do_POST(self):
            u = urlparse(self.path)
            if u.path != "/event":
                return self._send(404, {"error": "not found"})
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            ev = str(body.pop("event", "note"))[:40]
            if rec.fake and ev == "block_start":
                FAKE["rate"] = float(body.get("rate") or 13)
                FAKE["hold"] = body.get("kind") == "hold"
            if rec.fake and ev == "block_end":
                FAKE["hold"] = False
            r = log.write(ev, **{k: v for k, v in body.items() if k not in ("t", "t_pi", "iso")})
            self._send(200, {"ok": True, "t": r["t"], "t_pi": r["t_pi"]})

    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pi", help="user@host of the Pi: opens an SSH tunnel to its recorder API and follows the Whoop log")
    ap.add_argument("--api", default="", help="recorder API base URL (default: the tunnel)")
    ap.add_argument("--key", default="~/.ssh/id_ed25519_bench")
    ap.add_argument("--port", type=int, default=8794)
    ap.add_argument("--tunnel-port", type=int, default=18765)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "raw", "breath"))
    ap.add_argument("--no-whoop", action="store_true")
    ap.add_argument("--fake", action="store_true", help="no Pi: synthetic radar and heart rate")
    a = ap.parse_args()
    key = os.path.expanduser(a.key)
    key = key if os.path.exists(key) else None
    log = Log(a.out)
    tun = None
    api = a.api
    if not api and a.pi and not a.fake:
        tun = tunnel(a.pi, key, a.tunnel_port)
        api = "http://127.0.0.1:%d" % a.tunnel_port
    if not api and not a.fake:
        api = "http://127.0.0.1:8765"
    rec = Recorder(api, a.fake, log)
    whoop = Whoop(a.pi, key, a.fake, log)   # follows the Whoop log and the radar's gate size over one SSH session
    whoop.no_hr = a.no_whoop
    log.write("session_start", api=api, fake=a.fake, whoop_host=None if a.no_whoop else a.pi)

    def clock_loop():
        while True:
            rec.sync_clock()
            time.sleep(30)
    threading.Thread(target=clock_loop, daemon=True).start()

    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "breath_cal.html"), "rb") as f:
        page = f.read()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(rec, whoop, log, page))
    print("breathing calibration: http://127.0.0.1:%d   log: %s" % (a.port, log.path), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        log.write("session_end")
        if tun:
            tun.terminate()


if __name__ == "__main__":
    main()
