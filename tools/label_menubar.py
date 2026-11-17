#!/usr/bin/env python3
"""Menu bar version of the labelling tool: click the icon, pick what you are doing. Same files and envelopes as tools/label.py.

    .venv/bin/python tools/label_menubar.py --run-id week1 --mqtt-host nas.local --env-file hub/deploy/.env.local

It starts in Auto: the title shows what the Mac logger infers right now (for example "auto: working"). Clicking a state below
switches to manual and saves a label; the title then shows that state and how long it has lasted (for example "working 42m")
until you pick "Auto (follow the Mac)" again. Auto never writes labels (the logger already records auto_state), so labels stay
independent ground truth. Menu: Working, Break, Away, Meeting,
"Started earlier..." (backdate), Add note..., Undo last. Do not run tools/label.py at the same time: both would number labels
from the same file. Needs rumps (installed in .venv).
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "hub"))
import envelope  # noqa: E402
import label  # noqa: E402

ICON = {"working": "W", "break": "B", "away": "A", "meeting": "M"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="week1")
    ap.add_argument("--out-dir", default=os.path.join("data", "raw", "labels"))
    ap.add_argument("--mqtt-host", default="")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--env-file")
    a = ap.parse_args()
    import rumps

    folder = os.path.join(a.out_dir, a.run_id)
    os.makedirs(folder, exist_ok=True)
    events = label.read_all(folder)
    pub = None
    if a.mqtt_host:
        import publisher
        if a.env_file:
            publisher.load_env_file(a.env_file)
        pub = publisher.Publisher(a.mqtt_host, a.mqtt_port, "deskhub-labels-menubar-" + a.run_id, log=lambda m: print(m, flush=True))

    def save(act):
        withdraws = None
        if act["kind"] == "undo":
            done = {x["value"].get("withdraws") for x in events if x["value"].get("kind") == "undo"}
            cands = [e for e in events if e["value"].get("kind") != "undo" and e["seq"] not in done]
            if not cands:
                rumps.notification("Desk Hub labels", "Nothing to undo", "")
                return
            withdraws = cands[-1]["seq"]
        seq = max((e["seq"] for e in events), default=-1) + 1
        env = label.build(act, seq, a.run_id, withdraws)
        path = os.path.join(folder, datetime.now().strftime("labels-%Y%m%d.jsonl"))
        with open(path, "a") as fh:
            fh.write(envelope.dumps(env) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        events.append(env)
        if pub:
            pub.publish(env)
        refresh()

    mode = {"auto": True}

    def auto_state():
        """Latest auto_state the Mac logger wrote (last row of the newest file), or None if it is stale or missing."""
        mac_dir = os.path.join(os.path.dirname(a.out_dir.rstrip("/")), "mac", a.run_id)
        try:
            names = sorted(n for n in os.listdir(mac_dir) if n.endswith(".jsonl"))
            with open(os.path.join(mac_dir, names[-1]), "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 4096))
                row = json.loads(fh.read().splitlines()[-1])
            if time.time() - row["ts_sensor"] > 60:
                return None
            return row["value"].get("auto_state")
        except (OSError, IndexError, ValueError, KeyError):
            return None

    def refresh(_=None):
        auto_item.state = 1 if mode["auto"] else 0
        if mode["auto"]:
            app.title = "● auto: %s" % (auto_state() or "no data")
            return
        cur = label.current_state(events)
        if cur:
            mins = int((time.time() - cur["ts_sensor"]) / 60)
            app.title = "%s %s %dm" % ("●", cur["value"]["state"], mins)
        else:
            app.title = "● label?"

    def set_auto(_):
        mode["auto"] = True
        refresh()

    def state_item(title, key):
        def cb(_):
            mode["auto"] = False
            save(label.parse(key, time.time()))
        return rumps.MenuItem(title, callback=cb)

    def earlier(_):
        w = rumps.Window("State and minutes ago, for example: w 10  (w working, b break, a away, m meeting)", "Started earlier", "w 10", ok="Save", cancel="Cancel", dimensions=(260, 24))
        r = w.run()
        if r.clicked:
            try:
                act = label.parse(r.text, time.time())
                if act and act["kind"] == "state":
                    save(act)
            except ValueError as e:
                rumps.alert("Label not saved", str(e))

    def note(_):
        w = rumps.Window("For example: ceiling light off, friend visiting, radar moved", "Add note", "", ok="Save", cancel="Cancel", dimensions=(300, 24))
        r = w.run()
        if r.clicked and r.text.strip():
            save(label.parse("n " + r.text.strip(), time.time()))

    app = rumps.App("label", title="● label?", quit_button="Quit")
    auto_item = rumps.MenuItem("Auto (follow the Mac)", callback=set_auto)
    app.menu = [auto_item, None, state_item("Working at the desk", "w"), state_item("Break (at desk, not working)", "b"),
                state_item("Away from the desk", "a"), state_item("Meeting or call", "m"), None,
                rumps.MenuItem("Started earlier...", callback=earlier), rumps.MenuItem("Add note...", callback=note),
                rumps.MenuItem("Undo last", callback=lambda _: save(label.parse("u", time.time()))), None]
    timer = rumps.Timer(refresh, 30)
    timer.start()
    refresh()
    try:
        app.run()
    finally:
        if pub:
            pub.close()


if __name__ == "__main__":
    main()
