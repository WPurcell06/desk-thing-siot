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

GSD push mode (the to-do app's calendar feed, separate from the coursework data):

    .venv/bin/python tools/calendar_snapshot.py --gsd-url http://nas.local:8787 --env-file hub/deploy/.env.local          # push once
    .venv/bin/python tools/calendar_snapshot.py --gsd-url http://nas.local:8787 --env-file hub/deploy/.env.local --loop 300

Sends titled events (event_id, calendar, title, start, end, all_day, location, attendees count) with
PUT <url>/api/calendar/events, body {"window_start", "window_end", "events": [...]}, which replaces that window on the server.
The bearer token comes from GSD_AGENT_TOKEN (an `agent` scope token from `gsd-token create --name mac-calendar --scope agent`),
set in the environment or as a GSD_AGENT_TOKEN=... line in the --env-file (hub/deploy/.env.local is git-ignored).
In this mode nothing is written to data/raw/ and nothing is published over MQTT: titles go only to the GSD API.
event_id is EventKit's eventIdentifier (calendarItemExternalIdentifier when that is empty); occurrences of a repeating event
share that identifier, so for them the occurrence start is appended ("<id>@<start UTC>") to keep ids unique.
--loop SECONDS pushes every SECONDS until stopped; a failed push (server down, timeout, 4xx/5xx) is logged and retried on the
next loop, never fatal. Without --loop it pushes once and exits 0 on success, 1 on failure.

Installing the launch agent (template tools/launchd/uk.wpurcell.gsd.calendar.plist, not installed by anything in the repo):
  1. Add GSD_AGENT_TOKEN=<token> to hub/deploy/.env.local and check one push by hand with the first command above.
  2. cp tools/launchd/uk.wpurcell.gsd.calendar.plist ~/Library/LaunchAgents/
     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/uk.wpurcell.gsd.calendar.plist
  3. Calendar access: under launchd the venv python (really ~/.local/share/uv/python/cpython-3.13.*/bin/python3.13) asks for
     access itself, not Terminal, so a separate prompt ("python3.13 would like full access to your calendars") appears on the
     first run: click Allow. If logs/gsd-calendar.out shows "Calendar access was not granted" and no prompt appeared, turn
     python3.13 on in System Settings, Privacy and Security, Calendars, then `launchctl kickstart -k gui/$(id -u)/uk.wpurcell.gsd.calendar`.
     A new Python version (uv upgrade, new venv) is a new binary and needs approving again.
  Stop it with: launchctl bootout gui/$(id -u)/uk.wpurcell.gsd.calendar
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timezone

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
    """Read events through EventKit. Triggers the macOS Calendar permission prompt on first use.
    Each raw event also carries EventKit's identifiers and location; build_events() drops them, only the GSD payload uses them."""
    import objc
    with objc.autorelease_pool():          # --loop calls this repeatedly; release the Objective-C objects each time
        return _fetch_raw_events(days_back, days_ahead, wait)


def _fetch_raw_events(days_back, days_ahead, wait):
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
                    "all_day": bool(ev.isAllDay()), "attendees": len(ev.attendees() or []),
                    "event_id": str(ev.eventIdentifier() or ""), "external_id": str(ev.calendarItemExternalIdentifier() or ""),
                    "recurring": bool(ev.hasRecurrenceRules()), "location": str(ev.location() or "")})
    return raw, (start, end)


# ---------- GSD push mode ----------

def iso(ts):
    """Unix seconds to ISO 8601 with the Mac's local offset, as the GSD API expects."""
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def gsd_event_id(e):
    base = e.get("event_id") or e.get("external_id") or ""
    if not base:       # no identifier at all (rare): a stable stand-in from calendar, title and start
        base = "nokey-" + hashlib.sha256(("%s|%s|%s" % (e.get("calendar"), e.get("title"), e["start"])).encode()).hexdigest()[:16]
    if e.get("recurring"):
        base += "@" + datetime.fromtimestamp(e["start"], timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return base


def gsd_payload(raw_events, window):
    """Body for PUT /api/calendar/events. Titles are kept: this goes only to the GSD API, never to data/raw or MQTT."""
    events = []
    for e in sorted(raw_events, key=lambda x: x["start"]):
        events.append({"event_id": gsd_event_id(e), "calendar": e.get("calendar") or "", "title": e.get("title") or "",
                       "start": iso(e["start"]), "end": iso(e["end"]), "all_day": bool(e["all_day"]),
                       "location": e.get("location") or None, "attendees": int(e.get("attendees") or 0)})
    return {"window_start": iso(window[0]), "window_end": iso(window[1]), "events": events}


def gsd_endpoint(url):
    url = url.rstrip("/")
    if url.endswith("/api"):
        url = url[:-4]
    return url + "/api/calendar/events"


def put_events(url, token, payload, timeout=15):
    """PUT the payload. Returns (ok, message); never raises for network or HTTP errors."""
    body = json.dumps(payload).encode()
    req = urllib.request.Request(gsd_endpoint(url), data=body, method="PUT", headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "application/json",
        "X-Op-Id": str(uuid.uuid4()), "User-Agent": "gsd-calendar-push/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, "HTTP %d" % r.status
    except urllib.error.HTTPError as err:
        detail = ""
        try:
            detail = json.loads(err.read() or b"{}").get("error", {}).get("message", "")
        except (ValueError, AttributeError, OSError):
            pass
        hint = {401: "bad or missing token", 403: "token lacks the agent scope", 422: "server rejected the body",
                429: "rate limited, retry after %ss" % err.headers.get("Retry-After", "?")}.get(err.code, "")
        return False, "HTTP %d %s%s" % (err.code, hint, (": " + detail) if detail else "")
    except urllib.error.URLError as err:
        return False, "cannot reach %s (%s)" % (url, err.reason)
    except (TimeoutError, OSError) as err:
        return False, "network error talking to %s (%s)" % (url, err)


def log(msg):
    print("%s %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def gsd_push_once(fetch, put, logf=log):
    """One push. fetch() -> (raw_events, window); put(payload) -> (ok, message). Logs counts only, never titles."""
    try:
        raw, window = fetch()
        payload = gsd_payload(raw, window)
    except Exception as err:  # EventKit permission, pyobjc errors: log and let the loop try again
        logf("calendar read failed: %s: %s" % (type(err).__name__, err))
        return False
    ok, msg = put(payload)
    logf("%s %d events (%s to %s): %s" % ("pushed" if ok else "push FAILED,", len(payload["events"]),
                                          payload["window_start"][:10], payload["window_end"][:10], msg))
    return ok


def gsd_loop(fetch, put, interval, iterations=None, sleep=time.sleep, logf=log):
    """Push every `interval` seconds. A failure never ends the loop; the next pass is the retry. iterations=None runs forever."""
    n = 0
    while iterations is None or n < iterations:
        gsd_push_once(fetch, put, logf)
        n += 1
        if iterations is None or n < iterations:
            sleep(interval)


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
    ok &= selftest_gsd(check)
    sys.exit(0 if ok else 1)


def selftest_gsd(check):
    """GSD push mode against a throwaway HTTP server on 127.0.0.1. Standard library only, no EventKit."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    t0 = 1764061200.0      # 2025-11-25 09:00 UTC
    raw = [{"title": "Design review", "calendar": "Work", "start": t0 + 3600, "end": t0 + 7200, "all_day": False, "attendees": 4,
            "event_id": "EK-1", "external_id": "ext-1", "recurring": False, "location": "Room 4"},
           {"title": "Weekly 1:1", "calendar": "Work", "start": t0, "end": t0 + 1800, "all_day": False, "attendees": 2,
            "event_id": "EK-2", "external_id": "ext-2", "recurring": True, "location": ""},
           {"title": "Holiday", "calendar": "Home", "start": t0 - 32400, "end": t0 + 54000, "all_day": True, "attendees": 0,
            "event_id": "", "external_id": "ext-3", "recurring": False, "location": ""}]
    window = (t0 - 86400, t0 + 86400 * 14)
    p = gsd_payload(raw, window)
    ev = p["events"]
    check("gsd: body has window and events", sorted(p), ["events", "window_end", "window_start"])
    check("gsd: titles kept and sorted", [e["title"] for e in ev], ["Holiday", "Weekly 1:1", "Design review"])
    check("gsd: contract fields only", sorted(ev[0]), ["all_day", "attendees", "calendar", "end", "event_id", "location", "start", "title"])
    check("gsd: one-off event keeps its EventKit id", ev[2]["event_id"], "EK-1")
    check("gsd: repeating occurrence id gets its start", ev[1]["event_id"], "EK-2@20251125T090000Z")
    check("gsd: external id when eventIdentifier is empty", ev[0]["event_id"], "ext-3")
    check("gsd: location, attendees, all_day", (ev[2]["location"], ev[2]["attendees"], ev[0]["all_day"], ev[1]["location"]), ("Room 4", 4, True, None))
    check("gsd: times are ISO with offset", datetime.fromisoformat(ev[2]["start"]).timestamp() == t0 + 3600 and ev[2]["start"][-6] in "+-", True)
    check("gsd: endpoint from base url", (gsd_endpoint("http://nas:8787/"), gsd_endpoint("http://nas:8787/api")),
          ("http://nas:8787/api/calendar/events",) * 2)

    # the hashed raw/MQTT path must still carry no titles, locations or EventKit ids even though the raw fetch now has them
    salt = "s"
    hashed = build_events(raw, salt)
    blob = envelope.dumps(snapshot_envelope(hashed, 0, "week1", window))
    leaks = [w for w in ("Design review", "Weekly 1:1", "Holiday", "Room 4", "EK-1", "ext-1", "event_id", "location", "recurring") if w in blob]
    check("raw/MQTT: no titles, locations or ids", leaks, [])
    check("raw/MQTT: title hash still there", all("title_hash" in e and "title" not in e for e in hashed), True)

    # real HTTP: first PUT gets a 500, the loop logs it, sleeps, and the second pass succeeds
    seen, replies = [], [500, 200]

    class H(BaseHTTPRequestHandler):
        def do_PUT(self):
            n = int(self.headers.get("Content-Length") or 0)
            seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "op": self.headers.get("X-Op-Id"),
                         "body": json.loads(self.rfile.read(n))})
            code = replies.pop(0) if replies else 200
            out = json.dumps({"error": {"code": "boom", "message": "test failure"}} if code >= 400 else {"ok": True}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    logs, sleeps = [], []
    gsd_loop(lambda: (raw, window), lambda body: put_events(url, "tok123", body, timeout=5), 300,
             iterations=2, sleep=sleeps.append, logf=logs.append)
    srv.shutdown()
    check("http: two PUTs to /api/calendar/events", [s["path"] for s in seen], ["/api/calendar/events"] * 2)
    check("http: bearer token sent", seen[0]["auth"] if seen else None, "Bearer tok123")
    check("http: each PUT has its own X-Op-Id", len(seen) == 2 and seen[0]["op"] != seen[1]["op"] and bool(seen[0]["op"]), True)
    check("http: body has titles and ids", seen[0]["body"]["events"][2]["title"] == "Design review" and seen[0]["body"]["events"][2]["event_id"] == "EK-1" if seen else False, True)
    check("loop: failed PUT logged with the server message", bool(logs) and "FAILED" in logs[0] and "500" in logs[0] and "test failure" in logs[0], True)
    check("loop: slept once, then retried and succeeded", (sleeps, bool(logs[1:]) and logs[1].startswith("pushed 3 events")), ([300], True))
    check("loop: logs never contain titles", any("Design review" in m for m in logs), False)

    # unreachable server and a crashing calendar read: logged, loop carries on, nothing raised
    dead = HTTPServer(("127.0.0.1", 0), H)
    dead_url = "http://127.0.0.1:%d" % dead.server_address[1]
    dead.server_close()
    good, msg = put_events(dead_url, "tok", p, timeout=2)
    check("http: unreachable server is an error, not a crash", (good, msg.startswith("cannot reach")), (False, True))
    logs2 = []

    def broken():
        raise PermissionError("Calendar access was not granted")
    gsd_loop(broken, lambda b: (True, "unused"), 1, iterations=2, sleep=lambda s: None, logf=logs2.append)
    check("loop: calendar read error logged twice, no crash", [m.startswith("calendar read failed") for m in logs2], [True, True])
    return True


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
    ap.add_argument("--gsd-url", default="", help="GSD API base, for example http://nas.local:8787. Sends titled events there "
                    "with token GSD_AGENT_TOKEN, and writes nothing to data/raw and nothing to MQTT")
    ap.add_argument("--loop", type=float, default=0, metavar="SECONDS", help="with --gsd-url: push every SECONDS until stopped")
    ap.add_argument("--timeout", type=float, default=15, help="HTTP timeout in seconds for --gsd-url (default 15)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    if a.loop and not a.gsd_url:
        ap.error("--loop only works with --gsd-url (the coursework snapshot runs once)")
    if a.gsd_url:
        if a.keep_titles or a.mqtt_host:
            ap.error("--gsd-url cannot be combined with --keep-titles or --mqtt-host: GSD mode keeps titles off disk and off MQTT")
        if a.env_file:
            import publisher
            publisher.load_env_file(a.env_file)
        token = os.environ.get("GSD_AGENT_TOKEN", "").strip()
        if not token:
            ap.error("GSD_AGENT_TOKEN is not set (put GSD_AGENT_TOKEN=... in the --env-file or the environment)")
        fetch = lambda: fetch_raw_events(a.days_back, a.days_ahead)  # noqa: E731
        put = lambda body: put_events(a.gsd_url, token, body, a.timeout)  # noqa: E731
        if a.loop:
            log("pushing calendar to %s every %gs" % (gsd_endpoint(a.gsd_url), a.loop))
            try:
                gsd_loop(fetch, put, max(a.loop, 10))
            except KeyboardInterrupt:
                pass
            return
        sys.exit(0 if gsd_push_once(fetch, put) else 1)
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
