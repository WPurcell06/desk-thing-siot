"""Can the OPT4048 light sensor tell what the desk lamp is doing?

Ground truth: the lamp state the Pi polls (source "lamp": on, brightness 0-255, color_temp, lights Both/Front).
Light: OPT4048 at 10 Hz (lux, cct, CIE x/y), reduced in MongoDB to 5-s medians. Each lamp sample is joined to the
median of the 5-s light bins within +-5 s of it.

1. Step changes in lux and CCT at lamp on/off transitions and at colour-temperature / brightness changes.
2. On vs off from light alone: a log-lux threshold, and a logistic regression (log lux, cct, x, y, hour of day),
   both learned on the first 70 % of days and scored on the rest; day-block bootstrap 95 % CIs; day vs night.
3. Colour temperature (the lamp logs only two presets) and brightness from light while on.

Inputs are cached by a one-off pull (see --pull) to ~/dev/bench/data/derived/lamp_light/{lamp,light5s}.parquet.
    python eval/lamp_light.py [--pull]
"""
import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(os.path.expanduser("~/dev/bench/data/derived/lamp_light"))
OUT = Path(__file__).parent
TZ = "Europe/London"


def pull():
    import pymongo
    env = dict(l.strip().split("=", 1) for l in open(os.path.expanduser("~/dev/bench/hub/deploy/.env.local")) if "=" in l and not l.startswith("#"))
    S = pymongo.MongoClient("192.0.2.10", 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"]).deskhub.samples
    DATA.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([dict(t=d["ts_sensor"], **d["value"]) for d in S.find({"source": "lamp"}, {"ts_sensor": 1, "value": 1})]).to_parquet(DATA / "lamp.parquet")
    med = lambda f: {"$median": {"input": "$" + f, "method": "approximate"}}
    pipe = [{"$match": {"source": "light"}},
            {"$project": {"b": {"$subtract": ["$ts_sensor", {"$mod": ["$ts_sensor", 5]}]}, "lux": "$value.lux", "cct": "$value.cct", "x": "$value.x", "y": "$value.y"}},
            {"$group": {"_id": "$b", "lux": med("lux"), "cct": med("cct"), "x": med("x"), "y": med("y"), "n": {"$sum": 1}}}]
    pd.DataFrame(list(S.aggregate(pipe, allowDiskUse=True))).rename(columns={"_id": "t"}).sort_values("t").to_parquet(DATA / "light5s.parquet")


def join():
    L = pd.read_parquet(DATA / "lamp.parquet").sort_values("t").reset_index(drop=True)
    G = pd.read_parquet(DATA / "light5s.parquet").sort_values("t").reset_index(drop=True)
    gc = G.t.values + 2.5   # bin centre
    lo = np.searchsorted(gc, L.t.values - 5, "left"); hi = np.searchsorted(gc, L.t.values + 5, "right")
    for c in ("lux", "cct", "x", "y"):
        v = G[c].values
        L[c] = [np.nanmedian(v[a:b]) if b > a else np.nan for a, b in zip(lo, hi)]
    L = L.dropna(subset=["lux"]).copy()
    L["on"] = L["on"].astype(bool)
    L["loglux"] = np.log10(L.lux.clip(lower=0.01))
    loc = pd.to_datetime(L.t, unit="s", utc=True).dt.tz_convert(TZ)
    L["day"] = loc.dt.date.astype(str); L["hour"] = loc.dt.hour + loc.dt.minute / 60
    # December in London: sun down before ~16:00 and up after ~08:00. Night = 17:00-07:00, day = 09:00-15:00.
    L["period"] = np.where((L.hour >= 17) | (L.hour < 7), "night", np.where((L.hour >= 9) & (L.hour < 15), "day", "twilight"))
    return L


def minute_grid(L, cap_s=6 * 3600, guard_s=120):
    """Lamp records are change-driven (dense on some days, hours apart on others), so per-poll rows over-weight a
    few days. Instead: one row per minute, lamp state = the last record (held at most 6 h), light = median of the
    minute's 5-s bins; minutes within 2 min of a state change are dropped."""
    G = pd.read_parquet(DATA / "light5s.parquet")
    G["m"] = (G.t // 60) * 60
    M = G.groupby("m").agg(lux=("lux", "median"), cct=("cct", "median"), x=("x", "median"), y=("y", "median")).reset_index().rename(columns={"m": "t"})
    Ls = L.sort_values("t")[["t", "on", "brightness", "color_temp"]].rename(columns={"t": "t_rec"})
    M = pd.merge_asof(M.sort_values("t"), Ls, left_on="t", right_on="t_rec", direction="backward")
    M = M[(M.t - M.t_rec) <= cap_s].dropna(subset=["on", "lux"]).copy()
    ch = Ls.t_rec[Ls.on.astype(bool) != Ls.on.astype(bool).shift()].values[1:]
    near = np.zeros(len(M), bool); tt = M.t.values
    i = np.searchsorted(ch, tt); 
    for j in (i - 1, i):
        ok = (j >= 0) & (j < len(ch)); near[ok] |= np.abs(tt[ok] - ch[j[ok]]) < guard_s
    M = M[~near].copy(); M["on"] = M.on.astype(bool)
    M["loglux"] = np.log10(M.lux.clip(lower=0.01))
    loc = pd.to_datetime(M.t, unit="s", utc=True).dt.tz_convert(TZ)
    M["day"] = loc.dt.date.astype(str); M["hour"] = loc.dt.hour + loc.dt.minute / 60
    M["period"] = np.where((M.hour >= 17) | (M.hour < 7), "night", np.where((M.hour >= 9) & (M.hour < 15), "day", "twilight"))
    return M


def clean_events(L, hold_s=120):
    """On/off transitions where the old state held >= 2 min before and the new one >= 2 min after; light median
    over [-120, -30] s vs [+10, +100] s around the record (records can lag the switch by a poll)."""
    G = pd.read_parquet(DATA / "light5s.parquet").sort_values("t"); Ls = L.sort_values("t").reset_index(drop=True)
    on = Ls.on.astype(bool).values; t = Ls.t.values; idx = np.where(on[1:] != on[:-1])[0] + 1
    out = {"off_to_on": [], "on_to_off": []}
    for k in idx:
        prev_change = t[idx[idx < k][-1]] if (idx < k).any() else -np.inf
        nxt = idx[idx > k]; next_change = t[nxt[0]] if len(nxt) else np.inf
        if t[k] - prev_change < hold_s or next_change - t[k] < hold_s:
            continue
        b = G[(G.t >= t[k] - 120) & (G.t < t[k] - 30)]; a = G[(G.t >= t[k] + 10) & (G.t < t[k] + 100)]
        if len(b) < 5 or len(a) < 5:
            continue
        out["off_to_on" if on[k] else "on_to_off"].append((np.log10(max(a.lux.median(), .01)) - np.log10(max(b.lux.median(), .01)),
                                                         a.lux.median() - b.lux.median(), a.cct.median() - b.cct.median()))
    res = {}
    for k, v in out.items():
        v = np.array(v)
        q = lambda c: [round(float(x), 2) for x in np.percentile(v[:, c], [25, 50, 75])] if len(v) else None
        res[k] = {"n": int(len(v)), "dlog10lux_q25_50_75": q(0), "dlux_q25_50_75": q(1), "dcct_K_q25_50_75": q(2)}
    return res


def events(L):
    d = L.t.diff(); ok = d.between(0, 30)   # consecutive polls only
    prev = L.shift(1); out = {}
    def summ(mask, col):
        x = (L[col] - prev[col])[mask].dropna()
        if col == "lux":
            x = np.log10(L.lux.clip(lower=0.01))[mask] - np.log10(prev.lux.clip(lower=0.01))[mask]
        q = np.percentile(x, [25, 50, 75]) if len(x) else [np.nan] * 3
        return {"n": int(len(x)), "median": round(float(q[1]), 3), "iqr": [round(float(q[0]), 3), round(float(q[2]), 3)]}
    on_up = ok & L.on & ~prev.on.astype(bool); on_dn = ok & ~L.on & prev.on.astype(bool)
    ct = ok & L.on & prev.on.astype(bool) & (L.color_temp != prev.color_temp)
    br = ok & L.on & prev.on.astype(bool) & ((L.brightness - prev.brightness).abs() >= 25)
    for name, m in (("off_to_on", on_up), ("on_to_off", on_dn), ("cct_preset_change", ct), ("brightness_change_ge25", br)):
        out[name] = {"log10_lux": summ(m, "lux"), "cct_K": summ(m, "cct")}
        if name == "lux_abs":
            pass
    out["off_to_on"]["lux_abs"] = summ(on_up, "lux_lin") if False else None
    x = (L.lux - prev.lux)[on_up]; out["off_to_on"]["lux_delta_median"] = round(float(x.median()), 2) if len(x) else None
    x = (L.lux - prev.lux)[on_dn]; out["on_to_off"]["lux_delta_median"] = round(float(x.median()), 2) if len(x) else None
    return out


def metrics(y, p):
    y = np.asarray(y, bool); p = np.asarray(p, bool)
    tp = int((y & p).sum()); tn = int((~y & ~p).sum()); fp = int((~y & p).sum()); fn = int((y & ~p).sum()); n = tp + tn + fp + fn
    acc = (tp + tn) / n
    sens = tp / (tp + fn) if tp + fn else np.nan; spec = tn / (tn + fp) if tn + fp else np.nan
    pe = ((tp + fp) * (tp + fn) + (tn + fn) * (tn + fp)) / n ** 2
    return {"n": n, "acc": acc, "bal_acc": np.nanmean([sens, spec]), "kappa": (acc - pe) / (1 - pe) if pe < 1 else np.nan,
            "confusion": {"tp": tp, "fn": fn, "fp": fp, "tn": tn}}


def boot(df, pred_col, reps=2000):
    days = df.day.unique(); rng = np.random.default_rng(0); vals = {"acc": [], "bal_acc": [], "kappa": []}
    groups = {d: g for d, g in df.groupby("day")}
    for _ in range(reps):
        s = pd.concat([groups[d] for d in rng.choice(days, len(days))])
        m = metrics(s.on, s[pred_col])
        for k in vals:
            vals[k].append(m[k])
    return {k: [round(float(np.nanpercentile(v, 2.5)), 3), round(float(np.nanpercentile(v, 97.5)), 3)] for k, v in vals.items()}


def report(df, col):
    m = metrics(df.on, df[col]); r = {k: (round(float(v), 3) if k != "confusion" and k != "n" else v) for k, v in m.items()}
    r["ci95"] = boot(df, col); r["days"] = int(df.day.nunique())
    return r


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--pull", action="store_true"); a = ap.parse_args()
    if a.pull:
        pull()
    L = join()
    res = {"n_lamp_samples": int(len(L)), "days": sorted(L.day.unique().tolist()), "on_frac": round(float(L.on.mean()), 3)}
    res["events_consecutive_polls"] = events(L)
    res["events_clean"] = clean_events(L)
    P = L          # per-poll rows (kept for the colour/brightness checks)
    L = minute_grid(P)
    res["minute_grid"] = {"n_minutes": int(len(L)), "on_frac": round(float(L.on.mean()), 3), "days": int(L.day.nunique())}
    days = sorted(L.day.unique()); cut = days[int(round(0.7 * len(days))) - 1]
    tr, te = L[L.day <= cut].copy(), L[L.day > cut].copy()
    res["split"] = {"train_days": [days[0], cut], "test_days": [days[len([d for d in days if d <= cut])], days[-1]],
                    "n_train": int(len(tr)), "n_test": int(len(te)), "test_on_frac": round(float(te.on.mean()), 3)}
    # threshold on log lux: maximise balanced accuracy on train
    grid = np.linspace(tr.loglux.min(), tr.loglux.max(), 400)
    ba = [metrics(tr.on, tr.loglux > g)["bal_acc"] for g in grid]; th = float(grid[int(np.nanargmax(ba))])
    te["p_thr"] = te.loglux > th; res["threshold_lux"] = round(10 ** th, 2)
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    feat = lambda d: np.c_[d.loglux, d.cct, d.x.fillna(d.x.median()), d.y.fillna(d.y.median()), np.sin(2 * np.pi * d.hour / 24), np.cos(2 * np.pi * d.hour / 24)]
    lr = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000)).fit(feat(tr), tr.on)
    te["p_lr"] = lr.predict(feat(te)).astype(bool)
    res["onoff"] = {}
    for name, col in (("threshold", "p_thr"), ("logistic", "p_lr")):
        res["onoff"][name] = {"all": report(te, col)}
        for per in ("night", "day", "twilight"):
            s = te[te.period == per]
            if len(s) > 50 and s.on.nunique() == 2:
                res["onoff"][name][per] = report(s, col)
            elif len(s):
                res["onoff"][name][per] = {"n": int(len(s)), "on_frac": round(float(s.on.mean()), 3), "acc": round(float((s.on == s[col]).mean()), 3), "note": "one class only"}
    # 3. colour preset and brightness while on (all days, time split as above)
    Ptr, Pte = P[P.day <= cut], P[P.day > cut]
    on_tr, on_te = Ptr[Ptr.on], Pte[Pte.on]
    L = P
    cts = sorted(L.color_temp.dropna().unique().tolist()); res["cct_presets_logged"] = cts
    if len(cts) == 2 and on_te.color_temp.nunique() == 2 and on_tr.color_temp.nunique() == 2:
        hi = cts[1]
        g = np.linspace(on_tr.cct.min(), on_tr.cct.max(), 400)
        b2 = [metrics(on_tr.color_temp == hi, on_tr.cct > x)["bal_acc"] for x in g]; tc = float(g[int(np.nanargmax(b2))])
        m = metrics(on_te.color_temp == hi, on_te.cct > tc)
        res["cct_preset"] = {"threshold_K": round(tc), "n_test": m["n"], "acc": round(m["acc"], 3), "bal_acc": round(m["bal_acc"], 3), "kappa": round(m["kappa"], 3)}
    else:
        res["cct_preset"] = {"note": "both presets not present in train and test while on",
                             "on_counts": {str(k): int(v) for k, v in L[L.on].color_temp.value_counts().items()}}
    by = L[L.on].groupby("color_temp").agg(n=("cct", "size"), sensor_cct_median=("cct", "median"),
                                            sensor_cct_iqr=("cct", lambda s: float(s.quantile(.75) - s.quantile(.25))))
    res["cct_by_preset"] = {str(k): {kk: round(float(vv), 1) for kk, vv in r.items()} for k, r in by.iterrows()}
    nt = L[L.on & (L.period == "night")]
    if len(nt) > 20:
        rho = nt[["brightness", "lux"]].corr(method="spearman").iloc[0, 1]
        Ltr, Lte = nt[nt.day <= cut], nt[nt.day > cut]
        if len(Ltr) > 10 and len(Lte) > 10:
            c = np.polyfit(Ltr.lux, Ltr.brightness, 1); mae = float(np.abs(np.polyval(c, Lte.lux) - Lte.brightness).mean())
        else:
            mae = None
        res["brightness_night"] = {"n": int(len(nt)), "spearman_lux": round(float(rho), 3), "linear_mae_0_255_test": None if mae is None else round(mae, 1)}
    json.dump(res, open(OUT / "lamp_light.json", "w"), indent=1, default=str)
    figure(minute_grid(P), te, th, OUT / "fig_lamp_light.png")
    print(json.dumps(res, indent=1, default=str))


def figure(L, te, th, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 3, figsize=(13, 3.8))
    for per, c in (("night", "#3b5bdb"), ("day", "#f08c00")):
        s = L[L.period == per]
        ax[0].hist([s.loglux[~s.on], s.loglux[s.on]], bins=60, histtype="step", color=[c, c], ls=["--", "-"], label=["%s, lamp off" % per, "%s, lamp on" % per])
    ax[0].axvline(th, color="k", lw=1); ax[0].set_xlabel("log10 lux (1-min median)"); ax[0].set_ylabel("minutes"); ax[0].legend(fontsize=7)
    ax[0].set_title("Light per minute by lamp state (all days)")
    s = L[L.on]
    for ct, c in zip(sorted(s.color_temp.dropna().unique()), ("#e8590c", "#1c7ed6")):
        ax[1].scatter(s[s.color_temp == ct].brightness, s[s.color_temp == ct].lux, s=4, alpha=.4, color=c, label="preset %d K" % ct)
    ax[1].set_xlabel("lamp brightness (0-255)"); ax[1].set_ylabel("lux"); ax[1].set_yscale("log"); ax[1].legend(fontsize=7); ax[1].set_title("Lux vs commanded brightness (lamp on, per minute)")
    t = te.sort_values("t"); tt = pd.to_datetime(t.t, unit="s")
    ax[2].plot(tt, t.lux, lw=.6, color="#495057"); ax[2].fill_between(tt, 0, t.lux.max(), where=t.on, color="#ffd43b", alpha=.3, step="post", label="lamp on")
    ax[2].set_yscale("symlog"); ax[2].set_title("Test days: lux with lamp state"); ax[2].legend(fontsize=7); ax[2].tick_params(axis="x", labelrotation=30, labelsize=7)
    fig.tight_layout(); fig.savefig(path, dpi=150)


if __name__ == "__main__":
    main()
