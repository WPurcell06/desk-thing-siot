#!/usr/bin/env python3
"""Step 2 of the BenQ ScreenBar Halo controller, CC2500 version: listen to your remote and recover the lamp's address. RECEIVE ONLY, never transmits.

Set the remote to BACK lamp brightness 10% and colour temperature 3925 K. The payload then contains the bytes 0A 0F 55; the CC2500's
sync word is 16 bits, so it listens for the last two (0F 55) and keeps the next --len bytes. Those bytes run on into the following packet's
preamble and address, which is searched for at every bit offset and tallied across captures (a real address repeats, noise does not).
  (default)    sniff for --seconds and report the likely address
  --rssi       just watch signal strength: shows whether the CC2500 hears the remote at all (crystal / frequency check)
  --selftest   check the address search on synthetic data (no radio needed)
Radio registers are written, so it asks you to type 'yes' first (skip with --yes)."""
import argparse, collections, os, sys, time
from xiaolink import *
from cc2500 import CC2500, find_addresses, tally, rssi_dbm, bits_of, decode_burst, longest_alternation, parse_frames

XTAL = 26e6
FSCTRL1, FSCTRL0, FREQ2, FREQ1, FREQ0, MDMCFG4, MDMCFG3, MDMCFG2, MDMCFG1, MDMCFG0, DEVIATN = 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15
SYNC1, SYNC0, PKTLEN, PKTCTRL1, PKTCTRL0 = 0x04, 0x05, 0x06, 0x07, 0x08


def settings(freq_mhz, sync, length):
    f = round(freq_mhz * 1e6 * 65536 / XTAL)
    return [  # GFSK, 125 kbaud (E=12 M=59 = 124.97k), deviation 165 kHz (the lamp's chip uses 160), 464 kHz channel filter
        (0x00, 0x2E), (0x02, 0x2E),                                                    # GDO pins unused: high impedance
        (0x03, 0x07), (SYNC1, sync[0]), (SYNC0, sync[1]), (PKTLEN, length),
        (PKTCTRL1, 0x04), (PKTCTRL0, 0x00),                                            # append RSSI/LQI, no address check; fixed length, no CRC, no whitening
        (0x09, 0x00), (0x0A, 0x00), (FSCTRL1, 0x0A), (FSCTRL0, 0x00),
        (FREQ2, f >> 16 & 0xFF), (FREQ1, f >> 8 & 0xFF), (FREQ0, f & 0xFF),
        (MDMCFG4, 0x3C), (MDMCFG3, 0x3B), (MDMCFG2, 0x12), (MDMCFG1, 0x22), (MDMCFG0, 0xF8),   # 0x12 = GFSK, 16/16 sync bits
        (DEVIATN, 0x65), (0x16, 0x07), (0x17, 0x3C), (0x18, 0x18),                     # MCSM1 0x3C: stay in RX after a packet
        (0x19, 0x1D), (0x1A, 0x1C), (0x1B, 0xC7), (0x1C, 0x00), (0x1D, 0xB0),
        (0x21, 0xB6), (0x22, 0x10), (0x23, 0xEA), (0x24, 0x0A), (0x25, 0x00), (0x26, 0x11),
        (0x29, 0x59), (0x2C, 0x88), (0x2D, 0x31), (0x2E, 0x0B)]


def selftest():
    import random
    random.seed(1)
    addr = bytes.fromhex("a1b2c3d4")

    def capture(gap):                                  # 01 02, random noise in the gap between packets, preamble, address, trailing noise
        st = "00000001" "00000010" + "".join(random.choice("01") for _ in range(gap)) + "10101010" + bits_of(addr)
        st += "".join(random.choice("01") for _ in range((-len(st)) % 8 + 24))
        return int(st, 2).to_bytes(len(st) // 8, "big")
    caps = [capture(random.randint(9, 40)) for _ in range(6)] + [bytes(random.getrandbits(8) for _ in range(24)) for _ in range(6)]
    top = tally(caps)
    ok = ("a1b2c3d4", 6) in top[:3] and all(n <= 6 for _, n in top)       # the address starts 1010, so bit-shifted lookalikes also repeat: expected
    (passed if ok else failed)(f"address search top candidates {top[:3]} (expected a1b2c3d4 x6 among them)")

    def packet():
        payload = bytes([0x03, 0x11, 0x32, 0x13, 0x88, 0x0A, 0x0F, 0x55, 0x01, 0x02])
        return "10101010" + bits_of(addr) + "101010101" + bits_of(payload) + bits_of(bytes([0x12, 0x34]))
    ok2 = True
    for inv in (False, True):
        st = "".join(random.choice("01") for _ in range(13)) + packet() + "".join(random.choice("01") for _ in range(5)) + packet() + "0" * 9
        st += "0" * ((-len(st)) % 8)
        if inv: st = "".join("1" if c == "0" else "0" for c in st)
        hits = [h for h in decode_burst(int(st, 2).to_bytes(len(st) // 8, "big")) if h["valid"]]
        good = any(h["addr"] == "a1b2c3d4" and h["inverted"] == inv for h in hits)
        ok2 &= good
        (passed if good else failed)(f"burst decode {'inverted ' if inv else ''}finds the address ({len(hits)} valid hit(s))")
    return 0 if ok and ok2 else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=60); ap.add_argument("--freq", type=float, default=2405.0, help="MHz (default 2405 = Halo channel 1)")
    ap.add_argument("--sync", default="0F,55", help="2 bytes, on-air order (default 0F,55 = last two bytes of 'back 10%% then 3925 K')")
    ap.add_argument("--len", type=int, default=24, help="bytes to keep after each sync match (default 24)")
    ap.add_argument("--invert", action="store_true", help="the signal is frequency-inverted: sync and capture are flipped")
    ap.add_argument("--burst", action="store_true", help="record the raw bits of each transmission (carrier-sense trigger, no sync word) and decode in software")
    ap.add_argument("--frames", action="store_true", help="--burst, but decode every frame for --address (length, PID, payload, CRC check) instead of searching for a pattern")
    ap.add_argument("--address", default="32,96,48,B0", help="--frames: the 4 address bytes, on-air order (default 32,96,48,B0)")
    ap.add_argument("--pattern", default="0A,0F,55", help="--burst: bytes to look for, in payload order (default back 10%% then 3925 K)")
    ap.add_argument("--chanbw", type=int, default=812, choices=[812, 650, 541, 464, 406, 325], help="receiver channel filter in kHz (default 812: the lamp signal is about 445 kHz wide and 464 found nothing)")
    ap.add_argument("--rssi", action="store_true"); ap.add_argument("--selftest", action="store_true"); ap.add_argument("--yes", action="store_true")
    ap.add_argument("--raw", action="store_true", help="print every capture, not only the ones containing an address candidate")
    a = ap.parse_args()
    if a.selftest: return selftest()
    a.burst = a.burst or a.frames
    sync = bytes(int(x, 16) for x in a.sync.split(","))
    addr = bytes(int(x, 16) for x in a.address.split(","))
    if len(sync) != 2: print("--sync needs exactly 2 bytes"); return 1
    if a.invert: sync = bytes(b ^ 0xFF for b in sync)
    cfg = config().get("radio", {}); bus, cs = cfg.get("spi_bus", 0), cfg.get("cs", 0)
    stop_app()
    r = CC2500(bus, cs)
    part, ver = r.read_status(0x30), r.read_status(0x31)
    if part != 0x80: failed(f"chip answers PARTNUM {part:02X}, not a CC2500", "run test_cc2500.py"); return 1
    L = 60 if a.burst else a.len                                                          # burst: 60 bytes + 2 status bytes fit the 64-byte FIFO
    pattern = bytes(int(x, 16) for x in a.pattern.split(","))
    what = "watch signal strength" if a.rssi else (f"record raw {L}-byte bursts and look for {pattern.hex(' ')} in software" if a.burst else f"capture {a.len} bytes after sync {sync.hex(' ')}")
    if not a.yes and input(f"This configures the radio to LISTEN on {a.freq:.1f} MHz and {what}. It will NOT transmit. Type 'yes': ").strip().lower() != "yes":
        print("aborted"); return 0
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    path = os.path.expanduser(f"~/bench-logs/halo2-cc2500-{time.strftime('%Y%m%d-%H%M%S')}.log"); log = open(path, "w")
    caps, n_rx, noise, rearm = [], 0, 0, 0
    burst_addr, burst_hits, best_alt = collections.Counter(), 0, 0
    kinds, payloads = collections.Counter(), collections.Counter()
    bw_m = {812: 0x0C, 650: 0x1C, 541: 0x2C, 464: 0x3C, 406: 0x4C, 325: 0x5C}[a.chanbw]          # CHANBW_E/M in the top nibble, DRATE_E = 12 in the bottom
    over = {MDMCFG4: bw_m}
    over.update({MDMCFG2: 0x10 if a.rssi else 0x14, 0x1C: 0x68} if (a.rssi or a.burst) else {})       # 0x14 = no sync, carrier-sense start; AGCCTRL1 0x68 = 10 dB relative carrier sense
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        for ad, v in settings(a.freq, sync, L): r.write_config(ad, over.get(ad, v) if not (a.rssi and ad == 0x1C) else v)   # --rssi: no sync detection, so no packets fill the FIFO
        r.strobe("cal"); time.sleep(0.02); r.strobe("flush_rx"); r.strobe("rx"); time.sleep(0.01)
        m = r.read_status(0x35) & 0x1F
        (passed if m == 0x0D else warn)(f"listening on {a.freq:.1f} MHz, MARCSTATE 0x{m:02X} ({'RX' if m == 0x0D else 'not RX yet'}). Operate the remote now.")
        t_end, last = time.time() + a.seconds, 0
        peak = -200
        while time.time() < t_end:
            if a.rssi:
                if r.read_status(0x35) & 0x1F != 0x0D: r.strobe("idle"); r.strobe("flush_rx"); r.strobe("rx"); rearm += 1          # receiver dropped out: restart it
                peak = max(peak, rssi_dbm(r.read_status(0x34)))
                if time.time() - last > 0.5: print(f"{'#' * max(0, int((peak + 100) / 2))} {peak:.1f} dBm" + (f"  (receiver restarted {rearm}x)" if rearm else "")); last, peak = time.time(), -200
                time.sleep(0.01); continue
            rb = r.rxbytes()
            if rb & 0x80: r.strobe("idle"); r.strobe("flush_rx"); r.strobe("rx"); continue          # FIFO overflow: restart
            if (rb & 0x7F) >= L + 2:
                d = r.read_fifo(L + 2); body, rssi = d[:L], rssi_dbm(d[L])
                if a.frames:
                    n_rx += 1; frs = parse_frames(body, addr)
                    if frs or a.raw:
                        for f in frs:
                            kinds[(f["len"], f["no_ack"], f["crc_ok"])] += 1
                            if f["crc_ok"] and f["len"] > 2: payloads[f["payload"]] += 1
                        line = f"{time.strftime('%H:%M:%S')} #{n_rx} rssi {rssi:.1f}: " + (" | ".join(f"len {f['len']} pid {f['pid']} noack {int(f['no_ack'])} payload {f['payload'].hex(' ') or '-'} crc {'ok' if f['crc_ok'] else 'BAD'}" for f in frs) or "no frame: " + body.hex(" "))
                        print(line); log.write(line + "\n"); log.flush()
                    continue
                if a.burst:
                    n_rx += 1; alt = longest_alternation(body); best_alt = max(best_alt, alt); hits = decode_burst(body, pattern)
                    if hits or a.raw:
                        burst_hits += bool(hits)
                        for h in hits:
                            if h["valid"]: burst_addr[h["addr"]] += 1
                        desc = " ".join(f"[bit {h['bit']}{' inv' if h['inverted'] else ''}{' ' + h['addr'] + ' pcf ' + h['pcf'] if h['addr'] else ''}{' OK' if h['valid'] else ''}]" for h in hits) or "-"
                        line = f"{time.strftime('%H:%M:%S')} #{n_rx} rssi {rssi:.1f} alt {alt}: {body.hex(' ')}  hits {desc}"
                        print(line); log.write(line + "\n"); log.flush()
                    else: noise += 1
                    continue
                if a.invert: body = bytes(b ^ 0xFF for b in body)
                n_rx += 1; cands = find_addresses(body)
                if cands or a.raw:
                    caps.append(body)
                    head = "starts 01 02" if body[:2] == bytes([1, 2]) else "starts " + body[:2].hex(" ")
                    line = f"{time.strftime('%H:%M:%S')} #{n_rx} rssi {rssi:.1f} {head}: {body.hex(' ')}  addr? {' '.join(cands) or '-'}"
                    print(line); log.write(line + "\n"); log.flush()
                else: noise += 1
                continue
            if time.time() - last > 5: print(f"{DIM}  listening... {n_rx} sync matches, {len(caps)} with address candidates{END}"); last = time.time()
            time.sleep(0.003)
        if a.rssi: return 0
        if a.frames:
            print(f"\n{n_rx} bursts recorded in {a.seconds:.0f} s. Frames by (payload length, no_ack, crc ok): " + ", ".join(f"{k}: {n}" for k, n in sorted(kinds.items(), key=str)) + f". Log: {path}")
            for pl, n in payloads.most_common(10): print(f"  payload longer than 2 bytes, seen {n}x: {pl.hex(' ')}")
            if not payloads: print("no frames longer than 2 bytes yet. Press the buttons that change brightness / colour temperature on the remote while it runs.")
            return 0
        if a.burst:
            print(f"\n{n_rx} bursts recorded in {a.seconds:.0f} s; {burst_hits} contained {pattern.hex(' ')}; best run of alternating bits {best_alt}. Log: {path}")
            for addr, n in burst_addr.most_common(5): print(f"  address {' '.join(addr[i:i + 2] for i in range(0, 8, 2))}  with a clean preamble, seen {n} time(s)")
            if not burst_hits: print("pattern never found. If the best alternating run is 8+ the receiver is demodulating something (so deviation/rate may be off); if it stays under 6 it is mostly noise.")
            return 0
        print(f"\n{n_rx} sync matches in {a.seconds:.0f} s ({noise} with no address-shaped bits). Log: {path}")
        top = tally(caps)
        for addr, n in top: print(f"  address candidate {' '.join(addr[i:i + 2] for i in range(0, 8, 2))}  seen in {n} captures")
        if top and top[0][1] >= 3: print(f"{GREEN}Repeating candidates found.{END} The real address is one of the top few (an address starting 1010 also shows up shifted by a bit or two); the transmit step tests each against the lamp.")
        elif n_rx == 0: print("no sync matches. Is the remote at back 10% / 3925 K, close to the Pi, and are you pressing buttons? Try --rssi to see if it hears anything, then --invert.")
        else: print("no candidate repeated enough to trust. Keep pressing buttons for a longer run (--seconds 120).")
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        try: r.strobe("idle")
        except Exception: pass
        log.close(); print("radio back in idle (receive off)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
