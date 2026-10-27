#!/usr/bin/env python3
"""Radio test (Holtek BM5602-60-1 / BC5602 over SPI). Read-only by default. NEVER transmits.
  (default)        read the chip version and all common registers, check them against the datasheet power-on values
  --peek 0x10      read one register
  --gio1           ask first, then write IO1 so the data-out comes on GIO1 (4-wire, the wired MISO pin 21) and IRQ on GIO2
  --write A V      ask first, then write one register (A and V in hex)"""
import argparse, os, sys
from xiaolink import *
from bc5602 import BC5602, REGS, signature

IO1_ADDR, IO1_GIO1_SDO_GIO2_IRQ = 0x06, 0x40 | (0b101 << 3) | 0b001      # PADDS keep reset 01, GIO2S=101 (IRQ), GIO1S=001 (SDO) = 0x69


def hexs(b): return " ".join(f"{x:02X}" for x in b)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--peek"); ap.add_argument("--gio1", action="store_true"); ap.add_argument("--write", nargs=2, metavar=("ADDR", "VAL"))
    ap.add_argument("--speed", type=int); a = ap.parse_args()
    cfg = config().get("radio", {})
    if not cfg.get("enabled", False):
        print("SKIP radio is disabled in bench.toml ([radio] enabled = false): awaiting hardware"); return 0
    bus, cs = cfg.get("spi_bus", 0), cfg.get("cs", 0)
    dev = f"/dev/spidev{bus}.{cs}"
    if not os.path.exists(dev):
        failed(f"{dev} does not exist", "enable SPI: dtparam=spi=on in /boot/firmware/config.txt, then reboot (sudo raspi-config nonint do_spi 0)"); return 1
    stop_app()
    try:
        r = BC5602(bus, cs, cfg.get("three_wire", True), a.speed or cfg.get("speed_hz", 1_000_000))
    except PermissionError:
        failed(f"cannot open {dev}", "add your user to the spi group"); return 1
    passed(f"{dev} opened ({'3-wire' if r.three_wire else '4-wire'}, SPI mode 0, {r.speed / 1e6:.1f} MHz)")

    ver = r.chip_version()
    if ver in (b"\x00\x00\x00", b"\xff\xff\xff"):
        failed(f"chip version reads {hexs(ver)}: no answer from the radio",
               "check VDD on pin 17 (3V3 only!) and VSS on pin 20; SDIO on pin 19 (MOSI), SCK pin 23, CSN pin 24; "
               "short thin wires; look for a solder bridge between the fine-pitch pads")
        return 1
    passed(f"chip version {hexs(ver)} (the datasheet doesn't publish an expected value; 00 00 00 / FF FF FF would mean no chip)")
    again = r.chip_version()
    if again != ver: warn(f"chip version changed between reads ({hexs(ver)} then {hexs(again)}): noisy wiring or too-high SPI speed (try --speed 500000)")

    d = r.dump()
    ok_n, total, bad = signature(d)
    print(f"{DIM}     " + "  ".join(f"{n} {d[ad]:02X}" for ad, (n, _) in REGS.items()) + END)
    if not bad: passed(f"all {total} non-volatile registers match the datasheet power-on values: the chip is alive and wired right")
    elif ok_n >= total - 3: warn(f"{ok_n}/{total} registers match power-on values; differing: " + ", ".join(f"{n} {v:02X} (reset {e:02X})" for _, n, v, e in bad) + " (already configured?)")
    else:
        failed(f"only {ok_n}/{total} registers match the datasheet power-on values: " + ", ".join(f"{n} {v:02X}/{e:02X}" for _, n, v, e in bad[:5]),
               "reads are garbled: lower the SPI speed (--speed 500000), re-seat the wires, check SCK and SDIO")
        return 1

    if a.peek:
        ad = int(a.peek, 0); print(f"     register 0x{ad:02X} = 0x{r.read_reg(ad):02X}")

    if a.gio1 or a.write:
        ad, val = (IO1_ADDR, IO1_GIO1_SDO_GIO2_IRQ) if a.gio1 else (int(a.write[0], 0), int(a.write[1], 0))
        if ad in (0x15,) or val < 0 or val > 255:
            failed(f"refusing to write register 0x{ad:02X}: 0x15 is the chip-enable bit, which can start the radio")
            return 1
        before = r.read_reg(ad)
        print(f"\n{BOLD}About to WRITE register 0x{ad:02X}: 0x{before:02X} -> 0x{val:02X}{END}" + ("  (GIO1 = SPI data-out, GIO2 = IRQ)" if a.gio1 else ""))
        print("This changes the radio's pin configuration only; it does not transmit. Some bits are only cleared by a power cycle.")
        if input("Type 'yes' to write it: ").strip().lower() != "yes": print("aborted, nothing written"); return 0
        r.write_reg(ad, val); after = r.read_reg(ad)
        (passed if after == val else failed)(f"register 0x{ad:02X} now reads 0x{after:02X}")
        if a.gio1 and after == val:
            r4 = BC5602(bus, cs, False, a.speed or cfg.get("speed_hz", 1_000_000))       # prove the 4-wire path on GIO1 -> MISO (pin 21)
            v4 = r4.chip_version(); same = v4 == ver
            (passed if same else failed)(f"4-wire read through GIO1/MISO (pin 21): chip version {hexs(v4)}" + ("" if same else f" (3-wire said {hexs(ver)}): check the GIO1 wire to pin 21"))
    print(f"\n{GREEN}{BOLD}PASS{END} radio test (read-only unless you confirmed a write)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
