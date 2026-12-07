# /// script
# requires-python = ">=3.10"
# dependencies = ["anthropic>=2.18", "pydantic>=2"]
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
import os
import sys
import time
from datetime import datetime, timezone

import anthropic

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import style_profile as style  # noqa: E402
from common import (DEFAULT_SNAPS, LABELS, PROMPT_VERSION, RESULTS, PostIt, append_jsonl, find_snaps,  # noqa: E402
                    latest_by, read_jsonl)

MODEL = os.environ.get("POSTITS_MODEL", "claude-opus-5-5")

SYSTEM = """You read photos of handwritten sticky notes (post-its) from one person's desk and transcribe them exactly.

Transcription rules:
- Write every handwritten line verbatim, top to bottom, one output line per written line. Keep the writer's spelling,
  abbreviations, capitalisation, arrows and symbols (write arrows as ->). Do not correct or expand anything.
- Crossed-out text: transcribe it and mark the item done. Ticks, crosses or a struck line next to an item also mean done.
- If a word cannot be read, write your best guess and give that line low confidence; list it under unreadable.
- Ignore printed text, the desk, other objects and anything that is not on the note.

Item rules: split the note into items in reading order. A heading is a title or group label (often underlined or at
the top); items under it take it as their project. A to-do is an action; a note is information. Resolve relative due
dates ("Thu", "tmrw") against the capture date given, but keep the original wording in `due`."""


def b64(path):
    with open(path, "rb") as fh:
        return base64.standard_b64encode(fh.read()).decode()


def read_one(client, path, side, profile_text, effort):
    when = side.get("iso") or datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat()
    text = "Photo taken %s (capture date, for resolving relative dates). Transcribe the post-it." % when
    if profile_text:
        text = profile_text + "\n\n" + text
    t0 = time.time()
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
    out = {"model": resp.model, "stop_reason": resp.stop_reason, "seconds": round(time.time() - t0, 1),
           "usage": {"in": resp.usage.input_tokens, "out": resp.usage.output_tokens}}
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        out.update(ok=False, error="model returned %s" % resp.stop_reason)
    else:
        out.update(ok=True, out=resp.parsed_output.model_dump())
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
    client = anthropic.Anthropic()
    for i, (path, side) in enumerate(todo, 1):
        name = os.path.basename(path)
        prof = ""
        if a.arm == "personal":
            prof = style.as_prompt(style.build(labels, results, exclude=name))   # held out: never its own label
        try:
            r = read_one(client, path, side, prof, a.effort)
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
