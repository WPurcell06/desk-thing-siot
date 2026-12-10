#!/usr/bin/env python3
"""Sample Pi and NAS load to CSV.

    analysis/.venv/bin/python eval/load_sampler.py --interval 10 --minutes 35 --out eval/load_30min.csv
    caffeinate -i nohup analysis/.venv/bin/python eval/load_sampler.py --interval 60 --until 09:00 --out eval/load_overnight.csv &

Pi (over one persistent SSH session running a small read-only loop; reconnects if it drops):
  CPU % (all cores, from /proc/stat deltas), load1, MemTotal/MemAvailable, swap used, SoC temperature,
  vcgencmd get_throttled bits (under-voltage now/seen, throttled now/seen), root disk used,
  per-process CPU % and RSS for the main services: recorder (hub/recorder.py), kiosk (bench / cage / WebKit), whoop_hr,
  everything else.
NAS (no SSH on the NAS; read through MongoDB as the project user): mongod resident memory, connections,
  insert rate, WiredTiger cache bytes, deskhub dataSize/storageSize/indexSize and samples count estimate.
  (Host CPU/temp of the NAS needs the Beszel dashboard login; not read here.)
An optional `--phase-file` is read every sample so a label (idle / normal / load) can be attached.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DATA_ROOT = Path(os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench")))
SSH = ["ssh", "-i", os.path.expanduser("~/.ssh/id_ed25519_bench"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
       "-o", "ServerAliveInterval=30", "pi@deskpi.local"]

PI_LOOP = r'''
import json, os, subprocess, sys, time
IV = float(sys.argv[1])
HZ = os.sysconf("SC_CLK_TCK"); NCPU = os.cpu_count()
GROUPS = [("recorder", ("recorder.py",)), ("whoop_hr", ("whoop_hr",)), ("whoop_api", ("whoop_api",)),
          ("kiosk", ("cage", "bench", "WebKit", "webkit"))]
def cpu():
    a = open("/proc/stat").readline().split()[1:]; a = list(map(int, a)); idle = a[3] + a[4]; return sum(a), idle
def procs():
    out = {}
    for p in os.listdir("/proc"):
        if not p.isdigit(): continue
        try:
            cmd = open("/proc/%s/cmdline" % p, "rb").read().replace(b"\0", b" ").decode("utf-8", "replace")
            st = open("/proc/%s/stat" % p).read().rsplit(")", 1)[1].split()
            ticks = int(st[11]) + int(st[12]); rss = int(st[21]) * 4096
        except Exception: continue
        g = "other"
        for name, keys in GROUPS:
            if any(k in cmd for k in keys): g = name; break
        out[p] = (g, ticks, rss)
    return out
def mem():
    m = {}
    for l in open("/proc/meminfo"):
        k, v = l.split(":"); m[k] = int(v.split()[0])
    return m
c0 = cpu(); p0 = procs(); t0 = time.time()
while True:
    time.sleep(IV)
    c1 = cpu(); p1 = procs(); t1 = time.time()
    dt_tot = c1[0] - c0[0]; busy = 100.0 * (1 - (c1[1] - c0[1]) / dt_tot) if dt_tot else 0
    g = {}
    for pid, (grp, ticks, rss) in p1.items():
        prev = p0.get(pid); d = ticks - prev[1] if prev and prev[0] == grp else 0
        cur = g.setdefault(grp, [0, 0]); cur[0] += d; cur[1] += rss
    m = mem()
    try: thr = int(subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True).stdout.split("=")[1], 16)
    except Exception: thr = -1
    try: temp = int(open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000
    except Exception: temp = None
    s = os.statvfs("/")
    rec = {"ts": t1, "cpu_pct": round(busy, 2), "load1": os.getloadavg()[0], "temp_c": temp,
           "mem_total_mb": m["MemTotal"] // 1024, "mem_avail_mb": m["MemAvailable"] // 1024,
           "swap_used_mb": (m["SwapTotal"] - m["SwapFree"]) // 1024, "throttled_hex": hex(thr),
           "uv_now": int(bool(thr & 1)), "throttled_now": int(bool(thr & 4)), "uv_seen": int(bool(thr & 0x10000)),
           "disk_used_gb": round((s.f_blocks - s.f_bavail) * s.f_frsize / 1e9, 2)}
    wall = t1 - t0
    for grp, (ticks, rss) in g.items():
        rec["cpu_%s" % grp] = round(100.0 * ticks / HZ / wall, 2)  # % of ONE core
        rec["rss_%s_mb" % grp] = round(rss / 1e6, 1)
    print(json.dumps(rec), flush=True)
    c0, p0, t0 = c1, p1, t1
'''


class Pi:
    def __init__(self, iv):
        self.iv = iv; self.p = None

    def start(self):
        self.p = subprocess.Popen(SSH + [f"python3 - {self.iv}"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.p.stdin.write(PI_LOOP); self.p.stdin.close()

    def read(self):
        if self.p is None or self.p.poll() is not None:
            self.start()
        line = self.p.stdout.readline()
        if not line:
            self.p = None; return None
        return json.loads(line)


class Nas:
    def __init__(self):
        from pymongo import MongoClient
        env = dict(l.strip().split("=", 1) for l in open(DATA_ROOT / "hub/deploy/.env.local") if "=" in l and not l.startswith("#"))
        self.c = MongoClient("192.0.2.10", 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"],
                             authSource="admin", serverSelectionTimeoutMS=5000)
        self.prev = None

    def read(self):
        try:
            s = self.c.admin.command("serverStatus")
            d = self.c.deskhub.command("dbStats")
            ins = s["opcounters"]["insert"]; now = time.time()
            rate = None
            if self.prev:
                rate = (ins - self.prev[0]) / (now - self.prev[1])
            self.prev = (ins, now)
            return {"nas_mongod_rss_mb": s["mem"]["resident"], "nas_mongo_conns": s["connections"]["current"],
                    "nas_mongo_insert_per_s": None if rate is None else round(rate, 2),
                    "nas_wt_cache_mb": round(s["wiredTiger"]["cache"]["bytes currently in the cache"] / 1e6, 1),
                    "nas_db_data_mb": round(d["dataSize"] / 1e6, 1), "nas_db_storage_mb": round(d["storageSize"] / 1e6, 1),
                    "nas_db_index_mb": round(d["indexSize"] / 1e6, 2)}
        except Exception as e:
            return {"nas_error": type(e).__name__}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=10)
    ap.add_argument("--minutes", type=float)
    ap.add_argument("--until", help="HH:MM Europe/London (next occurrence)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--phase-file")
    a = ap.parse_args()
    now = datetime.now(ZoneInfo("Europe/London"))
    if a.until:
        hh, mm = map(int, a.until.split(":"))
        end = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if end <= now:
            end += timedelta(days=1)
    else:
        end = now + timedelta(minutes=a.minutes or 30)
    pi, nas = Pi(a.interval), Nas()
    fields = None
    out = Path(a.out)
    f = open(out, "a", newline="")
    print(f"sampling every {a.interval}s until {end.isoformat()} -> {out}", flush=True)
    while datetime.now(ZoneInfo("Europe/London")) < end:
        r = pi.read()
        if r is None:
            time.sleep(5); continue
        r["iso_utc"] = datetime.fromtimestamp(r["ts"], timezone.utc).isoformat(timespec="seconds")
        r.update(nas.read())
        if a.phase_file and os.path.exists(a.phase_file):
            r["phase"] = open(a.phase_file).read().strip()
        if fields is None:
            fields = ["iso_utc", "ts", "phase"] + sorted(k for k in r if k not in ("iso_utc", "ts", "phase")) + \
                     [f"{p}_{g}" for g in ("recorder", "kiosk", "whoop_hr", "whoop_api", "other") for p in ("cpu",)]
            fields += [f"rss_{g}_mb" for g in ("recorder", "kiosk", "whoop_hr", "whoop_api", "other")]
            fields = list(dict.fromkeys(fields))
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            if out.stat().st_size == 0:
                w.writeheader()
        w.writerow(r); f.flush()
    print("done", flush=True)


if __name__ == "__main__":
    main()
