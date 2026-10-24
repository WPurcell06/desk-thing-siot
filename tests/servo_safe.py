#!/usr/bin/env python3
"""Make the servo safe: torque off and the torque limit back to 1000. Safe to run any time (it only frees the servo)."""
import sys
from xiaolink import *
from scs import SCS

cfg = config().get("servo", {})
stop_app()
s = SCS(cfg.get("port", "/dev/serial0"), cfg.get("baud", 1000000))
ok_t, ok_l = s.release(cfg.get("id", 1), 1000)
t = s.telemetry(cfg.get("id", 1))
print(f"torque off: {ok_t}   torque limit 1000: {ok_l}   position {t['pos'] if t else '?'}")
sys.exit(0 if ok_t and ok_l else 1)
