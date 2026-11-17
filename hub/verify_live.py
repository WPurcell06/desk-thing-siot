#!/usr/bin/env python3
"""Check the live hub: publish a short real-time simulated run to the broker, then count what MongoDB stored.

    python hub/verify_live.py --host nas.local --seconds 20 --env-file hub/deploy/.env.local
    (or export MQTT_USER, MQTT_PASSWORD, MONGO_USER and MONGO_PASSWORD in your own shell instead)

Passes if every published message is stored once (no gaps, no duplicates) and reports ingest latency
(ts_ingest minus ts_sensor, in ms). The messages carry a unique run_id so the check cannot count anything else.
Needs paho-mqtt and pymongo (pip install paho-mqtt pymongo). Secrets are read from the environment only.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envelope  # noqa: E402
import ingest  # noqa: E402
import simulator  # noqa: E402


def load_env_file(path):
    """Read KEY=VALUE lines (Docker .env style) into os.environ. Values are never printed."""
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            os.environ.setdefault(k, v)


def need(name):
    v = os.environ.get(name)
    if not v:
        sys.exit("set %s in your environment first (typed in your own shell, not in the repo)" % name)
    return v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="nas.local")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--mongo-port", type=int, default=27017)
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--env-file", help="file with MQTT_USER, MQTT_PASSWORD, MONGO_USER, MONGO_PASSWORD (git-ignored)")
    a = ap.parse_args()
    if a.env_file:
        load_env_file(a.env_file)
    import paho.mqtt.client as mqtt
    import pymongo
    user, pw = need("MQTT_USER"), need("MQTT_PASSWORD")
    muser, mpw = need("MONGO_USER"), need("MONGO_PASSWORD")

    run_id = "verify-%d" % int(time.time())
    client = pymongo.MongoClient(a.host, a.mongo_port, username=muser, password=mpw, authSource="admin", serverSelectionTimeoutMS=5000)
    try:
        client.admin.command("ping")
    except Exception as e:  # noqa: BLE001
        sys.exit("FAIL cannot reach MongoDB with those logins: %s" % e)
    print("MongoDB reachable and the login works")
    col = client["deskhub"]["samples"] if "samples" in client["deskhub"].list_collection_names() else None
    print("samples collection exists:", bool(col is not None), "(created by the ingest on first write if not)")

    c = mqtt.Client()
    c.username_pw_set(user, pw)
    connected = {"rc": None}
    c.on_connect = lambda cl, ud, fl, rc, *x: connected.update(rc=rc)
    c.connect(a.host, a.mqtt_port, keepalive=30)
    c.loop_start()
    for _ in range(50):
        if connected["rc"] is not None:
            break
        time.sleep(0.1)
    if connected["rc"] != 0:
        sys.exit("FAIL broker refused the connection (rc=%s): check MQTT_USER and MQTT_PASSWORD" % connected["rc"])
    print("broker accepted the login; publishing %.0f s of simulated sensors, run_id %s" % (a.seconds, run_id))

    sent, t0 = 0, None
    for env, _ in simulator.generate(seed=1, minutes=a.seconds / 60.0, start=time.time(), run_id=run_id):
        t0 = t0 or (env["ts_sensor"], time.time())
        wait = (env["ts_sensor"] - t0[0]) - (time.time() - t0[1])
        if wait > 0:
            time.sleep(wait)
        envelope.add_hop(env, "verify")
        c.publish("desk/%s/%s" % (env["source"], env["signal"]), envelope.dumps(env), qos=1).wait_for_publish()
        sent += 1
    c.loop_stop()

    print("published %d; waiting for the ingest to store them..." % sent)
    col = client["deskhub"]["samples"]
    n = 0
    for _ in range(40):
        n = col.count_documents({"meta.run_id": run_id})
        if n >= sent:
            break
        time.sleep(0.5)
    docs = list(col.find({"meta.run_id": run_id}, {"_id": 0}))
    for d in docs:
        d.pop("ts", None)
    chk = ingest.check_stream(sorted(docs, key=lambda d: (d["source"], d["seq"])))
    lat = ingest.latency_stats(docs)
    print("stored %d of %d published" % (len(docs), sent))
    for src, r in sorted(chk.items()):
        print("  %-6s n=%-4d gaps=%d dups=%d out_of_order=%d" % (src, r["n"], r["gaps"], r["dups"], r["out_of_order"]))
    if lat:
        print("  ingest latency ms: p50 %.1f  p95 %.1f  p99 %.1f" % (lat["p50_ms"], lat["p95_ms"], lat["p99_ms"]))
    ok = len(docs) == sent and all(r["gaps"] == 0 and r["dups"] == 0 for r in chk.values())
    print("PASS: every message stored once" if ok else "FAIL: stored count or sequence checks do not match")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
