#!/usr/bin/env python3
"""Analysis for the lamp-to-light-sensor identification (lamp_light_identify.py). Pure Python, no hardware, runs on the Mac or the Pi.

The sensor sees: lamp light + ambient light (room lights, windows) + noise. These functions estimate the lamp term from two kinds of recording:
  step_metrics   one step in lamp brightness -> dead time and time constant (first-order plus delay model), plus how far the step stands above the noise
  linear_fit     lux against brightness code -> gain (lux per code step) and R squared, i.e. how linear the lamp-to-sensor map is
  summarise      the calibration table: gain per colour setting, and the lamp's contribution compared with the ambient level measured with the lamp off
  python3 lamp_light_analysis.py --selftest   checks all of the above on synthetic data with known answers (no hardware)"""
import math, random, sys


def mean(xs): return sum(xs) / len(xs) if xs else float("nan")


def stdev(xs):
    if len(xs) < 2: return 0.0
    m = mean(xs); return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def median(xs):
    s = sorted(xs); n = len(s)
    if n == 0: return float("nan")
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def linear_fit(xs, ys):
    """Least squares y = slope * x + intercept. Returns (slope, intercept, r2) or None if x has no spread."""
    n = len(xs)
    if n < 2: return None
    mx, my = mean(xs), mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs); syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0: return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / sxx, my - (sxy / sxx) * mx, (sxy * sxy) / (sxx * syy) if syy > 0 else 1.0


def _smooth3(ys):
    return [median(ys[max(0, i - 1):i + 2]) for i in range(len(ys))]


def step_metrics(ts, ys, t_step, pre=1.5, tail=1.5):
    """Dead time and time constant of one step. ts are seconds, ys the sensor value (lux), t_step when the command was sent.
    Model: y = y0 + delta * (1 - exp(-(t - t_step - L) / tau)) for t > t_step + L. Uses the 10% and 63.2% crossing times of a 3-point median-smoothed trace:
    t63 - t10 = 0.8946 tau, L = t63 - tau. Returns a dict; ok is False (with a reason) when the step is not clearly above the noise."""
    pre_v = [y for t, y in zip(ts, ys) if t_step - pre <= t < t_step]
    tail_v = [y for t, y in zip(ts, ys) if t >= ts[-1] - tail]
    if len(pre_v) < 5 or len(tail_v) < 5: return {"ok": False, "reason": "not enough samples before or after the step"}
    y0, y1 = median(pre_v), median(tail_v); delta = y1 - y0; noise = stdev(pre_v)
    res = {"ok": False, "baseline": y0, "final": y1, "delta": delta, "noise_sd": noise, "snr": (abs(delta) / noise) if noise > 0 else float("inf")}
    if abs(delta) < max(5 * noise, 1e-9):
        res["reason"] = "the step is not clearly above the noise (delta < 5 sigma)"; return res
    sm = _smooth3(ys); sign = 1 if delta > 0 else -1

    def crossing(frac):
        level = y0 + frac * delta
        for t, y in zip(ts, sm):
            if t >= t_step and (y - level) * sign >= 0: return t - t_step
        return None
    t10, t63 = crossing(0.10), crossing(0.632)
    if t10 is None or t63 is None:
        res["reason"] = "the trace never reached 63% of the step"; return res
    tau = (t63 - t10) / 0.8946
    res.update(ok=True, t10=t10, t63=t63, tau=tau, dead_time=max(0.0, t63 - tau))
    return res


def summarise(cal_rows, off_rows):
    """cal_rows: dicts with colour, bright, lux, lux_sd, cct. off_rows: dicts with lux, lux_sd measured with the lamp off.
    Returns ambient (mean, sd of the lamp-off levels), per-colour fits of lux against brightness code, and lamp-to-ambient ratio at the top setting."""
    amb = [r["lux"] for r in off_rows]
    out = {"ambient_lux": mean(amb), "ambient_drift_lux": (max(amb) - min(amb)) if amb else float("nan"), "per_colour": {}}
    for colour in sorted({r["colour"] for r in cal_rows}):
        rows = sorted((r for r in cal_rows if r["colour"] == colour), key=lambda r: r["bright"])
        fit = linear_fit([r["bright"] for r in rows], [r["lux"] for r in rows])
        top = rows[-1]
        out["per_colour"][colour] = {
            "gain_lux_per_code": fit[0] if fit else None, "intercept_lux": fit[1] if fit else None, "r2": fit[2] if fit else None,
            "top_lux": top["lux"], "top_cct": top.get("cct"),
            "lamp_contribution_at_top": top["lux"] - out["ambient_lux"],
            "lamp_to_ambient": (top["lux"] - out["ambient_lux"]) / out["ambient_lux"] if out["ambient_lux"] > 0 else None}
    return out


def selftest():
    rnd = random.Random(7); ok = True

    def check(cond, msg):
        nonlocal ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + msg)
    ts = [i * 0.1 for i in range(120)]; L, tau, delta, base = 0.8, 1.2, 80.0, 100.0
    ys = [base + (delta * (1 - math.exp(-(t - 2.0 - L) / tau)) if t > 2.0 + L else 0.0) + rnd.gauss(0, 0.5) for t in ts]
    m = step_metrics(ts, ys, 2.0)
    check(m["ok"], "a clean step is accepted")
    check(abs(m["dead_time"] - L) < 0.25, f"dead time {m['dead_time']:.2f} s is within 0.25 s of the true {L} s")
    check(abs(m["tau"] - tau) < 0.35, f"time constant {m['tau']:.2f} s is within 0.35 s of the true {tau} s")
    check(abs(m["delta"] - delta) < 3, f"step size {m['delta']:.1f} lux is close to the true {delta}")
    ys_small = [base + (1.0 if t > 2.8 else 0.0) + rnd.gauss(0, 0.5) for t in ts]
    small = step_metrics(ts, ys_small, 2.0)
    check(not small["ok"], f"a step smaller than the noise is rejected ({small.get('reason')})")
    ys_down = [base + (-delta * (1 - math.exp(-(t - 2.0 - L) / tau)) if t > 2.0 + L else 0.0) + rnd.gauss(0, 0.5) for t in ts]
    md = step_metrics(ts, ys_down, 2.0)
    check(md["ok"] and abs(md["tau"] - tau) < 0.35, "a falling step works too")
    fit = linear_fit([0, 1, 2, 3, 4], [2, 5, 8, 11, 14.2])
    check(abs(fit[0] - 3.0) < 0.1 and fit[2] > 0.99, f"linear fit slope {fit[0]:.2f} and R2 {fit[2]:.3f}")
    cal = [{"colour": c, "bright": b, "lux": 20 + 0.5 * (b - 0x4C) * (1.0 if c == 0 else 0.8), "lux_sd": 0.2, "cct": 5000} for c in (0, 100) for b in (0x4C, 0x80, 0xB0, 0xE0, 0xFE)]
    off = [{"lux": 20.0, "lux_sd": 0.2}, {"lux": 20.4, "lux_sd": 0.2}]
    s = summarise(cal, off)
    check(abs(s["per_colour"][0]["gain_lux_per_code"] - 0.5) < 0.01 and abs(s["ambient_lux"] - 20.2) < 0.01, "calibration summary recovers the known gain and ambient level")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv: sys.exit(selftest())
    print(__doc__)
