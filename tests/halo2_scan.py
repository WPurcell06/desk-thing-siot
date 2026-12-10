#!/usr/bin/env python3
"""Step 1 of the BenQ ScreenBar Halo controller: does the radio HEAR your remote? RECEIVE ONLY, never transmits.

  --watch [CH]   live signal-strength readout on one channel (default 5 = 2405 MHz, the ScreenBar Halo's channel). Press and hold buttons on
                 the remote near the Pi and watch for spikes.
  --scan         sweep channels 0-100 (2400-2500 MHz), keep the peak strength per channel, list the loudest at the end. Press and HOLD
                 a remote button (brightness) for the whole sweep.
It configures the radio chip (datasheet recommended settings) and puts it in receive mode with Auto-ACK OFF."""
import argparse, sys, time
from xiaolink import *
from bc5602 import BC5602, setup_rx, R_RFCH, STROBE


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--watch", nargs="?", const=5, type=int); ap.add_argument("--scan", action="store_true")
    ap.add_argument("--seconds", type=float, default=30); ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    if a.watch is None and not a.scan: ap.print_help(); return 0
    cfg = config().get("radio", {})
    if not cfg.get("enabled", False): print("SKIP radio disabled in bench.toml"); return 0
    stop_app()
    r = BC5602(cfg.get("spi_bus", 0), cfg.get("cs", 0), cfg.get("three_wire", True), cfg.get("speed_hz", 1_000_000))
    if r.chip_version() in (b"\x00\x00\x00", b"\xff\xff\xff"): failed("no answer from the radio", "run test_radio.py"); return 1
    if not a.yes and input("This writes the radio's receive configuration and listens. It will NOT transmit. Type 'yes': ").strip().lower() != "yes":
        print("aborted, nothing written"); return 0
    try:
        ch = a.watch if a.watch is not None else 5
        setup_rx(r, ch)
        passed(f"radio configured: receive only, channel {ch} ({2400 + ch} MHz), 125 kbps, Auto-ACK off")
        if a.watch is not None:
            print(f"\nlive RSSI on {2400 + ch} MHz (smaller number = stronger). Press and hold buttons on the remote now. Ctrl-C to stop.\n")
            floor, end, peak = None, time.time() + a.seconds, 255
            vals = []
            while time.time() < end:
                t0 = time.time(); best = 255
                while time.time() - t0 < 0.1: best = min(best, r.rssi())        # strongest (smallest) in each 100 ms
                vals.append(best); floor = max(vals[-50:]) if floor is None else max(vals[-50:])
                strength = max(0, min(40, floor - best))
                print(f"\r{best:>3}  {'#' * strength:<40} {'<-- SIGNAL' if strength >= 8 else ''}      ", end="", flush=True)
                peak = min(peak, best)
            print(f"\n\nstrongest reading {peak}, quietest {max(vals)}: " + ("a clear signal rose above the noise floor" if max(vals) - peak >= 8 else "no clear signal: try --scan, check the remote battery/distance"))
        else:
            print("\nsweeping 2400-2500 MHz; hold a remote button down now...\n")
            peaks = {}
            end = time.time() + a.seconds; sweeps = 0
            while time.time() < end:
                for c in range(0, 101):
                    r.write_reg(R_RFCH, c); t0 = time.time(); best = 255
                    while time.time() - t0 < 0.012: best = min(best, r.rssi())
                    peaks[c] = min(peaks.get(c, 255), best)
                sweeps += 1
            base = sorted(peaks.values())[len(peaks) // 2]
            top = sorted(peaks.items(), key=lambda kv: kv[1])[:8]
            print(f"{sweeps} sweeps. median floor {base}. strongest channels:")
            for c, v in top: print(f"   ch {c:>3} ({2400 + c} MHz): {v}  ({base - v:+d} above the floor)")
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        r.strobe("light_sleep")
        print("radio back in light sleep (receive off)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
