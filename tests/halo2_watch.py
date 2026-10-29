#!/usr/bin/env python3
"""Watch the conversation between your remote and the lamp. RECEIVE ONLY, never transmits.

Press buttons on the controller (especially any that report status) while this runs. Every CRC-valid frame for the lamp's address is shown:
  REMOTE  the controller's frame, decoded as far as we know (function byte + value)
  LAMP    the lamp's answer: 'ack' (no payload) or a STATE word (2 bytes) with its bits and which bits changed since the previous word
At the end it lists each distinct lamp STATE word and the controller frames that came just before it, which is how the state encoding gets decoded.
Repeats of the same frame within 0.6 s are counted, not printed again. Log: ~/bench-logs/halo2-watch-*.jsonl.  Ctrl-C stops early."""
import argparse, collections, json, os, sys, time
from xiaolink import *
from cc2500 import CC2500, parse_frames, rssi_dbm
from halo2_sniff_cc2500 import settings, MDMCFG2, MDMCFG4
from halo2_buttons import pump, L

KNOWN = {0x43: "OFF", 0xC1: "back + colour?", 0xC2: "front only + colour", 0xC3: "both lights + colour", 0xC4: "front only + brightness", 0xC5: "both lights, brightness",
         0xC6: "back brightness?", 0x82: "colour for current lights?", 0x83: "back only?", 0xFD: "sync/poll?", 0xFE: "sync/poll?", 0xFF: "sync/poll?"}


def describe(p):
    if len(p) != 2: return p.hex(" ")
    return f"{p[0]:02X} {p[1]:02X}  {KNOWN.get(p[0], 'unknown function')}" + ("" if p[0] in (0xFD, 0xFE, 0xFF, 0x43) else f"  value {p[1]}")


def bits(p): return " ".join(f"{b:08b}" for b in p)


def diff_bits(a, b):
    """Bit positions (15 = MSB of the first byte) that differ between two 2-byte words."""
    x = int.from_bytes(a, "big") ^ int.from_bytes(b, "big")
    return [i for i in range(15, -1, -1) if x >> i & 1]


class Watch:
    def __init__(self, out=print, log=None):
        self.out, self.log = out, log
        self.last_seen, self.suppressed = {}, collections.Counter()
        self.last_remote, self.last_state = None, None
        self.states = collections.defaultdict(collections.Counter)         # state word -> {preceding remote frame: count}

    def frame(self, t, rssi, f):
        kind = "LAMP" if f["no_ack"] else "REMOTE"
        key = (kind, f["payload"])
        if t - self.last_seen.get(key, -9) < 0.6:
            self.suppressed[key] += 1; self.last_seen[key] = t; return
        self.last_seen[key] = t
        stamp = time.strftime("%H:%M:%S", time.localtime(t))
        if kind == "REMOTE":
            self.last_remote = f["payload"]
            self.out(f"{stamp}  {BOLD}REMOTE{END}  {describe(f['payload'])}   pid {f['pid']}   rssi {rssi:.0f}")
        elif f["len"] == 0:
            self.out(f"{stamp}  {DIM}LAMP    ack   pid {f['pid']}{END}")
        else:
            p = f["payload"]; ch = ""
            if self.last_state is not None and p != self.last_state:
                ch = f"   changed bits {diff_bits(self.last_state, p)} (15 = top bit of first byte)"
            elif self.last_state == p: ch = "   (same as the previous state word)"
            self.out(f"{stamp}  {GREEN}LAMP    STATE {p.hex(' ')}{END}   {bits(p)}{ch}")
            self.states[p][self.last_remote.hex() if self.last_remote else "-"] += 1
            self.last_state = p
        if self.log: self.log.write(json.dumps({"t": t, "kind": kind, "len": f["len"], "pid": f["pid"], "no_ack": f["no_ack"], "payload": f["payload"].hex(), "rssi": rssi}) + "\n"); self.log.flush()

    def summary(self):
        self.out(f"\n{BOLD}Lamp STATE words and the controller frame just before each{END}")
        if not self.states: self.out("  none heard. Press buttons on the controller; the lamp only answers it.")
        for p, c in sorted(self.states.items()):
            self.out(f"  {p.hex(' ')}  {bits(p)}   after: " + ", ".join(f"{k[:2]} {k[2:]} x{n}" for k, n in c.most_common(5)))
        rep = sum(self.suppressed.values())
        if rep: self.out(f"{DIM}  ({rep} repeated copies of frames were not printed){END}")


def selftest():
    w = Watch()
    f = lambda payload, no_ack, ln: {"payload": bytes.fromhex(payload), "no_ack": no_ack, "len": ln, "pid": 1}
    w.frame(1000.0, -60, f("c210", False, 2)); w.frame(1000.1, -60, f("", True, 0)); w.frame(1000.2, -60, f("faf8", True, 2))
    w.frame(1000.3, -60, f("c210", False, 2)); w.frame(1002.0, -60, f("c249", False, 2)); w.frame(1002.1, -60, f("fae8", True, 2))
    assert diff_bits(bytes.fromhex("faf8"), bytes.fromhex("fae8")) == [4]
    w.summary(); return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=300); ap.add_argument("--address", default="32,96,48,B0"); ap.add_argument("--freq", type=float, default=2405.0)
    ap.add_argument("--selftest", action="store_true"); ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    if a.selftest: return selftest()
    addr = bytes(int(x, 16) for x in a.address.split(","))
    cfg = config().get("radio", {}); stop_app()
    r = CC2500(cfg.get("spi_bus", 0), cfg.get("cs", 0))
    if r.read_status(0x30) != 0x80: failed("the chip is not answering as a CC2500", "run test_cc2500.py"); return 1
    if not a.yes and input(f"This configures the radio to LISTEN on {a.freq:.1f} MHz. It will NOT transmit. Type 'yes': ").strip().lower() != "yes":
        print("aborted"); return 0
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    log = open(os.path.expanduser(f"~/bench-logs/halo2-watch-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"), "w")
    w = Watch(log=log)
    over = {MDMCFG4: 0x0C, MDMCFG2: 0x14, 0x1C: 0x68}
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        for ad, v in settings(a.freq, bytes([0x0F, 0x55]), L): r.write_config(ad, over.get(ad, v))
        r.strobe("cal"); time.sleep(0.02); r.strobe("flush_rx"); r.strobe("rx"); time.sleep(0.01)
        passed(f"listening for {a.seconds:.0f} s (Ctrl-C to stop). Press buttons on the controller now.\n")
        pump(r, addr, time.time() + a.seconds, lambda t, rssi, f: w.frame(t, rssi, f))
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        try: r.strobe("idle")
        except Exception: pass
        log.close(); print("radio back in idle (receive off)")
    w.summary()
    return 0


if __name__ == "__main__":
    sys.exit(main())
