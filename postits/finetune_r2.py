# /// script
# requires-python = ">=3.10"
# dependencies = ["mlx-vlm>=0.8.4", "pydantic>=2", "opencv-python-headless>=4.9", "numpy>=1.26", "anthropic>=2.18"]
# ///
"""Round-2 LoRA fine-tune of Qwen2.5-VL 7B (4-bit, MLX) on the labelled post-its (E10 round 2, DECISIONS.md:62).

Fixes from round 1: the full p3 prompt (extract.SYSTEM + context.md + the same capture-time text) is the instruction,
targets are complete (every item field, falsy ones included), ~100 steps, and a validation split picks the checkpoint
(early stopping on validation loss). The held-out test notes are drawn once, written to eval/postits/heldout_r2.txt,
and never exported: export and train both refuse to run if a held-out note (or a duplicate photo of one) is in the
training or validation data.

    uv run postits/finetune_r2.py split  [--n-holdout 10] [--seed 0]   # stratified by note purpose -> heldout_r2.txt
    uv run postits/finetune_r2.py export [--aug 8] [--n-valid 3]       # data/ft_r2/{train,valid}.jsonl
    uv run postits/finetune_r2.py train  [--iters 100] [--patience 3]  # checkpoints every 10 steps, best -> adapters.safetensors
    uv run postits/finetune_r2.py eval                                 # held-out notes -> data/ft/eval.jsonl as ft:r2
    uv run eval/postits/compare.py --notes eval/postits/heldout_r2.txt --out eval/postits/r2

Smoke test on few notes without touching the real split: add --tag smoke (files get a -smoke suffix, run ft:r2-smoke).
Once `train` has run on a split, its held-out file is locked (data/ft_r2/LOCK): `split` will not redraw it without
--force, so the test set cannot drift after the model has seen the rest.
"""
import argparse
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import evaluate  # noqa: E402
import extract  # noqa: E402
import finetune as r1  # noqa: E402  (augment, resize, lenient, BASE, SIDE)
from common import DATA, DEFAULT_SNAPS, LABELS, append_jsonl, find_snaps, latest_by, read_jsonl  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, ".."))
EVAL_DIR = os.path.join(REPO, "eval", "postits")
ITEM_FIELDS = ("text", "level", "kind", "done", "due", "due_iso", "project", "priority", "action")


def paths(tag):
    sfx = "-" + tag if tag else ""
    ft = os.path.join(DATA, "ft_r2" + sfx)
    return {"ft": ft, "held": os.path.join(EVAL_DIR, "heldout_r2%s.txt" % sfx), "lock": os.path.join(ft, "LOCK"),
            "run": os.path.join(ft, "run"), "reader": "ft:r2" + sfx}


def load():
    labels = latest_by(read_jsonl(LABELS), lambda r: r["file"])
    photos = {os.path.basename(p): (p, s) for p, s in find_snaps(DEFAULT_SNAPS, "postit")}
    return labels, photos


def root_of(f, labels):
    d = labels[f].get("dup_of")
    if not d:
        return f
    return d if d.endswith(".jpg") else next((k for k in labels if d in k), d)


def groups(labels, photos):
    """{root note: [photo files]} for usable notes with a photo (not_postit ones excluded)."""
    g = defaultdict(list)
    for f, lab in labels.items():
        if lab.get("not_postit") or f not in photos:
            continue
        g[root_of(f, labels)].append(f)
    return {k: sorted(v) for k, v in g.items() if k in labels and not labels[k].get("not_postit")}


def read_held(p):
    if not os.path.exists(p):
        return None
    return [l.strip() for l in open(p) if l.strip() and not l.startswith("#")]


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


# ---------------------------------------------------------------- prompt and target
def instruction(path, side):
    """The p3 user text the readers get (context + capture time), plus the output fields this target uses."""
    when = side.get("iso") or datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat()
    text = "Photo (cropped and straightened to the note) taken %s (capture date, for resolving relative dates). " \
           "Transcribe the post-it." % when
    if extract.CONTEXT:
        text = extract.CONTEXT + "\n\n" + text
    return extract.SYSTEM + "\n\n" + text + "\n\nAnswer with one JSON object: is_postit, transcription, items (every " \
        "field: " + ", ".join(ITEM_FIELDS) + "), purpose, for_date."


def target(label):
    """Complete target: every item field, falsy values kept (round 1 dropped level 0 / done false / nulls)."""
    items = []
    for it in label.get("items", []):
        kind = it.get("kind") or "todo"
        items.append({"text": it.get("text", ""), "level": int(it.get("level") or 0), "kind": kind,
                      "done": bool(it.get("done")), "due": it.get("due"), "due_iso": it.get("due_iso"),
                      "project": it.get("project"), "priority": it.get("priority"),
                      "action": it.get("action") or {"todo": "task", "note": "info"}.get(kind, "ignore")})
    m = label.get("meaning") or {}
    return json.dumps({"is_postit": not label.get("not_postit"), "transcription": label.get("transcription", ""),
                       "items": items, "purpose": m.get("purpose") or "other", "for_date": m.get("for_date")},
                      ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------- split
def split(a):
    P = paths(a.tag)
    if os.path.exists(P["lock"]) and not a.force:
        sys.exit("%s exists: a model has been trained against %s. Use --force only for a new experiment." % (P["lock"], P["held"]))
    labels, photos = load()
    g = groups(labels, photos)
    strata = defaultdict(list)
    for root in sorted(g):
        day = root[5:13]                                      # capture day: snap-YYYYMMDD-...
        strata["%s/%s" % (day, (labels[root].get("meaning") or {}).get("purpose") or "other")].append(root)
    n = min(a.n_holdout, len(g) - 2)
    total = len(g)
    # proportional allocation (largest remainder), at least one from every stratum with >= 2 notes
    quota = {k: n * len(v) / total for k, v in strata.items()}
    alloc = {k: int(q) for k, q in quota.items()}
    for k, v in strata.items():
        if len(v) >= 2 and alloc[k] == 0:
            alloc[k] = 1
    while sum(alloc.values()) < n:
        k = max((k for k in strata if alloc[k] < len(strata[k]) - (1 if len(strata[k]) >= 2 else 0)),
                key=lambda k: quota[k] - alloc[k])
        alloc[k] += 1
    while sum(alloc.values()) > n:
        k = max(strata, key=lambda k: alloc[k] - quota[k])
        alloc[k] -= 1
    rng = random.Random(a.seed)
    held = []
    for k in sorted(strata):
        held += rng.sample(strata[k], alloc[k])
    os.makedirs(EVAL_DIR, exist_ok=True)
    with open(P["held"], "w") as fh:
        fh.write("# round-2 held-out test notes: never exported for training. %d of %d notes, stratified by day/purpose %s, seed %d, %s\n" % (
            len(held), total, json.dumps({k: [alloc[k], len(v)] for k, v in sorted(strata.items())}), a.seed,
            datetime.now(timezone.utc).isoformat(timespec="seconds")))
        fh.writelines(f + "\n" for f in sorted(held))
    print("held out %d of %d notes -> %s" % (len(held), total, os.path.relpath(P["held"], REPO)))
    for k in sorted(strata):
        print("  %-10s %d of %d" % (k, alloc[k], len(strata[k])))


def guard(held, rows, labels):
    """Refuse if any training/validation image comes from a held-out note."""
    bad = set()
    for r in rows:
        f = os.path.basename(r["images"][0]).rsplit("_", 1)[0] + ".jpg"
        if f in held or (f in labels and root_of(f, labels) in held):
            bad.add(f)
    if bad:
        sys.exit("REFUSING: held-out notes in the training data: " + ", ".join(sorted(bad)))


# ---------------------------------------------------------------- export
def export(a):
    P = paths(a.tag)
    held = read_held(P["held"])
    if held is None:
        sys.exit("no held-out file %s: run `split` first" % P["held"])
    held = set(held)
    labels, photos = load()
    g = groups(labels, photos)
    pool = sorted(r for r in g if r not in held)
    if len(pool) < a.n_valid + 2:
        sys.exit("only %d training notes outside the held-out set: need more labels" % len(pool))
    rng = random.Random(a.seed)
    valid = set(rng.sample(pool, a.n_valid))
    nrng = np.random.default_rng(a.seed)
    if os.path.exists(P["ft"]) and os.path.exists(os.path.join(P["ft"], "img")):
        shutil.rmtree(os.path.join(P["ft"], "img"))
    os.makedirs(os.path.join(P["ft"], "img"), exist_ok=True)
    rows = {"train": [], "valid": []}
    for root in pool:
        sp = "valid" if root in valid else "train"
        for f in g[root]:                                     # duplicate photos go with their note
            path, side = photos[f]
            crop, _ = extract.crop_note(path, side)
            img = r1.resize(cv2.imread(crop or path))
            n = 1 if sp == "valid" else 1 + a.aug
            for k in range(n):
                im = img if k == 0 else r1.augment(img, nrng)
                name = "%s_%d.jpg" % (f[:-4], k)
                cv2.imwrite(os.path.join(P["ft"], "img", name), im)
                rows[sp].append({"images": ["img/" + name], "messages": [
                    {"role": "user", "content": instruction(path, side)},
                    {"role": "assistant", "content": target(labels[root])}]})
    guard(held, rows["train"] + rows["valid"], labels)
    rng.shuffle(rows["train"])
    for k, v in rows.items():
        with open(os.path.join(P["ft"], k + ".jsonl"), "w") as fh:
            fh.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in v)
    meta = {"held_sha256": sha(P["held"]), "train_notes": sorted(set(pool) - valid), "valid_notes": sorted(valid),
            "aug": a.aug, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    json.dump(meta, open(os.path.join(P["ft"], "export.json"), "w"), indent=1)
    print("train: %d notes -> %d images; valid: %d notes; held out (not exported): %d" % (
        len(meta["train_notes"]), len(rows["train"]), len(valid), len(held)))


# ---------------------------------------------------------------- train
def train(a):
    P = paths(a.tag)
    held = read_held(P["held"])
    meta_p = os.path.join(P["ft"], "export.json")
    if held is None or not os.path.exists(meta_p):
        sys.exit("run split and export first")
    meta = json.load(open(meta_p))
    if meta["held_sha256"] != sha(P["held"]):
        sys.exit("REFUSING: %s changed since export: export again" % P["held"])
    labels, _ = load()
    for k in ("train", "valid"):
        guard(set(held), read_jsonl(os.path.join(P["ft"], k + ".jsonl")), labels)
    out = P["run"]
    if os.path.exists(out):
        shutil.move(out, out + "-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out)
    with open(P["lock"], "w") as fh:
        fh.write("held-out file %s sha256 %s locked by train at %s\n" % (P["held"], meta["held_sha256"],
                                                                         datetime.now(timezone.utc).isoformat(timespec="seconds")))
    prog = os.path.join(out, "progress.jsonl")
    cmd = [sys.executable, "-m", "mlx_vlm.train", "--model", r1.BASE, "--data", P["ft"], "--train-type", "lora",
           "--lora-rank", str(a.rank), "--lora-alpha", str(2 * a.rank), "--learning-rate", str(a.lr),
           "--iters", str(a.iters), "--batch-size", "1", "--grad-checkpoint", "--steps-per-report", "5",
           "--steps-per-eval", str(a.every), "--steps-per-save", str(a.every), "--val-batches", str(max(1, len(read_jsonl(os.path.join(P["ft"], "valid.jsonl"))))),
           "--max-seq-length", "4096", "--train-on-completions", "--output-path", out, "--progress-file", prog,
           "--max-minutes", str(a.minutes)]
    print(" ".join(cmd))
    t0 = time.time()
    proc = subprocess.Popen(cmd)
    best, best_it, bad, seen = float("inf"), None, 0, 0
    while proc.poll() is None:                                # early stopping on validation loss
        time.sleep(5)
        vals = [r for r in read_jsonl(prog) if r.get("event") == "validation"]
        for r in vals[seen:]:
            print("  val loss %.4f at step %d" % (r["val_loss"], r["iteration"]))
            if r["val_loss"] < best - 1e-4:
                best, best_it, bad = r["val_loss"], r["iteration"], 0
            else:
                bad += 1
        seen = len(vals)
        if bad >= a.patience:
            print("early stop: no improvement in %d evaluations (best %.4f at step %s)" % (bad, best, best_it))
            proc.terminate()
            proc.wait(60)
            break
    if proc.returncode not in (0, None, -15):
        sys.exit("training failed (%s)" % proc.returncode)
    vals = [r for r in read_jsonl(prog) if r.get("event") == "validation"]
    if vals:
        b = min(vals, key=lambda r: r["val_loss"])
        best, best_it = b["val_loss"], b["iteration"]
    ck = os.path.join(out, "%07d_adapters.safetensors" % best_it) if best_it else None
    if ck and os.path.exists(ck):
        shutil.copy(ck, os.path.join(out, "adapters.safetensors"))
    summary = {"best_step": best_it, "best_val_loss": best, "minutes": round((time.time() - t0) / 60, 1),
               "train_notes": len(meta["train_notes"]), "valid_notes": len(meta["valid_notes"]),
               "iters": a.iters, "rank": a.rank, "lr": a.lr}
    json.dump(summary, open(os.path.join(out, "summary.json"), "w"), indent=1)
    print("best checkpoint: step %s, val loss %.4f -> %s/adapters.safetensors (%.1f min)" % (
        best_it, best, os.path.relpath(out, REPO), summary["minutes"]))


# ---------------------------------------------------------------- eval
def eval_(a):
    from mlx_vlm import generate, load as vload
    from mlx_vlm.prompt_utils import apply_chat_template
    P = paths(a.tag)
    held = read_held(P["held"])
    labels, photos = load()
    adapter = P["run"] if not a.base else None
    reader = P["reader"] if not a.base else "ft:base-p3"
    model, proc = vload(r1.BASE, adapter_path=adapter) if adapter else vload(r1.BASE)
    for f in held:
        if f not in photos:
            print("no photo for", f)
            continue
        path, side = photos[f]
        crop, _ = extract.crop_note(path, side)
        img = r1.resize(cv2.imread(crop or path))
        tmp = os.path.join(P["ft"], "eval_" + f)
        cv2.imwrite(tmp, img)
        p = apply_chat_template(proc, model.config, instruction(path, side), num_images=1)
        t0 = time.time()
        txt = generate(model, proc, p, [tmp], max_tokens=2000, temperature=0.0, verbose=False)
        txt = getattr(txt, "text", txt)
        out, ok = r1.lenient(txt)
        sc = evaluate.score(out, labels[f]) if ok else {}
        append_jsonl(os.path.join(DATA, "ft", "eval.jsonl"), {"file": f, "reader": reader, "ok": ok,
                     "seconds": round(time.time() - t0, 1), "out": out, "score": sc,
                     "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        print("%-12s %s  %s" % (reader, f, {k: round(v, 2) for k, v in sc.items() if k in ("cer", "wer", "plan_f1")} if ok else "PARSE FAILED"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["split", "export", "train", "eval"])
    ap.add_argument("--tag", default="", help="e.g. smoke: separate files, leaves the real split alone")
    ap.add_argument("--n-holdout", type=int, default=10)
    ap.add_argument("--n-valid", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--aug", type=int, default=8)
    ap.add_argument("--iters", type=int, default=100)
    ap.add_argument("--every", type=int, default=10, help="evaluate and save every N steps")
    ap.add_argument("--patience", type=int, default=3)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--base", action="store_true", help="eval: the base model with the same p3 prompt (no adapter)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    {"split": split, "export": export, "train": train, "eval": eval_}[a.cmd](a)


if __name__ == "__main__":
    main()
