#!/usr/bin/env python3
"""Label check: radar presence vs the laptop's own idle/away state, 1-minute bins.

    analysis/.venv/bin/python eval/label_check.py

Input: analysis/explore/out/grid_1min.parquet (the cleaned 1-min grid built by analysis/explore/build_grid.py from the
Pi radar files and the Mac activity log). Minutes are used only when both sources have data (radar_ok & mac_ok).

Radar label  R = chip presence flag set in >= 50 % of the minute's frames ("present" in the grid).
             R_near (sensitivity) = R and the minute's mean distance in (0, 150] cm.
Laptop label M = user engaged with the laptop: input in the minute (active) or a meeting / video state, and not locked.
             Everything else (locked, auto_state 'away' or 'idle') = not engaged.
Days flagged radar_artefact (the chip flag stuck on all day) are excluded from the main result and reported apart.

Agreement %, Cohen's kappa; 95 % CIs by a day-block bootstrap (whole days resampled, because minutes are
autocorrelated). Confusion matrix, and what the laptop was doing in each kind of disagreement.
Writes eval/label_check.json and eval/fig_presence_agreement.png.
"""
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench")))


def kappa(a, b):
    a = np.asarray(a, bool); b = np.asarray(b, bool)
    po = (a == b).mean()
    pe = a.mean() * b.mean() + (1 - a.mean()) * (1 - b.mean())
    return (po - pe) / (1 - pe) if pe < 1 else np.nan, po


def day_boot(df, col_r, col_m, reps=4000, seed=0):
    days = df.date.unique(); groups = {d: g for d, g in df.groupby("date")}
    rng = np.random.default_rng(seed); ks, ps = [], []
    for _ in range(reps):
        s = pd.concat([groups[d] for d in rng.choice(days, len(days))])
        k, p = kappa(s[col_r], s[col_m]); ks.append(k); ps.append(p)
    q = lambda v: [round(float(np.nanpercentile(v, 2.5)), 3), round(float(np.nanpercentile(v, 97.5)), 3)]
    return q(ks), q(ps)


def block(df, col_r, col_m, label):
    k, po = kappa(df[col_r], df[col_m])
    kci, pci = day_boot(df, col_r, col_m)
    cm = pd.crosstab(df[col_r].map({True: "radar present", False: "radar absent"}),
                     df[col_m].map({True: "laptop engaged", False: "laptop not engaged"}))
    return {"label": label, "radar_col": col_r, "n_minutes": int(len(df)), "n_days": int(df.date.nunique()),
            "agreement": round(float(po), 3), "agreement_ci95": pci, "kappa": round(float(k), 3), "kappa_ci95": kci,
            "radar_present_rate": round(float(df[col_r].mean()), 3), "laptop_engaged_rate": round(float(df[col_m].mean()), 3),
            "confusion": {r: {c: int(cm.loc[r, c]) if (r in cm.index and c in cm.columns) else 0 for c in ("laptop engaged", "laptop not engaged")}
                          for r in ("radar present", "radar absent")}}


def main():
    G = pd.read_parquet(DATA_ROOT / "analysis/explore/out/grid_1min.parquet")
    G = G[G.radar_ok & G.mac_ok].copy()
    G["R"] = G.presence >= 0.5
    G["R_near"] = G.R & (G.dist > 0) & (G.dist <= 150)
    st = G.auto_state.fillna("")
    G["M"] = ((G.active > 0) | st.isin(["meeting", "watching"])) & ~(G.locked >= 0.5)
    main_df = G[~G.radar_artefact]
    res = {"source": "analysis/explore/out/grid_1min.parquet",
           "range_utc": [pd.to_datetime(G.t_utc.min(), unit="s").isoformat(), pd.to_datetime(G.t_utc.max(), unit="s").isoformat()],
           "main": block(main_df, "R", "M", "radar flag vs laptop engaged, artefact days excluded"),
           "near150": block(main_df, "R_near", "M", "radar flag & dist<=150 vs laptop engaged, artefact days excluded"),
           "all_days": block(G, "R", "M", "radar flag vs laptop engaged, all days incl. stuck-flag days")}
    # what the laptop/radar showed in each disagreement
    d = main_df
    fp = d[d.R & ~d.M]; fn = d[~d.R & d.M]
    res["radar_present_laptop_not"] = {
        "n": int(len(fp)),
        "laptop_state": fp.auto_state.fillna("none").value_counts().head(6).to_dict(),
        "locked_share": round(float((fp.locked >= .5).mean()), 3),
        "median_dist_cm": round(float(fp.dist[fp.dist > 0].median()), 1) if (fp.dist > 0).any() else None,
        "video_or_audio_share": round(float(((fp.video > 0) | (fp.audio > 0)).mean()), 3),
        "read_without_input_share": round(float(((~(fp.locked >= .5)) & (fp.active == 0)).mean()), 3)}
    res["laptop_engaged_radar_not"] = {
        "n": int(len(fn)),
        "laptop_state": fn.auto_state.fillna("none").value_counts().head(6).to_dict(),
        "category": fn.category.fillna("none").value_counts().head(6).to_dict(),
        "share_by_hour_top": fn.hour.astype(int).value_counts(normalize=True).head(5).round(3).to_dict(),
        "radar_dist_mean_cm": round(float(fn.dist.mean()), 1)}
    daily = d.groupby("date").apply(lambda g: pd.Series({"agree": (g.R == g.M).mean(), "n": len(g)}), include_groups=False)
    res["daily_agreement"] = {str(k): round(float(v), 3) for k, v in daily.agree.items()}
    (HERE / "label_check.json").write_text(json.dumps(res, indent=1, default=str))

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 3, figsize=(13, 3.9), gridspec_kw={"width_ratios": [1, 1.6, 1.2]})
    m = res["main"]["confusion"]
    M = np.array([[m["radar present"]["laptop engaged"], m["radar present"]["laptop not engaged"]],
                  [m["radar absent"]["laptop engaged"], m["radar absent"]["laptop not engaged"]]])
    ax[0].imshow(M, cmap="Blues")
    for i in range(2):
        for j in range(2):
            ax[0].text(j, i, f"{M[i, j]}\n{M[i, j] / M.sum():.0%}", ha="center", va="center",
                       color="white" if M[i, j] > M.max() / 2 else "black", fontsize=10)
    ax[0].set_xticks([0, 1], ["laptop\nengaged", "laptop not\nengaged"]); ax[0].set_yticks([0, 1], ["radar\npresent", "radar\nabsent"])
    ax[0].set_title(f"κ = {res['main']['kappa']:.2f} {res['main']['kappa_ci95']}\nagreement {res['main']['agreement']:.0%}", fontsize=10)
    ax[1].bar(range(len(daily)), daily.agree.values, color="#3b6fb6")
    ax[1].set_xticks(range(len(daily)), [str(x)[5:] for x in daily.index], rotation=70, fontsize=7)
    ax[1].set_ylim(0, 1); ax[1].set_ylabel("agreement"); ax[1].set_title("Daily agreement (1-min bins)", fontsize=10)
    fpc = pd.Series(res["radar_present_laptop_not"]["laptop_state"]); fnc = pd.Series(res["laptop_engaged_radar_not"]["laptop_state"])
    lab = sorted(set(fpc.index) | set(fnc.index))
    x = np.arange(len(lab))
    ax[2].barh(x - .2, [fpc.get(k, 0) for k in lab], .4, label="radar present, laptop not engaged", color="#d4762c")
    ax[2].barh(x + .2, [fnc.get(k, 0) for k in lab], .4, label="laptop engaged, radar absent", color="#6a9f58")
    ax[2].set_yticks(x, lab); ax[2].set_xlabel("minutes"); ax[2].legend(fontsize=7, loc="lower right")
    ax[2].set_title("Disagreements by laptop state", fontsize=10)
    fig.tight_layout(); fig.savefig(HERE / "fig_presence_agreement.png", dpi=160); plt.close(fig)
    print(json.dumps({k: res[k] for k in ("main", "near150", "all_days")}, indent=1))
    print(json.dumps(res["radar_present_laptop_not"]), json.dumps(res["laptop_engaged_radar_not"]))


if __name__ == "__main__":
    main()
