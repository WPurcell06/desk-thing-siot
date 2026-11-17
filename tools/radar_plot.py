#!/usr/bin/env python3
"""Plot raw radar readouts from a CSV written by tools/radar_log.py (or the dashboard's Record button).

    python tools/radar_plot.py logs/radar_20261116_101500.csv
    python tools/radar_plot.py run.csv --out-dir figures --start 120 --seconds 300
    python tools/radar_plot.py --selftest        # draws SYNTHETIC data to check the script; never use for the report

Figures written (PNG), one set per input file:
  <name>_gates.png      moving and still energy per range gate against time (heatmaps)
  <name>_signals.png    summed energies, distance (raw vs filtered) and the presence flag
  <name>_states.png     chip state, raw against filtered, as a timeline
  <name>_jitter.png     time between frames (sampling jitter) and gaps

The CSV needs: unix_time or iso_time, presence, state, state_raw, dist_cm, dist_raw_cm,
energy_move, energy_still, gate_move, gate_still (JSON lists), as radar_log.py writes them.
Python 3.9 compatible; needs matplotlib.
"""
import argparse
import csv
import json
import os
import sys
import tempfile
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def to_float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load(path):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            t = to_float(r.get("unix_time"))
            if t is None and r.get("iso_time"):
                try:
                    t = datetime.fromisoformat(r["iso_time"]).timestamp()
                except ValueError:
                    t = None
            if t is None:
                continue
            def gates(k):
                try:
                    v = json.loads(r.get(k) or "[]")
                    return [float(g) for g in v]
                except (ValueError, TypeError):
                    return []
            rows.append({
                "t": t,
                "presence": int(to_float(r.get("presence")) or 0),
                "state": (r.get("state") or "").strip(),
                "state_raw": (r.get("state_raw") or "").strip(),
                "dist": to_float(r.get("dist_cm")),
                "dist_raw": to_float(r.get("dist_raw_cm")),
                "em": to_float(r.get("energy_move")),
                "es": to_float(r.get("energy_still")),
                "gm": gates("gate_move"),
                "gs": gates("gate_still"),
                "gate_m": to_float(r.get("gate_m")),
            })
    rows.sort(key=lambda r: r["t"])
    return rows


def window(rows, start, seconds):
    if not rows:
        return rows
    t0 = rows[0]["t"]
    lo = t0 + (start or 0)
    hi = lo + seconds if seconds else rows[-1]["t"] + 1
    return [r for r in rows if lo <= r["t"] <= hi]


def fig_gates(rows, out, title):
    if not rows or not any(r["gm"] for r in rows):
        return False
    t0 = rows[0]["t"]
    ts = [r["t"] - t0 for r in rows]
    n = max(len(r["gm"]) for r in rows)
    fig, axes = plt.subplots(2, 1, figsize=(10, 5), sharex=True, dpi=150)
    for ax, key, name in ((axes[0], "gm", "Moving energy"), (axes[1], "gs", "Still energy")):
        grid = [[(r[key][g] if g < len(r[key]) else 0) for r in rows] for g in range(n)]
        im = ax.imshow(grid, aspect="auto", origin="lower", cmap="viridis",
                       extent=[ts[0], ts[-1], -0.5, n - 0.5], interpolation="nearest")
        ax.set_ylabel("%s\nrange gate" % name)
        fig.colorbar(im, ax=ax, pad=0.01, label="energy")
    axes[1].set_xlabel("Time (s)")
    fig.suptitle(title + ": energy per range gate", x=0.01, ha="left", fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(out)
    plt.close(fig)
    return True


def fig_signals(rows, out, title):
    t0 = rows[0]["t"]
    ts = [r["t"] - t0 for r in rows]
    fig, axes = plt.subplots(3, 1, figsize=(10, 6.5), sharex=True, dpi=150)
    axes[0].plot(ts, [r["em"] for r in rows], lw=0.8, label="moving", color="#c4631a")
    axes[0].plot(ts, [r["es"] for r in rows], lw=0.8, label="still", color="#2f5fb3")
    axes[0].set_ylabel("Energy"); axes[0].legend(frameon=False, ncol=2, loc="upper right")
    axes[1].plot(ts, [r["dist_raw"] for r in rows], lw=0.6, color="#999", label="raw")
    axes[1].plot(ts, [r["dist"] for r in rows], lw=1.2, color="#0d7a5f", label="filtered (firmware)")
    axes[1].set_ylabel("Distance (cm)"); axes[1].legend(frameon=False, ncol=2, loc="upper right")
    axes[2].step(ts, [r["presence"] for r in rows], where="post", color="#333", lw=1)
    axes[2].set_ylabel("Presence flag"); axes[2].set_yticks([0, 1]); axes[2].set_xlabel("Time (s)")
    fig.suptitle(title + ": raw readouts", x=0.01, ha="left", fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(out)
    plt.close(fig)


def fig_states(rows, out, title):
    t0 = rows[0]["t"]
    ts = [r["t"] - t0 for r in rows]
    names = sorted(set([r["state"] for r in rows] + [r["state_raw"] for r in rows]) - {""})
    if not names:
        return False
    idx = {n: i for i, n in enumerate(names)}
    fig, ax = plt.subplots(figsize=(10, 3), dpi=150)
    ax.step(ts, [idx.get(r["state_raw"], None) for r in rows], where="post", color="#999", lw=0.8, label="raw")
    ax.step(ts, [idx.get(r["state"], None) for r in rows], where="post", color="#2f5fb3", lw=1.4, label="filtered")
    ax.set_yticks(range(len(names))); ax.set_yticklabels(names)
    ax.set_xlabel("Time (s)"); ax.legend(frameon=False, loc="upper right", ncol=2)
    ax.set_title(title + ": chip state, raw against filtered", loc="left", fontweight="bold")
    fig.tight_layout(); fig.savefig(out); plt.close(fig)
    return True


def fig_jitter(rows, out, title):
    dts = [(b["t"] - a["t"]) * 1000 for a, b in zip(rows, rows[1:])]
    if not dts:
        return None
    gaps = [d for d in dts if d > 250]
    fig, ax = plt.subplots(figsize=(7, 3.4), dpi=150)
    normal = [d for d in dts if d <= 250]
    ax.hist(normal, bins=60, color="#2f5fb3")
    ax.set_xlabel("Time between frames (ms)"); ax.set_ylabel("Frames")
    med = sorted(dts)[len(dts) // 2]
    ax.set_title("%s: sampling jitter (median %.0f ms, %d gaps over 250 ms)" % (title, med, len(gaps)),
                 loc="left", fontweight="bold", fontsize=10)
    fig.tight_layout(); fig.savefig(out); plt.close(fig)
    return {"median_ms": med, "gaps": len(gaps), "frames": len(rows)}


def plot_file(path, out_dir, start, seconds):
    rows = window(load(path), start, seconds)
    if len(rows) < 5:
        print("%s: too few usable rows (%d)" % (path, len(rows)))
        return
    base = os.path.splitext(os.path.basename(path))[0]
    os.makedirs(out_dir, exist_ok=True)
    title = base
    made = []
    if fig_gates(rows, os.path.join(out_dir, base + "_gates.png"), title): made.append("gates")
    fig_signals(rows, os.path.join(out_dir, base + "_signals.png"), title); made.append("signals")
    if fig_states(rows, os.path.join(out_dir, base + "_states.png"), title): made.append("states")
    j = fig_jitter(rows, os.path.join(out_dir, base + "_jitter.png"), title)
    if j: made.append("jitter")
    print("%s: %d rows, %.1f s, wrote %s to %s" % (path, len(rows), rows[-1]["t"] - rows[0]["t"], ", ".join(made), out_dir))
    if j:
        print("  frame interval median %.0f ms, %d gaps over 250 ms" % (j["median_ms"], j["gaps"]))


def selftest():
    """Write a SYNTHETIC CSV and draw it, to prove the plotting code runs. Not data."""
    import math
    import random
    random.seed(1)
    d = tempfile.mkdtemp(prefix="radar_plot_selftest_")
    p = os.path.join(d, "SYNTHETIC_selftest.csv")
    fields = ["iso_time", "unix_time", "device_ms", "presence", "state", "dist_cm", "energy_move", "energy_still",
              "dist_move_cm", "dist_still_cm", "detect_cm", "state_raw", "dist_raw_cm", "gate_m", "gate_move", "gate_still", "note"]
    with open(p, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields); w.writeheader()
        t = 1_800_000_000.0
        for i in range(600):
            t += 0.1 + random.uniform(-0.01, 0.01)
            here = 1 if 100 < i < 450 else 0
            gm = [int(max(0, (60 if g == 2 and here else 3) + random.gauss(0, 4))) for g in range(9)]
            gs = [int(max(0, (80 if g == 2 and here else 5) + random.gauss(0, 5))) for g in range(9)]
            raw = 150 + random.gauss(0, 15) if here else 0
            w.writerow({"unix_time": "%.3f" % t, "presence": here, "state": "present" if here else "empty",
                        "state_raw": "present" if here and random.random() > 0.1 else "empty",
                        "dist_cm": 150 if here else 0, "dist_raw_cm": "%.0f" % raw,
                        "energy_move": sum(gm), "energy_still": sum(gs),
                        "gate_move": json.dumps(gm), "gate_still": json.dumps(gs)})
    plot_file(p, d, 0, 0)
    print("SYNTHETIC output in", d)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="*", help="CSV file(s) from radar_log.py or the dashboard")
    ap.add_argument("--out-dir", default="figures", help="where to write the PNGs")
    ap.add_argument("--start", type=float, default=0, help="seconds from the start of the file")
    ap.add_argument("--seconds", type=float, default=0, help="window length in seconds (0 = to the end)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest(); return
    if not a.csv:
        ap.error("give at least one CSV file, or --selftest")
    for p in a.csv:
        plot_file(p, a.out_dir, a.start, a.seconds)


if __name__ == "__main__":
    main()
