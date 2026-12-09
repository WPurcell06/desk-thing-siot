"""Tests for hub/derived.py: the breathing estimator and the /api/derived endpoints."""
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.request
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import derived  # noqa: E402


def frames_for(rate, presence=True, n=520, seed=0, t0=0.0):
    rng = np.random.default_rng(seed)
    t = t0 + np.cumsum(rng.uniform(0.1, 0.15, n))
    x = 60 + 20 * np.sin(2 * np.pi * rate / 60 * t) + rng.normal(0, 3, n)
    return [(float(tt), 0.2, presence, 80, [0, 0, 0, 0, float(xx), 0, 0, 0, 0]) for tt, xx in zip(t, x)]


class Estimator(unittest.TestCase):
    def test_rates_recovered(self):
        for r in (6, 10, 15, 20, 30):
            w = derived.breath_window(frames_for(r, seed=r))
            self.assertTrue(w["accepted"], w)
            self.assertLess(abs(w["rate_bpm"] - r), 1.0, w)

    def test_rejects_without_presence(self):
        w = derived.breath_window(frames_for(15, presence=False))
        self.assertFalse(w["accepted"]); self.assertEqual(w["reason"], "no_presence")

    def test_too_few_frames(self):
        self.assertIsNone(derived.breath_window(frames_for(15, n=100)))


class Endpoint(unittest.TestCase):
    def test_tail_estimate_and_serve(self):
        d = tempfile.mkdtemp()
        run = os.path.join(d, "week1"); os.makedirs(run)
        now = time.time()
        fr = frames_for(15, n=560, t0=now - 70)
        with open(os.path.join(run, "radar-%s.jsonl" % time.strftime("%Y%m%d%H")), "w") as fh:
            for t, gm, p, dist, gates in fr:
                fh.write(json.dumps({"ts_sensor": t, "value": {"gate_m": gm, "presence": p, "dist_cm": dist, "gate_move": gates}}) + "\n")
        with open(os.path.join(run, "whoop-%s.jsonl" % time.strftime("%Y%m%d%H")), "w") as fh:
            fh.write(json.dumps({"signal": "hr", "ts_sensor": now - 1, "value": {"bpm": 64}}) + "\n")
        a = SimpleNamespace(run_id="week1", data_dir=d, bind="127.0.0.1", port=0, mqtt_host="", env_file="")
        dv = derived.Derived(a)
        dv.poll()
        srv = derived.start_server(dv.store, "127.0.0.1", 0)
        base = "http://127.0.0.1:%d" % srv.server_address[1]
        latest = json.load(urllib.request.urlopen(base + "/api/derived/latest"))
        self.assertTrue(latest["breath"]["accepted"])
        self.assertLess(abs(latest["breath"]["rate_bpm"] - 15), 1.0)
        self.assertEqual(latest["hr"]["bpm"], 64)
        self.assertEqual(latest["dist"]["dist_cm_corrected"], derived.correct_dist(latest["dist"]["dist_cm"]))
        s = json.load(urllib.request.urlopen(base + "/api/derived/series?vars=breath_rate_bpm,breath_accepted,hr_bpm&seconds=300"))
        self.assertEqual(len(s["series"]["breath_rate_bpm"]), 1)
        self.assertEqual(s["series"]["breath_accepted"][0][1], 1)
        self.assertEqual(s["series"]["hr_bpm"][0][1], 64)
        v = json.load(urllib.request.urlopen(base + "/api/derived/variables"))
        self.assertIn("breath_rate_bpm", [x["name"] for x in v["variables"]])
        self.assertTrue(any(f.startswith("derived-") for f in os.listdir(run)))
        srv.shutdown()


class TestDistance(unittest.TestCase):
    def test_corrected_distance_keeps_raw(self):
        self.assertEqual(derived.correct_dist(100), round(100 + derived.DIST_OFFSET_CM, 1))
        self.assertIsNone(derived.correct_dist(0)); self.assertIsNone(derived.correct_dist(None))


if __name__ == "__main__":
    unittest.main()
