# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26", "matplotlib>=3.8"]
# ///
"""Report figures for the tap timing run: steady-state table, per-hop box plot, tap -> still outcomes.

    uv run eval/e2e/report.py [--session eval/e2e/sessions/<ts>.jsonl]     (run `hoplog.py table` first)

Steady state: stills whose upload -> read start wait is under 5 s. Longer waits are the dashboard's own backlog
(re-reading other photos), not part of the tap pipeline; they are listed and kept in the full table.
Tap outcomes: every double tap the firmware reported in the session, matched to the watcher's decision
(postits/data/fingers/taps/<time>-accepted|rejected/decision.json, within 3 s) and to a tap-triggered still
within 15 s after it.
Writes eval/e2e/out/{hops_steady.csv,hops_steady.md,hops.png,tap_outcomes.csv,tap_outcomes.json}.
"""
import argparse
import csv
import glob
import json
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(HERE, "out")
TAPS = os.path.join(BENCH, "postits", "data", "fingers", "taps")
HOPS = ["tap_to_snap", "snap_to_upload", "upload_to_read_start", "read"]
BACKLOG_S = 5.0


def stats(v):
    return {"n": len(v), "median": round(float(np.median(v)), 2), "q1": round(float(np.percentile(v, 25)), 2),
            "q3": round(float(np.percentile(v, 75)), 2)} if v else {"n": 0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session")
    a = ap.parse_args()
    src = a.session or sorted(glob.glob(os.path.join(HERE, "sessions", "2*.jsonl")))[-1]
    rows = list(csv.DictReader(open(os.path.join(OUT, "hops.csv"))))
    num = lambda r, k: float(r[k]) if r.get(k) not in ("", None) else None  # noqa: E731
    steady = [r for r in rows if num(r, "upload_to_read_start") is not None and num(r, "upload_to_read_start") < BACKLOG_S]
    backlog = [r["snap"] for r in rows if r not in steady]
    with open(os.path.join(OUT, "hops_steady.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(steady)
    md = ["Steady state: %d of %d tap-triggered stills; excluded %d whose upload -> read-start wait was >= %.0f s "
          "(dashboard backlog: re-reads queued after new labels were added at 03:03): %s" % (
              len(steady), len(rows), len(backlog), BACKLOG_S, ", ".join(s[14:20] for s in backlog)), "",
          "| hop | n | median (s) | IQR (s) | all stills: median (s) | IQR (s) |", "|---|---|---|---|---|---|"]
    summ = {}
    for k in HOPS + ["tap_to_read"]:
        s = stats([num(r, k) for r in steady if num(r, k) is not None])
        f = stats([num(r, k) for r in rows if num(r, k) is not None])
        summ[k] = {"steady": s, "all": f}
        md.append("| %s | %d | %.2f | %.2f–%.2f | %.2f | %.2f–%.2f |" % (k.replace("_", " "), s["n"], s["median"], s["q1"], s["q3"],
                                                                         f["median"], f["q1"], f["q3"]))
    md.append("")
    md.append("Reader: %s (dashboard default, effort low). Pi clock corrected by the measured offset." %
              ", ".join(sorted({r["reader"] for r in rows})))
    open(os.path.join(OUT, "hops_steady.md"), "w").write("\n".join(md) + "\n")
    print("\n".join(md))

    # ---- tap outcomes
    ev = [json.loads(l) for l in open(src) if l.strip()]
    offs = [e["offset"] for e in ev if e["kind"] == "offset"]
    off = float(np.median(offs)) if offs else 0.0
    taps = [e["ev"]["at"] - off for e in ev if e["kind"] == "mic" and e["ev"].get("type") == "tap"]
    stills = [e["snap"]["t"] - off for e in ev if e["kind"] == "snap" and (e["snap"].get("meta") or {}).get("trigger") == "tap"]
    decs = []
    for p in glob.glob(os.path.join(TAPS, "*", "decision.json")):
        d = json.load(open(p))
        decs.append((d.get("at"), d.get("result"), d.get("msg", ""), os.path.basename(os.path.dirname(p))))
    taps = sorted(taps)
    owner = {}                                                # still -> the last tap 1.5-15 s before it (as hoplog.py)
    for k, s_ in enumerate(stills):
        cand = [i for i, t in enumerate(taps) if 1.5 < s_ - t < 15]
        if cand:
            owner[cand[-1]] = k
    out = []
    for i, t in enumerate(taps):
        dec = min((d for d in decs if d[0] and abs(d[0] - t) < 3), key=lambda d: abs(d[0] - t), default=None)
        nxt = taps[i + 1] if i + 1 < len(taps) else None
        st = owner.get(i)
        if st is not None:
            outcome = "still"
        elif dec and dec[1] == "rejected":
            outcome = "camera check rejected"
        elif nxt is not None and nxt - t < 15:
            outcome = "repeat: tapped again before the still (hand still on the note)"
        elif nxt is None:
            outcome = "after recorder stopped"
        else:
            outcome = "accepted, no still (hand did not clear the note)"
        out.append({"i": i + 1, "tap_mac": round(t, 2), "decision": dec[1] if dec else "", "decision_msg": dec[2] if dec else "",
                    "next_tap_after_s": round(nxt - t, 2) if nxt else "", "outcome": outcome,
                    "tap_to_still_s": round(stills[st] - t, 2) if st is not None else ""})
    with open(os.path.join(OUT, "tap_outcomes.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    from collections import Counter
    c = Counter(o["outcome"] for o in out)
    res = {"double_taps": len(out), "stills": c.get("still", 0), "success_rate": round(c.get("still", 0) / max(1, len(out)), 3),
           "outcomes": dict(c), "session": os.path.relpath(src, BENCH)}
    json.dump({"summary": res, "steady_state": summ, "excluded_backlog": backlog, "rule": "upload_to_read_start >= %.0f s" % BACKLOG_S},
              open(os.path.join(OUT, "tap_outcomes.json"), "w"), indent=1)
    print(json.dumps(res, indent=1))
    for o in out:
        if o["outcome"] != "still":
            print(" tap %d: %s  (%s; next tap %s s later)" % (o["i"], o["outcome"], o["decision_msg"][:70], o["next_tap_after_s"]))

    # ---- figure
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(11, 4), dpi=150, gridspec_kw={"width_ratios": [1.4, 1]})
    labels = ["tap → still", "still → Mac", "queue", "read (%s)" % rows[0]["reader"].replace("claude-", "")]
    data = [[num(r, k) for r in steady] for k in HOPS]
    ax[0].boxplot(data, vert=False, tick_labels=labels, widths=0.5, medianprops={"color": "#d9472b", "lw": 2})
    for j, v in enumerate(data, 1):
        ax[0].scatter(v, np.full(len(v), j) + np.random.default_rng(j).uniform(-0.12, 0.12, len(v)), s=10, color="#333", zorder=3)
    ax[0].invert_yaxis()
    ax[0].set_xlabel("seconds")
    ax[0].set_title("Per hop, steady state (n=%d stills)" % len(steady), fontsize=10)
    med = [float(np.median(v)) for v in data]
    left, colors = 0.0, ["#2a6fdb", "#00b894", "#f4b400", "#d9472b"]
    for m, lab, col in zip(med, labels, colors):
        ax[1].barh(0, m, left=left, color=col, label="%s %.1f s" % (lab, m))
        left += m
    ax[1].set_yticks([])
    ax[1].set_xlabel("seconds (medians)")
    ax[1].set_title("Tap → read: %.1f s median end to end" % summ["tap_to_read"]["steady"]["median"], fontsize=10)
    ax[1].legend(fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.25), ncol=2)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "hops.png"))
    print("wrote eval/e2e/out/{hops_steady.csv,hops_steady.md,hops.png,tap_outcomes.csv,tap_outcomes.json}")


if __name__ == "__main__":
    main()
