"""Offline tests for the post-it pipeline (no API calls)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import common  # noqa: E402
import style_profile  # noqa: E402
import evaluate  # noqa: E402


class T(unittest.TestCase):
    def test_item_lines_round_trip(self):
        text = "# SIOT\n[ ] finish report #SIOT @Thu !high\n[x] flash fw 0.3\n- radar res 0.2 m"
        items = common.lines_to_items(text)
        self.assertEqual([i["kind"] for i in items], ["heading", "todo", "todo", "note"])
        self.assertEqual(items[1]["project"], "SIOT")
        self.assertEqual(items[1]["due"], "Thu")
        self.assertEqual(items[1]["priority"], "high")
        self.assertTrue(items[2]["done"])
        self.assertEqual(common.lines_to_items(common.items_to_lines(items)), items)

    def test_due_date_and_action_syntax(self):
        items = common.lines_to_items("# Mon\n[ ] email Tom @2026-12-14\n[ ] lab mtg 3pm >event\n- room 405")
        self.assertEqual(items[1]["due_iso"], "2026-12-14")
        self.assertIsNone(items[1]["due"])
        self.assertEqual(items[2]["action"], "event")
        self.assertEqual([common.action_of(i) for i in items], ["ignore", "task", "event", "info"])
        self.assertEqual(common.lines_to_items(common.items_to_lines(items)), items)

    def test_plan_uses_the_notes_day(self):
        # the label says the note is for Monday; the model put the date on each line: same plan
        lab = {"transcription": "Mon\nemail Tom\nlab mtg 3pm", "meaning": {"purpose": "todo_list", "for_date": "2026-12-14"},
               "items": common.lines_to_items("# Mon\n[ ] email Tom\n[ ] lab mtg 3pm >event")}
        pred = {"transcription": "Mon\nemail Tim\nlab mtg 3pm", "purpose": "todo_list", "for_date": "2026-12-14",
                "items": [{"kind": "heading", "text": "Mon", "action": "ignore"},
                          {"kind": "todo", "text": "email Tim", "due_iso": "2026-12-14", "action": "task"},
                          {"kind": "todo", "text": "lab mtg 3pm", "due_iso": "2026-12-14", "action": "task"}]}
        s = evaluate.score(pred, lab)
        self.assertEqual(s["due_acc"], 1)
        self.assertAlmostEqual(s["action_acc"], 2 / 3)
        self.assertAlmostEqual(s["plan_f1"], 0.5)          # email found (misread Tim is close enough); the event was not
        self.assertEqual(s["purpose_ok"], 1)

    def test_sections(self):
        lab = common.lines_to_items("# software design\n[ ] stack -> where processing?\n[ ] -> where software sits\n---\n[ ] Discussion\n[ ] Limitations")
        self.assertEqual([i["kind"] for i in lab][3], "divider")
        self.assertEqual(common.sections(lab), [0, 0, 0, 1, 1, 1])
        self.assertEqual(common.lines_to_items(common.items_to_lines(lab)), lab)
        flat = [dict(i) for i in lab if i["kind"] != "divider"]            # reader missed the drawn line
        self.assertAlmostEqual(evaluate.section_acc(flat, lab), 3 / 5)
        self.assertEqual(evaluate.section_acc(lab, lab), 1)

    def test_sub_items(self):
        lab = common.lines_to_items("[ ] Radar\n  [ ] compute\n    [ ] cores\n[ ] gym")
        self.assertEqual([i["level"] for i in lab], [0, 1, 2, 0])
        self.assertEqual(common.lines_to_items(common.items_to_lines(lab)), lab)
        flat = [dict(i, level=0, text="-> " + i["text"] if i["level"] else i["text"]) for i in lab]
        self.assertAlmostEqual(evaluate.level_acc(flat, lab), 0.5)
        self.assertEqual(evaluate.level_acc(lab, lab), 1)

    def test_empty_note_scores_invention(self):
        lab = {"transcription": "", "items": []}
        self.assertEqual(evaluate.score({"transcription": "", "items": []}, lab)["invented"], 0)
        s = evaluate.score({"transcription": "Tues 15th", "items": [{"kind": "todo", "text": "x", "action": "task"}]}, lab)
        self.assertEqual((s["invented"], s["plan_f1"]), (1, 0))

    def test_error_rates(self):
        self.assertEqual(common.cer("abc", "abc"), 0)
        self.assertAlmostEqual(common.cer("abd", "abc"), 1 / 3)
        self.assertEqual(common.wer("Email  Tom", "email tom"), 0)

    def test_profile_learns_misreads_and_holds_out(self):
        labels = [{"file": "a.jpg", "transcription": "book lab w/ Tom\n- tmrw", "items": [{"kind": "todo", "project": "SIOT"}]},
                  {"file": "b.jpg", "transcription": "ring lab", "items": []}]
        results = [{"file": "a.jpg", "arm": "baseline", "ok": True, "out": {"transcription": "book lob w/ Tom\n- tmrw"}}]
        p = style_profile.build(labels, results)
        self.assertIn(["lob", "lab", 1], p["misreads"])
        self.assertEqual(p["projects"], ["SIOT"])
        held = style_profile.build(labels, results, exclude="a.jpg")
        self.assertEqual(held["n_labels"], 1)
        self.assertEqual(held["misreads"], [])
        self.assertIn("lob", style_profile.as_prompt(p))
        self.assertEqual(style_profile.as_prompt({"n_labels": 0}), "")

    def test_score(self):
        s = evaluate.score({"transcription": "a\nb", "items": [{"kind": "todo", "done": True}]},
                           {"transcription": "a\nc", "items": [{"kind": "todo", "done": False}]})
        self.assertEqual(s["exact_lines"], 0.5)
        self.assertEqual(s["kind_acc"], 1)
        self.assertEqual(s["done_acc"], 0)


if __name__ == "__main__":
    unittest.main()
