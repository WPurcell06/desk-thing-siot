"""Refit raw -> true distance on 9 Dec run 2 (80, 120 cm; 50 cm excluded: stuck at 77 cm, SD 0) plus the 23:29 short
run (70, 95 after its first 15 s, 120 cm). Linear on frames, CIs by step-and-block bootstrap, leave-one-step-out CV."""
import json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from radar_cal_analyse import frames_from_mongo, load_log, SETTLE_S, DATA_ROOT

def step_frames(log, keep, relabel=None, late=None):
    _, steps, _ = load_log(log); out = []
    F = frames_from_mongo(min(s["start"] for s in steps), max(s["end"] for s in steps))
    for s in steps:
        if s["kind"] != "hold" or s.get("truth_cm") not in keep: continue
        t = (relabel or {}).get(s["truth_cm"], s["truth_cm"])
        t0 = s["start"] + max(SETTLE_S, (late or {}).get(t, 0))
        m = (F[:, 0] >= t0) & (F[:, 0] < s["end"]) & (F[:, 2] > 0)
        out.append(("%s_%d" % (Path(log).stem[-6:], t), t, F[m, 2]))
    return out

R = DATA_ROOT / "data/raw/radar_cal"
S = step_frames(R / "radar-cal-20261209-031241.jsonl", (80, 120)) + \
    step_frames(R / "radar-cal-20261209-231618.jsonl", (50, 80, 120), {50: 70, 80: 95}, late={95: 15})
x = np.concatenate([d for _, _, d in S]); y = np.concatenate([np.full(len(d), t) for _, t, d in S])
b, a = np.polyfit(x, y, 1)
rng = np.random.default_rng(0); bs = []
for _ in range(3000):   # resample steps, then 5-s blocks within each step
    xs, ys = [], []
    for k in rng.integers(0, len(S), len(S)):
        _, t, d = S[k]; nb = max(1, len(d) // 50); B = d[: nb * 50].reshape(nb, -1) if len(d) >= 50 else d[None]
        dd = B[rng.integers(0, len(B), len(B))].ravel(); xs.append(dd); ys.append(np.full(len(dd), t))
    xs, ys = np.concatenate(xs), np.concatenate(ys)
    if np.ptp(xs) > 0: bs.append(np.polyfit(xs, ys, 1))
bs = np.array(bs)
res = {"steps": [{"step": n, "truth": t, "n": len(d), "raw_mean": round(float(d.mean()), 1), "raw_sd": round(float(d.std()), 1)} for n, t, d in S],
       "a": round(float(a), 2), "b": round(float(b), 4),
       "a_ci95": [round(float(np.percentile(bs[:, 1], q)), 1) for q in (2.5, 97.5)],
       "b_ci95": [round(float(np.percentile(bs[:, 0], q)), 3) for q in (2.5, 97.5)]}
for st in res["steps"]:
    st["resid_mean"] = round(float(a + b * st["raw_mean"] - st["truth"]), 1)
cv, cvraw = [], []
for i, (n, t, d) in enumerate(S):
    xo = np.concatenate([dd for j, (_, _, dd) in enumerate(S) if j != i]); yo = np.concatenate([np.full(len(dd), tt) for j, (_, tt, dd) in enumerate(S) if j != i])
    bb, aa = np.polyfit(xo, yo, 1); e = aa + bb * d - t
    cv.append({"step": n, "n": len(d), "bias": round(float(e.mean()), 1), "mae": round(float(np.abs(e).mean()), 1)}); cvraw.append(np.abs(e))
allcv = np.concatenate(cvraw); res["loso_cv"] = cv; res["loso_cv_mae_frames"] = round(float(allcv.mean()), 1)
res["loso_cv_mae_steps"] = round(float(np.mean([c["mae"] for c in cv])), 1)
res["raw_mae_same_steps"] = round(float(np.mean([abs(d - t).mean() for _, t, d in S])), 1)
# quadratic check
c2 = np.polyfit(x, y, 2); res["quad_coef"] = [round(float(v), 5) for v in c2]
res["offset_only"] = round(float(np.mean([t - d.mean() for _, t, d in S])), 1)
json.dump(res, open(Path(__file__).parent / "refit_combined.json", "w"), indent=1)
print(json.dumps(res, indent=1))

# leave-one-run-out: fit on one session, test on the other (linear and constant offset) vs raw
runs = {"morning": [s for s in S if s[0].startswith("031241")], "tonight": [s for s in S if s[0].startswith("231618")]}
lorо = {}
for fit_on, test_on in (("morning", "tonight"), ("tonight", "morning")):
    Fs, Ts = runs[fit_on], runs[test_on]
    xf = np.concatenate([d for _, _, d in Fs]); yf = np.concatenate([np.full(len(d), t) for _, t, d in Fs])
    bl, al = np.polyfit(xf, yf, 1); off = float(np.mean(yf - xf))
    xt = np.concatenate([d for _, _, d in Ts]); yt = np.concatenate([np.full(len(d), t) for _, t, d in Ts])
    m = lambda e: round(float(np.abs(e).mean()), 1)
    lorо["fit_%s_test_%s" % (fit_on, test_on)] = {"n_test": int(len(xt)), "raw_mae": m(xt - yt),
        "linear": {"a": round(float(al), 2), "b": round(float(bl), 4), "mae": m(al + bl * xt - yt)},
        "offset": {"c": round(off, 1), "mae": m(xt + off - yt)}}
res["leave_one_run_out"] = lorо
json.dump(res, open(Path(__file__).parent / "refit_combined.json", "w"), indent=1)
print(json.dumps(lorо, indent=1))
