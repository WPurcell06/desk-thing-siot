#!/usr/bin/env python3
"""Live power/connection tester for the radio. RECEIVE-trigger only, never transmits.

Findings so far: turning the receiver on (RX strobe or CE=1) resets the whole BC5602 every time, while every other state is fine.
That points at the module's supply collapsing under the receive current. This script triggers RX about 3 times a second and shows
whether the chip SURVIVED (.) or was RESET (X). While it runs, gently wiggle / press each wire and joint to the module (VDD, VSS
first, then SCK/CSN/SDIO) and watch for the line changing: a connection that matters shows up as a run of '.' or 'X'.
Ctrl-C to stop. It prints a summary of the longest run of survivals."""
import sys, time
from xiaolink import *
from bc5602 import *


def main():
    cfg = config().get("radio", {})
    if not cfg.get("enabled", False): print("SKIP radio disabled"); return 0
    stop_app()
    r = BC5602(cfg.get("spi_bus", 0), cfg.get("cs", 0), True, 1_000_000)
    if r.chip_version() in (b"\x00\x00\x00", b"\xff\xff\xff"): failed("no answer from the radio", "run test_radio.py"); return 1
    print("Triggering RX about 3x/second:  . = chip survived   X = chip was reset   ? = no answer.  Wiggle the wires now. Ctrl-C to stop.\n")
    ok = bad = run = best = 0; line = ""
    try:
        while True:
            try:
                r.strobe("light_sleep"); time.sleep(0.003)
                r.write_reg(R_RFCH, 0x2A); r.write_reg(R_MASK, 0x01); r.write_reg(0x01, 0x30)
                r.strobe("rx"); time.sleep(0.04)
                rf, rc = r.read_reg(R_RFCH), r.read_reg(0x01)
                survived = (rf == 0x2A and (rc >> 7) == 0)
                ch = "." if survived else "X"
            except Exception:
                survived, ch = False, "?"
            ok += survived; bad += not survived; run = run + 1 if survived else 0; best = max(best, run)
            line += ch
            print("\r" + line[-70:] + f"   survived {ok}  reset {bad}", end="", flush=True)
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        try: r.strobe("light_sleep")
        except Exception: pass
    print(f"\n\nsurvived {ok}, reset {bad}; longest run of survivals: {best}")
    print("A good connection: all '.'. If touching a joint changed the result, that joint (or its wire) is the problem.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
