# /// script
# requires-python = ">=3.10"
# dependencies = ["mlx-vlm>=0.8.4", "pydantic>=2", "opencv-python-headless>=4.9", "numpy>=1.26", "anthropic>=2.18"]
# ///
"""LoRA fine-tune of Qwen2.5-VL 7B (4-bit, MLX) on Will's labelled post-its, on the Mac (experiment E10).

    uv run postits/finetune.py export  [--hold a,b,c] [--aug 8]   # crops + augmented copies -> data/ft/{train,valid}.jsonl
    uv run postits/finetune.py train   [--iters 300] [--rank 8] [--lr 1e-4]
    uv run postits/finetune.py eval                              # read the held-out notes with the adapter (and without)

Each example: the straightened crop (long side SIDE px) and a SHORT instruction with the capture date -> the label as JSON
(is_postit, transcription, items, purpose, for_date). No long system prompt: the format and the rules are what the
adapter has to learn. Held-out notes (and their duplicates) never go into training. Augmentation: small rotation,
perspective, scale, brightness/contrast, white balance, blur, JPEG noise, so a dozen notes become a few hundred images.
Duplicate photos of a note (dup_of) are extra real angles of it: they go wherever the note goes.
Results: data/ft/eval.jsonl, scored with evaluate.score like every other reader (reader name ft:<run>).
"""
import argparse
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluate  # noqa: E402
import extract  # noqa: E402
from common import DATA, DEFAULT_SNAPS, LABELS, PostIt, append_jsonl, find_snaps, latest_by, read_jsonl  # noqa: E402

FT = os.path.join(DATA, "ft")
BASE = "mlx-community/Qwen2.5-VL-7B-Instruct-4bit"
SIDE = 768
HOLD = "snap-20261207-213301-postit.jpg,snap-20261207-215159-postit.jpg,snap-20261207-204237-postit.jpg"
FIELDS = ("is_postit", "transcription", "items", "purpose", "for_date")


def prompt(when):
    return ("Post-it photo, cropped to the note, taken %s. Transcribe it and split it into items as JSON "
            "(is_postit, transcription, items with text/level/kind/done/due/due_iso/project/priority/action, purpose, "
            "for_date)." % when)


def target(label):
    items = [{k: v for k, v in it.items() if v not in (None, "", False) or k in ("text", "kind")} for it in label.get("items", [])]
    m = label.get("meaning") or {}
    return json.dumps({"is_postit": not label.get("not_postit"), "transcription": label.get("transcription", ""),
                       "items": items, "purpose": m.get("purpose"), "for_date": m.get("for_date")},
                      ensure_ascii=False, separators=(",", ":"))


def augment(img, rng):
    h, w = img.shape[:2]
    a = rng.uniform(-4, 4)
    s = rng.uniform(0.9, 1.05)
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, s)
    out = cv2.warpAffine(img, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
    j = 0.04 * min(w, h)                                         # a little perspective
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = src + np.float32(rng.uniform(-j, j, (4, 2)))
    out = cv2.warpPerspective(out, cv2.getPerspectiveTransform(src, dst), (w, h), borderMode=cv2.BORDER_REPLICATE)
    out = out.astype(np.float32) * rng.uniform(0.75, 1.2) + rng.uniform(-25, 20)          # exposure
    out *= np.float32(rng.uniform(0.92, 1.08, 3))                                        # white balance
    out = np.clip(out, 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        out = cv2.GaussianBlur(out, (0, 0), rng.uniform(0.5, 1.6))
    q = int(rng.uniform(45, 90))
    return cv2.imdecode(cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, q])[1], cv2.IMREAD_COLOR)


def resize(img):
    h, w = img.shape[:2]
    f = SIDE / max(h, w)
    return cv2.resize(img, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA) if f < 1 else img


def notes(snaps):
    labels = latest_by(read_jsonl(LABELS), lambda r: r["file"])
    photos = {os.path.basename(p): (p, s) for p, s in find_snaps(snaps, "postit")}
    return labels, photos


def export(a):
    labels, photos = notes(a.snaps)
    hold = set(a.hold.split(","))
    rng = random.Random(0)
    nrng = np.random.default_rng(0)
    img_dir = os.path.join(FT, "img")
    os.makedirs(img_dir, exist_ok=True)
    rows = {"train": [], "valid": []}
    for f, lab in sorted(labels.items()):
        if lab.get("not_postit") or f not in photos:
            continue
        root = lab.get("dup_of") or f                            # a duplicate belongs with its note
        root = root if root.endswith(".jpg") else next((k for k in labels if root in k), root)
        split = "valid" if root in hold else "train"
        main = labels.get(root, lab) if lab.get("dup_of") else lab
        path, side = photos[f]
        crop, _ = extract.crop_note(path, side)
        img = resize(cv2.imread(crop or path))
        when = side.get("iso") or datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat()
        n = 1 if split == "valid" else 1 + a.aug
        for k in range(n):
            im = img if k == 0 else augment(img, nrng)
            name = "%s_%d.jpg" % (f[:-4], k)
            cv2.imwrite(os.path.join(img_dir, name), im)
            rows[split].append({"images": ["img/" + name], "messages": [
                {"role": "user", "content": prompt(when)},
                {"role": "assistant", "content": target(main)}]})
    rng.shuffle(rows["train"])
    for k, v in rows.items():
        with open(os.path.join(FT, k + ".jsonl"), "w") as fh:
            fh.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in v)
    print("train %d examples, valid %d (held out: %s)" % (len(rows["train"]), len(rows["valid"]), ", ".join(sorted(hold))))


def train(a):
    out = os.path.join(FT, a.run)
    os.makedirs(out, exist_ok=True)
    cmd = [sys.executable, "-m", "mlx_vlm.train", "--model", BASE, "--data", FT, "--train-type", "lora",
           "--lora-rank", str(a.rank), "--lora-alpha", str(2 * a.rank), "--learning-rate", str(a.lr),
           "--iters", str(a.iters), "--batch-size", "1", "--grad-checkpoint", "--steps-per-report", "10",
           "--steps-per-eval", "50", "--val-batches", "3", "--max-seq-length", "3072", "--train-on-completions",
           "--output-path", out, "--progress-file", os.path.join(out, "progress.jsonl"), "--max-minutes", str(a.minutes)]
    print(" ".join(cmd))
    t0 = time.time()
    subprocess.run(cmd, check=True)
    print("trained in %.1f min -> %s" % ((time.time() - t0) / 60, out))


def eval_(a):
    from mlx_vlm import generate, load
    from mlx_vlm.prompt_utils import apply_chat_template
    labels, photos = notes(a.snaps)
    rows = read_jsonl(os.path.join(FT, "valid.jsonl"))
    runs = ([] if a.no_base else [("ft:base-shortprompt", None)]) + [("ft:" + a.run, os.path.join(FT, a.run))]
    for reader, adapter in runs:
        model, proc = load(BASE, adapter_path=adapter) if adapter else load(BASE)
        for r in rows:
            img = os.path.join(FT, r["images"][0])
            f = os.path.basename(img).rsplit("_", 1)[0] + ".jpg"
            p = apply_chat_template(proc, model.config, r["messages"][0]["content"], num_images=1)
            t0 = time.time()
            txt = generate(model, proc, p, [img], max_tokens=1500, temperature=0.0, verbose=False)
            txt = getattr(txt, "text", txt)
            sec = time.time() - t0
            out, ok = lenient(txt)
            sc = evaluate.score(out, labels[f]) if ok else {}
            rec = {"file": f, "reader": reader, "ok": ok, "seconds": round(sec, 1), "out": out, "score": sc,
                   "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            append_jsonl(os.path.join(FT, "eval.jsonl"), rec)
            print("%-22s %s %5.1fs  %s" % (reader, f, sec, {k: round(v, 2) for k, v in sc.items()} if ok else "PARSE FAILED"))
        del model


KINDS = {"todo", "note", "heading", "divider"}


def lenient(txt):
    """Model text -> (PostIt dict, ok). The training targets leave out default fields (level 1, not done, no due), so
    fill them back in; a kind outside the schema becomes a to-do. Broken JSON is a real failure."""
    try:
        d = json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
        for it in d.get("items") or []:
            it.setdefault("level", 0)                    # 0 == False, so the targets dropped top-level levels too
            it.setdefault("done", False)
            for k in ("due", "due_iso", "project", "priority"):
                it.setdefault(k, None)
            if it.get("kind") not in KINDS:
                it["kind"] = "todo"
            if it.get("action") not in ("task", "event", "info", "ignore"):
                it["action"] = {"todo": "task", "note": "info"}.get(it["kind"], "ignore")
            if it.get("priority") not in (None, "high", "normal", "low"):
                it["priority"] = None
        for k, v in (("unreadable", []), ("layout", ""), ("summary", ""), ("for_date", None)):
            d.setdefault(k, v)
        if d.get("purpose") not in ("todo_list", "schedule", "reminder", "notes", "scratch", "other"):
            d["purpose"] = "other"
        d["transcription"] = "\n".join(l for l in d.get("transcription", "").splitlines() if l.strip())
        d.setdefault("lines", [{"text": t, "confidence": "medium"} for t in d["transcription"].splitlines()])
        return PostIt.model_validate(d).model_dump(), True
    except Exception as e:  # noqa: BLE001
        return {"raw": txt[:4000], "error": str(e)[:500]}, False


def rescore(a):
    """Score the last eval's stored raw outputs again (after a parser fix), without running the model."""
    labels, _ = notes(a.snaps)
    rows = read_jsonl(os.path.join(FT, "eval.jsonl"))
    last = {}
    for r in rows:
        last[(r["reader"], r["file"])] = r
    for (reader, f), r in sorted(last.items()):
        txt = r["out"].get("raw") if not r["ok"] else json.dumps(r["out"])
        out, ok = lenient(txt)
        sc = evaluate.score(out, labels[f]) if ok else {}
        print("%-22s %s  %s" % (reader, f[14:29], {k: round(v, 2) for k, v in sc.items()} if ok else "FAILED: " + out["error"][:120]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["export", "train", "eval", "rescore"])
    ap.add_argument("--snaps", default=DEFAULT_SNAPS)
    ap.add_argument("--hold", default=HOLD)
    ap.add_argument("--aug", type=int, default=12)
    ap.add_argument("--run", default="r1")
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--no-base", action="store_true", help="eval: skip the base model")
    ap.add_argument("--minutes", type=float, default=60)
    a = ap.parse_args()
    {"export": export, "train": train, "eval": eval_, "rescore": rescore}[a.cmd](a)


if __name__ == "__main__":
    main()
