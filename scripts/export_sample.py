#!/usr/bin/env python3
"""Build the public sample data set in data/sample/ from the raw recorder files.

    python3 scripts/export_sample.py --src /path/to/data/raw/pi/week1 [--out data/sample] [--day N]

Input: the hourly JSONL files the Pi recorder writes (radar-YYYYMMDDHH.jsonl, light-..., lamp-...,
health-..., events-...), all in the hub envelope format (hub/envelope.py).

Output (all derived, no free text, no camera images, no post-it text, no Mac activity, no
calendar, no wearable/health data; only the desk sensors and the Pi's own device health):

  desk_state_15min.csv        every 15-minute bin of the run: radar presence/state fractions,
                              distance, ambient light, lamp state
  daily_summary.csv           one row per recorded day
  day_sample/radar_1hz.csv.gz one full day of radar at 1 Hz (last frame in each second)
  day_sample/light_1hz.csv.gz the same day of ambient light at 1 Hz
  day_sample/lamp_state.csv   every lamp state change that day
  replay/replay_10min.jsonl   10 minutes of raw envelopes (radar, light, lamp) for
                              `python3 hub/ingest.py --file ...`

Timestamps are made relative: days become a day index (0 = first day of the run) and the
replay file is shifted so it starts at 2000-01-01T00:00:00Z. Time of day (UTC, which equals
UK local time for this run) is kept because it is what the analysis is about.
Standard library only, Python 3.9+.
"""
import argparse
import csv
import datetime as dt
import glob
import gzip
import json
import os
import statistics
from collections import defaultdict

BIN_S = 900
REPLAY_BASE = 946684800.0  # 2000-01-01T00:00:00Z
GATES = 9


def files(src, kind):
    return sorted(glob.glob(os.path.join(src, "%s-*.jsonl" % kind)))


def read(path):
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


def day_of(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True, help="folder with the recorder's hourly JSONL files")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "data", "sample"))
    ap.add_argument("--day", type=int, help="day index for day_sample/ (default: the full day with most presence, which can pick a day the radar reported false presence all day; the published sample uses --day 8)")
    ap.add_argument("--replay-minutes", type=float, default=10)
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(os.path.join(out, "day_sample"), exist_ok=True)
    os.makedirs(os.path.join(out, "replay"), exist_ok=True)

    # pass 1: 15-minute bins
    bins = defaultdict(lambda: {"radar": 0, "present": 0, "still": 0, "move": 0, "dist": [],
                                "light": 0, "lux": [], "cct": []})
    first_ts = None
    for p in files(a.src, "radar"):
        for e in read(p):
            if e.get("source") != "radar" or not isinstance(e.get("value"), dict):
                continue
            ts, v = e["ts_sensor"], e["value"]
            first_ts = ts if first_ts is None else min(first_ts, ts)
            b = bins[int(ts // BIN_S)]
            b["radar"] += 1
            if v.get("presence"):
                b["present"] += 1
                if v.get("dist_cm") is not None and len(b["dist"]) < 2000:
                    b["dist"].append(v["dist_cm"])
            st = v.get("state")
            if st == "still":
                b["still"] += 1
            elif st in ("move", "moving", "both"):
                b["move"] += 1
    for p in files(a.src, "light"):
        for e in read(p):
            v = e.get("value") or {}
            b = bins[int(e["ts_sensor"] // BIN_S)]
            b["light"] += 1
            if isinstance(v.get("lux"), (int, float)):
                b["lux"].append(v["lux"])
            if isinstance(v.get("cct"), (int, float)):
                b["cct"].append(v["cct"])

    lamp = []  # (ts, on, brightness, color_temp)
    for p in files(a.src, "lamp"):
        for e in read(p):
            v = e.get("value") or {}
            if e.get("signal") == "state" and v.get("on") is not None:
                lamp.append((e["ts_sensor"], bool(v["on"]), v.get("brightness"), v.get("color_temp")))
    lamp.sort()

    health = defaultdict(lambda: {"temp": [], "throttled": 0, "n": 0})
    for p in files(a.src, "health"):
        for e in read(p):
            v = e.get("value") or {}
            h = health[day_of(e["ts_sensor"])]
            h["n"] += 1
            if isinstance(v.get("temp_c"), (int, float)):
                h["temp"].append(v["temp_c"])
            if (v.get("throttled") or {}).get("throttled_now"):
                h["throttled"] += 1
    restarts = defaultdict(int)
    for p in files(a.src, "events"):
        for e in read(p):
            if e.get("event") == "recorder_start" and isinstance(e.get("t"), (int, float)):
                restarts[day_of(e["t"])] += 1

    day0 = day_of(first_ts)

    def day_index(ts):
        return (day_of(ts) - day0).days

    rows = []
    li = 0
    cur = None  # (on, brightness)
    for k in sorted(bins):
        t0, t1 = k * BIN_S, (k + 1) * BIN_S
        on_s, last = 0.0, t0
        while li < len(lamp) and lamp[li][0] < t1:
            ts, on, br, _ = lamp[li]
            if ts >= t0:
                if cur and cur[0]:
                    on_s += ts - last
                last = ts
            cur = (on, br)
            li += 1
        if cur and cur[0]:
            on_s += t1 - last
        b = bins[k]
        n = b["radar"]
        tod = dt.datetime.fromtimestamp(t0, dt.timezone.utc)
        rows.append({
            "day": day_index(t0), "time": tod.strftime("%H:%M"),
            "radar_frames": n,
            "presence_frac": round(b["present"] / n, 3) if n else "",
            "still_frac": round(b["still"] / n, 3) if n else "",
            "move_frac": round(b["move"] / n, 3) if n else "",
            "dist_cm_median": statistics.median(b["dist"]) if b["dist"] else "",
            "light_readings": b["light"],
            "lux_mean": round(statistics.fmean(b["lux"]), 2) if b["lux"] else "",
            "cct_mean": round(statistics.fmean(b["cct"])) if b["cct"] else "",
            "lamp_on_frac": round(on_s / BIN_S, 3) if cur is not None else "",
            "lamp_brightness": cur[1] if cur and cur[0] and cur[1] is not None else "",
        })
    with open(os.path.join(out, "desk_state_15min.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    # daily summary
    daily = defaultdict(lambda: {"bins": 0, "radar_s": 0.0, "present_s": 0.0, "lux": [], "lamp_on_s": 0.0})
    for r in rows:
        d = daily[r["day"]]
        d["bins"] += 1
        if r["radar_frames"]:
            d["radar_s"] += BIN_S
            d["present_s"] += BIN_S * r["presence_frac"]
        if r["lux_mean"] != "":
            d["lux"].append(r["lux_mean"])
        if r["lamp_on_frac"] != "":
            d["lamp_on_s"] += BIN_S * r["lamp_on_frac"]
    lamp_changes = defaultdict(int)
    prev = None
    for ts, on, br, ct in lamp:
        if (on, br, ct) != prev:
            lamp_changes[day_index(ts)] += 1
        prev = (on, br, ct)
    drows = []
    for di in sorted(daily):
        d = daily[di]
        date = day0 + dt.timedelta(days=di)
        h = health.get(date, {"temp": [], "throttled": 0, "n": 0})
        drows.append({
            "day": di, "weekday": date.strftime("%a"),
            "radar_hours_recorded": round(d["radar_s"] / 3600, 2),
            "present_hours": round(d["present_s"] / 3600, 2),
            "lux_mean": round(statistics.fmean(d["lux"]), 1) if d["lux"] else "",
            "lamp_on_hours": round(d["lamp_on_s"] / 3600, 2),
            "lamp_state_changes": lamp_changes.get(di, 0),
            "pi_temp_c_mean": round(statistics.fmean(h["temp"]), 1) if h["temp"] else "",
            "pi_throttled_frac": round(h["throttled"] / h["n"], 3) if h["n"] else "",
            "recorder_starts": restarts.get(date, 0),
        })
    with open(os.path.join(out, "daily_summary.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(drows[0]))
        w.writeheader()
        w.writerows(drows)

    # pick the day sample
    full = [r for r in drows if r["radar_hours_recorded"] >= 20] or drows
    sday = a.day if a.day is not None else max(full, key=lambda r: r["present_hours"])["day"]
    sdate = day0 + dt.timedelta(days=sday)
    t_day0 = dt.datetime(sdate.year, sdate.month, sdate.day, tzinfo=dt.timezone.utc).timestamp()
    tag = sdate.strftime("%Y%m%d")

    def day_files(kind):
        return [p for p in files(a.src, kind) if os.path.basename(p)[len(kind) + 1:].startswith(tag)]

    rcols = ["t_s", "presence", "state", "dist_cm", "detect_cm", "dist_move_cm", "dist_still_cm",
             "energy_move", "energy_still", "gate_m"] + ["gm%d" % i for i in range(GATES)] + ["gs%d" % i for i in range(GATES)]
    last = {}
    for p in day_files("radar"):
        for e in read(p):
            last[int(e["ts_sensor"] - t_day0)] = e["value"]
    with gzip.open(os.path.join(out, "day_sample", "radar_1hz.csv.gz"), "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(rcols)
        for s in sorted(last):
            v = last[s]
            gm = (v.get("gate_move") or [])[:GATES]
            gs = (v.get("gate_still") or [])[:GATES]
            gm += [""] * (GATES - len(gm))
            gs += [""] * (GATES - len(gs))
            w.writerow([s, int(bool(v.get("presence"))), v.get("state", ""), v.get("dist_cm", ""), v.get("detect_cm", ""),
                        v.get("dist_move_cm", ""), v.get("dist_still_cm", ""), v.get("energy_move", ""),
                        v.get("energy_still", ""), v.get("gate_m", "")] + gm + gs)
    last = {}
    for p in day_files("light"):
        for e in read(p):
            last[int(e["ts_sensor"] - t_day0)] = e["value"]
    with gzip.open(os.path.join(out, "day_sample", "light_1hz.csv.gz"), "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_s", "lux", "cct", "x", "y", "ch0", "ch1", "ch2", "ch3"])
        for s in sorted(last):
            v = last[s]
            ch = (v.get("ch") or [])[:4]
            ch += [""] * (4 - len(ch))
            r = lambda x, n: round(x, n) if isinstance(x, (int, float)) else ""  # noqa: E731
            w.writerow([s, r(v.get("lux"), 3), r(v.get("cct"), 1), r(v.get("x"), 5), r(v.get("y"), 5)] + ch)
    with open(os.path.join(out, "day_sample", "lamp_state.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_s", "on", "brightness", "color_temp"])
        prev = None
        for ts, on, br, ct in lamp:
            if t_day0 <= ts < t_day0 + 86400 and (on, br, ct) != prev:
                prev = (on, br, ct)
                w.writerow([round(ts - t_day0, 3), int(on), br if br is not None else "", ct if ct is not None else ""])

    # replay: the first N minutes of the busiest presence hour that day, shifted to 2000-01-01
    day_rows = [r for r in rows if r["day"] == sday and r["presence_frac"] not in ("", 0)]
    start_bin = max(day_rows, key=lambda r: (r["presence_frac"], r["radar_frames"])) if day_rows else None
    hh, mm = (start_bin["time"].split(":") if start_bin else ("12", "00"))
    r0 = t_day0 + int(hh) * 3600 + int(mm) * 60
    r1 = r0 + a.replay_minutes * 60
    shift = REPLAY_BASE - r0
    ev = []
    for kind in ("radar", "light", "lamp"):
        for p in day_files(kind):
            for e in read(p):
                if r0 <= e["ts_sensor"] < r1:
                    e["ts_sensor"] += shift
                    e["hops"] = [{"name": h.get("name"), "t": h["t"] + shift} for h in e.get("hops", []) if isinstance(h.get("t"), (int, float))]
                    e["ts_ingest"] = None
                    ev.append(e)
    ev.sort(key=lambda e: e["ts_sensor"])
    with open(os.path.join(out, "replay", "replay_10min.jsonl"), "w") as fh:
        for e in ev:
            fh.write(json.dumps(e, separators=(",", ":"), sort_keys=True) + "\n")

    print("days %d, bins %d, day sample = day %d, replay events %d (from %s UTC)" % (len(drows), len(rows), sday, len(ev), start_bin["time"] if start_bin else "12:00"))


if __name__ == "__main__":
    main()
