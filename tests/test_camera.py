#!/usr/bin/env python3
"""Camera test: live frame rate, one full-resolution snapshot saved to ~/bench-logs/, camera back off."""
import os, sys, time
from xiaolink import *


def is_jpeg(b): return b[:2] == b"\xff\xd8" and b[-2:] == b"\xff\xd9"


def main():
    x = open_xiao()
    if not x:
        return 1
    ok = True
    ack = x.request("cam on", "ack", 6, ack_cmd="cam")
    if not ack or not ack.get("ok"):
        failed(f"camera did not start: {ack.get('msg') if ack else 'no reply'}",
               "seat the camera board firmly on the XIAO's B2B connector (underside), or re-flash `bench` firmware 0.2.0+ (./scripts/flash-xiao.sh)")
        return 1
    passed(f"camera on ({ack.get('sensor', '?')})")
    x.send("cam res qvga")

    frames, t0 = [], time.time()
    for ev in x.events(4):
        if ev[0] == "frame" and ev[1] == 1: frames.append(ev)
    el = time.time() - t0
    if len(frames) < 4:
        failed(f"only {len(frames)} live frames in {el:.0f} s",
               "USB link too slow or dropping (under-voltage? try a different cable/port), or camera ribbon loose")
        ok = False
    else:
        fps = (len(frames) - 1) / el
        bad = sum(1 for f in frames if not is_jpeg(f[4]))
        (passed if fps >= 4 and not bad else warn)(f"{len(frames)} frames in {el:.1f} s = {fps:.1f} fps, {frames[0][2]}x{frames[0][3]}, avg {sum(len(f[4]) for f in frames) // len(frames) / 1024:.1f} KB"
                                                    + (f", {bad} corrupt" if bad else ""))
        if bad: ok = False

    t = time.time()
    x.send("snap")
    snap = None
    for ev in x.events(10):
        if ev[0] == "frame" and ev[1] == 2: snap = ev; break
    if not snap:
        failed("no snapshot received within 10 s", "camera/PSRAM issue: confirm firmware env is `bench` with -DBOARD_HAS_PSRAM and qio_opi memory type")
        ok = False
    else:
        took = time.time() - t
        _, _, w, h, jpg = snap
        d = os.path.expanduser("~/bench-logs"); os.makedirs(d, exist_ok=True)
        path = f"{d}/test-camera-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
        open(path, "wb").write(jpg)
        if is_jpeg(jpg) and w * h > 640 * 480:
            passed(f"snapshot {w}x{h}, {len(jpg) / 1024:.0f} KB in {took:.2f} s -> {path}")
        else:
            failed(f"snapshot looks wrong ({w}x{h}, {len(jpg)} bytes, valid JPEG: {is_jpeg(jpg)})", "re-run; if it persists re-flash the XIAO")
            ok = False

    ack = x.request("cam off", "ack", 3, ack_cmd="cam")
    time.sleep(0.5)
    x.buf = b""
    stray = sum(1 for ev in x.events(1.0) if ev[0] == "frame")
    if ack and ack.get("cam_on") is False and stray == 0:
        passed("camera off, frames stopped")
    else:
        failed("camera did not stop streaming after `cam off`", "unplug/replug the XIAO and re-run")
        ok = False
    print(f"\n{GREEN if ok else RED}{BOLD}{'PASS' if ok else 'FAIL'}{END} camera test")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
