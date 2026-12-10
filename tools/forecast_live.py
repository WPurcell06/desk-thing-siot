"""Live A3 forecast for the Desk Thing app: fit the two A3 random forests, then every few minutes read the
Mac activity log, rebuild today's focus blocks with the same rule as the analysis, predict, and PUT the
result to the Hub (PUT /api/forecast, agent-scope token). The Hub serves it to the phone at GET /api/forecast.

    DESK_REPO=~/dev/bench ~/dev/bench/analysis/.venv/bin/python ~/dev/bench-ios/tools/forecast_live.py train          # fit on explore/out/*.parquet -> models/out/forecast_models.joblib
    DESK_REPO=~/dev/bench ~/dev/bench/analysis/.venv/bin/python ~/dev/bench-ios/tools/forecast_live.py once --dry-run # compute and print, send nothing
    DESK_REPO=~/dev/bench ~/dev/bench/analysis/.venv/bin/python ~/dev/bench-ios/tools/forecast_live.py loop           # every 5 min, PUT to the Hub

Models (same as a3_focus.py, fitted on all 17 Nov - 5 Dec data instead of the train split):
- hazard: RandomForestClassifier(500, min_samples_leaf=10) on hour, dow, since_last_h, worked_today, dtd;
  P(a focus block starts in this 15-min slot). Only asked when not already in a block, as in training.
- block length: RandomForestRegressor(500, min_samples_leaf=3) on log(minutes). The live version drops
  desk_at_start and cat_code (not computable from the Mac log alone at block start); its test-week MAE under the
  analysis split is stored in the model file and printed by `train`. The range is the 10th-90th percentile of the
  per-tree predictions.
Focus block = Mac auto_state "working" (minute mode, >= 6 rows) runs >= 15 min, gaps <= 2 min merged. Day = 04:00-04:00.
Live (today) a working minute also needs desk-radar presence, so automation on the Mac with nobody at the desk is not a block.
Work away from the desk is counted separately (away_minutes): no radar presence, but in >= half of the minute's samples the
Mac is unlocked, had keyboard/trackpad input in the last 60 s and has a work app in front. deep_work_minutes_today = desk_minutes
+ away_minutes. Display/video power assertions play no part.

Hub address and token: HUB_URL (default http://nas.local:8787, the LAN; no Cloudflare headers needed) and
~/.config/gsd/tokens/mac-agent. The token is never printed.
"""
import argparse
import glob
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nas_common  # noqa: E402  (same Mongo/env handling on the Mac and in the NAS container)

HERE = os.path.dirname(os.path.abspath(__file__))
# the cleaned parquet, Canvas deadlines and raw Mac log are git-ignored, so they live in the main checkout;
# DESK_REPO points there when this file runs from another worktree
REPO = os.environ.get("DESK_REPO") or os.path.dirname(HERE)
ANALYSIS = os.path.join(REPO, "analysis")
MODEL_PATH = os.environ.get("MODEL_PATH") or os.path.join(ANALYSIS, "models", "out", "forecast_models.joblib")
DEADLINES_CSV = os.environ.get("DEADLINES_CSV") or os.path.join(ANALYSIS, "explore/cache/canvas_deadlines.csv")
SPLIT = pd.Timestamp("2026-11-29").date()   # same time-ordered split as models/common.py
TZ = "Europe/London"
FH = ["hour", "dow", "since_last_h", "worked_today", "dtd"]
FD = ["hour_s", "dow", "prev_len", "gap_before", "n_today", "work_today_before", "dtd"]
# foreground-app categories that count as work when away from the desk (video/power assertions are ignored)
WORK_CATEGORIES = nas_common.WORK_CATEGORIES
OUTAGE = (pd.Timestamp("2026-11-22 02:03", tz=TZ).value // 10**9, pd.Timestamp("2026-11-24 17:07", tz=TZ).value // 10**9)


def deadlines():
    dl = pd.read_csv(DEADLINES_CSV)
    dl = dl[dl.weight_note == "major"]
    return ((pd.to_datetime(dl.due_utc) - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)).tolist()


def dtd(t, dl):
    f = [(d - t) / 86400 for d in dl if d > t]
    return min(f) if f else np.nan


def local(t):
    return pd.Timestamp(t, unit="s", tz="UTC").tz_convert(TZ)


def day_of(t):
    return (local(t) - pd.Timedelta(hours=4)).date()


# ---------------- training ----------------
def block_features(F, dl):
    F = F.sort_values("start").reset_index(drop=True).copy()
    sl = pd.to_datetime(F.start, unit="s", utc=True).dt.tz_convert(TZ)
    F["hour_s"] = sl.dt.hour + sl.dt.minute / 60
    F["dow"] = sl.dt.dayofweek
    F["prev_len"] = F.minutes.shift(1)
    F["gap_before"] = (F.start - F.end.shift(1)) / 60
    F["n_today"] = F.groupby("date").cumcount()
    F["work_today_before"] = F.groupby("date").minutes.cumsum() - F.minutes
    F["dtd"] = [dtd(t, dl) for t in F.start]
    return F


def train():
    dl = deadlines()
    G = pd.read_parquet(os.path.join(ANALYSIS, "explore/out/grid_1min.parquet"))
    F = block_features(pd.read_parquet(os.path.join(ANALYSIS, "explore/out/focus_blocks.parquet")), dl)

    def rf_dur():
        return RandomForestRegressor(500, min_samples_leaf=3, random_state=0)

    tr, te = F[F.date < SPLIT], F[F.date >= SPLIT]
    m = rf_dur().fit(tr[FD].fillna(-1), np.log(tr.minutes))
    mae = float(np.abs(np.exp(m.predict(te[FD].fillna(-1))) - te.minutes).mean())
    base = float(np.abs(tr.minutes.median() - te.minutes).mean())
    dur = rf_dur().fit(F[FD].fillna(-1), np.log(F.minutes))

    # hazard slots, exactly as a3_focus.py
    S = G[["t_utc", "date", "hour", "dow"]].copy()
    S["slot"] = S.t_utc // 900 * 900
    S = S.groupby("slot").agg(date=("date", "first"), hour=("hour", "first"), dow=("dow", "first")).reset_index()
    starts = set((F.start // 900 * 900).astype(int))
    S["y"] = S.slot.isin(starts).astype(int)
    inblock = np.zeros(len(S), bool)
    for a, b in zip(F.start.values, F.end.values):
        inblock |= (S.slot.values >= a) & (S.slot.values < b - 900)
    ends = F.end.values
    last_end = np.array([ends[ends <= s].max() if (ends <= s).any() else np.nan for s in S.slot])
    S["since_last_h"] = (S.slot - last_end) / 3600
    S["worked_today"] = [F[(F.date == d) & (F.end <= s)].minutes.sum() for d, s in zip(S.date, S.slot)]
    S["dtd"] = [dtd(s, dl) for s in S.slot]
    S = S[~inblock & ~((S.slot >= OUTAGE[0]) & (S.slot < OUTAGE[1]))]
    haz = RandomForestClassifier(500, min_samples_leaf=10, random_state=0).fit(S[FH].fillna(99), S.y)

    meta = {"trained_at": datetime.now(timezone.utc).isoformat(), "n_blocks": len(F), "n_slots": len(S),
            "dur_test_mae_min": round(mae, 1), "dur_test_median_baseline_mae_min": round(base, 1),
            "features_hazard": FH, "features_duration": FD}
    os.makedirs(os.path.dirname(MODEL_PATH), exist_ok=True)
    joblib.dump({"hazard": haz, "duration": dur, "meta": meta}, MODEL_PATH)
    print(json.dumps(meta, indent=1))


# ---------------- live ----------------
def runs(mask, t, gap_min=2, min_len=15):
    idx = np.where(mask)[0]
    if not len(idx):
        return []
    out, s, p = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - p > gap_min + 1:
            out.append((s, p))
            s = i
        p = i
    out.append((s, p))
    return [(int(t[a]), int(t[b]) + 60, int(b - a + 1)) for a, b in out if b - a + 1 >= min_len]


def mac_minutes(since, now):
    """1-min grid of the Mac auto_state from the raw activity log (newest files only), or from MongoDB on the NAS."""
    if nas_common.mac_from_mongo():
        m = nas_common.mac_minutes_mongo(since, now + 60).set_index("t").rename(columns={"auto_state": "state"})
        grid = pd.DataFrame(index=range(int(since // 60 * 60), int(now // 60 * 60) + 60, 60)).join(m[["n", "state", "act"]])
        grid["working"] = (grid.state == "working") & (grid.n >= 6)
        grid["active"] = grid.working & (grid.act >= 0.5)
        return grid
    rows = []
    files = sorted(glob.glob(os.path.join(REPO, "data/raw/mac/*/mac-*.jsonl")))
    for path in files:
        if os.path.getmtime(path) < since:
            continue
        with open(path) as fh:
            for line in fh:
                if '"auto_state"' not in line:
                    continue
                try:
                    e = json.loads(line)
                    t = float(e["ts_sensor"])
                except (ValueError, KeyError, TypeError):
                    continue
                if since <= t <= now:
                    v = e["value"]
                    idle = v.get("idle_s")
                    # a sample with a person at the keyboard: unlocked, input in the last 60 s, a work app in front
                    active = (not v.get("locked")) and idle is not None and idle < 60 and v.get("category") in WORK_CATEGORIES
                    rows.append((int(t // 60 * 60), v.get("auto_state"), active))
    if not rows:
        return pd.DataFrame(columns=["working", "active"])
    d = pd.DataFrame(rows, columns=["minute", "state", "active"])
    m = d.groupby("minute").agg(n=("state", "size"), state=("state", lambda s: s.mode().iloc[0]), act=("active", "mean"))
    grid = pd.DataFrame(index=range(int(since // 60 * 60), int(now // 60 * 60) + 60, 60))
    grid = grid.join(m)
    grid["working"] = (grid.state == "working") & (grid.n >= 6)
    grid["active"] = grid.working & (grid.act >= 0.5)
    return grid


def radar_present_minutes(since, now):
    """Minutes since `since` in which the desk radar saw someone (presence in >= 50% of frames, >= 400 frames).
    Read-only aggregation in MongoDB. Returns a set of minute timestamps, or None if the radar can't be read."""
    try:
        c = nas_common.mongo_samples()
        a = datetime.fromtimestamp(since, timezone.utc).replace(tzinfo=None)
        rows = c.aggregate([{"$match": {"ts": {"$gte": a}, "source": "radar"}},
                            {"$group": {"_id": {"$dateTrunc": {"date": "$ts", "unit": "minute"}}, "n": {"$sum": 1},
                                        "p": {"$avg": {"$cond": ["$value.presence", 1, 0]}}}}])
        return {int(r["_id"].replace(tzinfo=timezone.utc).timestamp()) for r in rows if r["n"] >= 400 and r["p"] >= 0.5}
    except Exception as e:
        print("radar unavailable:", repr(e), file=sys.stderr, flush=True)
        return None


def compute(models, now=None):
    now = now or time.time()
    dl = deadlines()
    grid = mac_minutes(now - 8 * 86400, now)
    # Today's minutes count as work only when the desk radar also saw someone. Mac activity alone can come from
    # automation (agents, builds, caffeinate holding a display assertion) while nobody is at the desk.
    # Earlier days keep the Mac-only definition the models were trained on (they only feed lag features).
    day_start = now - ((local(now) - pd.Timedelta(hours=4)).hour * 3600 + local(now).minute * 60 + local(now).second)
    present = radar_present_minutes(day_start, now)
    away_min = 0
    if not grid.empty:
        today_rows = grid.index >= day_start
        # Work away from the desk: no radar presence, but the Mac shows a person at the keyboard (see mac_minutes).
        # Counted in blocks of >= 15 min like desk work; reported separately as away_minutes.
        away = (grid.active.fillna(False).astype(bool) & today_rows
                & ~(grid.index.isin(present) if present is not None else np.zeros(len(grid), bool)))
        if away.any():
            away_min = int(sum(b[2] for b in runs(away.values, grid.index.values) if b[0] >= day_start))
        if present is None:
            grid.loc[today_rows, "working"] = False      # no radar: claim no block rather than a false one
        else:
            grid.loc[today_rows, "working"] = grid.loc[today_rows, "working"] & grid.index[today_rows].isin(present)
    if grid.empty or not grid.working.any():
        blocks = []
    else:
        blocks = runs(grid.working.values, grid.index.values)
    # a block is open when the newest run reaches the last 3 minutes
    open_block = blocks[-1] if blocks and blocks[-1][1] >= now - 180 else None
    done = [b for b in blocks if b is not open_block]
    today = day_of(now)
    today_done = [b for b in done if day_of(b[0]) == today]
    deep = sum(b[2] for b in today_done) + (open_block[2] if open_block and day_of(open_block[0]) == today else 0)
    lt = local(now)
    out = {"computed_at": datetime.now(timezone.utc).isoformat(), "deep_work_minutes_today": int(deep) + away_min,
           "desk_minutes": int(deep), "away_minutes": away_min,
           "in_block": open_block is not None, "hazard_15m": None, "block_length": None,
           "model": "A3 RF (hazard 5 feat, length 7 feat), trained " + models["meta"]["trained_at"][:10]}

    if open_block:      # length of the block in progress, from its start
        start, prev = open_block[0], (done[-1] if done else None)
        before = [b for b in today_done if b[1] <= start]
    else:               # length of a block if one starts now; plus the hazard
        start, prev = now, (done[-1] if done else None)
        before = today_done
        since_last_h = (now - prev[1]) / 3600 if prev else np.nan
        xh = pd.DataFrame([{"hour": lt.hour + lt.minute / 60, "dow": lt.day_of_week, "since_last_h": since_last_h,
                            "worked_today": sum(b[2] for b in today_done), "dtd": dtd(now, dl)}])[FH].fillna(99)
        out["hazard_15m"] = round(float(models["hazard"].predict_proba(xh)[0, 1]), 3)

    sl = local(start)
    xd = pd.DataFrame([{"hour_s": sl.hour + sl.minute / 60, "dow": sl.day_of_week,
                        "prev_len": prev[2] if prev else np.nan,
                        "gap_before": (start - prev[1]) / 60 if prev else np.nan,
                        "n_today": len(before), "work_today_before": sum(b[2] for b in before),
                        "dtd": dtd(start, dl)}])[FD].fillna(-1)
    trees = np.array([t.predict(xd.values)[0] for t in models["duration"].estimators_])
    out["block_length"] = {"median_min": round(float(np.exp(np.median(trees))), 1),
                           "lo_min": round(float(np.exp(np.percentile(trees, 10))), 1),
                           "hi_min": round(float(np.exp(np.percentile(trees, 90))), 1)}
    return out


def put(doc):
    base = os.environ.get("HUB_URL", "http://nas.local:8787").rstrip("/")
    tok = nas_common.token("mac-agent")
    req = urllib.request.Request(base + "/api/forecast", data=json.dumps(doc).encode(), method="PUT",
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json",
                                          "User-Agent": "desk-forecaster"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["train", "once", "loop"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--every", type=int, default=300, help="seconds between runs in loop mode")
    a = ap.parse_args()
    if a.cmd == "train":
        return train()
    if not os.path.exists(MODEL_PATH):
        train()
    models = joblib.load(MODEL_PATH)
    while True:
        try:
            doc = compute(models)
            if os.environ.get("FORECAST_HOST"):   # shows where it ran, e.g. "... @nas"
                doc["model"] = (str(doc.get("model") or "") + " @" + os.environ["FORECAST_HOST"])[:120]
            print(json.dumps(doc), flush=True)
            if not a.dry_run:
                print("PUT /api/forecast ->", put(doc), flush=True)
        except Exception as e:  # keep looping through a NAS restart or a half-written log line
            print("forecast failed:", repr(e), file=sys.stderr, flush=True)
            if a.cmd == "once":
                raise
        if a.cmd == "once":
            return
        time.sleep(a.every)


if __name__ == "__main__":
    main()
