"""Hub tests: envelope validation, simulator determinism, and the stage-1 ingest checks.

Run from the repo root:   python3 -m unittest discover -s hub/tests -v
Standard library only.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import envelope  # noqa: E402
import ingest  # noqa: E402
import simulator  # noqa: E402


def good_radar(seq=0):
    return envelope.make("radar", "frame", 1_800_000_000.0, seq,
                         {"gate_move": [1] * 9, "gate_still": [2] * 9}, {"run_id": "t"})


class TestEnvelope(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(envelope.validate(good_radar()), [])

    def test_rejects_unknown_source_and_signal(self):
        e = good_radar(); e["source"] = "toaster"
        self.assertTrue(envelope.validate(e))
        e = good_radar(); e["signal"] = "reading"
        self.assertTrue(envelope.validate(e))

    def test_rejects_bad_types(self):
        for field, bad in [("ts_sensor", -1), ("ts_sensor", "now"), ("seq", -3), ("seq", 1.5), ("seq", True),
                           ("value", [1]), ("meta", None), ("hops", {}), ("ts_sensor", float("nan"))]:
            e = good_radar(); e[field] = bad
            self.assertTrue(envelope.validate(e), field)

    def test_radar_gates_required(self):
        e = good_radar(); e["value"] = {"presence": True}
        self.assertTrue(envelope.validate(e))

    def test_hops_shape(self):
        e = good_radar(); e["hops"] = [{"name": "pi"}]
        self.assertTrue(envelope.validate(e))

    def test_round_trip(self):
        e = good_radar()
        self.assertEqual(envelope.loads(envelope.dumps(e)), e)


class TestSimulator(unittest.TestCase):
    def test_deterministic(self):
        a = [envelope.dumps(e) for e, _ in simulator.generate(seed=7, minutes=1)]
        b = [envelope.dumps(e) for e, _ in simulator.generate(seed=7, minutes=1)]
        self.assertEqual(a, b)

    def test_different_seed_differs(self):
        a = [envelope.dumps(e) for e, _ in simulator.generate(seed=1, minutes=1)]
        b = [envelope.dumps(e) for e, _ in simulator.generate(seed=2, minutes=1)]
        self.assertNotEqual(a, b)

    def test_every_event_valid(self):
        for e, _ in simulator.generate(seed=3, minutes=1):
            self.assertEqual(envelope.validate(e), [], e)

    def test_counts_and_light_model(self):
        evs = [e for e, _ in simulator.generate(seed=1, minutes=4)]
        self.assertEqual(sum(1 for e in evs if e["source"] == "radar"), 4 * 60 * simulator.RADAR_HZ)
        self.assertEqual(sum(1 for e in evs if e["source"] == "light"), 4 * 60 * simulator.LIGHT_HZ)
        lux_off = [e["value"]["lux"] for e in evs if e["source"] == "light" and e["ts_sensor"] - 1_800_000_000.0 < 100]
        lux_on = [e["value"]["lux"] for e in evs if e["source"] == "light" and 130 < e["ts_sensor"] - 1_800_000_000.0 < 170]
        self.assertGreater(sum(lux_on) / len(lux_on), sum(lux_off) / len(lux_off) + 40)  # lamp at 40 adds about 72 lux

    def test_truth_covers_run(self):
        segs = simulator.truth_segments(10)
        self.assertAlmostEqual(segs[0]["t0"], 1_800_000_000.0)
        self.assertAlmostEqual(segs[-1]["t1"], 1_800_000_000.0 + 600)
        for a, b in zip(segs, segs[1:]):
            self.assertAlmostEqual(a["t1"], b["t0"])


class TestIngest(unittest.TestCase):
    def test_ten_minutes_of_fake_radar(self):
        """Stage 1 check: stored count equals published count, no gaps, no duplicates, timestamps monotonic."""
        sink = ingest.MemorySink()
        published = 0
        for e, _ in simulator.generate(seed=1, minutes=10):
            if e["source"] != "radar":
                continue
            published += 1
            ingest.process(envelope.dumps(e), sink, now=e["ts_sensor"] + 0.004)
        self.assertEqual(len(sink.docs), published)
        self.assertEqual(published, 6000)
        s = ingest.check_stream(sink.docs)["radar"]
        self.assertEqual((s["gaps"], s["dups"], s["out_of_order"]), (0, 0, 0))
        self.assertEqual(sink.rejects, [])

    def test_latency_stats(self):
        sink = ingest.MemorySink()
        for e, _ in simulator.generate(seed=1, minutes=1):
            if e["source"] == "radar":
                ingest.process(envelope.dumps(e), sink, now=e["ts_sensor"] + 0.010)
        st = ingest.latency_stats(sink.docs)
        self.assertAlmostEqual(st["p50_ms"], 10.0, delta=0.01)
        self.assertEqual(st["n"], 600)

    def test_gaps_and_duplicates_detected(self):
        sink = ingest.MemorySink()
        e0 = good_radar(0); e1 = good_radar(1); e1["ts_sensor"] += 0.1
        e4 = good_radar(4); e4["ts_sensor"] += 0.4
        dup = good_radar(4); dup["ts_sensor"] += 0.4
        for e in (e0, e1, e4, dup):
            ingest.process(envelope.dumps(e), sink, now=1_800_000_100.0)
        s = ingest.check_stream(sink.docs)["radar"]
        self.assertEqual((s["gaps"], s["dups"]), (2, 1))

    def test_invalid_goes_to_rejects_not_store(self):
        sink = ingest.MemorySink()
        self.assertIsNone(ingest.process("{not json", sink))
        bad = good_radar(); bad["seq"] = -1
        self.assertIsNone(ingest.process(envelope.dumps(bad), sink))
        self.assertEqual(len(sink.docs), 0)
        self.assertEqual(len(sink.rejects), 2)

    def test_ingest_adds_timestamp_and_hop(self):
        sink = ingest.MemorySink()
        doc = ingest.process(envelope.dumps(good_radar()), sink, now=1_800_000_005.0)
        self.assertEqual(doc["ts_ingest"], 1_800_000_005.0)
        self.assertEqual(doc["hops"][-1]["name"], "ingest")

    def test_file_replay_matches(self):
        import tempfile
        d = tempfile.mkdtemp()
        raw = os.path.join(d, "raw.jsonl")
        with open(raw, "w") as fh:
            for e, _ in simulator.generate(seed=2, minutes=1):
                fh.write(envelope.dumps(e) + "\n")
        sink = ingest.FileSink(os.path.join(d, "stored.jsonl"), os.path.join(d, "rej.jsonl"))
        n, bad = ingest.run_file(raw, sink)
        sink.close()
        self.assertEqual(bad, 0)
        with open(os.path.join(d, "stored.jsonl")) as fh:
            self.assertEqual(sum(1 for _ in fh), n)


class TestBatcher(unittest.TestCase):
    def test_flushes_on_age_not_only_size(self):
        import time
        written = []
        b = ingest.Batcher(lambda batch: written.extend(batch), max_size=200, max_age=0.2)
        for i in range(5):
            b.add({"i": i})
        time.sleep(0.7)
        self.assertEqual(len(written), 5)        # a partial batch is written without waiting for 200
        b.close()

    def test_flushes_on_size(self):
        written = []
        b = ingest.Batcher(lambda batch: written.extend(batch), max_size=3, max_age=60)
        for i in range(7):
            b.add({"i": i})
        self.assertEqual(len(written), 6)
        b.close()
        self.assertEqual(len(written), 7)        # close flushes the rest

    def test_failed_write_is_retried(self):
        import time
        calls = {"n": 0}
        written = []
        def flaky(batch):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("db down")
            written.extend(batch)
        b = ingest.Batcher(flaky, max_size=200, max_age=0.2)
        b.add({"i": 1})
        time.sleep(1.0)
        self.assertEqual(written, [{"i": 1}])
        b.close()


if __name__ == "__main__":
    unittest.main()
