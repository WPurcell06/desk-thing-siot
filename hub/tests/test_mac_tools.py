"""Tests for the Mac-side tools: the labelling tool's parser and envelopes, and the activity logger's envelope wrapper."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
import envelope  # noqa: E402
import label  # noqa: E402
import mac_activity_log as mac  # noqa: E402
import calendar_snapshot as cal  # noqa: E402

NOW = 1_800_000_000.0


class TestLabelParse(unittest.TestCase):
    def test_states(self):
        for key, state in (("w", "working"), ("b", "break"), ("a", "away"), ("m", "meeting")):
            a = label.parse(key, NOW)
            self.assertEqual((a["kind"], a["state"], a["ts"]), ("state", state, NOW))

    def test_backdate(self):
        a = label.parse("w 10", NOW)
        self.assertEqual(a["ts"], NOW - 600)
        self.assertEqual(a["ago_min"], 10.0)

    def test_note_and_undo_and_blank(self):
        self.assertEqual(label.parse("n ceiling light off", NOW)["note"], "ceiling light off")
        self.assertEqual(label.parse("u", NOW)["kind"], "undo")
        self.assertIsNone(label.parse("   ", NOW))

    def test_bad_input_gives_a_message(self):
        for bad in ("x", "w soon", "w -5", "w 99999", "n"):
            with self.assertRaises(ValueError):
                label.parse(bad, NOW)

    def test_case_insensitive(self):
        self.assertEqual(label.parse("W 5", NOW)["state"], "working")


class TestLabelEnvelope(unittest.TestCase):
    def test_envelopes_are_valid(self):
        for line in ("w", "b 3", "n hello", "a"):
            env = label.build(label.parse(line, NOW), 4, "week1")
            self.assertEqual(envelope.validate(env), [], line)
            self.assertEqual((env["source"], env["signal"]), ("label", "label"))
        und = label.build(label.parse("u", NOW), 5, "week1", withdraws=4)
        self.assertEqual(envelope.validate(und), [])
        self.assertEqual(und["value"]["withdraws"], 4)

    def test_current_state_skips_withdrawn_and_uses_label_time(self):
        evs = [label.build(label.parse("w", NOW), 0, "r"),
               label.build(label.parse("a", NOW + 100), 1, "r"),
               label.build(label.parse("b 0", NOW + 50), 2, "r")]
        self.assertEqual(label.current_state(evs)["value"]["state"], "away")
        evs.append(label.build(label.parse("u", NOW + 200), 3, "r", withdraws=1))
        self.assertEqual(label.current_state(evs)["value"]["state"], "break")   # away withdrawn, break is the latest remaining
        self.assertIsNone(label.current_state([]))

    def test_read_all_and_last_seq_roundtrip(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "labels-20261117.jsonl"), "w") as fh:
            for i in range(3):
                fh.write(envelope.dumps(label.build(label.parse("w", NOW + i), i, "r")) + "\n")
        evs = label.read_all(d)
        self.assertEqual([e["seq"] for e in evs], [0, 1, 2])
        self.assertEqual(mac.last_seq(d), 2)
        self.assertEqual(mac.last_seq(os.path.join(d, "missing")), -1)


class TestMacEnvelope(unittest.TestCase):
    def test_row_wrapped_in_a_valid_envelope(self):
        row = {"ts": NOW, "iso": "x", "seq": 3, "category": "coding", "idle_s": 1.5, "idle": False, "gap_s": 5.0}
        env = mac.to_envelope(row, 3, "week1")
        self.assertEqual(envelope.validate(env), [])
        self.assertEqual(env["value"]["category"], "coding")
        self.assertEqual(env["meta"]["run_id"], "week1")
        self.assertNotIn("app", env["value"])          # app names are dropped by default

    def test_inferred_state(self):
        self.assertEqual(mac.infer_state(5.0, False, False), "working")
        self.assertEqual(mac.infer_state(900.0, False, False), "idle")
        self.assertEqual(mac.infer_state(300.0, False, False), "working")        # short idle, no media: assumed still working
        self.assertEqual(mac.infer_state(300.0, False, False, True), "watching")  # no input, media playing
        self.assertEqual(mac.infer_state(3.0, False, False, True), "working")     # typing wins over media
        self.assertEqual(mac.infer_state(900.0, True, False), "meeting")
        self.assertEqual(mac.infer_state(2.0, True, True), "away")
        self.assertEqual(mac.infer_state(None, None, None), "unknown")

    def test_inferred_fields_reach_the_envelope(self):
        row = {"ts": NOW, "seq": 0, "category": "coding", "idle_s": 1.0, "idle": False, "gap_s": None, "mic": False, "locked": False, "auto_state": "working"}
        v = mac.to_envelope(row, 0, "week1")["value"]
        self.assertEqual((v["mic"], v["locked"], v["auto_state"]), (False, False, "working"))

    def test_app_name_only_kept_when_asked(self):
        row = {"ts": NOW, "seq": 0, "category": "coding", "idle_s": 0.0, "idle": False, "gap_s": None, "app": "Terminal"}
        self.assertEqual(mac.to_envelope(row, 0, "week1")["value"]["app"], "Terminal")


class TestCalendar(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(cal.classify("Assignment", "Canvas", 0, False), "deadline")
        self.assertEqual(cal.classify("Lab 3", "Imperial", 0, False), "class")
        self.assertEqual(cal.classify("x", "Work", 2, False), "meeting")
        self.assertEqual(cal.classify("Holiday", "Holidays", 0, True), "all_day")

    def test_titles_never_leave_unless_asked(self):
        raw = [{"title": "Private dentist", "calendar": "Home", "start": 1.0, "end": 2.0, "all_day": False, "attendees": 0}]
        self.assertNotIn("title", cal.build_events(raw, "s")[0])
        self.assertEqual(cal.build_events(raw, "s", keep_titles=True)[0]["title"], "Private dentist")
        self.assertNotIn("dentist", json.dumps(cal.snapshot_envelope(cal.build_events(raw, "s"), 0, "r", (0, 1))))

    def test_coursework_allow_list_separates_work_deadlines_and_hides_other_calendar_names(self):
        raw = [{"title": "Report due", "calendar": "Imperial", "start": 1.0, "end": 2.0, "all_day": False, "attendees": 0},
               {"title": "Launch due", "calendar": "Apptrak deadlines and interviews", "start": 3.0, "end": 4.0, "all_day": False, "attendees": 0}]
        evs = cal.build_events(raw, "s", coursework=["imperial", "canvas"])
        self.assertEqual((evs[0]["kind"], evs[0]["calendar"]), ("deadline", "Imperial"))
        self.assertEqual(evs[1]["kind"], "other_deadline")
        self.assertTrue(evs[1]["calendar"].startswith("other-"))
        self.assertNotIn("Apptrak", json.dumps(evs))

    def test_snapshot_envelope_valid(self):
        env = cal.snapshot_envelope([], 0, "week1", (0, 1))
        self.assertEqual(envelope.validate(env), [])


if __name__ == "__main__":
    unittest.main()
