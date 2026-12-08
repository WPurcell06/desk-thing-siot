# /// script
# requires-python = ">=3.10"
# ///
"""Copy the result files the logbook cites from git-ignored postits/data/ into tracked postits/results/ (no photos,
no raw audio: the audio sessions are the device's 8-band spectrum), and write the end-to-end timing table.

    uv run postits/export_results.py [--pi user@host]
"""
import argparse
import csv
import datetime
import glob
import json
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
OUT = os.path.join(HERE, "results")
FILES = ["bench.csv", "bench.jsonl", "results.jsonl", "labels.jsonl", "fingers/trial.jsonl", "fingers/mic.jsonl",
         "fingers/tapmodel.json", "fingers/labels.jsonl"]


def e2e(pi):
    """Tap -> snap -> read for every tap-triggered still: tap time (Pi, mic event), snap time (Pi), read logged (Mac).
    The Pi has no RTC and runs 1-2 s ahead of the Mac, so snap -> read can be understated by that much."""
    raw = subprocess.run(["ssh", "-i", os.path.expanduser("~/.ssh/id_ed25519_bench"), "-o", "BatchMode=yes", pi,
                          "curl -s 'localhost:8765/api/cam/snaps?limit=500'"], capture_output=True, text=True, timeout=30).stdout
    snaps = json.loads(raw)["snaps"]
    taps = []
    with open(os.path.join(DATA, "fingers", "mic.jsonl")) as fh:
        for line in fh:
            if '"tap"' in line:
                o = json.loads(line)
                if o.get("type") == "tap":
                    taps.append(o)
    reads = {}
    with open(os.path.join(DATA, "results.jsonl")) as fh:
        for line in fh:
            r = json.loads(line)
            reads.setdefault(r["file"], r)
    rows = []
    for s in sorted(snaps, key=lambda s: s["t"]):
        if (s.get("meta") or {}).get("trigger") != "tap":
            continue
        tp = [t for t in taps if 0 < s["t"] - t["at"] < 15]
        r = reads.get(s["file"])
        read_at = datetime.datetime.fromisoformat(r["at"]).timestamp() if r else None
        rows.append({"snap": s["file"], "reader": r.get("model") if r else "",
                     "tap_to_snap_s": round(s["t"] - tp[-1]["at"], 2) if tp else "",
                     "snap_to_read_logged_s": round(read_at - s["t"], 2) if r else "",
                     "read_call_s": r.get("seconds") if r else "",
                     "tap_to_read_s": round(read_at - tp[-1]["at"], 2) if (r and tp) else ""})
    p = os.path.join(OUT, "e2e_timings.csv")
    with open(p, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    full = [r for r in rows if r["tap_to_read_s"] != ""]
    print("e2e: %d tap-triggered snaps, %d with tap and read" % (len(rows), len(full)))
    return full


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pi", default="pi@deskpi.local")
    a = ap.parse_args()
    os.makedirs(os.path.join(OUT, "fingers", "audio"), exist_ok=True)
    for f in FILES:
        if os.path.exists(os.path.join(DATA, f)):
            shutil.copy(os.path.join(DATA, f), os.path.join(OUT, f))
    for f in glob.glob(os.path.join(DATA, "fingers", "audio", "*.jsonl")):
        shutil.copy(f, os.path.join(OUT, "fingers", "audio"))
    with open(os.path.join(OUT, "fingers", "tap_decisions.jsonl"), "w") as out:   # one line per saved tap clip
        for d in sorted(glob.glob(os.path.join(DATA, "fingers", "taps", "*", "decision.json"))):
            o = json.load(open(d))
            o["clip"] = os.path.basename(os.path.dirname(d))
            o["frames"] = len(glob.glob(os.path.join(os.path.dirname(d), "*.jpg")))
            out.write(json.dumps(o) + "\n")
    for r in e2e(a.pi):
        print("  ", r)
    print("wrote", os.path.relpath(OUT))


if __name__ == "__main__":
    main()
