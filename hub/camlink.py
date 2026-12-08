"""Camera over the XIAO's USB link, owned by the recorder (fw 0.3.0+). Python 3.9 compatible, standard library only.

The recorder is the only program that may open /dev/xiao (opening it resets the board), so the camera rides on the
same link as the radar instead of a second channel. The byte stream mixes three things:

    NDJSON lines                       radar frames, acks, pongs ...
    BNCH | kind u8 | w u16 | h u16 | len u32 | JPEG          one live preview frame (QVGA, ~5 KB)
    BNCS / BNCK / BNCE                                      a full-res still sent in 4 KB chunks (see cam_usb.h)

Splitter turns that stream into messages. Camera is the state machine that switches the camera on only for as long as
a request needs it, takes the still, checks it, saves it with a JSON sidecar and switches the camera off again.
Nothing is processed on the device or here: the JPEG is stored as the sensor produced it, and text extraction runs
later on the NAS/cloud (postits/).
"""
import collections
import json
import os
import queue
import struct
import threading
import time
from datetime import datetime, timezone

MAGICS = (b"BNCH", b"BNCS", b"BNCK", b"BNCE")
MAX_BUF = 2_000_000


class Splitter:
    """Feed raw bytes, get back a list of messages:
    dict (a JSON line), or ("live", w, h, jpeg), ("snap_start", id, w, h, total), ("snap_chunk", id, offset, data),
    ("snap_end", id, total, sum)."""

    def __init__(self):
        self.buf = b""

    def feed(self, data):
        self.buf += data
        out = []
        while self.buf:
            nl = self.buf.find(b"\n")
            mpos = min((p for p in (self.buf.find(m) for m in MAGICS) if p >= 0), default=-1)
            if mpos >= 0 and (nl < 0 or mpos < nl):
                if mpos > 0:                                # junk before a binary frame (e.g. boot noise): drop it
                    self.buf = self.buf[mpos:]
                msg, used = self._binary()
                if used == 0:
                    break                                   # incomplete: wait for more bytes
                self.buf = self.buf[used:]
                if msg is not None:
                    out.append(msg)
                continue
            if nl < 0:
                break
            line, self.buf = self.buf[:nl], self.buf[nl + 1:]
            line = line.strip()
            if line.startswith(b"{"):
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
        if len(self.buf) > MAX_BUF:
            self.buf = b""
        return out

    def _binary(self):
        b, magic = self.buf, self.buf[:4]
        if magic == b"BNCH":
            if len(b) < 13:
                return None, 0
            kind, w, h, n = struct.unpack_from("<BHHI", b, 4)
            if n > MAX_BUF:
                return None, 4                              # corrupt header: skip the magic and resync
            if len(b) < 13 + n:
                return None, 0
            jpeg = b[13:13 + n]
            return (("live" if kind == 1 else "snap_whole"), w, h, jpeg), 13 + n
        if magic == b"BNCS":
            if len(b) < 14:
                return None, 0
            sid, w, h, total = struct.unpack_from("<HHHI", b, 4)
            return ("snap_start", sid, w, h, total), 14
        if magic == b"BNCK":
            if len(b) < 12:
                return None, 0
            sid, off, n = struct.unpack_from("<HIH", b, 4)
            if len(b) < 12 + n:
                return None, 0
            return ("snap_chunk", sid, off, b[12:12 + n]), 12 + n
        if magic == b"BNCE":
            if len(b) < 14:
                return None, 0
            sid, total, s = struct.unpack_from("<HII", b, 4)
            return ("snap_end", sid, total, s), 14
        return None, 4


class SnapRequest:
    def __init__(self, tag, meta):
        self.tag, self.meta = tag, meta
        self.done = threading.Event()
        self.result = None


class Camera:
    """Called from the recorder's single loop thread (tick/on_message); requests arrive from API threads."""
    PREVIEW_IDLE_S = 20      # live preview switches itself off this long after the last frame was fetched
    SETTLE_S = 1.5           # live frames after `cam on` before the still, so exposure has settled
    ACK_TIMEOUT_S = 8
    SNAP_TIMEOUT_S = 25

    def __init__(self, out_dir, send, event, emit=None):
        self.dir = os.path.join(out_dir, "snaps")
        self.send, self.event, self.emit = send, event, emit
        self.requests = queue.Queue()
        self.state = "off"           # off | starting | settling | snapping | live
        self.cam_on = False
        self.cur = None              # SnapRequest in progress
        self.deadline = 0.0
        self.parts = None            # (id, w, h, total, bytearray, sum)
        self.preview_until = 0.0
        self.lock = threading.Lock()
        self.latest = None           # (t, w, h, jpeg) live frame
        self.stats = {"snaps": 0, "snap_fail": 0, "live_frames": 0, "last_snap": None, "last_error": None}
        self.taps = collections.deque(maxlen=200)   # mic events from fw 0.4.0: tap (double knock), knock/mic (debug)
        self.mic = None                             # last mic status line
        self.micstream = collections.deque(maxlen=3000)   # fw 0.5.0 `mic stream`: 4 spectrogram frames per line, ~60 s
        self.cmds = queue.Queue()                   # device commands from API threads, sent by the loop

    # ---- API side (any thread)
    def request_snap(self, tag="", meta=None, timeout=35):
        r = SnapRequest(tag or "snap", meta or {})
        self.requests.put(r)
        r.done.wait(timeout)
        return r.result or {"ok": False, "error": "timed out waiting for the recorder loop"}

    def want_preview(self, seconds=None):
        self.preview_until = time.time() + (seconds or self.PREVIEW_IDLE_S)

    def stop_preview(self):
        self.preview_until = 0.0

    def taps_since(self, since):
        """Mic events received after `since` (recorder clock, seconds)."""
        with self.lock:
            return [e for e in self.taps if e["at"] > since]

    def micstream_since(self, since):
        """Spectrogram lines received after `since` (recorder clock)."""
        with self.lock:
            return [e for e in self.micstream if e["at"] > since]

    def mic_command(self, cmd):
        """Queue a `mic ...` command for the device (the loop sends it)."""
        if not cmd.startswith("mic") or len(cmd) > 60:
            raise ValueError("only mic commands")
        self.cmds.put(cmd)

    def latest_frame(self):
        with self.lock:
            return self.latest

    def status(self):
        return {"state": self.state, "cam_on": self.cam_on, "preview": time.time() < self.preview_until,
                "queued": self.requests.qsize(), **self.stats}

    def list_snaps(self, limit=50):
        out = []
        if not os.path.isdir(self.dir):
            return out
        for day in sorted(os.listdir(self.dir), reverse=True):
            d = os.path.join(self.dir, day)
            if not os.path.isdir(d):
                continue
            for n in sorted(os.listdir(d), reverse=True):
                if n.endswith(".json"):
                    try:
                        with open(os.path.join(d, n)) as fh:
                            out.append(json.load(fh))
                    except (OSError, ValueError):
                        pass
                    if len(out) >= limit:
                        return out
        return out

    def snap_path(self, name):
        """Absolute path of a saved JPEG by its file name, or None (no path tricks)."""
        if "/" in name or "\\" in name or not name.endswith(".jpg") or not name.startswith("snap-"):
            return None
        p = os.path.join(self.dir, name[5:13], name)
        return p if os.path.isfile(p) else None

    # ---- loop side (recorder thread)
    def on_message(self, m, now):
        """Returns True if the message was camera traffic (the recorder then ignores it)."""
        if isinstance(m, tuple):
            kind = m[0]
            if kind == "live":
                with self.lock:
                    self.latest = (now, m[1], m[2], m[3])
                self.stats["live_frames"] += 1
            elif kind == "snap_start" and self.state == "snapping":
                self.parts = [m[1], m[2], m[3], m[4], bytearray(m[4]), 0]
            elif kind == "snap_chunk" and self.parts and m[1] == self.parts[0]:
                off, data = m[2], m[3]
                if off + len(data) <= self.parts[3]:
                    self.parts[4][off:off + len(data)] = data
                    self.parts[5] += len(data)
            elif kind == "snap_end" and self.parts and m[1] == self.parts[0]:
                self._finish_snap(now, m[2], m[3])
            return True
        if isinstance(m, dict) and m.get("type") == "ms":
            with self.lock:
                self.micstream.append({"t": m.get("t"), "p": m.get("p"), "b": m.get("b"), "at": now})
            return True
        if isinstance(m, dict) and m.get("type") in ("tap", "knock", "mic", "cand"):   # cand: fw 0.6.0 debug, every model candidate
            with self.lock:
                self.taps.append({**m, "at": now})
            if m.get("type") == "tap" and self.emit:
                self.emit("camera", "tap", now, {k: v for k, v in m.items() if k != "type"})
            return True
        if isinstance(m, dict) and m.get("type") == "ack" and m.get("cmd") == "mic stream":
            return True
        if isinstance(m, dict) and m.get("type") == "mic_cfg" or (isinstance(m, dict) and m.get("type") == "ack" and "thr" in m):
            self.mic = m
            return True
        if isinstance(m, dict) and m.get("type") == "ack" and m.get("cmd") in ("cam", "snap", "cam fps", "cam res", "cam q"):
            if m.get("cmd") == "cam":
                self.cam_on = bool(m.get("cam_on"))
                if self.state == "starting":
                    if m.get("ok") and self.cam_on:
                        self.state, self.deadline = "settling", now + self.SETTLE_S
                    elif not m.get("ok"):
                        self._fail(m.get("msg") or "camera did not switch on")
                    # ok but off: the late reply to an earlier `cam off`; keep waiting for the `cam on` reply
            elif m.get("cmd") == "snap" and self.state == "snapping" and not m.get("ok"):
                self._fail(m.get("msg") or "snapshot failed on the device")
            return True
        return False

    def tick(self, now):
        while not self.cmds.empty():
            self.send(self.cmds.get_nowait())
        if self.state == "off" or self.state == "live":
            if self.cur is None:
                try:
                    self.cur = self.requests.get_nowait()
                except queue.Empty:
                    self.cur = None
            if self.cur is not None:
                if self.cam_on:
                    self.state, self.deadline = "settling", now + 0.3
                else:
                    self._cam(True, now)
                    self.state, self.deadline = "starting", now + self.ACK_TIMEOUT_S
                return
            if self.state == "off" and now < self.preview_until:
                self._cam(True, now)
                self.state, self.deadline = "starting", now + self.ACK_TIMEOUT_S
            elif self.state == "live" and now >= self.preview_until:
                self._cam(False, now)
                self.state = "off"
            return
        if self.state == "starting" and now > self.deadline:
            if self.cur is None:                            # preview start that never got an ack
                self.state = "off"
                return
            self._fail("no reply to `cam on` (old firmware, or the camera ribbon is loose)")
        elif self.state == "settling" and now >= self.deadline:
            if self.cur is None:
                self.state = "live"
                return
            self.parts = None
            self.send("snap chunk")
            self.state, self.deadline = "snapping", now + self.SNAP_TIMEOUT_S
        elif self.state == "snapping" and now > self.deadline:
            self._fail("snapshot did not arrive in %d s" % self.SNAP_TIMEOUT_S)

    def _cam(self, on, now):
        if on:
            self.send("cam on")
            self.send("cam fps 4")                          # light live traffic: radar keeps the link
        else:
            self.send("cam off")
        self.cam_on = on if not on else self.cam_on

    def _after(self, now):
        if now < self.preview_until:
            self.state = "live"
        else:
            self._cam(False, now)
            self.state = "off"

    def _fail(self, why):
        now = time.time()
        self.stats["snap_fail"] += 1
        self.stats["last_error"] = why
        self.event("camera_snap_failed", error=why, tag=self.cur.tag if self.cur else None)
        if self.cur:
            self.cur.result = {"ok": False, "error": why}
            self.cur.done.set()
        self.cur, self.parts = None, None
        self._after(now)

    def _finish_snap(self, now, total, checksum):
        sid, w, h, expect, data, got = self.parts
        self.parts = None
        if got != expect or total != expect or (sum(data) & 0xFFFFFFFF) != checksum:
            return self._fail("snapshot damaged in transit (%d of %d bytes, checksum %s)" % (got, expect, "bad"))
        if not (data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"):
            return self._fail("snapshot is not a complete JPEG")
        utc = datetime.fromtimestamp(now, timezone.utc)
        tag = "".join(c for c in (self.cur.tag if self.cur else "snap") if c.isalnum() or c in "-_")[:24] or "snap"
        name = "snap-%s-%s.jpg" % (utc.strftime("%Y%m%d-%H%M%S"), tag)
        day = os.path.join(self.dir, utc.strftime("%Y%m%d"))
        os.makedirs(day, exist_ok=True)
        path = os.path.join(day, name)
        with open(path + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(path + ".tmp", path)
        side = {"file": name, "t": now, "iso": utc.isoformat(timespec="milliseconds"), "tag": tag, "w": w, "h": h,
                "bytes": len(data), "device_id": sid, "meta": (self.cur.meta if self.cur else {})}
        with open(path[:-4] + ".json", "w") as fh:
            json.dump(side, fh, indent=1)
        self.stats["snaps"] += 1
        self.stats["last_snap"] = name
        self.event("camera_snap", file=name, w=w, h=h, bytes=len(data), tag=tag)
        if self.emit:                                       # metadata only on the data stream / MQTT, never the image
            try:
                self.emit("camera", "snap", now, {"file": name, "w": w, "h": h, "bytes": len(data), "tag": tag, "meta": side["meta"]})
            except Exception:  # noqa: BLE001
                pass
        if self.cur:
            self.cur.result = dict(side, ok=True)
            self.cur.done.set()
        self.cur = None
        self._after(now)
