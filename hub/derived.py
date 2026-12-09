#!/usr/bin/env python3
"""Derived live series on the Pi: breathing rate from the radar, heart rate from the Whoop broadcast.

Runs beside the recorder without touching it: it tails the recorder's raw hourly files
(~/bench-data/<run>/radar-*.jsonl and whoop-*.jsonl), so the radar is not reopened and nothing is restarted.

Breathing (same method as the 8 Dec calibration, analysis/breath/, MAE 1.7 /min on accepted windows):
every 10 s, the last 60 s of radar frames; the gate at the user's distance (median dist_cm / gate size);
its moving energy resampled to 10 Hz, quadratic detrend, Hann window, strongest peak 4-40 /min with the
sub-harmonic check; accepted when peak power >= 5 x the band mean, rate > 5 /min, presence held in >= 95 %
of frames and the gate size did not change. Rejected windows are still published with accepted=false.

API (127.0.0.1:8766, read-only, same style as the recorder's :8765):
    GET /api/derived/latest                          newest breath and hr values
    GET /api/derived/series?vars=a,b&seconds=600     raw points (t, value) for breath_rate_bpm, breath_quality,
                                                     breath_accepted, hr_bpm (seconds max 86400)
    GET /api/derived/variables                       catalogue
Every estimate is also appended to ~/bench-data/<run>/derived-YYYYMMDDHH.jsonl (envelope format) and, with
--mqtt-host, published retained to derived/breath and derived/hr (outside desk/#, so the hub's ingest does
not reject them; a NAS consumer can subscribe).

    python3 hub/derived.py --run-id week1 [--mqtt-host nas.local] [--env-file ~/.config/desk-recorder.env]
    python3 hub/derived.py --selftest
"""
import argparse
import bisect
import glob
import json
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

VERSION = "0.2.0"
# Distance correction (9 Dec): constant offset = mean(truth - per-step MEDIAN raw dist_cm) over the 5 usable seated
# steps of the two calibration runs (70-120 cm; the 50 cm step read a stuck 77 cm and is excluded). With step medians
# the offset beat raw in both leave-one-run-out directions (MAE 3.3 vs 7.7 and 4.0 vs 11.0 cm; eval/refit_stat.py).
DIST_OFFSET_CM = -9.0
WINDOW_S = 60.0
HOP_S = 10.0
KEEP_S = 86400.0
CATALOGUE = {
    "breath_rate_bpm": {"label": "Breathing rate", "unit": "/min"},
    "breath_quality": {"label": "Breathing peak / band mean", "unit": "x"},
    "breath_accepted": {"label": "Breathing window accepted", "unit": "0/1"},
    "hr_bpm": {"label": "Heart rate (Whoop broadcast)", "unit": "bpm"},
    "dist_cm": {"label": "Radar target distance, raw (1 s)", "unit": "cm"},
    "dist_cm_corrected": {"label": "Radar target distance, offset-corrected (1 s)", "unit": "cm"},
}


def correct_dist(d):
    return round(d + DIST_OFFSET_CM, 1) if d and d > 0 else None


# ------------------------------------------------------------------ estimator
def estimate(t, x, fs=10.0, lo=4.0, hi=40.0):
    """Breathing rate (/min) and peak quality from one gate's moving energy. Identical to analysis/breath/windows.py."""
    t = np.asarray(t, float); x = np.asarray(x, float)
    g = np.arange(t[0], t[-1], 1 / fs)
    x = np.interp(g, t, x)
    i = np.arange(len(x))
    x = x - np.polyval(np.polyfit(i, x, 2), i)
    n = len(x); N = 16384
    S = np.abs(np.fft.rfft(x * np.hanning(n), N)) ** 2
    f = np.fft.rfftfreq(N, 1 / fs) * 60
    b = (f >= lo) & (f <= hi)
    k = int(np.argmax(S * b)); fk = f[k]; q = float(S[k] / S[b].mean())
    for d in (4, 3, 2):
        fs_ = fk / d
        if fs_ < 5:
            continue
        j = int(np.argmin(abs(f - fs_))); w = max(1, int(0.6 / (f[1] - f[0])))
        jj = j - w + int(np.argmax(S[j - w:j + w + 1]))
        if S[jj] >= 0.25 * S[k] and S[jj] == S[max(0, jj - 3):jj + 4].max():
            return float(f[jj]), q
    return float(fk), q


def breath_window(frames):
    """frames: list of (t, gate_m, presence, dist_cm, gate_move list). Returns a dict or None if too few frames."""
    if len(frames) < 300:
        return None
    T = np.array([f[0] for f in frames]); GM = np.array([f[1] for f in frames])
    P = np.array([f[2] for f in frames], float); D = np.array([f[3] or 0 for f in frames], float)
    pres = float(P.mean()); gm = float(np.median(GM))
    same_res = float(np.ptp(GM)) == 0.0
    if (D > 0).any():
        gate = int(np.median(D[D > 0]) / (gm * 100))
    else:
        gate = 4 if gm == 0.2 else 1
    if gate > 8 or gate < 0:
        return {"accepted": False, "reason": "out_of_range", "gate": gate, "presence_frac": pres}
    X = np.array([f[4][gate] for f in frames], float)
    r, q = estimate(T, X)
    ok = q >= 5 and r > 5 and pres >= 0.95 and same_res
    reason = None if ok else ("no_presence" if pres < 0.95 else "gate_size_changed" if not same_res else "weak_peak")
    return {"rate_bpm": round(r, 2), "quality": round(q, 2), "accepted": bool(ok), "reason": reason, "gate": gate,
            "gate_m": gm, "presence_frac": round(pres, 3), "n_frames": len(frames), "t_start": float(T[0]), "t_end": float(T[-1])}


# ------------------------------------------------------------------ store
class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.s = {k: deque() for k in CATALOGUE}
        self.latest = {}

    def add(self, name, t, v):
        with self.lock:
            d = self.s[name]; d.append((t, v))
            while d and d[0][0] < t - KEEP_S:
                d.popleft()

    def series(self, names, seconds, now=None):
        now = now or time.time()
        out = {}
        with self.lock:
            for n in names:
                d = list(self.s[n]); ts = [p[0] for p in d]
                i = bisect.bisect_left(ts, now - seconds)
                out[n] = [[round(p[0], 3), p[1]] for p in d[i:]]
        return {"now": now, "seconds": seconds, "series": out}


# ------------------------------------------------------------------ tailing
class Tail:
    """Follow the newest file matching a glob, switching when the hourly file rolls over."""

    def __init__(self, pattern):
        self.pattern = pattern; self.path = None; self.fh = None; self.buf = ""

    def lines(self):
        files = sorted(glob.glob(self.pattern))
        if files and files[-1] != self.path:
            if self.fh:
                for l in self._read():  # drain the old file first
                    yield l
                self.fh.close()
            first = self.path is None
            self.path = files[-1]; self.fh = open(self.path, "r"); self.buf = ""
            if first:  # start ~70 s back rather than at the top of the hour
                off = max(0, os.path.getsize(self.path) - 400_000)
                if off:
                    self.fh.seek(off); self.fh.readline()  # drop the partial line
        if self.fh:
            for l in self._read():
                yield l

    def _read(self):
        chunk = self.fh.read()
        if not chunk:
            return []
        self.buf += chunk
        parts = self.buf.split("\n"); self.buf = parts.pop()
        return parts


class Derived:
    def __init__(self, a):
        self.a = a
        self.dir = os.path.join(os.path.expanduser(a.data_dir), a.run_id)
        self.radar = Tail(os.path.join(self.dir, "radar-*.jsonl"))
        self.whoop = Tail(os.path.join(self.dir, "whoop-*.jsonl"))
        self.frames = deque()
        self.store = Store()
        self.seq = 0
        self.fh = None; self.fh_name = None
        self.mqtt = None
        self.next_est = 0.0; self.next_dist = 0.0

    def write(self, sig, t, value):
        self.seq += 1
        env = {"v": 1, "source": "derived", "signal": sig, "ts_sensor": t, "ts_ingest": None, "seq": self.seq,
               "value": value, "meta": {"run_id": self.a.run_id, "logger": "derived " + VERSION},
               "hops": [{"name": "pi-derived", "t": time.time()}]}
        name = "derived-%s.jsonl" % time.strftime("%Y%m%d%H", time.localtime(t))
        if name != self.fh_name:
            if self.fh:
                self.fh.close()
            self.fh = open(os.path.join(self.dir, name), "a", buffering=1); self.fh_name = name
        self.fh.write(json.dumps(env, separators=(",", ":")) + "\n")
        if self.mqtt:
            try:
                self.mqtt.publish("derived/%s" % sig, json.dumps(env), qos=0, retain=True)
            except Exception:
                pass

    def poll(self):
        for l in self.radar.lines():
            try:
                d = json.loads(l); v = d["value"]
                self.frames.append((d["ts_sensor"], v["gate_m"], bool(v["presence"]), v.get("dist_cm") or 0, v["gate_move"]))
                t, dc = d["ts_sensor"], v.get("dist_cm") or 0
                if t >= self.next_dist:   # 1 s series: raw dist_cm untouched, corrected beside it
                    self.next_dist = t + 1.0
                    self.store.add("dist_cm", t, dc)
                    self.store.add("dist_cm_corrected", t, correct_dist(dc))
                    self.store.latest["dist"] = {"t": t, "dist_cm": dc, "dist_cm_corrected": correct_dist(dc),
                                                 "presence": bool(v["presence"]), "offset_cm": DIST_OFFSET_CM}
            except (ValueError, KeyError, TypeError):
                continue
        for l in self.whoop.lines():
            try:
                d = json.loads(l)
                if d.get("signal") == "hr" and d["value"].get("bpm"):
                    t = d["ts_sensor"]; bpm = d["value"]["bpm"]
                    self.store.add("hr_bpm", t, bpm)
                    self.store.latest["hr"] = {"t": t, "bpm": bpm}
            except (ValueError, KeyError, TypeError):
                continue
        now = time.time()
        while self.frames and self.frames[0][0] < now - WINDOW_S:
            self.frames.popleft()
        if now >= self.next_est:
            self.next_est = now + HOP_S
            w = breath_window(list(self.frames))
            if w and "rate_bpm" in w:
                t = w["t_end"]
                self.store.add("breath_rate_bpm", t, w["rate_bpm"])
                self.store.add("breath_quality", t, w["quality"])
                self.store.add("breath_accepted", t, int(w["accepted"]))
                self.store.latest["breath"] = dict(w, t=t)
                self.write("breath", t, w)
            hr = self.store.latest.get("hr")
            if hr and hr["t"] > now - 15:
                self.write("hr", hr["t"], {"bpm": hr["bpm"]})

    def connect_mqtt(self):
        if not self.a.mqtt_host:
            return
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            return
        env = {}
        if self.a.env_file and os.path.exists(os.path.expanduser(self.a.env_file)):
            for l in open(os.path.expanduser(self.a.env_file)):
                if "=" in l and not l.startswith("#"):
                    k, v = l.strip().split("=", 1); env[k] = v.strip("'\"")
        try:
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="desk-derived")
        except AttributeError:
            c = mqtt.Client(client_id="desk-derived")
        if env.get("MQTT_USER"):
            c.username_pw_set(env["MQTT_USER"], env.get("MQTT_PASSWORD"))
        c.connect_async(self.a.mqtt_host, 1883, keepalive=30); c.loop_start()
        self.mqtt = c

    def run(self):
        self.connect_mqtt()
        start_server(self.store, self.a.bind, self.a.port)
        print("derived %s: %s -> http://%s:%d/api/derived/latest" % (VERSION, self.dir, self.a.bind, self.a.port), flush=True)
        while True:
            try:
                self.poll()
            except Exception as e:  # keep running; the recorder's files roll over hourly
                print("poll error", type(e).__name__, e, flush=True)
            time.sleep(1.0)


# ------------------------------------------------------------------ API
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.send_header("Access-Control-Allow-Origin", "*"); self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query); st = self.server.store
        if u.path == "/api/derived/variables":
            return self._send(200, {"variables": [dict(name=k, **v) for k, v in CATALOGUE.items()]})
        if u.path == "/api/derived/latest":
            with st.lock:
                return self._send(200, {"now": time.time(), "version": VERSION, **st.latest})
        if u.path == "/api/derived/series":
            names = [n for n in q.get("vars", [",".join(CATALOGUE)])[0].split(",") if n in CATALOGUE]
            try:
                seconds = min(KEEP_S, max(1.0, float(q.get("seconds", ["600"])[0])))
            except ValueError:
                return self._send(400, {"error": "seconds must be a number"})
            return self._send(200, st.series(names, seconds))
        self._send(404, {"error": "not found"})


def start_server(store, bind="127.0.0.1", port=8766):
    srv = ThreadingHTTPServer((bind, port), Handler); srv.store = store; srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def selftest():
    rng = np.random.default_rng(1)
    for rate in (8, 12, 15, 20, 30):
        t = np.cumsum(rng.uniform(0.1, 0.15, 520)); t -= t[0]
        x = 60 + 20 * np.sin(2 * np.pi * rate / 60 * t) + rng.normal(0, 3, len(t))
        frames = [(tt, 0.2, True, 80, [0, 0, 0, 0, xx, 0, 0, 0, 0]) for tt, xx in zip(t, x)]
        w = breath_window(frames)
        assert w["accepted"] and abs(w["rate_bpm"] - rate) < 1.0, (rate, w)
    frames = [(tt, 0.2, False, 0, [0, 0, 0, 0, xx, 0, 0, 0, 0]) for tt, xx in zip(t, rng.normal(50, 5, len(t)))]
    assert not breath_window(frames)["accepted"]
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", default=os.environ.get("RUN_ID", "week1"))
    ap.add_argument("--data-dir", default="~/bench-data")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--mqtt-host", default="")
    ap.add_argument("--env-file", default="~/.config/desk-recorder.env")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    Derived(a).run()


if __name__ == "__main__":
    main()
