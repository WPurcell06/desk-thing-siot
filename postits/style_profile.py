# /// script
# requires-python = ">=3.10"
# dependencies = ["pydantic>=2"]
# ///
"""Learn how the writer (Will) writes from the labelled post-its: a handwriting/style profile the extractor puts in its prompt.

v1 is in-context learning, not training: from every labelled note (labels.jsonl) and the baseline model's reading of
the same photo (results.jsonl, arm "baseline") it collects
  - misreads: words the baseline got wrong and what they really were (e.g. 'lob' -> 'lab'), with counts
  - vocabulary: words and abbreviations Will actually uses, most frequent first (module codes, names, 'w/', 'tmrw')
  - structure: how notes are laid out (headings, ticks, dash lists, dates, project tags), as counts
  - examples: a few true transcriptions with their item breakdown
That is enough for a personalised prompt; once ~200 lines are labelled the same labels can fine-tune a
handwriting model (e.g. TrOCR on line crops), see README.

    uv run postits/style_profile.py            # writes postits/data/profile.json and prints a summary
"""
import collections
import difflib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import LABELS, PROFILE, RESULTS, latest_by, norm, read_jsonl  # noqa: E402

WORD = re.compile(r"[\w/'&+.-]+")


def words(s):
    return WORD.findall(norm(s))


def build(labels, results, exclude=None, n_examples=4):
    """Profile from labels (dicts with file, transcription, items) and baseline results. exclude: file held out."""
    labels = list(latest_by(labels, lambda l: l.get("file")).values())        # a relabelled note counts once
    labels = [l for l in labels if l.get("file") != exclude and not l.get("not_postit") and not l.get("dup_of")
              and l.get("transcription", "").strip()]
    base = latest_by([r for r in results if r.get("arm") == "baseline" and r.get("ok")], lambda r: r["file"])
    misreads, vocab = collections.Counter(), collections.Counter()
    struct = collections.Counter()
    projects = collections.Counter()
    for l in labels:
        tw = words(l["transcription"])
        vocab.update(tw)
        r = base.get(l["file"])
        if r:
            pw = words(r["out"].get("transcription", ""))
            sm = difflib.SequenceMatcher(a=pw, b=tw, autojunk=False)
            for op, i1, i2, j1, j2 in sm.get_opcodes():
                if op == "replace" and (i2 - i1) <= 3 and (j2 - j1) <= 3:
                    misreads[(" ".join(pw[i1:i2]), " ".join(tw[j1:j2]))] += 1
        items = l.get("items") or []
        struct["notes"] += 1
        struct["items"] += len(items)
        for it in items:
            struct["kind:" + it.get("kind", "todo")] += 1
            struct["done"] += bool(it.get("done"))
            struct["with_due"] += bool(it.get("due"))
            struct["with_project"] += bool(it.get("project"))
            if it.get("project"):
                projects[it["project"]] += 1
        for line in l["transcription"].splitlines():
            s = line.strip()
            if s[:1] in "-•*>":
                struct["line_starts_dash"] += 1
            if re.match(r"^\d+[.)]", s):
                struct["line_numbered"] += 1
            if re.match(r"^(\[.?\]|☐|☑|✓|✔|□)", s):
                struct["line_checkbox"] += 1
    stop = {"the", "a", "to", "and", "of", "for", "on", "in", "at", "is", "it", "-"}
    examples = sorted(labels, key=lambda l: l.get("labelled_at", ""), reverse=True)[:n_examples]
    return {
        "n_labels": len(labels),
        "misreads": [[a, b, n] for (a, b), n in misreads.most_common(40)],
        "vocab": [w for w, n in vocab.most_common(200) if w not in stop and n >= 1][:120],
        "projects": [p for p, _ in projects.most_common(20)],
        "structure": dict(struct),
        "examples": [{"transcription": e["transcription"], "items": e.get("items", [])} for e in examples],
    }


def as_prompt(p):
    """The profile as prompt text, or '' when there is nothing learned yet."""
    if not p or not p.get("n_labels"):
        return ""
    s = p["structure"]
    n = max(1, s.get("items", 0))
    parts = ["What we know about this writer, learned from %d of their notes that they corrected themselves:" % p["n_labels"]]
    if p["misreads"]:
        parts.append("Words a reader has misread in this handwriting before (read -> actually written): " +
                     "; ".join("'%s' -> '%s'" % (a, b) for a, b, _ in p["misreads"][:25]))
    if p["vocab"]:
        parts.append("Words and abbreviations they often write (prefer these when a word is ambiguous): " + ", ".join(p["vocab"][:80]))
    if p["projects"]:
        parts.append("Projects/modules their items belong to: " + ", ".join(p["projects"]))
    parts.append("Their structure: %d items over %d notes; %.0f%% to-dos, %.0f%% headings; %.0f%% of items carry a due date, "
                 "%.0f%% a project; %d lines start with a dash, %d with a checkbox, %d are numbered." % (
                     s.get("items", 0), s.get("notes", 0), 100 * s.get("kind:todo", 0) / n, 100 * s.get("kind:heading", 0) / n,
                     100 * s.get("with_due", 0) / n, 100 * s.get("with_project", 0) / n,
                     s.get("line_starts_dash", 0), s.get("line_checkbox", 0), s.get("line_numbered", 0)))
    for i, e in enumerate(p["examples"], 1):
        parts.append("Example %d, their own transcription:\n%s\nHow they split it into items: %s" % (
            i, e["transcription"], json.dumps(e["items"], ensure_ascii=False)))
    parts.append("Use this only to resolve what the handwriting leaves ambiguous; always transcribe what is actually written. "
                 "The examples are other notes, not this one: never copy their words. If this photo shows no note, or a "
                 "blank one, the answer is empty whatever the profile says.")
    return "\n\n".join(parts)


def main():
    p = build(read_jsonl(LABELS), read_jsonl(RESULTS))
    os.makedirs(os.path.dirname(PROFILE), exist_ok=True)
    with open(PROFILE, "w") as fh:
        json.dump(p, fh, indent=1, ensure_ascii=False)
    print("labels: %d   misreads learned: %d   vocab: %d   projects: %s" % (
        p["n_labels"], len(p["misreads"]), len(p["vocab"]), ", ".join(p["projects"]) or "-"))
    for a, b, n in p["misreads"][:10]:
        print("  %-20s -> %-20s x%d" % (a, b, n))
    print("written", PROFILE)


if __name__ == "__main__":
    main()
