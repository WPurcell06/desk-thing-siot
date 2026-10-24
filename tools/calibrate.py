#!/usr/bin/env python3
"""Calibrate the radar's per-gate sensitivity to your room (CLI). Stop dash.py first: one program per USB port.

    .venv/bin/python tools/calibrate.py baseline           # leave the room; records ~30 s, shows proposed thresholds
    .venv/bin/python tools/calibrate.py baseline --apply   # ... and writes them to the radar
    .venv/bin/python tools/calibrate.py check 1.5          # stand 1.5 m away; confirms the right gate lights up
    .venv/bin/python tools/calibrate.py factory            # restore the factory thresholds
    .venv/bin/python tools/calibrate.py show               # print the radar's current thresholds

Results are saved under calibration/ (latest.json is the most recent apply).
Needs the bench or combo firmware (engineering mode gives the per-gate energies).
"""
import argparse
import glob
import json
import os
import sys
import time

import serial

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from calib import Calibrator  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["baseline", "check", "factory", "show"])
    ap.add_argument("distance", nargs="?", type=float, help="metres, for 'check'")
    ap.add_argument("--apply", action="store_true", help="with baseline: write the proposed thresholds")
    ap.add_argument("--force", action="store_true", help="apply even if the baseline had warnings")
    ap.add_argument("--port")
    ap.add_argument("--out", default="calibration")
    a = ap.parse_args()
    if a.action == "check" and not a.distance:
        ap.error("check needs a distance in metres, e.g. check 1.5")

    port = a.port or next(iter(sorted(glob.glob("/dev/cu.usbmodem*"))), None)
    if not port:
        sys.exit("no board on USB")
    ser = serial.Serial(port, 115200, timeout=0.3)
    ser.dtr = ser.rts = False
    cfg = {}
    result = {}
    done = {"v": False}

    def send(c):
        ser.write((c + "\n").encode())

    def emit(d):
        if d.get("msg"):
            print(d["msg"] if d["mode"] == "idle" or d["phase"] == "" else "%s  [%s %ss]" % (d["msg"], d["phase"], d["remaining"]))
        elif d.get("phase"):
            print("\r  %s %5.1fs  frames %d   " % (d["phase"], d["remaining"], d["n"]), end="", flush=True)
        if d.get("result"):
            result.update(d["result"])
        if d["mode"] == "idle" and (d.get("result") or "Only" in d.get("msg", "") or d.get("msg") == "Cancelled."):
            done["v"] = True

    cal = Calibrator(send, emit, cfg_getter=lambda: cfg, out_dir=a.out)

    print("opening %s (the board resets when the port opens; Wi-Fi firmware can take ~10 s to start)..." % port)
    t0 = time.time()
    eng_sent = False
    started = False
    while not done["v"]:
        line = ser.readline().decode(errors="replace").strip()
        if time.time() - t0 > 45 and not cfg:
            sys.exit("no radar data after 45 s: is the bench/combo firmware flashed?")
        if line.startswith("{"):
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("type") == "cfg" and m.get("ok"):
                cfg.clear()
                cfg.update(m)
            elif m.get("type") == "radar":
                if not eng_sent or "gate_move" not in m:
                    send("eng on")
                    eng_sent = True
                if not cfg and not started:
                    send("cfg?")
                cal.feed(m)
        cal.tick()
        if cfg and not started and eng_sent:
            started = True
            if a.action == "show":
                print("radar %s\nmove  %s\nstill %s\ntimeout %ss, max gate %s" % (
                    cfg.get("radar_fw"), cfg.get("sens_move"), cfg.get("sens_still"), cfg.get("timeout_s"), cfg.get("max_gate")))
                return
            if a.action == "baseline":
                cal.start_baseline()
            elif a.action == "check":
                cal.start_check(a.distance)
            elif a.action == "factory":
                cal.factory()
                while cal.busy():
                    time.sleep(0.2)
                time.sleep(1)
                return

    print()
    if result.get("kind") == "baseline":
        p = result["proposed"]
        print("gate  metres        noise(p99) move/still   current move/still   proposed move/still")
        for g in range(9):
            print(" %d    %.2f-%.2f m        %3d / %3d            %3d / %3d            %3d / %3d" % (
                g, g * 0.75, (g + 1) * 0.75, p["p99_move"][g], p["p99_still"][g],
                result["current"]["move"][g], result["current"]["still"][g], p["move"][g], p["still"][g]))
        for w in p["warnings"]:
            print("WARNING:", w)
        if a.apply:
            cal.apply(force=a.force)
            while cal.busy():
                time.sleep(0.2)
            time.sleep(1.5)
        else:
            print("\nNot applied. Re-run with --apply to write these to the radar.")
    elif result.get("kind") == "check":
        print("mean energy per gate  move : %s\n                      still: %s" % (result["mean_move"], result["mean_still"]))


if __name__ == "__main__":
    main()
