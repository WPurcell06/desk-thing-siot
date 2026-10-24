#!/usr/bin/env python3
"""Servo detents: a smart-switch feel. The servo LOCKS into a few fixed positions. Nod the horn a few degrees toward a
neighbouring detent and it commits and snaps there fast, then locks again. One nod = one step (it never skips).

  --teach           free the servo, then you place the horn at each named position and press Enter (saved to
                    ~/bench/bench.detents.toml, next to bench.toml)
  (no flag)         run it. Without taught positions it spaces them evenly across the soft range in bench.toml.
  --names a,b,c     detent names in physical order of your choosing (default forward,down,back); 5 or 6 names work too.

Safety: low torque while locked so you can always overpower it, a distance-based soft landing, positions clamped to the
soft limits, high load / bad readings drop torque to zero, and any exit (Ctrl-C, --seconds, ssh drop) ends with torque
off and the torque limit restored. The torque limit (0x10) is not saved to flash (lock flag stays 1).
"""
import argparse, os, signal, sys, time, tomllib
from xiaolink import *
from scs import SCS

ADDR_TORQUE_LIMIT, ADDR_TORQUE_SW, ADDR_TARGET = 0x10, 0x28, 0x2A


def be16(v): return [(v >> 8) & 0xFF, v & 0xFF]
def smooth(x): x = max(0.0, min(1.0, x)); return x * x * (3 - 2 * x)


def detents_path():
    base = os.environ.get("BENCH_CONFIG") or os.path.expanduser("~/bench/bench.toml")
    return os.path.join(os.path.dirname(base), "bench.detents.toml")


def load_detents(names, lo, hi):
    """[(name, position)] sorted by position. Taught positions if all names are present, else evenly spaced."""
    try:
        d = tomllib.load(open(detents_path(), "rb")).get("detents", {})
        if all(n in d for n in names): return sorted(((n, int(d[n])) for n in names), key=lambda x: x[1]), "taught"
    except FileNotFoundError:
        pass
    n = len(names)
    return [(names[i], round(lo + (hi - lo) * i / (n - 1))) for i in range(n)], "evenly spaced (run --teach to set your own)"


def main():
    cfg = config().get("servo", {})
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teach", action="store_true", help="record the detent positions by moving the horn by hand")
    ap.add_argument("--names", default="forward,down,back", help="detent names, comma separated (default forward,down,back)")
    ap.add_argument("--seconds", type=float, default=600, help="stop after this long (default 600)")
    ap.add_argument("--lock-torque", type=int, default=450, help="torque limit while locked in a detent, 0-1000 (default 450): how firmly it holds")
    ap.add_argument("--snap-torque", type=int, default=1000, help="torque limit while snapping (default 1000)")
    ap.add_argument("--trigger", type=int, default=10, help="steps you must nod it out of a detent to commit to the next one (default 10, ~3 degrees)")
    ap.add_argument("--notch", type=int, default=5, help="steps either side of a detent that count as 'there': the integrators do nothing inside it (default 5)")
    ap.add_argument("--ki", type=float, default=8.0, help="position integral gain: how fast it removes a steady drift, 1/s (default 8)")
    ap.add_argument("--kt", type=float, default=150, help="torque integral: how fast the lock torque rises to reach the detent when it is torque-limited (default 150)")
    ap.add_argument("--tq-trim-max", type=int, default=350, help="most extra torque the integral may add on top of --lock-torque (default 350)")
    ap.add_argument("--trim-max", type=int, default=25, help="most the position integral may shift the target, steps (default 25)")
    ap.add_argument("--v-nod", type=float, default=40, help="nod speed (steps/s) that commits to the next detent once past --trigger (default 40); a slow push commits at 2x trigger")
    ap.add_argument("--max-speed", type=int, default=1000, help="snap speed toward higher positions, steps/s (default 1000: the servo tops out near there)")
    ap.add_argument("--down-speed", type=int, default=500, help="snap speed toward lower positions, steps/s. This servo is ~2x faster that way, so 500 makes a 90 degree snap take the same ~0.7 s both ways (default 500; 0 = no cap, use --max-speed)")
    ap.add_argument("--min-speed", type=int, default=250, help="speed of the final soft landing, steps/s (default 250)")
    ap.add_argument("--ease", type=int, default=70, help="distance over which the snap slows down for the landing, steps (default 70)")
    ap.add_argument("--lockout-ms", type=int, default=150, help="ignore nods for this long after landing (default 150 ms)")
    ap.add_argument("--load-max", type=int, default=900, help="load (0-1000) that counts as blocked: torque off (default 900)")
    ap.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    a = ap.parse_args()
    port, baud, sid = cfg.get("port", "/dev/serial0"), cfg.get("baud", 1000000), cfg.get("id", 1)
    lo, hi = cfg.get("min_pos", 200), cfg.get("max_pos", 800)
    names = [n.strip() for n in a.names.split(",") if n.strip()]
    if len(names) < 2: print("need at least 2 names"); return 1
    a.lock_torque = max(100, min(700, a.lock_torque)); a.snap_torque = max(a.lock_torque, min(1000, a.snap_torque))

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    stop_app()
    s = SCS(port, baud)
    t = s.telemetry(sid)
    if not t: failed("no reply from the servo", "run test_servo.py first"); return 1
    orig = s.read(sid, ADDR_TORQUE_LIMIT, 2); orig = int.from_bytes(orig, "big") if orig else 1000
    def torque_limit(v): return s.write(sid, ADDR_TORQUE_LIMIT, be16(int(v)))
    # detents use the servo's safe range (the pot is unreliable below ~25 and above ~1000), not the app's 200-800 soft limits,
    # so evenly spaced 90 degree positions fit
    def goto(pos, speed): return s.write(sid, ADDR_TARGET, be16(max(30, min(990, int(pos)))) + [0, 0] + be16(int(speed)))

    if a.teach:
        s.write(sid, ADDR_TORQUE_SW, [0])
        print(f"{BOLD}Teach mode{END}: torque is OFF, so move the horn by hand. {len(names)} positions: {', '.join(names)}")
        got = {}
        try:
            for n in names:
                input(f"  Put the horn at {BOLD}{n.upper()}{END} and press Enter... ")
                vals = sorted(s.telemetry(sid)["pos"] for _ in range(11)); got[n] = vals[5]
                print(f"    {n} = {got[n]}")
        except (KeyboardInterrupt, EOFError):
            print("\ncancelled, nothing saved"); return 1
        ordered = sorted(got.values())
        if any(b - a_ < 60 for a_, b in zip(ordered, ordered[1:])): warn("two positions are closer than 60 steps (~18 degrees): they may be hard to tell apart")
        out = [p for p in got.values() if not 30 <= p <= 990]
        if out: warn(f"positions {out} are outside the usable range 30-990 and will be clamped")
        with open(detents_path(), "w") as f:
            f.write("# written by tests/servo_detents.py --teach\n[detents]\n" + "".join(f"{n} = {p}\n" for n, p in got.items()))
        print(f"saved to {detents_path()}"); return 0

    dets, how = load_detents(names, lo, hi)
    print(f"{BOLD}Detents{END} ({how}): " + ", ".join(f"{n} {p}" for n, p in dets) + f"   [position {t['pos']}]")
    if not a.yes and input("The servo will lock into these positions and SNAP quickly between them when you nod it. Keep clear of pinch points. Type 'yes' to start: ").strip().lower() != "yes":
        print("aborted, nothing changed"); return 0

    idx = min(range(len(dets)), key=lambda i: abs(dets[i][1] - t["pos"]))
    state, snap_t0, arrived, lock_until = "LOCKED", 0.0, 0, 0.0
    goal = dets[idx][1]
    bad, bad_since, recent = [], None, []
    hist, trim, last_loop, tq_trim, cur_tq = [], 0.0, time.time(), 0.0, float(a.lock_torque)
    mem = {}                                       # per detent: (position trim, torque trim) it needed last time; reused on the next landing
    try:
        s.write(sid, ADDR_TORQUE_SW, [0]); torque_limit(a.lock_torque)
        for attempt in range(5):                     # set the target to a detent and READ IT BACK before torque comes on
            cur = s.telemetry(sid)
            if not cur: continue
            goto(goal, 100)
            back = s.read(sid, ADDR_TARGET, 2)
            if back and abs(int.from_bytes(back, "big") - goal) <= 1: break
        else:
            failed("could not confirm the target on the servo", "check the data wiring / run test_servo.py"); return 1
        gentle = abs(cur["pos"] - goal) > 30                                      # not near a detent: glide to the nearest one first, slowly
        if gentle: state, snap_t0 = "SNAP", time.time()
        s.write(sid, ADDR_TORQUE_SW, [1])
        last_good, prev_edge = (time.time(), cur["pos"]), False
        t0 = last_print = time.time(); warm = t0 + 0.5; fails = 0; blocked = None
        print(f"running: nod the horn toward the next position (Ctrl-C to stop). Locked at {dets[idx][0]}.\n")
        while time.time() - t0 < a.seconds:
            now = time.time(); tel = s.telemetry(sid)
            if not tel:
                fails += 1
                if fails >= 3: failed("3 failed reads in a row: dropping torque"); break
                continue
            fails = 0; pos = tel["pos"]
            edge = pos <= 25 or pos >= 1000                 # the pot is unreliable beyond the servo's own angle limits
            recent.append((round(now - t0, 3), pos)); recent[:] = recent[-12:]
            if not edge and now > warm and abs(pos - last_good[1]) > 30 + 1800 * (now - last_good[0]) + (80 if prev_edge else 0):
                bad.append(pos); bad[:] = bad[-5:]
                if bad_since is None: bad_since = now
                if len(bad) == 5 and max(bad) - min(bad) <= 15: last_good = (now, sorted(bad)[2]); bad.clear(); bad_since = None
                elif now - bad_since > 0.4: failed(f"position readings jumping ({last_good[1]} -> {pos}): dropping torque"); print("recent (s, pos):", recent); break
                continue
            bad.clear(); bad_since = None; last_good, prev_edge = (now, pos), edge
            dt = max(1e-3, now - last_loop); last_loop = now
            if edge: hist = []
            else: hist.append((now, pos)); hist = hist[-4:]
            v = (pos - hist[0][1]) / (now - hist[0][0]) if len(hist) == 4 and now > hist[0][0] else 0.0   # signed steps/s
            # Blocked = high drive AND not moving. A hard snap legitimately drives at 100% load while it is moving (the servo's
            # slow direction does), so speed must be near zero for the alarm to count.
            if abs(tel["load"]) > a.load_max and abs(v) < 40:
                blocked = blocked or now
                if now - blocked > 0.5: failed(f"load {tel['load']} with no movement: something is blocking it, dropping torque"); break
            else:
                blocked = None
            det = dets[idx][1]
            err = pos - det                                 # how far the hand/drift has taken it from the detent
            if state == "LOCKED":
                d = 1 if err > 0 else -1
                has_next = 0 <= idx + d < len(dets)
                nod = abs(v) >= a.v_nod and v * d > 0       # moving away from the detent at nod speed
                if has_next and now > lock_until and not edge and abs(err) >= a.trigger and (nod or abs(err) >= 2 * a.trigger):
                    mem[idx] = (trim, tq_trim)
                    idx, goal = idx + d, dets[idx + d][1]; state, snap_t0, arrived, trim, tq_trim = "SNAP", now, 0, 0.0, 0.0   # one nod = one step
                    torque_limit(a.snap_torque); cur_tq = float(a.snap_torque)
                else:
                    # integral trim: remove slow drift (the servo's own loop is PD only). Only while still and close, so it never
                    # fights a nod; it lets go as soon as the hand pushes.
                    win = (2 * a.trigger - 2) if has_next else 25   # stationary drift is corrected up to just under the slow-push commit distance
                    if abs(v) < 40 and abs(err) <= win and now > lock_until + 0.2 and abs(err) > a.notch:
                        trim = max(-a.trim_max, min(a.trim_max, trim - a.ki * err * dt))
                    elif abs(err) > win:
                        trim *= max(0.0, 1 - 3 * dt)
                    want = round(det + trim)
                    if want != goal: goal = want; goto(goal, 300)
                    # torque integral: if it is stuck short of the detent at its torque limit, let the limit creep up just enough
                    if abs(v) < 40 and a.notch < abs(err) <= win and now > lock_until + 0.2:
                        tq_trim = min(a.tq_trim_max, tq_trim + a.kt * (abs(err) - a.notch) * dt)
                    tq_trim *= max(0.0, 1 - (0.15 if abs(err) > a.notch else 0.6) * dt)                           # and relax slowly once it is there
                    want_tq = min(a.snap_torque, a.lock_torque + tq_trim)
                    if abs(want_tq - cur_tq) >= 20: torque_limit(int(want_tq)); cur_tq = want_tq
            if state == "SNAP":
                dist = abs(pos - goal)                      # fast at the start, soft landing at the end
                vmax = a.max_speed if (goal > pos or not a.down_speed) else a.down_speed        # equalise the two directions
                spd = a.min_speed + (vmax - a.min_speed) * smooth(dist / a.ease)
                goto(goal, min(spd, 300) if gentle else spd)
                arrived = arrived + 1 if dist <= 5 else 0
                if arrived >= 3 or now - snap_t0 > (3.0 if gentle else 0.8):     # landed (or the hand is holding it: lock where we are heading anyway)
                    trim, tq_trim = mem.get(idx, (0.0, 0.0))        # start from what this detent needed before
                    state, lock_until, gentle = "LOCKED", now + a.lockout_ms / 1000, False
                    goal = round(dets[idx][1] + trim); goto(goal, 300)
                    cur_tq = min(a.snap_torque, a.lock_torque + tq_trim); torque_limit(int(cur_tq))
            if now - last_print > 0.2:
                print(f"\r{state:<6} {dets[idx][0]:<7} p{pos:>4} g{goal:>4} e{err:>+4} t{trim:>+5.1f} q{cur_tq:>4.0f} v{v:>+5.0f} l{tel['load']:>+5}    ", end="", flush=True); last_print = now
            time.sleep(max(0, 0.003 - (time.time() - now)))
        print()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        ok_t, ok_l = s.release(sid, orig)            # free the servo and restore the torque limit (retries: this must not fail silently)
        print(f"torque off, torque limit restored to {orig}" if ok_t and ok_l else f"WARNING: cleanup incomplete (torque off {ok_t}, limit restored {ok_l}): run tests/servo_safe.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
