# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Guided radar calibration page (user calibration, ~8 min, run from the mounted case).

Runs on the Mac. Opens an SSH tunnel to the recorder API on the Pi, serves a local page (default
http://127.0.0.1:8797) that walks through the steps below with a big countdown, spoken prompts and a live
dist_cm / presence readout, and logs every step start/end with Mac time and the estimated Pi clock to
data/raw/radar_cal/radar-cal-YYYYMMDD-HHMMSS.jsonl. The radar's own frames are recorded on the Pi as usual;
eval/radar_cal_analyse.py cuts them by these times.

Steps (10 s "get ready" before each, not scored):
   1 empty desk                60 s   truth: nobody in the room
   2 seated, chest at 50 cm    60 s   truth: 50 cm
   3 seated, chest at 80 cm    60 s   truth: 80 cm
   4 seated, chest at 120 cm   60 s   truth: 120 cm
   5 standing at the desk      60 s   truth: present (distance as you measure it, optional)
   6 leave / return x3         leave prompt, 20 s; return prompt, 20 s (each prompt is a timestamped event)

    uv run tools/radar_cal.py --pi pi@deskpi.local
    uv run tools/radar_cal.py --fake --fast 10   # no Pi: synthetic radar, 10x faster; open http://127.0.0.1:8797/?mute to test silently

The page beeps at each step and reads the prompts aloud (speech synthesis); add ?mute to the URL to silence it.

Nothing is sent to the radar or the recorder: it only reads /api/status.
"""
import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

DATA_ROOT = os.environ.get("BENCH_DATA_ROOT", os.path.expanduser("~/dev/bench"))

STEPS = [
    {"id": "empty", "kind": "hold", "secs": 60, "truth_cm": None, "present": False,
     "title": "Leave the desk empty", "say": "Leave the room now. Empty desk for one minute."},
    {"id": "seated_50", "kind": "hold", "secs": 60, "truth_cm": 50, "present": True,
     "title": "Sit with your chest 50 cm from the radar", "say": "Sit with your chest fifty centimetres from the radar. Stay still."},
    {"id": "seated_80", "kind": "hold", "secs": 60, "truth_cm": 80, "present": True,
     "title": "Sit with your chest 80 cm from the radar", "say": "Move back to eighty centimetres. Stay still."},
    {"id": "seated_120", "kind": "hold", "secs": 60, "truth_cm": 120, "present": True,
     "title": "Sit with your chest 120 cm from the radar", "say": "Move back to one hundred and twenty centimetres. Stay still."},
    {"id": "standing", "kind": "hold", "secs": 60, "truth_cm": None, "present": True,
     "title": "Stand at the desk, facing the radar", "say": "Stand up at the desk, facing the radar."},
]
for i in range(1, 4):
    STEPS.append({"id": "leave_%d" % i, "kind": "leave", "secs": 20, "truth_cm": None, "present": False,
                  "title": "LEAVE now (%d of 3)" % i, "say": "Leave the room now."})
    STEPS.append({"id": "return_%d" % i, "kind": "return", "secs": 20, "truth_cm": None, "present": True,
                  "title": "COME BACK and sit (%d of 3)" % i, "say": "Come back and sit at the desk."})
PREP_S = 10
# --steps short: residual error after the distance correction, seated 50/80/120 cm, 45 s each (no empty or leave steps)
SHORT = [dict(s, secs=45) for s in STEPS if s["id"] in ("seated_50", "seated_80", "seated_120")]
SHORT[0] = dict(SHORT[0], say="Sit with your chest fifty centimetres from the radar, measured with the tape. Stay still.")
# Linear distance correction fitted on the 9 Dec run-2 seated means (77.0, 97.6, 130.7 -> 50, 80, 120 cm).
# The page shows raw and corrected; the log keeps the coefficients; the radar frames themselves stay raw in MongoDB.
CORR = {"a": -48.41, "b": 1.2946}


class Log:
    def __init__(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        self.path = os.path.join(out_dir, "radar-cal-%s.jsonl" % datetime.now().strftime("%Y%m%d-%H%M%S"))
        self.fh = open(self.path, "a", buffering=1)
        self.lock = threading.Lock()
        self.offset = None  # pi_clock - mac_clock (s)

    def write(self, event, **kw):
        t = time.time()
        rec = {"t": round(t, 3), "t_pi": round(t + self.offset, 3) if self.offset is not None else None,
               "iso": datetime.now().astimezone().isoformat(timespec="milliseconds"), "event": event}
        rec.update(kw)
        with self.lock:
            self.fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        return rec


FAKE = {"step": None}


class Recorder:
    def __init__(self, api, fake, log):
        self.api, self.fake, self.log = api.rstrip("/"), fake, log
        self.ok, self.rtt, self.err = False, None, ""

    def get(self, path, timeout=4):
        with urllib.request.urlopen(self.api + path, timeout=timeout) as r:
            return json.loads(r.read())

    def sync_clock(self):
        if self.fake:
            self.log.offset, self.ok, self.rtt = 0.0, True, 0.0
            return
        try:
            best = None
            for _ in range(5):
                a = time.time(); st = self.get("/api/status"); b = time.time()
                if best is None or b - a < best[0]:
                    best = (b - a, st["now"] - (a + b) / 2)
            self.rtt, self.log.offset, self.ok, self.err = best[0], best[1], True, ""
            self.log.write("clock", offset_s=round(best[1], 4), rtt_s=round(best[0], 4))
        except Exception as e:  # noqa: BLE001
            self.ok, self.err = False, str(e)

    def live(self):
        if self.fake:
            s = FAKE["step"] or {}
            present = s.get("present", True)
            truth = s.get("truth_cm") or (95 if present else 0)
            return {"dist_cm": round(truth + random.gauss(4, 3)) if present else 0, "presence": int(present),
                    "energy_move": random.randint(5, 60), "energy_still": random.randint(20, 100), "age_s": 0.1}
        st = self.get("/api/status")
        last = st.get("last", {})
        g = lambda k: (last.get(k) or {}).get("v")
        t = (last.get("dist_cm") or {}).get("t")
        return {"dist_cm": g("dist_cm"), "presence": g("presence"), "energy_move": g("energy_move"),
                "energy_still": g("energy_still"), "age_s": round(st["now"] - t, 2) if t else None}


def tunnel(host, key, local_port):
    cmd = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-L", "%d:127.0.0.1:8765" % local_port, host]
    if key:
        cmd[1:1] = ["-i", key]
    p = subprocess.Popen(cmd)
    time.sleep(2.0)
    if p.poll() is not None:
        sys.exit("SSH tunnel to %s failed" % host)
    return p


PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>Radar calibration</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{color-scheme:dark}body{margin:0;font:18px -apple-system,system-ui,sans-serif;background:#0b0d10;color:#e8eaed;display:flex;flex-direction:column;min-height:100vh}
header{display:flex;gap:18px;padding:10px 18px;font-size:14px;color:#9aa0a6;border-bottom:1px solid #222}
header b{color:#e8eaed}.ok{color:#5bd68a}.bad{color:#ff7b72}
main{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:20px}
#phase{font-size:22px;letter-spacing:.08em;text-transform:uppercase;color:#9aa0a6}
#title{font-size:min(7vw,64px);font-weight:700;margin:14px 0;max-width:1100px}
#count{font-size:min(22vw,200px);font-weight:800;font-variant-numeric:tabular-nums;line-height:1}
#prep #count{color:#f2cc60}.run #count{color:#5bd68a}
#bar{width:min(90vw,900px);height:10px;background:#222;border-radius:5px;margin-top:20px;overflow:hidden}#fill{height:100%;background:#5bd68a;width:0}
#live{display:flex;gap:40px;margin-top:34px;font-size:28px}#live div span{display:block;font-size:14px;color:#9aa0a6}
button{font:inherit;font-size:22px;padding:14px 34px;border-radius:12px;border:0;background:#2f81f7;color:white;margin:8px;cursor:pointer}
button:disabled{opacity:.35;cursor:default}button.sec{background:#30363d}#steps{font-size:14px;color:#9aa0a6;margin-top:24px}#steps .done{color:#5bd68a}#steps .cur{color:#f2cc60;font-weight:700}
</style></head><body>
<header><span>recorder <b id="rec">?</b></span><span>clock offset <b id="off">?</b></span><span>log <b id="log">?</b></span><span id="fake"></span></header>
<main>
 <div id="phase">Ready</div><div id="title">Radar calibration · about 8 minutes</div><div id="count"></div>
 <div id="bar"><div id="fill"></div></div>
 <div id="live"><div><span>dist_cm raw</span><b id="dist">–</b></div><div><span>corrected</span><b id="cdist">–</b></div><div><span>presence</span><b id="pres">–</b></div><div><span>move / still energy</span><b id="en">–</b></div><div><span>data age</span><b id="age">–</b></div></div>
 <div style="margin-top:28px"><button id="go">Start</button><button id="pause" class="sec" disabled>Pause</button><button id="abort" class="sec" disabled>Abort</button><button id="mute" class="sec">Sound: on</button></div>
 <div id="steps"></div>
</main>
<script>
let STEPS=[],PREP=10,i=-1,paused=false,timer=null,aborted=false;
const $=id=>document.getElementById(id);
let MUTE=new URLSearchParams(location.search).has('mute');
const say=t=>{if(MUTE)return;try{speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(t))}catch(e){}};
const beep=(f=880,d=.15)=>{if(MUTE)return;try{const a=new AudioContext(),o=a.createOscillator();o.frequency.value=f;o.connect(a.destination);o.start();o.stop(a.currentTime+d)}catch(e){}};
async function post(ev,extra={}){const r=await fetch('/event',{method:'POST',body:JSON.stringify(Object.assign({event:ev},extra))});return r.json()}
function drawSteps(){$('steps').innerHTML=STEPS.map((s,k)=>`<span class="${k<i?'done':k==i?'cur':''}">${s.id}</span>`).join(' · ')}
function countdown(secs,phase,onDone){let end=Date.now()+secs*1000,left;document.body.className=phase;
 const tick=()=>{if(aborted)return;if(paused){end+=200;timer=setTimeout(tick,200);return}
  left=Math.max(0,(end-Date.now())/1000);$('count').textContent=Math.ceil(left);$('fill').style.width=(100*(1-left/secs))+'%';
  if(left<=3&&left>0&&Math.abs(left-Math.round(left))<.11)beep(660,.06);
  if(left<=0){onDone();return}timer=setTimeout(tick,100)};tick()}
async function next(){i++;drawSteps();if(i>=STEPS.length){$('phase').textContent='Done';$('title').textContent='Calibration complete. Thank you.';$('count').textContent='✓';say('Calibration complete.');await post('session_done');return}
 const s=STEPS[i];
 const prep=(s.kind=='hold')?PREP:0;   // leave/return prompts fire immediately: their timing is the measurement
 const run=async()=>{$('phase').textContent=`Step ${i+1}/${STEPS.length} · recording`;$('title').textContent=s.title;beep(990,.25);say(s.say);
  await post(s.kind=='hold'?'step_start':'prompt',{step:s.id,kind:s.kind,truth_cm:s.truth_cm,present:s.present,secs:s.secs});
  countdown(s.secs,'run',async()=>{await post('step_end',{step:s.id});next()})};
 if(prep){$('phase').textContent=`Step ${i+1}/${STEPS.length} · get ready`;$('title').textContent=s.title;say('Next: '+s.title);await post('prep_start',{step:s.id});countdown(prep,'prep',run)}else run()}
const showMute=()=>{$('mute').textContent=MUTE?'Sound: off (muted)':'Sound: on'};showMute();
$('mute').onclick=()=>{MUTE=!MUTE;if(MUTE)try{speechSynthesis.cancel()}catch(e){};showMute();post(MUTE?'mute':'unmute')};
$('go').onclick=async()=>{$('go').disabled=true;$('pause').disabled=false;$('abort').disabled=false;await post('run_start');next()};
$('pause').onclick=async()=>{paused=!paused;$('pause').textContent=paused?'Resume':'Pause';await post(paused?'pause':'resume',{step:STEPS[i]&&STEPS[i].id})};
$('abort').onclick=async()=>{aborted=true;clearTimeout(timer);await post('abort',{step:STEPS[i]&&STEPS[i].id});$('phase').textContent='Aborted';$('count').textContent=''};
async function poll(){try{const s=await (await fetch('/state')).json();$('rec').textContent=s.recorder?'ok':'down '+s.err;$('rec').className=s.recorder?'ok':'bad';
 $('off').textContent=s.offset==null?'?':(s.offset*1000).toFixed(0)+' ms (rtt '+(s.rtt*1000).toFixed(0)+' ms)';$('log').textContent=s.log;$('fake').textContent=s.fake?'FAKE MODE':'';
 const l=s.live||{};$('dist').textContent=l.dist_cm??'–';$('cdist').textContent=l.dist_corr??'–';$('pres').textContent=l.presence==null?'–':(l.presence?'present':'absent');$('pres').className=l.presence?'ok':'bad';
 $('en').textContent=(l.energy_move??'–')+' / '+(l.energy_still??'–');$('age').textContent=l.age_s==null?'–':l.age_s+' s'}catch(e){$('rec').textContent='page server down';$('rec').className='bad'}
 setTimeout(poll,500)}
fetch('/steps').then(r=>r.json()).then(d=>{STEPS=d.steps;PREP=d.prep;drawSteps();poll()});
</script></body></html>"""


def make_handler(rec, log):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj, ctype="application/json"):
            body = obj if isinstance(obj, bytes) else json.dumps(obj, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype); self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            corr = lambda d: round(CORR["a"] + CORR["b"] * d, 1) if d else None
            try:
                if u.path == "/":
                    return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
                if u.path == "/steps":
                    return self._send(200, {"steps": STEPS, "prep": PREP_S})
                if u.path == "/state":
                    try:
                        live = rec.live()
                        live["dist_corr"] = corr(live.get("dist_cm"))
                    except Exception as e:  # noqa: BLE001
                        live = {"error": str(e)}
                    return self._send(200, {"recorder": rec.ok, "err": rec.err, "rtt": rec.rtt, "offset": log.offset,
                                            "log": os.path.relpath(log.path, DATA_ROOT), "fake": rec.fake, "live": live})
                self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                self._send(502, {"error": str(e)})

        def do_POST(self):
            if urlparse(self.path).path != "/event":
                return self._send(404, {"error": "not found"})
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            ev = str(body.pop("event", "note"))[:40]
            if rec.fake and ev in ("step_start", "prompt"):
                FAKE["step"] = next((s for s in STEPS if s["id"] == body.get("step")), None)
            r = log.write(ev, **{k: v for k, v in body.items() if k not in ("t", "t_pi", "iso")})
            self._send(200, {"ok": True, "t": r["t"], "t_pi": r["t_pi"]})

    return H


def main():
    global PREP_S
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pi", default="pi@deskpi.local")
    ap.add_argument("--api", default="", help="recorder API base URL (default: an SSH tunnel to the Pi)")
    ap.add_argument("--key", default="~/.ssh/id_ed25519_bench")
    ap.add_argument("--port", type=int, default=8797)
    ap.add_argument("--tunnel-port", type=int, default=18767)
    ap.add_argument("--out", default=os.path.join(DATA_ROOT, "data", "raw", "radar_cal"))
    ap.add_argument("--fake", action="store_true", help="no Pi: synthetic radar following the script")
    ap.add_argument("--steps", choices=("full", "short"), default="full", help="short: seated 50/80/120 cm, 45 s each")
    ap.add_argument("--correct", default="%g,%g" % (CORR["a"], CORR["b"]), help="a,b: corrected = a + b * raw (shown and logged)")
    ap.add_argument("--fast", type=float, default=1.0, help="divide every duration by this (testing only)")
    a = ap.parse_args()
    if a.steps == "short":
        STEPS[:] = SHORT
    CORR["a"], CORR["b"] = (float(v) for v in a.correct.split(","))
    if a.fast != 1.0:
        for s in STEPS:
            s["secs"] = max(1, round(s["secs"] / a.fast))
        PREP_S = max(1, round(PREP_S / a.fast))
    key = os.path.expanduser(a.key); key = key if os.path.exists(key) else None
    if a.fake and a.out == os.path.join(DATA_ROOT, "data", "raw", "radar_cal"):
        a.out = os.path.join(a.out, "fake")
    log = Log(a.out)
    tun, api = None, a.api
    if not api and not a.fake:
        tun = tunnel(a.pi, key, a.tunnel_port); api = "http://127.0.0.1:%d" % a.tunnel_port
    rec = Recorder(api or "http://127.0.0.1:8765", a.fake, log)
    log.write("session_start", api=api, fake=a.fake, fast=a.fast, steps=STEPS, prep_s=PREP_S, mode=a.steps, correction=dict(CORR))

    def clock_loop():
        while True:
            rec.sync_clock(); time.sleep(30)
    threading.Thread(target=clock_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(rec, log))
    print("radar calibration: http://127.0.0.1:%d   log: %s" % (a.port, log.path), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        log.write("session_end")
        if tun:
            tun.terminate()


if __name__ == "__main__":
    main()
