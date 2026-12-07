# /// script
# requires-python = ">=3.10"
# dependencies = ["opencv-python-headless>=4.9", "numpy>=1.26"]
# ///
"""Gesture capture, two gestures (either works unless --gesture picks one):
  hold     hold a post-it up to the camera and keep it still (~1.2 s)
  reveal   cover the lens with your hand (~0.4 s), then take it away: the photo is taken once the picture has settled
           (good for a note stuck where the servo is aimed: no need to pick it up)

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
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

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


def http(url, method="GET", timeout=40):
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def tunnel(host, local_port):
    key = os.path.expanduser("~/.ssh/id_ed25519_bench")
    cmd = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-L",
           "%d:127.0.0.1:8765" % local_port, host]
    if os.path.exists(key):
        cmd[1:1] = ["-i", key]
    p = subprocess.Popen(cmd)
    time.sleep(2.0)
    if p.poll() is not None:
        sys.exit("SSH tunnel to %s failed" % host)
    return p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pi", help="user@host of the Pi: opens an SSH tunnel to its recorder API")
    ap.add_argument("--api", default="", help="recorder API base URL (default: the tunnel, or http://127.0.0.1:8765)")
    ap.add_argument("--hold", type=float, default=1.2, help="seconds the note must be held still")
    ap.add_argument("--move", type=float, default=0.03, help="max corner movement per frame, as a share of the frame")
    ap.add_argument("--min-area", type=float, default=0.04, help="smallest note, as a share of the preview frame")
    ap.add_argument("--gesture", choices=["both", "hold", "reveal"], default="both")
    ap.add_argument("--dry-run", action="store_true", help="detect only, never take a photo")
    ap.add_argument("--debug-dir", help="save each preview with the detected outline here")
    a = ap.parse_args()

    tun = None
    if a.pi:
        tun = tunnel(a.pi, 18765)
        api = a.api or "http://127.0.0.1:18765"
    else:
        api = a.api or "http://127.0.0.1:8765"
    st = Steady(a.hold, a.move, a.min_area)
    cr = CoverReveal()
    how = {"both": "hold a post-it still for %.1f s, or cover the lens and reveal" % a.hold,
           "hold": "hold a post-it still for %.1f s" % a.hold, "reveal": "cover the lens, then reveal"}[a.gesture]
    print("watching %s  (%s%s)" % (api, how, ", dry run" if a.dry_run else ""))
    last_state, shots = None, 0
    try:
        http(api + "/api/cam/preview?on=1", "POST", 5)
        while True:
            try:
                code, body = http(api + "/api/cam/frame.jpg", timeout=5)
            except (urllib.error.URLError, OSError) as e:
                print("recorder not reachable: %s" % e)
                time.sleep(2)
                continue
            if code != 200 or not body:
                time.sleep(0.3)                          # camera still starting
                continue
            img = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                continue
            h, w = img.shape[:2]
            det = detect.find(img)
            now = time.time()
            rv = cr.update(img, now) if a.gesture in ("both", "reveal") else "idle"
            state = st.update(det, (w, h), now) if a.gesture in ("both", "hold") else "none"
            trigger = "reveal" if rv == "fire" else "hold" if state == "fire" else None
            if rv in ("covered", "armed", "settling"):
                state = rv
            if a.debug_dir:
                os.makedirs(a.debug_dir, exist_ok=True)
                cv2.imwrite(os.path.join(a.debug_dir, "%d.jpg" % int(time.time() * 10)), detect.overlay(img, det))
            if state != last_state:
                print("  %-8s %s" % (state, "" if det is None else "area %.2f score %.2f" % (det["area"], det["score"])))
                last_state = state
            if trigger:
                print("  fire     (%s)" % trigger)
                st.armed = False                            # one photo per gesture, whichever fired
            if trigger and not a.dry_run:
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
            tun.terminate()


if __name__ == "__main__":
    main()
