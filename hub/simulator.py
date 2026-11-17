#!/usr/bin/env python3
"""Deterministic sensor simulator for the hub: fake radar, ambient light and lamp state, with ground truth.

This is the design-stage emulation the marking scheme asks for: it lets the hub, the pipeline and the tests
run before (and without) the hardware. Never use its output as results.

    python3 hub/simulator.py --minutes 10 --seed 1 --out /tmp/sim.jsonl --truth /tmp/truth.jsonl
    python3 hub/simulator.py --minutes 1 --mqtt nas.local --user hub --password-env MQTT_PASSWORD

Same seed, same output. Scripted day: empty, arrive, still (working), moving, still, leave, repeat.
Light model: lux = ambient(t) + gain * lamp_level + noise, with the lamp stepping between set levels.
Python 3.9 compatible; the MQTT output needs paho-mqtt, everything else is standard library.
"""
import argparse
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envelope  # noqa: E402

RADAR_HZ = 10
LIGHT_HZ = 10
LAMP_HZ = 1
GAIN = 1.8                 # lux per lamp level unit
SCRIPT = [("empty", 60), ("arrive", 6), ("still", 150), ("moving", 40), ("still", 120), ("leave", 8), ("empty", 90)]
LAMP_STEPS = [(0, 0), (120, 40), (300, 70), (480, 40), (700, 100)]   # (seconds into run, level)


def state_at(t):
    cycle = sum(d for _, d in SCRIPT)
    t = t % cycle
    for name, dur in SCRIPT:
        if t < dur:
            return name
        t -= dur
    return "empty"


def lamp_level(t):
    lvl = 0
    for ts, v in LAMP_STEPS:
        if t >= ts:
            lvl = v
    return lvl


def ambient(t):
    return 30 + 12 * math.sin(2 * math.pi * t / 900.0)   # slow room-light drift


def radar_value(rnd, state, t):
    present = state in ("arrive", "still", "moving", "leave")
    gate = 2
    gm = [max(0, int(rnd.gauss(3, 2))) for _ in range(9)]
    gs = [max(0, int(rnd.gauss(4, 2))) for _ in range(9)]
    dist = 0
    if present:
        dist = 80 + rnd.gauss(0, 3)
        gs[gate] = min(100, max(0, int(rnd.gauss(80, 8))))
        gm[gate] = min(100, max(0, int(rnd.gauss(70 if state in ("moving", "arrive", "leave") else 15, 10))))
    chip = "none"
    if present:
        chip = "moving" if gm[gate] > 40 else "still"
    return {"presence": present, "state": chip, "dist_cm": int(dist), "energy_move": max(gm), "energy_still": max(gs),
            "gate_move": gm, "gate_still": gs, "gate_m": 0.2}


def generate(seed=1, minutes=10, start=1_800_000_000.0, run_id="sim", cfg_hash="sim"):
    """Yield (envelope, truth_state) ordered by sensor time."""
    rnd = random.Random(seed)
    seqs = {"radar": 0, "light": 0, "lamp": 0}
    meta = {"run_id": run_id, "cfg_hash": cfg_hash, "node": "sim"}
    total = int(minutes * 60)
    events = []
    for i in range(total * RADAR_HZ):
        t = i / float(RADAR_HZ)
        events.append((t, "radar"))
    for i in range(total * LIGHT_HZ):
        events.append((i / float(LIGHT_HZ), "light"))
    for i in range(total * LAMP_HZ):
        events.append((float(i), "lamp"))
    events.sort(key=lambda e: (e[0], e[1]))
    for t, src in events:
        ts = start + t
        st = state_at(t)
        if src == "radar":
            env = envelope.make("radar", "frame", ts, seqs["radar"], radar_value(rnd, st, t), meta)
        elif src == "light":
            lux = ambient(t) + GAIN * lamp_level(t) + rnd.gauss(0, 0.6)
            env = envelope.make("light", "reading", ts, seqs["light"], {"lux": round(max(0.0, lux), 3), "cct": 3700 + int(rnd.gauss(0, 20))}, meta)
        else:
            lvl = lamp_level(t)
            env = envelope.make("lamp", "state", ts, seqs["lamp"], {"on": lvl > 0, "brightness": lvl, "colour": 40}, meta)
        seqs[src] += 1
        yield env, st


def truth_segments(minutes, start=1_800_000_000.0):
    out, t, total = [], 0.0, minutes * 60.0
    cycle = sum(d for _, d in SCRIPT)
    while t < total:
        for name, dur in SCRIPT:
            t1 = min(total, t + dur)
            if t < total:
                out.append({"t0": start + t, "t1": start + t1, "state": name})
            t += dur
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", help="write envelopes as JSONL here (default stdout)")
    ap.add_argument("--truth", help="write ground-truth segments as JSONL here")
    ap.add_argument("--mqtt", help="publish to this MQTT host instead of a file")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--user")
    ap.add_argument("--password-env", default="MQTT_PASSWORD", help="name of the environment variable holding the password")
    ap.add_argument("--realtime", action="store_true", help="publish at the real rate (default: as fast as possible)")
    ap.add_argument("--run-id", default="sim", help="run_id stored in every event's meta")
    ap.add_argument("--start-now", action="store_true", help="start the simulated clock at the current time (use with --realtime)")
    a = ap.parse_args()
    if a.truth:
        with open(a.truth, "w") as fh:
            for seg in truth_segments(a.minutes):
                fh.write(json.dumps(seg) + "\n")
    import time as _time
    gen = generate(a.seed, a.minutes, start=_time.time() if a.start_now else 1_800_000_000.0, run_id=a.run_id)
    if a.mqtt:
        import time
        import paho.mqtt.client as mqtt
        c = mqtt.Client()
        if a.user:
            c.username_pw_set(a.user, os.environ.get(a.password_env, ""))
        c.connect(a.mqtt, a.port)
        c.loop_start()
        t0 = None
        for env, _ in gen:
            if a.realtime:
                t0 = t0 or (env["ts_sensor"], time.time())
                wait = (env["ts_sensor"] - t0[0]) - (time.time() - t0[1])
                if wait > 0:
                    time.sleep(wait)
            envelope.add_hop(env, "sim")
            c.publish("desk/%s/%s" % (env["source"], env["signal"]), envelope.dumps(env), qos=1)
        c.loop_stop()
        return
    fh = open(a.out, "w") if a.out else sys.stdout
    for env, _ in gen:
        fh.write(envelope.dumps(env) + "\n")
    if a.out:
        fh.close()


if __name__ == "__main__":
    main()
