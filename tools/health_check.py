#!/usr/bin/env python3
"""Daily health check of the data run: is every source arriving, where are the gaps, did the Pi reboot, is the Pi still throttled.

    .venv/bin/python tools/health_check.py --run-id week1 --env-file hub/deploy/.env.local            # print the report
    .venv/bin/python tools/health_check.py --run-id week1 --env-file hub/deploy/.env.local --write    # also save logbook/health/<date>.md
    .venv/bin/python tools/health_check.py --selftest

Reads MongoDB on the NAS (fast, covers every source) and asks the Pi for uptime, the throttle flags and recorder state over SSH.
Exit code 0 means healthy, 1 means something needs a look (a stale source, a long gap, the recorder down, a reboot in the window).
Times are UTC, the same as UK time in winter.
"""
import argparse
import datetime as dt
import os
import subprocess
import sys
import time

# source -> (largest gap in seconds that is normal, must it be present). Mac rows stop while the laptop sleeps, lamp rows only on change.
SOURCES = {"radar": (20, True), "light": (20, True), "health": (60, True), "mac": (60, False), "lamp": (None, False), "label": (None, False)}
THROTTLE_NOW = 0x7          # bits 0-2: under-voltage, frequency capped, throttled right now
THROTTLE_EVER = 0x70000     # bits 16-18: has occurred since boot


def gaps(times, limit):
    """Gaps longer than limit seconds in a sorted list of datetimes, as (start, end, seconds)."""
    out = []
    for a, b in zip(times, times[1:]):
        s = (b - a).total_seconds()
        if s > limit:
            out.append((a, b, s))
    return out


def decode_throttled(value):
    now = [n for bit, n in ((0, "under-voltage"), (1, "frequency capped"), (2, "throttled")) if value & (1 << bit)]
    ever = [n for bit, n in ((16, "under-voltage"), (17, "frequency capped"), (18, "throttled")) if value & (1 << bit)]
    return now, ever


def load_env(path):
    env = {}
    for line in open(path):
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.strip().split("=", 1)
            env[k] = v.strip("\"'")
    return env


def pi_status(host, key):
    cmd = ["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host,
           "uptime -s; vcgencmd get_throttled; systemctl --user is-active desk-recorder; df -h / | tail -1"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip().splitlines()
        return {"boot": out[0], "throttled": int(out[1].split("=")[1], 16), "recorder": out[2], "disk": out[3]}
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def report(db_rows, pi, window_h, now):
    """db_rows: {source: sorted list of datetimes}. Returns (markdown, problems)."""
    problems, lines = [], []
    lines.append("# Data run health, %s UTC" % now.strftime("%Y-%m-%d %H:%M"))
    lines.append("")
    lines.append("Window: last %d hours.  Gaps are counted when longer than the limit shown." % window_h)
    lines.append("")
    lines.append("| Source | Rows | Last row | Gaps over limit | Time lost |")
    lines.append("|---|---|---|---|---|")
    detail = []
    for src, (limit, required) in SOURCES.items():
        t = db_rows.get(src, [])
        if not t:
            lines.append("| %s | 0 | none | | |" % src)
            if required:
                problems.append("%s has no rows in the window" % src)
            continue
        age = max(0.0, (now - t[-1]).total_seconds())   # the Pi's clock can run a second or two ahead of this Mac's
        g = gaps(t, limit) if limit else []
        lost = sum(x[2] for x in g)
        lines.append("| %s | %d | %s ago | %d | %.0f min |" % (src, len(t), ("%.0f s" % age) if age < 120 else ("%.0f min" % (age / 60)), len(g), lost / 60))
        if required and age > 120:
            problems.append("%s last row is %.0f min old" % (src, age / 60))
        if required and lost > 0.02 * window_h * 3600:
            problems.append("%s lost %.0f min (over 2%% of the window)" % (src, lost / 60))
        for a, b, s in g[:10]:
            detail.append("- %s: %s to %s (%.0f s)" % (src, a.strftime("%d %H:%M:%S"), b.strftime("%H:%M:%S"), s))
    if detail:
        lines += ["", "Gaps (first 10 per source):", ""] + detail
    lines += ["", "## Pi", ""]
    if pi is None:
        lines.append("Pi unreachable over SSH.")
        problems.append("Pi unreachable over SSH")
    else:
        now_f, ever_f = decode_throttled(pi["throttled"])
        lines.append("- Up since %s UTC" % pi["boot"])
        lines.append("- Recorder service: %s" % pi["recorder"])
        lines.append("- Throttle flags 0x%x. Now: %s. Since boot: %s." % (pi["throttled"], ", ".join(now_f) or "none", ", ".join(ever_f) or "none"))
        lines.append("- Disk: %s" % pi["disk"])
        try:
            boot = dt.datetime.strptime(pi["boot"], "%Y-%m-%d %H:%M:%S")
            if (now - boot).total_seconds() < window_h * 3600:
                problems.append("Pi rebooted in the window (at %s)" % pi["boot"])
        except ValueError:
            pass
        if pi["recorder"] != "active":
            problems.append("recorder service is %s" % pi["recorder"])
        if now_f:
            lines.append("- Note: throttled right now (accepted, logged for the report)")
    lines += ["", "## Verdict", ""]
    lines += ["- " + p for p in problems] if problems else ["Healthy."]
    return "\n".join(lines) + "\n", problems


def new_problems(problems, state_path):
    """Problems not already reported on the previous run, so a persistent fault pings once, not every half hour.
    Saves the current set; when everything is healthy the saved set is cleared, so a later fault pings again."""
    import json
    try:
        old = set(json.load(open(state_path)))
    except (OSError, ValueError):
        old = set()
    try:
        os.makedirs(os.path.dirname(state_path) or ".", exist_ok=True)
        json.dump(sorted(problems), open(state_path, "w"))
    except OSError:
        pass
    return [p for p in problems if p not in old]


def notify(title, text):
    """macOS notification through osascript (no extra software). Quotes are stripped so the text cannot break the script."""
    clean = lambda s: s.replace('"', "'").replace("\\", "")[:240]
    subprocess.run(["osascript", "-e", 'display notification "%s" with title "%s"' % (clean(text), clean(title))], timeout=10, check=False)


def selftest():
    ok = True

    def check(name, got, want):
        nonlocal ok
        good = got == want
        ok &= good
        print("%s %s" % ("PASS" if good else "FAIL", name), "" if good else "(got %r, want %r)" % (got, want))
    t0 = dt.datetime(2026, 11, 17, 0, 0, 0)
    ts = [t0 + dt.timedelta(seconds=s) for s in (0, 1, 2, 50, 51)]
    check("one gap found", [g[2] for g in gaps(ts, 20)], [48.0])
    check("no gap under limit", gaps(ts, 60), [])
    check("throttle decode", decode_throttled(0x50005), (["under-voltage", "throttled"], ["under-voltage", "throttled"]))
    check("throttle clear", decode_throttled(0), ([], []))
    now = t0 + dt.timedelta(hours=1)
    rows = {"radar": [now - dt.timedelta(seconds=s) for s in (5, 4, 3, 2, 1)], "light": [], "health": [now - dt.timedelta(seconds=5)]}
    md, probs = report(rows, {"boot": "2026-11-16 00:00:00", "throttled": 0, "recorder": "active", "disk": "x"}, 24, now)
    check("missing light reported", any("light has no rows" in p for p in probs), True)
    check("healthy radar not flagged", any(p.startswith("radar") for p in probs), False)
    md2, probs2 = report({k: [now - dt.timedelta(seconds=1)] for k in ("radar", "light", "health")}, {"boot": "2026-11-16 00:00:00", "throttled": 0, "recorder": "active", "disk": "x"}, 24, now)
    check("healthy run has no problems", probs2, [])
    import tempfile
    path = os.path.join(tempfile.mkdtemp(), "state.json")
    check("first fault is new", new_problems(["radar silent"], path), ["radar silent"])
    check("same fault is not repeated", new_problems(["radar silent"], path), [])
    check("a second fault is new", new_problems(["radar silent", "pi down"], path), ["pi down"])
    new_problems([], path)
    check("fault pings again after recovery", new_problems(["radar silent"], path), ["radar silent"])
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", default="week1")
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--host", default="nas.local")
    ap.add_argument("--env-file", default="hub/deploy/.env.local")
    ap.add_argument("--pi", default=os.environ.get("BENCH_HOST", "pi@deskpi.local"))
    ap.add_argument("--key", default=os.path.expanduser("~/.ssh/id_ed25519_bench"))
    ap.add_argument("--write", action="store_true", help="also save logbook/health/<date>.md")
    ap.add_argument("--notify", action="store_true", help="quiet unless a NEW fault appears, then a macOS notification (use with --hours 1)")
    ap.add_argument("--state", default=os.path.join("logs", "health_notify_state.json"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    import pymongo
    env = load_env(a.env_file)
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    since = now - dt.timedelta(hours=a.hours)
    rows = {}
    try:
        col = pymongo.MongoClient(a.host, 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"], authSource="admin",
                                  serverSelectionTimeoutMS=8000).deskhub.samples
        for src in SOURCES:
            rows[src] = [x["ts"] for x in col.find({"source": src, "ts": {"$gte": since}}, {"ts": 1}).sort("ts", 1)]
    except Exception as e:  # noqa: BLE001
        print("MongoDB query failed: %s" % e)
        rows = {}
    md, problems = report(rows, pi_status(a.pi, a.key), a.hours, now)
    if not rows:
        problems.append("MongoDB unreachable")
        md += "- MongoDB unreachable\n"
    if a.notify:
        fresh = new_problems(problems, a.state)
        if fresh:
            notify("Desk Hub data run", "; ".join(fresh))
        print("%s: %d problem(s), %d new" % (now.strftime("%H:%M"), len(problems), len(fresh)))
        sys.exit(1 if problems else 0)
    print(md)
    if a.write:
        os.makedirs("logbook/health", exist_ok=True)
        path = os.path.join("logbook", "health", "%s.md" % now.strftime("%Y-%m-%d"))
        with open(path, "w") as fh:
            fh.write(md)
        print("saved %s" % path)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
