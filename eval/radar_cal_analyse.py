#!/usr/bin/env python3
"""Score a guided radar calibration session (tools/radar_cal.py) against the Pi's radar frames.

    analysis/.venv/bin/python eval/radar_cal_analyse.py                      # newest session log, frames from MongoDB
    analysis/.venv/bin/python eval/radar_cal_analyse.py data/raw/radar_cal/radar-cal-....jsonl
    analysis/.venv/bin/python eval/radar_cal_analyse.py LOG --frames radar-2026120910.jsonl [...]   # raw Pi files instead
    analysis/.venv/bin/python eval/radar_cal_analyse.py --selftest            # synthetic session, checks the maths

Steps are cut on the Pi clock (the log's t_pi = Mac time + measured offset). Per hold step (first 5 s dropped as
settling): dist_cm mean, SD, bias and MAE against the tape-measured truth, and the presence rate under two rules:
the chip's own flag, and the rule the tap pipeline uses (flag AND 0 < dist_cm <= 150). Leave / return: latency from
the spoken prompt to the first moment the rule's state changes and then holds for 3 s (this includes the time it
takes to walk, so it is an upper bound on detection latency). Bootstrap 95% CIs where n allows.
Writes eval/radar_cal_results.json and eval/fig_radar_cal.png.
"""
import argparse
import glob
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench")))
SETTLE_S = 5.0
HOLD_S = 3.0
NEAR_CM = 150


def load_log(p):
    ev = [json.loads(l) for l in open(p) if l.strip()]
    starts = [i for i, e in enumerate(ev) if e["event"] == "run_start"]
    if starts:  # several runs in one log (an abort, then a retry): score the last run that has completed steps
        for i in reversed(starts):
            if any(e["event"] == "step_end" for e in ev[i:]):
                ev = [e for e in ev[:i] if e["event"] == "clock"] + ev[i:]; break
    offs = [e["offset_s"] for e in ev if e["event"] == "clock"]
    steps, cur = [], {}
    for e in ev:
        tp = e.get("t_pi") if e.get("t_pi") is not None else e["t"] + (offs[-1] if offs else 0)
        if e["event"] in ("step_start", "prompt"):
            cur[e["step"]] = dict(step=e["step"], kind=e["kind"], truth_cm=e.get("truth_cm"), present=e.get("present"), start=tp)
        elif e["event"] == "step_end" and e["step"] in cur:
            s = cur.pop(e["step"]); s["end"] = tp; steps.append(s)
    return ev, steps, offs


def frames_from_files(paths):
    out = []
    for p in paths:
        for l in open(p):
            try:
                d = json.loads(l)
                if d.get("source", "radar") != "radar":
                    continue
                v = d["value"]; out.append((d["ts_sensor"], bool(v.get("presence")), v.get("dist_cm") or 0))
            except (ValueError, KeyError):
                pass
    out.sort()
    return np.array(out, float)


def frames_from_mongo(t0, t1):
    from pymongo import MongoClient
    env = dict(l.strip().split("=", 1) for l in open(DATA_ROOT / "hub/deploy/.env.local") if "=" in l and not l.startswith("#"))
    c = MongoClient("192.0.2.10", 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"], authSource="admin")
    q = {"source": "radar", "ts": {"$gte": datetime.fromtimestamp(t0 - 5, timezone.utc), "$lte": datetime.fromtimestamp(t1 + 5, timezone.utc)}}
    out = [(d["ts_sensor"], bool(d["value"].get("presence")), d["value"].get("dist_cm") or 0)
           for d in c.deskhub.samples.find(q, {"ts_sensor": 1, "value.presence": 1, "value.dist_cm": 1})]
    out.sort()
    return np.array(out, float)


def boot(x, f=np.mean, reps=3000):
    x = np.asarray(x, float)
    if len(x) < 5:
        return None
    rng = np.random.default_rng(0)
    v = [f(rng.choice(x, len(x))) for _ in range(reps)]
    return [round(float(np.percentile(v, 2.5)), 2), round(float(np.percentile(v, 97.5)), 2)]


def block_boot_mean(x, block=50, reps=3000):
    """Frames are autocorrelated (10 Hz): resample blocks of ~5 s, not single frames."""
    x = np.asarray(x, float)
    nb = len(x) // block
    if nb < 3:
        return None
    blocks = x[: nb * block].reshape(nb, block)
    rng = np.random.default_rng(0)
    v = [blocks[rng.integers(0, nb, nb)].mean() for _ in range(reps)]
    return [round(float(np.percentile(v, 2.5)), 2), round(float(np.percentile(v, 97.5)), 2)]


def rule(F, name):
    return F[:, 1] > 0 if name == "chip" else (F[:, 1] > 0) & (F[:, 2] > 0) & (F[:, 2] <= NEAR_CM)


def change_latency(T, state, t_prompt, want, t_max):
    """Seconds from the prompt until `state == want` first holds for HOLD_S. None if never within the window."""
    m = (T >= t_prompt) & (T <= t_max)
    t, s = T[m], state[m]
    for i in np.flatnonzero(s == want):
        j = np.searchsorted(t, t[i] + HOLD_S)
        if j < len(t) and np.all(s[i:j] == want):
            return round(float(t[i] - t_prompt), 2)
    return None


def analyse(steps, F):
    T = F[:, 0]
    res = {"steps": [], "leave_return": []}
    rules = {k: rule(F, k) for k in ("chip", "near150")}
    for s in steps:
        if s["kind"] != "hold":
            continue
        m = (T >= s["start"] + SETTLE_S) & (T < s["end"])
        d = F[m, 2]; dd = d[d > 0]
        r = {"step": s["step"], "truth_cm": s["truth_cm"], "should_be_present": s["present"], "n_frames": int(m.sum()),
             "dur_s": round(s["end"] - s["start"], 1)}
        if len(dd):
            r.update(dist_mean_cm=round(float(dd.mean()), 1), dist_sd_cm=round(float(dd.std(ddof=1)), 1) if len(dd) > 1 else None,
                     dist_median_cm=round(float(np.median(dd)), 1), dist_ci95_mean=block_boot_mean(dd), dist_valid_frac=round(len(dd) / max(1, len(d)), 3))
            if s["truth_cm"]:
                err = dd - s["truth_cm"]
                r.update(bias_cm=round(float(err.mean()), 1), mae_cm=round(float(np.abs(err).mean()), 1),
                         mae_ci95=block_boot_mean(np.abs(err)))
        for k, st in rules.items():
            rate = float(st[m].mean()) if m.any() else None
            r["presence_rate_" + k] = None if rate is None else round(rate, 3)
            r["presence_rate_%s_ci95" % k] = block_boot_mean(st[m].astype(float)) if m.any() else None
            r["correct_rate_" + k] = None if rate is None else round(rate if s["present"] else 1 - rate, 3)
        res["steps"].append(r)
    lr = [s for s in steps if s["kind"] in ("leave", "return")]
    for k, st in rules.items():
        for s in lr:
            want = s["kind"] == "return"
            lat = change_latency(T, st, s["start"], want, s["end"] + 10)
            res["leave_return"].append({"rule": k, "step": s["step"], "kind": s["kind"], "latency_s": lat})
    summ = {}
    for k in rules:
        for kind in ("leave", "return"):
            v = [x["latency_s"] for x in res["leave_return"] if x["rule"] == k and x["kind"] == kind]
            got = [x for x in v if x is not None]
            summ[f"{k}_{kind}"] = {"n": len(v), "detected": len(got), "median_s": round(float(np.median(got)), 2) if got else None,
                                   "min_s": min(got) if got else None, "max_s": max(got) if got else None}
    res["leave_return_summary"] = summ
    return res


def figure(steps, F, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    T0 = steps[0]["start"]
    fig, ax = plt.subplots(2, 1, figsize=(11, 5.5), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    t = F[:, 0] - T0
    d = np.where(F[:, 2] > 0, F[:, 2], np.nan)
    ax[0].plot(t, d, lw=.7, color="#3b6fb6", label="radar dist_cm")
    for s in steps:
        a, b = s["start"] - T0, s["end"] - T0
        c = {"hold": "#eeeeee", "leave": "#fde2e2", "return": "#e2f5e6"}[s["kind"]]
        for x in ax:
            x.axvspan(a, b, color=c, zorder=0)
        if s["truth_cm"]:
            ax[0].hlines(s["truth_cm"], a, b, color="k", lw=1.5, ls="--")
        ax[0].text((a + b) / 2, 5, s["step"].replace("seated_", "").replace("_", " "), ha="center", fontsize=7, color="#555")
    ax[0].set_ylabel("distance (cm)"); ax[0].set_ylim(0, 250); ax[0].legend(loc="upper right", fontsize=8)
    ax[1].plot(t, F[:, 1], lw=.8, color="#666", label="chip presence")
    ax[1].plot(t, rule(F, "near150").astype(float) * .9, lw=.8, color="#d4762c", label="presence & dist<=150")
    ax[1].set_yticks([0, 1]); ax[1].set_xlabel("seconds from first step"); ax[1].legend(loc="upper right", fontsize=8)
    ax[0].set_title("Radar calibration: measured distance vs tape truth (dashed); shaded = step")
    fig.tight_layout(); fig.savefig(out, dpi=160); plt.close(fig)


def selftest():
    import tempfile
    rng = np.random.default_rng(3)
    t, log, frames = 1_000_000.0, [], []
    plan = [("empty", "hold", None, False, 60), ("seated_50", "hold", 50, True, 60), ("seated_80", "hold", 80, True, 60),
            ("seated_120", "hold", 120, True, 60), ("standing", "hold", None, True, 60)]
    for i in range(1, 4):
        plan += [("leave_%d" % i, "leave", None, False, 20), ("return_%d" % i, "return", None, True, 20)]
    state_present, truth = True, 90
    for sid, kind, tr, pres, dur in plan:
        log.append({"event": "step_start" if kind == "hold" else "prompt", "step": sid, "kind": kind, "truth_cm": tr, "present": pres, "t": t, "t_pi": t})
        switch_at = t + (4.0 if kind in ("leave", "return") else 0.0)  # person takes 4 s to walk
        for k in range(int(dur * 10)):
            tt = t + k / 10
            p = pres if tt >= switch_at else state_present
            dist = (tr or 100) + 7 + rng.normal(0, 4) if p else 0
            frames.append((tt, float(p), max(0, dist)))
        state_present = pres
        t += dur
        log.append({"event": "step_end", "step": sid, "t": t, "t_pi": t})
    d = tempfile.mkdtemp(); p = os.path.join(d, "log.jsonl")
    open(p, "w").write("\n".join(json.dumps(x) for x in log))
    _, steps, _ = load_log(p)
    res = analyse(steps, np.array(frames))
    s50 = next(x for x in res["steps"] if x["step"] == "seated_50")
    assert abs(s50["bias_cm"] - 7) < 1.5, s50
    assert next(x for x in res["steps"] if x["step"] == "empty")["correct_rate_chip"] == 1.0
    lat = res["leave_return_summary"]["chip_leave"]
    assert lat["detected"] == 3 and abs(lat["median_s"] - 4.0) < 0.3, lat
    print("selftest ok:", json.dumps(res["leave_return_summary"]["chip_return"]), "bias50", s50["bias_cm"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log", nargs="?")
    ap.add_argument("--frames", nargs="*", help="raw Pi radar-*.jsonl files instead of MongoDB")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    log = a.log or max(glob.glob(str(DATA_ROOT / "data/raw/radar_cal/radar-cal-*.jsonl")), key=os.path.getmtime)
    ev, steps, offs = load_log(log)
    if not steps:
        sys.exit("no completed steps in " + log)
    t0, t1 = steps[0]["start"], steps[-1]["end"]
    F = frames_from_files(a.frames) if a.frames else frames_from_mongo(t0, t1)
    F = F[(F[:, 0] >= t0 - 5) & (F[:, 0] <= t1 + 15)]
    res = analyse(steps, F)
    res.update(log=os.path.relpath(log, DATA_ROOT), frames=len(F), clock_offsets_s=offs,
               frame_rate_hz=round(len(F) / (t1 - t0), 2), settle_s=SETTLE_S, hold_s=HOLD_S, near_cm=NEAR_CM)
    (HERE / "radar_cal_results.json").write_text(json.dumps(res, indent=1))
    figure(steps, F, HERE / "fig_radar_cal.png")
    for r in res["steps"]:
        print(r)
    print(json.dumps(res["leave_return_summary"], indent=1))


if __name__ == "__main__":
    main()
