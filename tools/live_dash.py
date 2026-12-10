"""Live local dashboard of the data run, read straight from MongoDB on the NAS.

    .venv/bin/python tools/live_dash.py            # then open http://127.0.0.1:8770
    .venv/bin/python tools/live_dash.py --host nas.local --port 8770

Read-only. Binds to 127.0.0.1 only, so MongoDB is never exposed beyond this Mac. Credentials come from
hub/deploy/.env.local (MONGO_USER, MONGO_PASSWORD), the same file the health check uses.
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from health_check import load_env  # noqa: E402

SOURCES = ["radar", "light", "lamp", "health", "mac", "label", "calendar"]
HTML = os.path.join(ROOT, "tools", "live_dash.html")


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def ms(d):
    return int(d.replace(tzinfo=dt.timezone.utc).timestamp() * 1000) if d else None


class Data:
    def __init__(self, host, env_file):
        import pymongo
        env = load_env(env_file)
        self.client = pymongo.MongoClient(host, 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"],
                                          authSource="admin", serverSelectionTimeoutMS=6000)
        self.col = self.client.deskhub.samples
        self.totals = {"counts": None, "at": None, "first": None}
        self.cache = {}
        self.lock = threading.Lock()
        threading.Thread(target=self._totals_loop, daemon=True).start()
        threading.Thread(target=self._warm_loop, daemon=True).start()

    # The long windows take 5 to 20 s to aggregate, so keep them warm for clicks during a demo.
    def _warm_loop(self):
        while True:
            for mins in (360, 1440):
                try:
                    val = self.series(mins)
                    with self.lock:
                        self.cache["s%d" % mins] = (time.time(), val)
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(90)

    # Whole-run totals are a full scan, so they run in the background every 5 minutes.
    def _totals_loop(self):
        while True:
            try:
                t = time.time()
                rows = self.col.aggregate([{"$group": {"_id": "$source", "n": {"$sum": 1},
                                                       "first": {"$min": "$ts"}, "last": {"$max": "$ts"}}}], allowDiskUse=True)
                counts, last, first = {}, {}, None
                for r in rows:
                    counts[r["_id"]] = r["n"]
                    last[r["_id"]] = ms(r["last"])
                    first = r["first"] if first is None or r["first"] < first else first
                self.totals = {"counts": counts, "last": last, "at": ms(utcnow()), "first": ms(first),
                               "took_s": round(time.time() - t, 1)}
            except Exception as e:  # noqa: BLE001
                self.totals["error"] = str(e)[:200]
            time.sleep(300)

    def cached(self, key, ttl, fn):
        now = time.time()
        with self.lock:
            hit = self.cache.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]
        val = fn()
        with self.lock:
            self.cache[key] = (now, val)
        return val

    def live(self):
        out, now = {}, utcnow()
        recent = now - dt.timedelta(minutes=10)  # bounded, so sparse sources do not scan the whole run
        for src in ("radar", "light", "lamp", "health", "mac"):
            d = self.col.find_one({"source": src, "ts": {"$gte": recent}}, {"_id": 0, "meta": 0}, sort=[("ts", -1)])
            if not d:
                continue
            v = d.get("value", {})
            out[src] = {"ts": ms(d["ts"]), "age_s": round((now - d["ts"]).total_seconds(), 1), "value": v,
                        "latency_ms": round((d["ts_ingest"] - d["ts_sensor"]) * 1000, 1)
                        if d.get("ts_ingest") and d.get("ts_sensor") else None,
                        "hops": [h["name"] for h in d.get("hops", [])]}
        since = now - dt.timedelta(seconds=60)
        rate = {}
        for src in ("radar", "light", "health", "mac"):
            rate[src] = self.col.count_documents({"source": src, "ts": {"$gte": since}}) / 60.0
        return {"now": ms(now), "sources": out, "rate_hz": rate, "totals": self.totals}

    def series(self, mins):
        now = utcnow()
        since = now - dt.timedelta(minutes=mins)
        bin_ms = max(1000, int(mins * 60 * 1000 / 240))
        bucket = {"$toDate": {"$subtract": [{"$toLong": "$ts"}, {"$mod": [{"$toLong": "$ts"}, bin_ms]}]}}

        def agg(src, group):
            g = {"_id": bucket}
            g.update(group)
            rows = self.col.aggregate([{"$match": {"source": src, "ts": {"$gte": since}}}, {"$group": g},
                                       {"$sort": {"_id": 1}}], allowDiskUse=True)
            res = []
            for r in rows:
                r["t"] = ms(r.pop("_id"))
                res.append(r)
            return res

        radar = agg("radar", {"dist": {"$avg": {"$cond": ["$value.presence", "$value.dist_cm", None]}},
                              "presence": {"$avg": {"$cond": ["$value.presence", 1, 0]}},
                              "move": {"$avg": "$value.energy_move"}, "still": {"$avg": "$value.energy_still"},
                              "n": {"$sum": 1}})
        light = agg("light", {"lux": {"$avg": "$value.lux"}, "cct": {"$avg": "$value.cct"}, "n": {"$sum": 1}})
        health = agg("health", {"temp": {"$avg": "$value.temp_c"}, "load": {"$avg": "$value.load1"},
                                "mem": {"$avg": "$value.mem_available_mb"},
                                "uv": {"$max": {"$cond": ["$value.throttled.under_voltage_now", 1, 0]}}})
        mac = agg("mac", {"state": {"$last": "$value.auto_state"}, "cat": {"$last": "$value.category"}})
        lamp_q = {"source": "lamp", "ts": {"$gte": since}}
        lamp = [{"t": ms(d["ts"]), **d["value"]} for d in self.col.find(lamp_q, {"ts": 1, "value": 1}).sort("ts", 1).limit(5000)]
        before = self.col.find_one({"source": "lamp", "ts": {"$lt": since}}, {"ts": 1, "value": 1}, sort=[("ts", -1)])
        if before:
            lamp.insert(0, {"t": ms(since), **before["value"]})
        labels = [{"t": ms(d["ts"]), **d["value"]} for d in
                  self.col.find({"source": "label", "ts": {"$gte": since}}, {"ts": 1, "value": 1}).sort("ts", 1)]
        return {"from": ms(since), "to": ms(now), "bin_ms": bin_ms, "radar": radar, "light": light,
                "health": health, "mac": mac, "lamp": lamp, "labels": labels}


class Stream:
    """Subscribes to desk/# on the NAS broker and fans each message out to the browsers over Server-Sent Events."""

    def __init__(self, host, port, env):
        import paho.mqtt.client as mqtt
        self.clients = []
        self.lock = threading.Lock()
        self.connected = False
        self.count = 0
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="deskhub-live-dash-%d" % os.getpid())
        c.username_pw_set(env["MQTT_USER"], env["MQTT_PASSWORD"])
        c.on_connect = self._on_connect
        c.on_disconnect = lambda *a: setattr(self, "connected", False)
        c.on_message = self._on_message
        c.connect_async(host, port, keepalive=30)
        c.loop_start()
        self.client = c

    def _on_connect(self, c, userdata, flags, rc, props=None):
        self.connected = not rc.is_failure if hasattr(rc, "is_failure") else rc == 0
        c.subscribe("desk/#", qos=0)

    def _on_message(self, c, userdata, msg):
        try:
            env = json.loads(msg.payload)
        except ValueError:
            return
        if not isinstance(env, dict) or "source" not in env:
            return
        self.count += 1
        v = env.get("value", {})
        if env["source"] == "calendar":
            v = {"events": len(v.get("events", []))}  # never pass titles or times on, only a count
        out = {"source": env["source"], "signal": env.get("signal"), "t": env.get("ts_sensor"), "value": v,
               "rx": time.time()}
        line = ("data: %s\n\n" % json.dumps(out)).encode()
        with self.lock:
            for q in self.clients:
                q.append(line)

    def subscribe(self):
        q = []
        with self.lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)


def built():
    rows = []
    with open(os.path.join(ROOT, "logbook", "desk-hub-logbook.csv"), newline="") as fh:
        for r in csv.DictReader(fh):
            rows.append({"entry": r["Entry"], "date": r["Date"], "area": r["Area"], "type": r["Type"],
                         "result": r["Result"], "numbers": r["Numbers"]})
    return rows


def make_handler(data, stream):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json"):
            b = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            u = urlparse(self.path)
            try:
                if u.path in ("/", "/index.html"):
                    with open(HTML, "rb") as fh:
                        return self.send(200, fh.read(), "text/html; charset=utf-8")
                if u.path == "/api/stream":
                    return self.stream()
                if u.path == "/api/live":
                    return self.send(200, json.dumps(data.cached("live", 1.5, data.live)))
                if u.path == "/api/series":
                    mins = int(parse_qs(u.query).get("mins", ["60"])[0])
                    mins = min(max(mins, 5), 60 * 24 * 7)
                    ttl = 10 if mins <= 60 else 180
                    return self.send(200, json.dumps(data.cached("s%d" % mins, ttl, lambda: data.series(mins))))
                if u.path == "/api/built":
                    return self.send(200, json.dumps(built()))
                return self.send(404, '{"error":"not found"}')
            except Exception as e:  # noqa: BLE001
                return self.send(503, json.dumps({"error": str(e)[:300]}))

        def stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            q = stream.subscribe()
            last_status = 0
            try:
                while True:
                    if q:
                        with stream.lock:
                            batch, q[:] = b"".join(q), []
                        self.wfile.write(batch)
                        self.wfile.flush()
                    now = time.time()
                    if now - last_status > 2:
                        self.wfile.write(("event: status\ndata: %s\n\n" % json.dumps(
                            {"mqtt": stream.connected, "count": stream.count})).encode())
                        self.wfile.flush()
                        last_status = now
                    time.sleep(0.05)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                stream.unsubscribe(q)
    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.environ.get("NAS_HOST", "nas"), help="MongoDB host (Tailscale name works off the home LAN)")
    ap.add_argument("--env-file", default=os.path.join(ROOT, "hub", "deploy", ".env.local"))
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--mqtt-port", type=int, default=1883)
    a = ap.parse_args()
    data = Data(a.host, a.env_file)
    stream = Stream(a.host, a.mqtt_port, load_env(a.env_file))
    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(data, stream))
    print("Desk Hub live dashboard on http://127.0.0.1:%d (MongoDB %s)" % (a.port, a.host), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
