#!/usr/bin/env python3
"""Decode the lamp's FLAGS word (reply to FF 00, 'FA xx'). THIS TRANSMITS on 2405 MHz at -20 dBm: commands that set the lamp to known states.

For each step it asks you to press Enter, sends the command(s) for that state, waits for the lamp to settle, then asks the lamp for all three state words
(FD 00 brightness, FE 00 colour, FF 00 flags) and prints them. It then asks what the lamp is ACTUALLY doing (Enter = as expected) so the flags can be matched
to which lights are on. The lamp ends up wherever the last step leaves it. At the prompt: Enter = go, s = skip, q = quit.
Results: ~/bench-logs/halo2-state-*.jsonl, plus a table of flags per state at the end."""
import argparse, json, os, sys, time
from xiaolink import *
from cc2500 import parse_frames
from halo2_sniff_cc2500 import settings, MDMCFG2, MDMCFG4
from halo2_tx import Radio, POWER, MCSM1
from halo2_poll import tx_data, window

L = 40
# (name, [frames to send]); colour 20 and brightness D0 are mid-range so changes in the other words are easy to see
STEPS = [("OFF", ["433a"]), ("FRONT light only", ["c220", "c4d0"]), ("BACK light only", ["8320"]), ("BOTH lights", ["c320", "c5d0"]),
         ("FRONT light only (again)", ["c220"]), ("OFF (again)", ["433a"]), ("BOTH lights (after off)", ["c320"]),
         ("BACK light only (again)", ["8320"]), ("BOTH lights", ["c320"]),
         ("AUTO brightness: E1 01", ["e101"]), ("AUTO brightness: E1 02", ["e102"]), ("BOTH lights, brightness low", ["c54c"]), ("BOTH lights, brightness high", ["c5fe"])]
REPLY = {0xFB: "brightness", 0xFC: "colour", 0xFA: "flags"}


def read_state(r, addr, pid):
    out = {}
    for which in (0xFD, 0xFE, 0xFF):
        for _ in range(4):
            pid = (pid + 1) & 3
            body, _rssi = window(r, addr, tx_data(addr, pid, bytes([which, 0]), L), L)
            if body is None: continue
            got = [f for f in parse_frames(body, addr, need_preamble=False) if f["crc_ok"] and f["no_ack"] and f["len"] == 2]
            if got: out[REPLY.get(got[0]["payload"][0], got[0]["payload"][0])] = got[0]["payload"][1]; break
            time.sleep(0.02)
    return out, pid


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--address", default="32,96,48,B0"); ap.add_argument("--freq", type=float, default=2405.0); a = ap.parse_args()
    addr = bytes(int(x, 16) for x in a.address.split(","))
    if input(f"This TRANSMITS on {a.freq:.1f} MHz at about -20 dBm: it will switch your lamp off, on, front, back, both and Auto, one step per Enter. Type 'transmit': ").strip().lower() != "transmit":
        print("aborted, nothing sent"); return 0
    cfg = config().get("radio", {}); stop_app()
    r = Radio(cfg.get("spi_bus", 0), cfg.get("cs", 0))
    if r.read_status(0x30) != 0x80: failed("the chip is not answering as a CC2500", "run test_cc2500.py"); return 1
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    log = open(os.path.expanduser(f"~/bench-logs/halo2-state-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"), "w")
    rows, pid = [], 0
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        over = {MDMCFG4: 0x0C, MDMCFG2: 0x10, MCSM1: 0x0F}
        for ad, v in settings(a.freq, bytes([0x55, 0x32]), L): r.write_config(ad, over.get(ad, v))
        r.write_patable(POWER[-20]); r.strobe("cal"); time.sleep(0.02)
        st, pid = read_state(r, addr, pid)
        print(f"\nStarting state: {st}\n")
        for name, frames in STEPS:
            ans = input(f"Next: {name}   [Enter go, s skip, q quit] ").strip().lower()
            if ans == "q": break
            if ans == "s": continue
            for fr in frames:
                for _ in range(3): pid = (pid + 1) & 3; window(r, addr, tx_data(addr, pid, bytes.fromhex(fr), L), L)
                time.sleep(0.25)
            time.sleep(1.2)
            st, pid = read_state(r, addr, pid); time.sleep(1.0)
            st2, pid = read_state(r, addr, pid)
            fl = st2.get("flags", st.get("flags"))
            print(f"  lamp says: brightness {st2.get('brightness', st.get('brightness'))}  colour {st2.get('colour', st.get('colour'))}  flags {('%02X (%s)' % (fl, format(fl, '08b'))) if fl is not None else 'not heard'}")
            obs = input("  What is the lamp actually doing? (Enter = as expected) ").strip()
            row = {"step": name, "sent": frames, "first_read": st, "second_read": st2, "observed": obs or "as expected", "t": time.time()}
            rows.append(row); log.write(json.dumps(row) + "\n"); log.flush()
    finally:
        try: r.strobe("idle")
        except Exception: pass
        log.close(); print("\nradio back in idle (not transmitting)")
    print("\nFlags per state:")
    for x in rows:
        fl = x["second_read"].get("flags", x["first_read"].get("flags"))
        print(f"  {x['step']:<32} flags {('%02X %s' % (fl, format(fl, '08b'))) if fl is not None else '--'}   lamp: {x['observed']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
