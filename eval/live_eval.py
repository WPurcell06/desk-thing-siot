#!/usr/bin/env python3
"""Score the live predictions logged by eval/live_predict.py (9-10 Dec 2026).

    analysis/.venv/bin/python eval/live_eval.py            # from data/derived/live_predictions/log.jsonl
    analysis/.venv/bin/python eval/live_eval.py --mongo    # from deskhub.predictions_log instead

Only resolved predictions are scored.
  hazard15  ROC-AUC, Brier, positive rate; baseline = the training base rate (Brier only). Slots with Mac coverage
            < 50 % are dropped (a block cannot be seen without the Mac log).
  next10    top-1 and top-3 accuracy, log-loss; persistence (category now) as the baseline.
  blocklen  MAE (min), hit within ±15 min; training-median baseline.
95 % CIs: bootstrap over 2-hour blocks of prediction time (predictions close in time are not independent).
Writes eval/live_eval.json.
"""
import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench")))
LIVE = DATA_ROOT / "data/derived/live_predictions"


def load(use_mongo):
    if use_mongo:
        import live_predict
        return pd.DataFrame(list(live_predict.mongo().deskhub.predictions_log.find()))
    recs = {}
    for l in open(LIVE / "log.jsonl"):
        r = json.loads(l); recs.setdefault(r["_id"], {}).update(r)
    return pd.DataFrame(recs.values())


def boot(df, f, reps=2000, seed=0):
    df = df.assign(_blk=(df.predicted_at // 7200).astype(int))
    blocks = {k: g for k, g in df.groupby("_blk")}
    keys = list(blocks)
    pt = f(df)
    if len(keys) < 3:
        return {"value": None if pt is None else round(float(pt), 4), "ci95": None, "n_blocks": len(keys)}
    rng = np.random.default_rng(seed); v = []
    for _ in range(reps):
        s = pd.concat([blocks[k] for k in rng.choice(keys, len(keys))])
        try:
            x = f(s)
            if x is not None and np.isfinite(x):
                v.append(x)
        except ValueError:
            pass
    ci = [round(float(np.percentile(v, 2.5)), 4), round(float(np.percentile(v, 97.5)), 4)] if v else None
    return {"value": None if pt is None else round(float(pt), 4), "ci95": ci, "n_blocks": len(keys)}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--mongo", action="store_true"); a = ap.parse_args()
    from sklearn.metrics import roc_auc_score, brier_score_loss
    df = load(a.mongo)
    if "observed_at" not in df:
        df["observed_at"] = np.nan
    if "observed" not in df:
        df["observed"] = None
    out = {"n_logged": df.groupby("model").size().to_dict(),
           "n_resolved": df[df.observed_at.notna()].groupby("model").size().to_dict(),
           "range_utc": [pd.to_datetime(df.predicted_at.min(), unit="s").isoformat(), pd.to_datetime(df.predicted_at.max(), unit="s").isoformat()]}
    meta = json.load(open(DATA_ROOT / "data/derived/live_models/meta.json"))
    base_rate = meta["n"]["hazard_pos"] / meta["n"]["hazard_slots"]

    H = df[(df.model == "hazard15") & df.observed_at.notna()].copy()
    if len(H):
        H = H[H.get("mac_coverage", pd.Series(1.0, index=H.index)).fillna(0) >= 0.5]
        H["y"] = H.observed.astype(int); H["p"] = H.prediction.astype(float)
        auc = lambda d: roc_auc_score(d.y, d.p) if d.y.nunique() == 2 else None
        out["hazard15"] = {"n": len(H), "pos": int(H.y.sum()), "auc": boot(H, auc), "brier": boot(H, lambda d: brier_score_loss(d.y, d.p)),
                           "brier_base_rate": boot(H, lambda d: brier_score_loss(d.y, np.full(len(d), base_rate))), "train_base_rate": round(base_rate, 4)}
    N = df[(df.model == "next10") & df.observed_at.notna() & df.observed.notna()].copy()
    if len(N):
        N["top3l"] = N.top3.map(json.loads); N["pr"] = N.probs.map(json.loads)
        N["now"] = N.inputs.map(lambda s: json.loads(s).get("cat_now"))
        N["hit1"] = (N.prediction == N.observed).astype(float); N["hit3"] = [o in t for o, t in zip(N.observed, N.top3l)]
        N["ll"] = [-np.log(max(p.get(o, 0.0), 1e-4)) for p, o in zip(N.pr, N.observed)]
        N["persist"] = (N.now == N.observed).astype(float)
        out["next10"] = {"n": len(N), "top1": boot(N, lambda d: d.hit1.mean()), "top3": boot(N, lambda d: d.hit3.mean()),
                         "log_loss": boot(N, lambda d: d.ll.mean()), "persistence_top1": boot(N, lambda d: d.persist.mean()),
                         "observed_mix": N.observed.value_counts().to_dict()}
    B = df[(df.model == "blocklen") & df.observed_at.notna() & df.observed.notna()].copy()
    if len(B):
        B["err"] = (B.prediction.astype(float) - B.observed.astype(float)).abs()
        out["blocklen"] = {"n": len(B), "mae_min": boot(B, lambda d: d.err.mean()), "hit15": boot(B, lambda d: (d.err <= 15).mean()),
                           "rows": B[["block_start", "prediction", "observed"]].round(1).to_dict("records")}
    (HERE / "live_eval.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
