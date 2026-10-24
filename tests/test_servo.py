#!/usr/bin/env python3
"""Servo test (Waveshare SC09 on the Pi UART). Default is read-only: ping + telemetry.
  --scan   ping every ID 0-253 (finds the servo if its ID isn't what bench.toml says)
  --loopback  no servo needed: jumper pin 8 to pin 10 and check the Pi's UART works at the servo baud rate
  --move   small, slow sweep within the soft limits in bench.toml; asks you to type 'yes' first"""
import argparse, os, subprocess, sys, time
from xiaolink import *


def vcgen():
    try: return subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True).stdout.strip().split("=")[1]
    except Exception: return None


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--scan", action="store_true"); ap.add_argument("--move", action="store_true"); ap.add_argument("--loopback", action="store_true"); a = ap.parse_args()
    cfg = config().get("servo", {})
    if not cfg.get("enabled", True):
        print("SKIP servo disabled in bench.toml"); return 0
    port, baud, sid = cfg.get("port", "/dev/serial0"), cfg.get("baud", 1000000), cfg.get("id", 1)
    lo, hi, vmax = cfg.get("min_pos", 200), cfg.get("max_pos", 800), cfg.get("max_speed", 300)
    if not os.path.exists(port):
        failed(f"{port} does not exist", "enable the UART: enable_uart=1 in /boot/firmware/config.txt (see DECISIONS.md), then reboot"); return 1
    real = os.path.realpath(port)
    passed(f"{port} -> {real}")
    if real.endswith("ttyS0"):
        warn("serial0 is the mini-UART: 1 Mbps will be unreliable. Add dtoverlay=miniuart-bt so the full PL011 UART is used")
    from scs import SCS
    stop_app()  # the kiosk app owns the UART; free it for the test and restart it afterwards
    try:
        s = SCS(port, baud)
    except OSError as e:
        failed(f"cannot open {port}: {e}", "stop other users of the port; check you are in the dialout group"); return 1
    if a.loopback:
        import select
        data = bytes(range(0, 250, 5)) * 4
        termios_flush = __import__("termios").tcflush
        termios_flush(s.fd, __import__("termios").TCIFLUSH); os.write(s.fd, data)
        got, end = b"", time.time() + 0.3
        while time.time() < end and len(got) < len(data):
            if select.select([s.fd], [], [], 0.02)[0]: got += os.read(s.fd, 256)
        if got == data: passed(f"loopback: {len(data)} bytes echoed intact at {baud} baud (UART OK; pin 8 -> pin 10 wired)"); return 0
        failed(f"loopback: sent {len(data)}, got back {len(got)} bytes{' (corrupted)' if got else ''}",
               "no bytes: join pin 8 to pin 10 with one wire. Corrupted: the UART is the mini-UART (add dtoverlay=miniuart-bt) or the baud is wrong")
        return 1
    if a.scan:
        print("scanning IDs 0-253 ..."); found = [i for i in range(254) if s.ping(i)]
        (passed if found else failed)(f"servo IDs found: {found}" if found else "no servo answered any ID")
        if found: info("set the right id in bench.toml [servo]")
        return 0 if found else 1
    ok = s.ping(sid)
    if not ok:
        if s.echo_seen is False:
            failed(f"no reply from servo ID {sid}, and the Pi did not even hear its own transmission",
                   "the data line is not reaching the Pi's RX: check pin 10 (GPIO15) is connected to the servo data line, and that pin 8 goes via 1 kΩ to the same line")
        else:
            failed(f"no reply from servo ID {sid} at {baud} baud (echo OK, so the data line works)",
                   "servo not powered (V+ pin 4/GND pin 14, 470 µF cap), wrong ID (try --scan), wrong baud, or data/GND swapped on the servo connector")
        return 1
    passed(f"servo ID {sid} answered ping")
    t = s.telemetry(sid)
    if not t:
        failed("ping worked but telemetry read failed", "noisy line: shorten the data wire, add the 470 µF cap at the servo, check ground"); return 1
    passed(f"position {t['pos']} ({t['pos'] * 300 / 1023:.0f} deg), {t['volts']:.1f} V, {t['temp']} C, load {t['load']}, speed {t['speed']}")
    ok = True
    if t["volts"] < 4.5: ok = failed(f"servo supply only {t['volts']:.1f} V", "V+ is sagging: use a stronger 5-6 V supply (common ground with the Pi)")
    if t["temp"] > 60: ok = failed(f"servo temperature {t['temp']} C", "let it cool; check it isn't stalled")
    thr = vcgen()
    if thr and int(thr, 16) & 0x5:
        warn(f"Pi under-voltage/throttled right now (get_throttled {thr}): servo motion may brown out the Pi")
    if a.move:
        if not lo <= t["pos"] <= hi:
            warn(f"current position {t['pos']} is outside the soft limits {lo}-{hi}; moving into range first")
        if input(f"\n{BOLD}The servo will move slowly between {max(lo, t['pos'] - 40)} and {min(hi, t['pos'] + 40)}. Keep clear of the horn. Type 'yes' to continue: {END}").strip().lower() != "yes":
            print("aborted, nothing moved"); return 0
        start, speed = max(lo, min(hi, t["pos"])), min(100, vmax)
        for tgt in (min(hi, start + 40), max(lo, start - 40), start):
            s.move(sid, tgt, speed); time.sleep(abs(tgt - start) / speed + 0.8 if tgt != start else 1.2)
            now = s.telemetry(sid)
            if now and abs(now["pos"] - tgt) <= 6: passed(f"reached {tgt} (read {now['pos']}, {now['volts']:.1f} V)")
            else: ok = failed(f"target {tgt} but read {now['pos'] if now else 'nothing'}", "servo blocked or underpowered; check the horn is free and V+ is solid")
        s.torque_off(sid); info("torque off")
    print(f"\n{GREEN if ok else RED}{BOLD}{'PASS' if ok else 'FAIL'}{END} servo test")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
