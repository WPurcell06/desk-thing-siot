#!/usr/bin/env python3
"""Lamp-to-light-sensor identification for the ScreenBar Halo lamp and the OPT4048. THIS TRANSMITS on 2405 MHz at -20 dBm: it changes your lamp's brightness and colour.

The sensor sees lamp light + ambient light (room lights, windows) + noise. This script measures the lamp's part of that, in two steps:
  calibrate   sets the lamp to a grid of brightness and colour codes, waits for it to settle, averages the sensor, and also measures the sensor with the lamp OFF
              between colour blocks. Gives lux per brightness code (gain), how linear that is, colour temperature at each setting, and the lamp-off ambient level.
  step        steps the brightness low -> high -> low several times while the sensor is logged continuously, and estimates the dead time and time constant of each
              step (first order plus delay). Dead time is measured from the moment the first command copy is sent, so it includes the radio send itself.
Run it once per ambient condition and give that condition in --condition (for example "ceiling on, blinds open, 14:00"), keep the room lighting steady while it runs,
and keep your hands and body out of the sensor's view. Compare runs to see how the lamp term changes with the ambient term.
Results: ~/bench-logs/lamp-light-*.jsonl (every command, every sample, every result) and a summary printed at the end. The lamp is restored to on/off,
brightness and colour as found; the light selection is left on Both. Needs the lamp within range and the XIAO/kiosk app free (the script stops the app and restarts it).
  --dry-run   print the plan and how long it will take, touch nothing (runs anywhere)
  --selftest  check the analysis on synthetic data (python3 lamp_light_analysis.py --selftest does the same, on any machine)
Asks you to type 'transmit' first. Analysis code lives in lamp_light_analysis.py."""
import argparse, json, os, sys, threading, time
from lamp_light_analysis import mean, stdev, step_metrics, summarise, selftest

L = 40
BRIGHT, COLOUR = [0x4C, 0x80, 0xB0, 0xE0, 0xFE], [0x00, 0x32, 0x64]
BRIGHT_QUICK, COLOUR_QUICK = [0x4C, 0xFE], [0x00, 0x64]
LOW, HIGH = 0x4C, 0xFE
OFF = "433a"


def cmd_colour(ct): return bytes([0xC3, ct]).hex()            # both lights, colour code 00 cool .. 64 warm (also switches the lamp on)
def cmd_bright(b): return bytes([0xC5, b]).hex()              # both lights, brightness code 4C .. FE


def plan(a):
    brights, colours = (BRIGHT_QUICK, COLOUR_QUICK) if a.quick else (BRIGHT, COLOUR)
    n_cal = len(brights) * len(colours); secs = 0.0; lines = []
    if a.mode in ("calibrate", "both"):
        secs += (n_cal + len(colours) + 1) * (a.settle + a.dwell + 0.4)
        lines.append(f"calibrate: {len(colours)} colour codes x {len(brights)} brightness codes = {n_cal} settings, plus {len(colours) + 1} lamp-off baselines; settle {a.settle:g} s, average {a.dwell:g} s each")
    if a.mode in ("step", "both"):
        secs += a.repeats * 2 * (a.rest + a.hold + 0.4)
        lines.append(f"step: {a.repeats} x (brightness {LOW:02X} -> {HIGH:02X} -> {LOW:02X}) at colour {a.colour:02X}; rest {a.rest:g} s before and hold {a.hold:g} s after each step")
    return lines, secs


class Sampler(threading.Thread):
    """Reads the OPT4048 at about hz in the background and keeps every sample (time, lux, x, y, cct, raw channels)."""
    def __init__(self, sensor, hz):
        super().__init__(daemon=True); self.sensor, self.period, self.rows, self.stop = sensor, 1.0 / hz, [], False

    def run(self):
        nxt = time.time()
        while not self.stop:
            try:
                r = self.sensor.read(); self.rows.append((time.time(), r["lux"], r["x"], r["y"], r["cct"], r["ch"]))
            except Exception:
                pass                                           # a failed I2C read is simply a gap in the trace
            nxt += self.period; time.sleep(max(0.0, nxt - time.time()))

    def between(self, t_a, t_b): return [r for r in list(self.rows) if t_a <= r[0] <= t_b]


class Lamp:
    def __init__(self, radio, addr, log, tx_data, window):
        self.r, self.addr, self.log, self.pid, self.tx_data, self.window = radio, addr, log, 0, tx_data, window

    def send(self, hexstr, copies=3):
        t0 = time.time()
        for _ in range(copies):
            self.pid = (self.pid + 1) & 3; self.window(self.r, self.addr, self.tx_data(self.addr, self.pid, bytes.fromhex(hexstr), L), L)
        t1 = time.time(); self.log({"type": "cmd", "payload": hexstr, "t_start": t0, "t_end": t1, "copies": copies}); return t0, t1


def measure(sampler, dwell):
    t_a = time.time(); time.sleep(dwell); rows = sampler.between(t_a, time.time())
    lux = [r[1] for r in rows]; cct = [r[4] for r in rows if r[4] is not None]
    xs = [r[2] for r in rows if r[2] is not None]; ys = [r[3] for r in rows if r[3] is not None]
    return {"n": len(rows), "lux": mean(lux), "lux_sd": stdev(lux), "cct": mean(cct) if cct else None,
            "x": mean(xs) if xs else None, "y": mean(ys) if ys else None}


def calibrate(lamp, sampler, a, log):
    brights, colours = (BRIGHT_QUICK, COLOUR_QUICK) if a.quick else (BRIGHT, COLOUR)
    cal, off = [], []

    def baseline(label):
        lamp.send(OFF); time.sleep(a.settle); m = measure(sampler, a.dwell); m["label"] = label; off.append(m)
        log({"type": "off", **m}); print(f"  lamp off ({label}): {m['lux']:.2f} lux, sd {m['lux_sd']:.2f}")
    baseline("start")
    for ct in colours:
        lamp.send(cmd_colour(ct))
        for b in brights:
            lamp.send(cmd_bright(b)); time.sleep(a.settle); m = measure(sampler, a.dwell); m.update(colour=ct, bright=b); cal.append(m); log({"type": "cal", **m})
            print(f"  colour {ct:02X} brightness {b:02X}: {m['lux']:.2f} lux, sd {m['lux_sd']:.2f}, CCT {('%.0f K' % m['cct']) if m['cct'] else '--'}")
        baseline(f"after colour {ct:02X}")
    s = summarise(cal, off); log({"type": "calibration_summary", **s})
    print(f"\nAmbient with the lamp off: {s['ambient_lux']:.2f} lux (drift across the run {s['ambient_drift_lux']:.2f} lux)")
    print(f"{'colour':>7} {'gain lux/code':>14} {'R2':>6} {'top lux':>8} {'lamp part':>10} {'lamp/ambient':>13} {'top CCT':>8}")
    for ct, v in s["per_colour"].items():
        print(f"{ct:>7X} {v['gain_lux_per_code']:>14.3f} {v['r2']:>6.3f} {v['top_lux']:>8.2f} {v['lamp_contribution_at_top']:>10.2f} "
              f"{(v['lamp_to_ambient'] if v['lamp_to_ambient'] is not None else float('nan')):>13.2f} {('%.0f' % v['top_cct']) if v['top_cct'] else '--':>8}")
    if s["ambient_drift_lux"] > 0.3 * max(1e-9, abs(s["ambient_lux"])): print("WARN the lamp-off level drifted by more than 30% during the run: the room lighting was not steady, so treat the gains with care")
    return s


def step_test(lamp, sampler, a, log):
    lamp.send(cmd_colour(a.colour)); results = {"up": [], "down": []}
    for i in range(a.repeats):
        for name, target in (("up", HIGH), ("down", LOW)):
            if name == "up": lamp.send(cmd_bright(LOW)); time.sleep(a.rest)
            t0, t1 = lamp.send(cmd_bright(target)); time.sleep(a.hold)
            rows = sampler.between(t0 - 3.0, time.time()); ts = [r[0] - t0 for r in rows]; ys = [r[1] for r in rows]
            m = step_metrics(ts, ys, 0.0); m.update(direction=name, repeat=i + 1, send_seconds=t1 - t0); results[name].append(m); log({"type": "step", **m})
            print(f"  {name:>4} {i + 1}: " + (f"delta {m['delta']:+.2f} lux (SNR {m['snr']:.1f}), dead time {m['dead_time']:.2f} s from first copy ({max(0.0, m['dead_time'] - m['send_seconds']):.2f} s after the last), tau {m['tau']:.2f} s"
                                          if m["ok"] else f"not usable: {m.get('reason')}"))
    for name, ms in results.items():
        good = [m for m in ms if m["ok"]]
        if good: print(f"  {name:>4} summary over {len(good)}: dead time {mean([m['dead_time'] for m in good]):.2f} +/- {stdev([m['dead_time'] for m in good]):.2f} s, tau {mean([m['tau'] for m in good]):.2f} +/- {stdev([m['tau'] for m in good]):.2f} s")
    return results


def run(a):
    from xiaolink import config, stop_app, failed, passed, warn, info
    from opt4048 import OPT4048
    from halo2_sniff_cc2500 import settings, MDMCFG2, MDMCFG4
    from halo2_tx import Radio, POWER, MCSM1
    from halo2_poll import tx_data, window
    from halo2_state import read_state
    addr = bytes(int(x, 16) for x in a.address.split(","))
    if input(f"This TRANSMITS on {a.freq:.1f} MHz at about -20 dBm and changes your lamp's brightness and colour for a few minutes. Keep the room lighting steady. Type 'transmit': ").strip().lower() != "transmit":
        print("aborted, nothing sent"); return 0
    cfg = config(); col = cfg.get("colour", {}); rad = cfg.get("radio", {}); stop_app()
    sensor = OPT4048(col.get("i2c_bus", 1), col.get("address", 0x44))
    if sensor.device_id() != 0x0821: failed("the colour sensor did not answer as an OPT4048 (ID 0x0821)", "run test_colour.py"); return 1
    sensor.begin()
    r = Radio(rad.get("spi_bus", 0), rad.get("cs", 0))
    if r.read_status(0x30) != 0x80: failed("the radio chip is not answering as a CC2500", "run test_cc2500.py"); return 1
    os.makedirs(os.path.expanduser("~/bench-logs"), exist_ok=True)
    path = os.path.expanduser(f"~/bench-logs/lamp-light-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"); logf = open(path, "w")

    def log(row): logf.write(json.dumps(row) + "\n"); logf.flush()
    log({"type": "meta", "condition": a.condition, "mode": a.mode, "quick": a.quick, "settle": a.settle, "dwell": a.dwell, "rest": a.rest, "hold": a.hold, "repeats": a.repeats, "hz": a.hz, "t": time.time()})
    sampler = Sampler(sensor, a.hz); lamp = Lamp(r, addr, log, tx_data, window); start_state = {}
    try:
        r.strobe("reset"); time.sleep(0.02); r.strobe("idle")
        over = {MDMCFG4: 0x0C, MDMCFG2: 0x10, MCSM1: 0x0F}
        for ad, v in settings(a.freq, bytes([0x55, 0x32]), L): r.write_config(ad, over.get(ad, v))
        r.write_patable(POWER[-20]); r.strobe("cal"); time.sleep(0.02)
        start_state, lamp.pid = read_state(r, addr, lamp.pid); log({"type": "start_state", **start_state}); info(f"lamp as found: {start_state}")
        sampler.start(); time.sleep(1.0)
        print(f"\nCondition: {a.condition}\n")
        if a.mode in ("calibrate", "both"): print("Calibration"); calibrate(lamp, sampler, a, log)
        if a.mode in ("step", "both"): print("\nStep response"); step_test(lamp, sampler, a, log)
    finally:
        sampler.stop = True; time.sleep(0.3)
        try:
            fl, br, ct = start_state.get("flags"), start_state.get("brightness"), start_state.get("colour")
            if fl is not None and not fl & 0x80: lamp.send(OFF)
            elif br is not None and ct is not None: lamp.send(cmd_colour(ct)); lamp.send(cmd_bright(br))
            else: warn("could not read the lamp's starting state, so it was left as the test ended")
            r.strobe("idle")
        except Exception as e:
            warn(f"restore step failed: {e}")
        for row in sampler.rows: log({"type": "sample", "t": row[0], "lux": row[1], "x": row[2], "y": row[3], "cct": row[4], "ch": row[5]})
        logf.close(); print(f"\nradio back in idle (not transmitting); log {path} ({len(sampler.rows)} sensor samples)")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["calibrate", "step", "both"], default="both")
    ap.add_argument("--condition", default="", help="describe the ambient light, e.g. 'ceiling on, blinds open, 14:00'")
    ap.add_argument("--quick", action="store_true", help="2 x 2 calibration grid instead of 3 x 5")
    ap.add_argument("--settle", type=float, default=3.0); ap.add_argument("--dwell", type=float, default=4.0)
    ap.add_argument("--rest", type=float, default=6.0); ap.add_argument("--hold", type=float, default=8.0)
    ap.add_argument("--repeats", type=int, default=3); ap.add_argument("--hz", type=float, default=10.0)
    ap.add_argument("--colour", type=lambda x: int(x, 16), default=0x32, help="colour code for the step test, hex (default 32)")
    ap.add_argument("--address", default="32,96,48,B0"); ap.add_argument("--freq", type=float, default=2405.0)
    ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest: return selftest()
    lines, secs = plan(a)
    if a.dry_run:
        print("Plan:"); [print("  " + x) for x in lines]; print(f"about {secs / 60:.1f} minutes. Dry run: nothing sent, no sensor or radio touched."); return 0
    if not a.condition: print("--condition is required (describe the ambient light so runs can be compared)"); return 1
    if not 0 <= a.colour <= 0x64 or a.repeats < 1 or a.hz <= 0 or a.hz > 20: print("need colour 00..64, repeats >= 1, 0 < hz <= 20"); return 1
    print(f"About {secs / 60:.1f} minutes:"); [print("  " + x) for x in lines]
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
