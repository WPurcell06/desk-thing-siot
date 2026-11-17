#!/usr/bin/env python3
"""Label what you are doing, as it changes, so the week of sensor data has ground truth.

    .venv/bin/python tools/label.py --run-id week1 --mqtt-host nas.local --env-file hub/deploy/.env.local

Type one line and press Enter. The label is stamped with the time you press Enter, or earlier if you add minutes:

    w            working at the desk                 (state: working)
    b            at the desk but not working          (state: break: phone, thinking, eating, reading paper)
    a            away from the desk                   (state: away)
    m            in a meeting or on a call at the desk (state: meeting)
    w 10         working, and you started 10 minutes ago
    n some text  a note (for example "ceiling light off", "friend visiting", "radar moved")
    u            undo the last label (it is kept, marked as withdrawn)
    ?            show the last labels and how long since the last one
    q            quit

Label at every change, not at fixed times. If you forget, backdate: the data is only as good as these timestamps.
Each label is appended to data/raw/labels/<run id>/labels-<date>.jsonl as a common event envelope (source label), synced to disk
at once, and published to the NAS broker when it is reachable (the file is the record). Python 3.9 compatible.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hub"))
import envelope  # noqa: E402

STATES = {"w": "working", "b": "break", "a": "away", "m": "meeting"}
MAX_BACKDATE_MIN = 24 * 60


def parse(line, now):
    """Turn one typed line into an action dict, or None for a blank line. Raises ValueError with a helpful message."""
    line = line.strip()
    if not line:
        return None
    key, _, rest = line.partition(" ")
    key, rest = key.lower(), rest.strip()
    if key in STATES:
        ago = 0.0
        if rest:
            try:
                ago = float(rest)
            except ValueError:
                raise ValueError("after %s put minutes ago, like '%s 10'" % (key, key))
            if ago < 0 or ago > MAX_BACKDATE_MIN:
                raise ValueError("minutes ago must be between 0 and %d" % MAX_BACKDATE_MIN)
        return {"kind": "state", "state": STATES[key], "ago_min": ago, "ts": now - ago * 60.0}
    if key == "n":
        if not rest:
            raise ValueError("write the note after n, like 'n ceiling light off'")
        return {"kind": "note", "note": rest[:300], "ts": now}
    if key == "u":
        return {"kind": "undo", "ts": now}
    if key in ("?", "q"):
        return {"kind": key, "ts": now}
    raise ValueError("unknown command %r: use w, b, a, m, n, u, ? or q" % key)


def build(action, seq, run_id, withdraws=None):
    value = {"kind": action["kind"]}
    if action["kind"] == "state":
        value.update(state=action["state"], ago_min=action["ago_min"])
    elif action["kind"] == "note":
        value["note"] = action["note"]
    elif action["kind"] == "undo":
        value["withdraws"] = withdraws
    env = envelope.make("label", "label", action["ts"], seq, value, {"run_id": run_id, "node": "mac-label"})
    return envelope.add_hop(env, "mac-label", time.time())


def read_all(directory):
    out = []
    try:
        names = sorted(n for n in os.listdir(directory) if n.endswith(".jsonl"))
    except OSError:
        return out
    for name in names:
        with open(os.path.join(directory, name)) as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def current_state(events):
    """The state in force now: the latest non-withdrawn state label by label time."""
    withdrawn = {e["value"]["withdraws"] for e in events if e["value"].get("kind") == "undo"}
    states = [e for e in events if e["value"].get("kind") == "state" and e["seq"] not in withdrawn]
    return max(states, key=lambda e: e["ts_sensor"]) if states else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", default="week1")
    ap.add_argument("--out-dir", default=os.path.join("data", "raw", "labels"))
    ap.add_argument("--mqtt-host", default="")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--env-file")
    a = ap.parse_args()
    folder = os.path.join(a.out_dir, a.run_id)
    os.makedirs(folder, exist_ok=True)
    events = read_all(folder)
    seq = max((e["seq"] for e in events), default=-1) + 1
    pub = None
    if a.mqtt_host:
        import publisher
        if a.env_file:
            publisher.load_env_file(a.env_file)
        pub = publisher.Publisher(a.mqtt_host, a.mqtt_port, "deskhub-labels-" + a.run_id, log=lambda m: print("  " + m))
    path = os.path.join(folder, datetime.now().strftime("labels-%Y%m%d.jsonl"))
    print(__doc__.split("Type one line")[0].strip().splitlines()[0])
    print("  w working   b break   a away   m meeting   n note   u undo   ? status   q quit      (add minutes ago: 'w 10')")

    def status():
        cur = current_state(events)
        if cur:
            print("  now: %s, for %.0f min (labelled %s)" % (cur["value"]["state"], (time.time() - cur["ts_sensor"]) / 60.0,
                                                           datetime.fromtimestamp(cur["ts_sensor"]).strftime("%H:%M")))
        else:
            print("  no state label yet: say where you are now")
        for e in events[-5:]:
            v = e["value"]
            what = v.get("state") or v.get("note") or "undo of #%s" % v.get("withdraws")
            print("    #%-3d %s  %s%s" % (e["seq"], datetime.fromtimestamp(e["ts_sensor"]).strftime("%a %H:%M"), what,
                                           "  (%.0f min ago)" % v["ago_min"] if v.get("ago_min") else ""))

    status()
    try:
        while True:
            try:
                line = input("label> ")
            except EOFError:
                break
            try:
                act = parse(line, time.time())
            except ValueError as e:
                print("  " + str(e))
                continue
            if act is None:
                continue
            if act["kind"] == "q":
                break
            if act["kind"] == "?":
                status()
                continue
            withdraws = None
            if act["kind"] == "undo":
                candidates = [e for e in events if e["value"].get("kind") != "undo"
                              and e["seq"] not in {x["value"].get("withdraws") for x in events if x["value"].get("kind") == "undo"}]
                if not candidates:
                    print("  nothing to undo")
                    continue
                withdraws = candidates[-1]["seq"]
            env = build(act, seq, a.run_id, withdraws)
            with open(path, "a") as fh:
                fh.write(envelope.dumps(env) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            events.append(env)
            if pub:
                pub.publish(env)
            seq += 1
            what = act.get("state") or act.get("note") or "withdrew #%s" % withdraws
            print("  saved #%d: %s%s" % (env["seq"], what, " (%.0f min ago)" % act["ago_min"] if act.get("ago_min") else ""))
    except KeyboardInterrupt:
        pass
    finally:
        if pub:
            pub.close()
    print("labels saved in %s" % path)


if __name__ == "__main__":
    main()
