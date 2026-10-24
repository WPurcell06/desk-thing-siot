#!/usr/bin/env python3
"""XIAO link test: finds /dev/xiao, pings it, prints the firmware version."""
import sys, time
from xiaolink import *


def main():
    x = open_xiao()
    if not x:
        return 1
    pong = x.request("ping", "pong", 3)
    if not pong:
        failed("no reply to ping within 3 s", "wrong firmware on the XIAO (flash the `bench` env: ./scripts/flash-xiao.sh), or the board is hung: unplug and replug it")
        return 1
    passed(f"ping answered (uptime {pong['t'] / 1000:.0f} s)")
    hello = x.request("hello", "hello", 2)
    if hello and hello.get("fw") == "xiao-bench":
        passed(f"firmware {hello['fw']} {hello['version']}")
        if hello["version"] < "0.2.0":
            warn("firmware older than 0.2.0 has no USB camera: re-flash with ./scripts/flash-xiao.sh")
    else:
        failed(f"unexpected firmware identity: {hello}", "flash the `bench` env: ./scripts/flash-xiao.sh")
        return 1
    if pong.get("bad", 0) > pong.get("frames", 1) * 0.05:
        warn(f"radar frame errors: {pong['bad']} bad of {pong['frames']} (check radar connector / antenna)")
    cam = pong.get("cam")
    info(f"radar frames {pong['frames']}, bad {pong['bad']}, camera {'on' if cam else 'off' if cam is False else 'n/a'}")
    print(f"{GREEN}{BOLD}PASS{END} xiao link OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
