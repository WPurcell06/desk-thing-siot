#!/usr/bin/env python3
"""Log what the Mac is being used for: an app CATEGORY and idle seconds, one row every few seconds.

This is the ground-truth and "social sensing" source for the desk assistant (see
docs/integration-data-plan.md, data set D4). It records no window titles, no URLs and no
document names. The app name is mapped to a category and then discarded unless you pass
--keep-app-name.

    .venv/bin/python tools/mac_activity_log.py --run-id week1 --mqtt-host nas.local --env-file hub/deploy/.env.local
    python3 tools/mac_activity_log.py                    # log every 5 s to data/raw/mac/<run id>/mac-<date>.jsonl
    python3 tools/mac_activity_log.py --interval 10 --out /path/to/file.jsonl
    python3 tools/mac_activity_log.py --once             # print one row and exit (quick check)
    python3 tools/mac_activity_log.py --selftest         # test the parsers on sample text

Needs no extra permissions: it uses `lsappinfo` for the front app and `ioreg` for idle time.
Python 3.9 compatible, standard library only. Stop with Ctrl-C. Rows stay on this Mac;
data/raw/mac/ is git-ignored.

Each line is a common event envelope (source mac, signal activity); the value holds:
  {"ts": unix seconds, "iso": local time, "seq": n, "category": "...", "idle_s": float,
           "idle": true when idle_s >= --idle-after, "gap_s": seconds since the previous row}
A large gap_s means the Mac slept or the logger was not running.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hub"))
import envelope  # noqa: E402

# Order matters: first match wins. Keys are lower-case substrings of the app name.
CATEGORIES = [
    ("coding", ["code", "xcode", "terminal", "iterm", "warp", "cursor", "sublime", "pycharm", "intellij", "android studio", "ghostty", "claude code"]),
    ("meeting", ["zoom", "teams", "facetime", "meet", "webex", "slack huddle"]),
    ("comms", ["slack", "messages", "mail", "outlook", "whatsapp", "telegram", "discord", "signal"]),
    ("writing", ["notion", "obsidian", "pages", "word", "overleaf", "texshop", "texstudio", "bear", "notes", "textedit", "docs"]),
    ("reading", ["preview", "books", "acrobat", "kindle", "reader", "zotero"]),
    ("browsing", ["safari", "chrome", "firefox", "arc", "edge", "brave", "orion"]),
    ("design_cad", ["fusion", "blender", "figma", "illustrator", "photoshop", "sketch", "bambu", "cura", "prusaslicer"]),
    ("music_media", ["spotify", "music", "podcasts", "vlc", "quicktime", "tv"]),
    ("ai", ["claude", "chatgpt", "granola"]),
    ("files_system", ["finder", "system settings", "system preferences", "activity monitor", "preview"]),
]


def categorise(app_name):
    n = (app_name or "").lower()
    if not n:
        return "unknown"
    for cat, keys in CATEGORIES:
        for k in keys:
            if k in n:
                return cat
    return "other"


def front_app_name():
    """Name of the frontmost app via lsappinfo, or '' if it cannot be read."""
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3).stdout.strip()
        if not asn:
            return ""
        info = subprocess.run(["lsappinfo", "info", "-only", "name", asn], capture_output=True, text=True, timeout=3).stdout
        return parse_lsappinfo_name(info)
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_lsappinfo_name(text):
    m = re.search(r'"?LSDisplayName"?\s*=\s*"([^"]*)"', text or "")
    if m:
        return m.group(1)
    m = re.search(r'^\s*"([^"]+)"\s+ASN:', text or "", re.M)
    if m:
        return m.group(1)
    m = re.search(r'name\s*=\s*"([^"]*)"', text or "")
    return m.group(1) if m else ""


def idle_seconds():
    """Seconds since the last keyboard or mouse input, from IOHIDSystem."""
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=3).stdout
        return parse_idle(out)
    except (OSError, subprocess.SubprocessError):
        return None


def parse_idle(text):
    m = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', text or "")
    return int(m.group(1)) / 1e9 if m else None


def mic_in_use():
    """True if any app is capturing from the default microphone. Reads CoreAudio's running flag; needs no microphone permission and records no audio."""
    return _audio_running("dIn ")


def audio_out_in_use():
    """True if any app is playing sound through the default output (music, video, calls). Same CoreAudio flag, output side."""
    return _audio_running("dOut")


def video_assertion():
    """True while an app holds a 'keep the display awake' assertion: video players, browsers playing video, presentations and calls.
    Read from the system-wide counter in `pmset -g assertions`. No permission needed; no app names are kept."""
    try:
        out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True, timeout=3).stdout
        return parse_display_assertion(out)
    except (OSError, subprocess.SubprocessError):
        return None


def parse_display_assertion(text):
    m = re.search(r"^\s*PreventUserIdleDisplaySleep\s+(\d+)", text or "", re.M)
    return bool(int(m.group(1))) if m else None


def _audio_running(default_device_selector):
    try:
        import ctypes
        import ctypes.util
        import struct
        ca = ctypes.CDLL(ctypes.util.find_library("CoreAudio"))

        class Addr(ctypes.Structure):
            _fields_ = [("sel", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("elem", ctypes.c_uint32)]

        def code(t):
            return struct.unpack(">I", t.encode())[0]

        def get(obj, sel):
            a, v, n = Addr(code(sel), code("glob"), 0), ctypes.c_uint32(0), ctypes.c_uint32(4)
            r = ca.AudioObjectGetPropertyData(ctypes.c_uint32(obj), ctypes.byref(a), 0, None, ctypes.byref(n), ctypes.byref(v))
            return r, v.value
        r, dev = get(1, default_device_selector)
        if r != 0 or dev == 0:
            return None
        r, running = get(dev, "gone")
        return bool(running) if r == 0 else None
    except Exception:  # noqa: BLE001
        return None


def screen_locked():
    try:
        import Quartz
        d = Quartz.CGSessionCopyCurrentDictionary()
        return bool(d.get("CGSSessionScreenIsLocked", 0)) if d else None
    except Exception:  # noqa: BLE001
        return None


def infer_state(idle_s, mic, locked, media=False, active_within=60.0, idle_after=600.0):
    """What the Mac's signals say you are doing, in this order:
      away      screen locked (rows are also missing while the Mac sleeps or is off, which means away)
      meeting   microphone in use
      working   typed or used the mouse in the last minute
      watching  no input for a minute or more while video or audio is playing (media: video assertion or audio output running)
      working   no media and idle for less than ten minutes (reading, thinking): assumed still working
      idle      no media and no input for ten minutes or more, screen still unlocked (could be away, so the radar decides)
    A proxy label from signals that are independent of the radar, so it can check a radar-only estimator. It is weakest on the
    passive cases (music is counted as media, a phone call or reading on paper looks like working), which is where manual labels check it."""
    if locked:
        return "away"
    if mic:
        return "meeting"
    if idle_s is None:
        return "unknown"
    if idle_s < active_within:
        return "working"
    if media:
        return "watching"
    return "working" if idle_s < idle_after else "idle"


def sample(seq, last_ts, idle_after, keep_name):
    now = time.time()
    name = front_app_name()
    idle = idle_seconds()
    row = {
        "ts": round(now, 3),
        "iso": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
        "seq": seq,
        "category": categorise(name),
        "idle_s": None if idle is None else round(idle, 1),
        "idle": bool(idle is not None and idle >= idle_after),
        "gap_s": None if last_ts is None else round(now - last_ts, 1),
    }
    row["mic"], row["locked"] = mic_in_use(), screen_locked()
    row["video"], row["audio_out"] = video_assertion(), audio_out_in_use()
    row["auto_state"] = infer_state(idle, row["mic"], row["locked"], bool(row["video"] or row["audio_out"]))
    if keep_name:
        row["app"] = name
    return row, now


def to_envelope(row, seq, run_id):
    """Wrap one logger row in the common event envelope (source mac, signal activity)."""
    value = {k: row[k] for k in ("category", "idle_s", "idle", "gap_s", "mic", "locked", "video", "audio_out", "auto_state") if k in row}
    if "app" in row:
        value["app"] = row["app"]
    env = envelope.make("mac", "activity", row["ts"], seq, value, {"run_id": run_id, "node": "mac-logger"})
    return envelope.add_hop(env, "mac-logger", row["ts"])


def last_seq(directory):
    """Highest seq already written in this run's folder, or -1 (so a restart continues the sequence)."""
    best = -1
    try:
        names = sorted(n for n in os.listdir(directory) if n.endswith(".jsonl"))
    except OSError:
        return -1
    for name in reversed(names):
        try:
            with open(os.path.join(directory, name), "rb") as fh:
                for line in reversed(fh.read()[-4096:].splitlines()):
                    try:
                        return json.loads(line)["seq"]
                    except (ValueError, KeyError, TypeError):
                        continue
        except OSError:
            continue
    return best


def selftest():
    ok = True
    def check(name, got, want):
        nonlocal ok
        good = got == want
        ok &= good
        print("%s %s" % ("PASS" if good else "FAIL", name), "" if good else "(got %r, want %r)" % (got, want))
    check("lsappinfo name", parse_lsappinfo_name('"LSDisplayName"="Safari"'), "Safari")
    check("lsappinfo name spaced", parse_lsappinfo_name('"LSDisplayName" = "Visual Studio Code"'), "Visual Studio Code")
    check("lsappinfo asn form", parse_lsappinfo_name('"Claude" ASN:0x0-0x45f05ec: (in front) \n    bundleID=[ NULL ]'), "Claude")
    check("idle ns to s", parse_idle('    "HIDIdleTime" = 2500000000'), 2.5)
    check("idle missing", parse_idle("nothing here"), None)
    check("cat code", categorise("Visual Studio Code"), "coding")
    check("cat terminal", categorise("Terminal"), "coding")
    check("cat browser", categorise("Google Chrome"), "browsing")
    check("cat unknown", categorise(""), "unknown")
    check("cat other", categorise("Calculator"), "other")
    check("typing is working", infer_state(3.0, False, False), "working")
    check("mic is a meeting", infer_state(300.0, True, False), "meeting")
    check("still with media playing is watching", infer_state(300.0, False, False, True), "watching")
    check("typing with media on is working", infer_state(3.0, False, False, True), "working")
    check("short idle without media is working", infer_state(300.0, False, False), "working")
    check("long idle without media is idle", infer_state(900.0, False, False), "idle")
    check("locked is away", infer_state(1.0, True, True), "away")
    check("display assertion parsed on", parse_display_assertion("   PreventUserIdleDisplaySleep    1\n"), True)
    check("display assertion parsed off", parse_display_assertion("   PreventUserIdleDisplaySleep    0\n"), False)
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--interval", type=float, default=5.0, help="seconds between rows (default 5)")
    ap.add_argument("--out", help="JSONL path (default data/raw/mac/<run id>/mac-<date>.jsonl)")
    ap.add_argument("--idle-after", type=float, default=60.0, help="seconds without input counted as idle (default 60)")
    ap.add_argument("--keep-app-name", action="store_true", help="also store the app name (default: category only)")
    ap.add_argument("--once", action="store_true", help="print one row and exit")
    ap.add_argument("--run-id", default="week1", help="run id stored in every event (use the recorder's)")
    ap.add_argument("--mqtt-host", default="", help="also publish to this broker (best effort; the file is the record)")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--env-file", help="file with MQTT_USER and MQTT_PASSWORD (git-ignored)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    if a.once:
        row, _ = sample(0, None, a.idle_after, a.keep_app_name)
        print(json.dumps(row))
        return
    folder = os.path.join("data", "raw", "mac", a.run_id)
    out = a.out or os.path.join(folder, datetime.now().strftime("mac-%Y%m%d.jsonl"))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    pub = None
    if a.mqtt_host:
        import publisher
        if a.env_file:
            publisher.load_env_file(a.env_file)
        pub = publisher.Publisher(a.mqtt_host, a.mqtt_port, "deskhub-mac-logger-" + a.run_id, log=lambda m: print(m, flush=True))
    seq, last = last_seq(os.path.dirname(out)) + 1, None
    print("logging category and idle time as run %s to %s every %.0f s, from seq %d (Ctrl-C to stop)" % (a.run_id, out, a.interval, seq), flush=True)
    n = 0
    try:
        with open(out, "a", buffering=1) as fh:
            while True:
                row, last = sample(seq, last, a.idle_after, a.keep_app_name)
                env = to_envelope(row, seq, a.run_id)
                fh.write(envelope.dumps(env) + "\n")
                if pub:
                    pub.publish(env)
                seq += 1
                n += 1
                time.sleep(max(0.5, a.interval - (time.time() - last)))
    except KeyboardInterrupt:
        print("stopped after %d rows" % n)
    finally:
        if pub:
            pub.close()


if __name__ == "__main__":
    main()
