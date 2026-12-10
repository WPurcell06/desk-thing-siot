"""Shadow check: did the NAS watcher (dry run) decide every tap the same way as the Mac watcher?

    python3 eval/nas/compare_decisions.py [--since 21:40] [--nas /Volumes/docker/stacks/deskthing/postits-data]

Both save one folder per tap decision (<fingers>/taps/<YYYYmmdd-HHMMSS>-accepted|rejected/decision.json with "at").
Decisions are paired when their "at" times are within 1.5 s. Prints each pair and a verdict.
"""
import argparse
import glob
import json
import os
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
MAC = os.path.join(HERE, "..", "..", "postits", "data", "fingers", "taps")


def load(root, since):
    out = []
    for f in glob.glob(os.path.join(root, "*", "decision.json")):
        try:
            d = json.load(open(f))
        except (OSError, ValueError):
            continue
        if d.get("at", 0) >= since:
            out.append(d)
    return sorted(out, key=lambda d: d["at"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="HH:MM today (default: when the NAS watcher's first decision was saved)")
    ap.add_argument("--nas", default="/Volumes/docker/stacks/deskthing/postits-data")
    a = ap.parse_args()
    nas_root = os.path.join(a.nas, "fingers", "taps")
    if a.since:
        h, m = map(int, a.since.split(":"))
        since = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
    else:
        first = load(nas_root, 0)
        since = first[0]["at"] - 2 if first else time.time()
    mac, nas = load(MAC, since), load(nas_root, since)
    print("since %s: Mac %d decisions, NAS %d" % (time.strftime("%H:%M:%S", time.localtime(since)), len(mac), len(nas)))
    used, same, diff, only_mac = set(), 0, 0, 0
    for d in mac:
        j = min((k for k in range(len(nas)) if k not in used), key=lambda k: abs(nas[k]["at"] - d["at"]), default=None)
        t = time.strftime("%H:%M:%S", time.localtime(d["at"]))
        if j is None or abs(nas[j]["at"] - d["at"]) > 1.5:
            only_mac += 1
            print("  %s  Mac %-8s  NAS (none)      %s" % (t, d["result"], d.get("msg", "")[:70]))
            continue
        used.add(j)
        ok = d["result"] == nas[j]["result"]
        same += ok
        diff += not ok
        print("  %s  Mac %-8s  NAS %-8s %s %s" % (t, d["result"], nas[j]["result"], "  " if ok else "<>", nas[j].get("msg", "")[:60]))
    only_nas = [k for k in range(len(nas)) if k not in used]
    for k in only_nas:
        print("  %s  Mac (none)      NAS %-8s %s" % (time.strftime("%H:%M:%S", time.localtime(nas[k]["at"])), nas[k]["result"],
                                                    nas[k].get("msg", "")[:60]))
    print("same %d, different %d, Mac only %d, NAS only %d" % (same, diff, only_mac, len(only_nas)))
    print("VERDICT:", "match - ok to switch" if same and not diff and not only_mac and not only_nas else "check the lines above")


if __name__ == "__main__":
    main()
