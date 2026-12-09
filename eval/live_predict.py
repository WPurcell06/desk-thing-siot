#!/usr/bin/env python3
"""Live prediction logging for the three deployed models, with outcomes filled in later.

    analysis/.venv/bin/python eval/live_predict.py train     # fit on the cleaned history (analysis/explore/out/grid_1min.parquet)
    analysis/.venv/bin/python eval/live_predict.py run       # one cycle: update grid from MongoDB, predict, resolve outcomes
    analysis/.venv/bin/python eval/live_predict.py status

`run` is meant to be called every 5 min (launchd: tools/launchd/uk.wpurcell.deskhub.predict.plist). Each cycle:
  1. pulls 1-min aggregates of radar, light and Mac activity from MongoDB (deskhub.samples, read-only) into a local
     grid (last 48 h on the first run, last 3 h afterwards), built the same way as analysis/explore/build_grid.py;
  2. derives Mac focus blocks (working runs >= 15 min, gaps <= 2 min merged: analysis/explore/eda.py);
  3. predicts, once per key:
       hazard15   P(a focus block starts in this 15-min slot), at each slot start while not in a block (RF, a3_focus.py)
       next10     category 10 min ahead, every 10 min while the Mac is logging (RF, b_next_activity.py)
       blocklen   length (min) of the current focus block, once it has run 10 min (RF, a3_focus.py)
  4. resolves outcomes whose window has passed (hazard: slot end + 20 min, so a start is recognisable;
     next10: target minute + 2 min; blocklen: block ended >= 5 min ago).
Every prediction is stored with timestamp, model version, inputs and their SHA-1, the prediction, and later the
observed outcome: in data/derived/live_predictions/log.jsonl (source of truth), upserted into MongoDB
deskhub.predictions_log (_id = model:key), and exported to a daily CSV predictions-YYYY-MM-DD.csv (by prediction day).
Score with eval/live_eval.py.
"""
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

TZ = "Europe/London"
DATA_ROOT = Path(os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench")))
LIVE = DATA_ROOT / "data/derived/live_predictions"
MODELS = DATA_ROOT / "data/derived/live_models"
HIST = DATA_ROOT / "analysis/explore/out/grid_1min.parquet"
DEADLINES = DATA_ROOT / "analysis/explore/cache/canvas_deadlines.csv"
VERSION = "live-0.1.0"
STOP_AFTER = pd.Timestamp("2026-12-11 00:00", tz="Europe/London").timestamp()  # logging runs through the end of 10 Dec
CAT_GROUP = {"ai": "ai", "design_cad": "design_cad", "writing": "docs", "reading": "docs", "files_system": "docs", "coding": "docs",
             "comms": "comms", "music_media": "media", "browsing": "browsing"}
FH = ["hour", "dow", "since_last_h", "worked_today", "dtd"]
FD = ["hour_s", "dow", "prev_len", "gap_before", "n_today", "work_today_before", "dtd", "desk_at_start", "cat_code"]
FN = ["hour", "dow", "sw15", "work15", "dwell", "presence", "e_move", "lux"]


# ------------------------------------------------------------------ shared feature code
def deadlines():
    dl = pd.read_csv(DEADLINES)
    dl = dl[dl.weight_note == "major"]
    return sorted(((pd.to_datetime(dl.due_utc) - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)).tolist())


DL = None


def dtd(t):
    global DL
    DL = DL if DL is not None else deadlines()
    f = [(d - t) / 86400 for d in DL if d > t]
    return min(f) if f else np.nan


def finish_grid(G):
    """Columns the models need, from a minute grid with the build_grid.py columns."""
    G = G.sort_values("t_utc").reset_index(drop=True)
    G["local"] = pd.to_datetime(G.t_utc, unit="s", utc=True).dt.tz_convert(TZ)
    G["date"] = (G.local - pd.Timedelta(hours=4)).dt.date
    G["hour"] = G.local.dt.hour + G.local.dt.minute / 60
    G["dow"] = G.local.dt.day_of_week
    G["radar_ok"] = G.r_secs.fillna(0) >= 54
    G["mac_ok"] = G.m_rows.fillna(0) >= 6
    G["present"] = (G.presence >= 0.5) & G.radar_ok
    G["working"] = G.auto_state.eq("working") & G.mac_ok
    st = G.auto_state.fillna("")
    G["cat"] = np.where(~G.mac_ok, "offline", np.where(st.isin(["away", "idle", "passive"]), "away",
                        np.where(st.eq("watching"), "media", np.where(st.eq("meeting"), "meeting",
                                                                      G.category.map(CAT_GROUP).fillna("other_app")))))
    return G


def focus_blocks(G):
    m = G.working.values; t = G.t_utc.values
    idx = np.where(m)[0]; out = []
    if len(idx):
        s = p = idx[0]
        for i in idx[1:]:
            if i - p > 3 or t[i] - t[p] > 180:  # gap <= 2 min merged (index and time, in case of grid holes)
                out.append((s, p)); s = i
            p = i
        out.append((s, p))
    F = pd.DataFrame([(t[a], t[b] + 60, b - a + 1) for a, b in out if b - a + 1 >= 15], columns=["start", "end", "minutes"])
    F["start_local"] = pd.to_datetime(F.start, unit="s", utc=True).dt.tz_convert(TZ)
    F["date"] = (F.start_local - pd.Timedelta(hours=4)).dt.date
    return F


def next_features(D):
    """Rolling features of b_next_activity.py on minutes where the Mac logged (offline rows dropped first, as there)."""
    D = D[D.cat != "offline"].copy()
    D["sw15"] = D.cat.ne(D.cat.shift()).rolling(15, min_periods=1).sum()
    D["work15"] = D.working.astype(float).rolling(15, min_periods=1).mean()
    D["dwell"] = D.groupby((D.cat != D.cat.shift()).cumsum()).cumcount()
    return D


def hazard_row(slot, F, dow, hour):
    ends = F.end.values
    prev = ends[ends <= slot]
    date = (pd.Timestamp(slot, unit="s", tz="UTC").tz_convert(TZ) - pd.Timedelta(hours=4)).date()
    return {"hour": hour, "dow": dow, "since_last_h": (slot - prev.max()) / 3600 if len(prev) else np.nan,
            "worked_today": float(F[(F.date == date) & (F.end <= slot)].minutes.sum()), "dtd": dtd(slot)}


def block_row(b, F, gi):
    prev = F[F.end <= b.start]
    s = int(b.start)
    first10 = gi.category.reindex(range(s, s + 600, 60))
    cat = first10.mode().iloc[0] if first10.notna().any() else "none"
    loc = pd.Timestamp(s, unit="s", tz="UTC").tz_convert(TZ)
    today = F[(F.date == b.date) & (F.start < b.start)]
    return {"hour_s": loc.hour + loc.minute / 60, "dow": loc.day_of_week,
            "prev_len": float(prev.minutes.iloc[-1]) if len(prev) else np.nan,
            "gap_before": (b.start - prev.end.iloc[-1]) / 60 if len(prev) else np.nan,
            "n_today": len(today), "work_today_before": float(today.minutes.sum()), "dtd": dtd(s),
            "desk_at_start": float(gi.present.reindex(range(s, s + 600, 60)).mean()), "cat_first10": cat}


# ------------------------------------------------------------------ training
def train():
    import joblib
    from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
    G = pd.read_parquet(HIST)
    G = finish_grid(G[["t_utc", "r_secs", "presence", "dist", "e_move", "lux", "m_rows", "category", "auto_state"]].copy())
    F = focus_blocks(G)
    gi = G.set_index("t_utc")
    outage = (pd.Timestamp("2026-11-22 02:03", tz=TZ).value // 10**9, pd.Timestamp("2026-11-24 17:07", tz=TZ).value // 10**9)
    # block length
    B = pd.DataFrame([block_row(b, F, gi) for b in F.itertuples()])
    cats = sorted(B.cat_first10.astype(str).unique()); B["cat_code"] = B.cat_first10.astype(str).map({c: i for i, c in enumerate(cats)})
    rf_len = RandomForestRegressor(500, min_samples_leaf=3, random_state=0).fit(B[FD].fillna(-1), np.log(F.minutes))
    # hazard
    S = G[["t_utc", "date", "hour", "dow"]].copy(); S["slot"] = S.t_utc // 900 * 900
    S = S.groupby("slot").agg(date=("date", "first"), hour=("hour", "first"), dow=("dow", "first")).reset_index()
    starts = set((F.start // 900 * 900).astype(int)); S["y"] = S.slot.isin(starts).astype(int)
    inb = np.zeros(len(S), bool)
    for a, b in zip(F.start.values, F.end.values):
        inb |= (S.slot.values >= a) & (S.slot.values < b - 900)
    S = S[~inb & ~((S.slot >= outage[0]) & (S.slot < outage[1]))]
    H = pd.DataFrame([hazard_row(s, F, d, h) for s, d, h in zip(S.slot, S.dow, S.hour)])
    rf_haz = RandomForestClassifier(500, min_samples_leaf=10, random_state=0).fit(H[FH].fillna(99), S.y.values)
    # next activity
    H10 = 10
    D = G.copy(); D["cat_next"] = D.cat.shift(-H10); D = D[D.t_utc.shift(-H10) - D.t_utc == H10 * 60]
    D = next_features(D); D = D[D.cat_next.notna()]
    ncats = sorted(set(D.cat) | set(D.cat_next))
    Xn = pd.concat([D[FN].fillna(-1), pd.get_dummies(D.cat).reindex(columns=ncats, fill_value=0)], axis=1).astype(float)
    rf_next = RandomForestClassifier(300, min_samples_leaf=20, n_jobs=-1, random_state=0).fit(Xn, D.cat_next)
    MODELS.mkdir(parents=True, exist_ok=True)
    meta = {"version": VERSION, "trained_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "data": str(HIST.relative_to(DATA_ROOT)), "range": [str(G.local.min()), str(G.local.max())],
            "n": {"blocks": len(F), "hazard_slots": int(len(S)), "hazard_pos": int(S.y.sum()), "next_rows": int(len(D))},
            "len_cats": cats, "next_cats": ncats}
    joblib.dump({"hazard": rf_haz, "blocklen": rf_len, "next": rf_next, "meta": meta}, MODELS / "models.joblib")
    (MODELS / "meta.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))


# ------------------------------------------------------------------ live grid from MongoDB
def mongo():
    from pymongo import MongoClient
    env = dict(l.strip().split("=", 1) for l in open(DATA_ROOT / "hub/deploy/.env.local") if "=" in l and not l.startswith("#"))
    return MongoClient("192.0.2.10", 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"], authSource="admin",
                       serverSelectionTimeoutMS=8000)


def pull_grid(c, t0, t1):
    s = c.deskhub.samples
    rng = {"$gte": datetime.fromtimestamp(t0, timezone.utc), "$lt": datetime.fromtimestamp(t1, timezone.utc)}
    minute = {"$dateTrunc": {"date": "$ts", "unit": "minute"}}

    def agg(src, fields):
        p = [{"$match": {"source": src, "ts": rng}},
             {"$group": dict({"_id": minute, "n": {"$sum": 1}, "secs": {"$addToSet": {"$dateTrunc": {"date": "$ts", "unit": "second"}}}}, **fields)},
             {"$project": dict({"n": 1, "secs": {"$size": "$secs"}}, **{k: 1 for k in fields})}]
        rows = list(s.aggregate(p, allowDiskUse=True))
        return pd.DataFrame([dict(t_utc=int(r["_id"].replace(tzinfo=timezone.utc).timestamp()), **{k: v for k, v in r.items() if k != "_id"}) for r in rows])

    R = agg("radar", {"presence": {"$avg": {"$cond": ["$value.presence", 1, 0]}}, "dist": {"$avg": "$value.dist_cm"},
                      "e_move": {"$avg": "$value.energy_move"}})
    R = R.rename(columns={"secs": "r_secs"}).drop(columns="n") if len(R) else pd.DataFrame(columns=["t_utc", "r_secs"])
    L = agg("light", {"lux": {"$avg": "$value.lux"}})
    L = L[["t_utc", "lux"]] if len(L) else pd.DataFrame(columns=["t_utc", "lux"])
    M = pd.DataFrame([{"t": d["ts_sensor"], **{k: (d.get("value") or {}).get(k) for k in ("category", "auto_state")}}
                      for d in s.find({"source": "mac", "ts": rng}, {"ts_sensor": 1, "value.category": 1, "value.auto_state": 1})])
    if len(M):
        M["t_utc"] = (M.t // 60 * 60).astype("int64")
        mode = lambda x: x.dropna().mode().iloc[0] if x.notna().any() else None
        M = M.groupby("t_utc").agg(m_rows=("t", "size"), category=("category", mode), auto_state=("auto_state", mode)).reset_index()
    else:
        M = pd.DataFrame(columns=["t_utc", "m_rows", "category", "auto_state"])
    idx = pd.DataFrame({"t_utc": np.arange(int(t0) // 60 * 60, int(t1) // 60 * 60, 60)})
    return idx.merge(R, how="left").merge(L, how="left").merge(M, how="left")


def update_grid(c, now):
    LIVE.mkdir(parents=True, exist_ok=True)
    p = LIVE / "grid.parquet"
    old = pd.read_parquet(p) if p.exists() else None
    t0 = now - 48 * 3600 if old is None or old.t_utc.max() < now - 47 * 3600 else max(old.t_utc.max() - 3 * 3600, now - 48 * 3600)
    new = pull_grid(c, t0, now // 60 * 60)  # whole minutes only
    G = new if old is None else pd.concat([old[old.t_utc < new.t_utc.min()], new])
    G = G[G.t_utc >= now - 72 * 3600]
    G.to_parquet(p)
    return G


# ------------------------------------------------------------------ log store
def h(d):
    return hashlib.sha1(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:16]


def clean(v):
    if isinstance(v, (np.floating, float)):
        return None if np.isnan(v) else round(float(v), 5)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


class Store:
    def __init__(self, c):
        self.path = LIVE / "log.jsonl"
        self.recs = {}
        if self.path.exists():
            for l in open(self.path):
                r = json.loads(l); self.recs.setdefault(r["_id"], {}).update(r)
        self.c = c; self.dirty = []

    def has(self, _id):
        return _id in self.recs

    def put(self, r):
        r = {k: clean(v) for k, v in r.items()}
        self.recs.setdefault(r["_id"], {}).update(r); self.dirty.append(r)
        with open(self.path, "a") as f:
            f.write(json.dumps(r, default=str) + "\n")

    def pending(self, model):
        return [r for r in self.recs.values() if r["model"] == model and r.get("observed_at") is None]

    def flush(self):
        if self.c is not None and self.dirty:
            from pymongo import UpdateOne
            col = self.c.deskhub.predictions_log
            col.bulk_write([UpdateOne({"_id": r["_id"]}, {"$set": {k: v for k, v in r.items() if k != "_id"}}, upsert=True)
                            for r in self.dirty], ordered=False)
        self.dirty = []
        df = pd.DataFrame(self.recs.values())
        if len(df):
            df["day"] = pd.to_datetime(df.predicted_at, unit="s", utc=True).dt.tz_convert(TZ).dt.date.astype(str)
            for day, g in df.groupby("day"):
                g.drop(columns="day").sort_values("predicted_at").to_csv(LIVE / f"predictions-{day}.csv", index=False)


# ------------------------------------------------------------------ one cycle
def run():
    import joblib
    t_start = time.time()
    if time.time() >= STOP_AFTER:
        print("past the logging window (end of 10 Dec London); nothing to do"); return
    M = joblib.load(MODELS / "models.joblib"); meta = M["meta"]
    now = int(time.time())
    c = mongo()
    G = finish_grid(update_grid(c, now))
    G = G[G.t_utc < now // 60 * 60]
    F = focus_blocks(G)
    gi = G.set_index("t_utc")
    st = Store(c)
    n_new = n_res = 0
    base = {"model_version": meta["version"], "trained_utc": meta["trained_utc"]}
    last_min = G[G.mac_ok | G.radar_ok].t_utc.max() if (G.mac_ok | G.radar_ok).any() else None
    fresh = last_min is not None and last_min >= now - 5 * 60   # data is flowing (Mongo has the last few minutes)

    # --- hazard: current 15-min slot
    slot = now // 900 * 900
    in_block = len(F) and (F.end.iloc[-1] >= now // 60 * 60 - 3 * 60)  # a block still running (or just recognised)
    _id = f"hazard15:{slot}"
    if fresh and not in_block and not st.has(_id) and now - slot < 300:
        loc = pd.Timestamp(slot, unit="s", tz="UTC").tz_convert(TZ)
        x = hazard_row(slot, F, loc.day_of_week, loc.hour + loc.minute / 60)
        p = float(M["hazard"].predict_proba(pd.DataFrame([x])[FH].fillna(99))[:, 1][0])
        st.put({"_id": _id, "model": "hazard15", "key": slot, "predicted_at": now, "target_start": slot, "target_end": slot + 900,
                "inputs": json.dumps({k: clean(v) for k, v in x.items()}), "inputs_hash": h(x), "prediction": p, **base}); n_new += 1

    # --- next activity: every 10 min
    t10 = now // 600 * 600
    _id = f"next10:{t10}"
    D = next_features(G)
    if fresh and len(D) and not st.has(_id) and now - t10 < 300 and D.t_utc.iloc[-1] >= now // 60 * 60 - 120:
        row = D.iloc[-1]
        ncats = meta["next_cats"]
        x = {k: clean(row[k]) for k in FN}; x["cat_now"] = row["cat"]
        X = pd.concat([pd.DataFrame([x])[FN].fillna(-1), pd.get_dummies(pd.Series([row["cat"]])).reindex(columns=ncats, fill_value=0)], axis=1).astype(float)
        pr = M["next"].predict_proba(X)[0]; cls = list(M["next"].classes_)
        order = np.argsort(-pr)
        st.put({"_id": _id, "model": "next10", "key": t10, "predicted_at": now, "feature_minute": int(row.t_utc),
                "target_minute": int(row.t_utc) + 600, "inputs": json.dumps(x, default=str), "inputs_hash": h(x),
                "prediction": cls[order[0]], "top3": json.dumps([cls[i] for i in order[:3]]),
                "probs": json.dumps({c_: round(float(v), 4) for c_, v in zip(cls, pr)}), **base}); n_new += 1

    # --- block length: current block once it has 10 min
    if len(F) and in_block:
        b = F.iloc[-1]
        _id = f"blocklen:{int(b.start)}"
        if not st.has(_id) and now >= b.start + 600:
            x = block_row(b, F, gi)
            cats = meta["len_cats"]; x["cat_code"] = cats.index(str(x["cat_first10"])) if str(x["cat_first10"]) in cats else -1
            p = float(np.exp(M["blocklen"].predict(pd.DataFrame([x])[FD].fillna(-1))[0]))
            st.put({"_id": _id, "model": "blocklen", "key": int(b.start), "predicted_at": now, "block_start": int(b.start),
                    "minutes_seen": int((now // 60 * 60 - b.start) // 60), "inputs": json.dumps({k: clean(v) for k, v in x.items()}, default=str),
                    "inputs_hash": h(x), "prediction": p, **base}); n_new += 1

    # --- outcomes
    gmin, gmax = G.t_utc.min(), G.t_utc.max()
    for r in st.pending("hazard15"):
        if now >= r["target_end"] + 20 * 60 and r["target_start"] >= gmin:
            cov = float(G[(G.t_utc >= r["target_start"]) & (G.t_utc < r["target_end"] + 20 * 60)].mac_ok.mean())
            y = int(((F.start >= r["target_start"]) & (F.start < r["target_end"])).any())
            st.put({"_id": r["_id"], "observed": y, "observed_at": now, "mac_coverage": cov}); n_res += 1
    for r in st.pending("next10"):
        tm = r["target_minute"]
        if now >= tm + 120 and gmin <= tm <= gmax:
            g = G[G.t_utc == tm]
            obs = g.cat.iloc[0] if len(g) else None
            st.put({"_id": r["_id"], "observed": obs, "observed_at": now}); n_res += 1
    for r in st.pending("blocklen"):
        b = F[F.start == r["block_start"]]
        if len(b) and b.end.iloc[0] <= now // 60 * 60 - 5 * 60:
            st.put({"_id": r["_id"], "observed": int(b.minutes.iloc[0]), "observed_at": now, "block_end": int(b.end.iloc[0])}); n_res += 1
        elif not len(b) and r["block_start"] < gmin:
            st.put({"_id": r["_id"], "observed": None, "observed_at": now, "note": "block fell out of the live window"})
    st.flush()
    beat = {"t": now, "new": n_new, "resolved": n_res, "fresh": bool(fresh), "last_minute": clean(last_min), "in_block": bool(in_block),
            "n_blocks_48h": len(F), "secs": round(time.time() - t_start, 1)}
    with open(LIVE / "heartbeat.jsonl", "a") as f:
        f.write(json.dumps(beat) + "\n")
    print(json.dumps(beat))


def status():
    p = LIVE / "log.jsonl"
    recs = {}
    for l in open(p):
        r = json.loads(l); recs.setdefault(r["_id"], {}).update(r)
    df = pd.DataFrame(recs.values())
    if "observed_at" not in df:
        df["observed_at"] = None
    print(df.groupby("model").agg(n=("_id", "size"), resolved=("observed_at", "count")))
    print(open(LIVE / "heartbeat.jsonl").readlines()[-3:])


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    {"train": train, "run": run, "status": status}[cmd]()
