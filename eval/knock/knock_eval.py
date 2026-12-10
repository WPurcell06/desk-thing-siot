# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26", "matplotlib>=3.8"]
# ///
"""Knock / double-tap detector evaluation: ROC (AUC + bootstrap 95% CI) and a threshold sweep.

    uv run eval/knock/knock_eval.py            # from ~/dev/bench

Uses the existing detector in postits/tapmodel.py unchanged: the same candidates (spectral-flux peaks >= FLOOR), the same
labels and the same leave-one-session-out probabilities (the double-tap session scored by a model trained only on the
other sessions). The detector's score per candidate is s = p if peak > MINPEAK else 0, so the current operating
point (p >= ACCEPT = 0.5 and peak > 150) is the point s >= 0.5 on the curve. The ungated p is reported too.

Two levels:
  per knock      ROC / precision / recall over labelled candidates (tapmodel's labelling rule).
  per double tap the firmware's pairing (two accepted knocks 90-600 ms apart). TP = a pair matched to one of the 52
                 marked double taps in the taps session; FN = marks with no pair; FP = unmatched pairs in the taps
                 session + every pair in the negative sessions (talk, quiet, typing, desk) + pairs in the single-tap
                 session (two intentional single taps should not fire a double tap). False triggers per hour =
                 FP in the negative sessions / their recorded duration.
Bootstrap: 2000 resamples of candidates (stratified by class) for the AUC; for the sweep, 2000 resamples of the 52 marks
and of the negative-session pairs. Sessions are few (6), so the CIs ignore session-level correlation: read them as a
lower bound on the uncertainty.
Writes eval/knock/results.json and eval/knock/knock_roc.png.
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(BENCH, "postits"))
import tapmodel as tm  # noqa: E402

RNG = np.random.default_rng(0)
NBOOT = 2000
NEG_KINDS = {"talk", "quiet", "typing", "desk"}


def roc(y, s):
    order = np.argsort(-s, kind="mergesort")
    ys, ss = y[order], s[order]
    P, N = y.sum(), len(y) - y.sum()
    keep = np.r_[np.diff(ss) != 0, True]
    tpr = np.r_[0, np.cumsum(ys)[keep] / P]
    fpr = np.r_[0, np.cumsum(1 - ys)[keep] / N]
    return fpr, tpr, np.r_[np.inf, ss[keep]]


def auc(y, s):
    """Mann-Whitney AUC (ties count half)."""
    pos, neg = s[y == 1], s[y == 0]
    gt = (pos[:, None] > neg[None, :]).sum()
    eq = (pos[:, None] == neg[None, :]).sum()
    return (gt + 0.5 * eq) / (len(pos) * len(neg))


def boot_auc(y, s):
    ip, ineg = np.where(y == 1)[0], np.where(y == 0)[0]
    out = []
    for _ in range(NBOOT):
        idx = np.r_[RNG.choice(ip, len(ip)), RNG.choice(ineg, len(ineg))]
        out.append(auc(y[idx], s[idx]))
    return [float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))]


def session_scores():
    sessions = [tm.load(p) for p in sorted(tm.glob.glob(os.path.join(tm.AUDIO, "*.jsonl")))]
    sessions = [s for s in sessions if s["frames"]]
    X, y, meta = tm.dataset(sessions)
    groups = np.array([m[0] for m in meta])
    times = np.array([m[1] for m in meta])
    for si, s in enumerate(sessions):                         # identical to tapmodel.main()
        if s["kind"] == "taps" and (groups == si).sum():
            groups = np.where((groups == si) & (times > np.median(times[groups == si])), 1000 + si, groups)
    prob = np.zeros(len(y))
    for g in sorted(set(groups)):
        tr = groups != g
        if y[tr].sum() == 0 or y[tr].sum() == tr.sum():
            prob[~tr] = 0.5
            continue
        prob[~tr] = tm.predict(tm.fit(X[tr], y[tr]), X[~tr])
    tapsess = np.array([sessions[m[0]]["kind"] == "taps" for m in meta])
    if tapsess.any() and (~tapsess).any():
        prob[tapsess] = tm.predict(tm.fit(X[~tapsess], y[~tapsess]), X[tapsess])
    peak = 10 ** X[:, -1]
    return sessions, y, prob, peak, meta


def all_candidates(sessions):
    """Every candidate (labelled or not) with its held-out score, for the double-tap level: unlabelled candidates near
    a mark still take part in pairing on the device. Scored with the same leave-one-session-out models."""
    X, y, meta = tm.dataset(sessions)
    groups = np.array([m[0] for m in meta])
    # models per held-out group, as above (refit; same data so same weights)
    times = np.array([m[1] for m in meta])
    for si, s in enumerate(sessions):
        if s["kind"] == "taps" and (groups == si).sum():
            groups = np.where((groups == si) & (times > np.median(times[groups == si])), 1000 + si, groups)
    models = {}
    for g in sorted(set(groups)):
        tr = groups != g
        models[g] = None if (y[tr].sum() == 0 or y[tr].sum() == tr.sum()) else tm.fit(X[tr], y[tr])
    tapsess = np.array([sessions[m[0]]["kind"] == "taps" for m in meta])
    m_taps = tm.fit(X[~tapsess], y[~tapsess])
    out = {}
    for si, s in enumerate(sessions):
        fr = s["frames"]
        B, pre, flux = tm.flux_of(fr)
        idx = tm.candidates(fr, flux)
        if not idx:
            out[si] = (np.zeros(0), np.zeros(0), np.zeros(0))
            continue
        Xs = np.array([np.concatenate([B[i], B[i] - pre[i], [flux[i], np.log10(max(fr[i][1], 1))]]) for i in idx])
        t = np.array([fr[i][0] for i in idx])
        if s["kind"] == "taps":
            p = tm.predict(m_taps, Xs)
        else:
            m = models.get(si)
            p = np.full(len(idx), 0.5) if m is None else tm.predict(m, Xs)
        out[si] = (t, p, 10 ** Xs[:, -1])
    return out


def pairs_at(sessions, cand, thr, gate=True):
    """Per session: list of (pair time, matched mark index or None)."""
    res = {}
    for si, s in enumerate(sessions):
        t, p, pk = cand[si]
        acc = t[(p >= thr) & ((pk > tm.MINPEAK) if gate else True)]
        taps = tm.double_taps(acc.tolist())
        used, rows = set(), []
        for tt in taps:
            m = next((k for k, mt in enumerate(s["marks"]) if k not in used and -0.3 <= mt - tt <= 1.0), None)
            if s["kind"] == "taps" and m is not None:
                used.add(m)
                rows.append((tt, m))
            else:
                rows.append((tt, None))
        res[si] = rows
    return res


def duration(s):
    return s["frames"][-1][0] - s["frames"][0][0] if s["frames"] else 0.0


def main():
    sessions, y, prob, peak, meta = session_scores()
    gated = np.where(peak > tm.MINPEAK, prob, 0.0)
    kinds = [s["kind"] for s in sessions]
    durs = {s["name"]: round(duration(s), 1) for s in sessions}
    neg_h = sum(duration(s) for s in sessions if s["kind"] in NEG_KINDS) / 3600
    all_h = sum(duration(s) for s in sessions) / 3600

    # --- per knock
    res_knock = {}
    for name, sc in (("gated", gated), ("p_only", prob)):
        fpr, tpr, thr = roc(y, sc)
        res_knock[name] = {"auc": float(auc(y, sc)), "auc_ci95": boot_auc(y, sc)}
        if name == "gated":
            curve = (fpr, tpr, thr)
    op = gated >= tm.ACCEPT
    tp, fp, fn, tn = int((op & (y == 1)).sum()), int((op & (y == 0)).sum()), int((~op & (y == 1)).sum()), int((~op & (y == 0)).sum())
    op_knock = {"threshold": tm.ACCEPT, "minpeak": tm.MINPEAK, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                "tpr": tp / (tp + fn), "fpr": fp / (fp + tn), "precision": tp / max(1, tp + fp)}
    # Youden-optimal on the gated score
    fpr, tpr, thr = curve
    j = np.argmax(tpr - fpr)
    youden = {"threshold": float(thr[j]), "tpr": float(tpr[j]), "fpr": float(fpr[j])}

    # --- per double tap, threshold sweep
    cand = all_candidates(sessions)
    n_marks = sum(len(s["marks"]) for s in sessions if s["kind"] == "taps")
    sweep = []
    grid = np.round(np.r_[np.arange(0.05, 0.96, 0.05), 0.5], 3)
    grid = np.unique(grid)
    for th in grid:
        pr = pairs_at(sessions, cand, th)
        tpn = sum(1 for si, rows in pr.items() if kinds[si] == "taps" for _, m in rows if m is not None)
        fp_taps = sum(1 for si, rows in pr.items() if kinds[si] == "taps" for _, m in rows if m is None)
        fp_neg = sum(len(rows) for si, rows in pr.items() if kinds[si] in NEG_KINDS)
        fp_single = sum(len(rows) for si, rows in pr.items() if kinds[si] == "single")
        fpn = fp_taps + fp_neg + fp_single
        P = tpn / max(1, tpn + fpn)
        Px = tpn / max(1, tpn + fp_taps + fp_neg)            # without the single-tap session (taps there ~0.4 s apart)
        R = tpn / n_marks
        F = 2 * P * R / max(1e-9, P + R)
        # bootstrap recall (resample marks) and FT/h (Poisson on negative-session count)
        hit = np.zeros(n_marks)
        hit[:tpn] = 1
        rb = [RNG.choice(hit, n_marks).mean() for _ in range(NBOOT)]
        fth_b = RNG.poisson(max(fp_neg, 0), NBOOT) / neg_h
        sweep.append({"threshold": float(th), "tp": tpn, "fn": n_marks - tpn, "fp": fpn, "fp_in_taps_session": fp_taps,
                      "fp_negative_sessions": fp_neg, "fp_single_session": fp_single, "precision": round(P, 3), "precision_excl_single": round(Px, 3),
                      "recall": round(R, 3), "recall_ci95": [round(float(np.percentile(rb, 2.5)), 3), round(float(np.percentile(rb, 97.5)), 3)],
                      "f1": round(F, 3), "false_triggers_per_hour": round(fp_neg / neg_h, 1),
                      "false_triggers_per_hour_all_nontap": round((fp_neg + fp_single + fp_taps) / all_h, 1),
                      "fth_ci95_poisson_boot": [round(float(np.percentile(fth_b, 2.5)), 1), round(float(np.percentile(fth_b, 97.5)), 1)]})
    # every-candidate baseline (fw 0.4.1 onset rule)
    base_acc = {si: [s["frames"][i][0] for i in tm.onsets(s["frames"])] for si, s in enumerate(sessions)}
    bh, bm, bf = tm.tap_score(sessions, base_acc)
    bc = {si: (np.array(v), np.ones(len(v)), np.full(len(v), 1e9)) for si, v in base_acc.items()}
    bp = pairs_at(sessions, bc, 0.5)
    b_tp = sum(1 for si, r in bp.items() if kinds[si] == "taps" for _, m in r if m is not None)
    b_fp = {k: sum((m is None) if k == "taps" else 1 for si, r in bp.items() if kinds[si] == k or (k == "neg" and kinds[si] in NEG_KINDS) for _, m in r)
            for k in ("taps", "neg", "single")}
    baseline_same = {"tp": b_tp, "fn": n_marks - b_tp, "recall": round(b_tp / n_marks, 3), "fp_in_taps_session": b_fp["taps"],
                     "fp_negative_sessions": b_fp["neg"], "fp_single_session": b_fp["single"],
                     "false_triggers_per_hour": round(b_fp["neg"] / neg_h, 1)}
    best = max(sweep, key=lambda r: (r["f1"], -r["threshold"]))
    for r in sweep:
        P, R = r["precision_excl_single"], r["recall"]
        r["f1_excl_single"] = round(2 * P * R / max(1e-9, P + R), 3)
    best_x = max(sweep, key=lambda r: (r["f1_excl_single"], -r["threshold"]))
    cur = next(r for r in sweep if abs(r["threshold"] - tm.ACCEPT) < 1e-9)

    out = {
        "data": {"sessions": [{"name": s["name"], "kind": s["kind"], "marks": len(s["marks"]), "seconds": durs[s["name"]]} for s in sessions],
                 "labelled_candidates": int(len(y)), "positive_knocks": int(y.sum()), "negative_knocks": int(len(y) - y.sum()),
                 "marked_double_taps": n_marks, "negative_session_hours": round(neg_h, 4),
                 "excluded": "postits/data/fingers/audio-space (earlier sessions, not used by tapmodel.py)"},
        "per_knock": {"auc_gated": res_knock["gated"], "auc_p_only": res_knock["p_only"],
                      "operating_point": op_knock, "youden_optimal": youden},
        "per_double_tap": {"current_threshold": cur, "best_f1": best, "best_f1_excl_single": best_x,
                           "baseline_fw041_onset": baseline_same, "baseline_tapmodel_counting": {"hits": bh, "missed": bm, "false": bf}, "sweep": sweep},
        "notes": ["Scores are leave-one-session-out (double-tap session scored by a model trained without it), as in tapmodel.py.",
                  "False triggers/hour rests on %.1f min of negative audio; Poisson CI shown." % (neg_h * 60),
                  "Bootstrap ignores session clustering (6 sessions); treat CIs as optimistic."],
    }
    with open(os.path.join(HERE, "results.json"), "w") as fh:
        json.dump(out, fh, indent=1)

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.6), dpi=150)
    a = ax[0]
    a.plot(fpr, tpr, color="#2a6fdb", lw=2, label="detector score (p, peak-gated)  AUC %.3f [%.3f, %.3f]" % (
        res_knock["gated"]["auc"], *res_knock["gated"]["auc_ci95"]))
    f2, t2, _ = roc(y, prob)
    a.plot(f2, t2, color="#999", lw=1, ls="--", label="p only  AUC %.3f" % res_knock["p_only"]["auc"])
    a.plot([0, 1], [0, 1], color="#ccc", lw=0.8)
    a.scatter([op_knock["fpr"]], [op_knock["tpr"]], s=60, color="#d9472b", zorder=5,
              label="current: p≥%.2f, peak>%d (TPR %.2f, FPR %.3f)" % (tm.ACCEPT, tm.MINPEAK, op_knock["tpr"], op_knock["fpr"]))
    a.set_xlabel("false positive rate (per knock candidate)")
    a.set_ylabel("true positive rate")
    a.set_title("Per knock: n=%d candidates (%d taps)" % (len(y), int(y.sum())), fontsize=10)
    a.legend(fontsize=7, loc="lower right")
    a.set_xlim(-0.01, 1)
    a.set_ylim(0, 1.01)
    b = ax[1]
    th = [r["threshold"] for r in sweep]
    b.plot(th, [r["precision"] for r in sweep], label="precision", color="#2a6fdb")
    b.plot(th, [r["recall"] for r in sweep], label="recall", color="#1a9e5a")
    b.plot(th, [r["f1"] for r in sweep], label="F1", color="#333", lw=2)
    b.plot(th, [r["precision_excl_single"] for r in sweep], label="precision (excl. single-tap session)", color="#2a6fdb", ls="--")
    b.plot(th, [r["f1_excl_single"] for r in sweep], label="F1 (excl. single-tap session)", color="#333", ls="--")
    b.axvline(tm.ACCEPT, color="#d9472b", ls=":", label="current threshold")
    b.set_xlabel("acceptance threshold on p (peak > %d)" % tm.MINPEAK)
    b.set_ylabel("per double tap")
    b.set_ylim(0, 1.02)
    b2 = b.twinx()
    b2.bar(th, [r["false_triggers_per_hour"] for r in sweep], width=0.03, color="#d9472b", alpha=0.25, label="false triggers / h")
    b2.set_ylabel("false triggers per hour (negative sessions)", color="#d9472b")
    b.set_title("Per double tap: %d marked, %.1f min negative audio" % (n_marks, neg_h * 60), fontsize=10)
    h1, l1 = b.get_legend_handles_labels()
    h2, l2 = b2.get_legend_handles_labels()
    b.legend(h1 + h2, l1 + l2, fontsize=7, loc="center left")
    fig.tight_layout()
    fig.savefig(os.path.join(HERE, "knock_roc.png"))
    print(json.dumps({k: out[k] for k in ("per_knock",)}, indent=1))
    print("current", cur)
    print("best", best)
    print("baseline", out["per_double_tap"]["baseline_fw041_onset"])
    for r in sweep:
        print(r["threshold"], r["tp"], r["recall"], r["precision"], r["precision_excl_single"], r["f1"], r["fp_negative_sessions"], r["false_triggers_per_hour"])
    print("neg hours", neg_h, "sessions", durs)


if __name__ == "__main__":
    main()
