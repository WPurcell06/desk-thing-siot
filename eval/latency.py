#!/usr/bin/env python3
"""Per-hop latency of the Desk Thing system, reproducible.

Run from the Mac on the home LAN (uses the analysis venv for numpy/pymongo):

    analysis/.venv/bin/python eval/latency.py            # n=30 per hop
    analysis/.venv/bin/python eval/latency.py --n 50

Hops measured (each n samples, spaced ~0.25-0.5 s apart):
  mac->pi    ICMP ping; recorder API GET /api/status through an SSH local forward (the API binds 127.0.0.1 on the Pi)
  pi-local   recorder API GET /api/status from the Pi itself (service time without the network)
  mac->nas   ICMP ping; Hub API GET /api/health (gsd-api :8787, LAN); MongoDB `ping` command; MongoDB insert_one (acknowledged)
  pi->nas    ICMP ping from the Pi; TCP connect to 1883 and 27017; MQTT QoS1 publish -> PUBACK round trip
  external   HTTPS through the Cloudflare tunnel (ha.example.com -> NAS Home Assistant, full origin round trip);
             gsd.example.com/api/health without a service token is answered by Cloudflare Access at the edge (edge only)
  pipeline   sensor -> recorder -> ingest -> MongoDB from the hop stamps already in stored radar frames (last 30 and last 10 min)
  kiosk      age of the newest radar value served by /api/status (Pi clock both ends) = sensor-to-kiosk data latency

Outputs: eval/latency_raw.csv (every sample) and eval/latency_summary.json (median, p95, min, max, bootstrap 95% CI of the median).
Secrets are read from hub/deploy/.env.local (Mac) and ~/.config/desk-recorder.env (Pi) and never printed.
"""
import argparse
import csv
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
import ssl
from datetime import datetime, timezone, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "eval"
DATA_ROOT = Path(os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench")))  # git-ignored secrets and data live in the main checkout
PI = "pi@deskpi.local"
SSH = ["ssh", "-i", os.path.expanduser("~/.ssh/id_ed25519_bench"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
NAS = "192.0.2.10"
rows = []


def add(hop, metric, ms, note=""):
    rows.append({"t": time.time(), "hop": hop, "metric": metric, "ms": round(float(ms), 3), "note": note})


def boot_ci(x, reps=5000, seed=0):
    x = np.asarray(x, float)
    rng = np.random.default_rng(seed)
    meds = np.median(rng.choice(x, (reps, len(x)), replace=True), axis=1)
    return float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))


def ping(host, n, hop, via=None):
    cmd = ["ping", "-c", str(n), "-i", "0.3", host]
    out = subprocess.run((via + [" ".join(cmd)]) if via else cmd, capture_output=True, text=True, timeout=120).stdout
    vals = [float(v) for v in re.findall(r"time=([\d.]+) ms", out)]
    for v in vals:
        add(hop, "icmp_ping", v)
    return vals


def http_get(url, n, hop, metric, headers=None, ctx=None):
    for _ in range(n):
        req = urllib.request.Request(url, headers=headers or {"User-Agent": "desk-eval/1"})
        t0 = time.perf_counter()
        code = None
        try:
            with urllib.request.urlopen(req, timeout=10, context=ctx) as r:
                r.read(); code = r.status
        except urllib.error.HTTPError as e:
            e.read(); code = e.code
        except Exception as e:  # noqa
            code = f"err:{type(e).__name__}"
        add(hop, metric, (time.perf_counter() - t0) * 1000, f"status={code}")
        time.sleep(0.3)


def mongo(n):
    from pymongo import MongoClient
    env = dict(l.strip().split("=", 1) for l in open(DATA_ROOT / "hub/deploy/.env.local") if "=" in l and not l.startswith("#"))
    c = MongoClient(NAS, 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"], authSource="admin",
                    serverSelectionTimeoutMS=5000)
    c.admin.command("ping")  # warm the connection pool
    for _ in range(n):
        t0 = time.perf_counter(); c.admin.command("ping"); add("mac->nas", "mongo_ping_cmd", (time.perf_counter() - t0) * 1000)
        time.sleep(0.2)
    coll = c["eval_scratch"]["latency_probe"]  # separate scratch db, dropped afterwards
    for i in range(n):
        t0 = time.perf_counter(); coll.insert_one({"i": i, "t": time.time()})
        add("mac->nas", "mongo_insert_ack", (time.perf_counter() - t0) * 1000)
        time.sleep(0.2)
    c.drop_database("eval_scratch")
    # stored pipeline latency from hop stamps
    now = datetime.now(timezone.utc)
    docs = list(c.deskhub.samples.find({"source": "radar", "ts": {"$gt": now - timedelta(minutes=10)}},
                                       {"ts_sensor": 1, "hops": 1, "ts_ingest": 1}).sort("ts", -1).limit(6000))
    for k, d in enumerate(docs):
        h = {x["name"]: x["t"] for x in d.get("hops", [])}
        if "recorder" in h and "ingest" in h:
            tag = "last30" if k < n else "last10min"
            add("pipeline", "recorder_to_ingest", (h["ingest"] - h["recorder"]) * 1000, tag)
            add("pipeline", "sensor_to_ingest", (h["ingest"] - d["ts_sensor"]) * 1000, tag)
    return len(docs)


PI_SCRIPT = r'''
import json, socket, subprocess, time, re, os, urllib.request, threading
N = int(os.environ.get("N", "30")); out = []
def add(m, ms, note=""): out.append({"metric": m, "ms": ms, "note": note})
p = subprocess.run(["ping", "-c", str(N), "-i", "0.3", "192.0.2.10"], capture_output=True, text=True).stdout
for v in re.findall(r"time=([\d.]+) ms", p): add("icmp_ping", float(v))
for port in (1883, 27017):
    for _ in range(N):
        s = socket.socket(); s.settimeout(3); t0 = time.perf_counter()
        try: s.connect(("192.0.2.10", port)); add("tcp_connect_%d" % port, (time.perf_counter() - t0) * 1000)
        except Exception as e: add("tcp_connect_%d" % port, float("nan"), type(e).__name__)
        finally: s.close()
        time.sleep(0.1)
for _ in range(N):
    t0 = time.perf_counter(); r = urllib.request.urlopen("http://127.0.0.1:8765/api/status", timeout=5); b = r.read()
    t1 = time.time(); add("api_status_local", (time.perf_counter() - t0) * 1000)
    d = json.loads(b); last = d.get("last", {}).get("dist_cm", {})
    if last: add("kiosk_data_age", (d["now"] - last["t"]) * 1000, "server-now minus newest radar t")
    time.sleep(0.37)
# MQTT QoS1 publish -> PUBACK, using the recorder's own login file
env = {}
for l in open(os.path.expanduser("~/.config/desk-recorder.env")):
    if "=" in l and not l.startswith("#"): k, v = l.strip().split("=", 1); env[k.replace("export ", "")] = v.strip("'\"")
user = env.get("MQTT_USER") or env.get("DESK_MQTT_USER"); pw = env.get("MQTT_PASSWORD") or env.get("MQTT_PASS") or env.get("DESK_MQTT_PASSWORD")
try:
    import paho.mqtt.client as mqtt
    try: c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="eval-latency")
    except AttributeError: c = mqtt.Client(client_id="eval-latency")
    if user: c.username_pw_set(user, pw)
    acks = {}; ev = threading.Event()
    def on_pub(cl, ud, mid, *a): acks[mid] = time.perf_counter(); ev.set()
    c.on_publish = on_pub
    c.connect("192.0.2.10", 1883, 30); c.loop_start(); time.sleep(1)
    for i in range(N):
        ev.clear(); t0 = time.perf_counter(); info = c.publish("eval/latency_probe", b"x", qos=1)
        ev.wait(3); t1 = acks.get(info.mid)
        add("mqtt_qos1_puback", (t1 - t0) * 1000 if t1 else float("nan"))
        time.sleep(0.2)
    c.loop_stop(); c.disconnect()
except Exception as e:
    add("mqtt_qos1_puback", float("nan"), "error " + type(e).__name__)
print(json.dumps(out))
'''


def pi_side(n):
    r = subprocess.run(SSH + [PI, f"N={n} ~/recorder-venv/bin/python -"], input=PI_SCRIPT, capture_output=True, text=True, timeout=300)
    if r.returncode:
        print("pi side failed:", r.stderr[-400:], file=sys.stderr); return
    for d in json.loads(r.stdout.strip().splitlines()[-1]):
        hop = "kiosk" if d["metric"] == "kiosk_data_age" else ("pi-local" if d["metric"] == "api_status_local" else "pi->nas")
        add(hop, d["metric"], d["ms"], d["note"])


def mac_to_pi_api(n):
    port = 18765
    tun = subprocess.Popen(SSH + ["-N", "-L", f"{port}:127.0.0.1:8765", PI])
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), 0.5).close(); break
            except OSError:
                time.sleep(0.2)
        http_get(f"http://127.0.0.1:{port}/api/status", 1, "warmup", "x")
        rows.pop()
        http_get(f"http://127.0.0.1:{port}/api/status", n, "mac->pi", "api_status_via_ssh_tunnel")
    finally:
        tun.terminate()


def summarise():
    import collections
    g = collections.defaultdict(list)
    for r in rows:
        if not np.isnan(r["ms"]):
            key = (r["hop"], r["metric"], r["note"] if r["note"] in ("last30", "last10min") else "")
            g[key].append(r["ms"])
    out = []
    for (hop, metric, tag), v in sorted(g.items()):
        v = np.asarray(v)
        lo, hi = boot_ci(v)
        out.append({"hop": hop, "metric": metric + (f" ({tag})" if tag else ""), "n": int(len(v)),
                    "median_ms": round(float(np.median(v)), 2), "ci95_median": [round(lo, 2), round(hi, 2)],
                    "p95_ms": round(float(np.percentile(v, 95)), 2), "min_ms": round(float(v.min()), 2),
                    "max_ms": round(float(v.max()), 2)})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=30)
    a = ap.parse_args()
    n = a.n
    started = datetime.now(timezone.utc).isoformat()
    print("mac->pi ping"); ping("deskpi.local", n, "mac->pi")
    print("mac->pi api"); mac_to_pi_api(n)
    print("mac->nas ping"); ping(NAS, n, "mac->nas")
    print("mac->nas hub api"); http_get(f"http://{NAS}:8787/api/health", n, "mac->nas", "hub_api_health")
    print("mac->nas mongo + pipeline"); mongo(n)
    print("pi side"); pi_side(n)
    print("external"); http_get("https://ha.example.com/manifest.json", n, "external", "tunnel_https_ha_origin")
    http_get("https://gsd.example.com/api/health", n, "external", "tunnel_https_gsd_access_edge")
    with open(OUT / "latency_raw.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["t", "hop", "metric", "ms", "note"]); w.writeheader(); w.writerows(rows)
    summ = summarise()
    json.dump({"started_utc": started, "n_per_hop": n, "host": socket.gethostname(), "summary": summ},
              open(OUT / "latency_summary.json", "w"), indent=1)
    print(f"{'hop':10} {'metric':40} {'n':>5} {'median':>8} {'95% CI':>18} {'p95':>8} {'min':>7} {'max':>8}")
    for s in summ:
        print(f"{s['hop']:10} {s['metric']:40} {s['n']:5d} {s['median_ms']:8.2f} {str(s['ci95_median']):>18} {s['p95_ms']:8.2f} {s['min_ms']:7.2f} {s['max_ms']:8.2f}")


if __name__ == "__main__":
    main()
