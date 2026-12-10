#!/usr/bin/env python3
"""Step 3 of the BenQ ScreenBar Halo controller: send ONE frame to the lamp and listen for its acknowledgement. THIS TRANSMITS on 2405 MHz.

The frame is built the way the BC5602 builds it (preamble 0x55, 4-byte address, 9-bit PCF, payload, CRC-CCITT) and sent through the
CC2500 as sync word + data bytes; the chip then drops straight into receive to catch the lamp's ACK. Default power is -20 dBm.
  --payload HEX   the payload bytes, e.g. a command frame you captured from your remote with halo2_sniff_cc2500.py --frames
  --dry-run       print the frame and the exact bytes that would go out, touch nothing (no radio, no confirmation)
  --selftest      check the frame builder against frames captured from the real lamp (no radio)
Sending asks you to type 'transmit' first. At most --tries (default 3, max 5) copies are sent, with the same PID, like a retry."""
import argparse, os, sys, time
from xiaolink import *
from cc2500 import CC2500, Transmitter, build_frame_bits, pack_for_tx, parse_frames, bits_of, rssi_dbm, crc16_ccitt
from halo2_sniff_cc2500 import settings

POWER = {-30: 0x50, -20: 0x46, -12: 0xC6, -6: 0x7F, 0: 0xFE}      # TI CC2500 datasheet Table 31
MDMCFG4, MCSM1 = 0x10, 0x17


class Radio(CC2500, Transmitter): pass


def selftest():
    addr = bytes.fromhex("329648b0")
    cases = [(2, 0, bytes.fromhex("c5ab"), 0xa061), (1, 1, b"", 0x14af), (3, 0, bytes.fromhex("c5ad"), 0xaec7), (0, 1, b"", 0x34ed)]
    ok = True
    for pid, noack, pay, crc in cases:                       # CRCs here are from frames the real lamp/remote sent
        f = build_frame_bits(addr, pid, noack, pay); got = int(f[-16:], 2)
        ok &= got == crc; (passed if got == crc else failed)(f"pid {pid} noack {noack} payload {pay.hex() or '-'}: crc {got:04x} (captured {crc:04x})")
    f = build_frame_bits(addr, 2, 0, bytes(range(10))); sync, data = pack_for_tx(f)
    back = parse_frames(sync.to_bytes(2, "big") + data, addr)
    good = len(back) == 1 and back[0]["crc_ok"] and back[0]["payload"] == bytes(range(10)) and back[0]["pid"] == 2
    ok &= good; (passed if good else failed)(f"10-byte frame survives sync+bytes packing and parsing (sync {sync:04x}, {len(data)} data bytes)")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--payload", help="hex bytes")
    ap.add_argument("--address", default="32,96,48,B0"); ap.add_argument("--freq", type=float, default=2405.0)
    ap.add_argument("--pid", type=int, default=0); ap.add_argument("--no-ack", action="store_true")
    ap.add_argument("--power", type=int, default=-20, choices=sorted(POWER)); ap.add_argument("--tries", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest: return selftest()
    if a.payload is None: print("--payload is required (see --help)"); return 1
    addr = bytes(int(x, 16) for x in a.address.split(",")); payload = bytes.fromhex(a.payload.replace(" ", ""))
    if len(addr) != 4 or not 1 <= len(payload) <= 32 or not 1 <= a.tries <= 5: print("need a 4-byte address, a 1..32 byte payload, tries 1..5"); return 1
    frame = build_frame_bits(addr, a.pid, a.no_ack, payload); sync, data = pack_for_tx(frame)
    print(f"frame: {len(frame)} bits  preamble+address {frame[:40]}  PCF {frame[40:49]}  CRC {int(frame[-16:], 2):04x}")
    print(f"CC2500 sync word {sync:04x}, then {len(data)} data bytes: {data.hex(' ')}")
    if a.dry_run: print("dry run: nothing sent"); return 0
    if input(f"This TRANSMITS on {a.freq:.1f} MHz at about {a.power} dBm: up to {a.tries} copies of payload {payload.hex(' ')} (pid {a.pid}) to {addr.hex(' ')}. Type 'transmit': ").strip().lower() != "transmit":
        print("aborted, nothing sent"); return 0
    cfg = config().get("radio", {}); stop_app()
    r = Radio(cfg.get("spi_bus", 0), cfg.get("cs", 0))
    if r.read_status(0x30) != 0x80: failed("the chip is not answering as a CC2500", "run test_cc2500.py"); return 1
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    log = open(os.path.expanduser(f"~/bench-logs/halo2-tx-{time.strftime('%Y%m%d-%H%M%S')}.log"), "w")
    over = {MDMCFG4: 0x0C, MCSM1: 0x0F}                       # 812 kHz filter; no clear-channel check, go to RX after TX
    sync_b = sync.to_bytes(2, "big"); got = None
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        for ad, v in settings(a.freq, sync_b, len(data)): r.write_config(ad, over.get(ad, v))
        r.write_patable(POWER[a.power]); r.strobe("cal"); time.sleep(0.02)
        for n in range(1, a.tries + 1):
            r.strobe("idle"); r.strobe("flush_rx"); r.strobe("flush_tx")
            r.write_tx_fifo(data); r.start_tx(); sent_at = time.time()
            print(f"try {n}: sent")
            while time.time() - sent_at < 0.04:
                rb = r.rxbytes()
                if rb & 0x80: break
                if (rb & 0x7F) >= len(data) + 2:
                    d = r.read_fifo(len(data) + 2)
                    for f in parse_frames(sync_b + d[:len(data)], addr):
                        line = f"try {n}: heard len {f['len']} pid {f['pid']} noack {int(f['no_ack'])} payload {f['payload'].hex(' ') or '-'} crc {'ok' if f['crc_ok'] else 'BAD'} rssi {rssi_dbm(d[len(data)]):.1f}"
                        print(line); log.write(line + "\n")
                        if f["crc_ok"]: got = f
                    break
                time.sleep(0.001)
            if got: break
            time.sleep(0.01)
        print()
        (passed if got else warn)("the lamp acknowledged: address, CRC and timing are right" if got else "no acknowledgement heard. The lamp may not have received it, or its ACK came back too fast or in a format I did not expect.")
    finally:
        try: r.strobe("idle")
        except Exception: pass
        log.close(); print("radio back in idle (not transmitting)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
