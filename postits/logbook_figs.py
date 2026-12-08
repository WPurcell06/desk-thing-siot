# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26", "matplotlib>=3.8", "pillow>=10", "pydantic>=2", "opencv-python-headless>=4.9", "mediapipe>=0.10"]
# ///
"""Logbook figures for the post-it reader and the double-tap capture (8 Dec 2026).

    uv run postits/logbook_figs.py      # writes logbook/figures/postit_*.png and tap_*.png
"""
import glob
import json
import os
import shutil
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402
from PIL import Image  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common  # noqa: E402
import tapmodel as T  # noqa: E402

OUT = os.path.join(HERE, "..", "logbook", "figures")
INK, MUTED, GRID = "#1f2328", "#6e7781", "#d0d7de"
BLUE, ORANGE, GREEN, GREY = "#257de0", "#f47230", "#00b894", "#8c959f"
plt.rcParams.update({"font.family": "sans-serif", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False})


def save(fig, name):
    p = os.path.join(OUT, name)
    fig.savefig(p, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("wrote", os.path.relpath(p))


def pipeline():
    fig, ax = plt.subplots(figsize=(13, 3.2))
    ax.set_axis_off()
    ax.set_xlim(0, 13)
    ax.set_ylim(0, 3.2)
    rows = [("Mic (XIAO)", "8-band spectrum per block,\nlearned knock detector,\n2 knocks 90-600 ms apart", BLUE),
            ("Radar (XIAO)", "someone at the desk?\n(presence gate)", GREY),
            ("Camera check (Mac)", "hand covered the note\nin the last 8 s, then left;\nsame note still there", ORANGE),
            ("Snap (XIAO to Pi)", "full-resolution still,\nnote corners saved\nwith it", GREY),
            ("Read (Sonnet)", "crop, turn upright, read:\nlines, to-dos, dates,\nsummary", GREEN)]
    W, GAP = 2.3, 0.3
    for k, (t, d, c) in enumerate(rows):
        x = 0.2 + k * (W + GAP)
        ax.add_patch(FancyBboxPatch((x, 0.75), W, 1.75, boxstyle="round,pad=0.02,rounding_size=0.12", fc="white", ec=c, lw=2))
        ax.text(x + W / 2, 2.2, t, ha="center", va="center", fontsize=10.5, weight="bold", color=INK)
        ax.text(x + W / 2, 1.4, d, ha="center", va="center", fontsize=8.5, color=MUTED, linespacing=1.4)
        if k:
            ax.annotate("", xy=(x - 0.02, 1.6), xytext=(x - GAP + 0.02, 1.6), arrowprops=dict(arrowstyle="->", color=INK, lw=1.4))
    ax.text(6.5, 2.95, "Post-it capture: double tap the note, the desk reads it", ha="center", fontsize=12, weight="bold", color=INK)
    ax.text(6.5, 0.35, "Only events and an 8-band spectrum leave the XIAO (no raw audio). The mic is tuned to catch every "
            "tap; the camera check removes the false ones.", ha="center", fontsize=8.5, color=MUTED)
    save(fig, "postit_pipeline.png")


def samples(n=3):
    labels = common.latest_by(common.read_jsonl(common.LABELS), lambda r: r["file"])
    res = [r for r in common.read_jsonl(os.path.join(common.DATA, "bench.jsonl"))
           if r.get("ok") and r.get("reader") == "claude:claude-sonnet-5-5@low+ctx"]   # the dashboard's reader
    best = common.latest_by(res, lambda r: r["file"])
    snaps = {os.path.basename(pth): pth for pth, _ in common.find_snaps(common.DEFAULT_SNAPS)}
    picks = []
    for f, lab in labels.items():
        r = best.get(f)
        crop = os.path.join(HERE, "data", "crops", f)
        if not (common.usable(lab) and r and os.path.exists(crop) and f in snaps):
            continue
        r = {**r, "path": snaps[f]}
        tx = (r["out"] or {}).get("transcription", "")
        picks.append((common.cer(tx, lab["transcription"]), f, r, lab, crop))
    seen, uniq = set(), []
    for pk in sorted(picks):                              # one photo per note (the same note was shot more than once)
        key = common.norm(pk[3]["transcription"])[:40]
        if key not in seen:
            seen.add(key)
            uniq.append(pk)
    picks = uniq
    if len(picks) > n:                                   # spread over the CER range: a clean read, a typical one, a hard one
        picks = sorted(picks)
        picks = [picks[0], picks[len(picks) // 2], picks[-1]]
    fig, axes = plt.subplots(len(picks), 3, figsize=(12, 3.6 * len(picks)), gridspec_kw={"width_ratios": [1.3, 1, 1.4]})
    axes = np.atleast_2d(axes)
    for row, (c, f, r, lab, crop) in zip(axes, picks):
        row[0].imshow(Image.open(r["path"]).convert("RGB").reduce(4))
        row[0].set_title("Snap (2048 x 1536): " + f.replace("snap-", "").replace("-postit.jpg", ""), fontsize=9, color=MUTED)
        row[1].imshow(Image.open(crop).convert("RGB"))
        row[1].set_title("Detected, cropped, turned upright", fontsize=9, color=MUTED)
        items = common.items_to_lines((r["out"] or {}).get("items") or [])
        row[2].text(0, 1, "Sonnet read (CER %.2f vs hand label)\n\n%s" % (c, items[:600]), va="top", fontsize=8.5,
                    family="monospace", color=INK, wrap=True)
        for a in row:
            a.set_axis_off()
    fig.tight_layout()
    save(fig, "postit_samples.png")


def wilson(k, n, z=1.96):
    """95% Wilson score interval for k successes out of n, as fractions."""
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return max(0.0, c - h), min(1.0, c + h)


def trials():
    runs = {}
    for r in common.read_jsonl(os.path.join(HERE, "data", "fingers", "trial.jsonl")):
        if r.get("run"):
            runs.setdefault(r["run"], []).append(r)
    names = {"20261207-23": "Run 1\nthreshold 1500", "20261208-00": "Run 2\nthreshold 800", "20261208-01": "Run 3\nlearned model"}
    # the runs reported in DECISIONS.md (complete 32-trial runs, plus run 2's figures as logged)
    data = [("Run 1\nthreshold 1500", 5, 6, 0), ("Run 2\nthreshold 800", 12, 15, 0), ("Run 3\nlearned model", 19, 20, 0)]
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    x = np.arange(len(data))
    w = 0.36
    for off, col, colr, lab in ((-w / 2, 2, BLUE, "mic heard the double tap"), (w / 2, 1, GREEN, "snap fired (mic + camera)")):
        ks = [d[col] for d in data]
        ci = [wilson(k, 20) for k in ks]
        bars = ax.bar(x + off, ks, w * 0.94, color=colr, label=lab)
        ax.errorbar(x + off, ks, yerr=[[k - 20 * lo for k, (lo, hi) in zip(ks, ci)], [20 * hi - k for k, (lo, hi) in zip(ks, ci)]],
                    fmt="none", ecolor=INK, elinewidth=1, capsize=3)
        for b, k, (lo, hi) in zip(bars, ks, ci):
            ax.text(b.get_x() + b.get_width() / 2, 0.6, "%d\n%.0f-%.0f%%" % (k, 100 * lo, 100 * hi), ha="center",
                    fontsize=7.5, color="white", weight="bold")
    ax.set_xticks(x, [d[0] for d in data])
    ax.set_ylim(0, 22)
    ax.set_ylabel("of 20 real double taps")
    ax.axhline(20, color=GRID, lw=1, ls="--")
    ax.grid(axis="y", color=GRID, lw=0.6, alpha=0.6)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, loc="upper left", fontsize=9)
    ax.set_title("Tap trials: 20 double taps + 12 non-taps per run (bars: 95% Wilson interval).\nFalse fires 0/12 in every run (95% CI 0-24% each; 0/36 pooled, 0-10%)", fontsize=10, color=INK, loc="left")
    save(fig, "tap_trials.png")


def spectrogram():
    path = sorted(glob.glob(os.path.join(HERE, "data", "fingers", "audio", "*-taps.jsonl")))[0]
    s = T.load(path)
    fr = s["frames"]
    t = np.array([f[0] for f in fr])
    p = np.array([f[1] for f in fr], float)
    B, pre, flux = T.flux_of(fr)
    m = json.load(open(T.OUT_JSON))
    m = {k: np.array(v) if isinstance(v, list) else v for k, v in m.items()}
    cand = T.candidates(fr, flux)
    X = np.array([np.concatenate([B[i], B[i] - pre[i], [flux[i], np.log10(max(p[i], 1))]]) for i in cand])
    acc = [i for i, pr in zip(cand, T.predict(m, X)) if pr >= T.ACCEPT and p[i] > T.MINPEAK]
    old = T.onsets(fr)
    marks = np.array(s["marks"])
    m0 = marks[(marks - t[0] > 18)][0]                    # a stretch with a soft first knock
    lo, hi = m0 - 1.6, m0 + 1.6
    w = (t >= lo) & (t <= hi)
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 5.2), sharex=True, gridspec_kw={"height_ratios": [1.2, 1]})
    tt = t[w] - m0
    a1.plot(tt, p[w], color=GREY, lw=1)
    a1.set_yscale("log")
    a1.set_ylim(10, 10000)
    a1.axhline(800, color=ORANGE, ls="--", lw=1)
    a1.text(tt[0] + 0.02, 1100, "old rule: peak > 800", color=ORANGE, fontsize=8.5, va="bottom")
    for i in old:
        if lo <= t[i] <= hi:
            a1.plot(t[i] - m0, p[i], "o", ms=9, mfc="none", mec=ORANGE, mew=1.6)
    for i in acc:
        if lo <= t[i] <= hi:
            a1.plot(t[i] - m0, p[i], "o", ms=5, color=BLUE)
    for mk in marks[(marks >= lo) & (marks <= hi)]:
        a1.axvline(mk - m0, color=INK, lw=0.8, alpha=0.5)
        a2.axvline(mk - m0, color="white", lw=0.8, alpha=0.7)
    a1.plot([], [], "o", ms=9, mfc="none", mec=ORANGE, label="knock, old rule (fw 0.4.1)")
    a1.plot([], [], "o", ms=5, color=BLUE, label="knock, learned model (fw 0.6.1)")
    a1.plot([], [], color=INK, lw=0.8, alpha=0.5, label="user calibration mark (just after a double tap)")
    a1.legend(frameon=False, fontsize=8, loc="upper right", ncol=3)
    a1.set_ylabel("block peak (log)")
    a1.set_title("Marked double taps: the first knock is often soft, below the old threshold, but clear in the bands",
                 fontsize=10, color=INK, loc="left")
    a2.imshow(B[w].T, aspect="auto", origin="lower", extent=[tt[0], tt[-1], -0.5, 7.5], cmap="Blues_r" if False else "viridis")
    a2.set_yticks(range(8), ["b%d" % k for k in range(8)])
    a2.set_ylabel("band (low to high)")
    a2.set_xlabel("seconds from a mark")
    fig.tight_layout()
    save(fig, "tap_spectrogram.png")


if __name__ == "__main__" and len(sys.argv) == 1:
    os.makedirs(OUT, exist_ok=True)
    shutil.copy(os.path.join(HERE, "data", "bench_perf.png"), os.path.join(OUT, "postit_reader_comparison.png"))
    pipeline()
    samples()
    trials()
    spectrogram()


def hand_frames(clip=None):
    """The camera check on a real tap clip: what the watcher sees before, during and after the tap."""
    import types
    import cv2
    import detect
    import watch
    clips = sorted(glob.glob(os.path.join(HERE, "data", "fingers", "taps", "*-accepted")))
    clip = clip or clips[-1]
    files = sorted(glob.glob(os.path.join(clip, "*.jpg")))
    imgs = [cv2.imread(f) for f in files]
    ts = np.array([int(os.path.basename(f)[:-4]) / 1000 for f in files])
    det = detect.find(imgs[0])
    if not det:
        return None
    bg = cv2.GaussianBlur(imgs[0], (7, 7), 0)
    mem = det["corners"]
    over = np.array([watch.fg_over_note(im, bg, mem) for im in imgs])
    k_cov = int(np.argmax(over))
    k_after = len(imgs) - 1
    picks = [(0, "ready", "1. Note found and remembered"), (k_cov, "covering", "2. Hand over the note (tap tap)"),
             (k_after, "revealed", "3. Hand gone, same note: snap")]
    fig = plt.figure(figsize=(13, 5.6))
    gs = fig.add_gridspec(2, 3, height_ratios=[3, 1.1], hspace=0.12, wspace=0.04)
    for col, (k, state, title) in enumerate(picks):
        ncr = types.SimpleNamespace(mem=mem, info={"coverage": None, "same": 1.0, "moved": 0, "for": ts[k] - ts[0]})
        out = watch.annotate(imgs[k], det if k == 0 else None, ncr, state, bg)
        ax = fig.add_subplot(gs[0, col])
        ax.imshow(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))
        ax.set_title("%s\nhand over the note: %.0f%%" % (title, 100 * over[k]), fontsize=9.5, color=INK)
        ax.set_axis_off()
    ax = fig.add_subplot(gs[1, :])
    ax.plot(ts - ts[0], 100 * over, color=ORANGE, lw=1.8, marker="o", ms=3)
    ax.axhline(100 * 0.10, color=MUTED, ls="--", lw=1)
    ax.text(0.05, 11, "hand-shape evidence needs 10%", fontsize=8, color=MUTED, va="bottom")
    for k, _, _ in picks:
        ax.axvline(ts[k] - ts[0], color=GRID, lw=1)
    ax.set_ylabel("% of note\ncovered", fontsize=9)
    ax.set_xlabel("seconds into the saved clip (" + os.path.basename(clip) + ")", fontsize=9)
    ax.grid(axis="y", color=GRID, lw=0.6, alpha=0.6)
    fig.suptitle("Camera check on a real double tap: red = differs from the empty desk (hand), yellow dashed = remembered note",
                 fontsize=10.5, color=INK, x=0.5, y=0.97)
    save(fig, "tap_hand_view.png")
    return clip



def hand_gallery(n_each=3):
    """What the system saw and decided on real taps from trial 3 (run 20261208-010954): the frame at the tap (1.2 s
    before the decision), with the MediaPipe hand skeleton, the hand mask, the remembered note and the decision.
    Only clips whose first frame shows the note clear are used, so the empty-desk background is right."""
    import types
    import cv2
    import detect
    import watch
    hands = watch.Hands()
    root = os.path.join(HERE, "data", "fingers", "taps")
    picked = {"accepted": [], "rejected": []}
    for d in sorted(glob.glob(os.path.join(root, "20261208-01[01]*"))):
        dec = json.load(open(os.path.join(d, "decision.json")))
        if dec["result"] not in picked or len(picked[dec["result"]]) >= n_each or "no note" in dec["msg"]:
            continue
        files = sorted(glob.glob(os.path.join(d, "*.jpg")))
        imgs = [cv2.imread(f) for f in files]
        det = detect.find(imgs[0])
        if not det or hands.detect(imgs[0]):
            continue
        ts = np.array([int(os.path.basename(f)[:-4]) / 1000 for f in files])
        k = int(np.argmin(np.abs(ts - (dec["at"] - 1.2))))
        bg = cv2.GaussianBlur(imgs[0], (7, 7), 0)
        win = [i for i in range(len(imgs)) if -0.5 <= ts[i] - (dec["at"] - 1.2) <= 1.2] or [k]
        overs = {i: watch.fg_over_note(imgs[i], bg, det["corners"]) for i in win}
        k = max(win, key=lambda i: overs[i]) if dec["result"] == "accepted" else k
        picked[dec["result"]].append((d, dec, imgs[k], bg, det, overs.get(k, 0)))
    fig, axes = plt.subplots(2, n_each, figsize=(13, 7.4))
    for row, res in zip(axes, ("accepted", "rejected")):
        for ax, (d, dec, img, bg, det, over) in zip(row, picked[res]):
            pts = hands.detect(img)
            mem = det["corners"]
            finger = hands.finger_on(mem)
            ncr = types.SimpleNamespace(mem=mem, info={})
            out = watch.annotate(img, None, ncr, "covering" if res == "accepted" else "seen", bg, hands=pts, finger=finger)[30:]
            ax.imshow(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))
            ok = res == "accepted"
            ev = {"fingertip": "fingertip on the note", "hand shape": "hand shape over the note",
                  "hand": "hand on the note"}.get(dec.get("evidence"), "")
            why = ev if ok else "nothing on the note around the tap"
            ax.set_title(("SNAP: " if ok else "IGNORED: ") + why + "\nnote covered %.0f%% at the tap%s" % (
                100 * over, ", fingertip found" if finger else ""), fontsize=9, color=GREEN if ok else ORANGE)
        for ax in row:
            ax.set_axis_off()
    fig.suptitle("Trial 3: the camera's verdict on double taps the mic heard. Top: real taps on the note. "
                 "Bottom: desk knocks and typing.\nred = differs from the empty desk (hand), yellow dashed = remembered note. "
                 "MediaPipe found no hand skeleton in these top-down frames, hence the coverage check", fontsize=10.5, color=INK)
    fig.tight_layout()
    save(fig, "tap_hand_gallery.png")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "hand":
        hand_frames(sys.argv[2] if len(sys.argv) > 2 else None)
    elif len(sys.argv) > 1 and sys.argv[1] == "gallery":
        hand_gallery()
    elif len(sys.argv) == 1:
        hand_frames()
        hand_gallery()
