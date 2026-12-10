import http.server, os, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import watch
FAKE = int(os.environ["FAKE_PORT"]); TUN = 28766
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"state":"off"}')
    def log_message(self, *a): pass
def serve():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", FAKE), H); threading.Thread(target=s.serve_forever, daemon=True).start(); return s
res = []
rec = serve()
t = watch.Tunnel("fake@pi", TUN); t.open()
res.append(("open: probe ok", t.probe()))
# 1) ssh process dies (network drop / sleep)
t.p.kill(); t.p.wait()
res.append(("ssh killed -> dead()", t.dead()))
line = t.failed("ssh exited"); t.ok()
res.append(("reopened on first check: " + str(line), t.probe() and t.reconnected))
t.reconnected = False
# 2) recorder unreachable: two failures needed, then backoff while down
rec.shutdown(); rec.server_close()
l1 = t.failed("timeout"); res.append(("1 failure -> no action", l1 is None))
t0 = time.time(); l2 = t.failed("timeout"); res.append(("2nd failure -> attempt: " + str(l2), l2 is not None and "failed" in l2))
l3 = t.failed("timeout"); res.append(("inside backoff -> no attempt", l3 is None))
time.sleep(2.1); l4 = t.failed("timeout"); res.append(("after backoff -> attempt 2: " + str(l4), "attempt 2" in (l4 or "")))
res.append(("backoff doubled to 8 s", t.backoff == 8.0))
rec = serve(); time.sleep(4.1)
l5 = t.failed("timeout"); t.ok()
res.append(("recorder back -> reopened: " + str(l5), t.probe() and t.reconnected and t.fails == 0 and t.backoff == 2.0))
t.kill(); res.append(("kill() leaves no ssh", t.p is None))
for name, ok in res: print("PASS" if ok else "FAIL", name)
sys.exit(0 if all(ok for _, ok in res) else 1)
