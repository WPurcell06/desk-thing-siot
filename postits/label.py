# /// script
# requires-python = ">=3.10"
# dependencies = ["pydantic>=2"]
# ///
"""Label post-it photos: correct the model's reading so it becomes ground truth (labels.jsonl).

A small local web page (127.0.0.1 only): the photo on the left, the model's transcription and items on the right,
prefilled so labelling is mostly fixing. Ctrl+Enter saves and opens the next unlabelled photo.

Item lines:   [ ] open to-do #project @due !high     [x] done to-do     - note     # heading

    uv run postits/label.py --snaps data/raw/pi/week1/snaps      # then open http://127.0.0.1:8790
"""
import argparse
import html
import json
import os
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (DEFAULT_SNAPS, LABELS, RESULTS, append_jsonl, find_snaps, items_to_lines, latest_by,  # noqa: E402
                    lines_to_items, read_jsonl)

PAGE = """<!doctype html><meta charset=utf-8><title>Post-it labels</title>
<style>body{font:15px system-ui;margin:0;display:flex;height:100vh;background:#111;color:#eee}
#l{flex:1.3;display:flex;align-items:center;justify-content:center;background:#000}#l img{max-width:100%%;max-height:100%%}
#r{flex:1;padding:16px;display:flex;flex-direction:column;gap:8px;overflow:auto}
textarea{width:100%%;background:#1b1d22;color:#eee;border:1px solid #333;border-radius:6px;font:15px ui-monospace,monospace;padding:8px}
button{font-size:15px;padding:8px 14px}small{color:#999}a{color:#8cf}.bad{color:#f88}</style>
<div id=l><img src="/img?f=%(qf)s"></div>
<form id=r method=post action="/save">
<div><b>%(file)s</b> <small>%(n)d of %(total)d · %(done)d labelled · %(arm)s</small></div>
<small>Transcription: every line exactly as written (fix the model's reading)</small>
<textarea name=transcription rows=12 autofocus>%(tr)s</textarea>
<small>Items: [ ] to-do #project @due !high · [x] done · - note · # heading</small>
<textarea name=items rows=10>%(items)s</textarea>
<label><input type=checkbox name=not_postit %(np)s> not a post-it / unusable photo</label>
<input type=hidden name=file value="%(file)s">
<div><button>Save + next (Ctrl+Enter)</button> <a href="/?skip=%(qf)s">skip</a> · <a href="/list">all photos</a></div>
<small class=bad>%(err)s</small></form>
<script>document.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey))document.getElementById('r').submit()})</script>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def page(self, body, code=200, ctype="text/html; charset=utf-8"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def state(self):
        photos = find_snaps(self.server.snaps, self.server.tag)
        labels = latest_by(read_jsonl(LABELS), lambda r: r["file"])
        res = latest_by([r for r in read_jsonl(RESULTS) if r.get("ok")], lambda r: (r["file"], r["arm"]))
        return photos, labels, res

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        photos, labels, res = self.state()
        by_name = {os.path.basename(p): p for p, _ in photos}
        if u.path == "/img":
            p = by_name.get(q.get("f", [""])[0])
            if not p:
                return self.page("no such photo", 404)
            with open(p, "rb") as fh:
                return self.page(fh.read(), ctype="image/jpeg")
        if u.path == "/list":
            rows = "".join('<li><a href="/?f=%s">%s</a> %s</li>' % (quote(n), n, "✓" if n in labels else "")
                           for n in by_name)
            return self.page("<meta charset=utf-8><body style='font:15px system-ui'><ul>%s</ul>" % rows)
        names = list(by_name)
        if not names:
            return self.page("No post-it photos under %s yet." % html.escape(self.server.snaps))
        skip = set(q.get("skip", []))
        f = q.get("f", [None])[0] or next((n for n in names if n not in labels and n not in skip), None)
        if f is None:
            return self.page("All %d photos are labelled. <a href='/list'>Review them</a>." % len(names))
        lab = labels.get(f)
        r = res.get((f, "personal")) or res.get((f, "baseline"))
        if lab:
            tr, items, arm = lab["transcription"], items_to_lines(lab.get("items", [])), "your label"
        elif r:
            tr, items, arm = r["out"]["transcription"], items_to_lines(r["out"]["items"]), "prefilled from model (%s)" % r["arm"]
        else:
            tr, items, arm = "", "", "no model reading yet: run extract.py first, or type it"
        self.page(PAGE % {"qf": quote(f), "file": html.escape(f), "n": names.index(f) + 1, "total": len(names),
                          "done": sum(1 for n in names if n in labels), "arm": arm, "tr": html.escape(tr),
                          "items": html.escape(items), "np": "checked" if lab and lab.get("not_postit") else "",
                          "err": html.escape(q.get("err", [""])[0])})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(n).decode(), keep_blank_values=True)
        f = form.get("file", [""])[0]
        tr = form.get("transcription", [""])[0].replace("\r\n", "\n").strip()
        items = lines_to_items(form.get("items", [""])[0])
        append_jsonl(LABELS, {"file": f, "transcription": tr, "items": items, "not_postit": "not_postit" in form,
                              "labelled_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snaps", default=DEFAULT_SNAPS)
    ap.add_argument("--tag", default="postit")
    ap.add_argument("--port", type=int, default=8790)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    srv.snaps, srv.tag = a.snaps, a.tag
    print("labelling %s -> %s\nopen http://127.0.0.1:%d" % (a.snaps, LABELS, a.port))
    srv.serve_forever()


if __name__ == "__main__":
    main()
