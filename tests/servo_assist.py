#!/usr/bin/env python3
"""Servo hold-and-assist loop (prototype for tuning on the real servo).

The servo holds its position with a LOW torque limit so a hand can overpower it. When the user pushes the horn
BEYOND the servo's current goal, it advances the goal one short step (--lead) ahead of the hand. The servo's own
motion toward its goal never counts as a push, so it cannot run away: when the hand stops, the servo stops within one
step and holds there.

Smoothness: hand speed drives one assist level c (0..1) through a smoothstep + power curve. c sets the assist speed,
the lead distance and the torque together, so everything eases in as you speed up and fades out as you slow down
(fast attack, slow release) instead of switching in steps.

Safety: bad position readings (the pot is unreliable at the ends of travel) are rejected; no assist outside the soft
limits; speed eases down near them; torque limit stays low; target clamped to the soft limits in bench.toml; high load or repeated read
failures drop torque to zero; Ctrl-C, --seconds, and any error end with torque off and the torque limit restored.
The torque limit (0x10) is an EPROM register but the servo's lock flag (0x30) stays 1, so it is NOT saved to flash.
"""
import argparse, math, signal, sys, time
from xiaolink import *
from scs import SCS

ADDR_TORQUE_LIMIT, ADDR_TORQUE_SW, ADDR_TARGET = 0x10, 0x28, 0x2A


def be16(v): return [(v >> 8) & 0xFF, v & 0xFF]


def main():
    cfg = config().get("servo", {})
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=60, help="stop after this long (default 60)")
    ap.add_argument("--hold-torque", type=int, default=160, help="torque limit while holding, 0-1000 (default 160)")
    ap.add_argument("--assist-torque", type=int, default=850, help="torque limit while assisting (default 850, capped at 900)")
    ap.add_argument("--deadband", type=int, default=5, help="steps the hand must carry the horn past the goal to count as a push (default 5)")
    ap.add_argument("--min-speed", type=int, default=250, help="assist speed for a barely moving hand, steps/s (default 250)")
    ap.add_argument("--lead", type=int, default=40, help="step ahead of a fast hand, steps (default 40, ~12 degrees)")
    ap.add_argument("--max-speed", type=int, default=1500, help="assist speed cap, steps/s (default 1500)")
    ap.add_argument("--vref", type=float, default=500, help="hand speed (steps/s) at which assist reaches full strength (default 500)")
    ap.add_argument("--v-dead", type=float, default=30, help="hand speed below which there is no assist, steps/s (default 30)")
    ap.add_argument("--curve", type=float, default=1.5, help="response curve exponent: 1 = linear, higher = gentler start, stronger at speed (default 1.5)")
    ap.add_argument("--lead-min", type=int, default=12, help="step ahead of a slow hand, steps (default 12)")
    ap.add_argument("--decay-ms", type=float, default=180, help="how slowly assist fades out when you slow down (default 180 ms)")
    ap.add_argument("--attack", type=float, default=0.6, help="how quickly assist builds, 0-1 per loop (default 0.6)")
    ap.add_argument("--load-max", type=int, default=900, help="load (0-1000) that counts as blocked: torque off (default 900)")
    ap.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    a = ap.parse_args()
    port, baud, sid = cfg.get("port", "/dev/serial0"), cfg.get("baud", 1000000), cfg.get("id", 1)
    lo, hi = cfg.get("min_pos", 200), cfg.get("max_pos", 800)
    a.hold_torque = max(50, min(600, a.hold_torque)); a.assist_torque = max(a.hold_torque, min(900, a.assist_torque))

    for sig in (signal.SIGTERM, signal.SIGHUP):          # ssh drop / kill: still end with torque off and the limit restored
        signal.signal(sig, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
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

    if not lo <= t["pos"] <= hi:                      # torque is still ON from the servo's own power-up: free it and wait
        s.write(sid, ADDR_TORQUE_SW, [0])
        print(f"The horn is at {t['pos']}, outside the soft range {lo}-{hi}. Torque is off: move it by hand into the range (waiting 60 s)...")
        end = time.time() + 60
        while time.time() < end:
            tt = s.telemetry(sid)
            if tt and lo + 10 <= tt["pos"] <= hi - 10: t = tt; break
            time.sleep(0.1)
        else:
            failed("the horn never entered the soft range", "move it between 210 and 790 and run again"); return 1
        print(f"in range at {t['pos']}: starting")
    goal, state, dirn = t["pos"], "HOLD", 0
    try:
        torque_limit(a.hold_torque)                  # weaken first, then take over the target
        s.write(sid, ADDR_TORQUE_SW, [0])            # free while we set up: torque must never come on with a stale target
        for attempt in range(5):                     # set the hold target to the position NOW and READ IT BACK before torque
            fresh = s.telemetry(sid)
            if not fresh: continue
            goal = fresh["pos"]; goto(goal, 100)
            back = s.read(sid, ADDR_TARGET, 2)
            if back and abs(int.from_bytes(back, "big") - goal) <= 1: break
        else:
            failed("could not confirm the hold target on the servo", "check the data wiring / run test_servo.py"); return 1
        s.write(sid, ADDR_TORQUE_SW, [1])
        hist, fails, blocked_since, last_push, last_write = [], 0, None, 0.0, 0.0
        bad, bad_since, recent, last_good, prev_edge = [], None, [], (time.time(), goal), False
        warm_until = time.time() + 0.5               # no jump check while the first readings settle
        c, vs, cur_tq = 0.0, 0.0, float(a.hold_torque)
        t0 = last_print = last_loop = time.time()
        print("running; push the servo by hand (Ctrl-C to stop)\n")
        while time.time() - t0 < a.seconds:
            now = time.time(); tel = s.telemetry(sid)
            if not tel:
                fails += 1
                if fails >= 3: failed("3 failed reads in a row: dropping torque"); break
                continue
            fails = 0
            pos = tel["pos"]
            # Plausibility: the potentiometer reads garbage at the ends of travel. A reading far from the last good one is
            # held back. Garbage is scattered but a real fast move is consistent, so 5 agreeing readings are accepted as
            # real; only scattered readings lasting over 0.4 s drop torque.
            edge = pos <= 25 or pos >= 1000                 # beyond the servo's own angle limits (20..1003) the pot reading is unreliable: hold, don't judge
            recent.append((round(now - t0, 3), pos)); recent[:] = recent[-12:]
            if not edge and now > warm_until and abs(pos - last_good[1]) > 30 + 1800 * (now - last_good[0]) + (80 if prev_edge else 0):
                bad.append(pos); bad[:] = bad[-5:]
                if bad_since is None: bad_since = now
                if len(bad) == 5 and max(bad) - min(bad) <= 15:      # consistent: the horn really is there
                    last_good = (now, sorted(bad)[2]); bad.clear(); bad_since = None
                elif now - bad_since > 0.4:
                    failed(f"position readings jumping ({last_good[1]} -> {pos}): dropping torque")
                    print("recent (s, pos):", recent); break
                continue
            bad.clear(); bad_since = None
            last_good, prev_edge = (now, pos), edge
            dt = max(1e-3, now - last_loop); last_loop = now
            if edge: hist = []                              # no velocity from unreliable readings
            else: hist.append((now, pos)); hist = hist[-4:]
            v = abs(pos - hist[0][1]) / (now - hist[0][0]) if len(hist) == 4 and now > hist[0][0] else 0.0
            vs = 0.5 * vs + 0.5 * v                        # light smoothing: removes the 1-step quantisation jitter
            # assist level c: smoothstep of hand speed, fast attack, slow release
            u = max(0.0, min(1.0, (vs - a.v_dead) / max(1.0, a.vref - a.v_dead)))
            target_c = u * u * (3 - 2 * u)
            c = c + (target_c - c) * a.attack if target_c > c else max(target_c, c * math.exp(-dt / (a.decay_ms / 1000)))
            shape = c ** a.curve
            speed = a.min_speed + (a.max_speed - a.min_speed) * shape
            lead = a.lead_min + (a.lead - a.lead_min) * shape
            want_tq = a.hold_torque + (a.assist_torque - a.hold_torque) * shape if state == "ASSIST" else a.hold_torque
            if abs(want_tq - cur_tq) >= 25: torque_limit(int(want_tq)); cur_tq = want_tq     # torque eases with c, no hard switch
            err = pos - goal                               # + means the horn is beyond the goal in the + direction
            push = 0
            if state == "HOLD":
                if abs(err) >= a.deadband: push = 1 if err > 0 else -1
            else:                                          # ASSIST: only the hand carrying it PAST the goal counts
                if err * dirn >= a.deadband: push = dirn
                elif err * dirn <= -(lead + a.deadband): push = -dirn   # hand reversed back through the start
            if abs(tel["load"]) > a.load_max:
                blocked_since = blocked_since or now
                if now - blocked_since > 0.3: failed(f"load {tel['load']}: something is blocking it, dropping torque"); break
            else:
                blocked_since = None
            inside = lo <= pos <= hi
            if not inside:                                 # outside the soft limits (or at the ends of travel): no assist, no fighting
                if state == "ASSIST" or abs(pos - goal) > 3: goal = max(25, min(1000, pos)); goto(goal, 100); torque_limit(a.hold_torque); cur_tq = float(a.hold_torque)
                state, dirn, c = "HOLD", 0, 0.0
            elif push:
                state, dirn, last_push = "ASSIST", push, now
                room = (hi - pos) if push > 0 else (pos - lo)  # soft landing: ease the speed down over the last 60 steps
                ease = max(0.2, min(1.0, room / 60.0)); ease = ease * ease * (3 - 2 * ease)
                goal = max(lo, min(hi, pos + push * lead)); goto(goal, max(60, speed * max(0.25, ease))); last_write = now
            elif state == "ASSIST":
                if now - last_write > 0.02:                                   # speed follows the curve as you slow down
                    room = (hi - pos) if dirn > 0 else (pos - lo)
                    ease = max(0.2, min(1.0, room / 60.0)); ease = ease * ease * (3 - 2 * ease)
                    goto(goal, max(60, speed * max(0.25, ease))); last_write = now
                if c < 0.05 and now - last_push > 0.35 and (abs(pos - goal) <= 4 or now - last_push > 0.6):
                    goal = pos; goto(goal, 100); state, dirn = "HOLD", 0      # arrived or held still: hold where the hand left it
            if now - last_print > 0.25:
                print(f"\r{state:<6} pos {pos:>4} goal {int(goal):>4} v {vs:>4.0f}/s c {c:.2f} spd {speed:>4.0f} tq {cur_tq:>3.0f} load {tel['load']:>+4} {tel['volts']:.1f}V ", end="", flush=True); last_print = now
            time.sleep(max(0, 0.004 - (time.time() - now)))        # ~200 Hz target
        print()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        ok_t, ok_l = s.release(sid, orig)            # free the servo and restore the torque limit (retries: this must not fail silently)
        print(f"torque off, torque limit restored to {orig}" if ok_t and ok_l else f"WARNING: cleanup incomplete (torque off {ok_t}, limit restored {ok_l}): run tests/servo_safe.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
