#!/usr/bin/env python3
"""Guided probe of the Halo 2 control frames. THIS TRANSMITS on 2405 MHz at -20 dBm, one frame per Enter, and listens for the lamp's reply.

For each candidate 2-byte frame it waits for you, sends it (the frame goes out 3 times, like the remote), prints any CRC-valid frame the
lamp sends back (the reply payload carries the lamp's state), then asks what the lamp DID so the answer is logged next to the frame.
Nothing is sent without Enter. At the prompt:  Enter = send   s = skip   q = quit   x HEX = send your own bytes (e.g. x 4336)
Results: ~/bench-logs/halo2-probe-*.jsonl
Frames go out as raw bits (no sync word) so the same raw receive that decoded the remote's traffic hears the lamp's reply."""
import argparse, json, os, sys, time
from xiaolink import *
from cc2500 import build_frame_bits, parse_frames, bits_to_bytes, rssi_dbm
from halo2_sniff_cc2500 import settings, MDMCFG2, MDMCFG4
from halo2_tx import Radio, POWER, MCSM1

CANDIDATES = [("c210", "front only + second byte 10: does the colour change?"), ("c249", "front only + second byte 49: does the colour change?"),
              ("8210", "both lights + second byte 10"), ("8249", "both lights + second byte 49"),
              ("c310", "colour dial at 10 (cool end)"), ("c349", "colour dial at 49 (warm end)"),
              ("c559", "brightness dial at 59 (low end seen)"), ("c5fe", "brightness dial at FE (top)"),
              ("c480", "neighbouring function byte C4, mid value"), ("c680", "neighbouring function byte C6, mid value"),
              ("c180", "function byte C1"), ("c780", "function byte C7")]


def tx_bytes(addr, pid, payload):
    """Four 0xAA fill bytes (what the CC2500 sent as its own preamble in sync mode), then the BC5602 frame bits."""
    return bytes([0xAA] * 4) + bits_to_bytes(build_frame_bits(addr, pid, False, payload))


def selftest():
    from cc2500 import pack_for_tx
    addr = bytes.fromhex("329648b0")
    sync, data = pack_for_tx(build_frame_bits(addr, 1, False, bytes.fromhex("ff00")))
    ok = tx_bytes(addr, 1, bytes.fromhex("ff00")) == bytes([0xAA] * 4) + sync.to_bytes(2, "big") + data
    (passed if ok else failed)("raw frame bytes equal the sync-word packing that already worked on air (AA x4, 55 32, rest)")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--address", default="32,96,48,B0"); ap.add_argument("--freq", type=float, default=2405.0)
    ap.add_argument("--power", type=int, default=-20, choices=sorted(POWER)); ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--selftest", action="store_true"); a = ap.parse_args()
    if a.selftest: return selftest()
    addr = bytes(int(x, 16) for x in a.address.split(","))
    if input(f"This TRANSMITS on {a.freq:.1f} MHz at about {a.power} dBm to address {addr.hex(' ')}, one frame each time you press Enter (at most {a.max}). Type 'transmit': ").strip().lower() != "transmit":
        print("aborted, nothing sent"); return 0
    cfg = config().get("radio", {}); stop_app()
    r = Radio(cfg.get("spi_bus", 0), cfg.get("cs", 0))
    if r.read_status(0x30) != 0x80: failed("the chip is not answering as a CC2500", "run test_cc2500.py"); return 1
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    path = os.path.expanduser(f"~/bench-logs/halo2-probe-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"); log = open(path, "w")
    pid, sent = 0, 0
    queue = [bytes.fromhex(c) for c, _ in CANDIDATES]; why = dict((bytes.fromhex(c), w) for c, w in CANDIDATES)
    print("\nFirst note the lamp's state now (on/off, which lights, brightness). I'll ask what changed after every frame.\n")
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        over = {MDMCFG4: 0x0C, MDMCFG2: 0x04, MCSM1: 0x0F, 0x1C: 0x68}      # 0x04: no preamble/sync (we send the whole frame); 0x1C: carrier-sense for the reply
        n_tx = len(tx_bytes(addr, 0, b"\x00\x00"))
        for ad, v in settings(a.freq, bytes([0x55, 0x32]), n_tx): r.write_config(ad, over.get(ad, v))
        r.write_patable(POWER[a.power]); r.strobe("cal"); time.sleep(0.02)
        while queue and sent < a.max:
            payload = queue.pop(0)
            ans = input(f"Next: {payload.hex(' ')}  ({why.get(payload, 'custom')})   [Enter send, s skip, q quit, x HEX custom] ").strip().lower()
            if ans == "q": break
            if ans == "s": continue
            if ans.startswith("x"):
                try: queue.insert(0, bytes.fromhex(ans[1:].strip().replace(" ", ""))); why[queue[0]] = "custom"
                except ValueError: print("  not hex")
                continue
            replies = []
            for copy in range(3):
                pid = (pid + 1) & 3
                data = tx_bytes(addr, pid, payload)
                r.write_config(0x06, len(data)); r.strobe("idle"); r.strobe("flush_rx"); r.strobe("flush_tx")
                r.write_tx_fifo(data); r.start_tx(); t0 = time.time()
                while time.time() - t0 < 0.05:
                    rb = r.rxbytes()
                    if rb & 0x80: break
                    if (rb & 0x7F) >= len(data) + 2:
                        d = r.read_fifo(len(data) + 2)
                        for f in parse_frames(d[:len(data)], addr):
                            if f["crc_ok"]: replies.append({"len": f["len"], "pid": f["pid"], "no_ack": f["no_ack"], "payload": f["payload"].hex(), "rssi": round(rssi_dbm(d[len(data)]), 1)})
                        break
                    time.sleep(0.001)
                time.sleep(0.02)
            sent += 1
            heard = sorted({(x["len"], x["payload"]) for x in replies})
            print("  sent. lamp replied: " + (", ".join(f"len {l} payload {p or '-'}" for l, p in heard) if heard else "nothing heard"))
            obs = input("  What did the lamp do? (Enter = nothing) ").strip()
            log.write(json.dumps({"payload": payload.hex(), "replies": replies, "observed": obs, "t": time.time()}) + "\n"); log.flush()
    finally:
        try: r.strobe("idle")
        except Exception: pass
        log.close(); print(f"\nlog: {path}\nradio back in idle (not transmitting)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
