#!/usr/bin/env python3
"""Simple post-it capture page: live preview, one big Snap button, the last photo, and today's count.

    uv run postits/capture.py            # http://127.0.0.1:8795

Talks to the Pi recorder through its own SSH tunnel (same key as watch.py / dashboard.py). It does not need the tap
watcher or the radar. Snaps are tagged `postit` with sidecar trigger `manual`, so the dashboard (8791) syncs, reads and
labels them like any other post-it photo, and tap-timing stats can leave them out.
"""
import argparse
import http.server
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Post-it capture</title>
<style>
body{font:16px system-ui;background:#111;color:#ddd;margin:0;padding:16px;display:grid;gap:16px;
 grid-template-columns:minmax(0,2fr) minmax(0,1fr)}
img{width:100%;border-radius:8px;background:#000;display:block}
#snap{width:100%;font-size:32px;font-weight:700;padding:28px;border:0;border-radius:14px;background:#2a6;color:#fff;cursor:pointer}
#snap:disabled{background:#555;cursor:wait}
#count{font-size:40px;font-weight:700}#count small{font-size:18px;color:#888;font-weight:400}
#msg{min-height:1.4em;color:#9c9}#msg.err{color:#f88}
.side{display:flex;flex-direction:column;gap:14px}h2{font-size:14px;color:#888;margin:0;font-weight:500}
@media(max-width:700px){body{grid-template-columns:1fr}}
</style>
<div><img id=live alt="live preview"></div>
<div class=side>
 <button id=snap>Snap</button>
 <div id=msg></div>
 <div id=count>–<small> of 20 today</small></div>
 <h2>Last photo</h2><img id=last alt="">
 <h2 id=lastname></h2>
</div>
<script>
const live=document.getElementById('live'),btn=document.getElementById('snap'),msg=document.getElementById('msg');
function next(){const i=new Image();i.onload=()=>{live.src=i.src;setTimeout(next,150)};i.onerror=()=>setTimeout(next,1000);
 i.src='/frame.jpg?'+Date.now()}
next();
async function state(){try{const s=await (await fetch('/state')).json();
 document.getElementById('count').firstChild.textContent=s.today;
 if(s.last){document.getElementById('lastname').textContent=s.last+'  ('+s.last_trigger+')';
  const u='/last.jpg?f='+encodeURIComponent(s.last);if(!document.getElementById('last').src.endsWith(u))document.getElementById('last').src=u}
}catch(e){}}
state();setInterval(state,5000);
async function snap(){btn.disabled=true;btn.textContent='Taking…';msg.className='';msg.textContent='hold still';
 try{const r=await (await fetch('/snap',{method:'POST'})).json();
  if(r.ok){msg.textContent='saved '+r.file}else{msg.className='err';msg.textContent='failed: '+(r.error||'?')}}
 catch(e){msg.className='err';msg.textContent='failed: '+e}
 btn.disabled=false;btn.textContent='Snap';state()}
btn.onclick=snap;
document.addEventListener('keydown',e=>{if((e.code==='Space'||e.code==='Enter')&&!btn.disabled){e.preventDefault();snap()}});
</script>"""


def open_tunnel(host):
    with socket.socket() as so:                         # a free local port, so a stale tunnel can never block us
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    cmd = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=10",
           "-L", "%d:127.0.0.1:8765" % port, host]
    key = os.path.expanduser("~/.ssh/id_ed25519_bench")
    if os.path.exists(key):
        cmd[1:1] = ["-i", key]
    p = subprocess.Popen(cmd)
    time.sleep(2.0)
    if p.poll() is not None:
        raise RuntimeError("SSH tunnel to %s failed" % host)
    return p, "http://127.0.0.1:%d" % port


class Recorder:
    """The recorder API, through a tunnel that is reopened if it dies."""

    def __init__(self, pi, api):
        self.pi, self.fixed, self.tun, self.base = pi, api, None, api
        self.lock = threading.Lock()

    def url(self, path):
        with self.lock:
            if self.pi and not self.fixed and (self.tun is None or self.tun.poll() is not None):
                self.tun, self.base = open_tunnel(self.pi)
            return self.base + path

    def call(self, path, method="GET", timeout=10):
        req = urllib.request.Request(self.url(path), method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def close(self):
        if self.tun is not None:
            self.tun.terminate()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pi", default="pi@deskpi.local", help="user@host of the Pi ('' with --api)")
    ap.add_argument("--api", default="", help="recorder API base URL instead of a tunnel")
    ap.add_argument("--port", type=int, default=8795)
    a = ap.parse_args()
    rec = Recorder(a.pi, a.api)
    last_preview_on = [0.0]

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body, ctype="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            try:
                if u.path == "/":
                    return self.send(200, PAGE, "text/html; charset=utf-8")
                if u.path == "/frame.jpg":
                    code, body = rec.call("/api/cam/frame.jpg", timeout=5)
                    if code != 200 or not body:
                        if time.time() - last_preview_on[0] > 3:     # preview off or stalled: (re)start it
                            last_preview_on[0] = time.time()
                            rec.call("/api/cam/preview?on=1", "POST", 5)
                        return self.send(503, {"error": "no preview frame yet"})
                    return self.send(200, body, "image/jpeg")
                if u.path == "/state":
                    _, body = rec.call("/api/cam/snaps?limit=200")
                    snaps = [s for s in json.loads(body)["snaps"] if s.get("tag") == "postit"]
                    today = time.strftime("%Y-%m-%d")
                    n = sum(1 for s in snaps if time.strftime("%Y-%m-%d", time.localtime(s["t"])) == today)
                    last = max(snaps, key=lambda s: s["t"]) if snaps else None
                    return self.send(200, {"today": n, "last": last and last["file"],
                                           "last_trigger": last and (last.get("meta") or {}).get("trigger", "button")})
                if u.path == "/last.jpg":
                    f = urllib.parse.parse_qs(u.query).get("f", [""])[0]
                    if not f.startswith("snap-") or "/" in f:
                        return self.send(400, {"error": "bad file"})
                    code, body = rec.call("/api/cam/snaps/" + urllib.parse.quote(f), timeout=30)
                    return self.send(code, body, "image/jpeg" if code == 200 else "application/json")
                return self.send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                return self.send(502, {"error": "%s: %s" % (type(e).__name__, e)})

        def do_POST(self):
            if urllib.parse.urlparse(self.path).path != "/snap":
                return self.send(404, {"error": "not found"})
            try:
                code, body = rec.call("/api/cam/snap?" + urllib.parse.urlencode({"tag": "postit", "trigger": "manual"}),
                                      "POST", timeout=40)
                r = json.loads(body or b"{}")
                print(("📸 %s" % r.get("file")) if r.get("ok") else "snap failed: %s" % r.get("error"), flush=True)
                return self.send(200, r)
            except Exception as e:  # noqa: BLE001
                return self.send(200, {"ok": False, "error": "%s: %s" % (type(e).__name__, e)})

    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # kill: close the tunnel too
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print("post-it capture: http://127.0.0.1:%d" % a.port, flush=True)
    try:
        rec.call("/api/cam/preview?on=1", "POST", 5)
    except Exception as e:  # noqa: BLE001
        print("recorder not reachable yet: %s" % e, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        rec.close()


if __name__ == "__main__":
    sys.exit(main())
