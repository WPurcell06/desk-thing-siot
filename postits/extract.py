# /// script
# requires-python = ">=3.10"
# dependencies = ["anthropic>=2.18", "pydantic>=2", "opencv-python-headless>=4.9", "numpy>=1.26"]
# ///
"""Read post-it photos with Claude (vision) and turn them into transcriptions and to-do items.

Runs on the NAS, the Mac or in the cloud, never on the Pi. Input: the full-res stills the recorder saves
(snaps/YYYYMMDD/snap-*-postit.jpg + .json sidecar), copied off the Pi by the nightly sync.
Output: one JSON line per (photo, arm) in postits/data/results.jsonl.

Two arms, so the report can show what learning the handwriting buys:
  baseline   the photo and a generic instruction only
  personal   plus the profile learned from labelled notes (style_profile.py). When a photo is itself labelled, the profile
             is rebuilt without it (held out), so evaluate.py never scores a note the model was shown the answer to.

    ant auth login                       # or set ANTHROPIC_API_KEY
    uv run postits/extract.py --snaps data/raw/pi/week1/snaps              # baseline on every new post-it photo
    uv run postits/extract.py --arm personal                               # personalised arm
    uv run postits/extract.py --file path/to/photo.jpg --print             # one photo, show the result
Env: POSTITS_MODEL (default claude-opus-5-5), POSTITS_NO_FALLBACK=1 to drop the server-side refusal fallback.
"""
import argparse
import base64
import json
import os
import sys
import time
from datetime import datetime, timezone

import anthropic
import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import style_profile as style  # noqa: E402
import detect  # noqa: E402
from common import (DATA, DEFAULT_SNAPS, LABELS, PROMPT_VERSION, RESULTS, PostIt, append_jsonl, find_snaps,  # noqa: E402
                    latest_by, read_jsonl)

MODEL = os.environ.get("POSTITS_MODEL", "claude-opus-5-5")   # or "ollama:<model>" for a local open model
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
# Snaps taken before XIAO fw 0.3.1 (2026-12-07 19:33 UTC) came out vertically flipped: undo it before reading.
FLIP_BEFORE = 1796671980.0

SYSTEM = """You read photos of handwritten sticky notes (post-its) from one person's desk and transcribe them exactly.

Transcription rules:
- Write every handwritten line verbatim, top to bottom, one output line per written line. Keep the writer's spelling,
  abbreviations, capitalisation, arrows and symbols (write arrows as ->). Do not correct or expand anything.
- Crossed-out text: transcribe it and mark the item done. Ticks, crosses or a struck line next to an item also mean done.
- If a word cannot be read, write your best guess and give that line low confidence; list it under unreadable.
- Ignore printed text, the desk, other objects and anything that is not on the note.

Item rules: split the note into items in reading order. A heading is a title or group label (often underlined or at
the top); items under it take it as their project. A to-do is an action; a note is information. Resolve relative due
dates ("Thu", "tmrw") against the capture date given, but keep the original wording in `due`.

No note: if the photo shows no post-it, or a blank one with nothing written, set is_postit accordingly and return an
empty transcription, no lines and no items. Never invent text.

Meaning rules: also say what the note is for and what the desk system should do with each item.
- A heading or date at the top that names a day ("Mon", "Tues 15th", "tmrw") applies to every item under it: give those
  items that due_iso (the next such day on or after the capture date) even though the date is not written on their line.
- A deadline line ("SIOT report due Thu", "hand in Fri") with steps listed under it: the deadline is the parent to-do
  and the steps are its sub-items (level 1). Every step inherits the deadline's due_iso.
- action: task for something to do; event for something at a set time or with other people (a meeting, a lecture,
  "3pm call"); info for facts, numbers, ideas; ignore for headings and filler.
- A line of text with a rule drawn after or under it (e.g. "Software design ____") is a heading: the items below it,
  up to the next heading or divider, take it as their project.
- Sections: a line drawn across the note (or a long rule after a heading) separates sections. Write it as a line
  `---` in the transcription and as an item of kind divider at that point. Boxes around a group count the same way.
- Wrapped writing: the writer often runs out of room and carries on underneath, starting under the middle of the line
  above (under the words after an arrow) with no bullet or arrow of its own, e.g. "SIOT -> Work on" / "product" /
  "then interesting insight". That is ONE item: join the pieces into one transcription line and one item
  ("SIOT -> Work on product then interesting insight"). A line that starts with its own arrow, bullet or tick is not
  a continuation.
- Sub-items: a line indented under an item, or starting with an arrow (->, ↳, L>), belongs to the item above it. Give it
  level 1 (level 2 if it hangs off a level-1 sub-item), its own kind and action, and drop the arrow from its item text
  (keep the arrow in the transcription). A to-do's sub-items are usually the steps of that to-do.
- Many to-dos have no day. Only give due_iso when a day or date is written on the line or in a heading above it, and
  only give for_date when the note as a whole is headed with a day. Otherwise both are null: the capture date is for
  resolving words like "tmrw", never a default.
- purpose, for_date and summary describe the whole note. Do not invent items or dates that are not on the note."""

# p4: a short line standing on its own is a to-do, not a heading (9 Dec: "Software Section" under a crossed-out "Test"
# came back as a heading, so the kiosk had no task to add). Kept behind POSTITS_PROMPT until it is shown not to hurt.
P4_RULE = """
- Headings need something under them. Call a line a heading only when items follow it as its group (indented,
  arrowed or listed under it) or it has a rule drawn under or after it. A short line standing on its own (e.g.
  "Software section", "Email Sam", "Report") is a to-do (action task) even when it is written large or alone on the
  note, or sits under crossed-out lines."""
if PROMPT_VERSION >= "p4":
    SYSTEM = SYSTEM + P4_RULE


def small_b64(path, side):
    img = cv2.imread(path)
    h, w = img.shape[:2]
    if max(h, w) > side:
        k = side / max(h, w)
        img = cv2.resize(img, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
    return base64.standard_b64encode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()).decode()


def b64(path):
    with open(path, "rb") as fh:
        return base64.standard_b64encode(fh.read()).decode()


CROP_MARGIN = 0.10     # grow the found outline by 10 % so writing near the edge (a "Monday" heading) is not cut off


EXTEND_UP = os.environ.get("POSTITS_EXTEND_UP", "1") != "0"


def extend_up(img, corners, max_frac=0.45, step_frac=0.01):
    """Move the top edge of the found note up while the strip just above it still has the note's colour (hue and
    saturation) at any brightness: the camera's shadow band darkens the top of the note and the detector stops at the
    shadow line, cutting off a heading. Returns (corners, extension as a fraction of the note height)."""
    import numpy as np
    q = detect.order(corners).astype(float)                 # tl, tr, br, bl
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    H, W = img.shape[:2]
    mask = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(mask, q.astype(np.int32), 1)
    px = hsv[mask.astype(bool)]
    hue, sat = np.median(px[:, 0]), np.median(px[:, 1])
    up = ((q[0] - q[3]) + (q[1] - q[2])) / 2                # bottom -> top edge vector
    hgt = np.linalg.norm(up)
    if hgt < 10 or sat < 40:                                  # pale / unsaturated note: colour test unreliable
        return corners, 0.0
    u = up / hgt
    step = step_frac * hgt
    ts = np.linspace(0.2, 0.8, 25)                          # middle of the top edge
    ext = 0.0
    while ext + step <= max_frac * hgt:
        d = ext + step
        a, b = q[0] + u * d, q[1] + u * d
        pts = a[None, :] + (b - a)[None, :] * ts[:, None]
        xs, ys = pts[:, 0].round().astype(int), pts[:, 1].round().astype(int)
        if ys.min() < 0 or xs.min() < 0 or xs.max() >= W:
            break
        s = hsv[ys, xs]
        dh = np.minimum(abs(s[:, 0].astype(int) - hue), 180 - abs(s[:, 0].astype(int) - hue))
        ok = (dh <= 12) & (s[:, 1] >= 0.5 * sat) & (s[:, 2] >= 25)
        if ok.mean() < 0.7:
            break
        ext = d
    if ext <= 0:
        return corners, 0.0
    q[0] += u * ext
    q[1] += u * ext
    return q.tolist(), ext / hgt


def grow(corners, w, h, k):
    import numpy as np
    c = np.array(corners, dtype=float)
    m = c.mean(axis=0)
    c = m + (c - m) * (1 + k)
    c[:, 0] = c[:, 0].clip(0, w - 1)
    c[:, 1] = c[:, 1].clip(0, h - 1)
    return c.tolist()


def crop_note(path, side):
    """Straightened crop of the post-it, saved under data/crops/. Returns (crop path or None, info).
    OpenCV finds the note in the full-res photo; if it cannot, the corners the gesture watcher saw in the preview are
    used. With neither, the whole photo is sent."""
    img = cv2.imread(path)
    if img is None:
        return None, {"source": None}
    if (side.get("t") or 9e12) < FLIP_BEFORE:
        img = cv2.flip(img, 0)
    h, w = img.shape[:2]
    det = detect.find(img)
    corners, info = None, {"source": None}
    if det and det["score"] >= 0.3:
        corners, info = det["corners"], {"source": "detect", "score": det["score"], "area": det["area"]}
    else:
        hint = (side.get("meta") or {}).get("corners")
        try:
            pts = json.loads(hint) if isinstance(hint, str) else None
        except ValueError:
            pts = None
        if pts and len(pts) == 4:
            corners, info = [[x * w, y * h] for x, y in pts], {"source": "hint"}
    if corners is None and (side.get("t") or 9e12) < FLIP_BEFORE:   # still send the un-flipped photo
        corners = [[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]]
    if corners is None:          # no outline found: still straighten the whole photo so a sideways note is turned upright
        corners, info = [[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], {"source": "full"}
    if info["source"] == "detect" and EXTEND_UP:
        corners, up = extend_up(img, corners)                # a top band in shadow is often missed by the detector
        info["extended_up"] = round(up, 3)
    if info["source"] in ("detect", "hint"):
        corners = grow(corners, w, h, CROP_MARGIN)          # detection can sit inside the note's edge: keep a margin
    out = os.path.join(DATA, "crops", os.path.basename(path))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    crop, turned, why = detect.upright(detect.warp(img, corners, long_side=1568))
    info.update(rotated=turned, orient=why)
    cv2.imwrite(out, crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return out, info


def _local_schema():
    """The PostIt schema without the fields that only repeat the text (per-line confidence, unreadable, layout): a local
    model writes every output token at ~40/s, so these cost ~10 s a note and add nothing to the scores."""
    sch = json.loads(json.dumps(PostIt.model_json_schema()))
    for k in ("lines", "unreadable", "layout"):
        sch["properties"].pop(k, None)
        if k in sch.get("required", []):
            sch["required"].remove(k)
    return sch


LOCAL_SCHEMA = _local_schema()
LOCAL_SIDE = int(os.environ.get("POSTITS_LOCAL_SIDE", "1280"))   # long side of the image a local model sees


def ollama_read(path, text):
    """Local open model through Ollama, with the same structured output (JSON schema of PostIt)."""
    import urllib.request
    body = {"model": MODEL.split(":", 1)[1], "stream": False, "format": LOCAL_SCHEMA, "keep_alive": "30m",
            "options": {"temperature": 0}, "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": text + "\nAnswer with JSON only.", "images": [small_b64(path, LOCAL_SIDE)]}]}
    req = urllib.request.Request(OLLAMA + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.loads(r.read())
    d = json.loads(out["message"]["content"])
    d.setdefault("lines", [{"text": t, "confidence": "medium"} for t in d.get("transcription", "").splitlines() if t.strip()])
    d.setdefault("unreadable", [])
    d.setdefault("layout", "")
    return PostIt.model_validate(d), out


def empty_if_no_note(out):
    """A reader that says there is no post-it must not also return text or items."""
    if out.get("is_postit") is False:
        out.update(transcription="", lines=[], items=[], for_date=None)
    return out


def tidy_dates(out):
    """Small local models sometimes return a full timestamp where a date is asked for: keep YYYY-MM-DD only."""
    import re
    fix = lambda v: (re.match(r"\d{4}-\d{2}-\d{2}", v).group(0) if isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v) else v)
    out["for_date"] = fix(out.get("for_date"))
    for it in out.get("items", []):
        it["due_iso"] = fix(it.get("due_iso"))
    return out


CONTEXT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "context.md")
CONTEXT = open(CONTEXT_FILE).read().strip() if os.path.exists(CONTEXT_FILE) else ""
USE_CONTEXT = os.environ.get("POSTITS_CONTEXT", "1") != "0"     # who is writing: courses, people, shorthand (context.md)


def read_one(client, path, side, profile_text, effort, crop=True):
    when = side.get("iso") or datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat()
    text = "Photo taken %s (capture date, for resolving relative dates). Transcribe the post-it." % when
    cropped, crop_info = crop_note(path, side) if crop else (None, {"source": None})
    if cropped and crop_info.get("source") != "full":
        text = text.replace("Photo taken", "Photo (cropped and straightened to the note) taken")
        path = cropped
    if USE_CONTEXT and CONTEXT:
        text = CONTEXT + "\n\n" + text
    if profile_text:
        text = profile_text + "\n\n" + text
    t0 = time.time()
    if MODEL.startswith("ollama:"):
        try:
            parsed, raw = ollama_read(path, text)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "ollama: %s" % e, "crop": crop_info, "model": MODEL}
        return {"ok": True, "out": empty_if_no_note(tidy_dates(parsed.model_dump())), "crop": crop_info, "model": MODEL, "seconds": round(time.time() - t0, 1),
                "usage": {"in": raw.get("prompt_eval_count"), "out": raw.get("eval_count")}}
    extra = {} if os.environ.get("POSTITS_NO_FALLBACK") else {
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",                            # a declined request is retried on a fallback model
    }
    resp = client.beta.messages.parse(
        model=MODEL,
        max_tokens=16000,
        **extra,
        system=SYSTEM,
        output_config={"effort": effort},
        output_format=PostIt,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(path)}},
            {"type": "text", "text": text},
        ]}],
    )
    out = {"crop": crop_info, "model": resp.model, "stop_reason": resp.stop_reason, "seconds": round(time.time() - t0, 1),
           "usage": {"in": resp.usage.input_tokens, "out": resp.usage.output_tokens}}
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        out.update(ok=False, error="model returned %s" % resp.stop_reason)
    else:
        out.update(ok=True, out=empty_if_no_note(resp.parsed_output.model_dump()))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snaps", default=DEFAULT_SNAPS, help="folder with snaps/ (searched recursively)")
    ap.add_argument("--file", help="one photo instead of the whole folder")
    ap.add_argument("--arm", choices=["baseline", "personal"], default="baseline")
    ap.add_argument("--tag", default="postit", help="sidecar tag to process ('' = all photos)")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--redo", action="store_true", help="process photos that already have a result for this arm")
    ap.add_argument("--labelled-only", action="store_true", help="only photos that have a label (for evaluation)")
    ap.add_argument("--no-crop", action="store_true", help="send the whole photo instead of the detected note")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--print", action="store_true", help="print each transcription")
    a = ap.parse_args()

    photos = [(a.file, {})] if a.file else find_snaps(a.snaps, a.tag)
    done = latest_by(read_jsonl(RESULTS), lambda r: (r["file"], r["arm"], r.get("prompt")))
    labels, results = read_jsonl(LABELS), read_jsonl(RESULTS)
    labelled = {l["file"] for l in labels}
    todo = []
    for path, side in photos:
        name = os.path.basename(path)
        if a.labelled_only and name not in labelled:
            continue
        prev = done.get((name, a.arm, PROMPT_VERSION))
        if prev and prev.get("ok") and not a.redo:
            continue
        todo.append((path, side))
    if a.limit:
        todo = todo[:a.limit]
    print("%d photo(s) found, %d to read with arm=%s model=%s" % (len(photos), len(todo), a.arm, MODEL))
    if not todo:
        return
    client = None if MODEL.startswith("ollama:") else anthropic.Anthropic()
    for i, (path, side) in enumerate(todo, 1):
        name = os.path.basename(path)
        prof = ""
        if a.arm == "personal":
            prof = style.as_prompt(style.build(labels, results, exclude=name))   # held out: never its own label
        try:
            r = read_one(client, path, side, prof, a.effort, crop=not a.no_crop)
        except anthropic.RateLimitError as e:
            print("rate limited, stopping: %s" % e)
            break
        except anthropic.APIStatusError as e:
            r = {"ok": False, "error": "API %s: %s" % (e.status_code, e.message)}
        except anthropic.APIConnectionError as e:
            r = {"ok": False, "error": "connection: %s" % e}
        r.update(file=name, path=os.path.relpath(path), arm=a.arm, prompt=PROMPT_VERSION, effort=a.effort,
                 profile_labels=(style.build(labels, results, exclude=name)["n_labels"] if prof else 0),
                 meta=side.get("meta", {}), at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        append_jsonl(RESULTS, r)
        if r["ok"]:
            o = r["out"]
            print("[%d/%d] %s  %d items  %.1fs" % (i, len(todo), name, len(o["items"]), r["seconds"]))
            if a.print:
                print("  " + o["transcription"].replace("\n", "\n  "))
        else:
            print("[%d/%d] %s  FAILED: %s" % (i, len(todo), name, r["error"]))


if __name__ == "__main__":
    main()
