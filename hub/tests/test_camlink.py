"""Camera multiplexing over the XIAO link: splitter and snapshot state machine against a fake device (no hardware)."""
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import camlink  # noqa: E402

JPEG = b"\xff\xd8" + bytes(range(256)) * 60 + b"\xff\xd9"


def radar_line(i):
    return (json.dumps({"type": "radar", "t": i, "gate_move": [0] * 9, "gate_still": [0] * 9}) + "\n").encode()


def chunked(sid, jpeg, w=2048, h=1536, chunk=4096, between=b""):
    out = b"BNCS" + struct.pack("<HHHI", sid, w, h, len(jpeg))
    for off in range(0, len(jpeg), chunk):
        part = jpeg[off:off + chunk]
        out += b"BNCK" + struct.pack("<HIH", sid, off, len(part)) + part + between
    out += b"BNCE" + struct.pack("<HII", sid, len(jpeg), sum(jpeg) & 0xFFFFFFFF)
    return out


class SplitterTest(unittest.TestCase):
    def test_lines_and_chunks_interleave_and_survive_any_split(self):
        stream = radar_line(1) + chunked(7, JPEG, between=radar_line(2)) + radar_line(3)
        stream += b"BNCH" + struct.pack("<BHHI", 1, 320, 240, 4) + b"abcd" + radar_line(4)
        for step in (1, 7, 4096, len(stream)):
            sp, msgs = camlink.Splitter(), []
            for i in range(0, len(stream), step):
                msgs += sp.feed(stream[i:i + step])
            radar = [m for m in msgs if isinstance(m, dict)]
            chunks = [m for m in msgs if isinstance(m, tuple) and m[0] == "snap_chunk"]
            self.assertEqual(len(radar), 3 + len(chunks), step)
            self.assertEqual(b"".join(c[3] for c in chunks), JPEG)
            self.assertIn(("live", 320, 240, b"abcd"), msgs)

    def test_jpeg_bytes_that_look_like_newlines_do_not_break_lines(self):
        jpeg = b"\xff\xd8" + b"\n{\"type\":\"radar\"}\n" * 100 + b"\xff\xd9"
        msgs = camlink.Splitter().feed(chunked(1, jpeg) + radar_line(9))
        self.assertEqual([m for m in msgs if isinstance(m, dict)][0]["t"], 9)


class FakeDevice:
    """Answers recorder commands like fw 0.3.0 does and feeds the bytes back through a Splitter."""
    def __init__(self, corrupt=False, silent=False):
        self.sp, self.inbox, self.cam_on, self.sid = camlink.Splitter(), [], False, 0
        self.corrupt, self.silent, self.sent = corrupt, silent, []

    def send(self, cmd):
        self.sent.append(cmd)
        if self.silent:
            return
        if cmd in ("cam on", "cam off"):
            self.cam_on = cmd == "cam on"
            self.inbox.append(json.dumps({"type": "ack", "cmd": "cam", "ok": True, "cam_on": self.cam_on}).encode() + b"\n")
        elif cmd == "snap chunk":
            self.sid += 1
            data = chunked(self.sid, JPEG, between=radar_line(5))
            if self.corrupt:
                data = data.replace(b"\x10\x11\x12", b"\x00\x00\x00", 1)
            self.inbox.append(data + json.dumps({"type": "ack", "cmd": "snap", "ok": True}).encode() + b"\n")

    def pump(self):
        out = []
        while self.inbox:
            out += self.sp.feed(self.inbox.pop(0))
        return out


class CameraTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.events = []

    def tearDown(self):
        shutil.rmtree(self.dir)

    def run_snap(self, dev, **kw):
        cam = camlink.Camera(self.dir, dev.send, lambda k, **x: self.events.append((k, x)))
        cam.SETTLE_S, cam.ACK_TIMEOUT_S, cam.SNAP_TIMEOUT_S = 0.05, 0.3, 0.5
        res = {}
        t = threading.Thread(target=lambda: res.update(cam.request_snap("postit", {"servo": 512}, timeout=3)))
        t.start()
        end = time.time() + 3
        while t.is_alive() and time.time() < end:          # stands in for the recorder loop
            for m in dev.pump():
                cam.on_message(m, time.time())
            cam.tick(time.time())
            time.sleep(0.01)
        t.join()
        return cam, res

    def test_snapshot_saved_with_sidecar_and_camera_switched_off(self):
        dev = FakeDevice()
        cam, res = self.run_snap(dev)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["meta"], {"servo": 512})
        with open(cam.snap_path(res["file"]), "rb") as fh:
            self.assertEqual(fh.read(), JPEG)
        self.assertEqual(dev.sent[0], "cam on")
        self.assertIn("snap chunk", dev.sent)
        self.assertEqual(dev.sent[-1], "cam off")
        self.assertEqual(cam.list_snaps()[0]["file"], res["file"])
        self.assertIsNone(cam.snap_path("../../etc/passwd"))

    def test_damaged_transfer_is_rejected(self):
        cam, res = self.run_snap(FakeDevice(corrupt=True))
        self.assertFalse(res["ok"])
        self.assertIn("damaged", res["error"])
        self.assertEqual(cam.list_snaps(), [])

    def test_no_reply_fails_cleanly(self):
        cam, res = self.run_snap(FakeDevice(silent=True))
        self.assertFalse(res["ok"])
        self.assertEqual(cam.state, "off")


if __name__ == "__main__":
    unittest.main()


class StaleAckTest(unittest.TestCase):
    def test_late_cam_off_reply_does_not_fail_a_preview_start(self):
        events = []
        cam = camlink.Camera(tempfile.mkdtemp(), lambda c: None, lambda k, **x: events.append(k))
        cam.want_preview()
        cam.tick(time.time())
        self.assertEqual(cam.state, "starting")
        cam.on_message({"type": "ack", "cmd": "cam", "ok": True, "cam_on": False}, time.time())   # from the last snap
        self.assertEqual(cam.state, "starting")
        self.assertEqual(events, [])
        cam.on_message({"type": "ack", "cmd": "cam", "ok": True, "cam_on": True}, time.time())
        self.assertEqual(cam.state, "settling")


class TapTest(unittest.TestCase):
    def test_tap_events_are_kept_logged_and_mic_commands_queued(self):
        sent, emitted = [], []
        cam = camlink.Camera(tempfile.mkdtemp(), sent.append, lambda *a, **k: None,
                             lambda *a: emitted.append(a))
        self.assertTrue(cam.on_message({"t": 5, "type": "tap", "n": 2, "gap_ms": 210, "peak": 9000, "bg": 300}, 100.0))
        self.assertTrue(cam.on_message({"t": 6, "type": "knock", "peak": 4000, "bg": 300}, 101.0))
        self.assertTrue(cam.on_message({"type": "mic_cfg", "on": True, "thr": 2500}, 101.5))
        self.assertEqual([e["type"] for e in cam.taps_since(99.0)], ["tap", "knock"])
        self.assertEqual([e["type"] for e in cam.taps_since(100.0)], ["knock"])
        self.assertEqual(emitted[0][:2], ("camera", "tap"))
        self.assertEqual(cam.mic["thr"], 2500)
        cam.mic_command("mic debug on")
        with self.assertRaises(ValueError):
            cam.mic_command("snap")
        cam.tick(102.0)
        self.assertEqual(sent, ["mic debug on"])

    def test_spectrogram_stream_is_buffered_apart_from_taps(self):
        cam = camlink.Camera(tempfile.mkdtemp(), lambda *a: None, lambda *a, **k: None, lambda *a: None)
        self.assertTrue(cam.on_message({"type": "ms", "t": 20, "p": [1, 2, 3, 4], "b": "00" * 32}, 10.0))
        self.assertTrue(cam.on_message({"type": "ack", "cmd": "mic stream", "on": True}, 10.1))
        self.assertEqual(len(cam.micstream_since(9.0)), 1)
        self.assertEqual(cam.taps_since(0), [])
