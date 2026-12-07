"""Recorder tests using a pseudo-terminal as a stand-in XIAO, plus the simulator source.

Run from the repo root:   python3 -m unittest discover -s hub/tests -p 'test_recorder.py' -v
Standard library only. Needs a Unix system with pty (macOS and Linux).
"""
import json
import os
import pty
import select
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import envelope  # noqa: E402
import recorder  # noqa: E402


class FakeXiao(threading.Thread):
    """Answers hello, cfg? and ping on a pty and streams radar frames at 10 Hz."""
    def __init__(self, seconds):
        super().__init__(daemon=True)
        self.master, slave = pty.openpty()
        self.path = os.ttyname(slave)
        self.slave = slave
        self.seconds = seconds
        self.got = []

    def run(self):
        end = time.time() + self.seconds + 8
        n, next_frame, t0 = 0, time.time(), time.time()
        while time.time() < end:
            if select.select([self.master], [], [], 0.02)[0]:
                for line in os.read(self.master, 4096).decode(errors="ignore").splitlines():
                    self.got.append(line)
                    if line == "hello":
                        self.send({"type": "hello", "fw": "xiao-bench", "version": "0.2.0"})
                    elif line == "cfg?":
                        self.send({"type": "cfg", "ok": True, "radar_fw": "test", "sens_move": [50] * 9, "gate_m": 0.2})
                    elif line == "ping":
                        self.send({"type": "pong", "t": int((time.time() - t0) * 1000), "frames": n, "bad": 0, "cam": False})
            if time.time() >= next_frame:
                self.send({"t": int((time.time() - t0) * 1000), "type": "radar", "presence": True, "state": "still", "dist_cm": 80,
                           "energy_move": 5, "energy_still": 90, "gate_move": [1] * 9, "gate_still": [2] * 9, "gate_m": 0.2})
                n += 1
                next_frame += 0.1

    def send(self, obj):
        try:
            os.write(self.master, (json.dumps(obj) + "\n").encode())
        except OSError:
            pass


def read_lines(directory, prefix):
    out = []
    for name in sorted(os.listdir(directory)):
        if name.startswith(prefix + "-") and name.endswith(".jsonl"):
            with open(os.path.join(directory, name)) as fh:
                out.extend(json.loads(line) for line in fh if line.strip())
    return out


def run_recorder(out_dir, run_id, port, duration, source="xiao"):
    argv = ["--run-id", run_id, "--out-dir", out_dir, "--source", source, "--port", port, "--no-light",
            "--duration", str(duration), "--health-every", "1", "--condition", "unit test"]
    recorder.main(argv)


class TestRecorder(unittest.TestCase):
    def test_records_valid_contiguous_envelopes_and_manifest(self):
        out = tempfile.mkdtemp()
        fake = FakeXiao(4)
        fake.start()
        run_recorder(out, "t1", fake.path, 3)
        d = os.path.join(out, "t1")
        radar = read_lines(d, "radar")
        self.assertGreater(len(radar), 20)
        for e in radar:
            self.assertEqual(envelope.validate(e), [], e)
        self.assertEqual([e["seq"] for e in radar], list(range(len(radar))))
        self.assertEqual(radar[0]["meta"]["run_id"], "t1")
        self.assertEqual(len(radar[0]["meta"]["cfg_hash"]), 16)
        self.assertEqual(radar[0]["value"]["gate_still"], [2] * 9)
        self.assertEqual(radar[0]["hops"][0]["name"], "recorder")
        health = read_lines(d, "health")
        self.assertGreaterEqual(len(health), 2)
        for e in health:
            self.assertEqual(envelope.validate(e), [], e)
        with open(os.path.join(d, "manifest.json")) as fh:
            man = json.load(fh)
        self.assertEqual(len(man["sessions"]), 1)
        s = man["sessions"][0]
        self.assertEqual(s["xiao_hello"]["version"], "0.2.0")
        self.assertEqual(s["condition"], "unit test")
        self.assertIn("ended", s)
        kinds = [e["event"] for e in read_lines(d, "events")]
        self.assertIn("recorder_start", kinds)
        self.assertIn("recorder_stop", kinds)

    def test_restart_continues_sequence_and_adds_session(self):
        out = tempfile.mkdtemp()
        f1 = FakeXiao(3); f1.start()
        run_recorder(out, "t2", f1.path, 2)
        first = read_lines(os.path.join(out, "t2"), "radar")
        f2 = FakeXiao(3); f2.start()
        run_recorder(out, "t2", f2.path, 2)
        allr = read_lines(os.path.join(out, "t2"), "radar")
        self.assertGreater(len(allr), len(first))
        self.assertEqual([e["seq"] for e in allr], list(range(len(allr))))   # no repeats, no gap across the restart
        with open(os.path.join(out, "t2", "manifest.json")) as fh:
            man = json.load(fh)
        self.assertEqual(len(man["sessions"]), 2)

    def test_same_radar_settings_give_same_config_hash(self):
        hashes = []
        for rid in ("h1", "h2"):
            out = tempfile.mkdtemp()
            f = FakeXiao(3); f.start()
            run_recorder(out, rid, f.path, 1)
            hashes.append(read_lines(os.path.join(out, rid), "radar")[0]["meta"]["cfg_hash"])
        self.assertEqual(hashes[0], hashes[1])

    def test_simulator_source_writes_valid_files(self):
        out = tempfile.mkdtemp()
        run_recorder(out, "t3", "unused", 2, source="fake")
        d = os.path.join(out, "t3")
        for src in ("radar", "light", "lamp"):
            rows = read_lines(d, src)
            self.assertGreater(len(rows), 0, src)
            for e in rows:
                self.assertEqual(envelope.validate(e), [], e)
            self.assertEqual([e["seq"] for e in rows], list(range(len(rows))))

    def test_last_seq_helper(self):
        d = tempfile.mkdtemp()
        self.assertEqual(recorder.last_seq(d, "radar"), -1)
        w = recorder.HourlyWriter(d, "radar")
        for i in range(3):
            w.write(envelope.make("radar", "frame", 1_800_000_000.0 + i, i, {"gate_move": [1], "gate_still": [1]}), 1_800_000_000.0 + i)
        w.close()
        self.assertEqual(recorder.last_seq(d, "radar"), 2)

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs /proc")
    def test_port_users_sees_another_process(self):
        import subprocess
        d = tempfile.mkdtemp()
        path = os.path.join(d, "fake-port")
        open(path, "w").close()
        p = subprocess.Popen([sys.executable, "-c", "import time; f=open(%r); time.sleep(5)" % path])
        try:
            time.sleep(0.5)
            self.assertIn(p.pid, [pid for pid, _ in recorder.port_users(path)])
        finally:
            p.kill()
            p.wait()
        self.assertEqual(recorder.port_users(path), [])

    def test_port_users_empty_when_nothing_holds_it(self):
        self.assertEqual(recorder.port_users("/nonexistent/port"), [])

    def test_hourly_file_rotation(self):
        d = tempfile.mkdtemp()
        w = recorder.HourlyWriter(d, "light")
        w.write({"a": 1}, 1_800_000_000.0)
        w.write({"a": 2}, 1_800_000_000.0 + 3600)
        w.close()
        self.assertEqual(len([n for n in os.listdir(d) if n.startswith("light-")]), 2)


if __name__ == "__main__":
    unittest.main()


class CameraRoutingTest(unittest.TestCase):
    def test_binary_camera_frames_reach_the_camera(self):
        # Regression: tuples (binary camera frames) were dropped before camera.on_message saw them.
        seen = []

        class Cam:
            def on_message(self, m, now):
                seen.append(m)
                return isinstance(m, tuple)

        r = recorder.Recorder.__new__(recorder.Recorder)
        r.camera = Cam()
        r.handle_json(("snap_chunk", 1, 0, b"x"), 0.0)
        self.assertEqual(seen, [("snap_chunk", 1, 0, b"x")])
