#!/usr/bin/env python3
"""Desk Hub recorder: the data run's source of truth. Runs on the Pi.

Owns the XIAO radar link and the OPT4048 light sensor, and writes everything raw, with timestamps, to
hourly JSONL files. It also publishes the same envelopes to the NAS broker when it can. If the network or the
NAS is down it keeps recording to files, so a hub problem can never cost data; the hub can replay the files later.

    python3 hub/recorder.py --run-id week1 --condition "ceiling on" --note "first run"
    python3 hub/recorder.py --run-id week1 --env-file ~/.config/desk-recorder.env --mqtt-host nas.local
    python3 hub/recorder.py --source fake --duration 30 --run-id test      # simulator, no hardware (tests the pipeline)
    python3 hub/recorder.py --selftest

Output (default ~/bench-data/<run_id>/): radar-YYYYMMDDHH.jsonl, light-..., health-..., events.jsonl (starts, stops,
gaps) and manifest.json (config hash, firmware, radar settings, throttle flags at start, clock state).
Only one program can own the XIAO: stop the kiosk app first (the systemd unit does this with Conflicts=bench.service).
MQTT login comes from MQTT_USER and MQTT_PASSWORD in the environment or --env-file, never the command line.
Python 3.9 compatible; needs smbus2 (apt: python3-smbus2) for the light sensor and paho-mqtt only for publishing.
"""
import argparse
import hashlib
import json
import os
import platform
import select
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envelope  # noqa: E402
import recorder_api  # noqa: E402
import camlink  # noqa: E402
import lamp_state  # noqa: E402

VERSION = "0.5.0"
NODE = "pi-recorder"


# ------------------------------------------------------------------ files
class HourlyWriter:
    """Append JSONL lines to <dir>/<source>-YYYYMMDDHH.jsonl (UTC hour), fsync every few seconds."""
    def __init__(self, directory, source, sync_every=5.0):
        self.dir, self.source, self.sync_every = directory, source, sync_every
        self.fh, self.name, self.last_sync = None, None, time.time()

    def write(self, obj, t=None):
        t = time.time() if t is None else t
        name = "%s-%s.jsonl" % (self.source, datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%d%H"))
        if name != self.name:
            self.close()
            self.fh = open(os.path.join(self.dir, name), "a", buffering=1)
            self.name = name
        self.fh.write(envelope.dumps(obj) if "v" in obj and "source" in obj else json.dumps(obj, separators=(",", ":")))
        self.fh.write("\n")
        if time.time() - self.last_sync >= self.sync_every:
            self.sync()

    def sync(self):
        if self.fh:
            self.fh.flush()
            try:
                os.fsync(self.fh.fileno())
            except OSError:
                pass
        self.last_sync = time.time()

    def close(self):
        if self.fh:
            self.sync()
            self.fh.close()
            self.fh = None


def last_seq(directory, source):
    """Highest seq already written for a source in this run directory, or -1."""
    best = -1
    try:
        names = sorted(n for n in os.listdir(directory) if n.startswith(source + "-") and n.endswith(".jsonl"))
    except OSError:
        return -1
    for name in reversed(names):
        try:
            with open(os.path.join(directory, name), "rb") as fh:
                data = fh.read()[-4096:]
            for line in reversed(data.splitlines()):
                try:
                    best = max(best, json.loads(line)["seq"])
                    return best
                except (ValueError, KeyError, TypeError):
                    continue
        except OSError:
            continue
    return best


# ------------------------------------------------------------------ system facts
def file_sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


def sh(cmd, timeout=3):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def throttled():
    out = sh(["vcgencmd", "get_throttled"])          # throttled=0x50005
    try:
        v = int(out.split("=")[1], 16)
    except (IndexError, ValueError):
        return None
    return {"hex": "0x%x" % v, "under_voltage_now": bool(v & 0x1), "throttled_now": bool(v & 0x4),
            "under_voltage_seen": bool(v & 0x10000), "throttled_seen": bool(v & 0x40000)}


def temp_c():
    out = sh(["vcgencmd", "measure_temp"])           # temp=47.2'C
    try:
        return float(out.split("=")[1].split("'")[0])
    except (IndexError, ValueError):
        return None


def mem_available_mb():
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemAvailable"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except OSError:
        pass
    return None


def health_value(directory, counters, pong):
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        load1 = None
    try:
        st = os.statvfs(directory)
        free_gb = round(st.f_bavail * st.f_frsize / 1e9, 2)
    except OSError:
        free_gb = None
    return {"throttled": throttled(), "temp_c": temp_c(), "load1": load1, "mem_available_mb": mem_available_mb(),
            "disk_free_gb": free_gb, "xiao_pong": pong, "counters": dict(counters)}


def port_users(port):
    """Other processes holding the serial port open (Linux, via /proc). Two readers would split the radar bytes between them."""
    me, out = os.getpid(), []
    try:
        real = os.path.realpath(port)
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or int(pid) == me:
                continue
            try:
                for fd in os.listdir("/proc/%s/fd" % pid):
                    if os.path.realpath("/proc/%s/fd/%s" % (pid, fd)) == real:
                        with open("/proc/%s/comm" % pid) as fh:
                            out.append((int(pid), fh.read().strip()))
                        break
            except OSError:
                continue
    except OSError:
        pass
    return out


# ------------------------------------------------------------------ XIAO serial link
class Link:
    """The XIAO's USB link: NDJSON lines plus binary camera frames (camlink.Splitter). read() returns dicts for JSON
    lines and tuples for camera traffic."""
    def __init__(self, port):
        import tty
        self.port = port
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(self.fd)
        self.split = camlink.Splitter()

    def send(self, cmd):
        os.write(self.fd, (cmd + "\n").encode())

    def read(self, timeout):
        """Return a list of parsed JSON dicts waiting on the port (waits up to timeout seconds for bytes)."""
        if select.select([self.fd], [], [], timeout)[0]:
            return self.split.feed(os.read(self.fd, 65536))
        return []

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


# ------------------------------------------------------------------ recorder
class Recorder:
    def __init__(self, args):
        self.a = args
        self.dir = os.path.join(os.path.expanduser(args.out_dir), args.run_id)
        os.makedirs(self.dir, exist_ok=True)
        self.writers = {}
        self.seq = {}
        self.cfg_hash = "pending"
        self.meta = {"run_id": args.run_id, "cfg_hash": self.cfg_hash, "node": NODE}
        self.counters = {"radar": 0, "light": 0, "light_err": 0, "health": 0, "reopen": 0, "published": 0, "radar_no_gates": 0}
        self.pong = None
        self.hello, self.cfg = None, None
        self.stop = False
        self.pub = None
        self.gap_since = None
        self.agg = recorder_api.Aggregator()
        self.api = None
        self.lamp = lamp_state.LampState()
        self.started = time.time()
        self.link = None
        self.camera = camlink.Camera(self.dir, self._send, self.event, self.emit)

    # ---- output
    def writer(self, name):
        if name not in self.writers:
            self.writers[name] = HourlyWriter(self.dir, name)
        return self.writers[name]

    def event(self, kind, **extra):
        rec = {"t": time.time(), "iso": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "event": kind}
        rec.update(extra)
        self.writer("events").write(rec)
        print("[%s] %s %s" % (rec["iso"][11:19], kind, extra if extra else ""), flush=True)

    def next_seq(self, source):
        if source not in self.seq:
            self.seq[source] = last_seq(self.dir, source) + 1
        n = self.seq[source]
        self.seq[source] += 1
        return n

    def emit(self, source, signal, ts, value):
        env = envelope.make(source, signal, ts, self.next_seq(source), value, dict(self.meta))
        envelope.add_hop(env, "recorder")
        self.writer(source).write(env, ts)
        try:
            self.agg.add_env(env)
        except Exception:  # noqa: BLE001
            pass                       # the data service must never affect recording
        if self.pub is not None:
            self.pub.publish(env)
        return env

    # ---- publishing
    def start_publisher(self):
        if not self.a.mqtt_host:
            return
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            self.event("publish_disabled", reason="paho-mqtt not installed")
            return
        user, pw = os.environ.get("MQTT_USER"), os.environ.get("MQTT_PASSWORD")
        c = mqtt.Client(client_id="desk-recorder-%s" % self.a.run_id)
        if user:
            c.username_pw_set(user, pw or "")
        c.max_queued_messages_set(20000)
        def on_connect(cl, ud, fl, rc, *x):
            self.event("mqtt_connect", rc=rc)
            for t in self.lamp.topics():
                cl.subscribe(t, qos=1)          # the lamp's real state, published by the kiosk's MQTT bridge

        def on_message(cl, ud, msg):
            try:
                value = self.lamp.update(msg.topic, msg.payload.decode("utf-8", "replace"))
                if value is not None:
                    self.emit("lamp", "state", time.time(), value)
            except Exception as e:  # noqa: BLE001
                self.event("lamp_state_error", error=str(e))
        c.on_connect, c.on_message = on_connect, on_message
        c.on_disconnect = lambda cl, ud, rc, *x: self.event("mqtt_disconnect", rc=rc)
        try:
            c.connect_async(self.a.mqtt_host, self.a.mqtt_port, keepalive=30)
            c.loop_start()
        except Exception as e:  # noqa: BLE001
            self.event("publish_disabled", reason=str(e))
            return
        outer = self

        class Pub:
            def publish(self, env):
                try:
                    c.publish("desk/%s/%s" % (env["source"], env["signal"]), envelope.dumps(env), qos=1)
                    outer.counters["published"] += 1
                except Exception:  # noqa: BLE001
                    pass

            def stop(self):
                c.loop_stop()
                c.disconnect()
        self.pub = Pub()

    def _send(self, cmd):
        if self.link is not None:
            try:
                self.link.send(cmd)
            except OSError as e:
                self.event("xiao_send_failed", cmd=cmd, error=str(e))

    # ---- radar
    def handle_json(self, msg, t_recv):
        if self.camera.on_message(msg, t_recv) or not isinstance(msg, dict):   # camera first: frames are tuples
            return
        typ = msg.get("type")
        if typ == "radar":
            if "gate_move" not in msg:
                self.counters["radar_no_gates"] += 1
                return
            value = {k: v for k, v in msg.items() if k not in ("type", "t")}
            value["t_dev"] = msg.get("t")
            self.emit("radar", "frame", t_recv, value)
            self.counters["radar"] += 1
        elif typ == "pong":
            self.pong = {k: msg.get(k) for k in ("t", "frames", "bad", "cam")}
        elif typ == "hello":
            self.hello = msg
        elif typ == "cfg":
            self.cfg = msg

    def set_cfg_hash(self):
        core = {"fw": (self.hello or {}).get("fw"), "version": (self.hello or {}).get("version"),
                "cfg": {k: v for k, v in (self.cfg or {}).items() if k not in ("t", "type")},
                "recorder": VERSION}
        self.cfg_hash = hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]
        self.meta["cfg_hash"] = self.cfg_hash

    def write_manifest(self, ended=False):
        path = os.path.join(self.dir, "manifest.json")
        try:
            with open(path) as fh:
                man = json.load(fh)
        except (OSError, ValueError):
            man = {"run_id": self.a.run_id, "sessions": []}
        if not ended:
            man["sessions"].append({
                "started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "host": socket.gethostname(),
                "recorder_version": VERSION, "python": platform.python_version(), "kernel": platform.release(),
                "source": self.a.source, "condition": self.a.condition, "note": self.a.note,
                "cfg_hash": self.cfg_hash, "xiao_hello": self.hello, "radar_cfg": self.cfg,
                "throttled_at_start": throttled(), "mqtt_host": self.a.mqtt_host or None,
                "recorder_sha256": file_sha256(os.path.abspath(__file__))})
        else:
            if man["sessions"]:
                man["sessions"][-1]["ended"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                man["sessions"][-1]["counters"] = dict(self.counters)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(man, fh, indent=2)
        os.replace(tmp, path)

    def status(self):
        return {"run_id": self.a.run_id, "source": self.a.source, "recording": not self.stop, "cfg_hash": self.cfg_hash,
                "uptime_s": round(time.time() - self.started, 1), "counters": dict(self.counters), "pong": self.pong,
                "condition": self.a.condition, "mqtt_host": self.a.mqtt_host or None, "radar_gap": self.gap_since is not None,
                "throttled": throttled(), "version": VERSION, "camera": self.camera.status()}

    # ---- main loops
    def run(self):
        signal.signal(signal.SIGTERM, lambda *a: setattr(self, "stop", True))
        signal.signal(signal.SIGINT, lambda *a: setattr(self, "stop", True))
        try:
            self.start_publisher()
            if self.a.api_port:
                self.api = recorder_api.start(self.agg, self.status, self.a.api_bind, self.a.api_port, camera=self.camera)
            if self.a.source == "fake":
                self.run_fake()
            else:
                self.run_xiao()
        finally:
            self.event("recorder_stop", counters=dict(self.counters))
            self.write_manifest(ended=True)
            if self.api:
                self.api.shutdown()
                self.api.server_close()
            if self.pub:
                self.pub.stop()
            for w in self.writers.values():
                w.close()

    def open_link(self):
        link = Link(self.a.port)
        self.link = link
        self.camera.cam_on = False                          # opening the port resets the board: camera is off
        if self.camera.state != "off":
            self.camera.state = "off"
        for cmd in ("hello", "eng on", "cfg?"):
            link.send(cmd)
        return link

    def run_xiao(self):
        light = self.open_light()
        link, buffered = None, []
        busy_until = time.time() + 30
        while not self.stop:
            users = port_users(self.a.port)
            if not users:
                break
            self.event("xiao_port_busy", used_by=users, hint="stop the kiosk's XIAO reader: set [xiao] enabled = false in ~/bench/bench.toml and restart bench")
            if time.time() > busy_until:
                self.event("fatal", error="another process has the XIAO open; refusing to record a split stream")
                return
            time.sleep(5)
        deadline = time.time() + 20
        while link is None and not self.stop and time.time() < deadline:
            try:
                link = self.open_link()
            except OSError as e:
                self.event("xiao_open_failed", error=str(e))
                time.sleep(2)
        if link is None:
            self.event("fatal", error="could not open the XIAO (is the kiosk app still running?)")
            return
        # handshake: wait up to 6 s for hello and cfg, keeping any radar frames that arrive meanwhile
        t_end = time.time() + 6
        while time.time() < t_end and not (self.hello and self.cfg) and not self.stop:
            now = time.time()
            for m in link.read(0.2):
                if isinstance(m, dict) and m.get("type") == "radar":
                    buffered.append((now, m))
                else:
                    self.handle_json(m, now)
        self.set_cfg_hash()
        self.write_manifest()
        self.event("recorder_start", run_id=self.a.run_id, cfg_hash=self.cfg_hash, fw=(self.hello or {}).get("version"),
                   cfg_ok=bool(self.cfg), light=bool(light))
        for t, m in buffered:
            self.handle_json(m, t)
        self.loop(link, light)

    def open_light(self):
        if self.a.no_light:
            return None
        try:
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests"))
            from opt4048 import OPT4048
            s = OPT4048()
            s.begin()
            return s
        except Exception as e:  # noqa: BLE001
            self.event("light_unavailable", error=str(e))
            return None

    def loop(self, link, light):
        period = 1.0 / self.a.light_hz
        next_light = time.time()
        next_health, next_ping, last_radar = time.time() + 1, time.time() + 2, time.time()
        end = time.time() + self.a.duration if self.a.duration else None
        while not self.stop and (end is None or time.time() < end):
            now = time.time()
            try:
                msgs = link.read(max(0.0, min(0.1, next_light - now)))
            except OSError as e:
                self.event("xiao_read_error", error=str(e))
                msgs, link = [], self.reopen(link)
                if link is None:
                    return
            t_recv = time.time()
            for m in msgs:
                if isinstance(m, dict) and m.get("type") == "radar" and "gate_move" in m:
                    last_radar = t_recv
                    if self.gap_since is not None:
                        self.event("radar_gap_end", seconds=round(t_recv - self.gap_since, 2))
                        self.gap_since = None
                self.handle_json(m, t_recv)
            now = time.time()
            self.link = link
            self.camera.tick(now)
            if light and now >= next_light:
                try:
                    r = light.read()
                    self.emit("light", "reading", now, {"lux": round(r["lux"], 4), "x": r["x"], "y": r["y"], "cct": r["cct"], "ch": r["ch"]})
                    self.counters["light"] += 1
                except Exception as e:  # noqa: BLE001
                    self.counters["light_err"] += 1
                    if self.counters["light_err"] in (1, 10, 100):
                        self.event("light_error", error=str(e), n=self.counters["light_err"])
                next_light += period
                if next_light < now - 1:
                    next_light = now + period
            if now >= next_ping:
                try:
                    link.send("ping")
                except OSError:
                    pass
                next_ping = now + 5
            if now >= next_health:
                self.emit("health", "sample", now, health_value(self.dir, self.counters, self.pong))
                self.counters["health"] += 1
                next_health = now + self.a.health_every
            if now - last_radar > 3 and self.gap_since is None:
                self.gap_since = last_radar
                self.event("radar_gap_start", silent_for=round(now - last_radar, 1))
            if now - last_radar > 8:
                link = self.reopen(link)
                last_radar = time.time()
                if link is None:
                    return
            if self.counters["radar_no_gates"] and self.counters["radar_no_gates"] % 20 == 1:
                try:
                    link.send("eng on")
                except OSError:
                    pass
                self.counters["radar_no_gates"] += 1
        link.close()

    def reopen(self, link):
        self.counters["reopen"] += 1
        try:
            if link:
                link.close()
        except Exception:  # noqa: BLE001
            pass
        for _ in range(30):
            if self.stop:
                return None
            try:
                new = self.open_link()
                self.event("xiao_reopened", n=self.counters["reopen"])
                return new
            except OSError as e:
                self.event("xiao_reopen_failed", error=str(e))
                time.sleep(2)
        self.event("fatal", error="XIAO did not come back after 60 s")
        return None

    def run_fake(self):
        import simulator
        self.cfg_hash = "fake"
        self.meta["cfg_hash"] = "fake"
        self.write_manifest()
        self.event("recorder_start", run_id=self.a.run_id, cfg_hash="fake", source="fake")
        t0 = None
        minutes = (self.a.duration or 30) / 60.0
        for env, _ in simulator.generate(seed=1, minutes=minutes, start=time.time(), run_id=self.a.run_id, cfg_hash="fake"):
            if self.stop:
                break
            t0 = t0 or (env["ts_sensor"], time.time())
            wait = (env["ts_sensor"] - t0[0]) - (time.time() - t0[1])
            if wait > 0:
                time.sleep(wait)
            env["meta"]["node"] = NODE
            seq = self.next_seq(env["source"])
            env["seq"] = seq
            envelope.add_hop(env, "recorder")
            self.writer(env["source"]).write(env, env["ts_sensor"])
            try:
                self.agg.add_env(env)
            except Exception:  # noqa: BLE001
                pass
            if self.pub is not None:
                self.pub.publish(env)
            if env["source"] in self.counters:
                self.counters[env["source"]] += 1


def load_env_file(path):
    with open(os.path.expanduser(path)) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            os.environ.setdefault(k.strip(), v)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", default="run-" + datetime.now().strftime("%Y%m%d-%H%M"))
    ap.add_argument("--out-dir", default="~/bench-data")
    ap.add_argument("--source", choices=["xiao", "fake"], default="xiao")
    ap.add_argument("--port", default="/dev/xiao")
    ap.add_argument("--condition", default="", help="ambient light condition, e.g. 'ceiling on'")
    ap.add_argument("--note", default="")
    ap.add_argument("--light-hz", type=float, default=10.0)
    ap.add_argument("--no-light", action="store_true")
    ap.add_argument("--health-every", type=float, default=10.0)
    ap.add_argument("--duration", type=float, default=0, help="stop after this many seconds (0 = run until stopped)")
    ap.add_argument("--api-port", type=int, default=8765, help="local read-only data service port (0 = off)")
    ap.add_argument("--api-bind", default="127.0.0.1")
    ap.add_argument("--mqtt-host", default="")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--env-file", help="file with MQTT_USER and MQTT_PASSWORD (kept out of git)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        sys.exit(os.system("%s -m unittest discover -s %s -p 'test_recorder.py' -v" % (sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))) != 0)
    if a.env_file:
        load_env_file(a.env_file)
    Recorder(a).run()


if __name__ == "__main__":
    main()
