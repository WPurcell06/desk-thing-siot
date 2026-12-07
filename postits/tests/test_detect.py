"""Post-it detector on synthetic desk photos (no camera needed)."""
import os
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import detect  # noqa: E402

RNG = np.random.default_rng(1)


def desk(w=640, h=480, colour=(60, 90, 120)):
    img = np.zeros((h, w, 3), np.uint8) + np.array(colour, np.uint8)
    img = cv2.add(img, RNG.integers(0, 25, (h, w, 3), dtype=np.uint8))
    cv2.rectangle(img, (20, 380), (200, 470), (40, 40, 40), -1)            # a dark object (keyboard corner)
    return img


def note(img, quad, bgr=(80, 230, 250)):
    cv2.fillConvexPoly(img, np.int32(quad), bgr)
    c = np.mean(quad, axis=0)
    for i in range(4):                                                        # handwriting strokes
        y = int(c[1] - 40 + i * 25)
        cv2.line(img, (int(c[0] - 60), y), (int(c[0] + 50), y + 4), (30, 30, 30), 3)
    return img


def err(det, quad):
    return float(np.max(np.linalg.norm(np.array(det["corners"]) - detect.order(quad), axis=1)))


class T(unittest.TestCase):
    def test_yellow_note_rotated(self):
        quad = [(250, 120), (420, 150), (395, 320), (225, 290)]
        d = detect.find(note(desk(), quad))
        self.assertIsNotNone(d)
        self.assertLess(err(d, quad), 12)

    def test_pink_note_in_perspective_and_warp_is_upright(self):
        quad = [(300, 100), (520, 120), (560, 330), (260, 300)]
        img = note(desk(), quad, bgr=(180, 120, 250))
        d = detect.find(img)
        self.assertIsNotNone(d)
        self.assertLess(err(d, quad), 15)
        crop = detect.warp(img, d["corners"], long_side=400)
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        self.assertGreater(float(np.mean(hsv[..., 1] > 70)), 0.75)          # the crop is mostly note

    def test_empty_desk_finds_nothing(self):
        self.assertIsNone(detect.find(desk()))

    def test_scale_corners(self):
        self.assertEqual(detect.scale_corners([[160, 120]], (320, 240), (2048, 1536)), [[1024.0, 768.0]])


if __name__ == "__main__":
    unittest.main()


class SteadyTest(unittest.TestCase):
    def test_hold_fires_once_then_needs_the_note_to_leave(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        import watch
        st = watch.Steady(hold_s=1.0, move_tol=0.03, min_area=0.04, gone_s=0.5)
        det = {"corners": [[100, 100], [200, 100], [200, 200], [100, 200]], "area": 0.13}
        moving = {"corners": [[130, 100], [230, 100], [230, 200], [130, 200]], "area": 0.13}
        wh = (320, 240)
        states = [st.update(det, wh, t / 10) for t in range(0, 13)]
        self.assertEqual(states.count("fire"), 1)
        self.assertEqual(states[-1], "wait")                     # still held after firing: no second photo
        self.assertEqual(st.update(moving, wh, 1.4), "wait")
        self.assertEqual(st.update(None, wh, 1.5), "none")
        st.update(None, wh, 2.1)                                  # gone long enough: re-armed
        self.assertEqual(st.update(det, wh, 2.2), "seen")
        self.assertEqual(st.update(det, wh, 2.3), "holding")

    def test_small_or_moving_notes_never_fire(self):
        import watch
        st = watch.Steady(hold_s=0.5)
        tiny = {"corners": [[0, 0], [5, 0], [5, 5], [0, 5]], "area": 0.001}
        self.assertNotIn("fire", [st.update(tiny, (320, 240), t / 10) for t in range(20)])
        st2 = watch.Steady(hold_s=0.5)
        out = []
        for t in range(20):
            x = 100 + 20 * (t % 2)
            out.append(st2.update({"corners": [[x, 100], [x + 100, 100], [x + 100, 200], [x, 200]], "area": 0.13}, (320, 240), t / 10))
        self.assertNotIn("fire", out)


class RevealTest(unittest.TestCase):
    def test_cover_then_reveal_fires_after_settling(self):
        import watch
        cr = watch.CoverReveal(cover_s=0.4, settle_s=0.5)
        scene = note(desk(320, 240), [(100, 60), (220, 70), (210, 180), (95, 170)])
        dark = np.full((240, 320, 3), 12, np.uint8)
        bright = cv2.convertScaleAbs(scene, alpha=1.6)          # exposure still boosted after the dark
        seq = [(scene, 0.0), (dark, 0.2), (dark, 0.5), (dark, 0.7), (bright, 0.9), (scene, 1.1), (scene, 1.3), (scene, 1.5), (scene, 1.7), (scene, 1.9), (scene, 2.1)]
        out = [cr.update(img, t) for img, t in seq]
        self.assertEqual(out[:4], ["idle", "covered", "covered", "armed"])
        self.assertEqual(out.count("fire"), 1)
        self.assertEqual(out[-1], "idle")

    def test_brief_shadow_does_not_fire(self):
        import watch
        cr = watch.CoverReveal(cover_s=0.4, settle_s=0.5)
        scene, dark = desk(320, 240), np.full((240, 320, 3), 12, np.uint8)
        out = [cr.update(i, t) for i, t in [(scene, 0), (dark, 0.1), (scene, 0.25), (scene, 0.5), (scene, 1.2), (scene, 1.5)]]
        self.assertNotIn("fire", out)


class NoteCoverRevealTest(unittest.TestCase):
    Q = [(100, 60), (220, 70), (210, 180), (95, 170)]

    def run_seq(self, frames):
        import watch
        ncr = watch.NoteCoverReveal(remember_s=0.5, cover_s=0.2, settle_s=0.3)
        out = []
        for img, t in frames:
            out.append(ncr.update(img, detect.find(img), t))
        return out

    def hand(self, img, x0=60, x1=260):
        img = img.copy()
        cv2.rectangle(img, (x0, 40), (x1, 200), (120, 150, 200), -1)      # skin-ish block over the note
        return img

    def test_cover_and_reveal_same_note_fires_once(self):
        scene = note(desk(320, 240), self.Q)
        seq = [(scene, 0.0), (scene, 0.3), (scene, 0.6), (scene, 0.8),              # seen -> remembered
               (self.hand(scene), 1.0), (self.hand(scene), 1.3), (self.hand(scene), 1.6),  # covered
               (scene, 1.9), (scene, 2.1), (scene, 2.3), (scene, 2.5)]            # revealed, settles, fires
        out = self.run_seq(seq)
        self.assertIn("ready", out)
        self.assertIn("covered", out)
        self.assertIn("revealed", out)
        self.assertEqual(out.count("fire"), 1)

    def test_note_removed_while_covered_does_not_fire(self):
        scene, empty = note(desk(320, 240), self.Q), desk(320, 240)
        seq = [(scene, 0.0), (scene, 0.3), (scene, 0.6), (scene, 0.8),
               (self.hand(scene), 1.0), (self.hand(scene), 1.3), (self.hand(empty), 1.6),
               (empty, 1.9), (empty, 2.2), (empty, 2.5)]
        self.assertNotIn("fire", self.run_seq(seq))

    def test_note_in_another_place_does_not_fire(self):
        scene = note(desk(320, 240), self.Q)
        moved = note(desk(320, 240), [(x + 0, y + 0) for x, y in [(10, 10), (90, 12), (88, 90), (8, 88)]])
        seq = [(scene, 0.0), (scene, 0.3), (scene, 0.6), (scene, 0.8),
               (self.hand(scene), 1.0), (self.hand(scene), 1.3), (moved, 1.6), (moved, 1.9), (moved, 2.2)]
        self.assertNotIn("fire", self.run_seq(seq))


class TapGestureTest(unittest.TestCase):
    Q = [(100, 60), (220, 70), (210, 180), (95, 170)]

    def setup(self):
        import watch
        ncr = watch.NoteCoverReveal(remember_s=0.3)
        scene = note(desk(320, 240), self.Q)
        for t in (0.0, 0.2, 0.4, 0.6):
            ncr.update(scene, detect.find(scene), t)
        self.assertIsNotNone(ncr.mem)
        finger = scene.copy()
        cv2.rectangle(finger, (140, 100), (165, 230), (120, 150, 200), -1)
        return watch, ncr, scene, finger, cv2.GaussianBlur(scene, (7, 7), 0)

    def run_frames(self, watch, ncr, tg, bg, frames):
        out = []
        for img, t in frames:
            ncr.update(img, detect.find(img), t)
            out.append(tg.frame(ncr, watch.fg_over_note(img, bg, ncr.mem), t))
        return out

    def test_finger_on_note_at_the_knock_fires_after_hand_leaves(self):
        watch, ncr, scene, finger, bg = self.setup()
        tg = watch.TapGesture(window_s=0.5, settle_s=0.2)
        tg.tap(1.0)                                              # knock heard at t=1.0
        out = self.run_frames(watch, ncr, tg, bg, [(finger, 0.8), (finger, 1.05), (scene, 1.6), (scene, 1.8),
                                                    (scene, 2.0), (scene, 2.2)])
        self.assertIn("accepted", out)
        self.assertEqual(out.count("fire"), 1)

    def test_finger_on_note_but_not_at_the_knock_is_ignored(self):
        watch, ncr, scene, finger, bg = self.setup()
        tg = watch.TapGesture(window_s=0.5)
        tg.tap(3.0)                                              # knock long after the finger was there
        out = self.run_frames(watch, ncr, tg, bg, [(finger, 1.0), (scene, 2.0), (scene, 2.8), (scene, 3.2), (scene, 3.6)])
        self.assertIn("rejected", out)
        self.assertNotIn("fire", out)

    def test_finger_seen_late_because_the_preview_lags_still_counts(self):
        import watch
        ncr = watch.NoteCoverReveal(remember_s=0.3)
        scene = note(desk(320, 240), self.Q)
        for t in (0.0, 0.2, 0.4, 0.6):
            ncr.update(scene, detect.find(scene), t)
        tg = watch.TapGesture()                                  # default: 0.5 s before, 1.2 s after
        tg.tap(1.0)
        out = [tg.frame(ncr, 0.0, t, finger=f, hand=f) for t, f in ((0.9, False), (1.3, False), (1.9, True), (2.3, False))]
        self.assertIn("accepted", out)

    def test_new_shape_over_the_note_counts_but_a_mug_that_was_already_there_does_not(self):
        import watch
        ncr = watch.NoteCoverReveal(remember_s=0.3)
        scene = note(desk(320, 240), self.Q)
        for t in (0.0, 0.2, 0.4, 0.6):
            ncr.update(scene, detect.find(scene), t)
        tg = watch.TapGesture()
        for t, fg in [(t, 0.0) for t in (-1.0, -0.8)]:
            tg.frame(ncr, fg, t, finger=False, hand=False)
        tg.tap(1.0)
        out = [tg.frame(ncr, fg, t, finger=False, hand=False) for t, fg in ((1.2, 0.2), (2.3, 0.0))]
        self.assertIn("accepted", out)
        self.assertEqual(tg.evidence, "shape over the note")
        tg2 = watch.TapGesture()
        for t in (-1.0, -0.8):
            tg2.frame(ncr, 0.2, t, finger=False, hand=False)       # already covered before the tap
        tg2.tap(1.0)
        out2 = [tg2.frame(ncr, 0.2, t, finger=False, hand=False) for t in (1.2, 2.3)]
        self.assertIn("rejected", out2)

    def test_tap_without_a_note_is_ignored(self):
        import watch
        ncr = watch.NoteCoverReveal()
        tg = watch.TapGesture(window_s=0.5)
        tg.tap(1.0)
        self.assertEqual(tg.frame(ncr, 0.0, 1.6), "rejected")


class PresenceTest(unittest.TestCase):
    def test_presence_needs_a_close_target_with_energy_in_a_fresh_frame(self):
        import watch
        p = watch.Presence(max_cm=150, min_move=15, min_still=30)
        self.assertTrue(p.decide(83, 59, 100, 0.5)[0])
        self.assertFalse(p.decide(83, 59, 100, 10)[0])           # stale radar
        self.assertFalse(p.decide(320, 59, 100, 0.5)[0])         # someone across the room
        self.assertFalse(p.decide(83, 3, 5, 0.5)[0])             # stuck flag, no energy
        self.assertFalse(p.decide(None, None, None, 0.5)[0])

    def test_finger_flag_drives_the_tap_window(self):
        import watch
        ncr = watch.NoteCoverReveal(remember_s=0.3)
        scene = note(desk(320, 240), [(100, 60), (220, 70), (210, 180), (95, 170)])
        for t in (0.0, 0.2, 0.4, 0.6):
            ncr.update(scene, detect.find(scene), t)
        tg = watch.TapGesture(window_s=0.5)
        tg.tap(1.0)
        out = [tg.frame(ncr, 0.0, t, finger=f) for t, f in ((0.9, True), (1.6, False))]
        self.assertIn("accepted", out)
        tg2 = watch.TapGesture(window_s=0.5)
        tg2.tap(1.0)
        out2 = [tg2.frame(ncr, 0.5, t, finger=False) for t in (0.9, 1.6)]   # something over it, but no fingertip
        self.assertIn("rejected", out2)


class UprightTest(unittest.TestCase):
    def note(self):
        img = np.zeros((600, 600, 3), np.uint8) + np.array((150, 230, 245), np.uint8)
        for i, t in enumerate(["Monday", "email Tom about lab", "SIOT", "skills -> docs", "Lorraine"]):
            cv2.putText(img, t, (40, 90 + i * 95), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (40, 40, 40), 3)
        return img

    def test_turns_any_quarter_back_upright(self):
        base = self.note()
        for code, want in [(None, 0), (cv2.ROTATE_180, 180), (cv2.ROTATE_90_CLOCKWISE, 270), (cv2.ROTATE_90_COUNTERCLOCKWISE, 90)]:
            im = base if code is None else cv2.rotate(base, code)
            out, turned, _ = detect.upright(im)
            self.assertEqual(turned, want, code)
            self.assertLess(float(np.abs(out.astype(int) - base.astype(int)).mean()), 1.0, code)
