"""Turn one post-it reading into the to-dos the desk should add. The kiosk and the phone app only show and save these.

    import todos
    todos.normalize(read)   # read = a dashboard result ({"file", "out", "model", ...}) or a label ({"file", "items", "meaning"})

Returns (schema: postits/todos.schema.json, contract for the kiosk: eval/nas/kiosk_todos_contract.md):
    {"version": 1, "note_id", "snap", "model", "purpose", "for_date", "summary",
     "todos":   [{"id", "title", "due", "time", "priority", "project", "kind", "checklist", "source_items"}],
     "skipped": [{"text", "reason", "source_item"}]}

Rules, in order, over the items in reading order (levels give the tree, dividers reset the section):
  * a scratch note (sums, doodles) gives no to-dos at all;
  * a done item (ticked, crossed or scribbled out) is never a to-do, nor is anything under it  -> skipped "done";
  * a day heading ("Mon", "Tues (tomorrow)", "Weekend") is not a to-do: the lines under it, or after it up to the next
    heading or divider, each become a to-do with its date                                         -> skipped "heading";
  * a course/project heading ("SIOT", "I+E", from context.md) is the project of the lines under it, each its own to-do;
  * any other heading with sub-items is ONE to-do, its open sub-items the checklist ("Groceries:" eggs, rice ...);
  * a heading with level-0 lines after it is a group label: those lines take it as their project  -> skipped "heading";
  * a heading standing alone on a to-do note is a task ("Software Section" under a crossed-out "Test");
  * otherwise one to-do per top-level task/event item, its open sub-items as the checklist;
  * information lines are skipped ("info"), and so are filler marks ("scratch").
No Claude call and no third-party import: it runs wherever the reader runs (Mac dashboard, NAS container, tests).
"""
import hashlib
import os
import re
import unicodedata

VERSION = 1
DAYS = r"(mon|tue|tues|wed|weds|thu|thur|thurs|fri|sat|sun)(day|sday|nesday|rsday|urday)?"
TIME_HEADING = re.compile(
    r"^\s*(" + DAYS + r"|today|tonight|tmrw|tomorrow|tmr|weekend|this week|next week|this weekend)\b"
    r"|^\s*\d{1,2}(st|nd|rd|th)?\s*[/.-]\s*\d{1,2}\s*$"           # 10/12
    r"|^\s*\d{1,2}(st|nd|rd|th)\s*$", re.I)                         # 15th
GENERIC_GROUP = re.compile(r"^\s*(to ?dos?|todo list|tasks?|list|jobs?)\s*:?\s*$", re.I)
TIME_RE = re.compile(r"\b(\d{1,2}(:\d{2})?\s*(am|pm)|\d{1,2}:\d{2})\b", re.I)
CONTEXT_MD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "context.md")


def load_projects(path=CONTEXT_MD):
    """Courses and projects Will writes as headings, from context.md: {written form (normalised): canonical name}.
    "- SIOT: Sensing and IoT ...", "- I&E (also written I+E, 1+E, l+e): ...", "- DE Futures (also "Futures"): ...",
    "- Robotics", plus AppTrak (his app). A heading that is one of these is a project, not a to-do."""
    out = {}
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        text = ""
    for m in re.finditer(r"^- ([^:(\n]+?)\s*(?:\(([^)]*)\))?\s*(?::|$)", text, re.M):
        name = m.group(1).strip()
        out[norm(name)] = name
        also = re.match(r"also (?:written )?(.*)", m.group(2) or "")
        for alias in re.split(r",\s*", also.group(1) if also else ""):
            alias = alias.strip().strip('"')
            if alias:
                out[norm(alias)] = name
    for alias in ("AppTrak", "Apptrak", "AT"):
        out[norm(alias)] = "AppTrak"
    return out



def project_of(text, projects=None):
    """The canonical project if the heading is just a project name (maybe with a colon, dash or 'project')."""
    t = norm(re.sub(r"[:\-–—]+\s*$", "", text or "")).strip()
    t = re.sub(r"\s+(project|coursework|cw)$", "", t)
    return (PROJECTS if projects is None else projects).get(t)


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[‘’´`]", "'", s)
    return re.sub(r"\s+", " ", s).strip()


PROJECTS = load_projects()


def clean(s):
    """Item text as shown on a to-do: one line, no bullet or arrow, no trailing colon."""
    s = " ".join((s or "").split())
    s = re.sub(r"^(->|→|↳|L>|[-•*/])\s*", "", s)
    return s.rstrip(" :").strip()


def action_of(it):
    a = it.get("action")
    if a:
        return a
    return {"todo": "task", "note": "info", "heading": "ignore", "divider": "ignore"}.get(it.get("kind"), "info")


def note_id(read, out):
    """Same writing -> same id, so a re-photo of an unchanged note is recognisable (the kiosk's 'same note again')."""
    text = norm(out.get("transcription") or "\n".join(i.get("text") or "" for i in out.get("items") or []))
    return "pn_" + hashlib.sha1(text.encode()).hexdigest()[:12]


def tree(items):
    """Items (flat, with level) -> top-level nodes: {"i": index, "it": item, "kids": [nodes]}."""
    roots, stack = [], []
    for i, it in enumerate(items):
        if not clean(it.get("text")) and it.get("kind") != "divider":
            continue
        lvl = 0 if it.get("kind") == "divider" else max(0, int(it.get("level") or 0))
        node = {"i": i, "it": it, "kids": [], "lvl": lvl}
        while stack and stack[-1]["lvl"] >= lvl:
            stack.pop()
        (stack[-1]["kids"] if stack else roots).append(node)
        stack.append(node)
    return roots


def walk(node):
    yield node
    for k in node["kids"]:
        yield from walk(k)


def normalize(read, projects=None):
    out = read.get("out") if isinstance(read.get("out"), dict) else read      # a dashboard result, or a label
    meaning = read.get("meaning") or {}
    items = out.get("items") or []
    purpose = out.get("purpose") or meaning.get("purpose")
    for_date = out.get("for_date") or meaning.get("for_date")
    nid = note_id(read, out)
    res = {"version": VERSION, "note_id": nid, "snap": read.get("file"), "model": read.get("model"),
           "purpose": purpose, "for_date": for_date, "summary": out.get("summary"), "todos": [], "skipped": []}

    def skip(node, reason, deep=True):
        for n in (walk(node) if deep else [node]):
            if n["it"].get("kind") != "divider":
                res["skipped"].append({"text": clean(n["it"].get("text")), "reason": reason, "source_item": n["i"]})

    if purpose == "scratch" or out.get("is_postit") is False:
        for n in tree(items):
            skip(n, "scratch")
        return res

    def checklist(node):
        lines, src = [], []
        for k in node["kids"]:
            for n in walk(k):
                if n["it"].get("done") or n["it"].get("kind") == "divider":
                    continue
                if any(p["it"].get("done") for p in ancestors(k, n)):
                    continue
                lines.append(clean(n["it"].get("text")))
                src.append(n["i"])
        for k in node["kids"]:
            for n in walk(k):
                if n["it"].get("done"):
                    res["skipped"].append({"text": clean(n["it"].get("text")), "reason": "done", "source_item": n["i"]})
        return lines, src

    def ancestors(top, target):
        path = []

        def go(n):
            if n is target:
                return True
            path.append(n)
            if any(go(k) for k in n["kids"]):
                return True
            path.pop()
            return False
        go(top)
        return [p for p in path if p is not target]

    def add(node, title, ctx, kids=True, due=None):
        it = node["it"]
        lines, src = checklist(node) if kids else ([], [])
        kid_dues = [n["it"].get("due_iso") for k in node["kids"] for n in walk(k)
                    if n["it"].get("due_iso") and not n["it"].get("done")] if kids else []
        d = it.get("due_iso") or due or ctx["date"] or (min(kid_dues) if kid_dues else None)
        m = TIME_RE.search(title)
        pr = it.get("priority")
        res["todos"].append({
            "id": "%s-%d" % (nid, node["i"]),
            "title": title,
            "due": d[:10] if d else None,
            "time": m.group(1).replace(" ", "").lower() if m else None,
            "priority": pr if pr in ("high", "low") else None,
            "project": ctx["project"] or project_of(it.get("project") or "", projects) or it.get("project"),
            "kind": "event" if action_of(it) == "event" else "task",
            "checklist": lines,
            "source_items": [node["i"]] + src,
        })

    def next_level0_lines(roots, pos):
        """Level-0 items after a heading, up to the next heading or divider."""
        out_ = []
        for n in roots[pos + 1:]:
            if n["it"].get("kind") in ("heading", "divider"):
                break
            out_.append(n)
        return out_

    def node_item(node, ctx):
        it = node["it"]
        text = clean(it.get("text"))
        if it.get("done"):
            skip(node, "done")
        elif it.get("kind") == "divider":
            pass
        else:
            a = action_of(it)
            if a in ("task", "event"):
                add(node, text, ctx)
            elif a == "info":
                skip(node, "info", deep=False)
                for k in node["kids"]:
                    node_item(k, ctx)
            else:
                skip(node, "scratch")

    roots = tree(items)
    ctx = {"project": None, "date": None}
    for pos, node in enumerate(roots):
        it = node["it"]
        text = clean(it.get("text"))
        if it.get("kind") == "divider":
            ctx = {"project": None, "date": None}
            continue
        if it.get("done"):
            skip(node, "done")
            continue
        if it.get("kind") != "heading":
            node_item(node, ctx)
            continue
        # ---- headings
        open_kids = [k for k in node["kids"] if not k["it"].get("done")]
        if TIME_HEADING.search(text):
            kid_dues = [n["it"].get("due_iso") for k in node["kids"] for n in walk(k) if n["it"].get("due_iso")]
            after = next_level0_lines(roots, pos)
            after_dues = [n["it"].get("due_iso") for n in after if n["it"].get("due_iso")]
            ctx = {"project": ctx["project"], "date": it.get("due_iso") or (kid_dues or after_dues or [for_date])[0]}
            skip(node, "heading", deep=False)
            for k in node["kids"]:
                node_item(k, ctx)
        elif project_of(text, projects) and open_kids:
            # a course/project heading ("SIOT" / L> Software section): the project of the lines under it, each its own
            # to-do. Will, 9 Dec: "SIOT was the parent ... Software section is the subtask".
            ctx = {"project": project_of(text, projects), "date": ctx["date"]}
            skip(node, "heading", deep=False)
            for k in node["kids"]:
                node_item(k, ctx)
        elif open_kids:
            add(node, text, ctx)
        elif node["kids"]:                                   # every sub-item done: the group is done
            skip(node, "done")
        elif next_level0_lines(roots, pos):
            ctx = {"project": None if GENERIC_GROUP.match(text) else (project_of(text, projects) or text), "date": ctx["date"]}
            skip(node, "heading", deep=False)
        elif purpose in ("notes",) or action_of(it) == "info":
            skip(node, "info", deep=False)
        else:                                                # a lone line on a to-do note: a task
            add(node, text, ctx, kids=False)
    return res
