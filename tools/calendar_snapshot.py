#!/usr/bin/env python3
"""Snapshot the Mac's Calendar (Fantastical, Canvas feeds and anything else synced into Calendar) for the deadline-pressure series.

    .venv/bin/python tools/calendar_snapshot.py --run-id week1                       # one snapshot now
    .venv/bin/python tools/calendar_snapshot.py --run-id week1 --mqtt-host nas.local --env-file hub/deploy/.env.local
    .venv/bin/python tools/calendar_snapshot.py --selftest

Privacy by design: for each event it keeps ONLY the start and end times, the calendar's name, whether it is all day, how many people
are invited, a coarse kind (deadline, class, meeting, all_day, other) and a salted hash of the title so changes can be tracked.
No titles, notes, locations or attendee names are stored unless you pass --keep-titles. The salt stays in data/raw/calendar/.salt
(git-ignored), so the hashes cannot be reversed from the repository.

The first run makes macOS ask for Calendar access (a system prompt you approve once). Past events stay readable, so a snapshot
taken later still shows what was on the calendar earlier in the week; only events added or deleted during the week are missed,
which is why several snapshots are worth taking.

Python: needs pyobjc-framework-EventKit (installed in .venv). The selftest and classifier use only the standard library.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hub"))
import envelope  # noqa: E402

DEADLINE_CAL = re.compile(r"canvas|deadline|assignment|coursework", re.I)
DEADLINE_TITLE = re.compile(r"\b(due|deadline|submission|submit|hand[- ]?in|closes?)\b", re.I)
CLASS_TITLE = re.compile(r"\b(lecture|tutorial|lab|seminar|class|workshop|exam)\b", re.I)
MEETING_TITLE = re.compile(r"\b(meeting|call|zoom|teams|1:1|catch[- ]?up|interview|standup|sync)\b", re.I)


def classify(title, calendar, attendees, all_day):
    """Coarse kind from the title and calendar name, decided before the title is discarded."""
    if DEADLINE_CAL.search(calendar or "") or DEADLINE_TITLE.search(title or ""):
        return "deadline"
    if CLASS_TITLE.search(title or ""):
        return "class"
    if attendees > 0 or MEETING_TITLE.search(title or ""):
        return "meeting"
    if all_day:
        return "all_day"
    return "other"


def get_salt(folder):
    path = os.path.join(os.path.dirname(folder), ".salt")
    if os.path.exists(path):
        return open(path).read().strip()
    salt = os.urandom(16).hex()
    with open(path, "w") as fh:
        fh.write(salt)
    os.chmod(path, 0o600)
    return salt


def build_events(raw_events, salt, keep_titles=False, coursework=None):
    """coursework: list of lowercase substrings of the calendar names that hold coursework (for example ["imperial", "canvas"]).
    When given, deadlines on other calendars become "other_deadline" and other calendars' names are replaced by a salted hash."""
    out = []
    for e in sorted(raw_events, key=lambda x: x["start"]):
        title = e.get("title") or ""
        cal = e.get("calendar") or ""
        kind = classify(title, cal, int(e.get("attendees") or 0), bool(e["all_day"]))
        if coursework:
            mine = any(sub in cal.lower() for sub in coursework)
            if kind == "deadline" and not mine:
                kind = "other_deadline"
            if not mine:
                cal = "other-" + hashlib.sha256((salt + cal).encode()).hexdigest()[:6]
        item = {"start": e["start"], "end": e["end"], "all_day": bool(e["all_day"]), "calendar": cal,
                "attendees": int(e.get("attendees") or 0), "kind": kind,
                "title_hash": hashlib.sha256((salt + title).encode()).hexdigest()[:12]}
        if keep_titles:
            item["title"] = title
        out.append(item)
    return out


def snapshot_envelope(events, seq, run_id, window):
    value = {"window_start": window[0], "window_end": window[1], "n_events": len(events), "events": events}
    env = envelope.make("calendar", "snapshot", time.time(), seq, value, {"run_id": run_id, "node": "mac-calendar"})
    return envelope.add_hop(env, "mac-calendar")


def fetch_raw_events(days_back, days_ahead, wait=120):
    """Read events through EventKit. Triggers the macOS Calendar permission prompt on first use."""
    import threading
    import EventKit
    from Foundation import NSDate
    store = EventKit.EKEventStore.alloc().init()
    done, result = threading.Event(), {}

    def cb(granted, error):
        result["ok"], result["err"] = bool(granted), error
        done.set()
    if hasattr(store, "requestFullAccessToEventsWithCompletion_"):
        store.requestFullAccessToEventsWithCompletion_(cb)
    else:
        store.requestAccessToEntityType_completion_(EventKit.EKEntityTypeEvent, cb)
    if not done.wait(wait) or not result.get("ok"):
        raise PermissionError("Calendar access was not granted (%s). Allow it for your terminal in System Settings, Privacy and Security, Calendars." % (result.get("err") or "no answer"))
    now = time.time()
    start, end = now - days_back * 86400, now + days_ahead * 86400
    cals = store.calendarsForEntityType_(EventKit.EKEntityTypeEvent)
    pred = store.predicateForEventsWithStartDate_endDate_calendars_(NSDate.dateWithTimeIntervalSince1970_(start), NSDate.dateWithTimeIntervalSince1970_(end), cals)
    raw = []
    for ev in store.eventsMatchingPredicate_(pred) or []:
        raw.append({"title": str(ev.title() or ""), "calendar": str(ev.calendar().title() or ""),
                    "start": float(ev.startDate().timeIntervalSince1970()), "end": float(ev.endDate().timeIntervalSince1970()),
                    "all_day": bool(ev.isAllDay()), "attendees": len(ev.attendees() or [])})
    return raw, (start, end)


def last_seq(folder):
    best = -1
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".jsonl"))
    except OSError:
        return -1
    for name in names:
        with open(os.path.join(folder, name)) as fh:
            for line in fh:
                try:
                    best = max(best, json.loads(line)["seq"])
                except (ValueError, KeyError, TypeError):
                    pass
    return best


def selftest():
    ok = True
    def check(name, got, want):
        nonlocal ok
        good = got == want
        ok &= good
        print("%s %s" % ("PASS" if good else "FAIL", name), "" if good else "(got %r, want %r)" % (got, want))
    check("canvas calendar is a deadline", classify("Report", "Canvas", 0, False), "deadline")
    check("due in title is a deadline", classify("Essay due", "Home", 0, False), "deadline")
    check("lecture is a class", classify("DESE71003 Lecture 6", "Imperial", 0, False), "class")
    check("attendees make a meeting", classify("Chat", "Work", 3, False), "meeting")
    check("zoom is a meeting", classify("Zoom with Anna", "Home", 0, False), "meeting")
    check("all day holiday", classify("Bank holiday", "Holidays", 0, True), "all_day")
    check("plain event", classify("Gym", "Home", 0, False), "other")
    evs = build_events([{"title": "Secret", "calendar": "Home", "start": 2.0, "end": 3.0, "all_day": False, "attendees": 0},
                        {"title": "Earlier", "calendar": "Home", "start": 1.0, "end": 2.0, "all_day": False, "attendees": 0}], "salt")
    check("sorted by start", [e["start"] for e in evs], [1.0, 2.0])
    check("titles dropped", any("title" in e for e in evs), False)
    check("hash is stable and salted", evs[1]["title_hash"] == hashlib.sha256(b"saltSecret").hexdigest()[:12], True)
    env = snapshot_envelope(evs, 0, "week1", (0, 10))
    check("envelope valid", envelope.validate(env), [])
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", default="week1")
    ap.add_argument("--days-back", type=float, default=14)
    ap.add_argument("--days-ahead", type=float, default=60)
    ap.add_argument("--keep-titles", action="store_true", help="also store event titles (default: no)")
    ap.add_argument("--coursework", default="", help="comma-separated calendar name parts that hold coursework, for example Imperial,Canvas. "
                    "Other calendars' deadlines are typed other_deadline and their names are hashed")
    ap.add_argument("--out-dir", default=os.path.join("data", "raw", "calendar"))
    ap.add_argument("--mqtt-host", default="")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--env-file")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    folder = os.path.join(a.out_dir, a.run_id)
    os.makedirs(folder, exist_ok=True)
    raw, window = fetch_raw_events(a.days_back, a.days_ahead)
    coursework = [x.strip().lower() for x in a.coursework.split(",") if x.strip()] or None
    events = build_events(raw, get_salt(folder), a.keep_titles, coursework)
    env = snapshot_envelope(events, last_seq(folder) + 1, a.run_id, window)
    path = os.path.join(folder, datetime.now().strftime("calendar-%Y%m%d-%H%M.jsonl"))
    with open(path, "w") as fh:
        fh.write(envelope.dumps(env) + "\n")
    kinds = {}
    for e in events:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    now = time.time()
    upcoming = [e for e in events if e["kind"] == "deadline" and now <= e["start"] <= now + 14 * 86400]
    print("saved %d events (%s) to %s" % (len(events), ", ".join("%s %d" % kv for kv in sorted(kinds.items())), path))
    print("deadlines in the next 14 days: %d%s" % (len(upcoming), "".join("\n  " + datetime.fromtimestamp(e["start"]).strftime("%a %d %b %H:%M") + "  (" + e["calendar"] + ")" for e in upcoming[:8])))
    if a.mqtt_host:
        import publisher
        if a.env_file:
            publisher.load_env_file(a.env_file)
        pub = publisher.Publisher(a.mqtt_host, a.mqtt_port, "deskhub-calendar-" + a.run_id, log=lambda m: print(m))
        time.sleep(2)
        pub.publish(env)
        time.sleep(2)
        pub.close()
        print("published the snapshot to %s" % a.mqtt_host)


if __name__ == "__main__":
    main()
