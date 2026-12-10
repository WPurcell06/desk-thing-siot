# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26", "matplotlib>=3.8", "pydantic>=2"]
# ///
"""Compare post-it readers on a fixed list of held-out notes, with bootstrap CIs and paired differences.

    uv run eval/postits/compare.py                                   # all usable labelled notes (dry run)
    uv run eval/postits/compare.py --notes eval/postits/heldout_r2.txt --out eval/postits/r2
    uv run eval/postits/compare.py --readers ollama:qwen2.5vl:7b,ft:r2 --best ft:r2

Readings come from what has already been run (nothing is called here):
  postits/data/bench.jsonl   bench.py readers (prompt p3), e.g. claude:claude-sonnet-5-5@low+ctx
  postits/data/ft/eval.jsonl finetune.py eval readers, named ft:<run> (the round-2 LoRA slot is ft:r2)
The latest reading per (note, reader) wins. A note a reader failed on (or never read) counts as CER = WER = 1 and
item F1 = 0, so readers are compared on the same notes; field accuracies skip it. Labels: postits/data/labels.jsonl,
usable ones only (not "not a post-it", not a duplicate photo).

Metrics per note:
  cer, wer            postits/evaluate.score (case/spacing normalised)
  item_f1             items matched one-to-one by text (CER <= 0.35, dividers ignored); F1 = 2 * matched / (pred + true)
  date_acc            over matched items that are not headings: due_iso equal (the label's for_date fills a missing one,
                      as evaluate.py does)
  done_acc            over matched items: done flag equal
  priority_acc        over matched items: priority equal (None == None counts)
Mean over notes, 95% CI from 10,000 bootstrap resamples of notes. Paired: for each reader, the per-note difference to
the best reader (lowest mean CER unless --best), resampled over the notes both have, with a 95% CI and the share of
resamples where the difference favours the best reader.
Writes <out>/results.json, <out>/forest.png and <out>/per_note.csv.
"""
import argparse
import csv
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(BENCH, "postits"))
import evaluate  # noqa: E402
from common import DATA, LABELS, PROMPT_VERSION, cer, latest_by, norm, read_jsonl, usable  # noqa: E402

DEFAULT_READERS = ["ollama:qwen2.5vl:7b", "ollama:qwen2.5vl:7b+ctx", "claude:claude-sonnet-5-5@low",
                   "claude:claude-sonnet-5-5@low+ctx", "claude:claude-haiku-5-5@low+ctx", "ft:r2"]
METRICS = ["cer", "wer", "item_f1", "date_acc", "done_acc", "priority_acc"]
LOWER_BETTER = {"cer", "wer"}
NBOOT = 10_000
MATCH_CER = 0.35


def note_id(s):
    s = os.path.basename(s.strip())
    if not s:
        return None
    if not s.startswith("snap-"):
        s = "snap-" + s
    if not s.endswith(".jpg"):
        s = s if s.endswith("-postit") else s + "-postit"
        s += ".jpg"
    return s


def match_items(pred, true):
    """Greedy one-to-one match by text CER (best pairs first). Returns [(pred_item, true_item)]."""
    P = [p for p in pred if p.get("kind") != "divider" and (p.get("text") or "").strip()]
    T = [t for t in true if t.get("kind") != "divider" and (t.get("text") or "").strip()]
    cands = sorted((cer(p["text"], t["text"]), i, j) for i, p in enumerate(P) for j, t in enumerate(T))
    ui, uj, out = set(), set(), []
    for c, i, j in cands:
        if c > MATCH_CER:
            break
        if i in ui or j in uj:
            continue
        ui.add(i)
        uj.add(j)
        out.append((P[i], T[j]))
    return out, len(P), len(T)


def score_note(pred, lab):
    if pred is None:
        return {"cer": 1.0, "wer": 1.0, "item_f1": 0.0}
    base = evaluate.score(pred, lab)
    pairs, np_, nt = match_items(pred.get("items", []), lab.get("items", []))
    m = lab.get("meaning") or {}
    out = {"cer": base.get("cer", np.nan), "wer": base.get("wer", np.nan),
           "item_f1": (2 * len(pairs) / (np_ + nt)) if (np_ + nt) else 1.0}
    dated = [(a, b) for a, b in pairs if b.get("kind") != "heading"]
    if dated:
        out["date_acc"] = float(np.mean([(a.get("due_iso") or None) == (b.get("due_iso") or m.get("for_date") or None)
                                         for a, b in dated]))
    if pairs:
        out["done_acc"] = float(np.mean([bool(a.get("done")) == bool(b.get("done")) for a, b in pairs]))
        out["priority_acc"] = float(np.mean([(a.get("priority") or None) == (b.get("priority") or None) for a, b in pairs]))
    return out


def load_readings():
    rows = [r for r in read_jsonl(os.path.join(DATA, "bench.jsonl")) if r.get("prompt") == PROMPT_VERSION]
    rows += read_jsonl(os.path.join(DATA, "ft", "eval.jsonl"))
    return latest_by(rows, lambda r: (r["file"], r["reader"]))


def boot_mean(vals, idx):
    """vals: (n,) with NaN for undefined; idx: (B, n) resample indices -> mean, CI."""
    v = vals[idx]
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        bm = np.nanmean(v, axis=1)
    bm = bm[~np.isnan(bm)]
    if not len(bm):
        return None, None
    return [float(np.percentile(bm, 2.5)), float(np.percentile(bm, 97.5))], bm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes", help="file with one note ID per line (snap file name or YYYYMMDD-HHMMSS); default: all usable labels")
    ap.add_argument("--readers", default=",".join(DEFAULT_READERS))
    ap.add_argument("--best", help="reference reader for paired differences (default: lowest mean CER)")
    ap.add_argument("--out", default=os.path.join(HERE, "dryrun"))
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    labels = {k: v for k, v in latest_by(read_jsonl(LABELS), lambda r: r["file"]).items() if usable(v)}
    if a.notes:
        ids = [note_id(l) for l in open(a.notes) if l.strip() and not l.startswith("#")]
        ids = [i for i in ids if i]
        missing = [i for i in ids if i not in labels]
        if missing:
            print("not labelled (or not usable), left out:", ", ".join(missing))
        notes = [i for i in ids if i in labels]
    else:
        notes = sorted(labels)
    if not notes:
        sys.exit("no labelled notes to score")
    readers = [r.strip() for r in a.readers.split(",") if r.strip()]
    readings = load_readings()

    per, coverage = {}, {}
    for rd in readers:
        got = [readings.get((f, rd)) for f in notes]
        ok = [g for g in got if g and g.get("ok")]
        coverage[rd] = {"read_ok": len(ok), "failed": sum(1 for g in got if g and not g.get("ok")),
                        "missing": sum(1 for g in got if not g)}
        if not ok:
            continue
        per[rd] = [score_note(g["out"] if g and g.get("ok") else None, labels[f]) for g, f in zip(got, notes)]
    if not per:
        sys.exit("no reader has readings on these notes")

    n = len(notes)
    rng = np.random.default_rng(a.seed)
    idx = rng.integers(0, n, size=(NBOOT, n))
    arr = {rd: {m: np.array([s.get(m, np.nan) for s in sc], float) for m in METRICS} for rd, sc in per.items()}
    summary = {}
    for rd in per:
        summary[rd] = {"coverage": coverage[rd]}
        for m in METRICS:
            v = arr[rd][m]
            ci, _ = boot_mean(v, idx)
            summary[rd][m] = {"mean": float(np.nanmean(v)) if (~np.isnan(v)).any() else None, "ci95": ci,
                              "n_notes": int((~np.isnan(v)).sum())}
    best = a.best or min(per, key=lambda r: summary[r]["cer"]["mean"])
    paired = {}
    for rd in per:
        if rd == best:
            continue
        paired[rd] = {}
        for m in METRICS:
            d = arr[rd][m] - arr[best][m]                       # reader - best; NaN where either undefined
            ci, bm = boot_mean(d, idx)
            if ci is None:
                continue
            worse = (bm > 0) if m in LOWER_BETTER else (bm < 0)
            paired[rd][m] = {"diff_mean": float(np.nanmean(d)), "ci95": ci, "n_notes": int((~np.isnan(d)).sum()),
                             "p_best_better": float(worse.mean())}
    os.makedirs(a.out, exist_ok=True)
    res = {"notes": notes, "n_notes": n, "readers": readers, "best": best, "nboot": NBOOT,
           "not_scored": [r for r in readers if r not in per], "summary": summary, "paired_vs_best": paired,
           "method": "item match: greedy one-to-one, text CER <= %.2f; failed/missing reading = CER/WER 1, item F1 0" % MATCH_CER}
    with open(os.path.join(a.out, "results.json"), "w") as fh:
        json.dump(res, fh, indent=1)
    with open(os.path.join(a.out, "per_note.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["note", "reader"] + METRICS)
        for rd, sc in per.items():
            for f, s in zip(notes, sc):
                w.writerow([f, rd] + ["" if np.isnan(s.get(m, np.nan)) else round(s[m], 4) for m in METRICS])

    # ---- table
    print("%d notes, best (reference) = %s, %d bootstrap resamples" % (n, best, NBOOT))
    print("%-34s %6s " % ("reader", "ok") + " ".join("%20s" % m for m in METRICS))
    for rd in per:
        s = summary[rd]
        print("%-34s %6s " % (rd[:34], "%d/%d" % (s["coverage"]["read_ok"], n)) + " ".join(
            ("%6.3f [%5.3f,%5.3f]" % (s[m]["mean"], *s[m]["ci95"])) if s[m]["ci95"] else "%20s" % "-" for m in METRICS))
    print("paired vs %s (reader - best):" % best)
    for rd, d in paired.items():
        print("  %-32s " % rd[:32] + " ".join(("%+6.3f [%+.3f,%+.3f]" % (d[m]["diff_mean"], *d[m]["ci95"])) if m in d else "%22s" % "-" for m in METRICS))
    if res["not_scored"]:
        print("no readings yet:", ", ".join(res["not_scored"]))

    # ---- forest plot
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rds = list(per)
    colors = {rd: ("#257de0" if "sonnet" in rd else "#f47230" if "haiku" in rd else "#00b894" if "qwen" in rd else "#8e44ad") for rd in rds}
    fig, axes = plt.subplots(2, len(METRICS), figsize=(3.1 * len(METRICS), 6.6), dpi=150, sharey="row")
    for c, m in enumerate(METRICS):
        a1, a2 = axes[0, c], axes[1, c]
        for r, rd in enumerate(rds):
            s = summary[rd][m]
            if s["ci95"]:
                a1.errorbar(s["mean"], r, xerr=[[s["mean"] - s["ci95"][0]], [s["ci95"][1] - s["mean"]]], fmt="o",
                            color=colors[rd], ms=5, capsize=3, mfc="white" if rd.endswith("+ctx") else colors[rd])
            if rd in paired and m in paired[rd]:
                d = paired[rd][m]
                a2.errorbar(d["diff_mean"], r, xerr=[[d["diff_mean"] - d["ci95"][0]], [d["ci95"][1] - d["diff_mean"]]],
                            fmt="s", color=colors[rd], ms=4, capsize=3)
        a2.axvline(0, color="#999", lw=0.8)
        a1.set_title(m + (" (lower better)" if m in LOWER_BETTER else ""), fontsize=9)
        a2.set_title("Δ vs best", fontsize=9)
        for ax in (a1, a2):
            ax.tick_params(labelsize=7)
            ax.grid(axis="x", alpha=0.3)
    for ax in axes[:, 0]:
        ax.set_yticks(range(len(rds)))
        ax.set_yticklabels([rd.replace("claude:claude-", "").replace("ollama:", "") for rd in rds], fontsize=7)
        ax.invert_yaxis()
    fig.suptitle("Post-it readers on %d held-out notes (mean, 95%% bootstrap CI; bottom: reader − %s)" % (
        n, best.replace("claude:claude-", "")), fontsize=10)
    fig.tight_layout()
    fig.savefig(os.path.join(a.out, "forest.png"))
    print("wrote", os.path.relpath(a.out, BENCH) + "/{results.json,per_note.csv,forest.png}")


if __name__ == "__main__":
    main()
