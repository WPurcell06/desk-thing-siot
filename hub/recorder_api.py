"""Read-only local data service for the recorder: a rolling history of every variable, served as JSON.

The kiosk (and any browser on the Pi) reads this instead of opening the sensors itself, so the kiosk can stay on while the
recorder owns the XIAO. Nothing here can write to the sensors or the files.

    GET /api/status                      run id, uptime, counters, rates, last values, throttle flags
    GET /api/variables                   the catalogue: name, label, group, unit
    GET /api/series?vars=a,b&seconds=300 aligned series ending now; step is chosen to give about 300 points

Camera (the one exception to read-only: it asks the recorder, which owns the XIAO, to use the camera). The camera is
off unless one of these needs it, and switches itself off afterwards.
    POST /api/cam/snap?tag=postit&servo=512   full-res still; waits for it (~3-6 s) and returns its sidecar JSON
                                              (servo, position, note, trigger, corners are stored in its meta)
    POST /api/cam/preview?on=1|0              live QVGA preview for aiming; stops itself 20 s after the last frame fetch
    GET  /api/cam/frame.jpg                   latest live frame (keeps the preview alive)
    GET  /api/cam/taps?since=T                mic events after T: {"type":"tap","n":2,...} double taps (fw 0.4.0)
    GET  /api/cam/micstream?since=T           spectrogram lines after T (fw 0.5.0 `mic stream on`, for labelling)
    POST /api/cam/mic?cmd=debug%20on          send a `mic ...` command (debug on|off, thr P R, gap MIN MAX, ?)
    GET  /api/cam/status                      state, counters, last error
    GET  /api/cam/snaps?limit=50              newest saved stills (sidecars)
    GET  /api/cam/snaps/<file>.jpg            one saved still

Dial (the kiosk reads the encoder on the Pi's GPIO; the mic hears its detent clicks as knocks):
    POST /api/dial                            the kiosk reports a dial turn/press (rate-limited by the kiosk to 5/s)
    GET  /api/cam/taps also returns "dials": dial event times from 10 s before `since`, so the watcher can drop taps
                                              that were really the dial

Bound to 127.0.0.1 by default. History is kept as one-second means (3 hours), so memory stays small on a Pi 3.
Standard library only, Python 3.9 compatible.
"""
import json
import math
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

KEEP_SECONDS = 3 * 3600
STATE_CODE = {"none": 0, "still": 1, "moving": 2, "both": 3}

# name -> (group, label, unit)
CATALOGUE = {
    "presence": ("radar", "Presence", "0/1"),
    "state_code": ("radar", "State code", "code"),
    "dist_cm": ("radar", "Distance", "cm"),
    "energy_move": ("radar", "Moving energy", ""),
    "energy_still": ("radar", "Still energy", ""),
    "dist_move_cm": ("radar", "Moving distance", "cm"),
    "dist_still_cm": ("radar", "Still distance", "cm"),
    "lux": ("light", "Illuminance", "lux"),
    "cct": ("light", "Colour temperature", "K"),
    "x": ("light", "Chromaticity x", ""),
    "y": ("light", "Chromaticity y", ""),
    "ch0": ("light", "Channel 0", "counts"),
    "ch1": ("light", "Channel 1", "counts"),
    "ch2": ("light", "Channel 2", "counts"),
    "ch3": ("light", "Channel 3", "counts"),
    "temp_c": ("system", "CPU temperature", "C"),
    "load1": ("system", "Load (1 min)", ""),
    "mem_available_mb": ("system", "Memory available", "MB"),
    "disk_free_gb": ("system", "Disk free", "GB"),
    "under_voltage": ("system", "Under-voltage now", "0/1"),
    "throttled": ("system", "Throttled now", "0/1"),
    "lamp_on": ("lamp", "Lamp on", "0/1"),
    "lamp_brightness": ("lamp", "Lamp brightness", "0-255"),
    "lamp_cct": ("lamp", "Lamp colour temperature", "K"),
}
HOLD = {"lamp_on", "lamp_brightness", "lamp_cct"}     # state variables: the value holds until the next change
for _i in range(9):
    CATALOGUE["gate_still_%d" % _i] = ("gates", "Still gate %d" % _i, "")
    CATALOGUE["gate_move_%d" % _i] = ("gates", "Moving gate %d" % _i, "")


def extract(env):
    """List of (variable name, number) found in one envelope."""
    out = []
    src, v = env.get("source"), env.get("value") or {}
    if src == "radar":
        out.append(("presence", 1.0 if v.get("presence") else 0.0))
        out.append(("state_code", float(STATE_CODE.get(v.get("state"), 0))))
        for k in ("dist_cm", "energy_move", "energy_still", "dist_move_cm", "dist_still_cm"):
            if isinstance(v.get(k), (int, float)):
                out.append((k, float(v[k])))
        for kind in ("still", "move"):
            for i, g in enumerate(v.get("gate_" + kind) or []):
                if isinstance(g, (int, float)) and i < 9:
                    out.append(("gate_%s_%d" % (kind, i), float(g)))
    elif src == "light":
        for k in ("lux", "cct", "x", "y"):
            if isinstance(v.get(k), (int, float)):
                out.append((k, float(v[k])))
        for i, c in enumerate(v.get("ch") or []):
            if isinstance(c, (int, float)) and i < 4:
                out.append(("ch%d" % i, float(c)))
    elif src == "lamp":
        if v.get("on") is not None:
            out.append(("lamp_on", 1.0 if v.get("on") else 0.0))
        for k, name in (("brightness", "lamp_brightness"), ("color_temp", "lamp_cct")):
            if isinstance(v.get(k), (int, float)):
                out.append((name, float(v[k])))
    elif src == "health":
        for k in ("temp_c", "load1", "mem_available_mb", "disk_free_gb"):
            if isinstance(v.get(k), (int, float)):
                out.append((k, float(v[k])))
        th = v.get("throttled") or {}
        if th:
            out.append(("under_voltage", 1.0 if th.get("under_voltage_now") else 0.0))
            out.append(("throttled", 1.0 if th.get("throttled_now") else 0.0))
    return out


class Aggregator:
    """One-second mean buckets per variable, kept for keep seconds, plus the latest value and a message counter per source."""
    def __init__(self, keep=KEEP_SECONDS):
        self.keep = keep
        self.lock = threading.Lock()
        self.buckets = {}      # name -> deque of [second, sum, n]
        self.last = {}         # name -> (t, value)
        self.recent = deque()  # (t, source) of recent messages, for rates
        self.last_env = {}     # source -> latest envelope (small)

    def add_env(self, env):
        t = env.get("ts_sensor") or time.time()
        with self.lock:
            self.recent.append((t, env.get("source")))
            cutoff = t - 30
            while self.recent and self.recent[0][0] < cutoff:
                self.recent.popleft()
            self.last_env[env.get("source")] = {"ts": t, "seq": env.get("seq")}
            for name, val in extract(env):
                self._add_locked(name, t, val)

    def add(self, name, t, val):
        with self.lock:
            self._add_locked(name, t, val)

    def _add_locked(self, name, t, val):
        sec = int(t)
        dq = self.buckets.setdefault(name, deque())
        if dq and dq[-1][0] == sec:
            dq[-1][1] += val
            dq[-1][2] += 1
        else:
            dq.append([sec, val, 1])
            cutoff = sec - self.keep
            while dq and dq[0][0] < cutoff:
                dq.popleft()
        self.last[name] = (t, val)

    def rate(self, source, window=10.0, now=None):
        now = time.time() if now is None else now
        with self.lock:
            n = sum(1 for t, s in self.recent if s == source and t >= now - window)
        return round(n / window, 2)

    def series(self, names, seconds, now=None, points=300):
        """Aligned series ending at now. Returns {end, step, n, series:{name:[value or None]}}."""
        now = time.time() if now is None else now
        seconds = max(5, min(int(seconds), self.keep))
        step = max(1, int(math.ceil(seconds / float(points))))
        n = int(math.ceil(seconds / float(step)))
        end_sec = int(now)
        start_sec = end_sec - n * step + 1
        out = {}
        with self.lock:
            for name in names:
                acc = [[0.0, 0] for _ in range(n)]
                for sec, s, c in self.buckets.get(name, ()):
                    if sec < start_sec or sec > end_sec:
                        continue
                    idx = (sec - start_sec) // step
                    if 0 <= idx < n:
                        acc[idx][0] += s
                        acc[idx][1] += c
                vals = [round(a[0] / a[1], 4) if a[1] else None for a in acc]
                if name in HOLD:
                    carry = None
                    for sec, s_, c_ in self.buckets.get(name, ()):
                        if sec < start_sec:
                            carry = s_ / c_
                    for i, x in enumerate(vals):
                        if x is None:
                            vals[i] = carry
                        else:
                            carry = x
                out[name] = vals
        return {"end": end_sec, "step": step, "n": n, "series": out}

    def latest(self):
        with self.lock:
            return {k: {"t": t, "v": v} for k, (t, v) in self.last.items()}


class Handler(BaseHTTPRequestHandler):
    server_version = "deskhub-recorder"

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_jpeg(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self):
        try:
            u = urlparse(self.path)
            q = parse_qs(u.query)
            srv = self.server
            if u.path == "/healthz":
                return self._send(200, {"ok": True})
            if u.path == "/api/variables":
                return self._send(200, {"variables": [{"name": k, "group": g, "label": l, "unit": un} for k, (g, l, un) in CATALOGUE.items()]})
            if u.path == "/api/status":
                st = dict(srv.status_fn()) if srv.status_fn else {}
                st["now"] = time.time()
                st["rates"] = {s: srv.agg.rate(s) for s in ("radar", "light", "health")}
                st["last"] = srv.agg.latest()
                return self._send(200, st)
            if u.path == "/api/dial":
                with srv.dial_lock:
                    return self._send(200, {"now": time.time(), "dials": list(srv.dials)})
            cam = srv.camera
            if u.path.startswith("/api/cam/") and cam is None:
                return self._send(503, {"error": "no camera in this recorder"})
            if u.path == "/api/cam/status":
                return self._send(200, cam.status())
            if u.path == "/api/cam/frame.jpg":
                cam.want_preview()
                f = cam.latest_frame()
                if not f or time.time() - f[0] > 3:
                    return self._send(204, {})
                return self._send_jpeg(bytes(f[3]))
            if u.path == "/api/cam/taps":
                since = float(q.get("since", ["0"])[0])
                with srv.dial_lock:
                    dials = [d for d in srv.dials if d >= min(since, time.time()) - 10]
                return self._send(200, {"now": time.time(), "mic": cam.mic, "events": cam.taps_since(since),
                                        "dials": dials})
            if u.path == "/api/cam/micstream":
                return self._send(200, {"now": time.time(),
                                        "lines": cam.micstream_since(float(q.get("since", ["0"])[0]))})
            if u.path == "/api/cam/snaps":
                return self._send(200, {"snaps": cam.list_snaps(int(q.get("limit", ["50"])[0]))})
            if u.path.startswith("/api/cam/snaps/"):
                p = cam.snap_path(u.path.rsplit("/", 1)[1])
                if not p:
                    return self._send(404, {"error": "no such snapshot"})
                with open(p, "rb") as fh:
                    return self._send_jpeg(fh.read())
            if u.path == "/api/postit/reads":
                # post-it reads pushed by the reader (postits/dashboard.py) for the kiosk; seq-ordered, newest last
                since = int(q.get("since", ["0"])[0] or 0)
                with srv.reads_lock:
                    return self._send(200, {"seq": srv.reads_seq, "reads": [r for r in srv.reads if r["seq"] > since]})
            if u.path == "/api/series":
                names = [n for n in (q.get("vars", [""])[0]).split(",") if n in CATALOGUE][:12]
                seconds = int(float(q.get("seconds", ["300"])[0]))
                return self._send(200, srv.agg.series(names, seconds))
            self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            self._send(500, {"error": str(e)})


    def do_POST(self):
        try:
            u = urlparse(self.path)
            q = parse_qs(u.query)
            srv = self.server
            if u.path == "/api/postit/read":
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 64000:
                    return self._send(400, {"error": "body must be 1..64000 bytes of JSON"})
                body = json.loads(self.rfile.read(n))
                with srv.reads_lock:
                    srv.reads_seq += 1
                    body["seq"], body["received"] = srv.reads_seq, time.time()
                    srv.reads.append(body)
                    del srv.reads[:-20]
                return self._send(200, {"ok": True, "seq": srv.reads_seq})
            if u.path == "/api/dial":
                with srv.dial_lock:
                    srv.dials.append(time.time())
                return self._send(200, {"ok": True})
            cam = self.server.camera
            if cam is None:
                return self._send(503, {"error": "no camera in this recorder"})
            if u.path == "/api/cam/snap":
                meta = {}
                for k in ("servo", "position", "note", "trigger", "corners"):
                    if k in q:
                        v = q[k][0][:160]
                        meta[k] = int(v) if v.lstrip("-").isdigit() else v
                r = cam.request_snap(q.get("tag", ["snap"])[0], meta)
                return self._send(200 if r.get("ok") else 502, r)
            if u.path == "/api/cam/mic":
                cam.mic_command("mic " + q.get("cmd", ["?"])[0].strip())
                return self._send(200, {"ok": True})
            if u.path == "/api/cam/preview":
                if q.get("on", ["1"])[0] in ("0", "false", "off"):
                    cam.stop_preview()
                else:
                    cam.want_preview()
                return self._send(200, cam.status())
            self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            self._send(500, {"error": str(e)})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, agg, status_fn=None, camera=None):
        super().__init__(addr, Handler)
        self.agg, self.status_fn, self.camera = agg, status_fn, camera
        self.reads, self.reads_seq, self.reads_lock = [], 0, threading.Lock()   # post-it reads for the kiosk (memory only)
        self.dials, self.dial_lock = deque(maxlen=200), threading.Lock()         # dial event times from the kiosk


def start(agg, status_fn=None, bind="127.0.0.1", port=8765, camera=None):
    """Start the service in a daemon thread. Returns the server, or None if it could not start (recording is unaffected)."""
    try:
        srv = Server((bind, port), agg, status_fn, camera)
    except OSError as e:
        print("data service not started: %s" % e, flush=True)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
