"""HRV from the Whoop logger's raw RR intervals (standard library only).

Reads whoop-*.jsonl from one or more run folders (e.g. data/raw/pi/week1), flattens the beat-to-beat intervals
in arrival order, drops artefacts, and writes one row per window:

  window_start_utc, n_hr, mean_bpm, n_rr_kept, coverage, mean_nn_ms, sdnn_ms, rmssd_ms, pnn50, ln_rmssd

Artefact rules (kept deliberately simple and printed in the header so the report can quote them):
  * RR outside 300-2000 ms is dropped (30-200 bpm);
  * RR more than 20 % away from the median of its 5 neighbours is dropped (ectopic / missed beat);
  * successive differences are only taken between two kept beats that were adjacent in the stream.
A window is reported only if it has at least --min-beats kept RR intervals; coverage = kept RR time / window length.

  python analysis/whoop_hrv.py data/raw/pi/week1 --window 300 --out analysis/explore/out/whoop_hrv_5min.csv
"""
import argparse
import csv
import glob
import json
import math
import os
import statistics
import sys
from datetime import datetime, timezone

RR_MIN, RR_MAX, NEIGH_TOL = 300.0, 2000.0, 0.20


def load(paths):
    hr, beats = [], []   # hr: (t, bpm); beats: (t_arrival, rr_ms, gap_before) gap marks a break in the stream
    files = []
    for p in paths:
        files += sorted(glob.glob(os.path.join(p, "whoop-*.jsonl"))) if os.path.isdir(p) else [p]
    last_t = None
    for f in files:
        with open(f) as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("source") != "whoop":
                    continue
                if e.get("signal") == "status" and e["value"].get("state") in ("disconnected", "silent", "start"):
                    last_t = None
                if e.get("signal") != "hr":
                    continue
                t, v = e["ts_sensor"], e["value"]
                hr.append((t, v["bpm"]))
                gap = last_t is None or t - last_t > 5.0
                for k, rr in enumerate(v.get("rr_ms") or []):
                    beats.append((t, float(rr), gap and k == 0))
                last_t = t
    return hr, beats


def clean(beats):
    """Return list of (t, rr, keep, adjacent_to_prev_kept)."""
    out = []
    n = len(beats)
    for i, (t, rr, gap) in enumerate(beats):
        ok = RR_MIN <= rr <= RR_MAX
        if ok:
            neigh = [beats[j][1] for j in range(max(0, i - 2), min(n, i + 3)) if j != i]
            if len(neigh) >= 2:
                med = statistics.median(neigh)
                ok = abs(rr - med) <= NEIGH_TOL * med
        out.append((t, rr, ok, gap))
    return out


def windows(hr, cleaned, width, min_beats):
    if not hr:
        return []
    start = math.floor(min(t for t, _ in hr) / width) * width
    end = max(t for t, _ in hr)
    rows = []
    hi, ci = 0, 0
    w = start
    while w <= end:
        hs = []
        while hi < len(hr) and hr[hi][0] < w + width:
            if hr[hi][0] >= w:
                hs.append(hr[hi][1])
            hi += 1
        kept, diffs = [], []
        prev_kept = None
        while ci < len(cleaned) and cleaned[ci][0] < w + width:
            t, rr, ok, gap = cleaned[ci]
            if t >= w:
                if gap:
                    prev_kept = None
                if ok:
                    kept.append(rr)
                    if prev_kept is not None:
                        diffs.append(rr - prev_kept)
                    prev_kept = rr
                else:
                    prev_kept = None
            ci += 1
        row = {"window_start_utc": datetime.fromtimestamp(w, timezone.utc).isoformat(timespec="seconds"),
               "n_hr": len(hs), "mean_bpm": round(statistics.mean(hs), 1) if hs else "",
               "n_rr_kept": len(kept), "coverage": round(sum(kept) / 1000.0 / width, 3)}
        if len(kept) >= min_beats and len(diffs) >= 2:
            rmssd = math.sqrt(sum(d * d for d in diffs) / len(diffs))
            row.update(mean_nn_ms=round(statistics.mean(kept), 1), sdnn_ms=round(statistics.stdev(kept), 1),
                       rmssd_ms=round(rmssd, 1), pnn50=round(sum(1 for d in diffs if abs(d) > 50) / len(diffs), 3),
                       ln_rmssd=round(math.log(rmssd), 3) if rmssd > 0 else "")
        rows.append(row)
        w += width
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("paths", nargs="+", help="run folders or whoop-*.jsonl files")
    ap.add_argument("--window", type=int, default=300, help="window length in seconds (default 300 = 5 min)")
    ap.add_argument("--min-beats", type=int, default=60)
    ap.add_argument("--out", default="-")
    a = ap.parse_args(argv)
    hr, beats = load(a.paths)
    cleaned = clean(beats)
    rows = windows(hr, cleaned, a.window, a.min_beats)
    kept = sum(1 for c in cleaned if c[2])
    print("hr notifications %d, rr %d, kept %d (%.1f%%); rules: %g-%g ms, +-%d%% of 5-neighbour median"
          % (len(hr), len(beats), kept, 100.0 * kept / max(1, len(beats)), RR_MIN, RR_MAX, NEIGH_TOL * 100),
          file=sys.stderr)
    if not beats:
        print("no RR intervals in these files: the broadcast sent heart rate only, so HRV cannot be computed",
              file=sys.stderr)
    cols = ["window_start_utc", "n_hr", "mean_bpm", "n_rr_kept", "coverage",
            "mean_nn_ms", "sdnn_ms", "rmssd_ms", "pnn50", "ln_rmssd"]
    fh = sys.stdout if a.out == "-" else open(a.out, "w", newline="")
    wr = csv.DictWriter(fh, fieldnames=cols, restval="")
    wr.writeheader()
    wr.writerows(rows)
    if fh is not sys.stdout:
        fh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
