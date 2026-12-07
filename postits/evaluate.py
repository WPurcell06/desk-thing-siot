# /// script
# requires-python = ">=3.10"
# dependencies = ["pydantic>=2"]
# ///
"""Score the model's readings against your labels, per arm (baseline vs personal).

Metrics, on labelled photos only (not_postit ones skipped):
  CER / WER       character / word error rate of the transcription (case and spacing normalised)
  exact lines     share of labelled lines the model read exactly
  items           item count error, and for items matched in order: kind and done-state accuracy
Writes postits/data/eval.csv (one row per photo and arm) and prints the means.

    uv run postits/evaluate.py
"""
import csv
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, LABELS, RESULTS, cer, latest_by, norm, read_jsonl, wer  # noqa: E402


def score(pred, lab):
    t_lines = [norm(x) for x in lab["transcription"].splitlines() if x.strip()]
    p_lines = set(norm(x) for x in pred["transcription"].splitlines() if x.strip())
    pi, ti = pred.get("items", []), lab.get("items", [])
    pairs = list(zip(pi, ti))
    return {
        "cer": cer(pred["transcription"], lab["transcription"]),
        "wer": wer(pred["transcription"], lab["transcription"]),
        "exact_lines": sum(1 for l in t_lines if l in p_lines) / max(1, len(t_lines)),
        "item_count_err": abs(len(pi) - len(ti)),
        "kind_acc": sum(a.get("kind") == b.get("kind") for a, b in pairs) / max(1, len(pairs)),
        "done_acc": sum(bool(a.get("done")) == bool(b.get("done")) for a, b in pairs) / max(1, len(pairs)),
    }


def main():
    labels = {k: v for k, v in latest_by(read_jsonl(LABELS), lambda r: r["file"]).items() if not v.get("not_postit")}
    res = latest_by([r for r in read_jsonl(RESULTS) if r.get("ok")], lambda r: (r["file"], r["arm"]))
    rows = []
    for (f, arm), r in sorted(res.items()):
        if f in labels:
            rows.append(dict(file=f, arm=arm, profile_labels=r.get("profile_labels", 0), **score(r["out"], labels[f])))
    if not rows:
        print("Nothing to score: label some photos (label.py) and run extract.py on them.")
        return
    os.makedirs(DATA, exist_ok=True)
    out = os.path.join(DATA, "eval.csv")
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    keys = ["cer", "wer", "exact_lines", "item_count_err", "kind_acc", "done_acc"]
    print("%-9s %4s  " % ("arm", "n") + "  ".join("%14s" % k for k in keys))
    for arm in ("baseline", "personal"):
        rs = [r for r in rows if r["arm"] == arm]
        if rs:
            print("%-9s %4d  " % (arm, len(rs)) + "  ".join("%14.3f" % statistics.mean(r[k] for r in rs) for k in keys))
    both = {r["file"] for r in rows if r["arm"] == "baseline"} & {r["file"] for r in rows if r["arm"] == "personal"}
    if both:
        d = [next(r["cer"] for r in rows if r["file"] == f and r["arm"] == "personal") -
             next(r["cer"] for r in rows if r["file"] == f and r["arm"] == "baseline") for f in both]
        print("paired on %d photos: personal - baseline CER = %+.3f mean, better on %d, worse on %d" % (
            len(d), statistics.mean(d), sum(x < 0 for x in d), sum(x > 0 for x in d)))
    print("rows:", out)


if __name__ == "__main__":
    main()
