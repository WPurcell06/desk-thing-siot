"""Time at the desk, desk sessions and a focus score per session, from the first day of data collection.
Computed on the Mac, written to CSV, and PUT to the Hub (/api/desk/history, /api/desk/sessions) for the Desk Thing app.

    DESK_REPO=~/dev/bench ~/dev/bench/analysis/.venv/bin/python tools/desk_history.py            # compute, write CSVs, PUT
    DESK_REPO=~/dev/bench ~/dev/bench/analysis/.venv/bin/python tools/desk_history.py --dry-run  # compute and write CSVs only

Sources, per minute (day = 04:00-04:00 Europe/London, as in the analysis):
- 17 Nov - 5 Dec: the cleaned 1-min grid (analysis/explore/out/grid_1min.parquet; radar from the Pi files and Mongo).
- after that: radar aggregated per minute in MongoDB (deskhub.samples, read-only) and the Mac activity log on this Mac.
Rules, the same as analysis/explore/eda.py:
- present = radar presence in >= 50% of the minute's frames AND the minute has enough frames (radar_ok). A minute with no
  or too few frames is never counted as present (gap-capped: dropouts don't count).
- radar artefact day = presence flag on for > 50% of 03:00-06:00 (the chip sticks); those days are excluded and marked.
- desk session = runs of present minutes, gaps <= 3 min merged, >= 5 min long.
- focused minute = present and the Mac auto_state is "working".

Focus score (0-100) per session = 100 x weighted mean of the components that are available (renormalised over those present;
the missing ones are listed):
- working_share  (weight 0.45): share of the session's Mac-logged minutes whose auto_state is "working". Needs >= 5 logged minutes.
- switches       (weight 0.20): 1 - (app-category changes per hour / 20), clipped to 0-1. Fewer switches = higher.
- interruptions  (weight 0.15): 1 - (absences inside the session per hour / 4), clipped to 0-1 (an absence = a merged gap).
- stillness      (weight 0.20): mean share of radar frames in the "still" state over the session's present minutes.
Breathing and heart rate are not used. Tasks completed during a session are listed as context only, not scored;
sessions before task tracking began (Desk Thing's Tasks tab, 9 Dec 2026 evening; TASK_TRACKING_SINCE) get tasks_completed = null ("no task data").
"""
import argparse
import csv
import datetime as dt
import glob
import json
import os
import urllib.parse as up
import urllib.request

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("DESK_REPO") or os.path.dirname(HERE)
OUT_DIR = os.environ.get("DESK_OUT") or os.path.join(os.path.dirname(HERE), "ios")
CACHE = os.path.join(REPO, "analysis/explore/cache/desk_minutes")
TZ = "Europe/London"
HUB = os.environ.get("HUB_URL", "http://nas.local:8787").rstrip("/")
WEIGHTS = {"working_share": 0.45, "switches": 0.20, "interruptions": 0.15, "stillness": 0.20}


def token(name):
    with open(os.path.expanduser(f"~/.config/gsd/tokens/{name}")) as fh:
        return fh.read().strip()


def hub(method, path, body=None, tok="mac-agent"):
    req = urllib.request.Request(HUB + path, method=method, data=None if body is None else json.dumps(body, default=str).encode(),
                                 headers={"Authorization": "Bearer " + token(tok), "Content-Type": "application/json",
                                          "User-Agent": "desk-history"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def day_of_ts(t):
    x = pd.to_datetime(t, unit="s", utc=True)
    if isinstance(x, pd.Timestamp):
        return (x.tz_convert(TZ) - pd.Timedelta(hours=4)).date()
    return (pd.Series(x).dt.tz_convert(TZ) - pd.Timedelta(hours=4)).dt.date.values


# ---------------- per-minute data ----------------
def grid_minutes():
    G = pd.read_parquet(os.path.join(REPO, "analysis/explore/out/grid_1min.parquet"))
    return pd.DataFrame({"t": G.t_utc.astype("int64"), "presence": G.presence, "radar_ok": G.radar_ok.astype(bool),
                         "still": G.still, "auto_state": G.auto_state, "category": G.category,
                         "mac_ok": G.mac_ok.astype(bool), "data": "grid"})


def mongo():
    import pymongo
    for line in open(os.path.join(REPO, "hub/deploy/.env.local")):
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.strip().split("=", 1)
            os.environ.setdefault(k, v.strip().strip('"').strip("'"))
    uri = f"mongodb://{up.quote_plus(os.environ['MONGO_USER'])}:{up.quote_plus(os.environ['MONGO_PASSWORD'])}@nas.local:27017/?authSource=admin"
    return pymongo.MongoClient(uri, serverSelectionTimeoutMS=8000).deskhub.samples


def radar_day(samples, day):
    """Radar per minute for one 04:00-04:00 day, aggregated inside MongoDB (read-only)."""
    start = pd.Timestamp(day, tz=TZ) + pd.Timedelta(hours=4)
    a, b = start.tz_convert("UTC").tz_localize(None).to_pydatetime(), (start + pd.Timedelta(days=1)).tz_convert("UTC").tz_localize(None).to_pydatetime()
    rows = list(samples.aggregate([
        {"$match": {"ts": {"$gte": a, "$lt": b}, "source": "radar"}},
        {"$group": {"_id": {"$dateTrunc": {"date": "$ts", "unit": "minute"}}, "n": {"$sum": 1},
                    "presence": {"$avg": {"$cond": ["$value.presence", 1, 0]}},
                    "still": {"$avg": {"$cond": [{"$in": ["$value.state", ["still", "both"]]}, 1, 0]}}}}]))
    if not rows:
        return pd.DataFrame(columns=["t", "presence", "still", "radar_ok"])
    d = pd.DataFrame(rows)
    d["t"] = ((pd.to_datetime(d["_id"]) - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).astype("int64")
    d["radar_ok"] = d.n >= 400          # ~8 frames/s: at least ~50 s of frames in the minute
    return d[["t", "presence", "still", "radar_ok"]]


def mac_minutes(since, until):
    rows = []
    for path in sorted(glob.glob(os.path.join(REPO, "data/raw/mac/*/mac-*.jsonl"))):
        if os.path.getmtime(path) < since:
            continue
        with open(path) as fh:
            for line in fh:
                if '"auto_state"' not in line:
                    continue
                try:
                    e = json.loads(line); t = float(e["ts_sensor"]); v = e["value"]
                except (ValueError, KeyError, TypeError):
                    continue
                if since <= t < until:
                    rows.append((int(t // 60 * 60), v.get("auto_state"), v.get("category")))
    if not rows:
        return pd.DataFrame(columns=["t", "auto_state", "category", "mac_ok"])
    d = pd.DataFrame(rows, columns=["t", "auto_state", "category"])
    g = d.groupby("t").agg(n=("auto_state", "size"), auto_state=("auto_state", lambda s: s.mode().iloc[0]),
                          category=("category", lambda s: s.mode().iloc[0] if s.notna().any() else None)).reset_index()
    g["mac_ok"] = g.n >= 6
    return g[["t", "auto_state", "category", "mac_ok"]]


def recent_minutes(first_day, today):
    os.makedirs(CACHE, exist_ok=True)
    samples, frames = None, []
    day = first_day
    while day <= today:
        path = os.path.join(CACHE, f"{day}.parquet")
        if os.path.exists(path) and day < today - dt.timedelta(days=1):
            frames.append(pd.read_parquet(path))
        else:
            samples = samples if samples is not None else mongo()
            r = radar_day(samples, day)
            start = int((pd.Timestamp(day, tz=TZ) + pd.Timedelta(hours=4)).timestamp())
            grid = pd.DataFrame({"t": np.arange(start, start + 86400, 60)})
            m = grid.merge(r, on="t", how="left").merge(mac_minutes(start, start + 86400), on="t", how="left")
            m["radar_ok"] = m.radar_ok.fillna(False).astype(bool)
            m["mac_ok"] = m.mac_ok.fillna(False).astype(bool)
            m["data"] = "mongo+maclog"
            if day < today - dt.timedelta(days=1):
                m.to_parquet(path)
            frames.append(m)
        day += dt.timedelta(days=1)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


# ---------------- days, sessions, score ----------------
def runs(mask, t, gap_min, min_len):
    idx = np.where(mask)[0]
    if not len(idx):
        return []
    out, s, p = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - p > gap_min + 1:
            out.append((s, p)); s = i
        p = i
    out.append((s, p))
    return [(a, b) for a, b in out if b - a + 1 >= min_len]


def clip01(x):
    return float(min(1.0, max(0.0, x)))


def score_session(M, a, b):
    seg = M.iloc[a:b + 1]
    minutes = len(seg)
    hours = minutes / 60
    comp = {}
    mac = seg[seg.mac_ok]
    if len(mac) >= 5:
        comp["working_share"] = round(float((mac.auto_state == "working").mean()), 3)
        cats = mac.category.dropna()
        sw = int((cats != cats.shift()).sum() - 1) if len(cats) else 0
        comp["switches"] = round(clip01(1 - (max(sw, 0) / hours) / 20), 3)
    else:
        comp["working_share"] = comp["switches"] = None
    gaps = int(sum(1 for i in range(1, minutes) if seg.at_desk.iat[i] and not seg.at_desk.iat[i - 1]))
    comp["interruptions"] = round(clip01(1 - (gaps / hours) / 4), 3)
    st = seg[seg.at_desk].still.dropna()
    comp["stillness"] = round(float(st.mean()), 3) if len(st) else None
    have = {k: v for k, v in comp.items() if v is not None}
    score = round(100 * sum(WEIGHTS[k] * v for k, v in have.items()) / sum(WEIGHTS[k] for k in have), 1) if have else None
    return score, comp, [k for k, v in comp.items() if v is None]


def task_index():
    """Completed tasks with timestamps from the Hub (read with the hub-scope token). Returns (first_created, [(t, title, source)])."""
    try:
        j = hub("GET", "/api/sync", tok="hub")
    except Exception as e:
        print("task data unavailable:", repr(e))
        return None, []
    todos = j.get("todos") or []
    # Task tracking starts with Desk Thing's Tasks tab (9 Dec 2026, evening); the few to-dos before that were tests.
    since = pd.Timestamp(os.environ.get("TASK_TRACKING_SINCE", "2026-12-09T20:00:00Z")).timestamp()
    created = [max(since, pd.Timestamp(t["created_at"]).timestamp()) for t in todos if t.get("created_at") and not t.get("deleted")]
    done = [(pd.Timestamp(t["completed_at"]).timestamp(), t["title"], t.get("source") or "app")
            for t in todos if t.get("completed_at") and not t.get("deleted")]
    return (min(created) if created else None), sorted(done)


def build():
    G = grid_minutes()
    G["date"] = day_of_ts(G.t.values)
    grid_last = G.date.max()                  # the grid's last day may be partial: take it from Mongo instead
    G = G[G.date < grid_last].drop(columns="date")
    grid_last -= dt.timedelta(days=1)
    now = pd.Timestamp.now(tz=TZ)
    today = (now - pd.Timedelta(hours=4)).date()
    R = recent_minutes(grid_last + dt.timedelta(days=1), today)
    M = pd.concat([G, R], ignore_index=True).sort_values("t").drop_duplicates("t").reset_index(drop=True)
    M = M[M.t <= now.timestamp()].reset_index(drop=True)
    M["date"] = day_of_ts(M.t.values)
    M["present"] = (M.presence.fillna(0) >= 0.5) & M.radar_ok
    local_hour = pd.Series(pd.to_datetime(M.t.values, unit="s", utc=True)).dt.tz_convert(TZ).dt.hour.values
    night = M[(local_hour >= 3) & (local_hour < 6) & M.radar_ok].groupby("date").presence.mean()
    artefact = set(night[night > 0.5].index)
    M["artefact"] = M.date.isin(artefact)
    M["at_desk"] = M.present & ~M.artefact
    M["working"] = M.mac_ok & (M.auto_state == "working")

    first_task, done = task_index()
    sessions = []
    for a, b in runs(M.at_desk.values, M.t.values, 3, 5):
        start, end = int(M.t.iat[a]), int(M.t.iat[b]) + 60
        score, comp, missing = score_session(M, a, b)
        if first_task is None or start < first_task:
            tasks = None
        else:
            tasks = [{"title": ti, "completed_at": dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(), "source": so}
                     for t, ti, so in done if start <= t < end]
        sessions.append({"start": dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat(),
                         "end": dt.datetime.fromtimestamp(end, dt.timezone.utc).isoformat(),
                         "minutes": b - a + 1, "focus_score": score, "components": comp, "missing": missing,
                         "tasks_completed": tasks, "_date": M.date.iat[a]})

    days = []
    for d, g in M.groupby("date"):
        n_ok = int(g.radar_ok.sum())
        src = "radar_artefact" if d in artefact else ("radar" if n_ok >= 60 else "no_radar")
        ss = [s for s in sessions if s["_date"] == d]
        scored = [s["focus_score"] for s in ss if s["focus_score"] is not None]
        days.append({"date": d.isoformat(), "source": src,
                     "present_minutes": None if src != "radar" else int(g.at_desk.sum()),
                     "focused_minutes": None if src != "radar" else int((g.at_desk & g.working).sum()),
                     "sessions": None if src != "radar" else len(ss),
                     "_mean_focus": round(float(np.mean(scored)), 1) if scored else None,
                     "_radar_coverage": round(n_ok / 1440, 3), "_data": ",".join(sorted(set(g.data)))})
    return days, sessions


def write_csv(days, sessions):
    os.makedirs(OUT_DIR, exist_ok=True)
    p1 = os.path.join(OUT_DIR, "desk_time_history.csv")
    with open(p1, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "source", "present_minutes", "focused_minutes", "sessions", "mean_focus_score", "radar_coverage", "data"])
        for d in days:
            w.writerow([d["date"], d["source"], d["present_minutes"], d["focused_minutes"], d["sessions"], d["_mean_focus"],
                        d["_radar_coverage"], d["_data"]])
    p2 = os.path.join(OUT_DIR, "desk_sessions.csv")
    with open(p2, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "start", "end", "minutes", "focus_score", *WEIGHTS, "missing", "tasks_completed_n", "tasks_completed"])
        for s in sessions:
            t = s["tasks_completed"]
            w.writerow([s["_date"], s["start"], s["end"], s["minutes"], s["focus_score"], *[s["components"].get(k) for k in WEIGHTS],
                        ";".join(s["missing"]), "" if t is None else len(t), "no task data" if t is None else " | ".join(x["title"] for x in t)])
    return p1, p2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    days, sessions = build()
    p1, p2 = write_csv(days, sessions)
    print(f"{len(days)} days, {len(sessions)} sessions -> {p1}, {p2}")
    if not a.dry_run:
        clean = lambda xs: [{k: v for k, v in x.items() if not k.startswith("_")} for x in xs]
        print("PUT /api/desk/history", hub("PUT", "/api/desk/history", {"days": clean(days)}))
        for i in range(0, len(sessions), 1000):
            print("PUT /api/desk/sessions", hub("PUT", "/api/desk/sessions", {"sessions": clean(sessions[i:i + 1000])}))


if __name__ == "__main__":
    main()
