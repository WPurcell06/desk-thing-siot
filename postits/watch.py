# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["opencv-python-headless>=4.9", "numpy>=1.26", "mediapipe>=0.10.14"]
# ///
"""Gesture capture, two gestures (either works unless --gesture picks one):
  hold     hold a post-it up to the camera and keep it still (~1.2 s)
  reveal   with a note in view, cover it with your hand, then take your hand away: when the same note is back in
           about the same place and the picture is still, the photo is taken (good for a note stuck where the servo is
           aimed: no need to pick it up)
  tap      tap the note twice with a finger: the mic on the camera board (fw 0.4.0) hears the double knock, and the
           photo is taken if a note is in view and a hand was over it just then, once the hand has gone again
  lens     the older gesture: cover the whole lens, then uncover it
--view (on by default, http://127.0.0.1:8793) shows the live preview with what the watcher sees drawn on it.

Runs on the Mac or NAS, not on the Pi. It pulls the recorder's low-res preview (QVGA, ~4 fps), finds the post-it with
OpenCV (detect.py), and when the same note has been held steady for --hold seconds it asks the recorder for a full-res
still (tag postit, trigger hold, the note's corners as a crop hint). It then waits for the note to leave the view
before it can fire again, so one hold = one photo.

The recorder's API only listens on the Pi itself, so --pi opens an SSH tunnel to it (same key as the deploy scripts).
The camera stays on while this runs (the preview keeps it awake); Ctrl+C stops it and the camera switches itself off
about 20 s later.

    uv run postits/watch.py --pi pi@deskpi.local            # watch and capture
    uv run postits/watch.py --pi pi@deskpi.local --dry-run  # only show detections
"""
import argparse
import collections
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detect  # noqa: E402


class Steady:
    """Decides when a detected note has been held still long enough, and re-arms once it has gone."""

    def __init__(self, hold_s=1.2, move_tol=0.03, min_area=0.04, gone_s=1.0):
        self.hold_s, self.move_tol, self.min_area, self.gone_s = hold_s, move_tol, min_area, gone_s
        self.prev, self.since, self.armed, self.last_seen = None, None, True, 0.0

    def update(self, det, wh, now):
        """det from detect.find on a frame of size wh. Returns 'fire', 'holding', 'seen', 'wait' or 'none'."""
        if det is None or det["area"] < self.min_area:
            if not self.armed and now - self.last_seen >= self.gone_s:
                self.armed = True                       # the note left the view: ready for the next one
            self.prev, self.since = None, None
            return "none"
        self.last_seen = now
        q = np.array(det["corners"]) / np.array(wh, dtype=float)
        moved = float(np.max(np.linalg.norm(q - self.prev, axis=1))) if self.prev is not None else 1.0
        self.prev = q
        if not self.armed:
            return "wait"
        if moved > self.move_tol:
            self.since = now
            return "seen"
        if self.since is None:
            self.since = now
        if now - self.since >= self.hold_s:
            self.armed, self.since = False, None
            return "fire"
        return "holding"


class CoverReveal:
    """Cover the lens, then uncover it: fires once the uncovered view has stopped changing."""

    def __init__(self, cover_s=0.4, settle_s=0.5, max_wait_s=4.0):
        self.cover_s, self.settle_s, self.max_wait_s = cover_s, settle_s, max_wait_s
        self.state, self.t, self.prev, self.still_since = "idle", 0.0, None, None

    @staticmethod
    def covered(gray):
        """A hand on the lens: very dark, or a nearly featureless blur."""
        return float(gray.mean()) < 35 or float(gray.std()) < 12

    def update(self, img, now):
        """img: BGR frame. Returns 'covered', 'armed', 'settling', 'fire' or 'idle'."""
        g = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (80, 60), interpolation=cv2.INTER_AREA).astype(np.float32)
        cov = self.covered(g)
        moved = float(np.mean(np.abs(g - self.prev))) if self.prev is not None else 99.0
        self.prev = g
        if cov:
            if self.state not in ("covered", "armed"):
                self.state, self.t = "covered", now
            elif self.state == "covered" and now - self.t >= self.cover_s:
                self.state = "armed"
            return self.state
        if self.state == "armed":                       # just uncovered: wait for exposure and hand to settle
            self.state, self.t, self.still_since = "settling", now, None
            return "settling"
        if self.state == "settling":
            if moved < 4.0:
                self.still_since = self.still_since or now
                if now - self.still_since >= self.settle_s:
                    self.state = "idle"
                    return "fire"
            else:
                self.still_since = None
            if now - self.t > self.max_wait_s:          # never settled (someone moving in view): give up
                self.state = "idle"
            return "settling"
        self.state = "idle"
        return "idle"


class NoteCoverReveal:
    """The note gesture: a post-it is in view, a hand covers it, the hand comes away and the SAME note is in about the
    same place: take the photo. States, in order:
      idle      no note in view
      seen      a note is in view; it must stay put for remember_s before we trust it
      ready     note remembered (its outline and colour); now waiting for a hand to cover it
      covered   less than cover_frac of the remembered outline still shows the note's colour, for at least cover_s
      revealed  the note's colour is back over reveal_frac of the outline and a note is found in the same place
                (overlap >= same_iou); waits settle_s of a still picture, then
      fire      take the photo, then back to ready (cover and reveal again for another photo)
    A cover that lasts longer than max_cover_s, or a note that moves while 'seen', starts over."""

    def __init__(self, remember_s=0.6, cover_s=0.25, cover_frac=0.55, reveal_frac=0.8, same_iou=0.6, settle_s=0.4,
                 max_cover_s=8.0, min_area=0.03, relearn_s=0.8):
        self.remember_s, self.cover_s, self.cover_frac, self.reveal_frac = remember_s, cover_s, cover_frac, reveal_frac
        self.same_iou, self.settle_s, self.max_cover_s, self.min_area = same_iou, settle_s, max_cover_s, min_area
        self.relearn_s, self.off_since = relearn_s, None    # a finger on the note bends its outline for a moment
        self.state, self.t, self.mem, self.hue, self.base = "idle", 0.0, None, None, 1.0
        self.cand, self.prev, self.still_since, self.info = None, None, None, {}

    @staticmethod
    def _poly_mask(shape, corners):
        m = np.zeros(shape[:2], np.uint8)
        cv2.fillPoly(m, [np.int32(corners)], 255)
        return m

    @staticmethod
    def iou(a, b, shape):
        ma, mb = NoteCoverReveal._poly_mask(shape, a) > 0, NoteCoverReveal._poly_mask(shape, b) > 0
        u = np.count_nonzero(ma | mb)
        return np.count_nonzero(ma & mb) / u if u else 0.0

    def _note_pixels(self, hsv):
        """Pixels with the remembered note's colour (hue within 10, saturated, not black)."""
        hh = hsv[..., 0].astype(np.int16)
        dh = np.minimum(np.abs(hh - self.hue), 180 - np.abs(hh - self.hue))
        return (dh <= 10) & (hsv[..., 1] >= 50) & (hsv[..., 2] >= 50)

    def coverage(self, hsv):
        """Share of the remembered outline that still shows the note's colour, relative to when it was remembered."""
        m = self._poly_mask(hsv.shape, self.mem) > 0
        n = np.count_nonzero(m)
        return (np.count_nonzero(self._note_pixels(hsv) & m) / n / self.base) if n else 0.0

    def update(self, img, det, now):
        """img: BGR frame, det: detect.find(img). Returns the state ('fire' once per gesture)."""
        hsv = cv2.cvtColor(cv2.GaussianBlur(img, (5, 5), 0), cv2.COLOR_BGR2HSV)
        g = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (80, 60), interpolation=cv2.INTER_AREA).astype(np.float32)
        moved = float(np.mean(np.abs(g - self.prev))) if self.prev is not None else 99.0
        self.prev = g
        ok = det is not None and det["area"] >= self.min_area
        cov = self.coverage(hsv) if self.mem is not None else None
        same = self.iou(det["corners"], self.mem, img.shape) if (ok and self.mem is not None) else 0.0
        self.info = {"coverage": cov, "same": same, "moved": moved, "for": (now - self.t) if self.t else 0.0}
        st = self.state
        if st in ("idle", "seen"):
            if not ok:
                self.state, self.cand = "idle", None
            elif self.cand is None or self.iou(det["corners"], self.cand, img.shape) < 0.8:
                self.state, self.cand, self.t = "seen", det["corners"], now      # new or moved: start the clock
            elif now - self.t >= self.remember_s:
                self.mem, self.cand = det["corners"], None
                m = self._poly_mask(img.shape, self.mem) > 0
                self.hue = int(np.median(hsv[..., 0][m]))
                self.base = max(0.2, np.count_nonzero(self._note_pixels(hsv) & m) / max(1, np.count_nonzero(m)))
                self.state, self.t = "ready", now
        elif st == "ready":
            if cov < self.cover_frac:
                self.state, self.t = "covering", now
            elif ok and same < self.same_iou and moved < 4:                     # the note was moved: learn it again
                self.off_since = self.off_since or now                          # ...once it stays moved (not a tap)
                if now - self.off_since >= self.relearn_s:
                    self.state, self.cand, self.mem, self.t, self.off_since = "seen", det["corners"], None, now, None
            elif not ok and cov < 0.2:
                self.state, self.mem = "idle", None
            else:
                self.off_since = None
        elif st == "covering":                                                   # must stay covered for cover_s
            if cov >= self.cover_frac:
                self.state = "ready"
            elif now - self.t >= self.cover_s:
                self.state = "covered"
        elif st == "covered":
            if cov >= self.reveal_frac and ok and same >= self.same_iou:
                self.state, self.t, self.still_since = "revealed", now, None
            elif now - self.t > self.max_cover_s:
                self.state, self.mem = "idle", None                              # covered for ages: give up
        elif st == "revealed":
            if cov < self.cover_frac:
                self.state, self.t = "covered", now                               # hand came back
            elif moved < 4.0:
                self.still_since = self.still_since or now
                if now - self.still_since >= self.settle_s:
                    self.state, self.t = "ready", now
                    return "fire"
            else:
                self.still_since = None
        return self.state


class TapGesture:
    """Double tap on the note. It only counts when the mic and the camera agree: the mic hears the double knock (time t)
    and a preview frame from t - pre_s to t + post_s shows a hand on the remembered note. The window leans late because
    the preview lags the sound (frame fetch + USB + the radar lines in between): the decision waits until t + post_s.
    Camera evidence, strongest first:
      finger  a MediaPipe fingertip inside the note (outline grown a little)
      hand    any MediaPipe hand point inside the note
      shape   something new over the note (fg_over >= over_frac) that was NOT there just before (pre-tap frames): a
              finger the hand model missed, but not a mug that sits on the note: the note must have been clear at some
              point in the 8 s before the tap. In practice this is the one that works: MediaPipe finds a hand in about
              1 of 16 frames of this close, top-down, blurred view, while the share of the note covered goes
              0 -> 0.6 -> 0 cleanly across a tap.
    Then the photo is taken once the hand has gone (colour back, picture still), at most wait_s later."""

    def __init__(self, window_s=None, pre_s=0.5, post_s=1.2, settle_s=0.3, wait_s=5.0, over_frac=0.03, shape_frac=0.10,
                 stall_s=3.0, mem_s=8.0):
        if window_s is not None:                            # old symmetric form (tests)
            pre_s = post_s = window_s
        self.pre_s, self.post_s, self.settle_s, self.wait_s, self.over_frac = pre_s, post_s, settle_s, wait_s, over_frac
        self.shape_frac, self.stall_s, self.mem_s = shape_frac, stall_s, mem_s
        self.window_s = post_s
        self.hist = collections.deque(maxlen=160)         # (t, finger, hand, fg_over): ~25 s at ~6 frames/s
        self.cand, self.pending, self.still_since, self.msg, self.evidence = None, None, None, "", None

    def frame(self, ncr, fg_over, now, finger=None, hand=None):
        """Every preview frame. finger / hand: from the hand model (None = no model: fg_over alone decides).
        Returns 'accepted' / 'rejected' (a tap was just decided), 'fire', 'gave_up', 'waiting' or None."""
        if ncr.mem is not None:
            self.hist.append((now, finger, hand, fg_over))
        if self.cand is not None and now >= self.cand + self.post_s:
            t = self.cand
            # hist only holds frames with a remembered note: a note remembered shortly before the tap counts even if
            # the finger on it has just made the detector lose it
            if not any(t - self.mem_s <= h[0] <= t + self.post_s for h in self.hist):
                self.cand = None
                self.msg = "tap heard, but no note in view: ignored"
                return "rejected"
            near = [h for h in self.hist if t - self.pre_s <= h[0] <= t + self.post_s]
            if len(near) < 2:                       # preview stalled around the tap: judge on the next frames instead
                late = [h for h in self.hist if h[0] >= t - self.pre_s][:4]
                if len(late) < 2 and now < t + self.post_s + self.stall_s:
                    return "waiting"
                near = late if len(late) >= 2 else near
            self.cand = None
            before = [h for h in self.hist if t - 8.0 <= h[0] < t - 0.2]     # the hand often hovers a few s first
            ev = None
            if any(h[1] for h in near):
                ev = "fingertip"
            elif any(h[2] for h in near):
                ev = "hand"
            elif before and max(h[3] for h in near or [(0, 0, 0, 0)]) >= self.shape_frac and \
                    min(h[3] for h in before) < self.over_frac:         # clear at some point in the last 8 s
                ev = "hand shape"
            elif finger is None and hand is None and any(h[3] >= self.over_frac for h in near) and not before:
                ev = "hand shape"                  # no hand model and no history: plain foreground test
            if ev is None:
                self.msg = "tap heard, but nothing on the note from %.1f s before to %.1f s after it (%d frames): ignored" % (
                    self.pre_s, self.post_s, len(near))
                return "rejected"
            self.evidence = ev
            self.pending, self.still_since = now, None
            self.msg = "tap tap with a %s on the note: waiting for your hand to go" % ev
            return "accepted"
        if self.pending is None:
            return None
        on = bool(finger) or bool(hand)
        cov = ncr.info.get("coverage")
        if now - self.pending > self.wait_s:
            self.pending, self.msg = None, "tap: hand never left the note, no photo"
            return "gave_up"
        if cov is not None and cov >= 0.85 and ncr.info.get("moved", 99) < 4 and fg_over < self.over_frac and not on:
            self.still_since = self.still_since or now
            if now - self.still_since >= self.settle_s:
                self.pending, self.msg = None, "tap: hand gone, note clear"
                return "fire"
        else:
            self.still_since = None
        return "waiting"

    def tap(self, t):
        """The mic heard a double tap at t (this machine's clock). Decided by frame() once t + post_s has passed."""
        self.cand = t


HAND_MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "models", "hand_landmarker.task")
TIPS = (4, 8, 12)                                       # thumb, index, middle fingertips (MediaPipe hand landmarks)


class Hands:
    """MediaPipe hand landmarker (21 points per hand, ~10 ms on a QVGA frame on the Mac). finger_on() says whether a
    fingertip is on the remembered note: the camera's half of a tap."""

    def __init__(self, model=HAND_MODEL):
        import mediapipe as mp
        from mediapipe.tasks import python as mpt
        from mediapipe.tasks.python import vision
        self.mp = mp
        self.lm = vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
            base_options=mpt.BaseOptions(model_asset_path=model), num_hands=2,
            min_hand_detection_confidence=0.3, min_hand_presence_confidence=0.3))
        self.points = []                                # per hand: 21 (x, y) in pixels

    def detect(self, img):
        h, w = img.shape[:2]
        r = self.lm.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
        self.points = [[(p.x * w, p.y * h) for p in hand] for hand in r.hand_landmarks]
        return self.points

    def finger_on(self, mem, grow=0.1):
        """True if a fingertip is inside the remembered note (outline grown by `grow` so a tap at the edge counts)."""
        if mem is None or not self.points:
            return False
        q = np.array(mem, np.float32)
        c = q.mean(axis=0)
        q = (c + (q - c) * (1 + grow)).astype(np.float32)
        return any(cv2.pointPolygonTest(q.reshape(-1, 1, 2), (float(x), float(y)), False) >= 0
                   for hand in self.points for i, (x, y) in enumerate(hand) if i in TIPS)


    def hand_on(self, mem, grow=0.25):
        """True if any hand point is inside the note (grown by `grow`)."""
        if mem is None or not self.points:
            return False
        q = np.array(mem, np.float32)
        c = q.mean(axis=0)
        q = (c + (q - c) * (1 + grow)).astype(np.float32)
        return any(cv2.pointPolygonTest(q.reshape(-1, 1, 2), (float(x), float(y)), False) >= 0
                   for hand in self.points for (x, y) in hand)


class Presence:
    """Is someone at the desk? From the radar via the recorder's /api/status. The chip's own 'presence' flag can stick
    on for days, so this asks for a target within max_cm with real energy, in a radar frame under 3 s old."""

    def __init__(self, max_cm=150, min_move=15, min_still=30):
        self.max_cm, self.min_move, self.min_still = max_cm, min_move, min_still
        self.present, self.why, self.t = False, "no radar yet", 0.0

    def update(self, api, now, every=1.0):
        if now - self.t < every:
            return self.present
        self.t = now
        try:
            _, b = http(api + "/api/status", timeout=2)
            st = json.loads(b)
            last = st.get("last") or {}
            v = lambda k: (last.get(k) or {}).get("v")
            age = st.get("now", 0) - ((last.get("dist_cm") or {}).get("t") or 0)
            self.present, self.why = self.decide(v("dist_cm"), v("energy_move"), v("energy_still"), age)
        except Exception as e:  # noqa: BLE001
            # fail open: a slow tunnel or recorder must not block photos while someone is plainly tapping the note
            self.present, self.why = True, "radar status unavailable (%s): assuming present" % type(e).__name__
        return self.present

    def decide(self, dist, move, still, age):
        if dist is None or age > 3:
            return False, "no recent radar frame"
        if dist > self.max_cm:
            return False, "nearest target %d cm away" % dist
        if (move or 0) < self.min_move and (still or 0) < self.min_still:
            return False, "target at %d cm but too little energy" % dist
        return True, "present at %d cm (move %d, still %d)" % (dist, move or 0, still or 0)


def fg_over_note(img, bg, mem):
    """Share of the remembered note's outline where the picture differs from the background (a finger, a hand)."""
    if bg is None or mem is None or bg.shape != img.shape:      # a frame of another size (e.g. right after a snap)
        return 0.0
    d = cv2.absdiff(cv2.GaussianBlur(img, (7, 7), 0), bg).max(axis=2) > 40
    m = NoteCoverReveal._poly_mask(img.shape, mem) > 0
    n = np.count_nonzero(m)
    return np.count_nonzero(d & m) / n if n else 0.0


STEPS = [("seen", "1 note in view"), ("ready", "2 remembered"), ("covered", "3 hand covers"),
         ("revealed", "4 hand away, same note"), ("tapped", "3b tap tap heard"), ("fire", "5 snap")]
COLOURS = {"idle": (150, 150, 150), "seen": (0, 200, 255), "ready": (0, 220, 0), "covering": (0, 120, 255),
           "covered": (0, 0, 255), "revealed": (255, 200, 0), "tapped": (255, 120, 0), "fire": (255, 0, 255)}


def annotate(img, det, ncr, state, bg, scale=2, hands=None, presence=None, finger=False):
    """The preview, twice the size, with what the watcher sees drawn on it: green = note found now, yellow dashed =
    the remembered note, red = moving foreground (your hand), and the gesture state."""
    out = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    hand = None
    if bg is not None:
        d = cv2.absdiff(cv2.GaussianBlur(img, (7, 7), 0), bg).max(axis=2)
        hand = cv2.morphologyEx((d > 40).astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        cnts, _ = cv2.findContours(hand, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cnts = [c for c in cnts if cv2.contourArea(c) > 0.01 * img.shape[0] * img.shape[1]]
        if cnts:
            tint = out.copy()
            cv2.drawContours(tint, [c * scale for c in cnts], -1, (0, 0, 255), -1)
            out = cv2.addWeighted(tint, 0.35, out, 0.65, 0)
            big = max(cnts, key=cv2.contourArea)
            cv2.drawContours(out, [big * scale], -1, (0, 0, 255), 2)
            x, y, _, _ = cv2.boundingRect(big)
            _label(out, "hand / motion", (x * scale, y * scale + 18), (0, 0, 255))
    if ncr is not None and ncr.mem is not None:
        q = np.int32(np.array(ncr.mem) * scale)
        for i in range(4):
            a, b = q[i], q[(i + 1) % 4]
            n = max(1, int(np.linalg.norm(b - a) / 12))
            for k in range(0, n, 2):
                cv2.line(out, tuple(a + (b - a) * k // n), tuple(a + (b - a) * (k + 1) // n), (0, 255, 255), 2)
        cov = ncr.info.get("coverage")
        _label(out, "remembered note  colour %.0f%%" % (100 * cov) if cov is not None else "remembered note",
               (int(q[:, 0].min()), int(q[:, 1].max()) + 18), (0, 255, 255))
    if det:
        q = np.int32(np.array(det["corners"]) * scale)
        cv2.polylines(out, [q], True, (0, 220, 0), 2)
        _label(out, "note %s area %.2f" % (det["kind"], det["area"]), (int(q[:, 0].min()), int(q[:, 1].min()) - 6), (0, 220, 0))
    for hand in hands or []:
        pts = [(int(x * scale), int(y * scale)) for x, y in hand]
        for a_, b_ in ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11),
                       (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (0, 17), (17, 18), (18, 19), (19, 20)):
            cv2.line(out, pts[a_], pts[b_], (255, 160, 60), 1, cv2.LINE_AA)
        for i in TIPS:
            cv2.circle(out, pts[i], 6, (0, 0, 255) if finger else (255, 160, 60), -1)
        _label(out, "fingertip ON note" if finger else "hand", (pts[8][0] + 8, pts[8][1] - 8),
               (0, 0, 255) if finger else (255, 160, 60))
    c = COLOURS.get(state, (255, 255, 255))
    cv2.rectangle(out, (0, 0), (out.shape[1], 30), (0, 0, 0), -1)
    if presence is not None:
        cv2.rectangle(out, (0, out.shape[0] - 24), (out.shape[1], out.shape[0]), (0, 0, 0), -1)
        _label(out, ("PRESENT  " if presence.present else "NOBODY PRESENT (no photos)  ") + presence.why,
               (8, out.shape[0] - 7), (0, 220, 0) if presence.present else (0, 0, 255), 0.45)
    _label(out, state.upper(), (8, 22), c, 0.7)
    if ncr is not None and ncr.info:
        i = ncr.info
        _label(out, "colour %s  same place %.0f%%  motion %.1f  %.1fs" % (
            "-" if i.get("coverage") is None else "%.0f%%" % (100 * i["coverage"]), 100 * i.get("same", 0),
            min(99, i.get("moved", 0)), i.get("for", 0)), (150, 21), (255, 255, 255), 0.45)
    return out


def _label(img, text, org, colour, size=0.5):
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, size, (0, 0, 0), 4, cv2.LINE_AA)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, size, colour, 1, cv2.LINE_AA)


VIEW_HTML = """<!doctype html><meta charset=utf-8><title>Post-it gesture view</title>
<style>body{font:14px system-ui;background:#111;color:#ddd;margin:16px}img{max-width:100%%;border:1px solid #333}
.steps span{display:inline-block;padding:4px 10px;margin:0 4px 8px 0;border-radius:12px;background:#222;color:#777}
.steps span.on{background:#2a6;color:#fff}.steps span.done{background:#264;color:#cfc}
pre{background:#000;padding:8px;height:220px;overflow:auto;font-size:12px}
#proc{position:fixed;top:12px;right:12px;width:290px;background:#1b1b1b;border:1px solid #333;border-radius:10px;padding:10px 12px;box-shadow:0 4px 18px #000a}
#proc .head{font-weight:600;font-size:15px;margin-bottom:8px;padding:6px 8px;border-radius:6px;background:#222}
#proc .head.ok{background:#1f5f3a;color:#fff}#proc .head.act{background:#7a5a10;color:#fff}#proc .head.bad{background:#6a2020;color:#fff}
#proc ol{list-style:none;margin:0;padding:0}#proc li{display:flex;gap:8px;align-items:flex-start;padding:4px 0;color:#888}
#proc .dot{flex:none;width:18px;height:18px;border-radius:50%%;background:#333;color:#000;font-size:12px;text-align:center;line-height:18px;margin-top:1px}
#proc li.ok{color:#cfc}#proc li.ok .dot{background:#3c3}#proc li.act{color:#fe9}#proc li.act .dot{background:#fb3;animation:p 0.8s infinite alternate}
#proc li.bad{color:#f99}#proc li.bad .dot{background:#e44}#proc .sub{font-size:11px;color:#999}#proc .last{margin-top:8px;font-size:12px;color:#aaa;border-top:1px solid #333;padding-top:6px}
@keyframes p{from{opacity:.4}to{opacity:1}}</style>
<h3>Post-it gesture: note in view, then cover + reveal it, or tap it twice: snap</h3>
<div id=proc><div class=head id=phead>…</div><ol id=plist></ol><div class=last id=plast></div><div class=last>Microphone <span id=amic class=sub></span></div><canvas id=aud width=580 height=180 style="width:100%%;height:90px;background:#111;border-radius:6px"></canvas><div class=sub>grey = loudest each second · orange = knock · green = tap tap · dashed = knock threshold · last 60 s</div></div>
<div class=steps id=steps></div><img id=f src="/frame.jpg"><pre id=log></pre>
<script>
const STEPS=%s;
async function tick(){
  document.getElementById('f').src='/frame.jpg?'+Date.now();
  try{const s=await (await fetch('/state')).json();
    const i=STEPS.findIndex(x=>x[0]==s.state);
    document.getElementById('steps').innerHTML=STEPS.map((x,k)=>`<span class="${k==i?'on':k<i?'done':''}">${x[1]}</span>`).join('');
    if(s.pipe){const P=s.pipe,M={ok:'✓',act:'…',bad:'✗',wait:''};
      const h=document.getElementById('phead');h.textContent=P.head;h.className='head '+(P.tone||'');
      document.getElementById('plist').innerHTML=P.steps.map(x=>`<li class="${x.s}"><span class=dot>${M[x.s]||''}</span><div>${x.name}<div class=sub>${x.sub||''}</div></div></li>`).join('');
      document.getElementById('plast').textContent=P.last||'';}
    drawAudio(s);
    document.getElementById('log').textContent=s.log.slice().reverse().join('\\n');}catch(e){}
  setTimeout(tick,250);}
function drawAudio(s){const c=document.getElementById('aud');if(!c)return;const g=c.getContext('2d'),W=c.width,H=c.height;
  g.clearRect(0,0,W,H);const A=s.audio||[],m=s.mic||{},now=s.now;
  const y=v=>H-6-(H-12)*Math.min(1,Math.max(0,(Math.log10(Math.max(v,10))-1)/(Math.log10(30000)-1))), x=t=>W*(1-(now-t)/60);
  const thr=Math.max(m.thr||2500,(m.ratio||6)*(m.bg||35));
  g.strokeStyle='#a44';g.setLineDash([6,5]);g.beginPath();g.moveTo(0,y(thr));g.lineTo(W,y(thr));g.stroke();g.setLineDash([]);
  g.fillStyle='#777';A.filter(a=>a.type=='mic').forEach(a=>{const X=x(a.t);g.fillRect(X-4,y(a.max),8,H-6-y(a.max));});
  g.strokeStyle='#4a8';g.beginPath();A.filter(a=>a.type=='mic').forEach((a,i)=>{const X=x(a.t),Y=y(a.bg);i?g.lineTo(X,Y):g.moveTo(X,Y);});g.stroke();
  A.filter(a=>a.type=='knock').forEach(a=>{const X=x(a.t);g.fillStyle='#fb3';g.fillRect(X-2,y(a.peak),4,H-6-y(a.peak));});
  A.filter(a=>a.type=='tap').forEach(a=>{const X=x(a.t);g.fillStyle='#3d6';g.font='bold 22px system-ui';g.fillText('TAP',X-22,22);g.fillRect(X-1,26,2,H-32);});
  const last=A.filter(a=>a.type=='mic').slice(-1)[0];
  document.getElementById('amic').textContent=m.on===false?'off':last?`now: loudest ${last.max}, background ${last.bg}, threshold ${Math.round(thr)}`:(m.debug===false?'levels need mic debug on':'waiting for levels…');}
tick();
</script>"""


def tap_pipe(ncr, det, pres, finger, tg, last_tap, last_res, now, hand_on=None):
    """The tap process as a checklist for the live view's panel: each step ok / act (happening now) / bad / wait."""
    note = det is not None or ncr.mem is not None
    ready = ncr.mem is not None
    recent = last_res if last_res and now - last_res[2] < 4 else None
    heard = tg.cand is not None or (last_tap is not None and now - last_tap < 4)
    steps = [
        {"name": "Note in view", "s": "ok" if note else "act", "sub": "" if note else "put a post-it under the camera"},
        {"name": "Ready (note remembered)", "s": "ok" if ready else ("act" if note else "wait"),
         "sub": "" if ready else "hold it still for a moment" if note else ""},
        {"name": "Someone present (radar)", "s": "ok" if pres.present else "bad", "sub": pres.why or ""},
        {"name": "Hand on the note", "s": "ok" if (finger or hand_on) else "wait",
         "sub": "fingertip seen now" if finger else "hand seen now" if hand_on else "checked from %.1f s before to %.1f s after a tap" % (tg.pre_s, tg.post_s)},
        {"name": "Tap tap heard (mic)", "s": "ok" if heard else "wait",
         "sub": "%.1f s ago" % (now - last_tap) if last_tap is not None and now - last_tap < 30 else ""},
        {"name": "Tap confirmed (finger + sound together)", "s": "wait", "sub": ""},
        {"name": "Hand away, note clear", "s": "wait", "sub": ""},
        {"name": "Photo taken", "s": "wait", "sub": ""},
    ]
    if tg.cand is not None:
        steps[5].update(s="act", sub="checking frames around the tap (camera lags the sound)")
    elif tg.pending is not None:
        steps[5]["s"] = "ok"
        steps[6].update(s="act", sub="lift your hand off the note")
    elif recent:
        kind, msg = recent[0], recent[1]
        if kind == "rejected":
            steps[5].update(s="bad", sub=msg)
        elif kind == "gave_up":
            steps[5]["s"] = "ok"
            steps[6].update(s="bad", sub=msg)
        elif kind == "fire":
            steps[5]["s"] = steps[6]["s"] = "ok"
            steps[7]["s"] = "ok" if pres.present else "bad"
            steps[7]["sub"] = "" if pres.present else "blocked: nobody present"
    if not note:
        head, tone = "Waiting for a note", ""
    elif not ready:
        head, tone = "Note seen, hold it still", "act"
    elif tg.cand is not None:
        head, tone = "Tap heard, checking camera", "act"
    elif tg.pending is not None:
        head, tone = "Tap OK, now lift your hand", "act"
    elif recent and recent[0] == "fire":
        head, tone = "Photo taken", "ok"
    elif recent and recent[0] in ("rejected", "gave_up"):
        head, tone = "Tap not accepted", "bad"
    elif not pres.present:
        head, tone = "READY, but nobody present", "bad"
    else:
        head, tone = "READY: tap twice on the note", "ok"
    last = ("last: %s (%.0f s ago)" % (last_res[1], now - last_res[2])) if last_res else ""
    return {"head": head, "tone": tone, "steps": steps, "last": last}


# ---------------------------------------------------------------- tap trial (for the report: hit and false-trigger rates)
TRIAL_KINDS = [
    ("tap", True, "Double tap ON the note with a fingertip"),
    ("desk", False, "Knock twice on the DESK, away from the note (hand nowhere near the note)"),
    ("type", False, "Type on the keyboard for ~5 s (no tapping the note)"),
    ("single", False, "Tap the note ONCE only"),
    ("rest", False, "Rest your hand on the note for 2 s, then take it away, no knocking"),
]
TRIAL_PLAN = (["tap"] * 20) + (["desk"] * 4) + (["type"] * 3) + (["single"] * 3) + (["rest"] * 2)
TRIAL_WINDOW_S = 9.0


TRIAL_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "fingers", "trial.jsonl")


class Trial:
    """A guided run of tap trials. Each trial: press Start, do the action, the watcher's decisions inside the next
    TRIAL_WINDOW_S seconds are recorded (heard / camera verdict / fired). While the trial is open no photo is taken."""

    def __init__(self, path):
        import random
        self.path = path
        plan = TRIAL_PLAN[:]
        random.Random(7).shuffle(plan)
        self.plan, self.results, self.cur, self.lock = plan, [], None, __import__("threading").Lock()
        self.run_id = time.strftime("%Y%m%d-%H%M%S")

    def start(self):
        """Start the next trial, or, while one is open, close it now (space again cuts it short)."""
        if self.cur is not None:
            with self.lock:                                 # don't cut a decision off: close once the tap check settles
                self.cur.setdefault("stop_at", time.time())
            return
        with self.lock:
            if self.cur is None and len(self.results) < len(self.plan):
                self.cur = {"i": len(self.results), "kind": self.plan[len(self.results)], "start": time.time(), "events": []}

    def event(self, kind, detail=""):
        with self.lock:
            if self.cur is not None:
                self.cur["events"].append({"t": round(time.time() - self.cur["start"], 2), "kind": kind, "detail": detail})

    def tick(self, now, busy=False):
        """Close the open trial when it has an answer, the window ran out, or the user pressed Stop and the tap check has
        settled (1.5 s for a late tap event to arrive, and no tap still being checked or waiting for the hand to go)."""
        with self.lock:
            c = self.cur
            if c is None:
                return
            kinds = [e["kind"] for e in c["events"]]
            done = "fire_tap" in kinds or "rejected" in kinds or "gave_up" in kinds or "blocked" in kinds
            stopped = c.get("stop_at") is not None and now - c["stop_at"] >= 1.5 and not busy
            if not done and not stopped and now - c["start"] < TRIAL_WINDOW_S + (6 if busy else 0):
                return
            expect = dict((k, e) for k, e, _ in TRIAL_KINDS)[c["kind"]]
            fired = "fire_tap" in kinds
            heard = "heard" in kinds
            cam = "accepted" if "accepted" in kinds else "rejected" if "rejected" in kinds else None
            r = {"run": self.run_id, "i": c["i"], "kind": c["kind"], "expect_fire": expect, "fired": fired, "heard": heard,
                 "camera": cam, "blocked_presence": "blocked" in kinds, "reveal_fired": "fire_reveal" in kinds,
                 "correct": fired == expect, "events": c["events"], "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            self.results.append(r)
            self.cur = None
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a") as fh:
                fh.write(json.dumps(r) + "\n")

    def undo(self):
        with self.lock:
            if self.cur is not None:
                self.cur = None
            elif self.results:
                self.results.pop()                         # the file keeps it; summaries use the latest run's list

    def state(self):
        with self.lock:
            instr = dict((k, t) for k, _, t in TRIAL_KINDS)
            nxt = self.plan[len(self.results)] if len(self.results) < len(self.plan) else None
            R = self.results
            pos = [r for r in R if r["expect_fire"]]
            neg = [r for r in R if not r["expect_fire"]]
            summ = {"done": len(R), "total": len(self.plan),
                    "hits": sum(r["fired"] for r in pos), "positives": len(pos),
                    "false_fires": sum(r["fired"] for r in neg), "negatives": len(neg),
                    "heard": sum(r["heard"] for r in pos), "cam_ok": sum(r["camera"] == "accepted" for r in pos),
                    "neg_heard": sum(r["heard"] for r in neg)}
            cur = None
            if self.cur:
                cur = dict(self.cur, left=round(TRIAL_WINDOW_S - (time.time() - self.cur["start"]), 1),
                           text=instr[self.cur["kind"]])
            return {"run": self.run_id, "next": nxt, "next_text": instr.get(nxt, ""), "cur": cur, "summary": summ,
                    "results": [{k: r[k] for k in ("i", "kind", "expect_fire", "fired", "heard", "camera", "correct",
                                                    "blocked_presence")} for r in R]}


TRIAL_HTML = """<!doctype html><meta charset=utf-8><title>Tap trial</title>
<style>body{font:15px system-ui;background:#111;color:#ddd;margin:20px;max-width:1100px}
.big{font-size:26px;font-weight:600;margin:10px 0}.box{background:#1b1b1b;border:1px solid #333;border-radius:10px;padding:14px;margin:10px 0}
button{font:16px system-ui;padding:10px 18px;border-radius:8px;border:0;background:#4da3ff;color:#001;font-weight:600;cursor:pointer;margin-right:8px}
button.sec{background:#333;color:#ddd}table{border-collapse:collapse;width:100%%;font-size:13px}td,th{padding:4px 8px;border-bottom:1px solid #2a2a2a;text-align:left}
.ok{color:#5d5}.bad{color:#f66}.m{color:#888}.wrap{display:grid;grid-template-columns:1fr 360px;gap:16px}img{width:100%%;border-radius:8px}
.stat{display:inline-block;margin-right:22px}.stat b{font-size:22px;display:block}</style>
<h2>Tap trial <span class=m id=run></span></h2>
<div class=wrap><div>
<div class=box><div class=m>Next</div><div class=big id=next>…</div>
<button id=go>Start (space)</button><button class=sec id=undo>Undo last</button><button class=sec id=new>New run</button>
<div id=cur class=big style="color:#fb3"></div><div class=m>Press Start, then do it within %d s (space again ends it early). No photos are taken during the trial.
Make sure the note shows READY and you are PRESENT before each one.</div></div>
<div class=box id=summ></div>
<div class=box><table><thead><tr><th>#</th><th>action</th><th>should fire</th><th>mic heard</th><th>camera</th><th>fired</th><th></th></tr></thead><tbody id=rows></tbody></table></div>
</div><div><img id=f src="/frame.jpg"><div class=box id=pipe style="font-size:13px"></div></div></div>
<script>
const $=q=>document.querySelector(q);
async function act(p){await fetch(p);tick(true)}
$('#go').onclick=()=>act('/trial/start');$('#undo').onclick=()=>act('/trial/undo');$('#new').onclick=()=>{if(confirm('Start a new run? This one stays saved.'))act('/trial/new')};
document.onkeydown=e=>{if(e.code=='Space'){e.preventDefault();act('/trial/start')}};
const pct=(a,b)=>b?Math.round(100*a/b)+'%%':'–';
async function tick(once){
  $('#f').src='/frame.jpg?'+Date.now();
  try{const s=await (await fetch('/trial/state')).json();const S=s.summary;
    $('#run').textContent='run '+s.run+' · '+S.done+'/'+S.total;
    $('#next').textContent=s.next?s.next_text:'All done. Results are saved.';
    $('#go').disabled=!s.next&&!s.cur;$('#go').textContent=s.cur?(s.cur.stop_at?'Finishing…':'Done, stop (space)'):'Start (space)';
    $('#cur').textContent=s.cur?('Now: '+s.cur.text+'  ('+Math.max(0,s.cur.left)+' s)'):'';
    $('#summ').innerHTML=`<span class=stat><b>${S.hits}/${S.positives}</b>real taps fired (${pct(S.hits,S.positives)})</span>
      <span class=stat><b>${S.false_fires}/${S.negatives}</b>false fires (${pct(S.false_fires,S.negatives)})</span>
      <span class=stat><b>${S.heard}/${S.positives}</b>taps heard by the mic</span>
      <span class=stat><b>${S.cam_ok}/${S.positives}</b>taps the camera confirmed</span>
      <span class=stat><b>${S.neg_heard}/${S.negatives}</b>non-taps the mic heard as a tap</span>`;
    $('#rows').innerHTML=s.results.slice().reverse().map(r=>`<tr><td>${r.i+1}</td><td>${r.kind}</td><td>${r.expect_fire?'yes':'no'}</td>
      <td>${r.heard?'yes':'no'}</td><td>${r.camera||'–'}</td><td>${r.fired?'FIRED':'no'}${r.blocked_presence?' (blocked: not present)':''}</td>
      <td class=${r.correct?'ok':'bad'}>${r.correct?'✓':'✗'}</td></tr>`).join('');
    const st=await (await fetch('/state')).json();
    if(st.pipe)$('#pipe').innerHTML='<b>'+st.pipe.head+'</b><br>'+st.pipe.steps.map(x=>(x.s=='ok'?'✓ ':x.s=='bad'?'✗ ':x.s=='act'?'… ':'· ')+x.name).join('<br>');
  }catch(e){}
  if(!once)setTimeout(tick,400);}
tick();
</script>""" % TRIAL_WINDOW_S


# ---------------------------------------------------------------- tap labelling (spectrogram + "I tapped" marks)
AUDIO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "fingers", "audio")
LABEL_KINDS = {"taps": "Double tap ON the note, mark as you tap (one mark per double tap)",
               "single": "Single taps on the note, mark each one",
               "desk": "Knock on the desk away from the note (no marks)",
               "typing": "Type on the keyboard (no marks)",
               "talk": "Talk, move things around, put a mug down (no marks)",
               "quiet": "Just sit there (no marks)"}


class Labeller:
    """Pulls the device's spectrogram stream while /label is open, keeps the last ~30 s for the page, and records
    sessions (frames + your space presses + the device's own knock/tap events) to data/fingers/audio/."""

    def __init__(self):
        import threading
        self.lock = threading.Lock()
        self.frames = collections.deque(maxlen=6000)      # (t_local, peak, [8 bands])
        self.marks = collections.deque(maxlen=200)
        self.events = collections.deque(maxlen=200)       # device knock / tap
        self.seen, self.since, self.renewed, self.on = 0.0, None, 0.0, False
        self.rec = None                                    # {"kind", "start", "path", "fh", "n_marks", "n_frames"}

    def wanted(self, now):
        return now - self.seen < 5

    def _write(self, obj):
        if self.rec:
            self.rec["fh"].write(json.dumps(obj) + "\n")

    def add_lines(self, lines, offset):
        with self.lock:
            for ln in lines:
                la = ln["at"] + offset
                p, b = ln.get("p") or [], ln.get("b") or ""
                for i in range(len(p)):
                    t = la - (len(p) - 1 - i) * 0.010   # the PDM mic delivers ~100 blocks a second (fw 0.5.1 count)
                    bands = [int(b[(i * 8 + k) * 2:(i * 8 + k) * 2 + 2], 16) for k in range(8)] if len(b) >= (i + 1) * 16 else []
                    self.frames.append((round(t, 4), p[i], bands))
                    if self.rec:
                        self._write({"f": [round(t, 4), p[i], bands]})
                        self.rec["n_frames"] += 1

    def add_event(self, e, t):
        with self.lock:
            ev = {"t": round(t, 3), "type": e.get("type"), "peak": e.get("peak"), "gap_ms": e.get("gap_ms")}
            self.events.append(ev)
            if self.rec:
                self._write({"ev": ev})

    def mark(self):
        t = time.time()
        with self.lock:
            self.marks.append(round(t, 3))
            if self.rec:
                self._write({"mark": round(t, 3)})
                self.rec["n_marks"] += 1

    def start(self, kind):
        self.stop()
        os.makedirs(AUDIO_DIR, exist_ok=True)
        path = os.path.join(AUDIO_DIR, "%s-%s.jsonl" % (time.strftime("%Y%m%d-%H%M%S"), kind))
        with self.lock:
            self.rec = {"kind": kind, "start": time.time(), "path": path, "fh": open(path, "a"), "n_marks": 0, "n_frames": 0}
            self._write({"session": kind, "start": self.rec["start"]})

    def stop(self):
        with self.lock:
            if self.rec:
                self._write({"end": time.time()})
                self.rec["fh"].close()
                self.rec = None

    def data(self, since):
        with self.lock:
            fr = [f for f in self.frames if f[0] > since]
            return {"now": time.time(), "frames": fr[-3000:], "marks": [m for m in self.marks if m > time.time() - 15],
                    "events": [e for e in self.events if e["t"] > time.time() - 15], "on": self.on,
                    "rec": {k: v for k, v in self.rec.items() if k != "fh"} if self.rec else None,
                    "sessions": sorted(os.listdir(AUDIO_DIR))[-12:] if os.path.isdir(AUDIO_DIR) else []}

    def poll(self, api, now):
        """From the main loop: keep the stream on while the page is open, and pull new lines."""
        want = self.wanted(now)
        try:
            if want and (not self.on or now - self.renewed > 20):
                http(api + "/api/cam/mic?" + urllib.parse.urlencode({"cmd": "stream on"}), "POST", 3)
                self.on, self.renewed = True, now
            elif not want and self.on:
                http(api + "/api/cam/mic?" + urllib.parse.urlencode({"cmd": "stream off"}), "POST", 3)
                self.on = False
                self.stop()
            if self.on:
                _, b = http(api + "/api/cam/micstream?since=%r" % (self.since if self.since is not None else 1e12), timeout=3)
                j = json.loads(b)
                lines = j.get("lines", [])
                if self.since is None or not lines:
                    self.since = max([self.since or j["now"]] + [ln["at"] for ln in lines])
                else:
                    self.since = max(ln["at"] for ln in lines)
                self.add_lines(lines, now - j["now"])
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            pass


LABEL_HTML = """<!doctype html><meta charset=utf-8><title>Tap labelling</title>
<style>body{font:14px system-ui;background:#111;color:#ddd;margin:16px}canvas{width:100%%;background:#000;border-radius:8px;display:block}
button{font:14px system-ui;padding:8px 14px;border-radius:8px;border:0;background:#333;color:#ddd;cursor:pointer;margin:0 6px 6px 0}
button.rec{background:#4da3ff;color:#001;font-weight:600}button.stop{background:#e44;color:#fff}.m{color:#888}
#big{font-size:22px;font-weight:600;margin:8px 0}#flash{display:inline-block;width:18px;height:18px;border-radius:50%%;background:#333;vertical-align:middle;margin-left:8px}</style>
<h2>Tap labelling <span class=m id=st></span></h2>
<div>Record a session: <span id=kinds></span><button class=stop id=stop>Stop recording</button></div>
<div id=big>Not recording. Pick a session above. <span id=flash></span></div>
<div class=m>Mark = "I just tapped" (only in tap sessions): a trackpad tap on the grey pad (silent) or SPACE. Top: loudness (log) with the device's knocks (orange) and taps (green) and your SPACE marks (white).
Bottom: 8 bands, low at the bottom, 250 Hz to 8 kHz. Last 10 s. Nothing is recorded unless a session is running; raw audio never leaves the device.</div>
<div id=pad style="height:140px;background:#222;border-radius:12px;margin:8px 0;display:flex;align-items:center;justify-content:center;font-size:20px;color:#aaa;user-select:none;cursor:pointer">Silent mark: tap the trackpad (tap-to-click, no press) with the pointer here as you tap the note</div>
<canvas id=env width=1600 height=200></canvas><canvas id=spec width=1600 height=240 style="margin-top:6px"></canvas>
<div class=m id=sess style="margin-top:8px"></div>
<script>
const $=q=>document.querySelector(q);const K=%s;
$('#kinds').innerHTML=Object.keys(K).map(k=>`<button class=rec data-k=${k}>${k}</button>`).join('');
document.querySelectorAll('button[data-k]').forEach(b=>b.onclick=()=>fetch('/label/rec?kind='+b.dataset.k));
$('#stop').onclick=()=>fetch('/label/stop');
function mark(){fetch('/label/mark');$('#pad').style.background='#2a5';$('#flash').style.background='#fff';setTimeout(()=>{$('#flash').style.background='#333';$('#pad').style.background='#222'},150)}
document.onkeydown=e=>{if(e.code=='Space'){e.preventDefault();mark()}};
$('#pad').onpointerdown=e=>{e.preventDefault();mark()};
let F=[],since=0,D={marks:[],events:[]};
function col(v){const x=Math.max(0,Math.min(1,(v-40)/160));const l=Math.round(10+85*x);return `hsl(212,80%%,${l}%%)`}
function draw(now){const e=$('#env'),g=e.getContext('2d'),W=e.width,H=e.height;g.clearRect(0,0,W,H);
  const x=t=>W*(1-(now-t)/10), y=p=>H-4-(H-8)*Math.min(1,Math.max(0,(Math.log10(Math.max(p,10))-1)/3.5));
  g.strokeStyle='#4a8';g.lineWidth=2;g.beginPath();let first=true;for(const f of F){if(f[0]<now-10)continue;const X=x(f[0]),Y=y(f[1]);first?g.moveTo(X,Y):g.lineTo(X,Y);first=false}g.stroke();
  for(const ev of D.events){g.fillStyle=ev.type=='tap'?'#3d6':'#fb3';g.fillRect(x(ev.t)-2,0,4,ev.type=='tap'?H:H/2)}
  g.fillStyle='#fff';for(const m of D.marks){g.fillRect(x(m)-1,0,3,H)}
  const s=$('#spec'),h=s.getContext('2d'),SW=s.width,SH=s.height;h.fillStyle='#000';h.fillRect(0,0,SW,SH);
  const bw=Math.max(1,SW/2000+1);for(const f of F){if(f[0]<now-10||!f[2].length)continue;const X=x(f[0]);for(let b=0;b<8;b++){h.fillStyle=col(f[2][b]);h.fillRect(X,SH-(b+1)*SH/8,bw,SH/8)}}
  h.fillStyle='#fff';for(const m of D.marks){h.fillRect(x(m)-1,0,2,SH)}}
async function tick(){try{const d=await (await fetch('/label/data?since='+since)).json();D=d;
  for(const f of d.frames)F.push(f);if(d.frames.length)since=d.frames[d.frames.length-1][0];F=F.filter(f=>f[0]>d.now-11);
  $('#st').textContent=d.on?'· stream on':'· starting stream…';
  $('#big').innerHTML=d.rec?`RECORDING <b>${d.rec.kind}</b>: ${K[d.rec.kind]} · ${Math.round(d.now-d.rec.start)} s · ${d.rec.n_marks} marks <span id=flash></span>`:'Not recording. Pick a session above. <span id=flash></span>';
  $('#sess').textContent='saved sessions: '+d.sessions.join(', ');draw(d.now);}catch(e){}
  setTimeout(tick,200)}
tick();
</script>"""


class View:
    """A tiny local web page (default http://127.0.0.1:8793) with the annotated preview, the steps and a state log."""

    def __init__(self, port):
        import http.server
        import threading
        self.frame, self.state, self.log, self.pipe, self.mic = b"", "idle", [], None, None
        self.audio = collections.deque(maxlen=400)
        self.trial = Trial(TRIAL_LOG)
        self.labeller = Labeller()
        view = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/frame.jpg"):
                    body, ct = view.frame, "image/jpeg"
                elif self.path.startswith("/label/data"):
                    view.labeller.seen = time.time()
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    body, ct = json.dumps(view.labeller.data(float(q.get("since", ["0"])[0]))).encode(), "application/json"
                elif self.path.startswith("/label/mark"):
                    view.labeller.mark()
                    body, ct = b"{}", "application/json"
                elif self.path.startswith("/label/rec"):
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    k = q.get("kind", [""])[0]
                    if k in LABEL_KINDS:
                        view.labeller.start(k)
                    body, ct = b"{}", "application/json"
                elif self.path.startswith("/label/stop"):
                    view.labeller.stop()
                    body, ct = b"{}", "application/json"
                elif self.path.startswith("/label"):
                    view.labeller.seen = time.time()
                    body, ct = (LABEL_HTML % json.dumps(LABEL_KINDS)).encode(), "text/html; charset=utf-8"
                elif self.path.startswith("/trial/state"):
                    body, ct = json.dumps(view.trial.state()).encode(), "application/json"
                elif self.path.startswith("/trial/start"):
                    view.trial.start()
                    body, ct = b"{}", "application/json"
                elif self.path.startswith("/trial/new"):
                    view.trial = Trial(TRIAL_LOG)
                    body, ct = b"{}", "application/json"
                elif self.path.startswith("/trial/undo"):
                    view.trial.undo()
                    body, ct = b"{}", "application/json"
                elif self.path.startswith("/trial"):
                    body, ct = TRIAL_HTML.encode(), "text/html; charset=utf-8"
                elif self.path.startswith("/state"):
                    body, ct = json.dumps({"state": view.state, "log": view.log[-60:], "pipe": view.pipe, "now": time.time(), "mic": view.mic, "audio": [a for a in list(view.audio) if a["t"] > time.time() - 60]}).encode(), "application/json"
                else:
                    body, ct = (VIEW_HTML % json.dumps(STEPS)).encode(), "text/html; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", ct)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    def note(self, line):
        self.log.append(time.strftime("%H:%M:%S ") + line)


def http(url, method="GET", timeout=40):
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


class Tunnel:
    """SSH port forward to the Pi's recorder (it only listens on the Pi's 127.0.0.1), kept alive. ssh drops a dead link
    within ~10 s (ServerAlive); the main loop reports each failed request, and after 2 in a row, or as soon as ssh itself
    exits, the forward is reopened with backoff (2 s doubling to 30 s). Before this a dropped link left the watcher
    running but deaf (9 Dec: down from ~11:00 until noticed at 21:12)."""

    def __init__(self, host, local_port):
        self.host, self.port = host, local_port
        self.p = None
        self.fails = 0
        self.down_since = None
        self.next_try = 0.0
        self.backoff = 2.0
        self.attempts = 0
        self.reconnected = False                            # set once per recovery; main() re-arms the camera on it

    def cmd(self):
        key = os.path.expanduser("~/.ssh/id_ed25519_bench")
        c = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
             "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", "-o", "ConnectTimeout=8",
             "-L", "%d:127.0.0.1:8765" % self.port, self.host]
        if os.path.exists(key):
            c[1:1] = ["-i", key]
        return c

    def probe(self, timeout=3):
        try:
            http("http://127.0.0.1:%d/api/cam/status" % self.port, timeout=timeout)
            return True
        except (urllib.error.URLError, OSError):
            return False

    def _spawn(self):
        self.p = subprocess.Popen(self.cmd())
        for _ in range(16):                                 # up to ~8 s for ssh to connect and the forward to answer
            time.sleep(0.5)
            if self.p.poll() is not None:
                return False
            if self.probe(timeout=2):
                return True
        return False

    def open(self):
        if self.probe():                                    # a tunnel left by an earlier watcher still works: reuse it
            print("reusing the SSH tunnel already on port %d" % self.port)
            return
        if not self._spawn():
            self.kill()
            sys.exit("SSH tunnel to %s failed" % self.host)

    def kill(self):
        if self.p is not None and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(3)
            except subprocess.TimeoutExpired:
                self.p.kill()
        self.p = None

    def dead(self):
        """The ssh we started has exited (network drop, Pi reboot, Mac sleep)."""
        return self.p is not None and self.p.poll() is not None

    def ok(self):
        if self.down_since is not None:
            print("tunnel reconnected after %.0f s (%d attempt%s)" % (time.time() - self.down_since, self.attempts,
                                                                      "" if self.attempts == 1 else "s"))
            self.reconnected = True
        self.fails, self.down_since, self.backoff, self.attempts = 0, None, 2.0, 0

    def failed(self, why=""):
        """One failed request through the tunnel. Returns a line for the live view when it acts, else None."""
        self.fails += 1
        if self.fails < 2 and not self.dead():
            return None
        now = time.time()
        if self.down_since is None:
            self.down_since = now
            print("tunnel down%s: reconnecting" % (" (%s)" % why if why else ""))
        if now < self.next_try:
            return None
        self.attempts += 1
        self.kill()                                         # also replaces a reused tunnel from an earlier watcher
        up = self._spawn()
        self.next_try = time.time() + (0 if up else self.backoff)
        if not up:
            print("tunnel still down (attempt %d), next try in %.0f s" % (self.attempts, self.backoff))
            self.backoff = min(self.backoff * 2, 30.0)
            return "tunnel down: attempt %d failed" % self.attempts
        return "tunnel reopened (attempt %d)" % self.attempts


def tunnel(host, local_port):
    """Old one-shot API, still used by postits/dashboard.py's sync: opens (or reuses) the forward and returns the ssh
    process, or None when an earlier tunnel on that port was reused. The watcher itself uses Tunnel, which reconnects."""
    t = Tunnel(host, local_port)
    t.open()
    return t.p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pi", help="user@host of the Pi: opens an SSH tunnel to its recorder API")
    ap.add_argument("--api", default="", help="recorder API base URL (default: the tunnel, or http://127.0.0.1:8765)")
    ap.add_argument("--hold", type=float, default=1.2, help="seconds the note must be held still")
    ap.add_argument("--move", type=float, default=0.03, help="max corner movement per frame, as a share of the frame")
    ap.add_argument("--min-area", type=float, default=0.04, help="smallest note, as a share of the preview frame")
    ap.add_argument("--gesture", choices=["both", "hold", "reveal", "tap", "reveal+tap", "lens"], default="reveal+tap",
                    help="both = hold + reveal")
    ap.add_argument("--view", type=int, default=8793, help="port of the live debug page (0: off)")
    ap.add_argument("--mic-thr", type=int, default=800, help="knock peak floor sent to the device at start (0: leave it)")
    ap.add_argument("--mic-ratio", type=int, default=50, help="knock must be ratio/10 x the background")
    ap.add_argument("--tap-min-gap", type=int, default=130,
                    help="ignore double taps whose two knocks are closer than this, in ms (the dial's clicks: 93-109 ms; "
                         "real double taps: 161 ms and up in the 8 Dec labels, 1 of 72 accepted live taps below 130)")
    ap.add_argument("--dial-quiet", type=int, default=600,
                    help="ignore taps within this many ms of a dial event the kiosk reported to the recorder (0: off)")
    ap.add_argument("--dry-run", action="store_true", help="detect only, never take a photo")
    ap.add_argument("--debug-dir", help="save each preview with the detected outline here")
    ap.add_argument("--collect", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "fingers"),
                    help="save preview frames with MediaPipe's fingertips as labels (training data for an on-device "
                         "fingertip model); '' to turn off")
    a = ap.parse_args()

    tun = None
    if a.pi:
        tun = Tunnel(a.pi, 18765)
        tun.open()
        api = a.api or "http://127.0.0.1:18765"
    else:
        api = a.api or "http://127.0.0.1:8765"
    st = Steady(a.hold, a.move, a.min_area)
    cr = CoverReveal()
    ncr = NoteCoverReveal(min_area=a.min_area)
    tg = TapGesture()
    tapclips = collections.deque(maxlen=70)                  # (t, jpg) of the last few seconds, saved per tap decision
    pres = Presence()
    try:
        hands = Hands()
    except Exception as e:  # noqa: BLE001
        hands = None
        print("hand model not available (%s): taps fall back to 'something over the note'" % e)
    use_tap = "tap" in a.gesture
    use_ncr = a.gesture in ("both", "reveal", "tap", "reveal+tap")      # tap needs the remembered note too
    tap_since = None
    how = {"tap": "tap the note twice", "reveal+tap": "tap the note twice, or cover it with your hand and reveal it",
           "both": "hold a post-it still for %.1f s, or cover the note with your hand and reveal it" % a.hold,
           "hold": "hold a post-it still for %.1f s" % a.hold, "reveal": "cover the note with your hand, then reveal it",
           "lens": "cover the lens, then reveal"}[a.gesture]
    print("watching %s  (%s%s)" % (api, how, ", dry run" if a.dry_run else ""))
    view = View(a.view) if a.view else None
    if view:
        print("live view: http://127.0.0.1:%d" % a.view)
    bg = None
    last_state, shots, last_neg = None, 0, 0.0
    last_tap, last_res = None, None
    last_knock = 0.0
    stale_since = None
    try:
        def arm():                                          # camera preview + our knock threshold; again after a reconnect
            http(api + "/api/cam/preview?on=1", "POST", 5)
            if use_tap and a.mic_thr:
                try:                                        # the knock threshold lives on the device; set ours each start
                    http(api + "/api/cam/mic?" + urllib.parse.urlencode({"cmd": "thr %d %d" % (a.mic_thr, a.mic_ratio)}), "POST", 5)
                    http(api + "/api/cam/mic?" + urllib.parse.urlencode({"cmd": "debug on"}), "POST", 5)   # knock + level lines
                    print("mic knock threshold %d, %.1fx background" % (a.mic_thr, a.mic_ratio / 10))
                except (urllib.error.URLError, OSError) as e:
                    print("could not set the mic threshold: %s" % e)

        arm()
        while True:
            if tun and tun.dead():                          # ssh exited: reopen now, do not wait for a request to time out
                line = tun.failed("ssh exited")
                if line and view:
                    view.note(line)
            try:
                code, body = http(api + "/api/cam/frame.jpg", timeout=5)
            except (urllib.error.URLError, OSError) as e:
                print("recorder not reachable: %s" % e)
                if tun:
                    line = tun.failed(str(e))
                    if line and view:
                        view.note(line)
                time.sleep(2)
                continue
            if tun:
                tun.ok()
                if tun.reconnected:
                    tun.reconnected = False
                    if view:
                        view.note("tunnel reconnected: camera re-armed")
                    try:
                        arm()
                    except (urllib.error.URLError, OSError) as e:
                        print("could not re-arm the camera: %s" % e)
                    tap_since = None                        # taps heard while down are stale: start from now
            if code != 200 or not body:
                stale_since = stale_since or time.time()
                if time.time() - stale_since > 4:        # the stream sometimes stops after a still: restart the preview
                    print("no preview frames for 4 s: restarting the camera preview")
                    if view:
                        view.note("camera stream stalled: restarting the preview")
                    try:
                        http(api + "/api/cam/preview?on=0", "POST", 5)
                        time.sleep(1)
                        http(api + "/api/cam/preview?on=1", "POST", 5)
                    except (urllib.error.URLError, OSError):
                        pass
                    stale_since = None
                time.sleep(0.3)                          # camera still starting
                continue
            stale_since = None
            img = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                continue
            h, w = img.shape[:2]
            det = detect.find(img)
            now = time.time()
            rv = "idle"
            if a.gesture == "lens":
                rv = cr.update(img, now)
            elif use_ncr:
                rv = ncr.update(img, det, now)
                if a.gesture == "tap" and rv == "fire":
                    rv = "ready"                         # tap only: cover/reveal never fires on its own
            state = st.update(det, (w, h), now) if a.gesture in ("both", "hold") else "none"
            trigger = "reveal" if rv == "fire" else "hold" if state == "fire" else None
            if rv != "idle" or a.gesture in ("reveal", "lens", "tap", "reveal+tap"):
                state = rv
            pres.update(api, now)
            finger = hand_on = None
            if hands is not None:
                hands.detect(img)
                finger = hands.finger_on(ncr.mem)
                hand_on = hands.hand_on(ncr.mem)
                if a.collect and (hands.points or now - last_neg > 5.0):     # every hand frame, a negative every 5 s
                    last_neg = now if not hands.points else last_neg
                    day = time.strftime("%Y%m%d")
                    d = os.path.join(a.collect, day)
                    os.makedirs(d, exist_ok=True)
                    name = "%d.jpg" % int(now * 1000)
                    cv2.imwrite(os.path.join(d, name), img)
                    with open(os.path.join(a.collect, "labels.jsonl"), "a") as fh:
                        fh.write(json.dumps({"file": day + "/" + name, "w": w, "h": h,
                                             "tips": [[[round(x, 1), round(y, 1)] for i, (x, y) in enumerate(hd) if i in TIPS]
                                                      for hd in hands.points],
                                             "note": ncr.mem, "finger_on": bool(finger), "present": pres.present}) + "\n")
            if use_tap:
                fgo = fg_over_note(img, bg, ncr.mem)
                try:
                    _, tb = http(api + "/api/cam/taps" + ("?since=%r" % tap_since if tap_since is not None else "?since=1e12"), timeout=2)
                    tj = json.loads(tb)
                    evs = tj.get("events", [])
                    if view:
                        view.mic = tj.get("mic") or view.mic
                    tap_since = max([tap_since or tj["now"]] + [e["at"] for e in evs])
                except (urllib.error.URLError, OSError, ValueError, KeyError):
                    evs = []
                if view:
                    if evs and a.collect:                    # every mic event, for tuning the knock detector later
                        with open(os.path.join(a.collect, "mic.jsonl"), "a") as fh:
                            for e in evs:
                                fh.write(json.dumps(dict(e, local_t=round(e["at"] + (now - tj["now"]), 3))) + "\n")
                    for e in evs:
                        if e.get("type") in ("knock", "tap"):
                            view.labeller.add_event(e, e["at"] + (now - tj["now"]))
                    for e in evs:
                        ta = e["at"] + (now - tj["now"])
                        view.audio.append({"t": ta, "type": e.get("type"), "max": e.get("max"), "bg": e.get("bg"),
                                           "peak": e.get("peak")})
                dials = tj.get("dials") if evs else None        # only recorders with POST /api/dial send this
                for e in evs:
                    if e.get("type") == "tap" and dials and a.dial_quiet and any(
                            abs(e["at"] - d) * 1000 <= a.dial_quiet for d in dials):
                        line = "ignored: dial turned within %d ms  gap %s ms" % (a.dial_quiet, e.get("gap_ms"))
                        print("  " + line)
                        if view:
                            view.note(line)
                            view.trial.event("ignored_dial", "")
                        last_knock = e["at"] + (now - tj["now"])
                        continue
                    if e.get("type") == "tap" and (e.get("gap_ms") or 1e9) < a.tap_min_gap:
                        line = "ignored: gap %s ms (dial?)  peak %s" % (e.get("gap_ms"), e.get("peak"))
                        print("  " + line)                  # the dial's detent clicks pair up faster than a finger
                        if view:
                            view.note(line)
                            view.trial.event("ignored_gap", "gap %s ms" % e.get("gap_ms"))
                        last_knock = e["at"] + (now - tj["now"])
                        continue
                    if e.get("type") == "tap":
                        t_tap = e["at"] + (now - tj["now"])        # Pi clock -> this machine's clock
                        tg.tap(t_tap)
                        if view:
                            view.trial.event("heard", "gap %s ms peak %s" % (e.get("gap_ms"), e.get("peak")))
                        last_tap = t_tap
                        line = "TAP TAP heard  gap %s ms  peak %s  (%.1f s ago): checking the camera" % (
                            e.get("gap_ms"), e.get("peak"), now - t_tap)
                        print("  " + line)
                        if view:
                            view.note(line)
                    if e.get("type") in ("knock", "tap"):
                        last_knock = e["at"] + (now - tj["now"])
                    elif e.get("type") == "knock" and view:
                        view.note("knock  peak %s  background %s" % (e.get("peak"), e.get("bg")))
                tapclips.append((now, body))
                tr = tg.frame(ncr, fgo, now, finger, hand_on)
                if tr in ("accepted", "rejected") and a.collect:   # keep the frames around each tap: review + training
                    d = os.path.join(a.collect, "taps", time.strftime("%Y%m%d-%H%M%S") + "-" + tr)
                    os.makedirs(d, exist_ok=True)
                    for ts, jb in tapclips:
                        if now - ts <= 9.0:
                            with open(os.path.join(d, "%d.jpg" % int(ts * 1000)), "wb") as fh:
                                fh.write(jb)
                    with open(os.path.join(d, "decision.json"), "w") as fh:
                        json.dump({"result": tr, "msg": tg.msg, "evidence": tg.evidence, "at": now}, fh)
                if tr in ("fire", "gave_up", "accepted", "rejected"):
                    last_res = (tr, tg.msg, now)
                    if view and tr != "fire":
                        view.trial.event(tr, tg.msg)
                    print("  " + tg.msg)
                    if view:
                        view.note(tg.msg)
                if tr == "fire" and not trigger:
                    trigger = "tap"
                if tg.pending is not None:
                    state = "tapped"
            if trigger == "reveal" and use_tap and (tg.cand is not None or tg.pending is not None or now - last_knock < 1.5):
                trigger = None                              # a tap is under way: let the tap decide (one photo, one cause)
                if view:
                    view.note("cover/reveal held back: a tap is being checked")
            if view:
                view.labeller.poll(api, now)
            if view and use_tap:
                view.pipe = tap_pipe(ncr, det, pres, finger, tg, last_tap, last_res, now, hand_on)
            if trigger and not pres.present:                # someone must be at the desk for any photo
                if view:
                    view.trial.event("blocked", pres.why)
                msg = "would fire (%s) but nobody is present: %s" % (trigger, pres.why)
                print("  " + msg)
                if view:
                    view.note(msg)
                trigger = None
            # background for the hand overlay: follows the picture slowly, and only while nothing is covering the note
            blur = cv2.GaussianBlur(img, (7, 7), 0)
            if bg is None or bg.shape != blur.shape:
                bg = blur.copy()
            elif ncr.state in ("idle", "seen", "ready") and ncr.info.get("moved", 99) < 3:
                bg = cv2.addWeighted(blur, 0.2, bg, 0.8, 0)
            if view:
                ok_, jpg = cv2.imencode(".jpg", annotate(img, det, ncr if use_ncr else None, "fire" if trigger else state, bg,
                                                         hands=hands.points if hands else None, presence=pres,
                                                         finger=bool(finger)), [cv2.IMWRITE_JPEG_QUALITY, 80])
                view.frame, view.state = jpg.tobytes(), ("fire" if trigger else state)
            if a.debug_dir:
                os.makedirs(a.debug_dir, exist_ok=True)
                cv2.imwrite(os.path.join(a.debug_dir, "%d.jpg" % int(time.time() * 10)), detect.overlay(img, det))
            if state != last_state:
                line = "%-8s %s" % (state, "" if det is None else "note area %.2f score %.2f" % (det["area"], det["score"]))
                if ncr.info.get("coverage") is not None:
                    line += "  colour %.0f%% same place %.0f%%" % (100 * ncr.info["coverage"], 100 * ncr.info["same"])
                print("  " + line)
                if view:
                    view.note(line)
                last_state = state
            if trigger:
                tg.pending = None                           # one photo per gesture, whichever fired
                print("  fire     (%s)" % trigger)
                if view:
                    view.note("FIRE (%s)%s" % (trigger, " dry run, no photo" if a.dry_run else ""))
                st.armed = False                            # one photo per gesture, whichever fired
            in_trial = bool(view and view.trial.cur is not None)
            if trigger and view:
                view.trial.event("fire_" + trigger)
            if view:
                view.trial.tick(now, busy=tg.cand is not None or tg.pending is not None)
            if trigger and in_trial:
                print("  (tap trial running: no photo)")
            if trigger and not a.dry_run and not in_trial:
                params = {"tag": "postit", "trigger": trigger}
                if det:
                    params["corners"] = json.dumps([[round(x / w, 3), round(y / h, 3)] for x, y in det["corners"]], separators=(",", ":"))
                q = urllib.parse.urlencode(params)
                try:
                    code, body = http(api + "/api/cam/snap?" + q, "POST")
                    r = json.loads(body)
                except urllib.error.HTTPError as e:
                    r = json.loads(e.read() or b"{}")
                if r.get("ok"):
                    shots += 1
                    print("📸 %s (%dx%d, %d KB) · next: take the note away, or cover and reveal again" % (r["file"], r["w"], r["h"], r["bytes"] // 1024))
                    if view:
                        view.note("photo %s" % r["file"])
                else:
                    print("snap failed: %s" % r.get("error"))
                    st.armed = True
            time.sleep(0.15)
    except KeyboardInterrupt:
        print("\n%d photo(s) taken" % shots)
    finally:
        try:
            http(api + "/api/cam/preview?on=0", "POST", 5)
        except Exception:  # noqa: BLE001
            pass
        if tun:
            tun.kill()


if __name__ == "__main__":
    main()
