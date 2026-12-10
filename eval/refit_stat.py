"""Per-step MODE / MEDIAN / MEAN of raw dist_cm (after the 5 s settle) as the step reading; n = one value per step.
Morning fit on tonight, and leave-one-run-out for linear and constant offset, each with the same statistic."""
import json, sys
from collections import Counter
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from radar_cal_analyse import frames_from_mongo, load_log, SETTLE_S, DATA_ROOT

R = DATA_ROOT / "data/raw/radar_cal"
def steps(log, relabel=None, late=None):
    _, st, _ = load_log(log); F = frames_from_mongo(min(s["start"] for s in st), max(s["end"] for s in st)); out = {}
    for s in st:
        if s["kind"] == "hold" and s.get("truth_cm"):
            t = (relabel or {}).get(s["truth_cm"], s["truth_cm"])
            m = (F[:, 0] >= s["start"] + max(SETTLE_S, (late or {}).get(t, 0))) & (F[:, 0] < s["end"]) & (F[:, 2] > 0)
            out[t] = F[m, 2]
    return out
STAT = {"mean": np.mean, "median": np.median, "mode": lambda d: Counter(d.astype(int)).most_common(1)[0][0]}
res = {}
for variant, late in (("95_full", None), ("95_after15s", {95: 15})):
    M = steps(R / "radar-cal-20261209-031241.jsonl")
    T = steps(R / "radar-cal-20261209-231618.jsonl", {50: 70, 80: 95}, late)
    M_fit = {k: v for k, v in M.items() if k != 50}     # 50 cm: stuck at 77, excluded from fits
    for name, f in STAT.items():
        m = {k: float(f(v)) for k, v in M.items()}; t = {k: float(f(v)) for k, v in T.items()}
        mf = {k: m[k] for k in M_fit}
        r = {"morning_reading": m, "tonight_reading": t}
        b0, a0 = np.polyfit([77.0, 97.6, 130.7], [50, 80, 120], 1)   # the existing (mean-based) morning fit
        r["existing_fit_on_tonight"] = {k: {"raw_err": round(v - k, 1), "corr_err": round(a0 + b0 * v - k, 1)} for k, v in t.items()}
        def lin(d): b, a = np.polyfit(list(d.values()), list(d.keys()), 1); return a, b
        def off(d): return float(np.mean([k - v for k, v in d.items()]))
        lr = {}
        for fit, test, fn in (("morning", "tonight", None), ("tonight", "morning", None)):
            Fd = mf if fit == "morning" else t; Td = t if test == "tonight" else mf
            a, b = lin(Fd); c = off(Fd)
            mae = lambda e: round(float(np.mean(np.abs(e))), 1)
            lr["fit_%s_test_%s" % (fit, test)] = {
                "raw_mae": mae([v - k for k, v in Td.items()]),
                "linear_mae": mae([a + b * v - k for k, v in Td.items()]), "linear": [round(a, 1), round(b, 3)],
                "offset_mae": mae([v + c - k for k, v in Td.items()]), "offset": round(c, 1)}
        r["leave_one_run_out"] = lr
        allp = {**{("m", k): v for k, v in mf.items()}, **{("t", k): v for k, v in t.items()}}
        r["combined_offset"] = round(float(np.mean([k[1] - v for k, v in allp.items()])), 1)
        a, b = np.polyfit(list(allp.values()), [k[1] for k in allp], 1); r["combined_linear"] = [round(a, 1), round(b, 3)]
        res.setdefault(variant, {})[name] = r
json.dump(res, open(Path(__file__).parent / "refit_stat.json", "w"), indent=1)
for v in res:
    for n, r in res[v].items():
        print(v, n, "tonight", r["tonight_reading"], "morning", r["morning_reading"])
        print("   existing fit on tonight", r["existing_fit_on_tonight"])
        for k, x in r["leave_one_run_out"].items(): print("  ", k, x)
        print("   combined offset", r["combined_offset"], "linear", r["combined_linear"])
