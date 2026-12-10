#!/usr/bin/env python3
"""Step 2 of the BenQ ScreenBar Halo controller: listen for your remote and capture packets. RECEIVE ONLY, never transmits.

Before you start, set the remote to: BACK lamp brightness 10% and colour temperature 3925 K (the BenQ project's address-finding
recipe: the radio's sync word is a known stretch of that payload). Then run this and keep pressing buttons on the remote.
The receiver is re-armed continuously (the chip drops out of RX after each frame), and every packet is printed and saved to
~/bench-logs/halo2-sniff-*.log so the address can be dug out of the raw bits afterwards.
Use --sync AA,BB,CC to listen for a different 3-byte pattern (bytes in on-air order). --raw also prints idle/empty polls."""
import argparse, os, sys, time
from xiaolink import *
from bc5602 import *


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=60); ap.add_argument("--channel", type=int, default=5)
    ap.add_argument("--sync", default="0A,0F,55", help="3 bytes, on-air order (default 0A,0F,55 = back 10%% then 3925 K)")
    ap.add_argument("--len", type=int, default=16, help="bytes to capture after the sync match (default 16)")
    ap.add_argument("--yes", action="store_true"); a = ap.parse_args()
    cfg = config().get("radio", {})
    if not cfg.get("enabled", False): print("SKIP radio disabled"); return 0
    onair = bytes(int(x, 16) for x in a.sync.split(","))
    if len(onair) != 3: print("--sync needs exactly 3 bytes"); return 1
    stop_app()
    r = BC5602(cfg.get("spi_bus", 0), cfg.get("cs", 0), True, 1_000_000)      # 3-wire: always reliable
    if r.chip_version() in (b"\x00\x00\x00", b"\xff\xff\xff"): failed("no answer from the radio", "run test_radio.py"); return 1
    if not a.yes and input(f"This configures the radio to LISTEN on {2400 + a.channel} MHz for the pattern {onair.hex(' ')}. It will NOT transmit. Type 'yes': ").strip().lower() != "yes":
        print("aborted"); return 0
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    path = os.path.expanduser(f"~/bench-logs/halo2-sniff-{time.strftime('%Y%m%d-%H%M%S')}.log")
    log = open(path, "w")
    try:
        r.init_rf(); r.set_bank(0); r.write_reg(R_RFCH, a.channel)
        r.rmw(0x01, clear=0x80)                                                    # clear the power-on flag
        if not r.calibrate(): warn("VCO calibration did not complete")
        r.write_reg(R_DM1, (0b01 << 6) | 0b010)                                    # 3-byte sync word, 125 kbps
        r.rmw(R_MASK, setb=0x01); r.write_reg(R_PKT1, 0x00)                        # receiver role, CRC off
        r.set_bank(0); r.write_reg(B0_ENAA, 0); r.write_reg(B0_DPL1, 0); r.write_reg(B0_DPL2, 0)   # NO auto-ACK: never answers
        r.write_reg(B0_RXPW0, a.len & 0x3F); r.write_reg(B0_PEN, 0x01)
        r.write_addr(onair[::-1])                                                  # written LSByte first; transmitted MSByte first
        passed(f"listening on {2400 + a.channel} MHz, sync {onair.hex(' ')} (on air), capturing {a.len} bytes after each match. Operate the remote now.")
        t_end = time.time() + a.seconds; rearms = packets = 0; last_print = 0; last_arm = time.time()
        r.strobe("flush_rx"); r.strobe("rx")
        while time.time() < t_end:
            st = r.read_reg(R_STATUS); irq0 = r.read_reg(R_IRQ1)
            if st == 0xFF and irq0 == 0xFF: raise NoAnswer("the radio stopped answering")
            asleep = st == 0x00 and irq0 == 0x00                                   # a sleeping chip reads all zeros: NOT a packet
            if not asleep and ((irq0 & 0x40) or (st & 0x11) == 0x10):              # RX_DR set, or RX FIFO not empty with TX FIFO empty
                data = r.read_rx_fifo(a.len); irq = r.read_reg(R_IRQ1)
                packets += 1; line = f"{time.strftime('%H:%M:%S')} #{packets} rssi {r.read_reg(B0_RSSI3)} irq {irq:#04x}: {data.hex(' ')}"
                print(line); log.write(line + "\n"); log.flush()
                r.write_reg(R_IRQ1, 0xFF); r.strobe("flush_rx"); r.strobe("rx"); continue
            if time.time() - last_arm > 0.1 and (r.read_reg(B0_STA1) & 7) == 2:    # dropped to light sleep: arm again, at most 10x a second
                rearms += 1; r.strobe("rx"); last_arm = time.time()
            if time.time() - last_print > 5:
                print(f"{DIM}  listening... {packets} packets, receiver re-armed {rearms} times{END}"); last_print = time.time()
        print(f"\n{packets} packets in {a.seconds:.0f} s (log: {path})")
        if not packets: print("none heard. Is the remote set to back 10% / 3925 K, close to the Pi, with a fresh battery? Press buttons continuously.")
    except KeyboardInterrupt:
        print("\nstopped")
    except NoAnswer as e:
        failed(str(e)); return 1
    finally:
        try: r.strobe("light_sleep")
        except Exception: pass
        log.close(); print("radio back in light sleep (receive off)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
