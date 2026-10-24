#!/usr/bin/env python3
"""Colour sensor test: I2C scan, read OPT4048, then asks you to cover it and checks lux drops.
Use --quick to skip the cover prompt."""
import argparse, statistics, subprocess, sys, time
from xiaolink import *


def scan(bus):
    """Addresses that answer on the bus, as 0xNN strings (parsed from i2cdetect)."""
    out = subprocess.run(["/usr/sbin/i2cdetect", "-y", str(bus)], capture_output=True, text=True).stdout
    return [f"0x{int(line[:2], 16) + i:02x}" for line in out.splitlines()[1:]
            for i, v in enumerate(line[4:].split()) if v != "--"]


def avg_lux(s, secs):
    vals, end = [], time.time() + secs
    while time.time() < end:
        vals.append(s.read()["lux"]); time.sleep(0.12)
    return statistics.median(vals)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--quick", action="store_true"); a = ap.parse_args()
    cfg = config().get("colour", {})
    if not cfg.get("enabled", True):
        print("SKIP colour sensor disabled in bench.toml"); return 0
    bus, addr = cfg.get("i2c_bus", 1), cfg.get("address", 0x44)
    try:
        from opt4048 import OPT4048
        s = OPT4048(bus, addr)
    except ImportError:
        failed("python3-smbus2 not installed", "sudo apt install python3-smbus2"); return 1
    except (OSError, FileNotFoundError) as e:
        failed(f"cannot open I2C bus {bus}: {e}", "enable I2C (dtparam=i2c_arm=on), load module i2c-dev, and make sure your user is in the i2c group"); return 1
    found = scan(bus)
    if f"0x{addr:02x}" not in found:
        failed(f"nothing at 0x{addr:02x} on I2C bus {bus} (found: {found or 'nothing'})",
               "check VIN->pin 1, GND->pin 9, SDA->pin 3, SCL->pin 5; reseat the STEMMA QT cable; if found at another address change bench.toml")
        return 1
    passed(f"I2C scan: 0x{addr:02x} present")
    try:
        did = s.device_id()
    except OSError as e:
        failed(f"I2C read failed: {e}", "loose wire, or SDA/SCL swapped"); return 1
    if did != 0x0821:
        failed(f"device ID 0x{did:04x}, expected 0x0821 (OPT4048)", "a different chip is at this address"); return 1
    passed("device ID 0x0821 (OPT4048)")
    s.begin(); time.sleep(0.4)
    r = s.read()
    if not any(r["ch"]):
        failed("all channels read 0", "sensor may be asleep or covered: check the window is uncovered and re-run"); return 1
    cct = f"{r['cct']:.0f} K" if r["cct"] else "n/a"
    xy = f"x={r['x']:.3f} y={r['y']:.3f}" if r["x"] is not None else "x/y n/a"
    passed(f"reading: {r['lux']:.1f} lux, {xy}, CCT {cct}")
    if r["x"] is not None and not (0.2 < r["x"] < 0.6 and 0.2 < r["y"] < 0.6):
        warn("chromaticity outside the normal range for daylight/lamps: check the sensor window is clean and not tinted")
    ok = True
    if not a.quick:
        base = avg_lux(s, 2)
        input(f"\n{BOLD}Cover the sensor completely with your hand or tape, then press Enter...{END} ")
        covered = avg_lux(s, 2)
        if covered < max(base * 0.3, 1.0):
            passed(f"covered: {base:.1f} -> {covered:.2f} lux")
        else:
            ok = failed(f"lux only fell {base:.1f} -> {covered:.2f}", "cover the white window fully; if it still doesn't drop the sensor may be stuck: power-cycle the Pi")
    print(f"\n{GREEN if ok else RED}{BOLD}{'PASS' if ok else 'FAIL'}{END} colour sensor test")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
