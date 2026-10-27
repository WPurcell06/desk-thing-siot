#!/usr/bin/env python3
"""One clean RF bring-up check for the BC5602: does the receiver turn on? RECEIVE ONLY, never transmits.
Run it right after a full power cycle of the radio (unplug the Pi's power for ~10 s). No software reset is ever sent.
Tries: (1) stock power-on settings, then (2) the datasheet's recommended bank values, each with and without VCO calibration."""
import sys, time
from xiaolink import *
from bc5602 import *

ST = {0: "deep sleep", 1: "middle sleep", 2: "light sleep", 4: "TX", 5: "RX", 6: "calibration"}


def main():
    cfg = config().get("radio", {})
    if not cfg.get("enabled", False): print("SKIP radio disabled"); return 0
    stop_app()
    r = BC5602(cfg.get("spi_bus", 0), cfg.get("cs", 0), True, 1_000_000)
    ver = r.chip_version()
    if ver in (b"\x00\x00\x00", b"\xff\xff\xff"): failed("no answer from the radio", "run test_radio.py"); return 1
    d = r.dump(); ok_n, total, bad = signature(d)
    print(f"chip version {ver.hex(' ')}; {ok_n}/{total} registers at power-on values" + ("  (pristine: just powered on)" if not bad else "  (NOT pristine: it was configured since power-on: unplug the Pi's power for 10 s and run this again)"))
    rc1 = r.read_reg(0x01); print(f"RC1 {rc1:#04x}: PWRON={rc1 >> 7}  (1 = a real power-on reset happened since this flag was last cleared)")
    sta = lambda: ST.get(r.read_reg(B0_STA1) & 7, "?")
    results = []
    for use_rec in (False, True):
        for calibrate in (False, True):
            label = f"{'recommended banks' if use_rec else 'stock settings'}, {'with' if calibrate else 'no'} calibration"
            r.strobe("light_sleep"); time.sleep(0.003)
            r.write_reg(0x01, r.read_reg(0x01) & 0x7F)
            if use_rec: r.init_rf()
            r.set_bank(0); r.write_reg(R_RFCH, 5)
            cal = None
            if calibrate:
                r.write_reg(B0_OM, 0x08); t0 = time.time(); cal = False
                while time.time() - t0 < 0.05:
                    if not r.read_reg(B0_OM) & 8: cal = True; break
            r.write_reg(R_DM1, 0x42); r.write_reg(R_MASK, 0x01); r.write_reg(R_PKT1, 0x00)
            r.write_reg(B0_ENAA, 0); r.write_reg(B0_DPL1, 0); r.write_reg(B0_DPL2, 0); r.write_reg(B0_RXPW0, 14); r.write_reg(B0_PEN, 1)
            r.write_addr((0x55, 0x0F, 0x0A)); r.strobe("flush_rx"); r.strobe("rx"); time.sleep(0.003)
            state = sta(); rssi = min(r.rssi() for _ in range(30)); r.strobe("light_sleep")
            results.append((label, cal, state, rssi))
            print(f"  {label:<46} calibration {'-' if cal is None else ('done' if cal else 'STUCK'):<6} -> after RX strobe: {state:<11} RSSI {rssi}")
    if any(s == "RX" for _, _, s, _ in results): passed("the receiver turned on in at least one setup")
    else:
        failed("the receiver never turned on", "if this was right after a full power cycle, the RF section isn't starting: add 10 uF + 100 nF across the module's VDD/VSS, shorten the wires, check for a solder bridge on the fine-pitch pads")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
