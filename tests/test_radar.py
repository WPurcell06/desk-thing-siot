#!/usr/bin/env python3
"""Radar test: 20 s of live readings, then sit still / move / leave and check the state follows.
Use --quick for the 20 s data check only (no prompts)."""
import argparse, statistics, sys, time
from xiaolink import *


def collect(x, secs, show=True):
    rows, last = [], 0
    for ev in x.events(secs):
        if ev[0] != "json" or ev[1].get("type") != "radar": continue
        r = ev[1]; rows.append(r)
        if show and time.time() - last >= 1:
            last = time.time()
            print(f"  {r['state']:<7} {r['dist_cm']:>4} cm  move {r['energy_move']:>3}  still {r['energy_still']:>3}")
    return rows


def phase(x, name, prompt, secs, check):
    input(f"\n{BOLD}{prompt}{END} Press Enter, then {name} for {secs} s... ")
    rows = collect(x, secs)
    ok, why = check(rows)
    return passed(f"{name}: {why}") if ok else failed(f"{name}: {why}", "run calibration (tools/calibrate.py) if states are wrong; sit within 3 m in front of the sensor")


def frac(rows, pred): return sum(1 for r in rows if pred(r)) / max(1, len(rows))


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--quick", action="store_true"); a = ap.parse_args()
    x = open_xiao()
    if not x:
        return 1
    x.send("eng off"); x.send("eng on")
    print(f"\n{BOLD}Live readings for 20 s{END}")
    rows = collect(x, 20)
    if len(rows) < 50:
        failed(f"only {len(rows)} radar frames in 20 s (expected ~200)", "radar not talking: check it is seated on the XIAO's D2/D3 pins and that firmware `bench` (not `raw`) is flashed")
        return 1
    passed(f"{len(rows)} radar frames in 20 s (~{len(rows) / 20:.0f}/s)")
    if all(r["state"] == "none" for r in rows): info("nothing detected yet: normal if the room is empty")
    ok = True
    if not a.quick:
        ok &= phase(x, "sit still", "Sit in front of the radar, within 3 m.", 12, lambda r: (
            (f := frac(r, lambda s: s["presence"])) >= 0.6, f"present in {f:.0%} of frames (need 60%)"))
        ok &= phase(x, "move around", "Now wave your arms / walk about in front of it.", 10, lambda r: (
            (f := frac(r, lambda s: s["state"] in ("moving", "both"))) >= 0.3, f"'moving' in {f:.0%} of frames (need 30%)"))
        ok &= phase(x, "leave the room", "Now leave the radar's view (the absence delay is a few seconds).", 20, lambda r: (
            (f := frac(r[len(r) // 2:], lambda s: not s["presence"])) >= 0.8, f"absent in {f:.0%} of the last 10 s (need 80%)"))
    print(f"\n{GREEN if ok else RED}{BOLD}{'PASS' if ok else 'FAIL'}{END} radar test")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
