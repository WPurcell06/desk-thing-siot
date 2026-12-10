"""Whoop logger decoding and the off-device HRV maths.  python3 -m unittest hub/tests/test_whoop.py"""
import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "analysis"))
import whoop_hr  # noqa: E402
import whoop_hrv  # noqa: E402


class ParseTest(unittest.TestCase):
    def test_uint8_no_rr(self):
        v = whoop_hr.parse_hr_measurement(bytes([0x06, 80]))
        self.assertEqual((v["bpm"], v["rr_ms"], v["contact"]), (80, [], True))

    def test_contact_unsupported(self):
        self.assertIsNone(whoop_hr.parse_hr_measurement(bytes([0x00, 60]))["contact"])

    def test_uint16_energy_rr(self):
        v = whoop_hr.parse_hr_measurement(bytes.fromhex("1f480010000004" "0003"))
        self.assertEqual(v["bpm"], 72)
        self.assertEqual(v["energy_kj"], 16)
        self.assertEqual(v["rr_ms"], [1000.0, 750.0])

    def test_empty(self):
        with self.assertRaises(ValueError):
            whoop_hr.parse_hr_measurement(b"")


class HrvTest(unittest.TestCase):
    def write_run(self, rrs, artefact_at=None):
        d = tempfile.mkdtemp()
        t, seq = 1_800_000_000.0, 0
        with open(os.path.join(d, "whoop-2027011500.jsonl"), "w") as fh:
            for i, rr in enumerate(rrs):
                if i == artefact_at:
                    rr = 2500.0
                t += rr / 1000.0
                fh.write(json.dumps({"v": 1, "source": "whoop", "signal": "hr", "ts_sensor": t, "seq": seq,
                                     "value": {"bpm": round(60000 / rr), "rr_ms": [rr]}}) + "\n")
                seq += 1
        return d

    def test_rmssd_alternating(self):
        rrs = [800.0, 840.0] * 200           # successive diffs all 40 ms -> RMSSD 40, pNN50 0
        rows = whoop_hrv.windows(*self.prep(self.write_run(rrs)), width=60, min_beats=30)
        full = [r for r in rows if r.get("rmssd_ms") != "" and "rmssd_ms" in r and r["n_rr_kept"] > 60]
        self.assertTrue(full)
        for r in full:
            self.assertAlmostEqual(r["rmssd_ms"], 40.0, places=1)
            self.assertEqual(r["pnn50"], 0.0)

    def test_artefact_dropped(self):
        rrs = [800.0, 840.0] * 100
        hr, beats = whoop_hrv.load([self.write_run(rrs, artefact_at=50)])
        cleaned = whoop_hrv.clean(beats)
        self.assertFalse(cleaned[50][2])
        self.assertEqual(sum(1 for c in cleaned if not c[2]), 1)

    def prep(self, d):
        hr, beats = whoop_hrv.load([d])
        return hr, whoop_hrv.clean(beats)


if __name__ == "__main__":
    unittest.main()
