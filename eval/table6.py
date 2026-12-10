"""Table VI numbers from data already recorded (9 Dec run 2), plus the short post-correction run when it exists.

1. Empty-desk false presence, replayed through the kiosk presence logic before and after the 9 Dec 04:32 change
   (bench bead1fe): OLD = a 2-s poll of the recorder's latest radar frame counts as present when the chip's presence
   flag is set; NEW = waking from away needs 3 consecutive present polls (~6 s). Also per frame (chip flag) and the
   hub's chip & 0 < dist <= 150 cm rule.
2. Distance correction corrected = a + b * raw, fitted on the seated-step means; residual error scored three ways:
   in-sample (circular), leave-one-distance-out, and first/second-half split. With --short LOG, also scored on that
   new run using the fixed coefficients from run 2 (the headline figure).

    python eval/table6.py [--short data/raw/radar_cal/radar-cal-....jsonl]
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from radar_cal_analyse import DATA_ROOT, SETTLE_S, block_boot_mean, frames_from_mongo, load_log  # noqa: E402

RUN2 = DATA_ROOT / "data/raw/radar_cal/radar-cal-20261209-031241.jsonl"
POLL_S, STREAK = 2.0, 3
TRUTHS = (50, 80, 120)


def ci(x, block):
    return block_boot_mean(np.asarray(x, float), block=block)


def polls(F, t0, t1):
    """What the kiosk saw: every 2 s, the newest frame at or before that moment."""
    T = F[:, 0]
    out = []
    for t in np.arange(t0, t1, POLL_S):
        i = np.searchsorted(T, t, side="right") - 1
        if i >= 0 and t - T[i] < 3.0:   # the kiosk treats radar older than 3 s as unknown
            out.append(F[i, 1] > 0)
    return np.array(out, bool)


def debounce(p):
    out, streak = [], 0
    for x in p:
        streak = streak + 1 if x else 0
        out.append(x and streak >= STREAK)
    return np.array(out, bool)


def empty_replay(F, t0, t1):
    m = (F[:, 0] >= t0) & (F[:, 0] < t1)
    chip = F[m, 1] > 0
    near = chip & (F[m, 2] > 0) & (F[m, 2] <= 150)
    p = polls(F, t0, t1)
    new = debounce(p)
    pct = lambda x: round(100 * float(np.mean(x)), 1)
    c = lambda x, b: None if (v := ci(x, b)) is None else [round(100 * v[0], 1), round(100 * v[1], 1)]
    return {"window_utc": [t0, t1], "minutes": round((t1 - t0) / 60, 1),
            "frames": int(m.sum()), "frame_chip_pct": pct(chip), "frame_chip_ci95": c(chip, 50),
            "frame_near150_pct": pct(near), "frame_near150_ci95": c(near, 50),
            "polls": int(len(p)), "old_poll_pct": pct(p), "old_poll_ci95": c(p, 5),
            "new_poll_pct": pct(new), "new_poll_ci95": c(new, 5),
            "false_wakes_old": int(np.sum(p[1:] & ~p[:-1]) + (p[0] if len(p) else 0)),
            "false_wakes_new": int(np.sum(new[1:] & ~new[:-1]) + (new[0] if len(new) else 0))}


def seated(steps, F):
    out = {}
    for s in steps:
        if s["kind"] == "hold" and s.get("truth_cm"):
            m = (F[:, 0] >= s["start"] + SETTLE_S) & (F[:, 0] < s["end"]) & (F[:, 2] > 0)
            out[s["truth_cm"]] = F[m, 2]
    return out


def fit(pairs):
    x = np.array([p[0] for p in pairs], float); y = np.array([p[1] for p in pairs], float)
    b, a = np.polyfit(x, y, 1)
    return float(a), float(b)


def score(raw, truth, a, b):
    err = a + b * raw - truth
    return {"n": int(len(raw)), "bias_cm": round(float(err.mean()), 1), "mae_cm": round(float(np.abs(err).mean()), 1),
            "mae_ci95": ci(np.abs(err), 50), "sd_cm": round(float(err.std(ddof=1)), 1)}


def raw_score(raw, truth):
    return score(raw, truth, 0.0, 1.0)


def distance_eval(D):
    res = {"raw": {t: raw_score(D[t], t) for t in D}}
    a, b = fit([(D[t].mean(), t) for t in D])
    res["fit_all"] = {"a": round(a, 2), "b": round(b, 4)}
    res["in_sample"] = {t: score(D[t], t, a, b) for t in D}
    res["leave_one_out"] = {}
    for t in D:
        a2, b2 = fit([(D[u].mean(), u) for u in D if u != t])
        res["leave_one_out"][t] = dict(score(D[t], t, a2, b2), a=round(a2, 2), b=round(b2, 4))
    res["half_split"] = {}
    halves = {t: (D[t][: len(D[t]) // 2], D[t][len(D[t]) // 2:]) for t in D}
    for t in D:
        errs = []
        for fit_h, test_h in ((0, 1), (1, 0)):
            a3, b3 = fit([(halves[u][fit_h].mean(), u) for u in D])
            errs.append(a3 + b3 * halves[t][test_h] - t)
        e = np.concatenate(errs)
        res["half_split"][t] = {"n": int(len(e)), "bias_cm": round(float(e.mean()), 1), "mae_cm": round(float(np.abs(e).mean()), 1),
                                "mae_ci95": ci(np.abs(e), 50), "sd_cm": round(float(e.std(ddof=1)), 1)}
    return res, (a, b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--short", help="log of the post-correction short run")
    ap.add_argument("--overnight", default="2026-12-09T03:45:00+00:00,2026-12-09T08:00:00+00:00",
                    help="extra window assumed unoccupied (asleep); empty string to skip")
    ap.add_argument("--truth-map", default="", help="relabel short-run truths, e.g. 50:70,80:95,120:120")
    ap.add_argument("--out", default=str(Path(__file__).parent / "table6.json"))
    a = ap.parse_args()
    from datetime import datetime

    ev, steps, _ = load_log(RUN2)
    F = frames_from_mongo(min(s["start"] for s in steps), max(s["end"] for s in steps))
    out = {"run2_log": str(RUN2.relative_to(DATA_ROOT))}
    e = next(s for s in steps if s["step"] == "empty")
    out["empty_run2"] = empty_replay(F, e["start"] + SETTLE_S, e["end"])
    if a.overnight:
        t0, t1 = (datetime.fromisoformat(x).timestamp() for x in a.overnight.split(","))
        out["empty_overnight_assumed"] = empty_replay(frames_from_mongo(t0, t1), t0, t1)
    D = seated(steps, F)
    out["distance_run2"], (fa, fb) = distance_eval(D)
    if a.short:
        _, s_steps, _ = load_log(a.short)
        tm = {int(k): int(v) for k, v in (x.split(":") for x in a.truth_map.split(",") if x)}
        for s in s_steps:
            if s.get("truth_cm") in tm:
                s["truth_cm"] = tm[s["truth_cm"]]
        sess = [json.loads(l) for l in open(a.short) if '"session_start"' in l]
        corr = (sess[-1].get("correction") if sess else None) or {"a": fa, "b": fb}
        SF = frames_from_mongo(min(s["start"] for s in s_steps), max(s["end"] for s in s_steps))
        SD = seated(s_steps, SF)
        out["distance_short"] = {"log": a.short, "correction": corr,
                                 "raw": {t: raw_score(SD[t], t) for t in SD},
                                 "corrected": {t: score(SD[t], t, corr["a"], corr["b"]) for t in SD}}
    json.dump(out, open(a.out, "w"), indent=1, default=str)
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
