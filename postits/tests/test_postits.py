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
