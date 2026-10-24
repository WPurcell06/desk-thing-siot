#!/usr/bin/env python3
"""Read the XIAO radar's NDJSON over USB serial, print it live, and log it to CSV.

    .venv/bin/python tools/radar_log.py                 # auto-detect port, log to logs/radar_<time>.csv
    .venv/bin/python tools/radar_log.py --port /dev/cu.usbmodem211401 --out run1.csv
    .venv/bin/python tools/radar_log.py --note "walking away"   # label column for coursework runs

Ctrl-C stops. Reconnects if the board is unplugged or reset.
"""
import argparse
import csv
import glob
import json
import os
import sys
import time
from datetime import datetime

import serial

FIELDS = ["iso_time", "unix_time", "device_ms", "presence", "state", "dist_cm",
          "energy_move", "energy_still", "dist_move_cm", "dist_still_cm", "detect_cm",
          "state_raw", "dist_raw_cm", "gate_m", "gate_move", "gate_still", "note"]


def find_port():
    ports = sorted(glob.glob("/dev/cu.usbmodem*"))
    return ports[0] if ports else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="serial port (default: first /dev/cu.usbmodem*)")
    ap.add_argument("--out", help="CSV path (default: logs/radar_<timestamp>.csv)")
    ap.add_argument("--note", default="", help="free-text label stored in every row")
    ap.add_argument("--quiet", action="store_true", help="don't print live readings")
    args = ap.parse_args()

    out = args.out or os.path.join("logs", datetime.now().strftime("radar_%Y%m%d_%H%M%S.csv"))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    rows = 0
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        print("logging to %s (Ctrl-C to stop)" % out)
        ser = None
        try:
            while True:
                if ser is None:
                    port = args.port or find_port()
                    try:
                        ser = serial.Serial(port, 115200, timeout=1) if port else None
                        if ser:
                            ser.dtr = False
                            ser.rts = False
                            print("connected: %s" % port)
                    except (serial.SerialException, OSError):
                        ser = None
                    if ser is None:
                        time.sleep(1)
                        continue
                try:
                    line = ser.readline().decode(errors="replace").strip()
                except (serial.SerialException, OSError):
                    print("serial lost, reconnecting...")
                    ser = None
                    continue
                if not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("type") != "radar":
                    if not args.quiet and msg.get("type") in ("hello", "cfg", "error"):
                        print(line)
                    continue
                now = time.time()
                row = {
                    "iso_time": datetime.fromtimestamp(now).isoformat(timespec="milliseconds"),
                    "unix_time": "%.3f" % now,
                    "device_ms": msg.get("t"),
                    "presence": int(bool(msg.get("presence"))),
                    "state": msg.get("state"),
                    "gate_move": json.dumps(msg["gate_move"]) if "gate_move" in msg else "",
                    "gate_still": json.dumps(msg["gate_still"]) if "gate_still" in msg else "",
                    "note": args.note,
                }
                for k in ("dist_cm", "energy_move", "energy_still", "dist_move_cm", "dist_still_cm", "detect_cm", "state_raw", "dist_raw_cm", "gate_m"):
                    row[k] = msg.get(k)
                w.writerow(row)
                fh.flush()
                rows += 1
                if not args.quiet:
                    print("%s  %-6s  %4s cm  move %3s  still %3s" % (
                        row["iso_time"][11:], row["state"], row["dist_cm"],
                        row["energy_move"], row["energy_still"]))
        except KeyboardInterrupt:
            print("\n%d rows saved to %s" % (rows, out))


if __name__ == "__main__":
    sys.exit(main())
