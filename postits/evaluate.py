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
from common import DATA, LABELS, RESULTS, action_of, sections, cer, latest_by, norm, read_jsonl, wer  # noqa: E402


def plan(items, default_due=None):
    """What the desk system would do with a note: the tasks and events it would add, each (kind, text, date)."""
    out = []
    for it in items:
        act = action_of(it)
        if act in ("task", "event") and not it.get("done"):
            out.append((act, norm(it.get("text", "")), it.get("due_iso") or default_due))
    return out


def plan_f1(pred, truth):
    """Precision/recall of the actions the system would take. A predicted entry counts when its kind and date match a
    true one and its text is within 25 % character error (a misread letter still adds the right task)."""
    left, hit = list(truth), 0
    for k, t, d in pred:
        for j, (k2, t2, d2) in enumerate(left):
            if k == k2 and d == d2 and cer(t, t2) <= 0.25:
                hit += 1
                del left[j]
                break
    if not pred and not truth:
        return 1.0, 1.0, 1.0
    p = hit / len(pred) if pred else 0.0
    r = hit / len(truth) if truth else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def _strip_arrow(t):
    import re
    return re.sub(r"^\s*(->|↳|L>|>|-)\s*", "", t or "")


def level_acc(pred_items, lab_items):
    """For labelled notes with sub-items: share of labelled items the reader gave the right nesting level."""
    if not any(it.get("level") for it in lab_items):
        return None
    hits = tot = 0
    for it in lab_items:
        if it.get("kind") == "divider" or not it.get("text"):
            continue
        tot += 1
        best = min(((cer(_strip_arrow(p.get("text")), _strip_arrow(it["text"])), p) for p in pred_items
                    if p.get("kind") != "divider"), default=(1, None), key=lambda x: x[0])
        hits += best[0] <= 0.35 and int(best[1].get("level") or 0) == int(it.get("level") or 0)
    return hits / max(1, tot)


def section_acc(pred_items, lab_items):
    """For labelled notes with dividers: share of labelled items the reader put in the same section (matched by text)."""
    if not any(it.get("kind") == "divider" for it in lab_items):
        return None
    ps, ls = sections(pred_items), sections(lab_items)
    hits = tot = 0
    for it, s in zip(lab_items, ls):
        if it.get("kind") == "divider" or not it.get("text"):
            continue
        tot += 1
        best = min(((cer(p.get("text", ""), it["text"]), q) for p, q in zip(pred_items, ps) if p.get("kind") != "divider"),
                   default=(1, None))
        hits += best[0] <= 0.35 and best[1] == s
    return hits / max(1, tot)


def score(pred, lab):
    if not lab.get("transcription", "").strip() and not lab.get("items"):
        # nothing on the note (or no note): the only question is whether the reader invented something
        made_up = bool(pred.get("transcription", "").strip() or pred.get("items"))
        return {"invented": float(made_up), "plan_f1": 0.0 if any(action_of(i) in ("task", "event") for i in pred.get("items", [])) else 1.0}
    return _score(pred, lab)


def _score(pred, lab):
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
        **meaning_scores(pred, lab, pairs),
    }


def meaning_scores(pred, lab, pairs):
    """Interpretation, separate from reading: did it work out what the note means for the system?"""
    m = lab.get("meaning") or {}
    pp, pr, f1 = plan_f1(plan(pred.get("items", []), pred.get("for_date")), plan(lab.get("items", []), m.get("for_date")))
    out = {
        "due_acc": sum((a.get("due_iso") or None) == (b.get("due_iso") or m.get("for_date") if b.get("kind") != "heading" else None)
                       for a, b in pairs if b.get("kind") != "heading") / max(1, sum(b.get("kind") != "heading" for _, b in pairs)),
        "action_acc": sum(action_of(a) == action_of(b) for a, b in pairs) / max(1, len(pairs)),
        "plan_p": pp, "plan_r": pr, "plan_f1": f1,
    }
    la = level_acc(pred.get("items", []), lab.get("items", []))
    if la is not None:
        out["level_acc"] = la
    sa = section_acc(pred.get("items", []), lab.get("items", []))
    if sa is not None:
        out["section_acc"] = sa
    if m.get("purpose"):
        out["purpose_ok"] = float(pred.get("purpose") == m["purpose"])
    if "for_date" in m:
        out["for_date_ok"] = float((pred.get("for_date") or None) == (m.get("for_date") or None))
    return out


def main():
    labels = {k: v for k, v in latest_by(read_jsonl(LABELS), lambda r: r["file"]).items() if not v.get("not_postit") and not v.get("dup_of")}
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
        w = csv.DictWriter(fh, fieldnames=sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k) if k in rows[0] else 99), restval="")
        w.writeheader()
        w.writerows(rows)
    keys = ["cer", "wer", "exact_lines", "kind_acc", "done_acc", "due_acc", "action_acc", "plan_f1"]
    print("%-9s %4s  " % ("arm", "n") + "  ".join("%14s" % k for k in keys))
    for arm in ("baseline", "personal"):
        rs = [r for r in rows if r["arm"] == arm]
        if rs:
            print("%-9s %4d  " % (arm, len(rs)) + "  ".join(("%14.3f" % statistics.mean(r[k] for r in rs if k in r)) if any(k in r for r in rs) else "%14s" % "-" for k in keys))
    both = {r["file"] for r in rows if r["arm"] == "baseline" and "cer" in r} & {r["file"] for r in rows if r["arm"] == "personal" and "cer" in r}
    if both:
        d = [next(r["cer"] for r in rows if r["file"] == f and r["arm"] == "personal") -
             next(r["cer"] for r in rows if r["file"] == f and r["arm"] == "baseline") for f in both]
        print("paired on %d photos: personal - baseline CER = %+.3f mean, better on %d, worse on %d" % (
            len(d), statistics.mean(d), sum(x < 0 for x in d), sum(x > 0 for x in d)))
    print("rows:", out)


if __name__ == "__main__":
    main()
