#!/usr/bin/env python3
"""Rotary encoder test: Bourns PEC11R-4215F-S0024 (24 detents, 24 pulses per turn, push switch).

Default wiring (physical header pin -> GPIO), from cad/case-v2/README.md (a proposal, change it with the options):
    pin 29 = GPIO5   encoder A
    pin 31 = GPIO6   encoder B
    pin 30 = GND     encoder common (C)
    pin 33 = GPIO13  push switch, other switch pin to pin 34 (GND)
The inputs use the Pi's internal pull-ups, so no resistors are needed. Nothing is ever driven: every pin is an input.

    python3 test_encoder.py              # guided: idle noise, clockwise, anticlockwise, full turn, button
    python3 test_encoder.py --quick      # 3 s idle check plus live levels (no prompts)
    python3 test_encoder.py --watch 30   # live position and button for 30 s (for a demo)
    python3 test_encoder.py --scan       # find which GPIO pins the encoder and switch are really on (inputs only)
    python3 test_encoder.py --debounce 20   # kernel-debounce the switch line (ms); use this value in the app
    python3 test_encoder.py --debounce-sweep   # press the button 3 times per round at raw, 2, 5, 10 and 20 ms
    python3 test_encoder.py --a 5 --b 6 --sw 13 --chip /dev/gpiochip0
    python3 test_encoder.py --selftest   # check the decoder on synthetic edges (runs on the Mac too)

Direction: "A leads B" counts as positive. Which physical turn that is depends on how it is wired, so the
test tells you whether to swap the A and B wires if clockwise comes out negative.
One detent is one full A/B cycle, which is 4 state changes; the test reports steps and clicks (steps / 4).
Needs the `gpiod` Python package (version 2) and the gpio group, both present on the Pi.
"""
import argparse
import sys
import time

try:  # shared helpers on the Pi; plain fallbacks so --selftest also runs on the Mac
    from xiaolink import BOLD, END, passed, failed, info, warn
except Exception:  # noqa: BLE001
    BOLD = END = ""
    def passed(m): print("PASS " + m); return True
    def info(m): print("     " + m)
    def warn(m): print("WARN " + m)
    def failed(m, fix=None):
        print("FAIL " + m)
        if fix: print("     Likely fix: " + fix)
        return False

DETENT_STEPS = 4          # state changes per detent (one A/B cycle)
CLICKS_PER_TURN = 24      # PEC11R-4215F-S0024
BOUNCE_MS = 10            # switch edges closer than this belong to one contact event (mechanical bounce is 1 to 5 ms)
CHATTER_WARN = 20         # more than this many extra edges per press means a bad contact or joint


class Quad:
    """Quadrature decoder. State = (A << 1) | B. Sequence 00 -> 10 -> 11 -> 01 -> 00 is positive (A leads B)."""
    FWD = {(0b00, 0b10), (0b10, 0b11), (0b11, 0b01), (0b01, 0b00)}
    REV = {(b, a) for a, b in FWD}

    def __init__(self, a=1, b=1):
        self.state = (a << 1) | b
        self.steps = 0
        self.invalid = 0     # jumped over a state (too fast or bouncing)
        self.changes = 0

    def feed(self, a, b):
        new = (a << 1) | b
        if new == self.state:
            return 0
        pair = (self.state, new)
        self.state = new
        self.changes += 1
        if pair in self.FWD:
            self.steps += 1
            return 1
        if pair in self.REV:
            self.steps -= 1
            return -1
        self.invalid += 1
        return 0

    @property
    def clicks(self):
        return self.steps / DETENT_STEPS


class Pins:
    """Three input lines with pull-ups and edge events (libgpiod v2)."""
    def __init__(self, chip, a, b, sw, debounce_ms=0):
        import gpiod
        from datetime import timedelta
        from gpiod.line import Direction, Bias, Edge
        self.gpiod = gpiod
        self.offsets = {"A": a, "B": b, "SW": sw}
        self.by_offset = {v: k for k, v in self.offsets.items()}
        settings = gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP, edge_detection=Edge.BOTH)
        sw_settings = gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP, edge_detection=Edge.BOTH,
                                         debounce_period=timedelta(milliseconds=debounce_ms))
        self.req = gpiod.request_lines(chip, consumer="encoder-test",
                                       config={a: settings, b: settings, sw: sw_settings})
        vals = self.req.get_values(list(self.offsets.values()))
        self.level = {n: (1 if v.value == 1 else 0) for n, v in zip(self.offsets, vals)}

    def collect(self, secs):
        """Edge events for `secs`: list of (t_seconds, name, level_after)."""
        out, end = [], time.monotonic() + secs
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            if self.req.wait_edge_events(min(left, 0.2)):
                for ev in self.req.read_edge_events():
                    name = self.by_offset[ev.line_offset]
                    lvl = 1 if ev.event_type == ev.Type.RISING_EDGE else 0
                    self.level[name] = lvl
                    out.append((ev.timestamp_ns / 1e9, name, lvl))
        return out

    def close(self):
        self.req.release()


def decode(events, start_levels):
    """Replay A/B edge events from the levels they started at and return the decoder."""
    lv = {"A": start_levels["A"], "B": start_levels["B"]}
    q = Quad(lv["A"], lv["B"])
    for _, name, lvl in events:
        if name in lv:
            lv[name] = lvl
            q.feed(lv["A"], lv["B"])
    return q


def button_stats(events, start_level):
    """Group switch edges closer than BOUNCE_MS into one contact event, then count presses from the settled levels.

    Returns (presses, releases, chatter_edges, press_durations_ms). chatter_edges is every edge beyond one per group."""
    sw = [(t, lvl) for t, name, lvl in events if name == "SW"]
    groups = []
    for t, lvl in sw:
        if groups and (t - groups[-1]["last"]) * 1000 < BOUNCE_MS:
            groups[-1]["last"] = t
            groups[-1]["level"] = lvl
            groups[-1]["edges"] += 1
        else:
            groups.append({"first": t, "last": t, "level": lvl, "edges": 1})
    presses = releases = 0
    level, down_t, durs = start_level, None, []
    for g in groups:
        if g["level"] == 0 and level == 1:
            presses += 1
            down_t = g["first"]
        elif g["level"] == 1 and level == 0:
            releases += 1
            if down_t is not None:
                durs.append((g["first"] - down_t) * 1000)
        level = g["level"]
    chatter = len(sw) - len(groups)
    return presses, releases, chatter, durs


def selftest():
    ok = True
    def check(name, cond, extra=""):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name + (" " + extra if extra and not cond else ""))
    def seq(states, a=1, b=1):
        q = Quad(a, b)
        for s in states:
            q.feed((s >> 1) & 1, s & 1)
        return q
    fwd = [0b00, 0b10, 0b11, 0b01, 0b00]
    q = seq(fwd, 0, 0); check("one detent forward = +4 steps", q.steps == 4 and q.invalid == 0, str(q.steps))
    q = seq(list(reversed(fwd)), 0, 0); check("one detent backward = -4 steps", q.steps == -4, str(q.steps))
    q = seq(fwd * 6, 0, 0); check("6 detents = 6.0 clicks", abs(q.clicks - 6.0) < 1e-9, str(q.clicks))
    q = seq([0b00, 0b11], 0, 0); check("skipped state counted invalid", q.invalid == 1 and q.steps == 0)
    q = seq([0b00, 0b10, 0b00, 0b10, 0b11, 0b01, 0b00], 0, 0); check("one-step bounce nets out", q.steps == 4, str(q.steps))
    ev = [(0.0, "SW", 0), (0.005, "SW", 1), (0.010, "SW", 0), (0.200, "SW", 1), (1.0, "SW", 0), (1.15, "SW", 1)]
    p, r, b, d = button_stats(ev, 1)
    check("button: 2 presses, 2 releases, 2 chatter edges", (p, r, b) == (2, 2, 2), str((p, r, b)))
    check("button: press durations about 200 ms and 150 ms", len(d) == 2 and abs(d[1] - 150) < 1, str(d))
    return 0 if ok else 1


def guided(p, args):
    ok = True
    print(f"\n{BOLD}Encoder test{END}: A=GPIO{args.a} B=GPIO{args.b} switch=GPIO{args.sw} on {args.chip}" + (f", switch debounced {args.debounce:.0f} ms" if args.debounce else ", switch raw (no debounce)"))
    print(f"Levels now (1 = open or high): {p.level}")

    # 1 idle
    print(f"\n{BOLD}1. Idle{END}: hands off the knob for 3 s")
    ev = p.collect(3.0)
    if ev:
        ok &= failed(f"{len(ev)} edges with nothing touched", "floating or noisy wiring: check the ground pin 30 and that A, B and the switch go to the right pins")
    else:
        ok &= passed("no edges at rest")

    def turn_phase(name, prompt, secs, want_sign, want_clicks=None):
        input(f"\n{BOLD}{prompt}{END} Press Enter, then do it within {secs:.0f} s... ")
        start = dict(p.level)
        e = p.collect(secs)
        q = decode(e, start)
        edges = q.changes + q.invalid
        info(f"{len(e)} edges, {q.steps:+d} steps = {q.clicks:+.1f} clicks, {q.invalid} skipped states")
        if q.changes == 0:
            return failed(f"{name}: nothing seen", "encoder not connected, or A/B on different pins from the defaults")
        if (q.steps > 0) != (want_sign > 0):
            return failed(f"{name}: counted the wrong way ({q.steps:+d} steps)",
                          "swap the A and B wires (pins 29 and 31), or call this direction positive in the software")
        # The hardware check is: whole detents (steps in fours, allowing a knob resting one step off) and no skipped states.
        # How many clicks you turned is your count, so a different total is only noted.
        rest = abs(q.steps) % DETENT_STEPS
        if q.invalid > 0.1 * max(1, edges) or rest == 2:
            good = failed(f"{name}: {q.steps:+d} steps do not form clean detents ({q.invalid} skipped states)",
                          "contact trouble or turning very fast: check the encoder joints, and turn at a steady pace")
        elif want_clicks is not None and abs(abs(q.clicks) - want_clicks) > max(1.0, 0.15 * want_clicks):
            good = passed(f"{name}: {q.clicks:+.1f} clicks in whole detents")
            warn(f"you asked for about {want_clicks:g}; the count is the hardware's, so if you turned a different amount this is fine")
        else:
            good = passed(f"{name}: {q.clicks:+.1f} clicks")
        if q.invalid > 0.1 * max(1, edges):
            warn(f"{q.invalid} of {edges} transitions skipped a state: turning very fast, or a bouncy contact")
        return good

    ok &= turn_phase("clockwise", "2. Turn the knob CLOCKWISE 5 clicks.", 8, +1, 5)
    ok &= turn_phase("anticlockwise", "3. Turn it ANTICLOCKWISE 5 clicks.", 8, -1, 5)
    ok &= turn_phase("full turn", "4. Turn exactly ONE FULL TURN clockwise (count the clicks, it should be 24).", 15, +1, CLICKS_PER_TURN)

    # 5 button
    input(f"\n{BOLD}5. Button{END}: press and release the knob 3 times. Press Enter, then do it within 10 s... ")
    start_sw = p.level["SW"]
    e = p.collect(10.0)
    pr, rel, bounce, durs = button_stats(e, start_sw)
    info(f"{pr} presses, {rel} releases, {bounce} extra edges inside {BOUNCE_MS} ms of another" + (f", press lengths {', '.join('%.0f' % d for d in durs)} ms" if durs else ""))
    if pr and bounce / pr > CHATTER_WARN:
        warn(f"the switch chatters: about {bounce / pr:.0f} extra edges per press (a good switch gives under 10). "
             "Check the switch joints and wires, or add a 100 nF capacitor between GPIO13 (pin 33) and GND. Software debounce hides it, but a clean contact is better")
    if pr != rel:
        warn(f"{pr} presses but {rel} releases: a press or release was lost in chatter, or the button was still held")
    if pr == 0:
        ok &= failed("no press seen", "switch wires: one to GPIO13 (pin 33) and the other to GND (pin 34)")
    elif pr != 3:
        ok &= failed(f"{pr} presses counted, expected 3", "bouncing switch (raise BOUNCE_MS) or a missed press")
    else:
        ok &= passed("3 presses counted")
    return ok


def watch(p, secs):
    print(f"Live for {secs:.0f} s: turn and press. Ctrl-C to stop.")
    lv = {"A": p.level["A"], "B": p.level["B"]}
    q = Quad(lv["A"], lv["B"])
    end, last_print, presses, sw = time.monotonic() + secs, 0, 0, p.level["SW"]
    while time.monotonic() < end:
        for _, name, lvl in p.collect(0.1):
            if name in lv:
                lv[name] = lvl
                q.feed(lv["A"], lv["B"])
            elif name == "SW":
                if lvl == 0 and sw == 1:
                    presses += 1
                sw = lvl
        if time.monotonic() - last_print > 0.25:
            last_print = time.monotonic()
            print(f"\r  position {q.clicks:+7.2f} clicks   switch {'DOWN' if sw == 0 else 'up  '}   presses {presses}   skipped {q.invalid}   ", end="", flush=True)
    print()


# Free header pins safe to watch as inputs: GPIO -> physical pin. Skips I2C (2,3), SPI (7 to 11), UART (14,15), GPIO0/1 and GPIO25.
SCAN_PINS = {4: 7, 5: 29, 6: 31, 12: 32, 13: 33, 16: 36, 17: 11, 18: 12, 19: 35, 20: 38, 21: 40, 22: 15, 23: 16, 24: 18, 26: 37, 27: 13}


def scan(chip, secs):
    """Watch the free header pins while you turn the knob, then while you press the button. Inputs only."""
    import select
    import gpiod
    from gpiod.line import Direction, Bias, Edge
    settings = gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP, edge_detection=Edge.BOTH)
    reqs, skipped = {}, []
    for gpio in SCAN_PINS:
        try:
            reqs[gpio] = gpiod.request_lines(chip, consumer="encoder-scan", config={gpio: settings})
        except OSError:
            skipped.append(gpio)
    if skipped:
        info("not watched (in use by something else): " + ", ".join("GPIO%d" % g for g in skipped))

    def window(label):
        input(f"\n{BOLD}{label}{END} Press Enter, then do it for {secs:.0f} s... ")
        counts = {g: 0 for g in reqs}
        end = time.monotonic() + secs
        while time.monotonic() < end:
            ready, _, _ = select.select([r.fd for r in reqs.values()], [], [], 0.2)
            for g, r in reqs.items():
                if r.fd in ready:
                    counts[g] += len(r.read_edge_events())
        return counts

    quiet = window("Hands OFF the knob and button.")
    turn = window("TURN the knob back and forth, do NOT press it.")
    press = window("PRESS the button a few times, do NOT turn.")
    for r in reqs.values():
        r.release()

    def active(c, base):
        return {g: n for g, n in c.items() if n > max(3, 3 * base.get(g, 0))}
    noisy = active(quiet, {})
    a_turn, a_press = active(turn, quiet), active(press, quiet)
    print(f"\n{BOLD}Edges per pin{END} (GPIO, header pin: hands off / turning / pressing)")
    for g in sorted(reqs):
        if quiet[g] or turn[g] or press[g]:
            print(f"  GPIO{g:<2} pin {SCAN_PINS[g]:<2}: {quiet[g]:>4} / {turn[g]:>4} / {press[g]:>4}")
    if noisy:
        warn("pins with edges while untouched (floating or loose wires): " + ", ".join("GPIO%d (pin %d)" % (g, SCAN_PINS[g]) for g in noisy))
    ab = sorted(set(a_turn) - set(a_press))
    sw = sorted(set(a_press) - set(a_turn))
    if len(ab) >= 2:
        passed("encoder A and B look like: " + " and ".join("GPIO%d (pin %d)" % (g, SCAN_PINS[g]) for g in ab[:2]))
        info("run the test with --a and --b set to these GPIO numbers, or move the wires to pins 29 and 31")
    elif len(ab) == 1:
        failed("only one encoder line moved: GPIO%d (pin %d)" % (ab[0], SCAN_PINS[ab[0]]), "the other of A and B is not connected, or its solder joint is open")
    else:
        failed("no pin moved while turning", "encoder common (C) not on GND, both A and B open, or the wires go to pins this scan skips (I2C, SPI, UART, 3V3/5V): check with a meter that A to C and B to C change as you turn")
    if sw:
        passed("switch looks like: " + ", ".join("GPIO%d (pin %d)" % (g, SCAN_PINS[g]) for g in sw))
    else:
        warn("no pin moved while pressing")
    return 0


def debounce_sweep(args):
    """Button only: for each debounce setting, ask for 3 presses and report what the line delivered."""
    settings = [0, 2, 5, 10, 20]
    secs = 6.0
    print(f"\n{BOLD}Debounce sweep{END} on GPIO{args.sw}: for each setting press and release the button 3 times when told.")
    print("Press at a steady pace, about one press a second. Each round lasts %.0f s." % secs)
    input("Press Enter to start... ")
    rows = []
    for ms in settings:
        p = Pins(args.chip, args.a, args.b, args.sw, ms)
        try:
            label = "raw (no debounce)" if ms == 0 else f"{ms} ms debounce"
            print(f"\n{BOLD}{label}{END}: ", end="", flush=True)
            for n in (3, 2, 1):
                print(f"{n}... ", end="", flush=True)
                time.sleep(1)
            print("PRESS 3 TIMES NOW", flush=True)
            start = p.level["SW"]
            ev = p.collect(secs)
            sw = [e for e in ev if e[1] == "SW"]
            presses, releases, chatter, durs = button_stats(ev, start)
            rows.append((label, len(sw), presses, releases, chatter, durs))
            info(f"{len(sw)} edges, {presses} presses, {releases} releases, {chatter} extra edges")
        finally:
            p.close()
    print(f"\n{BOLD}Summary{END} (want 3 presses and 3 releases with few extra edges)")
    print(f"  {'setting':<20}{'edges':>7}{'press':>7}{'release':>9}{'extra':>7}")
    best = None
    for label, n, pr, rel, ch, durs in rows:
        good = pr == 3 and rel == 3 and ch <= 10
        print(f"  {label:<20}{n:>7}{pr:>7}{rel:>9}{ch:>7}  {'<- good' if good else ''}")
        if good and best is None:
            best = label
    if best:
        passed(f"the switch works with: {best}. Use at least this debounce in the app")
        return 0
    failed("no setting gave 3 clean presses and 3 releases", "the contact is too noisy for debounce alone: reseat or re-solder the switch wires, or use one of the four keys instead")
    return 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chip", default="/dev/gpiochip0", help="GPIO chip (default /dev/gpiochip0 on the Pi 3B)")
    ap.add_argument("--a", type=int, default=5, help="GPIO number for encoder A (default 5 = pin 29)")
    ap.add_argument("--b", type=int, default=6, help="GPIO number for encoder B (default 6 = pin 31)")
    ap.add_argument("--sw", type=int, default=13, help="GPIO number for the switch (default 13 = pin 33)")
    ap.add_argument("--quick", action="store_true", help="3 s idle check and the current levels, no prompts")
    ap.add_argument("--watch", type=float, metavar="SECONDS", help="live position and button display")
    ap.add_argument("--debounce", type=float, default=0, metavar="MS", help="kernel debounce for the switch line in ms (0 = raw, to see the chatter)")
    ap.add_argument("--debounce-sweep", action="store_true", help="button only: try raw, 2, 5, 10 and 20 ms debounce")
    ap.add_argument("--scan", action="store_true", help="find which GPIO pins the encoder and switch are really on")
    ap.add_argument("--selftest", action="store_true", help="test the decoder, no hardware needed")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if args.debounce_sweep:
        try:
            return debounce_sweep(args)
        except ImportError:
            return 0 if failed("python3 gpiod is not installed", "run this on the Pi") else 1
    if args.scan:
        try:
            return scan(args.chip, 8.0)
        except ImportError:
            return 0 if failed("python3 gpiod is not installed", "run this on the Pi") else 1
    try:
        p = Pins(args.chip, args.a, args.b, args.sw, args.debounce)
    except ImportError:
        return 0 if failed("python3 gpiod is not installed", "run this on the Pi (gpiod 2.x is installed there)") else 1
    except (OSError, PermissionError) as e:
        return 0 if failed(f"could not open the GPIO lines: {e}", "wrong --chip, a pin already in use by another program, or not in the gpio group") else 1
    try:
        if args.watch:
            watch(p, args.watch)
            return 0
        if args.quick:
            print(f"Levels: {p.level}")
            ev = p.collect(3.0)
            if ev:
                return 0 if failed(f"{len(ev)} edges in 3 s with nothing touched", "noisy or floating wiring") else 1
            passed("lines readable with pull-ups, no edges at rest")
            info("this does not prove the encoder is connected: run without --quick and turn it")
            return 0
        ok = guided(p, args)
        print(f"\n{BOLD}{'PASS' if ok else 'FAIL'}{END} encoder test")
        return 0 if ok else 1
    finally:
        p.close()


if __name__ == "__main__":
    sys.exit(main())
