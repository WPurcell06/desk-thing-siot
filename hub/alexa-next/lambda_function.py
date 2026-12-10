"""Alexa custom skill "Desk Thing": answers "what's next?" with the Hub's Now pick.

Separate from the lamp's Smart Home skill (hub/alexa/), which it does not touch.
Alexa -> this function (Alexa-hosted, Python) -> https://gsd.example.com/api (Cloudflare Access + Hub bearer token)
      -> GET /api/todos?view=today, /api/todos?view=upcoming, /api/forecast  (read-only)

The Now rule is the kiosk's (src/v2/views.ts rankedTodos): open tasks from Today plus anything due in the next 48 h,
Canvas deadlines left out, then: fits the forecast's longest likely block (block_length.hi_min) first, highest priority,
soonest due. If nothing is left it falls back to the next deadline. A task pinned on the kiosk is local to the kiosk,
so it is not seen here.

Secrets: the three values below are empty in git. The paste-ready copy with them filled in is
lambda_function.paste.py (git-ignored), made by make_paste.py.
No dependencies beyond the standard library, so the Alexa-hosted requirements.txt can stay as it is.
"""
import json
import logging
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Europe/London")
except Exception:  # no tz database in the runtime: London is on UTC until March
    TZ = timezone.utc

HUB_URL = "https://gsd.example.com"
# Secrets come from the Lambda's environment variables (or are filled in by make_paste.py).
HUB_TOKEN = os.environ.get("HUB_TOKEN", "")                  # Hub bearer token (scope hub)
CF_ACCESS_CLIENT_ID = os.environ.get("CF_ACCESS_CLIENT_ID", "")  # Cloudflare Access service token
CF_ACCESS_CLIENT_SECRET = os.environ.get("CF_ACCESS_CLIENT_SECRET", "")

TIMEOUT_S = 5             # Alexa waits about 8 s in all
USER_AGENT = "desk-thing-alexa/1.0"   # Cloudflare rejects Python-urllib's default agent (error 1010)
GROUP_ORDER = ["now", "today", "at_desk", "evening"]

log = logging.getLogger()
log.setLevel(logging.INFO)


# ------------------------------------------------------------------ Hub
def _get(path):
    req = urllib.request.Request(HUB_URL + path, headers={
        "Authorization": f"Bearer {HUB_TOKEN}", "Accept": "application/json", "User-Agent": USER_AGENT,
        "CF-Access-Client-Id": CF_ACCESS_CLIENT_ID, "CF-Access-Client-Secret": CF_ACCESS_CLIENT_SECRET})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch():
    with ThreadPoolExecutor(3) as ex:
        today, upcoming, forecast = ex.map(_get, ["/api/todos?view=today", "/api/todos?view=upcoming", "/api/forecast"])
    return today, upcoming, forecast


# ------------------------------------------------------------------ Now pick (same rule as the kiosk)
def _due_at(t):
    d = t.get("deadline")
    if not d:
        return float("inf")
    if len(d) <= 10:
        return datetime.fromisoformat(d + "T23:59").replace(tzinfo=TZ).timestamp()
    dt = datetime.fromisoformat(d.replace("Z", "+00:00"))
    return (dt if dt.tzinfo else dt.replace(tzinfo=TZ)).timestamp()


def _read_only(t):
    return (t.get("source_ref") or "").startswith("canvas:")


def today_todos(today):
    groups = sorted(today.get("groups") or [], key=lambda g: (GROUP_ORDER.index(g["key"]) if g.get("key") in GROUP_ORDER else 9))
    seen, out = set(), []
    for g in groups:
        for t in g.get("items") or []:
            if t.get("status") == "open" and t["id"] not in seen:
                seen.add(t["id"]); out.append(t)
    return out


def upcoming_todos(upcoming, exclude):
    seen, out = set(exclude), []
    for g in upcoming.get("groups") or []:
        for t in g.get("items") or []:
            if t.get("status") == "open" and t["id"] not in seen:
                seen.add(t["id"]); out.append(t)
    return out


def pick(today, upcoming, forecast, now_ts):
    """Returns (now_task or None, all open tasks with a deadline, soonest first)."""
    tt = today_todos(today)
    up = upcoming_todos(upcoming, {t["id"] for t in tt})
    hi = ((forecast or {}).get("block_length") or {}).get("hi_min") or float("inf")
    fits = lambda t: not t.get("estimate_min") or t["estimate_min"] <= hi
    soon = [t for t in up if _due_at(t) - now_ts < 48 * 3600]
    ranked = sorted((t for t in tt + soon if not _read_only(t)),
                    key=lambda t: (not fits(t), -(t.get("priority") or 0), _due_at(t)))
    deadlines = sorted((t for t in tt + up if t.get("deadline")), key=_due_at)
    return (ranked[0] if ranked else None), deadlines


# ------------------------------------------------------------------ speech
def _clock(t):
    """'at 4 pm' from a time in the deadline or in notes such as 'due Thu 10 Dec 16:00'; '' if there is none."""
    d = t.get("deadline") or ""
    m = re.search(r"T(\d{2}):(\d{2})", d) or re.search(r"\b(\d{1,2}):(\d{2})\b", t.get("notes") or "")
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2))
    if h == 23 and mi == 59:
        return ""
    if h == 12 and mi == 0:
        return " at midday"
    ampm = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f" at {h12} {ampm}" if mi == 0 else f" at {h12}:{mi:02d} {ampm}"


def due_phrase(t, today_d):
    d = date.fromisoformat((t.get("deadline") or "")[:10])
    days = (d - today_d).days
    when = ("was due " + ("yesterday" if days == -1 else f"on {d.strftime('%A')}")) if days < 0 else \
        "is due " + ("today" if days == 0 else "tomorrow" if days == 1 else
                     f"on {d.strftime('%A')}" if days < 7 else f"on {d.strftime('%A')} the {d.day}{_th(d.day)}")
    return when + _clock(t)


def _th(n):
    return "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _clean(title):
    return re.sub(r"[<>&]", " ", title or "").strip()


def answer(today, upcoming, forecast, now=None):
    now = now or datetime.now(TZ)
    task, deadlines = pick(today, upcoming, forecast, now.timestamp())
    today_d = now.date()
    if task:
        est = task.get("estimate_min")
        s = f"Next up: {_clean(task['title'])}" + (f", about {_minutes(est)}." if est else ".")
        if task.get("deadline"):
            dp = due_phrase(task, today_d)
            s += f" It's {dp[3:]}." if dp.startswith("is ") else f" It {dp}."
        other = next((t for t in deadlines if t["id"] != task["id"] and _due_at(t) - now.timestamp() < 48 * 3600), None)
        if other:
            s += f" {_clean(other['title'])} {due_phrase(other, today_d)}."
        return s
    if deadlines:
        dl = deadlines[0]
        return f"Nothing on your list right now. Next deadline: {_clean(dl['title'])}, which {due_phrase(dl, today_d)}."
    return "Nothing on your list right now."


def _minutes(m):
    m = int(m)
    if m < 60:
        return f"{m} minutes"
    h, r = divmod(m, 60)
    hs = "an hour" if h == 1 else f"{h} hours"
    return hs if r == 0 else f"{hs} and a half" if r == 30 else f"{hs} and {r} minutes"


# ------------------------------------------------------------------ Alexa
def _speak(text, end=True, reprompt=None):
    resp = {"outputSpeech": {"type": "PlainText", "text": text}, "shouldEndSession": end}
    if reprompt:
        resp["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
    return {"version": "1.0", "response": resp}


def whats_next():
    try:
        return _speak(answer(*fetch()))
    except Exception as e:  # network, Cloudflare, token
        log.error("Hub unreachable: %s %s", type(e).__name__, getattr(e, "code", ""))
        return _speak("Sorry, I couldn't reach the desk hub just now.")


def lambda_handler(event, context):
    req = event.get("request", {})
    kind, intent = req.get("type"), (req.get("intent") or {}).get("name")
    log.info("request %s %s", kind, intent or "")
    if kind == "LaunchRequest":
        return whats_next()                       # "Alexa, open desk planner" (and the routine) answers straight away
    if kind == "IntentRequest":
        if intent == "WhatsNextIntent":
            return whats_next()
        if intent == "AMAZON.HelpIntent":
            return _speak("Ask me what's next, and I'll tell you the task to do now.", end=False,
                          reprompt="What would you like?")
        if intent in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"):
            return _speak("Okay.")
        return _speak("I can tell you what's next. Just ask, what's next?")
    return {"version": "1.0", "response": {}}     # SessionEndedRequest
