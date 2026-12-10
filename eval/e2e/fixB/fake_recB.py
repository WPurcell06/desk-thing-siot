import http.server, json, time, sys, cv2, numpy as np
img = np.full((240, 320, 3), 90, np.uint8); cv2.rectangle(img, (110, 70), (210, 170), (60, 220, 240), -1)
JPG = cv2.imencode(".jpg", img)[1].tobytes()
T0 = time.time(); sent = set()
EVS = [(3, 300), (6, 300)]
DIALS = []
class H(http.server.BaseHTTPRequestHandler):
    def _j(self, o): b = json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/api/cam/frame.jpg"):
            self.send_response(200); self.end_headers(); self.wfile.write(JPG); return
        if self.path.startswith("/api/cam/taps"):
            now = time.time(); evs = []
            for k, (dt, gap) in enumerate(EVS):
                if now - T0 > dt and k not in sent:
                    sent.add(k); evs.append({"type": "tap", "n": 2, "gap_ms": gap, "peak": 400, "at": now - 0.2})
                    if k == 0: DIALS.append(now - 0.5)   # dial turned 300 ms before the first tap only
            return self._j({"now": now, "mic": None, "events": evs, "dials": list(DIALS)})
        if self.path.startswith("/api/status"): return self._j({"present": True})
        return self._j({"state": "on"})
    def do_POST(self): self._j({"ok": True})
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
