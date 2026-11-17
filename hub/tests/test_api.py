"""Tests for the recorder's local data service: variable extraction, one-second buckets, series alignment, HTTP endpoints."""
import json
import os
import sys
import unittest
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import envelope  # noqa: E402
import recorder_api as api  # noqa: E402

T0 = 1_800_000_000.0


def radar(t, still=80, move=10, presence=True, state="still"):
    return envelope.make("radar", "frame", t, 0, {"presence": presence, "state": state, "dist_cm": 90, "energy_move": move,
                                                   "energy_still": still, "gate_move": [1] * 9, "gate_still": list(range(9))})


class TestExtract(unittest.TestCase):
    def test_radar_variables(self):
        got = dict(api.extract(radar(T0)))
        self.assertEqual(got["presence"], 1.0)
        self.assertEqual(got["state_code"], 1.0)
        self.assertEqual(got["energy_still"], 80.0)
        self.assertEqual(got["gate_still_4"], 4.0)
        self.assertEqual(len([k for k in got if k.startswith("gate_move_")]), 9)

    def test_health_flags(self):
        env = envelope.make("health", "sample", T0, 0, {"temp_c": 50.5, "load1": 0.6, "mem_available_mb": 700.0, "disk_free_gb": 100.0,
                                                     "throttled": {"under_voltage_now": True, "throttled_now": False}})
        got = dict(api.extract(env))
        self.assertEqual(got["under_voltage"], 1.0)
        self.assertEqual(got["throttled"], 0.0)

    def test_every_extracted_name_is_in_the_catalogue(self):
        light = envelope.make("light", "reading", T0, 0, {"lux": 5.0, "cct": 3900.0, "x": 0.4, "y": 0.4, "ch": [1, 2, 3, 4]})
        for env in (radar(T0), light):
            for name, _ in api.extract(env):
                self.assertIn(name, api.CATALOGUE)


class TestAggregator(unittest.TestCase):
    def test_one_second_mean(self):
        a = api.Aggregator()
        for i in range(10):
            a.add_env(radar(T0 + i * 0.1, still=i * 10))
        s = a.series(["energy_still"], 10, now=T0 + 0.99, points=10)
        vals = [v for v in s["series"]["energy_still"] if v is not None]
        self.assertEqual(vals, [45.0])

    def test_series_alignment_and_gaps(self):
        a = api.Aggregator()
        for sec in (0, 1, 2, 5):
            a.add("lux", T0 + sec + 0.5, float(sec))
        s = a.series(["lux"], 10, now=T0 + 9.5, points=300)
        self.assertEqual(s["step"], 1)
        self.assertEqual(s["n"], 10)
        self.assertEqual(s["series"]["lux"], [0.0, 1.0, 2.0, None, None, 5.0, None, None, None, None])

    def test_long_window_uses_larger_step(self):
        a = api.Aggregator()
        s = a.series(["lux"], 3 * 3600, now=T0, points=300)
        self.assertEqual(s["step"], 36)
        self.assertLessEqual(s["n"], 300)

    def test_old_data_is_dropped(self):
        a = api.Aggregator(keep=60)
        a.add("lux", T0, 1.0)
        a.add("lux", T0 + 200, 2.0)
        self.assertEqual(len(a.buckets["lux"]), 1)

    def test_rates(self):
        a = api.Aggregator()
        for i in range(100):
            a.add_env(radar(T0 + i * 0.1))
        self.assertAlmostEqual(a.rate("radar", 10, now=T0 + 9.95), 10.0, delta=0.2)


class TestHttp(unittest.TestCase):
    def setUp(self):
        self.agg = api.Aggregator()
        for i in range(50):
            self.agg.add_env(radar(T0 + i * 0.1))
        self.srv = api.start(self.agg, lambda: {"run_id": "t", "recording": True}, "127.0.0.1", 0)
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=3) as r:
            return r.status, r.headers, json.loads(r.read())

    def test_status(self):
        code, hdr, body = self.get("/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(body["run_id"], "t")
        self.assertIn("radar", body["rates"])
        self.assertIn("energy_still", body["last"])
        self.assertEqual(hdr["Access-Control-Allow-Origin"], "*")

    def test_variables(self):
        _, _, body = self.get("/api/variables")
        names = [v["name"] for v in body["variables"]]
        self.assertIn("lux", names)
        self.assertIn("gate_still_8", names)

    def test_series_filters_unknown_names(self):
        _, _, body = self.get("/api/series?vars=energy_still,not_a_var&seconds=60")
        self.assertEqual(list(body["series"]), ["energy_still"])

    def test_not_found(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/nope")
        self.assertEqual(cm.exception.code, 404)


class TestLampVariables(unittest.TestCase):
    def test_lamp_state_becomes_variables_and_holds_between_changes(self):
        import lamp_state
        ls = lamp_state.LampState()
        self.assertIsNone(ls.update("desklamp/other", "x"))
        self.assertIsNone(ls.update("desklamp/light/state", "junk"))
        v = ls.update("desklamp/light/state", '{"state":"ON","brightness":148,"color_temp":4448}')
        self.assertEqual((v["on"], v["brightness"], v["color_temp"]), (True, 148, 4448))
        self.assertIsNone(ls.update("desklamp/light/state", '{"state":"ON","brightness":148,"color_temp":4448}'))   # no change, no event
        self.assertEqual(ls.update("desklamp/lights/state", "Both")["lights"], "Both")
        env = {"source": "lamp", "signal": "state", "ts_sensor": 1000.0, "value": v}
        self.assertIn(("lamp_on", 1.0), api.extract(env))
        agg = api.Aggregator()
        agg.add_env(env)
        s = agg.series(["lamp_brightness"], 30, now=1020.0)["series"]["lamp_brightness"]
        self.assertEqual(s[-1], 148.0)                      # held 20 s after the change


if __name__ == "__main__":
    unittest.main()
