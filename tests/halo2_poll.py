#!/usr/bin/env python3
"""Poll the lamp's state and try hard to hear the reply. THIS TRANSMITS on 2405 MHz at -20 dBm: the same poll frames the controller sends (FD 00, FE 00, FF 00).

The lamp answers the controller's polls with a 2-byte state word but has never answered ours. Two different ways of listening, with proper GFSK this time:
  scope   send one poll, then read the radio's signal-strength register as fast as Python can for ~25 ms. Shows WHETHER the lamp transmits and HOW SOON after our frame.
  window  send the poll padded with a long run of alternating bits in front, so the chip's fixed packet length makes it keep receiving for ~2.5 ms straight after our frame
          ends, with no sync word and no carrier-sense trigger; every CRC-valid frame in that window is printed.
Asks for 'transmit' once. At most --max frames are sent. Results: ~/bench-logs/halo2-poll-*.jsonl"""
import argparse, json, os, sys, time
from xiaolink import *
from cc2500 import build_frame_bits, bits_to_bytes, parse_frames, rssi_dbm
from halo2_sniff_cc2500 import settings, MDMCFG2, MDMCFG4
from halo2_tx import Radio, POWER, MCSM1

POLLS = [bytes.fromhex(x) for x in ("fd00", "fe00", "ff00")]


def tx_data(addr, pid, payload, total=None):
    fb = bits_to_bytes(build_frame_bits(addr, pid, False, payload))
    pad = max(4, (total or 0) - len(fb))
    return bytes([0xAA] * pad) + fb


def scope(r, data, window_ms=25):
    r.write_config(0x06, len(data)); r.strobe("idle"); r.strobe("flush_rx"); r.strobe("flush_tx")
    r.write_tx_fifo(data); r.start_tx(); t0 = time.perf_counter()
    while True:                                                 # wait until the chip has finished sending and is in RX (0x0D..0x0F)
        if 0x0D <= r.read_status(0x35) & 0x1F <= 0x0F: break
        if time.perf_counter() - t0 > 0.05: return None
    t_rx = time.perf_counter(); out = []
    while time.perf_counter() - t_rx < window_ms / 1000:
        out.append((time.perf_counter() - t_rx, rssi_dbm(r.read_status(0x34))))
    return out


def show_scope(samples):
    if not samples: print("  scope: the chip never reached receive after the frame"); return None
    vals = sorted(v for _, v in samples); base = vals[len(vals) // 2]
    bins = {}
    for t, v in samples: bins[int(t * 1000)] = max(bins.get(int(t * 1000), -200), v)
    first = next((t for t, v in samples if v > base + 12), None)
    print(f"  scope: {len(samples)} samples in 25 ms (about {len(samples) / 25:.0f} per ms), noise floor about {base:.0f} dBm")
    for ms in range(0, 25):
        if ms in bins: print(f"   {ms:2d} ms {'#' * max(0, int((bins[ms] - base) / 3))}{'' if bins[ms] <= base + 3 else ' ' + format(bins[ms], '.0f') + ' dBm'}")
    print(f"  --> {'signal appeared ' + format(first * 1000, '.1f') + ' ms after our frame ended' if first is not None else 'NO signal above the noise floor: the lamp did not transmit (or not within 25 ms)'}")
    return first


def window(r, addr, data, L):
    r.write_config(0x06, len(data)); r.strobe("idle"); r.strobe("flush_rx"); r.strobe("flush_tx")
    r.write_tx_fifo(data); r.start_tx(); t0 = time.time()
    while time.time() - t0 < 0.06:
        rb = r.rxbytes()
        if rb & 0x80: return None, None
        if (rb & 0x7F) >= L + 2:
            d = r.read_fifo(L + 2); return d[:L], rssi_dbm(d[L])
        time.sleep(0.0005)
    return None, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["scope", "window", "both"], default="both"); ap.add_argument("--address", default="32,96,48,B0"); ap.add_argument("--freq", type=float, default=2405.0)
    ap.add_argument("--window-bytes", type=int, default=40); ap.add_argument("--rounds", type=int, default=2); ap.add_argument("--max", type=int, default=20)
    a = ap.parse_args()
    addr = bytes(int(x, 16) for x in a.address.split(","))
    if input(f"This TRANSMITS on {a.freq:.1f} MHz at about -20 dBm to {addr.hex(' ')}: poll frames FD 00 / FE 00 / FF 00, at most {a.max} frames. Type 'transmit': ").strip().lower() != "transmit":
        print("aborted, nothing sent"); return 0
    cfg = config().get("radio", {}); stop_app()
    r = Radio(cfg.get("spi_bus", 0), cfg.get("cs", 0))
    if r.read_status(0x30) != 0x80: failed("the chip is not answering as a CC2500", "run test_cc2500.py"); return 1
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    log = open(os.path.expanduser(f"~/bench-logs/halo2-poll-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"), "w")
    pid, sent, L = 0, 0, a.window_bytes
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        over = {MDMCFG4: 0x0C, MDMCFG2: 0x10, MCSM1: 0x0F}      # 0x10 = GFSK, no preamble/sync, no carrier-sense trigger (this was 2-FSK 0x04 before); TX -> RX automatically
        for ad, v in settings(a.freq, bytes([0x55, 0x32]), L): r.write_config(ad, over.get(ad, v))
        r.write_patable(POWER[-20]); r.strobe("cal"); time.sleep(0.02)
        for rnd in range(a.rounds):
            for poll in POLLS:
                for mode in (["scope", "window"] if a.mode == "both" else [a.mode]):
                    if sent >= a.max: raise KeyboardInterrupt
                    pid = (pid + 1) & 3; sent += 1
                    print(f"\n== round {rnd + 1}: poll {poll.hex(' ')}  ({mode})")
                    if mode == "scope":
                        s = show_scope(scope(r, tx_data(addr, pid, poll)))
                        log.write(json.dumps({"mode": mode, "poll": poll.hex(), "first_signal_ms": None if s is None else round(s * 1000, 2)}) + "\n")
                    else:
                        body, rssi = window(r, addr, tx_data(addr, pid, poll, L), L)
                        if body is None: print("  window: nothing came back from the chip (no packet completed)"); continue
                        frames = [f for f in parse_frames(body, addr, need_preamble=False) if f['crc_ok']]
                        REPLY = {0xFB: 'brightness', 0xFC: 'colour temperature', 0xFA: 'flags'}
                        print(f"  window: {L} bytes right after our frame, rssi at end {rssi:.0f} dBm")
                        for f in frames: print(f"   frame: len {f['len']} pid {f['pid']} noack {int(f['no_ack'])} payload {f['payload'].hex(' ') or '-'} crc ok" + (f"   = {REPLY.get(f['payload'][0], '?')} {f['payload'][1]}" if f['len'] == 2 else ""))
                        if not frames: print("   no frame found. first bytes: " + body[:12].hex(" "))
                        log.write(json.dumps({"mode": mode, "poll": poll.hex(), "frames": [{"len": f["len"], "payload": f["payload"].hex(), "crc_ok": f["crc_ok"], "no_ack": f["no_ack"]} for f in frames], "raw": body.hex()}) + "\n")
                    time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        try: r.strobe("idle")
        except Exception: pass
        log.close(); print("\nradio back in idle (not transmitting)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
