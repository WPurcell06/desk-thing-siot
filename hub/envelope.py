"""The event envelope every message uses, and a stdlib-only validator.

    {"v": 1, "source": "radar", "signal": "frame", "ts_sensor": 1794870180.123,
     "ts_ingest": null, "seq": 42, "value": {...}, "meta": {"run_id": "...", "cfg_hash": "..."},
     "hops": [{"name": "pi-recorder", "t": 1794870180.130}]}

ts_sensor is the time the reading was taken (Unix seconds, as close to the source as possible).
ts_ingest is set by the hub when it stores the event. seq counts up per source, so gaps show loss
and repeats show duplicates. hops records each stage that touched the event, for per-hop latency.
Python 3.9 compatible, standard library only.
"""
import json
import time

VERSION = 1

# source -> allowed signals
SOURCES = {
    "radar": {"frame"},
    "light": {"reading"},
    "lamp": {"state", "command"},
    "mac": {"activity"},
    "label": {"label"},
    "calendar": {"snapshot"},
    "health": {"sample"},
    "probe": {"latency"},
}


def make(source, signal, ts_sensor, seq, value, meta=None, hops=None):
    return {
        "v": VERSION,
        "source": source,
        "signal": signal,
        "ts_sensor": float(ts_sensor),
        "ts_ingest": None,
        "seq": int(seq),
        "value": value,
        "meta": dict(meta or {}),
        "hops": list(hops or []),
    }


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and x not in (float("inf"), float("-inf"))


def validate(env):
    """Return a list of problems. An empty list means the envelope is valid."""
    errs = []
    if not isinstance(env, dict):
        return ["envelope is not an object"]
    if env.get("v") != VERSION:
        errs.append("v must be %d" % VERSION)
    src, sig = env.get("source"), env.get("signal")
    if src not in SOURCES:
        errs.append("unknown source %r" % (src,))
    elif sig not in SOURCES[src]:
        errs.append("signal %r not allowed for source %r" % (sig, src))
    ts = env.get("ts_sensor")
    if not _is_num(ts) or ts <= 0:
        errs.append("ts_sensor must be a positive number")
    ti = env.get("ts_ingest")
    if ti is not None and (not _is_num(ti) or ti <= 0):
        errs.append("ts_ingest must be null or a positive number")
    seq = env.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        errs.append("seq must be an integer >= 0")
    if not isinstance(env.get("value"), dict):
        errs.append("value must be an object")
    if not isinstance(env.get("meta"), dict):
        errs.append("meta must be an object")
    hops = env.get("hops")
    if not isinstance(hops, list):
        errs.append("hops must be a list")
    else:
        for i, h in enumerate(hops):
            if not (isinstance(h, dict) and isinstance(h.get("name"), str) and _is_num(h.get("t"))):
                errs.append("hops[%d] must be {name: str, t: number}" % i)
    if src == "radar" and sig == "frame" and isinstance(env.get("value"), dict):
        v = env["value"]
        for k in ("gate_move", "gate_still"):
            g = v.get(k)
            if not (isinstance(g, list) and all(_is_num(x) for x in g)):
                errs.append("radar value.%s must be a list of numbers" % k)
    return errs


def dumps(env):
    return json.dumps(env, separators=(",", ":"), sort_keys=True)


def loads(text):
    return json.loads(text)


def add_hop(env, name, t=None):
    env["hops"].append({"name": name, "t": time.time() if t is None else float(t)})
    return env
