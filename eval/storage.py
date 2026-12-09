#!/usr/bin/env python3
"""MongoDB size and growth for the scalability estimate (read-only).

    analysis/.venv/bin/python eval/storage.py

Documents per day per source (deskhub.samples, by ts, London days) for the last 10 days, collection storage stats,
and a bytes-per-document estimate, so growth per day and days-to-full can be estimated. Writes eval/storage.json.
"""
import json, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
HERE = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench")))
from pymongo import MongoClient
env = dict(l.strip().split("=", 1) for l in open(DATA_ROOT / "hub/deploy/.env.local") if "=" in l and not l.startswith("#"))
c = MongoClient("192.0.2.10", 27017, username=env["MONGO_USER"], password=env["MONGO_PASSWORD"], authSource="admin")
db = c.deskhub
tz = ZoneInfo("Europe/London")
today = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
days = []
for k in range(10, 0, -1):
    a = (today - timedelta(days=k)).astimezone(timezone.utc); b = (today - timedelta(days=k - 1)).astimezone(timezone.utc)
    rows = list(db.samples.aggregate([{"$match": {"ts": {"$gte": a, "$lt": b}}}, {"$group": {"_id": "$source", "n": {"$sum": 1}}}]))
    d = {r["_id"]: r["n"] for r in rows}; d["day"] = str((today - timedelta(days=k)).date()); d["total"] = sum(r["n"] for r in rows)
    days.append(d); print(d, flush=True)
cs = db.command("collStats", "system.buckets.samples")
st = db.command("dbStats")
first = db.samples.find_one(sort=[("ts", 1)])["ts"]
out = {"days": days, "db": {k: st[k] for k in ("dataSize", "storageSize", "indexSize", "objects")},
       "buckets": {k: cs.get(k) for k in ("count", "size", "storageSize", "totalIndexSize")},
       "first_ts": str(first), "samples_estimate": None}
full = [d["total"] for d in days if d["total"] > 0]
span_days = (datetime.now(timezone.utc) - first.replace(tzinfo=timezone.utc)).total_seconds() / 86400
out["span_days"] = round(span_days, 2)
out["storage_bytes_per_day"] = round(st["storageSize"] / span_days)
out["docs_per_day_median"] = sorted(full)[len(full) // 2] if full else None
(HERE / "storage.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps({k: v for k, v in out.items() if k != "days"}, indent=1, default=str))
