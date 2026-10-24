#!/usr/bin/env python3
"""Servo hold-and-assist loop (prototype for tuning on the real servo).

The servo holds its position with a LOW torque limit so a hand can overpower it. When it sees the user push it
(position drifting from the target, or moving), it moves the target a little ahead of the hand so it adds a gentle
push in the same direction. When the user stops, it holds the new position.

Safety: torque limit stays low; target clamped to the soft limits in bench.toml; high load or repeated read
failures drop torque to zero; Ctrl-C, --seconds, and any error end with torque off and the torque limit restored.
The torque limit (0x10) is an EPROM register but the servo's lock flag (0x30) stays 1, so it is NOT saved to flash.
"""
import argparse, sys, time
from xiaolink import *
from scs import SCS

ADDR_TORQUE_LIMIT, ADDR_TORQUE_SW, ADDR_TARGET = 0x10, 0x28, 0x2A


def be16(v): return [(v >> 8) & 0xFF, v & 0xFF]


def main():
    cfg = config().get("servo", {})
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=60, help="stop after this long (default 60)")
    ap.add_argument("--hold-torque", type=int, default=250, help="torque limit while holding, 0-1000 (default 250)")
    ap.add_argument("--assist-torque", type=int, default=400, help="torque limit while assisting (default 400)")
    ap.add_argument("--deadband", type=int, default=8, help="steps of push before assist starts (default 8; rest noise is ~5)")
    ap.add_argument("--vthresh", type=float, default=40, help="steps/s of hand speed that starts assist (default 40)")
    ap.add_argument("--lead", type=int, default=25, help="how far ahead of the hand to aim, steps (default 25)")
    ap.add_argument("--max-speed", type=int, default=250, help="assist speed cap, steps/s (default 250)")
    ap.add_argument("--load-max", type=int, default=800, help="load (0-1000) that counts as blocked: torque off (default 800)")
    ap.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    a = ap.parse_args()
    port, baud, sid = cfg.get("port", "/dev/serial0"), cfg.get("baud", 1000000), cfg.get("id", 1)
    lo, hi = cfg.get("min_pos", 200), cfg.get("max_pos", 800)
    a.hold_torque = max(50, min(600, a.hold_torque)); a.assist_torque = max(a.hold_torque, min(700, a.assist_torque))

    stop_app()
    s = SCS(port, baud)
    t = s.telemetry(sid)
    if not t:
        failed("no reply from the servo", "run test_servo.py first"); return 1
    orig = s.read(sid, ADDR_TORQUE_LIMIT, 2)
    orig = int.from_bytes(orig, "big") if orig else 1000
    print(f"{BOLD}Assist test{END}: position {t['pos']}, soft limits {lo}-{hi}, torque limit {orig} -> hold {a.hold_torque} / assist {a.assist_torque}")
    if not a.yes and input("The servo will hold at this position with LOW torque and may move a little to help when you push it.\n"
                           "Keep fingers clear of pinch points. Type 'yes' to start: ").strip().lower() != "yes":
        print("aborted, nothing changed"); return 0

    def torque_limit(v): return s.write(sid, ADDR_TORQUE_LIMIT, be16(v))
    def goto(pos, speed): return s.write(sid, ADDR_TARGET, be16(max(lo, min(hi, int(pos)))) + [0, 0] + be16(int(speed)))

    goal, state, dirn = t["pos"], "HOLD", 0
    try:
        torque_limit(a.hold_torque)                  # weaken first, then take over the target
        goto(goal, 100)
        s.write(sid, ADDR_TORQUE_SW, [1])
        hist, vf, push_n, still_since, fails, blocked_since = [], 0.0, 0, time.time(), 0, None
        t0 = tp = last_write = last_print = time.time()
        print("running; push the servo by hand (Ctrl-C to stop)\n")
        while time.time() - t0 < a.seconds:
            now = time.time(); tel = s.telemetry(sid)
            if not tel:
                fails += 1
                if fails >= 3: failed("3 failed reads in a row: dropping torque"); break
                continue
            fails = 0
            hist.append((now, tel["pos"])); hist = hist[-6:]
            if len(hist) >= 4:                                       # velocity from a short window (reported speed is noisy)
                (ta, pa), (tb, pb) = hist[0], hist[-1]
                vf = 0.6 * vf + 0.4 * ((pb - pa) / (tb - ta)) if tb > ta else vf
            pos, err = tel["pos"], tel["pos"] - goal
            pushing = abs(err) >= a.deadband or abs(vf) >= a.vthresh
            if pushing:
                d = (1 if vf > 0 else -1) if abs(vf) >= a.vthresh else (1 if err > 0 else -1)
                push_n = push_n + 1 if (dirn in (0, d)) else 1
                dirn = d
            else:
                push_n = 0
            if abs(tel["load"]) > a.load_max:
                blocked_since = blocked_since or now
                if now - blocked_since > 0.2: failed(f"load {tel['load']}: something is blocking it, dropping torque"); break
            else:
                blocked_since = None
            if push_n >= 3 and pos > lo - 5 and pos < hi + 5:
                if state != "ASSIST": torque_limit(a.assist_torque); state = "ASSIST"
                still_since = now
                if now - last_write > 0.025:                        # aim ahead of the hand at slightly more than its speed
                    goal = max(lo, min(hi, pos + dirn * a.lead))
                    goto(goal, min(a.max_speed, 1.2 * abs(vf) + 40)); last_write = now
            elif state == "ASSIST" and abs(vf) < 10 and now - still_since > 0.4:
                goal = pos; goto(goal, 100); torque_limit(a.hold_torque); state, dirn, push_n = "HOLD", 0, 0
            if now - last_print > 0.25:
                print(f"\r{state:<6} pos {pos:>4} goal {goal:>4} err {err:>+4} v {vf:>+6.0f}/s load {tel['load']:>+4} {tel['volts']:.1f}V ", end="", flush=True); last_print = now
            time.sleep(max(0, 0.005 - (time.time() - now)))        # ~200 Hz target
        print()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        s.write(sid, ADDR_TORQUE_SW, [0]); torque_limit(orig)       # free the servo and restore full torque limit
        print(f"torque off, torque limit restored to {orig}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
