#!/usr/bin/env python3
"""Local web dashboard for the XIAO radar. USB serial in, browser out. No Wi-Fi, no cloud.

    .venv/bin/python tools/dash.py            # then open http://127.0.0.1:8000
    .venv/bin/python tools/dash.py --port /dev/cu.usbmodemXXXX --http 8000

It owns the serial port, so stop radar_log.py first (use the dashboard's Record button instead).
Binds to 127.0.0.1 only.
"""
import argparse
import csv
import glob
import json
import os
import queue
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import serial

clients = []          # one queue per connected browser
clients_lock = threading.Lock()
ser_holder = {"ser": None}
rec = {"fh": None, "w": None, "path": None, "rows": 0}
last = {"radar": None, "cfg": None, "wifi": None}

FIELDS = ["iso_time", "device_ms", "presence", "state", "dist_cm", "energy_move", "energy_still",
          "dist_move_cm", "dist_still_cm", "detect_cm", "gate_move", "gate_still"]


def broadcast(obj):
    data = json.dumps(obj)
    with clients_lock:
        for q in clients:
            if q.qsize() < 200:
                q.put(data)


def send_line(cmd):
    s = ser_holder["ser"]
    if s:
        try:
            s.write((cmd + "\n").encode())
        except (serial.SerialException, OSError):
            pass


def record(msg):
    if not rec["w"]:
        return
    row = {k: msg.get(k) for k in FIELDS}
    row["iso_time"] = datetime.now().isoformat(timespec="milliseconds")
    row["device_ms"] = msg.get("t")
    row["presence"] = int(bool(msg.get("presence")))
    for k in ("gate_move", "gate_still"):
        row[k] = json.dumps(msg[k]) if k in msg else ""
    rec["w"].writerow(row)
    rec["fh"].flush()
    rec["rows"] += 1


def serial_thread(port_arg):
    while True:
        port = port_arg or next(iter(sorted(glob.glob("/dev/cu.usbmodem*"))), None)
        try:
            s = serial.Serial(port, 115200, timeout=1)
            s.dtr = False
            s.rts = False
        except Exception:
            ser_holder["ser"] = None
            broadcast({"type": "status", "connected": False})
            time.sleep(1)
            continue
        ser_holder["ser"] = s
        broadcast({"type": "status", "connected": True, "port": port})
        time.sleep(1.5)
        send_line("eng on")
        send_line("cfg?")
        send_line("wifi?")
        try:
            while True:
                line = s.readline().decode(errors="replace").strip()
                if not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("type") == "radar":
                    last["radar"] = msg
                    record(msg)
                elif msg.get("type") == "cfg":
                    last["cfg"] = msg
                elif msg.get("type") == "wifi" and msg.get("ok"):
                    last["wifi"] = msg
                broadcast(msg)
        except (serial.SerialException, OSError):
            ser_holder["ser"] = None


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/":
            b = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            q = queue.Queue()
            with clients_lock:
                clients.append(q)
            try:
                for k in ("cfg", "wifi"):
                    if last[k]:
                        q.put(json.dumps(last[k]))
                self.wfile.write(b": hi\n\n")
                while True:
                    try:
                        self.wfile.write(("data: %s\n\n" % q.get(timeout=15)).encode())
                    except queue.Empty:
                        self.wfile.write(b": ka\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with clients_lock:
                    clients.remove(q)
        else:
            self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/cmd":
            c = str(body.get("cmd", ""))[:60]
            allowed = ("ping", "cfg?", "wifi?", "eng on", "eng off", "raw on", "raw off", "set maxgate ", "set sens ")
            if any(c == a or (a.endswith(" ") and c.startswith(a)) for a in allowed):
                send_line(c)
                return self._json({"ok": True})
            return self._json({"ok": False, "error": "command not allowed"}, 400)
        if self.path == "/record":
            if body.get("on") and not rec["w"]:
                os.makedirs("logs", exist_ok=True)
                rec["path"] = os.path.join("logs", datetime.now().strftime("dash_%Y%m%d_%H%M%S.csv"))
                rec["fh"] = open(rec["path"], "w", newline="")
                rec["w"] = csv.DictWriter(rec["fh"], fieldnames=FIELDS)
                rec["w"].writeheader()
                rec["rows"] = 0
            elif not body.get("on") and rec["w"]:
                rec["fh"].close()
                rec["w"] = rec["fh"] = None
            return self._json({"recording": bool(rec["w"]), "path": rec["path"], "rows": rec["rows"]})
        self.send_error(404)


PAGE = r"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Bench radar</title>
<style>
:root{--bg:#0e1116;--card:#171c24;--ink:#e6edf3;--mut:#8b98a8;--line:#2a3340;--mv:#ff6b4a;--st:#4ac8ff;--ok:#3ddc97}
@media (prefers-color-scheme:light){:root{--bg:#f4f6f9;--card:#fff;--ink:#16202b;--mut:#5b6877;--line:#d8dee6}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.4 -apple-system,system-ui,sans-serif;padding:16px}
h1{font-size:16px;margin:0 0 12px;display:flex;gap:10px;align-items:center}
.dot{width:10px;height:10px;border-radius:50%;background:#666}.dot.on{background:var(--ok)}
.grid{display:grid;gap:12px;grid-template-columns:1fr;max-width:1100px}
@media(min-width:900px){.grid{grid-template-columns:1.2fr 1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px}
canvas{width:100%;display:block}
.big{font-size:34px;font-weight:600;font-variant-numeric:tabular-nums}.lab{color:var(--mut);font-size:12px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.pill{display:inline-block;padding:2px 10px;border-radius:99px;font-weight:600;font-size:13px;background:var(--line)}
.pill.moving{background:var(--mv);color:#111}.pill.still{background:var(--st);color:#111}.pill.both{background:#c58bff;color:#111}
button{font:inherit;background:var(--line);color:var(--ink);border:0;border-radius:8px;padding:6px 12px;cursor:pointer}
button.rec{background:#c0392b;color:#fff}pre{margin:8px 0 0;white-space:pre-wrap;color:var(--mut);font-size:12px}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}.span2{grid-column:1/-1}
</style>
<h1><span class=dot id=dot></span>Bench radar <span class=lab id=conn>connecting...</span></h1>
<div class=grid>
 <div class=card><canvas id=fan width=700 height=420></canvas></div>
 <div class=card>
  <div class=stats>
   <div><div class=lab>state</div><span class=pill id=state>-</span></div>
   <div><div class=lab>distance</div><div class=big id=dist>-</div></div>
   <div><div class=lab>move</div><div class=big id=em>-</div></div>
   <div><div class=lab>still</div><div class=big id=es>-</div></div>
  </div>
  <canvas id=bars width=500 height=190 style="margin-top:10px"></canvas>
  <div class=row>
   <button onclick="cmd('cfg?')">Read config</button>
   <button onclick="cmd('eng on')">Engineering on</button>
   <button id=recb onclick=toggleRec()>Record CSV</button>
  </div><pre id=cfg></pre>
 </div>
 <div class="card span2" id=camcard hidden>
  <div class=row style="margin:0 0 8px;align-items:center"><b>Camera</b><span class=lab id=camip></span>
   <select id=camres onchange=camRes(this.value)></select>
   <button onclick=camRot()>Rotate</button><a id=camsnap target=_blank style=color:var(--st)>full-res snapshot</a></div>
  <div id=camwrap style="display:flex;justify-content:center;align-items:center;height:420px;overflow:hidden;background:#000;border-radius:8px">
   <img id=camimg style="max-width:100%;max-height:420px"></div></div>
 <div class="card span2"><canvas id=ts width=1000 height=220></canvas>
  <div class=lab>last 60 s: <span style=color:var(--mv)>moving energy</span>, <span style=color:var(--st)>still energy</span>, distance (grey, 0-6.75 m)</div></div>
</div>
<script>
const $=id=>document.getElementById(id),cs=getComputedStyle(document.documentElement);
const col=n=>cs.getPropertyValue(n).trim(),GATE=75,MAXCM=675;
let cur=null,hist=[],trail=[],recording=false;
function cmd(c){fetch('/cmd',{method:'POST',body:JSON.stringify({cmd:c})})}
async function toggleRec(){const r=await(await fetch('/record',{method:'POST',body:JSON.stringify({on:!recording})})).json();
 recording=r.recording;$('recb').textContent=recording?'Stop ('+r.path+')':'Record CSV';$('recb').className=recording?'rec':''}
const es=new EventSource('/events');
es.onmessage=e=>{const m=JSON.parse(e.data);
 if(m.type==='status'){$('dot').className='dot'+(m.connected?' on':'');$('conn').textContent=m.connected?'connected '+(m.port||''):'no board on USB'}
 else if(m.type==='radar'){cur=m;const now=performance.now();hist.push([now,m]);while(hist.length&&now-hist[0][0]>60000)hist.shift();
  if(m.presence)trail.push([now,m.dist_cm]);while(trail.length&&now-trail[0][0]>3000)trail.shift();
  $('dot').className='dot on';$('conn').textContent='live';
  $('state').textContent=m.state;$('state').className='pill '+m.state;
  $('dist').textContent=m.presence?(m.dist_cm/100).toFixed(2)+' m':'-';$('em').textContent=m.energy_move;$('es').textContent=m.energy_still}
 else if(m.type==='wifi'&&m.ok){setCam(m)}
 else if(m.type==='cfg'&&m.ok){$('cfg').textContent='radar '+m.radar_fw+'\nmax gate '+m.max_gate+', timeout '+m.timeout_s+' s\nsens move  '+m.sens_move+'\nsens still '+m.sens_still}};
let camHost=null,rot=0;try{rot=+localStorage.camrot||0}catch(e){}
function camRes(v){if(camHost)fetch('http://'+camHost+'/control?var=framesize&val='+v,{mode:'no-cors'})}
function camRot(){rot=(rot+90)%360;try{localStorage.camrot=rot}catch(e){}applyRot()}
function applyRot(){const i=$('camimg'),w=$('camwrap'),side=rot%180!==0;i.style.transform='rotate('+rot+'deg)';
 i.style.maxWidth=side?'420px':'100%';i.style.maxHeight=side?Math.min(w.clientWidth,900)+'px':'420px'}
function setCam(m){if(camHost===m.ip)return;camHost=m.ip;$('camcard').hidden=false;$('camip').textContent=m.ip+' ('+m.rssi+' dBm)';
 const s=$('camres');if(!s.options.length)['QVGA','VGA','SVGA','XGA','HD','SXGA','UXGA','FHD','QXGA'].forEach(n=>s.add(new Option(n,n)));
 s.value='VGA';camRes('VGA');$('camsnap').href='http://'+m.ip+'/capture';applyRot();
 setTimeout(()=>{$('camimg').src='http://'+m.ip+':81/stream'},500)}
function fit(c){const r=devicePixelRatio||1,w=c.clientWidth,h=c.clientHeight||c.height*w/c.width;
 if(c.width!==Math.round(w*r)){c.width=Math.round(w*r);c.height=Math.round(h*r)}return[c.getContext('2d'),c.width,c.height,r]}
function fan(){const[g,W,H,r]=fit($('fan'));g.clearRect(0,0,W,H);
 const ox=W/2,oy=H-24*r,R=Math.min(oy-10*r,W/2-10*r);g.lineWidth=r;
 g.strokeStyle=col('--line');g.fillStyle=col('--mut');g.font=11*r+'px system-ui';
 for(let i=1;i<=9;i++){const rr=R*i/9;g.beginPath();g.arc(ox,oy,rr,Math.PI,2*Math.PI);g.stroke();
  if(i%2==1||i==9)g.fillText((i*.75).toFixed(2)+' m',ox+4*r,oy-rr+12*r)}
 for(const a of[-60,-30,0,30,60]){const t=(a-90)*Math.PI/180;g.beginPath();g.moveTo(ox,oy);g.lineTo(ox+R*Math.cos(t),oy+R*Math.sin(t));g.stroke()}
 if(cur&&cur.gate_move){for(let i=0;i<9;i++){const e=Math.max(cur.gate_move[i],cur.gate_still[i])/100;if(e<=0)continue;
  g.beginPath();g.arc(ox,oy,R*(i+1)/9,Math.PI*1.15,Math.PI*1.85);g.arc(ox,oy,R*i/9,Math.PI*1.85,Math.PI*1.15,true);g.closePath();
  g.fillStyle=(cur.gate_move[i]>=cur.gate_still[i]?'rgba(255,107,74,':'rgba(74,200,255,')+(.12+.6*e)+')';g.fill()}}
 const now=performance.now();
 for(const[t,d]of trail){const a=1-(now-t)/3000,rr=R*Math.min(d,MAXCM)/MAXCM;g.beginPath();g.arc(ox,oy-rr,5*r,0,7);g.fillStyle='rgba(61,220,151,'+a*.5+')';g.fill()}
 if(cur&&cur.presence){const rr=R*Math.min(cur.dist_cm,MAXCM)/MAXCM;g.beginPath();g.arc(ox,oy-rr,9*r,0,7);
  g.fillStyle=cur.state==='still'?col('--st'):cur.state==='moving'?col('--mv'):'#c58bff';g.fill()}
 g.fillStyle=col('--ink');g.fillRect(ox-14*r,oy,28*r,6*r);g.fillStyle=col('--mut');g.fillText('radar (range only; no bearing)',ox-80*r,oy+18*r)}
function bars(){const[g,W,H,r]=fit($('bars'));g.clearRect(0,0,W,H);if(!cur||!cur.gate_move){g.fillStyle=col('--mut');g.font=12*r+'px system-ui';g.fillText('waiting for engineering frames (press Engineering on)',10*r,30*r);return}
 const bw=W/9;g.font=10*r+'px system-ui';for(let i=0;i<9;i++){const x=i*bw,h1=cur.gate_move[i]/100*(H-26*r),h2=cur.gate_still[i]/100*(H-26*r);
  g.fillStyle=col('--mv');g.fillRect(x+4*r,H-18*r-h1,bw/2-5*r,h1);g.fillStyle=col('--st');g.fillRect(x+bw/2,H-18*r-h2,bw/2-5*r,h2);
  g.fillStyle=col('--mut');g.fillText((i*.75).toFixed(1),x+bw/2-8*r,H-4*r)}}
function ts(){const[g,W,H,r]=fit($('ts'));g.clearRect(0,0,W,H);g.strokeStyle=col('--line');g.lineWidth=r;
 for(let i=0;i<=4;i++){g.beginPath();g.moveTo(0,H*i/4);g.lineTo(W,H*i/4);g.stroke()}
 const now=performance.now(),line=(f,c)=>{g.beginPath();g.strokeStyle=c;g.lineWidth=2*r;let s=false;
  for(const[t,m]of hist){const x=W-(now-t)/60000*W,y=H-f(m)*H;s?g.lineTo(x,y):g.moveTo(x,y);s=true}g.stroke()};
 line(m=>m.presence?Math.min(m.dist_cm,MAXCM)/MAXCM:0,col('--mut'));line(m=>m.energy_move/100,col('--mv'));line(m=>m.energy_still/100,col('--st'))}
(function loop(){fan();bars();ts();requestAnimationFrame(loop)})();
</script>"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port")
    ap.add_argument("--http", type=int, default=8000)
    a = ap.parse_args()
    threading.Thread(target=serial_thread, args=(a.port,), daemon=True).start()
    print("dashboard: http://127.0.0.1:%d  (Ctrl-C to stop)" % a.http)
    try:
        ThreadingHTTPServer(("127.0.0.1", a.http), H).serve_forever()
    except KeyboardInterrupt:
        pass
