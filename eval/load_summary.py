#!/usr/bin/env python3
"""Summarise eval/load_*.csv from eval/load_sampler.py: mean, median, p95, max per metric, and a figure.

    analysis/.venv/bin/python eval/load_summary.py eval/load_30min.csv [eval/load_overnight.csv]

Writes eval/load_summary.json (keyed by file) and eval/fig_load.png (first file).
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
COLS = ["cpu_pct", "load1", "temp_c", "mem_avail_mb", "swap_used_mb", "uv_now", "throttled_now",
        "cpu_recorder", "cpu_kiosk", "cpu_whoop_hr", "cpu_other", "rss_recorder_mb", "rss_kiosk_mb", "rss_whoop_hr_mb", "rss_other_mb",
        "nas_mongod_rss_mb", "nas_mongo_insert_per_s", "nas_wt_cache_mb", "nas_db_storage_mb", "disk_used_gb"]


def summ(df):
    out = {"n": len(df), "start_utc": df.iso_utc.iloc[0], "end_utc": df.iso_utc.iloc[-1],
           "interval_s": round(float(np.median(np.diff(df.ts))), 1)}
    for c in COLS:
        if c in df and df[c].notna().any():
            v = pd.to_numeric(df[c], errors="coerce").dropna()
            out[c] = {"mean": round(float(v.mean()), 2), "median": round(float(v.median()), 2),
                      "p95": round(float(np.percentile(v, 95)), 2), "max": round(float(v.max()), 2), "min": round(float(v.min()), 2)}
    if "nas_db_storage_mb" in df and df.nas_db_storage_mb.notna().sum() > 2:
        d = df.dropna(subset=["nas_db_storage_mb"])
        hrs = (d.ts.iloc[-1] - d.ts.iloc[0]) / 3600
        out["nas_storage_growth_mb_per_day"] = round(float((d.nas_db_storage_mb.iloc[-1] - d.nas_db_storage_mb.iloc[0]) / hrs * 24), 1) if hrs > 0.5 else None
    if "phase" in df:
        out["by_phase_cpu_pct"] = df.groupby("phase").cpu_pct.agg(["count", "mean", "max"]).round(2).to_dict("index")
    return out


def main():
    files = sys.argv[1:] or [str(HERE / "load_30min.csv")]
    res = {}
    for f in files:
        df = pd.read_csv(f)
        res[Path(f).name] = summ(df)
    (HERE / "load_summary.json").write_text(json.dumps(res, indent=1))
    df = pd.read_csv(files[0])
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    t = (df.ts - df.ts.iloc[0]) / 60
    fig, ax = plt.subplots(3, 1, figsize=(10, 7), sharex=True)
    ax[0].stackplot(t, *[df[c].fillna(0) / 4 for c in ("cpu_recorder", "cpu_kiosk", "cpu_whoop_hr", "cpu_other")],
                    labels=["recorder", "kiosk (cage/WebKit)", "whoop_hr", "other"], alpha=.85)
    ax[0].plot(t, df.cpu_pct, "k", lw=.8, label="total (all 4 cores)")
    ax[0].set_ylabel("Pi CPU %\n(of 4 cores)"); ax[0].legend(fontsize=7, ncol=5, loc="upper left"); ax[0].set_ylim(0, 100)
    ax[1].plot(t, df.mem_avail_mb, label="Pi RAM available (MB)"); ax[1].set_ylabel("RAM available (MB)"); ax[1].set_ylim(0, 905)
    tw = ax[1].twinx(); tw.plot(t, df.temp_c, color="#d4762c", label="Pi SoC temp (°C)"); tw.set_ylabel("SoC °C"); tw.set_ylim(30, 85)
    ax[1].legend(loc="lower left", fontsize=7); tw.legend(loc="lower right", fontsize=7)
    ax[2].plot(t, df.nas_mongod_rss_mb, label="NAS mongod RSS (MB)"); ax[2].plot(t, df.nas_mongo_insert_per_s * 10, label="Mongo inserts/s ×10")
    ax[2].legend(fontsize=7); ax[2].set_xlabel("minutes"); ax[2].set_ylabel("NAS")
    uv = df.uv_now.mean() * 100
    ax[0].set_title(f"Pi 3B and NAS load, {len(df)} samples every {res[Path(files[0]).name]['interval_s']:.0f} s · under-voltage flagged in {uv:.0f}% of samples")
    fig.tight_layout(); fig.savefig(HERE / "fig_load.png", dpi=160)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
