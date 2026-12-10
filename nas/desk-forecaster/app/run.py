"""NAS loop: forecast every 5 min, desk history every hour. One failed run is logged and the loop carries on."""
import os
import shutil
import subprocess
import sys
import time

FORECAST_EVERY, HISTORY_EVERY = 300, 3600

# first start: the per-day cache of earlier days comes from the Mac (days before today never change)
os.makedirs("/data/out", exist_ok=True)
if not os.path.isdir("/data/cache"):
    shutil.copytree("/seed/desk_minutes", "/data/cache")

last_history = 0.0
while True:
    t0 = time.time()
    subprocess.run([sys.executable, "forecast_live.py", "once"], check=False)
    if t0 - last_history >= HISTORY_EVERY:
        if subprocess.run([sys.executable, "desk_history.py"], check=False).returncode == 0:
            last_history = t0
    time.sleep(max(5, FORECAST_EVERY - (time.time() - t0)))
