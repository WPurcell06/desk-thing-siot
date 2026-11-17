#!/usr/bin/env python3
"""Hub ingest: take envelopes, validate them, stamp ts_ingest and a hop, and store them.

Three ways in and out, same checks everywhere:

    python3 hub/ingest.py --file run.jsonl --sink-file stored.jsonl         # replay a file (tests, and raw files from the Pi)
    python3 hub/ingest.py --mqtt nas.local --user hub --sink mongo       # live: subscribe to desk/# and write to MongoDB
    python3 hub/ingest.py --file run.jsonl --sink mongo --mongo-uri mongodb://...

Invalid envelopes are never dropped silently: they go to a rejects sink with the reasons.
Secrets come from environment variables (MQTT_PASSWORD, MONGO_URI), never from the command line or the repo.
Needs paho-mqtt and pymongo only for the live MQTT and MongoDB paths. Python 3.9 compatible.
"""
import argparse
import datetime
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envelope  # noqa: E402


class FileSink:
    """Append stored documents and rejects to JSONL files (also the test sink)."""
    def __init__(self, path, rejects_path=None):
        self.fh = open(path, "a", buffering=1)
        self.rfh = open(rejects_path, "a", buffering=1) if rejects_path else None

    def write(self, doc):
        self.fh.write(json.dumps(doc, separators=(",", ":"), sort_keys=True) + "\n")

    def reject(self, raw, errors):
        if self.rfh:
            self.rfh.write(json.dumps({"errors": errors, "raw": raw}) + "\n")

    def close(self):
        self.fh.close()
        if self.rfh:
            self.rfh.close()


class MemorySink:
    def __init__(self):
        self.docs, self.rejects = [], []

    def write(self, doc):
        self.docs.append(doc)

    def reject(self, raw, errors):
        self.rejects.append((raw, errors))

    def close(self):
        pass


class Batcher:
    """Collect documents and write them in batches: when max_size are waiting, or the oldest has waited max_age seconds.

    The age rule matters: without it the last few documents of a burst sit in the buffer until more arrive,
    and are lost if the process dies. A failed write keeps the batch and retries on the next tick."""
    def __init__(self, write_fn, max_size=200, max_age=1.0):
        self.write_fn, self.max_size, self.max_age = write_fn, max_size, max_age
        self.buf, self.first = [], None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def add(self, doc):
        with self.lock:
            if not self.buf:
                self.first = time.time()
            self.buf.append(doc)
            if len(self.buf) >= self.max_size:
                self._flush_locked()

    def _flush_locked(self):
        if not self.buf:
            return
        batch, self.buf = self.buf, []
        try:
            self.write_fn(batch)
        except Exception as e:  # noqa: BLE001
            print("write failed, will retry: %s" % e, file=sys.stderr, flush=True)
            self.buf = batch + self.buf
            self.first = self.first or time.time()
            return
        self.first = None

    def flush(self):
        with self.lock:
            self._flush_locked()

    def _run(self):
        while not self.stop.wait(self.max_age / 4.0):
            with self.lock:
                if self.buf and self.first is not None and time.time() - self.first >= self.max_age:
                    self._flush_locked()

    def close(self):
        self.stop.set()
        self.flush()


class MongoSink:
    """MongoDB time-series collection `samples` (timeField ts, metaField meta) plus a `rejects` collection."""
    def __init__(self, uri, db="deskhub", collection="samples"):
        import pymongo
        self.client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=5000)
        self.db = self.client[db]
        if collection not in self.db.list_collection_names():
            self.db.create_collection(collection, timeseries={"timeField": "ts", "metaField": "meta", "granularity": "seconds"})
        self.col = self.db[collection]
        self.rej = self.db["rejects"]
        self.batcher = Batcher(lambda batch: self.col.insert_many(batch, ordered=False), max_size=200, max_age=1.0)

    def write(self, doc):
        d = dict(doc)
        d["ts"] = datetime.datetime.utcfromtimestamp(doc["ts_sensor"])
        self.batcher.add(d)

    def flush(self):
        self.batcher.flush()

    def reject(self, raw, errors):
        self.rej.insert_one({"t": time.time(), "errors": errors, "raw": raw if isinstance(raw, str) else str(raw)})

    def close(self):
        self.batcher.close()
        self.client.close()


def process(raw, sink, now=None, hop_name="ingest"):
    """Validate one raw message (text or dict). Returns the stored document, or None if rejected."""
    try:
        env = envelope.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except ValueError as e:
        sink.reject(raw if isinstance(raw, str) else repr(raw), ["not JSON: %s" % e])
        return None
    errs = envelope.validate(env)
    if errs:
        sink.reject(raw if isinstance(raw, str) else json.dumps(env), errs)
        return None
    t = time.time() if now is None else now
    env["ts_ingest"] = t
    envelope.add_hop(env, hop_name, t)
    sink.write(env)
    return env


def latency_stats(docs):
    """p50, p95, p99 of ts_ingest minus ts_sensor, in milliseconds."""
    d = sorted((x["ts_ingest"] - x["ts_sensor"]) * 1000.0 for x in docs)
    if not d:
        return {}
    def pct(p):
        return d[min(len(d) - 1, int(round(p / 100.0 * (len(d) - 1))))]
    return {"n": len(d), "p50_ms": pct(50), "p95_ms": pct(95), "p99_ms": pct(99)}


def check_stream(docs):
    """Per-source checks: seq strictly increasing (no repeats), gaps counted, ts_sensor non-decreasing."""
    out = {}
    last = {}
    for d in docs:
        s = d["source"]
        r = out.setdefault(s, {"n": 0, "gaps": 0, "dups": 0, "out_of_order": 0})
        r["n"] += 1
        prev = last.get(s)
        if prev:
            if d["seq"] == prev["seq"]:
                r["dups"] += 1
            elif d["seq"] < prev["seq"]:
                r["out_of_order"] += 1
            elif d["seq"] > prev["seq"] + 1:
                r["gaps"] += d["seq"] - prev["seq"] - 1
            if d["ts_sensor"] < prev["ts_sensor"]:
                r["out_of_order"] += 1
        last[s] = d
    return out


def run_file(path, sink):
    n = bad = 0
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            n += 1
            if process(line, sink) is None:
                bad += 1
    return n, bad


def run_mqtt(args, sink):
    import paho.mqtt.client as mqtt
    counters = {"n": 0, "bad": 0}

    def on_connect(client, userdata, flags, rc, *extra):
        print("connected to broker (rc=%s), subscribing to desk/#" % rc, flush=True)
        client.subscribe("desk/#", qos=1)

    def on_message(client, userdata, msg):
        counters["n"] += 1
        if process(msg.payload.decode("utf-8", "replace"), sink) is None:
            counters["bad"] += 1

    c = mqtt.Client(client_id=args.client_id, clean_session=False)   # persistent session so QoS 1 fills gaps after a restart
    if args.user:
        c.username_pw_set(args.user, os.environ.get(args.password_env, ""))
    c.on_connect, c.on_message = on_connect, on_message
    c.connect(args.mqtt, args.port, keepalive=30)
    try:
        c.loop_forever()
    except KeyboardInterrupt:
        pass
    return counters["n"], counters["bad"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", help="replay envelopes from a JSONL file")
    src.add_argument("--mqtt", help="subscribe to this MQTT host")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--user")
    ap.add_argument("--password-env", default="MQTT_PASSWORD")
    ap.add_argument("--client-id", default="deskhub-ingest")
    ap.add_argument("--sink", choices=["file", "mongo"], default="file")
    ap.add_argument("--sink-file", default="stored.jsonl")
    ap.add_argument("--rejects-file", default="rejects.jsonl")
    ap.add_argument("--mongo-uri", default=os.environ.get("MONGO_URI", ""))
    a = ap.parse_args()
    if a.sink == "mongo":
        if not a.mongo_uri:
            ap.error("--sink mongo needs --mongo-uri or the MONGO_URI environment variable")
        sink = MongoSink(a.mongo_uri)
    else:
        sink = FileSink(a.sink_file, a.rejects_file)
    try:
        n, bad = run_file(a.file, sink) if a.file else run_mqtt(a, sink)
    finally:
        sink.close()
    print("processed %d messages, %d rejected" % (n, bad))


if __name__ == "__main__":
    main()
