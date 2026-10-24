"""Radar calibration logic, shared by tools/calibrate.py (CLI) and tools/dash.py (web).

The radar has no learning: per distance gate it compares energy (0-100) with a stored sensitivity threshold
and reports a target when energy > threshold. The factory thresholds are generic, so "training" here means:

  1. baseline: record the empty room, set each gate's threshold just above its own noise floor;
  2. check:    stand at a known distance and confirm the right gate lights up;
  3. apply:    write the thresholds to the radar (they survive power cycles).

Transport-agnostic: the driver supplies send(cmd) -> None and emit(dict) -> None, calls feed(msg) for every
radar message that carries per-gate energies (engineering mode), and calls tick() a few times a second.
"""
import json
import math
import os
import threading
import time
from datetime import datetime

FACTORY_MOVE = [50, 50, 40, 30, 20, 15, 15, 15, 15]
FACTORY_STILL = [0, 0, 40, 40, 30, 30, 20, 20, 20]  # gates 0 and 1 have no still threshold
MARGIN = 8       # added on top of the empty-room 99th percentile
FLOOR = 15       # never go below this, or ordinary noise would trigger presence
GATE_M = 0.75    # metres per gate at the default resolution


def pctl(vals, p):
    if not vals:
        return 0
    v = sorted(vals)
    return v[min(len(v) - 1, int(round(p / 100.0 * (len(v) - 1))))]


def propose(samples_m, samples_s, margin=MARGIN, floor=FLOOR, gate_m=GATE_M):
    mv, st, p99m, p99s, warn = [], [], [], [], []
    for g in range(9):
        pm, ps = pctl(samples_m[g], 99), pctl(samples_s[g], 99)
        p99m.append(pm)
        p99s.append(ps)
        mv.append(min(100, max(floor, int(math.ceil(pm)) + margin)))
        st.append(0 if g < 2 else min(100, max(floor, int(math.ceil(ps)) + margin)))
        if pm > 60 or (g >= 2 and ps > 60):
            warn.append("gate %d (%.2f-%.2f m) had strong energy (move %d, still %d): was the room really empty?"
                        % (g, g * gate_m, (g + 1) * gate_m, pm, ps))
    return {"move": mv, "still": st, "p99_move": p99m, "p99_still": p99s, "warnings": warn}


class Calibrator:
    def __init__(self, send, emit, cfg_getter=lambda: None, out_dir="calibration"):
        self.send, self.emit, self.cfg_getter, self.out_dir = send, emit, cfg_getter, out_dir
        self.lock = threading.Lock()
        self.mode = "idle"        # idle | baseline | check | applying
        self.phase = ""           # countdown | recording
        self.t_end = 0.0
        self.sm = [[] for _ in range(9)]
        self.ss = [[] for _ in range(9)]
        self.dists = []
        self.n = 0
        self.dist_m = None
        self.proposed = None
        self.checks = []
        self.last_status = 0.0

    # ---- control ----
    def busy(self):
        return self.mode != "idle"

    def _begin(self, mode, countdown, record, msg):
        with self.lock:
            if self.busy():
                return False
            self.mode, self.phase = mode, "countdown"
            self.t_countdown, self.t_record = countdown, record
            self.t_end = time.time() + countdown
            self.sm = [[] for _ in range(9)]
            self.ss = [[] for _ in range(9)]
            self.dists, self.n = [], 0
        self._status(msg)
        return True

    def start_baseline(self, countdown=15, record=30):
        return self._begin("baseline", countdown, record,
                           "Leave the room and close the door. Recording starts in %ds." % countdown)

    def start_check(self, dist_m, countdown=5, record=8):
        self.dist_m = float(dist_m)
        return self._begin("check", countdown, record,
                           "Stand %.2f m from the radar, facing it. Recording starts in %ds." % (self.dist_m, countdown))

    def cancel(self):
        with self.lock:
            self.mode, self.phase = "idle", ""
        self._status("Cancelled.")

    # ---- data in ----
    def feed(self, msg):
        with self.lock:
            if self.phase != "recording" or "gate_move" not in msg:
                return
            for g in range(9):
                self.sm[g].append(msg["gate_move"][g])
                self.ss[g].append(msg["gate_still"][g])
            if msg.get("presence"):
                self.dists.append(msg.get("dist_cm", 0))
            self.n += 1

    def tick(self):
        now = time.time()
        finish = None
        with self.lock:
            if self.mode in ("baseline", "check") and now >= self.t_end:
                if self.phase == "countdown":
                    self.phase, self.t_end = "recording", now + self.t_record
                elif self.phase == "recording":
                    finish, self.mode, self.phase = self.mode, "idle", ""
        if finish == "baseline":
            self._finish_baseline()
        elif finish == "check":
            self._finish_check()
        elif self.mode in ("baseline", "check") and now - self.last_status > 0.4:
            self._status(None)

    # ---- results ----
    def _gate_m(self):
        return float((self.cfg_getter() or {}).get("gate_m") or GATE_M)

    def _current(self):
        cfg = self.cfg_getter() or {}
        return {"move": cfg.get("sens_move") or FACTORY_MOVE, "still": cfg.get("sens_still") or FACTORY_STILL}

    def _finish_baseline(self):
        if self.n < 50:
            self._status("Only %d engineering frames arrived (need ~300). Is the board streaming gate data?" % self.n)
            return
        self.proposed = propose(self.sm, self.ss, gate_m=self._gate_m())
        res = {"kind": "baseline", "frames": self.n, "gate_m": self._gate_m(), "current": self._current(), "proposed": self.proposed}
        self._status("Baseline done (%d frames). Review the thresholds, then apply." % self.n, result=res)

    def _finish_check(self):
        if self.n < 20:
            self._status("Only %d engineering frames arrived." % self.n)
            return
        mean = lambda a: sum(a) / float(len(a)) if a else 0
        mm = [round(mean(self.sm[g]), 1) for g in range(9)]
        ms = [round(mean(self.ss[g]), 1) for g in range(9)]
        peak = max(range(9), key=lambda g: max(mm[g], ms[g]))
        expected = min(8, int(self.dist_m / self._gate_m()))
        d = sorted(self.dists)
        med = d[len(d) // 2] if d else None
        ok = abs(peak - expected) <= 1
        res = {"kind": "check", "dist_m": self.dist_m, "expected_gate": expected, "peak_gate": peak,
               "mean_move": mm, "mean_still": ms, "median_dist_cm": med, "ok": ok}
        self.checks.append(res)
        txt = "At %.2f m expected gate %d; strongest was gate %d%s. Radar reported %s cm." % (
            self.dist_m, expected, peak, "" if ok else " (off by more than one gate)",
            med if med is not None else "no presence")
        self._status(txt, result=res)

    # ---- writing to the radar ----
    def has_warnings(self):
        return bool(self.proposed and self.proposed.get("warnings"))

    def apply(self, move=None, still=None, label="calibration", force=False):
        if move is None and self.has_warnings() and not force:
            self._status("Not applied: the baseline had warnings (the room may not have been empty), "
                         "so the thresholds would make the radar deaf. Re-run the baseline, or force it.")
            return False
        move = move or (self.proposed or {}).get("move")
        still = still or (self.proposed or {}).get("still")
        with self.lock:
            if self.busy() or not move:
                return False
            self.mode = "applying"
        threading.Thread(target=self._apply, args=(list(move), list(still), label), daemon=True).start()
        return True

    def factory(self):
        return self.apply(FACTORY_MOVE, FACTORY_STILL, "factory")

    def _apply(self, move, still, label):
        before = self._current()
        for g in range(9):
            self.send("set sens %d %d %d" % (g, move[g], still[g]))
            self._status("Writing gate %d/9..." % (g + 1))
            time.sleep(0.9)
        self.send("cfg?")
        os.makedirs(self.out_dir, exist_ok=True)
        rec = {"time": datetime.now().isoformat(timespec="seconds"), "label": label, "before": before,
               "applied": {"move": move, "still": still}, "baseline": self.proposed if label == "calibration" else None,
               "checks": self.checks}
        path = os.path.join(self.out_dir, "%s_%s.json" % (label, datetime.now().strftime("%Y%m%d_%H%M%S")))
        for p in (path, os.path.join(self.out_dir, "latest.json")):
            with open(p, "w") as fh:
                json.dump(rec, fh, indent=1)
        with self.lock:
            self.mode = "idle"
        self._status("Applied %s thresholds to the radar (saved %s)." % (label, path),
                     result={"kind": "applied", "label": label, "move": move, "still": still})

    # ---- status out ----
    def _status(self, msg, result=None):
        self.last_status = time.time()
        d = {"type": "cal", "mode": self.mode, "phase": self.phase,
             "remaining": max(0, round(self.t_end - time.time(), 1)) if self.phase else 0, "n": self.n}
        if msg:
            d["msg"] = msg
        if result:
            d["result"] = result
        self.emit(d)
