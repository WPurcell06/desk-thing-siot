# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26"]
# ///
"""Learn "is this knock a finger tap on the note?" from labelled spectrogram sessions (experiment E11).

    uv run postits/tapmodel.py            # train, evaluate (leave one session out), write the firmware header

Data: data/fingers/audio/<time>-<kind>.jsonl from the /label page of watch.py: the device's 8-band spectrogram every
5 ms (fw 0.5.0 `mic stream`), the device's own knock/tap events, and Will's SPACE presses ("I just tapped").
Kinds: taps / single (positives near a SPACE press), desk / typing / talk / quiet (all negatives).

1. Knock candidates are found exactly as the firmware does (fw 0.4.1 onset rule: peak over the floor and ratio x the
   background, a jump of rise x the previous block, at least sep ms after the last one), so the model sees what the
   device would see.
2. Label: in a tap session a candidate within -0.4..+0.6 s of a SPACE press is a tap; every other candidate is not.
3. Features (all from the 8 band bytes, so the device can compute them): the bands at the onset block and the two after
   it, the onset bands minus their mean (spectral shape), the decay of each band over 10 ms, and log peak.
4. Model: logistic regression (numpy, standardised features, L2), small enough to put in the firmware as a dot product.
5. Evaluation: leave one session out. Reported per knock (precision, recall) and per double tap: a double tap is two
   accepted knocks 90-600 ms apart; it is a hit if a SPACE press is within 1 s, else a false tap. Baseline: the same
   counting with every candidate accepted (what fw 0.4.1 does).
Writes data/fingers/tapmodel.json and firmware/xiao/src/tapmodel.h.
"""
import glob
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIO = os.path.join(HERE, "data", "fingers", "audio")
OUT_JSON = os.path.join(HERE, "data", "fingers", "tapmodel.json")
OUT_H = os.path.join(HERE, "..", "firmware", "xiao", "src", "tapmodel.h")
POS_KINDS = {"taps", "single"}
THR, RATIO, RISE, SEP = 800, 5.0, 2.0, 0.060
GAP_MIN, GAP_MAX = 0.090, 0.600


def load(path):
    kind = os.path.basename(path)[:-6].split("-", 2)[-1]
    frames, marks, events = [], [], []
    with open(path) as fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if "f" in o and len(o["f"][2]) == 8:
                frames.append(o["f"])
            elif "mark" in o:
                marks.append(o["mark"])
            elif "ev" in o:
                events.append(o["ev"])
    frames.sort(key=lambda f: f[0])
    return {"name": os.path.basename(path), "kind": kind, "frames": frames, "marks": marks, "events": events}


def onsets(frames):
    """Indices of knock onsets, by the firmware's rule."""
    out, bg, prev, last = [], 300.0, 0, -1e9
    for i, (t, p, _) in enumerate(frames):
        loud = p > THR and p > RATIO * bg
        if loud and p > RISE * prev and t - last >= SEP:
            out.append(i)
            last = t
        if not loud:
            bg += (0.002 if p > bg else 0.02) * (p - bg)
            bg = max(bg, 30)
        prev = p
    return out


def features(frames, i):
    b = [np.array(frames[min(i + k, len(frames) - 1)][2], float) for k in range(3)]
    shape = b[0] - b[0].mean()
    decay = b[2] - b[0]
    return np.concatenate([b[0], b[1], b[2], shape, decay, [math.log10(max(frames[i][1], 1))]])


def dataset(sessions):
    X, y, meta = [], [], []
    for si, s in enumerate(sessions):
        fr = s["frames"]
        for i in onsets(fr):
            t = fr[i][0]
            pos = s["kind"] in POS_KINDS and any(-0.4 <= m - t <= 0.6 for m in s["marks"])
            X.append(features(fr, i))
            y.append(1 if pos else 0)
            meta.append((si, t))
    return np.array(X), np.array(y), meta


def fit(X, y, l2=1.0, iters=3000, lr=0.1):
    mu, sd = X.mean(0), X.std(0) + 1e-6
    Z = (X - mu) / sd
    w, b = np.zeros(Z.shape[1]), 0.0
    pw = (len(y) - y.sum()) / max(1, y.sum())               # balance the classes
    sw = np.where(y == 1, pw, 1.0)
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        g = (p - y) * sw
        w -= lr * (Z.T @ g / len(y) + l2 * w / len(y))
        b -= lr * g.mean()
    return {"mu": mu, "sd": sd, "w": w, "b": b}


def predict(m, X):
    return 1 / (1 + np.exp(-(((X - m["mu"]) / m["sd"]) @ m["w"] + m["b"])))


def double_taps(times):
    """Pairs of accepted knocks GAP_MIN..GAP_MAX apart (a third knock starts a new pair), like the firmware."""
    out, first = [], None
    for t in sorted(times):
        if first is not None and GAP_MIN <= t - first <= GAP_MAX:
            out.append(t)
            first = None
        else:
            first = t
    return out


def tap_score(sessions, accepted):
    """accepted: {session index: [knock times]} -> hits, misses, false taps (per double tap)."""
    hits = miss = false = 0
    for si, s in enumerate(sessions):
        taps = double_taps(accepted.get(si, []))
        used = set()
        for t in taps:
            m = next((k for k, mt in enumerate(s["marks"]) if k not in used and abs(mt - t) <= 1.0), None)
            if m is None or s["kind"] not in POS_KINDS:
                false += 1
            else:
                used.add(m)
                hits += 1
        if s["kind"] == "taps":
            miss += len(s["marks"]) - len(used)
    return hits, miss, false


def main():
    sessions = [load(p) for p in sorted(glob.glob(os.path.join(AUDIO, "*.jsonl")))]
    sessions = [s for s in sessions if s["frames"]]
    if not sessions:
        sys.exit("no labelled sessions yet: record some on http://127.0.0.1:8793/label")
    X, y, meta = dataset(sessions)
    print("%d sessions (%s), %d knock candidates, %d labelled taps" % (
        len(sessions), ", ".join(sorted({s["kind"] for s in sessions})), len(y), int(y.sum())))
    if y.sum() < 4 or (len(y) - y.sum()) < 4:
        sys.exit("need at least a few taps and a few non-taps")
    groups = np.array([m[0] for m in meta])
    prob = np.zeros(len(y))
    for g in sorted(set(groups)):                            # leave one session out
        tr = groups != g
        if y[tr].sum() == 0 or y[tr].sum() == tr.sum():
            prob[~tr] = 0.5
            continue
        prob[~tr] = predict(fit(X[tr], y[tr]), X[~tr])
    acc = prob >= 0.5
    tp, fp, fn = int((acc & (y == 1)).sum()), int((acc & (y == 0)).sum()), int((~acc & (y == 1)).sum())
    print("per knock (held-out sessions): precision %.2f  recall %.2f  (tp %d, fp %d, fn %d)" % (
        tp / max(1, tp + fp), tp / max(1, tp + fn), tp, fp, fn))
    base = {}
    model = {}
    for (si, t), a in zip(meta, acc):
        base.setdefault(si, []).append(t)
        if a:
            model.setdefault(si, []).append(t)
    for name, accd in (("every knock (fw 0.4.1)", base), ("model", model)):
        h, m, f = tap_score(sessions, accd)
        print("double taps, %-22s hits %d  missed %d  false %d" % (name, h, m, f))
    m = fit(X, y)                                            # final model on everything
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w") as fh:
        json.dump({k: (v.tolist() if hasattr(v, "tolist") else v) for k, v in m.items()}, fh)
    arr = lambda a: ", ".join("%.6ff" % v for v in a)      # noqa: E731
    with open(OUT_H, "w") as fh:
        fh.write("// Generated by postits/tapmodel.py: logistic regression, is this knock a finger tap on the note.\n"
                 "// Features (%d): bands at the onset block and the next two, onset bands minus their mean, band\n"
                 "// decay over 10 ms, log10(peak). score = sum(w * (x - mu) / sd) + b; tap if score > 0.\n#pragma once\n"
                 "static const int TAP_NF = %d;\nstatic const float TAP_MU[%d] = {%s};\nstatic const float TAP_SD[%d] = {%s};\n"
                 "static const float TAP_W[%d] = {%s};\nstatic const float TAP_B = %.6ff;\n" % (
                     len(m["w"]), len(m["w"]), len(m["w"]), arr(m["mu"]), len(m["w"]), arr(m["sd"]),
                     len(m["w"]), arr(m["w"]), m["b"]))
    print("wrote", OUT_JSON, "and", os.path.relpath(OUT_H))


if __name__ == "__main__":
    main()
