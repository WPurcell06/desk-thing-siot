# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26"]
# ///
"""Learn "is this knock a finger tap on the note?" from labelled spectrogram sessions (experiment E11).

    uv run postits/tapmodel.py            # train, evaluate (leave one session out), write the firmware header

Data: data/fingers/audio/<time>-<kind>.jsonl from the /label page of watch.py: the device's 8-band spectrogram every
5 ms (fw 0.5.0 `mic stream`), the device's own knock/tap events, and the user's calibration marks ("I just tapped").
Kinds: taps / single (positives near a SPACE press), desk / typing / talk / quiet (all negatives).

1. Candidates (v2, fw 0.6.0): spectral flux = sum over the 8 bands of the rise above the mean of blocks i-6..i-3; a
   candidate is a local maximum of flux at or above FLOOR, at least 60 ms after the previous candidate. v1 took the
   fw 0.4.1 onset rule's knocks, but that rule (absolute peak > 800) never saw the soft first knock of most double taps
   (8 Dec: both knocks heard on 21 of 52 marked double taps), so a model behind it could only remove, never add.
2. Label: single-tap sessions (one mark per knock, ~60 ms after it): a candidate 150 ms before to 20 ms after a mark
   is a tap, one more than 200 ms from every mark is not. Double-tap sessions (one mark just after the second knock):
   600 ms before to 50 ms after a mark is a tap, more than 1 s away is not. Others in between are left out. Other
   sessions: not. The double-tap sessions are scored by a model trained without them.
3. Features (all from the 8 band bytes and the block peak, so the device can compute them): the bands, the bands minus
   the pre-mean, the flux and log10(peak).
4. Model: logistic regression (numpy, standardised features, L2), small enough to put in the firmware as a dot product.
5. Evaluation: leave one session out (the taps session split into halves by time). Reported per knock (precision, recall) and per double tap: a double tap is two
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
THR, RATIO, RISE, SEP = 800, 5.0, 2.0, 0.060   # fw 0.4.1 onset rule (the baseline)
FLOOR = 80.0                                   # flux floor for a candidate (v2)
ACCEPT = 0.5                                   # model probability for a knock
MINPEAK = 150                                  # and a block peak above this (fw 0.6.0 on a quiet desk took noise at peak ~25 as knocks)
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


def flux_of(frames):
    """(bands, pre-mean, flux) per block, as the firmware computes them."""
    B = np.array([f[2] for f in frames], float)
    pre = np.array([B[max(0, i - 6):max(1, i - 2)].mean(0) for i in range(len(B))])
    return B, pre, np.clip(B - pre, 0, None).sum(1)


def candidates(frames, flux):
    out, last = [], -1e9
    for i in range(1, len(flux) - 1):
        if flux[i] >= FLOOR and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1] and frames[i][0] - last >= SEP:
            out.append(i)
            last = frames[i][0]
    return out


def dataset(sessions):
    X, y, meta = [], [], []
    for si, s in enumerate(sessions):
        fr = s["frames"]
        B, pre, flux = flux_of(fr)
        for i in candidates(fr, flux):
            t = fr[i][0]
            if s["kind"] == "single":                       # one mark per knock, ~60 ms after it (8 Dec: 90% within 120 ms)
                lab = 1 if any(-0.15 <= t - m <= 0.02 for m in s["marks"]) else 0 if all(abs(t - m) > 0.2 for m in s["marks"]) else None
            elif s["kind"] in POS_KINDS:                     # double taps: one mark just after the second knock
                lab = 1 if any(-0.6 <= t - m <= 0.05 for m in s["marks"]) else 0 if all(abs(t - m) > 1 for m in s["marks"]) else None
            else:
                lab = 0
            if lab is None:
                continue
            X.append(np.concatenate([B[i], B[i] - pre[i], [flux[i], math.log10(max(fr[i][1], 1))]]))
            y.append(lab)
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
            m = next((k for k, mt in enumerate(s["marks"]) if k not in used and -0.3 <= mt - t <= 1.0), None)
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
    times = np.array([m[1] for m in meta])
    for si, s in enumerate(sessions):                        # split each tap session into halves by time
        if s["kind"] == "taps" and (groups == si).sum():
            groups = np.where((groups == si) & (times > np.median(times[groups == si])), 1000 + si, groups)
    prob = np.zeros(len(y))
    for g in sorted(set(groups)):                            # leave one session out
        tr = groups != g
        if y[tr].sum() == 0 or y[tr].sum() == tr.sum():
            prob[~tr] = 0.5
            continue
        prob[~tr] = predict(fit(X[tr], y[tr]), X[~tr])
    tapsess = np.array([sessions[m[0]]["kind"] == "taps" for m in meta])
    if tapsess.any() and (~tapsess).any():                   # the honest test: learn from single taps, test on double taps
        prob[tapsess] = predict(fit(X[~tapsess], y[~tapsess]), X[tapsess])
        print("double-tap sessions scored by a model trained only on the other sessions (single taps + negatives)")
    acc = (prob >= ACCEPT) & (10 ** X[:, -1] > MINPEAK)
    tp, fp, fn = int((acc & (y == 1)).sum()), int((acc & (y == 0)).sum()), int((~acc & (y == 1)).sum())
    print("per knock (held-out sessions): precision %.2f  recall %.2f  (tp %d, fp %d, fn %d)" % (
        tp / max(1, tp + fp), tp / max(1, tp + fn), tp, fp, fn))
    base = {si: [s["frames"][i][0] for i in onsets(s["frames"])] for si, s in enumerate(sessions)}
    model = {}
    for (si, t), a in zip(meta, acc):
        if a:
            model.setdefault(si, []).append(t)
    for si, s in enumerate(sessions):                       # both knocks of a marked double tap heard?
        if s["kind"] == "taps":
            for name, accd in (("every knock (fw 0.4.1)", base), ("model", model)):
                both = sum(1 for m in s["marks"] if sum(1 for t in accd.get(si, []) if -0.75 <= t - m <= 0.15) >= 2)
                print("%s: both knocks heard on %d of %d marked double taps (%s)" % (s["name"], both, len(s["marks"]), name))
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
                 "// Candidates: local max of flux (sum of band rises over the mean of blocks i-6..i-3) >= TAP_FLOOR, 60 ms apart.\n"
                 "// Features (%d): 8 bands, 8 bands minus pre-mean, flux, log10(peak). p = sigmoid(sum(w * (x - mu) / sd) + b);\n"
                 "// a knock if p >= TAP_ACCEPT and peak > TAP_MINPEAK.\n#pragma once\nstatic const float TAP_FLOOR = %.1ff;\nstatic const float TAP_ACCEPT = %.2ff;\nstatic const int TAP_MINPEAK = %d;\n"
                 "static const int TAP_NF = %d;\nstatic const float TAP_MU[%d] = {%s};\nstatic const float TAP_SD[%d] = {%s};\n"
                 "static const float TAP_W[%d] = {%s};\nstatic const float TAP_B = %.6ff;\n" % (
                     len(m["w"]), FLOOR, ACCEPT, MINPEAK, len(m["w"]), len(m["w"]), arr(m["mu"]), len(m["w"]), arr(m["sd"]),
                     len(m["w"]), arr(m["w"]), m["b"]))
    print("wrote", OUT_JSON, "and", os.path.relpath(OUT_H))


if __name__ == "__main__":
    main()
