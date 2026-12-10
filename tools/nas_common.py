"""Shared by forecast_live.py and desk_history.py so they run the same on the Mac or in the NAS container.

On the NAS (env MAC_SOURCE=mongo) the Mac activity comes from MongoDB (deskhub.samples, source "mac", which the Mac
logger already sends every ~5 s) instead of the Mac's own log files. Settings come from the environment:
MONGO_URL, HUB_URL, HUB_TOKEN_AGENT, HUB_TOKEN_HUB. On the Mac they fall back to hub/deploy/.env.local and
~/.config/gsd/tokens/. Nothing here writes to MongoDB.
"""
import os
import urllib.parse as up
from datetime import datetime, timezone

import pandas as pd

REPO = os.environ.get("DESK_REPO") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK_CATEGORIES = {"ai", "writing", "reading", "coding", "design_cad"}
_client = None


def mac_from_mongo():
    return os.environ.get("MAC_SOURCE") == "mongo"


def mongo_samples():
    global _client
    import pymongo
    if _client is None:
        url = os.environ.get("MONGO_URL")
        if not url:
            env = {}
            for line in open(os.path.join(REPO, "hub/deploy/.env.local")):
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    env[k] = v.strip().strip('"').strip("'")
            url = (f"mongodb://{up.quote_plus(env['MONGO_USER'])}:{up.quote_plus(env['MONGO_PASSWORD'])}"
                   "@nas.local:27017/?authSource=admin")
        _client = pymongo.MongoClient(url, serverSelectionTimeoutMS=8000)
    return _client.deskhub.samples


def token(name):
    v = os.environ.get("HUB_TOKEN_" + name.upper().replace("-", "_").replace("MAC_", ""))
    if v:
        return v.strip()
    with open(os.path.expanduser(f"~/.config/gsd/tokens/{name}")) as fh:
        return fh.read().strip()


def mac_minutes_mongo(since, until):
    """Per minute: n samples, the most common auto_state and category, and the share of samples with a person at
    the keyboard (unlocked, input in the last 60 s, a work app in front). Aggregated inside MongoDB."""
    a = datetime.fromtimestamp(since, timezone.utc).replace(tzinfo=None)
    b = datetime.fromtimestamp(until, timezone.utc).replace(tzinfo=None)
    active = {"$and": [{"$ne": ["$value.locked", True]}, {"$lt": [{"$ifNull": ["$value.idle_s", 999]}, 60]},
                       {"$in": ["$value.category", sorted(WORK_CATEGORIES)]}]}
    rows = list(mongo_samples().aggregate([
        {"$match": {"ts": {"$gte": a, "$lt": b}, "source": "mac", "signal": "activity"}},
        {"$group": {"_id": {"m": {"$dateTrunc": {"date": "$ts", "unit": "minute"}}, "s": "$value.auto_state",
                            "c": "$value.category"},
                    "n": {"$sum": 1}, "act": {"$sum": {"$cond": [active, 1, 0]}}}}]))
    if not rows:
        return pd.DataFrame(columns=["t", "n", "auto_state", "category", "act"])
    d = pd.DataFrame([{"t": int(r["_id"]["m"].replace(tzinfo=timezone.utc).timestamp()), "s": r["_id"].get("s"),
                       "c": r["_id"].get("c"), "n": r["n"], "act": r["act"]} for r in rows])
    tot = d.groupby("t").agg(n=("n", "sum"), act=("act", "sum"))
    st = d.groupby(["t", "s"]).n.sum().reset_index().sort_values(["t", "n"], ascending=[True, False]).drop_duplicates("t").set_index("t").s
    ca = d.dropna(subset=["c"]).groupby(["t", "c"]).n.sum().reset_index().sort_values(["t", "n"], ascending=[True, False]).drop_duplicates("t").set_index("t").c
    out = tot.assign(auto_state=st, category=ca).reset_index()
    out["act"] = out.act / out.n
    return out[["t", "n", "auto_state", "category", "act"]]
