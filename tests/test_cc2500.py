#!/usr/bin/env python3
"""CC2500 chip check (TI CC2500 on the 247geek breakout, 4-wire SPI). READ-ONLY: no writes, no strobes, never transmits.
  (default)   read PARTNUM and VERSION, then the power-on config registers, and say whether the chip is a genuine CC2500
  --speed N   SPI clock in Hz (default 500000)"""
import argparse, os, sys
from xiaolink import *
from cc2500 import CC2500, PARTNUM, VERSION, MARCSTATE, DEFAULTS, STATES

WIRING = ("3V3 pin 17 (never 5V), GND pin 20, MOSI pin 19, MISO pin 21, SCLK pin 23, CE0 pin 24 -> board CSn; "
          "check each wire is on the right header row and the board pins are seated")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--speed", type=int, default=500_000); a = ap.parse_args()
    cfg = config().get("radio", {})
    bus, cs = cfg.get("spi_bus", 0), cfg.get("cs", 0)
    dev = f"/dev/spidev{bus}.{cs}"
    if not os.path.exists(dev):
        failed(f"{dev} does not exist", "enable SPI: sudo raspi-config nonint do_spi 0, then reboot"); return 1
    stop_app()
    try:
        r = CC2500(bus, cs, a.speed)
    except PermissionError:
        failed(f"cannot open {dev}", "add your user to the spi group"); return 1
    passed(f"{dev} opened (4-wire, SPI mode 0, {a.speed / 1e3:.0f} kHz)")

    part, ver = r.read_status(PARTNUM), r.read_status(VERSION)
    if (part, ver) in ((0x00, 0x00), (0xFF, 0xFF)):
        failed(f"PARTNUM {part:02X} VERSION {ver:02X}: no answer from the radio", WIRING); return 1
    again = (r.read_status(PARTNUM), r.read_status(VERSION))
    if again != (part, ver): warn(f"readings changed between reads ({part:02X} {ver:02X} then {again[0]:02X} {again[1]:02X}): noisy wiring, try --speed 100000")
    if part == 0x80:
        passed(f"PARTNUM 0x80 = CC2500, VERSION 0x{ver:02X}" + ("" if ver == 0x03 else " (0x03 is usual; TI says it may change, so not a failure)"))
    elif part == 0x00 and ver in (0x04, 0x14):
        failed(f"PARTNUM 00 VERSION {ver:02X} is a CC1101 (sub-GHz), not a CC2500", "the board is mislabelled: it cannot make the 2.4 GHz lamp signal. Return it"); return 1
    else:
        failed(f"PARTNUM {part:02X} VERSION {ver:02X}: not a CC2500 (expected PARTNUM 0x80)", "wrong chip or garbled reads: re-seat the wires, try --speed 100000, then check MISO on pin 21"); return 1

    bad = [(n, r.read_config(ad), v) for ad, (n, v) in DEFAULTS.items() if r.read_config(ad) != v]
    total = len(DEFAULTS)
    info("  ".join(f"{n} {r.read_config(ad):02X}" for ad, (n, _) in DEFAULTS.items()))
    if not bad: passed(f"all {total} config registers match the datasheet power-on values: the chip is alive and wired right")
    elif len(bad) <= 2: warn(f"{total - len(bad)}/{total} match power-on values; differing: " + ", ".join(f"{n} {v:02X} (reset {e:02X})" for n, v, e in bad) + " (already configured?)")
    else:
        failed(f"only {total - len(bad)}/{total} registers match power-on values: " + ", ".join(f"{n} {v:02X}/{e:02X}" for n, v, e in bad[:5]),
               "reads are garbled or the chip is a clone: lower --speed, re-seat the wires"); return 1

    m = r.read_status(MARCSTATE) & 0x1F
    st = (r.status_byte() >> 4) & 7
    info(f"MARCSTATE 0x{m:02X} ({'IDLE' if m == 1 else 'not idle'}); status byte state {STATES[st]}")
    print(f"\n{GREEN}CC2500 answers correctly.{END} Next step: the lamp-address capture.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
