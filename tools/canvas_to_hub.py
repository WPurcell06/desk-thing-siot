"""Put upcoming Canvas deadlines on the Hub as to-dos (source "api", source_ref "canvas:<hash>").
Desk Thing shows their title and date read-only, but you can tick them off. Re-running keeps what you ticked:
an item already on the Hub keeps its status (the CSV is a calendar export and carries no submission state).
    python3 tools/canvas_to_hub.py [--dry-run]     (reads $DESK_REPO/analysis/explore/cache/canvas_deadlines.csv)
"""
import csv, hashlib, json, os, sys, urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

REPO = os.environ.get("DESK_REPO", os.path.expanduser("~/dev/bench"))
HUB = os.environ.get("HUB_URL", "http://nas.local:8787").rstrip("/")
tok = open(os.path.expanduser("~/.config/gsd/tokens/mac-agent")).read().strip()
now = datetime.now(timezone.utc)
_r = urllib.request.Request(HUB + "/api/sync?since=0", headers={"Authorization": "Bearer " + open(os.path.expanduser("~/.config/gsd/tokens/hub")).read().strip()})
stored = {t["id"]: t for t in json.load(urllib.request.urlopen(_r, timeout=15))["todos"]}
for row in csv.DictReader(open(os.path.join(REPO, "analysis/explore/cache/canvas_deadlines.csv"))):
    due = datetime.fromisoformat(row["due_utc"].replace("Z", "+00:00"))
    if due < now:
        continue
    h = hashlib.sha1((row["course"] + row["title"] + row["due_utc"]).encode()).hexdigest()[:16]
    body = {"id": "canvas-" + h, "title": row["title"], "notes": f"{row['course']} · due {due.astimezone(ZoneInfo('Europe/London')):%a %d %b %H:%M}",
            "tags": [row["course"]], "deadline": due.astimezone(ZoneInfo("Europe/London")).date().isoformat(),
            "source": "api", "source_ref": "canvas:" + h, "priority": 3 if row.get("weight_note") == "major" else 2}
    if body["id"] in stored:        # keep what was ticked or re-prioritised in the app
        old = stored[body["id"]]
        body["status"] = old.get("status", "open")
        body["priority"] = old.get("priority", body["priority"])
    print(body["deadline"], body["title"])
    if "--dry-run" not in sys.argv:
        req = urllib.request.Request(HUB + "/api/todos", data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
        print("  ->", urllib.request.urlopen(req, timeout=15).status)
