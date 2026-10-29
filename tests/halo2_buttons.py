#!/usr/bin/env python3
"""Guided capture of every remote function. RECEIVE ONLY, never transmits.

It cannot press the remote's buttons, so it walks you through them: each step names one function, waits for you to press Enter, counts
down 3-2-1, then records the radio for --window seconds while you do that one thing ONCE. Every CRC-valid frame for the lamp's address is
tagged with the step it arrived in. At the end it lists, per step, which frames were NOT already heard in the 'hands off' baseline: those
are the commands. Type 's' + Enter at a prompt to skip a step, 'q' to stop. Results: ~/bench-logs/halo2-buttons-*.json
Your lamp changes as you press, which is expected; the steps are in pairs so you can put it back."""
import argparse, collections, json, os, select, sys, time
from xiaolink import *
from cc2500 import CC2500, parse_frames, rssi_dbm
from halo2_sniff_cc2500 import settings, MDMCFG2, MDMCFG4

L = 60                                              # raw bytes per burst (60 + 2 status bytes fit the 64-byte FIFO)
STEPS = [                                           # (key, what to do)
    ("on_off_1", "ON/OFF: press it once"),
    ("on_off_2", "ON/OFF: press it once more (puts it back)"),
    ("brightness_up", "BRIGHTNESS: one step UP"),
    ("brightness_down", "BRIGHTNESS: one step DOWN (puts it back)"),
    ("colour_temp_up", "COLOUR TEMPERATURE: one step UP"),
    ("colour_temp_down", "COLOUR TEMPERATURE: one step DOWN (puts it back)"),
    ("auto_brightness_1", "AUTOMATIC BRIGHTNESS: press it once"),
    ("auto_brightness_2", "AUTOMATIC BRIGHTNESS: press it once more (puts it back)"),
    ("mode_1", "OPERATING MODE (back light / front light / full): press it once"),
    ("mode_2", "OPERATING MODE: press it once more"),
    ("mode_3", "OPERATING MODE: press it once more (back to where you started if it has 3 modes)"),
    ("favourite", "FAVOURITE setting: press it once"),
]


def pump(r, addr, deadline, sink=None, stop_on_enter=False):
    """Receive until `deadline`, passing CRC-valid frames to sink(t, rssi, frame). Returns what the user typed if they hit Enter."""
    while time.time() < deadline:
        if stop_on_enter and select.select([sys.stdin], [], [], 0)[0]: return sys.stdin.readline().strip().lower()
        rb = r.rxbytes()
        if rb & 0x80: r.strobe("idle"); r.strobe("flush_rx"); r.strobe("rx"); continue                 # FIFO overflow: restart
        if (rb & 0x7F) >= L + 2:
            d = r.read_fifo(L + 2); t, rssi = time.time(), rssi_dbm(d[L])
            for f in parse_frames(d[:L], addr):
                if f["crc_ok"] and sink: sink(t, rssi, f)
            continue
        time.sleep(0.003)
    return None


def summarize(steps):
    """steps: list of {name, frames:[{len, no_ack, payload(hex), pid}]}. Prints what each step added on top of the idle baseline."""
    idle = {(f["len"], f["no_ack"], f["payload"]) for s in steps if s["name"] == "idle" for f in s["frames"]}
    print(f"\n{BOLD}What each step added (frames not heard while you were hands-off){END}")
    longer = []
    for s in steps:
        if s["name"] == "idle": continue
        c = collections.Counter((f["len"], f["no_ack"], f["payload"]) for f in s["frames"])
        new = [(k, n) for k, n in c.items() if k not in idle]
        big = [(k, n) for k, n in c.items() if k[0] > 2]
        longer += [(s["name"], k, n) for k, n in big]
        label = "no frames at all" if not s["frames"] else f"{len(s['frames'])} frames, {len(new)} new"
        print(f"  {s['name']:<20} {label}")
        for k, n in sorted(new, key=lambda kn: (-kn[0][0], kn[0][2]))[:8]:
            print(f"      len {k[0]} noack {int(k[1])} payload {k[2] or '-'}  x{n}" + ("   <-- COMMAND-SIZED" if k[0] > 2 else ""))
    print(f"\n{GREEN if longer else AMBER}{len(longer)} frame type(s) longer than 2 bytes{END}" + (":" if longer else ". The remote may send commands on another channel or in a form this capture misses."))
    for name, k, n in longer: print(f"  {name}: len {k[0]} noack {int(k[1])} payload {k[2]}  x{n}")


def selftest():
    fake = [{"name": "idle", "frames": [{"len": 2, "no_ack": False, "payload": "c5c1", "pid": 0}]},
            {"name": "on_off_1", "frames": [{"len": 10, "no_ack": False, "payload": "02" + "00" * 9, "pid": 1}, {"len": 2, "no_ack": False, "payload": "c5c1", "pid": 2}]},
            {"name": "mode_1", "frames": []}]
    summarize(fake); return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--window", type=float, default=6, help="seconds recorded per step (default 6)")
    ap.add_argument("--address", default="32,96,48,B0"); ap.add_argument("--freq", type=float, default=2405.0)
    ap.add_argument("--selftest", action="store_true"); ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    if a.selftest: return selftest()
    addr = bytes(int(x, 16) for x in a.address.split(","))
    cfg = config().get("radio", {}); stop_app()
    r = CC2500(cfg.get("spi_bus", 0), cfg.get("cs", 0))
    if r.read_status(0x30) != 0x80: failed("the chip is not answering as a CC2500", "run test_cc2500.py"); return 1
    if not a.yes and input(f"This configures the radio to LISTEN on {a.freq:.1f} MHz for frames to address {addr.hex(' ')}. It will NOT transmit. Type 'yes': ").strip().lower() != "yes":
        print("aborted"); return 0
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    path = os.path.expanduser(f"~/bench-logs/halo2-buttons-{time.strftime('%Y%m%d-%H%M%S')}.json")
    steps = []
    over = {MDMCFG4: 0x0C, MDMCFG2: 0x14, 0x1C: 0x68}              # 812 kHz filter; no sync word, carrier-sense start; 10 dB relative carrier sense
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        for ad, v in settings(a.freq, bytes([0x0F, 0x55]), L): r.write_config(ad, over.get(ad, v))
        r.strobe("cal"); time.sleep(0.02); r.strobe("flush_rx"); r.strobe("rx"); time.sleep(0.01)
        passed("listening. First a hands-off baseline.")
        for name, what, wait in [("idle", "Put the remote down and DON'T TOUCH it", False)] + [(k, w, True) for k, w in STEPS]:
            print(f"\n{BOLD}{what}{END}")
            if wait:
                input_prompt("  Press Enter when ready (s = skip, q = stop)... ")
                typed = pump(r, addr, time.time() + 3600, stop_on_enter=True)
                if typed in ("q", "quit"): break
                if typed in ("s", "skip"): print("  skipped"); continue
                for n in (3, 2, 1): print(f"  {n}...", flush=True); pump(r, addr, time.time() + 1)
                print(f"  {GREEN}NOW{END}: do it once", flush=True)
            frames = []
            pump(r, addr, time.time() + (8 if name == "idle" else a.window),
                 lambda t, rssi, f: frames.append({"t": round(t, 3), "rssi": round(rssi, 1), "len": f["len"], "pid": f["pid"], "no_ack": f["no_ack"], "payload": f["payload"].hex()}))
            print("  done: " + (", ".join(f"len {k[0]} {k[2] or '-'} x{n}" for k, n in collections.Counter((f["len"], f["no_ack"], f["payload"]) for f in frames).most_common(4)) or "heard nothing"))
            steps.append({"name": name, "what": what, "frames": frames})
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        try: r.strobe("idle")
        except Exception: pass
        json.dump(steps, open(path, "w"), indent=1); print(f"\nsaved {path}\nradio back in idle (receive off)")
    summarize(steps)
    return 0


def input_prompt(text):
    """Print the prompt without blocking on stdin (the radio keeps being read); returns None so the caller waits for Enter in pump()."""
    print(text, end="", flush=True); return None


if __name__ == "__main__":
    sys.exit(main())
