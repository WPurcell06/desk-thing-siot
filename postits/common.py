"""Shared pieces of the post-it pipeline: paths, the output schema, the item line syntax, and text metrics.

Runs off-device (Mac, NAS container or cloud): the Pi only captures JPEGs.
"""
import json
import os
import re
import unicodedata
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DATA = os.environ.get("POSTITS_DATA", os.path.join(HERE, "data"))
DEFAULT_SNAPS = os.environ.get("POSTITS_SNAPS", os.path.join(REPO, "data", "raw", "pi", "week1", "snaps"))
RESULTS = os.path.join(DATA, "results.jsonl")
LABELS = os.path.join(DATA, "labels.jsonl")
PROFILE = os.path.join(DATA, "profile.json")
PROMPT_VERSION = os.environ.get("POSTITS_PROMPT", "p3")   # p2: meaning (purpose, day, action); p3: dividers, headings,
#                                                         sub-item levels; p4: a lone short line is a to-do, not a heading


# ---------------------------------------------------------------- schema returned by the model
class Item(BaseModel):
    text: str = Field(description="the item as written, abbreviations kept, without the bullet, checkbox or sub-item arrow")
    level: int = Field(ge=0, le=3, description="0 = top-level item; 1 = sub-item of the item above it (indented or "
                                              "starting with an arrow such as ↳, L>, ->); 2 = sub-item of a sub-item")
    kind: Literal["todo", "note", "heading", "divider"] = Field(
        description="todo = an action; heading = a title/group label; divider = a line drawn across the note that "
                    "separates sections (text '---')")
    done: bool = Field(description="true if ticked, crossed out or struck through")
    due: Optional[str] = Field(description="due date/time exactly as written (e.g. 'Thu', '10/12', 'tmrw'), else null")
    due_iso: Optional[str] = Field(description="due date as YYYY-MM-DD if it can be resolved from the capture date, else null")
    project: Optional[str] = Field(description="project/module/tag the item belongs to (from a heading, prefix or tag), else null")
    priority: Optional[Literal["high", "normal", "low"]] = Field(description="only if marked (!, *, underline, 'urgent'), else null")
    action: Literal["task", "event", "info", "ignore"] = Field(
        description="what the desk system should do with it: task = add to the to-do list; event = something at a set "
                    "time or meeting (calendar); info = keep as a note; ignore = headings, doodles, crossed-out filler")


class Line(BaseModel):
    text: str = Field(description="one handwritten line, verbatim, spelling and abbreviations kept")
    confidence: Literal["high", "medium", "low"]


class PostIt(BaseModel):
    is_postit: bool = Field(description="false if there is no handwritten note in the photo")
    transcription: str = Field(description="all handwriting verbatim, one line per written line, top to bottom")
    lines: List[Line]
    items: List[Item] = Field(description="the note split into to-do items / notes / headings, in order")
    unreadable: List[str] = Field(description="words or marks that could not be read, described briefly")
    layout: str = Field(description="one short phrase on how the note is structured (e.g. 'heading + dash list, ticks on the left')")
    purpose: Literal["todo_list", "schedule", "reminder", "notes", "scratch", "other"] = Field(
        description="what the whole note is for: todo_list = several actions; schedule = times/events; reminder = one "
                    "thing not to forget; notes = information; scratch = sums, doodles, working")
    for_date: Optional[str] = Field(description="YYYY-MM-DD if the whole note is about one day (e.g. headed 'Mon'), else null")
    summary: str = Field(description="one sentence: what this note means for the writer, e.g. '4 to-dos for Monday 14 Dec, 1 done'")


# ---------------------------------------------------------------- io
def read_jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    return out


def append_jsonl(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def usable(label):
    """A label that counts for scoring and the profile: not marked 'not a post-it', not a second photo of a note."""
    return bool(label) and not label.get("not_postit") and not label.get("dup_of")


def latest_by(rows, key):
    """Last row per key (files are append-only; a later row replaces an earlier one)."""
    out = {}
    for r in rows:
        out[key(r)] = r
    return out


def find_snaps(root, tag="postit"):
    """[(jpeg path, sidecar dict)] for every snapshot under root with the given tag (all tags if tag is empty)."""
    out = []
    for d, _, files in os.walk(root):
        for n in sorted(files):
            if not (n.startswith("snap-") and n.endswith(".jpg")):
                continue
            side = {}
            sp = os.path.join(d, n[:-4] + ".json")
            if os.path.exists(sp):
                try:
                    with open(sp) as fh:
                        side = json.load(fh)
                except ValueError:
                    pass
            if tag and side.get("tag", tag if not side else None) != tag:
                continue
            out.append((os.path.join(d, n), side))
    return sorted(out, key=lambda x: os.path.basename(x[0]))


# ---------------------------------------------------------------- item line syntax (used by the labeller)
#   [ ] text #project @due !high      todo, open
#   [x] text                          todo, done
#   - text                            note
#   # text                            heading
#     [ ] text                        two spaces of indent per level: a sub-item of the item above
#   ---                               a line drawn across the note: starts a new section
#   @2026-12-14                       a resolved due date (due_iso); @Thu keeps the wording only
#   >event                            action, when not the default (todo -> task, note -> info, heading -> ignore)
ACTIONS = ("task", "event", "info", "ignore")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def default_action(kind):
    return {"todo": "task", "note": "info", "heading": "ignore", "divider": "ignore"}.get(kind, "info")


def sections(items):
    """Section number of each item: dividers (lines drawn across the note) start a new section."""
    out, n = [], 0
    for it in items:
        if it.get("kind") == "divider":
            n += 1
        out.append(n)
    return out


def action_of(it):
    return it.get("action") or default_action(it.get("kind"))


ITEM_RE = re.compile(r"^\s*(\[( |x|X)\]|-|#+)\s*(.*)$")


def items_to_lines(items):
    out = []
    for it in items:
        k = it.get("kind")
        if k == "divider":
            out.append("---")
            continue
        head = "#" if k == "heading" else "-" if k == "note" else ("[x]" if it.get("done") else "[ ]")
        tail = ""
        if it.get("project"):
            tail += " #" + it["project"].replace(" ", "_")
        if it.get("due_iso") or it.get("due"):
            tail += " @" + (it.get("due_iso") or it["due"]).replace(" ", "_")
        if it.get("priority") and it["priority"] != "normal":
            tail += " !" + it["priority"]
        if it.get("action") and it["action"] != default_action(k):
            tail += " >" + it["action"]
        text = " ".join((it.get("text") or "").split())          # a model sometimes puts a newline inside an item
        out.append("%s%s %s%s" % ("  " * int(it.get("level") or 0), head, text, tail))
    return "\n".join(out)


def lines_to_items(text):
    items = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        if re.match(r"^\s*(-{3,}|_{3,}|={3,})\s*$", raw):
            items.append({"kind": "divider", "text": "---", "done": False, "project": None, "due": None, "due_iso": None,
                          "priority": None, "action": None, "level": 0})
            continue
        m = ITEM_RE.match(raw)
        indent = len(raw.expandtabs(2)) - len(raw.expandtabs(2).lstrip())
        mark, body = (m.group(1), m.group(3)) if m else ("[ ]", raw.strip())
        it = {"kind": "heading" if mark.startswith("#") else "note" if mark == "-" else "todo",
              "done": mark.lower() == "[x]", "project": None, "due": None, "due_iso": None,
              "priority": None, "action": None, "level": min(3, indent // 2)}
        words = []
        for w in body.split():
            if w.startswith("#") and len(w) > 1 and it["kind"] != "heading":
                it["project"] = w[1:].replace("_", " ")
            elif w.startswith("@") and ISO_RE.match(w[1:]):
                it["due_iso"] = w[1:]
            elif w.startswith("@") and len(w) > 1:
                it["due"] = w[1:].replace("_", " ")
            elif w.startswith(">") and w[1:] in ACTIONS:
                it["action"] = w[1:]
            elif w.startswith("!") and w[1:] in ("high", "low", "normal"):
                it["priority"] = w[1:]
            else:
                words.append(w)
        it["text"] = " ".join(words)
        items.append(it)
    return items


# ---------------------------------------------------------------- API spend
# USD per million tokens (input, output), Claude API list prices as of Dec 2026. Local and unknown models count as 0.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}
SPEND_FILES = ("results.jsonl", "bench.jsonl", "adhoc.jsonl")   # adhoc: one-off test reads (ad-hoc scripts)


def cost_usd(model, usage):
    model = (model or "").split(":")[-1].split("@")[0]
    price = next((p for k, p in PRICES.items() if model.startswith(k)), None)
    if not price or not usage:
        return 0.0
    return ((usage.get("in") or 0) * price[0] + (usage.get("out") or 0) * price[1]) / 1e6


def spend(since=None):
    """API spend from every reading logged on this machine: {"total", "today", "calls", "by_model": {model: usd}}."""
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    out = {"total": 0.0, "today": 0.0, "calls": 0, "by_model": {}}
    for f in SPEND_FILES:
        for r in read_jsonl(os.path.join(DATA, f)):
            c = cost_usd(r.get("model") or r.get("reader"), r.get("usage"))
            if not c:
                continue
            out["total"] += c
            out["calls"] += 1
            out["today"] += c if (r.get("at") or "").startswith(today) else 0
            m = (r.get("model") or r.get("reader") or "?").split(":")[-1]
            out["by_model"][m] = out["by_model"].get(m, 0) + c
    return out


# ---------------------------------------------------------------- metrics
def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[‘’´`]", "'", s)
    s = re.sub(r"[“”]", '"', s)
    return re.sub(r"\s+", " ", s).strip()


def edit_distance(a, b):
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(pred, truth):
    t = norm(truth)
    return edit_distance(norm(pred), t) / max(1, len(t))


def wer(pred, truth):
    t = norm(truth).split()
    return edit_distance(norm(pred).split(), t) / max(1, len(t))
