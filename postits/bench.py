# /// script
# requires-python = ">=3.10"
# dependencies = ["anthropic>=2.18", "pydantic>=2", "opencv-python-headless>=4.9", "numpy>=1.26", "matplotlib>=3.8"]
# ///
"""Benchmark several readers on the labelled post-its (experiment E7: which model reads and understands them best,
and how fast). Every reader sees the same straightened crop, the same prompt and the same capture time; baseline arm
only (no learned profile), so the comparison is about the model.

Readers (pass any number):
  ollama:<model>              local, through Ollama on this Mac, e.g. ollama:qwen2.5vl:7b
  claude:<model>[@effort]     Claude API (needs `ant auth login` or ANTHROPIC_API_KEY), e.g. claude:claude-opus-5-5@low
  ...+ctx                     the same reader with context.md (who is writing: courses, people, shorthand)
  cf:<model>                  Cloudflare Workers AI (needs CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN),
                              e.g. cf:@cf/meta/llama-3.2-11b-vision-instruct

    uv run postits/bench.py ollama:qwen2.5vl:7b ollama:qwen2.5vl:3b ollama:llama3.2-vision:11b
    uv run postits/bench.py --table             # only print the table from what has been run so far
Results: postits/data/bench.jsonl (one line per note and reader; a (note, reader, prompt) already done is skipped
unless --redo). Table: postits/data/bench.csv.
"""
import argparse
import csv
import json
import os
import statistics
import sys
import time
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluate  # noqa: E402
import extract  # noqa: E402
from common import (DATA, DEFAULT_SNAPS, LABELS, PROMPT_VERSION, PostIt, append_jsonl, cost_usd, find_snaps, latest_by,
                    read_jsonl, spend)  # noqa: E402

BENCH = os.path.join(DATA, "bench.jsonl")
KEYS = ["cer", "wer", "exact_lines", "kind_acc", "due_acc", "action_acc", "plan_f1", "section_acc"]


def cf_read(model, path, text):
    """Cloudflare Workers AI: same prompt, JSON schema in the instructions (structured output varies by model)."""
    acct, tok = os.environ.get("CLOUDFLARE_ACCOUNT_ID"), os.environ.get("CLOUDFLARE_API_TOKEN")
    if not (acct and tok):
        raise RuntimeError("set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN")
    schema = json.dumps(extract.LOCAL_SCHEMA)
    body = {"messages": [{"role": "system", "content": extract.SYSTEM},
                         {"role": "user", "content": text + "\nAnswer with one JSON object that follows this schema, "
                                                            "nothing else:\n" + schema}],
            "image": "data:image/jpeg;base64," + extract.small_b64(path, extract.LOCAL_SIDE),
            "max_tokens": 2048, "temperature": 0}
    req = urllib.request.Request("https://api.cloudflare.com/client/v4/accounts/%s/ai/run/%s" % (acct, model),
                                 json.dumps(body).encode(), {"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        out = json.loads(r.read())
    txt = out["result"]["response"]
    txt = txt if isinstance(txt, str) else json.dumps(txt)
    d = json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
    d.setdefault("lines", [{"text": t, "confidence": "medium"} for t in d.get("transcription", "").splitlines() if t.strip()])
    d.setdefault("unreadable", [])
    d.setdefault("layout", "")
    return PostIt.model_validate(d).model_dump(), (out["result"].get("usage") or {})


def run(reader, path, side, client):
    """One reading: {"ok", "out", "seconds", "usage", "error"}. A reader ending in +ctx also gets context.md."""
    extract.USE_CONTEXT = reader.endswith("+ctx")
    reader = reader.removesuffix("+ctx")
    kind, _, model = reader.partition(":")
    if kind == "ollama":
        extract.MODEL = reader
        return extract.read_one(None, path, side, "", "high")
    if kind == "claude":
        model, _, effort = model.partition("@")
        extract.MODEL = model
        return extract.read_one(client, path, side, "", effort or "high")
    if kind == "cf":
        when = side.get("iso") or datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat()
        crop, info = extract.crop_note(path, side)
        text = "Photo (cropped and straightened to the note) taken %s (capture date, for resolving relative dates). " \
               "Transcribe the post-it." % when
        t0 = time.time()
        try:
            out, usage = cf_read(model, crop or path, text)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "cloudflare: %s" % e, "crop": info}
        return {"ok": True, "out": extract.tidy_dates(out), "seconds": round(time.time() - t0, 1), "crop": info,
                "usage": {"in": usage.get("prompt_tokens"), "out": usage.get("completion_tokens")}}
    raise SystemExit("unknown reader %r (use ollama:, claude: or cf:)" % reader)


def table():
    labels = {k: v for k, v in latest_by(read_jsonl(LABELS), lambda r: r["file"]).items() if not v.get("not_postit") and not v.get("dup_of")}
    res = latest_by([r for r in read_jsonl(BENCH) if r.get("prompt") == PROMPT_VERSION],
                    lambda r: (r["file"], r["reader"]))
    blanks = {k for k, v in latest_by(read_jsonl(LABELS), lambda r: r["file"]).items() if v.get("not_postit")}
    by, empty = {}, {}
    for (f, reader), r in res.items():
        if f in labels:
            by.setdefault(reader, []).append(r)
        elif f in blanks and r.get("ok"):                   # blank note / no note: the right answer is nothing
            o = r["out"]
            empty.setdefault(reader, []).append(not (o.get("transcription") or "").strip() and not o.get("items"))
    rows = []
    for reader, rs in sorted(by.items()):
        ok = [r for r in rs if r.get("ok")]
        sc = [evaluate.score(r["out"], labels[r["file"]]) for r in ok]
        row = {"reader": reader, "notes": len(rs), "failed": len(rs) - len(ok)}
        for k in KEYS:
            v = [s[k] for s in sc if k in s]
            row[k] = round(statistics.mean(v), 3) if v else ""
        sec = [r["seconds"] for r in ok if r.get("seconds")]
        row["median_s"] = round(statistics.median(sec), 1) if sec else ""
        toks = [(r.get("usage") or {}).get("out") for r in ok]
        toks = [t for t in toks if t]
        row["out_tokens"] = round(statistics.mean(toks)) if toks else ""
        costs = [cost_usd(r.get("model") or reader, r.get("usage")) for r in ok]
        row["usd_per_note"] = round(statistics.mean(costs), 4) if costs else ""
        # one quality number (0-1, higher better): reading (1 - CER), structure (item kinds), meaning (plan F1)
        if row["cer"] != "" and row["kind_acc"] != "" and row["plan_f1"] != "":
            row["quality"] = round((max(0.0, 1 - row["cer"]) + row["kind_acc"] + row["plan_f1"]) / 3, 3)
        else:
            row["quality"] = ""
        row["usd_per_100"] = round(100 * row["usd_per_note"], 2) if row["usd_per_note"] != "" else ""
        row["notes_per_min"] = round(60 / row["median_s"], 1) if row["median_s"] else ""
        row["quality_per_usd100"] = (round(row["quality"] / row["usd_per_100"], 1) if row["quality"] != "" and row["usd_per_100"]
                                     else ("free" if row["usd_per_100"] == 0 else ""))
        e = empty.get(reader, [])
        row["blank_ok"] = "%d/%d" % (sum(e), len(e)) if e else ""
        rows.append(row)
    if not rows:
        print("nothing benchmarked yet on labelled notes")
        return
    out = os.path.join(DATA, "bench.csv")
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    cols = ["notes", "failed"] + KEYS + ["median_s", "out_tokens", "usd_per_note", "blank_ok", "quality", "usd_per_100",
                                         "notes_per_min", "quality_per_usd100"]
    print("%-38s" % "reader" + "".join("%11s" % c[:10] for c in cols))
    for r in rows:
        print("%-38s" % r["reader"][:38] + "".join("%11s" % r[c] for c in cols))
    print("lower is better for cer/wer/median_s; higher for the rest.  table:", out)
    chart(rows)
    s = spend()
    print("Claude API spend logged on this machine: $%.2f total, $%.2f today, %d calls" % (s["total"], s["today"], s["calls"]))


FAMILY = (("sonnet", "Sonnet", "#257de0"), ("haiku", "Haiku", "#f47230"), ("qwen", "Qwen 7B (local)", "#00b894"))


def chart(rows):
    """Quality against cost and against time per note: postits/data/bench_perf.png (for the report)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    pts = []
    for r in rows:
        if r["quality"] == "" or not r["median_s"]:
            continue
        fam = next(((n, c) for k, n, c in FAMILY if k in r["reader"]), (r["reader"], "#666666"))
        pts.append((fam[0], fam[1], r["reader"].endswith("+ctx"), r["quality"], r["usd_per_100"], r["median_s"]))
    if not pts:
        return
    plt.rcParams.update({"font.family": "sans-serif", "font.size": 10, "axes.edgecolor": "#bbbbbb",
                         "axes.labelcolor": "#333333", "xtick.color": "#555555", "ytick.color": "#555555"})
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
    for ax, xi, xlabel in ((axes[0], 4, "Cost per 100 notes (USD)"), (axes[1], 5, "Median seconds per note")):
        for name, col, ctx, q, usd, sec in pts:
            x = (usd, sec)[xi - 4]
            ax.scatter([x], [q], s=70, facecolor=col if ctx else "white", edgecolor=col, linewidth=2, zorder=3)
            ax.annotate(name + (" + ctx" if ctx else ""), (x, q), xytext=(7, 4), textcoords="offset points",
                        fontsize=9, color="#333333")
        ax.set_xlabel(xlabel)
        ax.grid(True, color="#eeeeee", linewidth=0.8)
        ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    axes[0].set_ylabel("Quality (0-1): mean of 1-CER, item kinds, plan F1")
    axes[0].set_title("Quality vs cost", loc="left", fontsize=11)
    axes[1].set_title("Quality vs speed (left is faster)", loc="left", fontsize=11)
    from matplotlib.lines import Line2D
    handles = [Line2D([], [], marker="o", linestyle="", markerfacecolor=c, markeredgecolor=c, markersize=8, label=n)
               for _, n, c in FAMILY]
    handles.append(Line2D([], [], marker="o", linestyle="", markerfacecolor="white", markeredgecolor="#666666",
                          markersize=8, markeredgewidth=2, label="without context (filled = with)"))
    fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False, fontsize=9)
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    out = os.path.join(DATA, "bench_perf.png")
    fig.savefig(out, dpi=200)
    print("chart:", out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("readers", nargs="*")
    ap.add_argument("--snaps", default=DEFAULT_SNAPS)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--notes", help="only these notes: a file with one snap file name per line (# comments allowed)")
    ap.add_argument("--table", action="store_true", help="only print the table")
    a = ap.parse_args()
    if a.readers and not a.table:
        labels = {k for k, v in latest_by(read_jsonl(LABELS), lambda r: r["file"]).items() if not v.get("dup_of")}
        if a.notes:
            only = {l.strip() for l in open(a.notes) if l.strip() and not l.startswith("#")}
            labels &= only
        photos = [(p, s) for p, s in find_snaps(a.snaps, "postit") if os.path.basename(p) in labels]
        done = {(r["file"], r["reader"]) for r in read_jsonl(BENCH) if r.get("ok") and r.get("prompt") == PROMPT_VERSION}
        client = None
        if any(r.startswith("claude:") for r in a.readers):
            import anthropic
            client = anthropic.Anthropic()
        for reader in a.readers:
            for path, side in photos:
                name = os.path.basename(path)
                if (name, reader) in done and not a.redo:
                    continue
                try:
                    r = run(reader, path, side, client)
                except Exception as e:  # noqa: BLE001
                    r = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
                r.update(file=name, reader=reader, prompt=PROMPT_VERSION, at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                append_jsonl(BENCH, r)
                print("%-34s %s  %s" % (reader, name, ("%.1fs" % r["seconds"]) if r.get("ok") else "FAILED " + r.get("error", "")))
    table()


if __name__ == "__main__":
    main()
