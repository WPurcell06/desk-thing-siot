"""todos.normalize: reading -> to-dos. Runs over every usable label plus fixed cases (no Claude calls).

    uv run --no-project --with jsonschema python -m unittest postits/tests/test_todos.py
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import todos  # noqa: E402

DATA = os.environ.get("POSTITS_DATA", os.path.join(HERE, "..", "data"))
LABELS = os.path.join(DATA, "labels.jsonl")
SCHEMA = json.load(open(os.path.join(HERE, "..", "todos.schema.json")))

try:
    import jsonschema
except ImportError:  # the schema check is skipped without it; everything else still runs
    jsonschema = None


def labels():
    last = {}
    if os.path.exists(LABELS):
        for line in open(LABELS, encoding='utf-8'):
            r = json.loads(line)
            last[r["file"]] = r
    return [r for r in last.values() if not r.get("not_postit") and not r.get("dup_of")]


def item(text, kind="todo", level=0, done=False, action=None, due_iso=None, project=None, priority=None):
    return {"text": text, "kind": kind, "level": level, "done": done, "action": action, "due": None,
            "due_iso": due_iso, "project": project, "priority": priority}


def read(items, purpose="todo_list", transcription=None, **kw):
    out = {"is_postit": True, "items": items, "purpose": purpose, "for_date": None, "summary": "",
           "transcription": transcription or "\n".join(i["text"] for i in items)}
    return {"file": "snap-test.jpg", "model": "test", "out": dict(out, **kw)}


# The 21:28:14 photo of 9 Dec, as the dashboard read it (prompt p3, Sonnet): crossed-out "Test", then "Software Section".
SOFTWARE_SECTION = read([item("Test", "note", done=True, action="ignore"),
                         item("Software Section", "heading", action="ignore")],
                        transcription="Test\nSoftware\nSection")


class Rules(unittest.TestCase):
    def check(self, res):
        if jsonschema:
            jsonschema.validate(res, SCHEMA)
        return res

    def test_crossed_out_test_and_software_section(self):
        r = self.check(todos.normalize(SOFTWARE_SECTION))
        self.assertEqual([t["title"] for t in r["todos"]], ["Software Section"])
        self.assertEqual([(s["text"], s["reason"]) for s in r["skipped"]], [("Test", "done")])

    def test_same_note_with_p4_kinds(self):
        r = self.check(todos.normalize(read([item("Test", "todo", done=True, action="ignore"),
                                             item("Software Section", "todo", action="task")],
                                            transcription="Test\nSoftware\nSection")))
        self.assertEqual([t["title"] for t in r["todos"]], ["Software Section"])
        self.assertEqual(r["note_id"], todos.normalize(SOFTWARE_SECTION)["note_id"])   # same writing, same id

    def test_project_heading_is_the_project_not_the_todo(self):
        # 9 Dec 21:59, as Sonnet read it: "SIOT" / "L> Software section". SIOT is the coursework, the line is the task.
        r = self.check(todos.normalize(read([item("SIOT", "heading", action="ignore", project="SIOT"),
                                             item("Software section", level=1, action="task", project="SIOT")],
                                            purpose="reminder", transcription="SIOT\nL> Software section")))
        self.assertEqual([(t["title"], t["project"], t["checklist"]) for t in r["todos"]], [("Software section", "SIOT", [])])
        self.assertEqual([(s["text"], s["reason"]) for s in r["skipped"]], [("SIOT", "heading")])

    def test_project_heading_aliases_and_steps(self):
        r = self.check(todos.normalize(read([item("I+E:", "heading"), item("slides", level=1), item("send deck", level=2),
                                             item("submission", level=1)])))
        self.assertEqual([(t["title"], t["project"], t["checklist"]) for t in r["todos"]],
                         [("slides", "I&E", ["send deck"]), ("submission", "I&E", [])])

    def test_heading_with_subitems_is_one_todo(self):
        r = self.check(todos.normalize(read([item("Groceries:", "heading"), item("eggs", level=1),
                                             item("rice", level=1, done=True), item("coffee", level=1)])))
        self.assertEqual(len(r["todos"]), 1)
        self.assertEqual(r["todos"][0]["title"], "Groceries")
        self.assertEqual(r["todos"][0]["checklist"], ["eggs", "coffee"])
        self.assertIn(("rice", "done"), [(s["text"], s["reason"]) for s in r["skipped"]])

    def test_day_heading_dates_each_line(self):
        r = self.check(todos.normalize(read([item("Mon", "heading"), item("gym 5pm", level=1, due_iso="2026-12-14"),
                                             item("laundry", level=1, due_iso="2026-12-14")])))
        self.assertEqual([(t["title"], t["due"]) for t in r["todos"]], [("gym 5pm", "2026-12-14"), ("laundry", "2026-12-14")])
        self.assertEqual(r["todos"][0]["time"], "5pm")

    def test_day_heading_reaches_level0_lines_without_dates(self):
        r = self.check(todos.normalize(read([item("Tues", "heading", due_iso="2026-12-15"), item("lab"), item("dinner")])))
        self.assertEqual([t["due"] for t in r["todos"]], ["2026-12-15", "2026-12-15"])

    def test_group_label_becomes_project(self):
        r = self.check(todos.normalize(read([item("Ethics form", "heading"), item("ref 114", "note"), item("sign it"),
                                             item("---", "divider"), item("other")])))
        self.assertEqual([(t["title"], t["project"]) for t in r["todos"]], [("sign it", "Ethics form"), ("other", None)])
        self.assertIn(("ref 114", "info"), [(s["text"], s["reason"]) for s in r["skipped"]])

    def test_generic_todos_heading_gives_no_project(self):
        r = self.check(todos.normalize(read([item("TODOS", "heading"), item("Futures")])))
        self.assertEqual(r["todos"][0]["project"], None)

    def test_done_parent_drops_its_children(self):
        r = self.check(todos.normalize(read([item("Report", done=True), item("figures", level=1), item("Email Sam")])))
        self.assertEqual([t["title"] for t in r["todos"]], ["Email Sam"])

    def test_scratch_and_info_notes_add_nothing(self):
        self.assertEqual(todos.normalize(read([item("12 x 4 = 48", "note")], purpose="scratch"))["todos"], [])
        self.assertEqual(todos.normalize(read([item("wifi pw on fridge", "note")], purpose="notes"))["todos"], [])
        self.assertEqual(todos.normalize(read([], purpose="other", is_postit=False))["todos"], [])

    def test_lone_heading_on_notes_page_is_info(self):
        r = todos.normalize(read([item("Product management", "heading")], purpose="notes"))
        self.assertEqual(r["todos"], [])

    def test_priority_and_event(self):
        r = self.check(todos.normalize(read([item("pay rent", priority="high"), item("3pm call", action="event")])))
        self.assertEqual([(t["priority"], t["kind"], t["time"]) for t in r["todos"]], [("high", "task", None), (None, "event", "3pm")])


class Labels(unittest.TestCase):
    """Sanity over every usable label: the to-dos follow from what Will wrote, item by item."""

    def test_all_labels(self):
        ls = labels()
        if not ls:
            self.skipTest("no labels.jsonl here")
        self.assertGreaterEqual(len(ls), 35)
        for lab in ls:
            with self.subTest(note=lab["file"]):
                items = lab["items"]
                r = todos.normalize(lab)
                if jsonschema:
                    jsonschema.validate(r, SCHEMA)
                used = [i for t in r["todos"] for i in t["source_items"]]
                skipped = [s["source_item"] for s in r["skipped"]]
                self.assertEqual(len(used), len(set(used)), "an item used twice")
                for i in used:                                         # never a done item, never a divider
                    self.assertFalse(items[i].get("done"), items[i]["text"])
                    self.assertNotEqual(items[i].get("kind"), "divider")
                for i, it in enumerate(items):                         # every written item is accounted for
                    if it.get("kind") == "divider" or not todos.clean(it.get("text")):
                        continue
                    self.assertTrue(i in used or i in skipped, "item %d %r neither used nor skipped" % (i, it["text"]))
                purpose = (lab.get("meaning") or {}).get("purpose")
                open_tasks = [i for i, it in enumerate(items) if not it.get("done") and int(it.get("level") or 0) == 0
                              and it.get("kind") == "todo" and todos.action_of(it) in ("task", "event")]
                if purpose == "scratch":
                    self.assertEqual(r["todos"], [])
                else:                                                  # every open top-level task is a to-do title
                    titles = {t["source_items"][0] for t in r["todos"]}
                    for i in open_tasks:
                        self.assertIn(i, titles, items[i]["text"])
                for t in r["todos"]:                                   # dates come from the note, never invented
                    if t["due"]:
                        written = {it.get("due_iso") for it in items} | {(lab.get("meaning") or {}).get("for_date")}
                        self.assertIn(t["due"], written)

    def test_label_totals(self):
        ls = labels()
        if not ls:
            self.skipTest("no labels.jsonl here")
        n = sum(len(todos.normalize(lab)["todos"]) for lab in ls)
        empty = sum(1 for lab in ls if not todos.normalize(lab)["todos"])
        print("\n%d labelled notes -> %d to-dos; %d notes add nothing" % (len(ls), n, empty))


if __name__ == "__main__":
    unittest.main()
