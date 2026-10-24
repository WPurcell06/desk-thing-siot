#!/usr/bin/env python3
"""Web dashboard for the XIAO radar (+ camera, + calibration). USB serial in, browser out. No cloud.

    .venv/bin/python tools/dash.py            # this Mac only: http://127.0.0.1:8000
    .venv/bin/python tools/dash.py --lan      # also reachable from your phone on the same Wi-Fi (token required)
    .venv/bin/python tools/dash.py --port /dev/cu.usbmodemXXXX --http 8000

It owns the serial port, so stop radar_log.py / calibrate.py first (use the dashboard's buttons instead).
Without --lan it binds to 127.0.0.1 only. With --lan it binds to all interfaces and every request must carry
the secret token (printed at start, kept in .dash_token): open the printed URL once and a cookie remembers it.
Plain HTTP on your LAN: fine for a home network, not for anywhere untrusted.
"""
import argparse
import csv
import glob
import hmac
import json
import os
import queue
import secrets
import socket
import sys
import threading
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlparse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import serial

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from calib import Calibrator  # noqa: E402

TOKEN = {"v": None}  # set when --lan is used

clients = []          # one queue per connected browser
clients_lock = threading.Lock()
ser_holder = {"ser": None}
rec = {"fh": None, "w": None, "path": None, "rows": 0}
last = {"radar": None, "cfg": None, "wifi": None, "ares": None}
ares_pref = {"on": False}

FIELDS = ["iso_time", "device_ms", "presence", "state", "dist_cm", "energy_move", "energy_still",
          "dist_move_cm", "dist_still_cm", "detect_cm", "state_raw", "dist_raw_cm", "gate_m", "gate_move", "gate_still"]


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


_cal_busy = {"v": False}


def cal_emit(d):
    # adaptive resolution would change the gate size mid-calibration, so pause it while one runs
    busy = d.get("mode") not in (None, "idle")
    if busy != _cal_busy["v"]:
        _cal_busy["v"] = busy
        if busy:
            ares_pref["on"] = bool((last["ares"] or {}).get("on", False))
            send_line("ares off")
        elif ares_pref["on"]:
            send_line("ares on")
    broadcast(d)


cal = Calibrator(send_line, cal_emit, cfg_getter=lambda: last["cfg"])


def cal_ticker():
    while True:
        cal.tick()
        time.sleep(0.2)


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
        send_line("ares?")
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
                    cal.feed(msg)
                elif msg.get("type") == "cfg":
                    last["cfg"] = msg
                elif msg.get("type") == "wifi" and msg.get("ok"):
                    last["wifi"] = msg
                elif msg.get("type") == "ares":
                    last["ares"] = msg
                elif msg.get("type") == "ack" and msg.get("cmd") == "res":
                    send_line("cfg?")  # gate size changed: refresh what the calibrator reads
                    send_line("ares?")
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

    def _authed(self):
        if not TOKEN["v"]:
            return True
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return "bt" in c and hmac.compare_digest(c["bt"].value, TOKEN["v"])

    def do_GET(self):
        url = urlparse(self.path)
        setcookie = None
        if TOKEN["v"] and not self._authed():
            k = parse_qs(url.query).get("k", [""])[0]
            if url.path == "/" and hmac.compare_digest(k, TOKEN["v"]):
                setcookie = "bt=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000" % TOKEN["v"]
            else:
                b = b"403: open the full URL printed by dash.py (it ends in ?k=<token>)"
                self.send_response(403)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return
        self.path = url.path
        if self.path == "/":
            b = PAGE.encode()
            self.send_response(200)
            if setcookie:
                self.send_header("Set-Cookie", setcookie)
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
                for k in ("cfg", "wifi", "ares"):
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
        if not self._authed():
            return self._json({"error": "forbidden"}, 403)
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/cmd":
            c = str(body.get("cmd", ""))[:60]
            allowed = ("ping", "cfg?", "wifi?", "ares?", "ares on", "ares off", "ares ", "res?", "res 0.2", "res 0.75", "filt?", "filt on", "filt off", "filt ", "eng on", "eng off", "raw on", "raw off", "set maxgate ", "set sens ")
            if any(c == a or (a.endswith(" ") and c.startswith(a)) for a in allowed):
                send_line(c)
                return self._json({"ok": True})
            return self._json({"ok": False, "error": "command not allowed"}, 400)
        if self.path == "/cal":
            a = body.get("action")
            ok = False
            if a == "baseline":
                ok = cal.start_baseline()
            elif a == "check":
                try:
                    dm = float(body.get("dist", 0))
                except (TypeError, ValueError):
                    dm = 0
                ok = 0.3 <= dm <= 6.75 and cal.start_check(dm)
            elif a == "apply":
                if cal.has_warnings() and not body.get("force"):
                    return self._json({"ok": False, "needs_force": True}, 409)
                ok = cal.apply(force=bool(body.get("force")))
            elif a == "factory":
                ok = cal.factory()
            elif a == "cancel":
                cal.cancel()
                ok = True
            return self._json({"ok": bool(ok)}, 200 if ok else 409)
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
.pres{display:flex;align-items:center;gap:16px;border-width:2px;transition:background .3s,border-color .3s}
.pres .pdot{width:28px;height:28px;border-radius:50%;background:#7a8594;flex:none}
.pres .ptxt{font-size:30px;font-weight:700;letter-spacing:.02em;line-height:1.1}.pres .psub{color:var(--mut);margin-top:2px}
.pres.on{background:rgba(61,220,151,.14);border-color:var(--ok)}.pres.on .pdot{background:var(--ok);box-shadow:0 0 0 6px rgba(61,220,151,.25)}
.pres.far{background:rgba(255,196,61,.14);border-color:#ffc43d}.pres.far .pdot{background:#ffc43d;box-shadow:0 0 0 6px rgba(255,196,61,.25)}
.pres.off .ptxt{color:var(--mut)}.pres .pbadge{margin-left:auto;text-align:right;color:var(--mut);font-size:12px}
input[type=range]{vertical-align:middle;width:140px}
</style>
<h1><span class=dot id=dot></span>Bench radar <span class=lab id=conn>connecting...</span></h1>
<div class=grid>
 <div class="card span2 pres off" id=pres><div class=pdot></div>
  <div><div class=ptxt id=ptxt>NOT PRESENT</div><div class=psub id=psub>waiting for data</div></div>
  <div class=pbadge><div>gate size <b id=resb>-</b></div><div id=aresb></div></div></div>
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
 <div class="card span2" id=calcard>
  <div class=row style="margin:0 0 8px;align-items:center"><b>Calibrate</b>
   <span class=lab>tune each distance gate to this room</span></div>
  <div class=row style="margin:0;align-items:center">
   <button onclick="calGo('baseline')">1. Empty-room baseline</button>
   <button onclick="calGo('apply')">2. Apply thresholds</button>
   <input id=cald type=number step=0.25 min=0.5 max=6 value=1.5 style="width:70px;font:inherit;padding:5px">
   <button onclick="calGo('check')">Check at distance (m)</button>
   <button onclick="calGo('factory')">Reset to factory</button>
   <button onclick="calGo('cancel')">Cancel</button></div>
  <div class=row style="margin:8px 0 0;align-items:center"><span class=lab>Gate resolution (stored in the radar, restarts it):</span>
   <button onclick="cmd('res 0.2')">0.2 m (close range, max 1.8 m)</button>
   <button onclick="cmd('res 0.75')">0.75 m (room, max 6.75 m)</button>
   <button onclick="cmd('ares on')">Auto (wide until you are within 1.6 m)</button></div>
  <div id=calmsg style="margin-top:10px;font-weight:600">Idle. Baseline: leave the room (a 15 s countdown), 30 s recording.</div>
  <pre id=caltab></pre></div>
 <div class="card span2"><canvas id=ts width=1000 height=220></canvas>
  <div class=lab>last 60 s, faint = raw, bold = running average: <span style=color:var(--mv)>moving energy</span>, <span style=color:var(--st)>still energy</span>, distance (grey, full range).
   Smoothing <input id=nsl type=range min=1 max=60 value=15 oninput="nv.textContent=this.value"> <b id=nv>15</b> samples (~<span id=nsec>1.5</span> s)</div></div>
</div>
<script>
const $=id=>document.getElementById(id),cs=getComputedStyle(document.documentElement);
const col=n=>cs.getPropertyValue(n).trim();let GATE=75,MAXCM=675;
let cur=null,hist=[],trail=[],recording=false,aresOn=null,aresInfo=null,pSince=performance.now(),pLast=null,pZone=null;
const fmtDur=s=>s<60?Math.round(s)+' s':Math.floor(s/60)+' m '+Math.round(s%60)+' s';
function showRes(){$('resb').textContent=GATE===20?'0.2 m':'0.75 m';
 $('aresb').textContent=aresOn===null?'':aresOn?'adaptive resolution ON (desk <'+(aresInfo&&aresInfo.enter_cm||160)/100+' m)':'adaptive resolution off (manual)'}
function presence(m){const near=m.dist_cm<=180,zone=!m.presence?'off':near?'on':'far';
 if(zone!==pZone||(m.presence!==pLast)){if(m.presence!==pLast)pSince=performance.now();pZone=zone;pLast=m.presence}
 const el=$('pres');el.className='card span2 pres '+zone;const d=fmtDur((performance.now()-pSince)/1000);
 if(!m.presence){$('ptxt').textContent='NOT PRESENT';$('psub').textContent='for '+d+(GATE===20?'  ·  desk mode only sees 0-1.8 m':'')}
 else{$('ptxt').textContent='PRESENT';$('psub').textContent=(near?'at the desk':'in the room, further away')+'  ·  '+(m.dist_cm/100).toFixed(2)+' m  ·  '+m.state+'  ·  for '+d}
 document.title=(m.presence?'● PRESENT':'○ away')+' · Bench radar';showRes()}
function cmd(c){fetch('/cmd',{method:'POST',body:JSON.stringify({cmd:c})})}
async function toggleRec(){const r=await(await fetch('/record',{method:'POST',body:JSON.stringify({on:!recording})})).json();
 recording=r.recording;$('recb').textContent=recording?'Stop ('+r.path+')':'Record CSV';$('recb').className=recording?'rec':''}
const es=new EventSource('/events');
es.onmessage=e=>{const m=JSON.parse(e.data);
 if(m.type==='status'){$('dot').className='dot'+(m.connected?' on':'');$('conn').textContent=m.connected?'connected '+(m.port||''):'no board on USB'}
 else if(m.type==='radar'){cur=m;const now=performance.now();hist.push([now,m]);while(hist.length&&now-hist[0][0]>60000)hist.shift();
  if(m.presence)trail.push([now,m.dist_cm]);while(trail.length&&now-trail[0][0]>3000)trail.shift();
  if(m.gate_m){const g=Math.round(m.gate_m*100);if(g!==GATE){GATE=g;MAXCM=GATE*9}}
  presence(m);
  $('dot').className='dot on';$('conn').textContent='live';
  $('state').textContent=m.state;$('state').className='pill '+m.state;
  $('dist').textContent=m.presence?(m.dist_cm/100).toFixed(2)+' m':'-';$('em').textContent=m.energy_move;$('es').textContent=m.energy_still}
 else if(m.type==='wifi'&&m.ok){setCam(m)}
 else if(m.type==='cal'){calShow(m)}
 else if(m.type==='ares'){aresOn=m.on;aresInfo=m;showRes()}
 else if(m.type==='ack'&&m.cmd==='res'){cmd('cfg?');cmd('ares?')}
 else if(m.type==='cfg'&&m.ok){if(m.gate_m){GATE=Math.round(m.gate_m*100);MAXCM=GATE*9}$('cfg').textContent='radar '+m.radar_fw+'\nmax gate '+m.max_gate+', timeout '+m.timeout_s+' s\nsens move  '+m.sens_move+'\nsens still '+m.sens_still}};
let camHost=null,rot=0;try{rot=+localStorage.camrot||0}catch(e){}
function camRes(v){if(camHost)fetch('http://'+camHost+'/control?var=framesize&val='+v,{mode:'no-cors'})}
function camRot(){rot=(rot+90)%360;try{localStorage.camrot=rot}catch(e){}applyRot()}
function applyRot(){const i=$('camimg'),w=$('camwrap'),side=rot%180!==0;i.style.transform='rotate('+rot+'deg)';
 i.style.maxWidth=side?'420px':'100%';i.style.maxHeight=side?Math.min(w.clientWidth,900)+'px':'420px'}
function setCam(m){if(camHost===m.ip)return;camHost=m.ip;$('camcard').hidden=false;$('camip').textContent=m.ip+' ('+m.rssi+' dBm)';
 const s=$('camres');if(!s.options.length)['QVGA','VGA','SVGA','XGA','HD','SXGA','UXGA','FHD','QXGA'].forEach(n=>s.add(new Option(n,n)));
 s.value='VGA';camRes('VGA');$('camsnap').href='http://'+m.ip+'/capture';applyRot();
 setTimeout(()=>{$('camimg').src='http://'+m.ip+':81/stream'},500)}
async function calGo(a,force){const r=await fetch('/cal',{method:'POST',body:JSON.stringify({action:a,dist:$('cald').value,force:!!force})});
 if(r.status===409&&a==='apply'){const j=await r.json().catch(()=>({}));if(j.needs_force){if(confirm('The baseline had warnings (the room may not have been empty). Applying could make the radar deaf. Apply anyway?'))calGo('apply',true);return}}
 if(!r.ok)$('calmsg').textContent=a==='apply'?'Nothing to apply yet: run the baseline first (or wait for the current step).':'Busy or invalid: finish or cancel the current step.'}
let calInstr='';
function calShow(m){if(m.msg&&m.phase==='countdown'&&m.mode!=='idle')calInstr=m.msg.replace(/ Recording starts in \d+s\./,'');
 if(m.phase)$('calmsg').textContent=(calInstr?calInstr+'\n':'')+(m.phase==='countdown'?'Get ready... ':'Recording... ')+Math.ceil(m.remaining)+'s  ('+m.n+' frames)';
 else if(m.msg){$('calmsg').textContent=m.msg;if(m.mode==='idle')calInstr=''}
 const r=m.result;if(!r)return;let s='';
 if(r.kind==='baseline'){const p=r.proposed;s='gate  metres       noise(move/still)  now(move/still)  proposed(move/still)\n';
  for(let g=0;g<9;g++)s+=(' '+g+'    '+(g*GATE/100).toFixed(2)+'-'+((g+1)*GATE/100).toFixed(2)+' m   '+String(p.p99_move[g]).padStart(5)+' /'+String(p.p99_still[g]).padStart(4)+'       '+String(r.current.move[g]).padStart(4)+' /'+String(r.current.still[g]).padStart(4)+'        '+String(p.move[g]).padStart(5)+' /'+String(p.still[g]).padStart(4)+'\n');
  p.warnings.forEach(w=>s+='WARNING: '+w+'\n')}
 else if(r.kind==='check'){s='mean energy per gate\nmove : '+r.mean_move.join(' ')+'\nstill: '+r.mean_still.join(' ')+'\nexpected gate '+r.expected_gate+', strongest gate '+r.peak_gate+(r.ok?'  OK':'  CHECK THIS')}
 else if(r.kind==='applied'){s='written ('+r.label+')\nmove : '+r.move.join(' ')+'\nstill: '+r.still.join(' ')}
 $('caltab').textContent=s}
function fit(c){const r=devicePixelRatio||1,w=c.clientWidth,h=c.clientHeight||c.height*w/c.width;
 if(c.width!==Math.round(w*r)){c.width=Math.round(w*r);c.height=Math.round(h*r)}return[c.getContext('2d'),c.width,c.height,r]}
function fan(){const[g,W,H,r]=fit($('fan'));g.clearRect(0,0,W,H);
 const ox=W/2,oy=H-24*r,R=Math.min(oy-10*r,W/2-10*r);g.lineWidth=r;
 g.strokeStyle=col('--line');g.fillStyle=col('--mut');g.font=11*r+'px system-ui';
 for(let i=1;i<=9;i++){const rr=R*i/9;g.beginPath();g.arc(ox,oy,rr,Math.PI,2*Math.PI);g.stroke();
  if(i%2==1||i==9)g.fillText((i*GATE/100).toFixed(2)+' m',ox+4*r,oy-rr+12*r)}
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
  g.fillStyle=col('--mut');g.fillText((i*GATE/100).toFixed(1),x+bw/2-8*r,H-4*r)}}
function ts(){const[g,W,H,r]=fit($('ts'));g.clearRect(0,0,W,H);g.strokeStyle=col('--line');g.lineWidth=r;
 for(let i=0;i<=4;i++){g.beginPath();g.moveTo(0,H*i/4);g.lineTo(W,H*i/4);g.stroke()}
 const N=+$('nsl').value;$('nsec').textContent=(N/10).toFixed(1);const now=performance.now();
 const avg=a=>{const o=[];let s=0;for(let i=0;i<a.length;i++){s+=a[i];if(i>=N)s-=a[i-N];o.push(s/Math.min(i+1,N))}return o};
 const series=(raw,smooth,c)=>{const ra=hist.map(([t,m])=>raw(m)),sa=avg(hist.map(([t,m])=>smooth(m)));
  const draw=(a,w,al)=>{g.beginPath();g.strokeStyle=c;g.globalAlpha=al;g.lineWidth=w*r;let s=false;
   hist.forEach(([t],i)=>{const x=W-(now-t)/60000*W,y=H-Math.max(0,Math.min(1,a[i]))*H;s?g.lineTo(x,y):g.moveTo(x,y);s=true});g.stroke();g.globalAlpha=1};
  draw(ra,1,.28);draw(sa,3,1)};
 const dn=v=>Math.min(v,MAXCM)/MAXCM;
 series(m=>m.presence?dn(m.dist_raw_cm??m.dist_cm):0,m=>m.presence?dn(m.dist_cm):0,col('--mut'));
 series(m=>m.energy_move/100,m=>m.energy_move/100,col('--mv'));series(m=>m.energy_still/100,m=>m.energy_still/100,col('--st'));
 g.fillStyle=col('--mut');g.font=11*r+'px system-ui';g.fillText('100 / '+(MAXCM/100).toFixed(2)+' m',4*r,12*r);g.fillText('0',4*r,H-4*r)}
(function loop(){fan();bars();ts();requestAnimationFrame(loop)})();
</script>"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port")
    ap.add_argument("--http", type=int, default=8000)
    ap.add_argument("--lan", action="store_true", help="listen on all interfaces (token required)")
    a = ap.parse_args()
    threading.Thread(target=serial_thread, args=(a.port,), daemon=True).start()
    threading.Thread(target=cal_ticker, daemon=True).start()
    host = "127.0.0.1"
    if a.lan:
        host = "0.0.0.0"
        tf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".dash_token")
        if os.path.exists(tf):
            TOKEN["v"] = open(tf).read().strip()
        if not TOKEN["v"]:
            TOKEN["v"] = secrets.token_urlsafe(16)
            fd = os.open(tf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(TOKEN["v"] + "\n")
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.connect(("192.168.1.1", 80))
            ip = sk.getsockname()[0]
        except OSError:
            ip = "<this-mac-ip>"
        print("phone/LAN URL (open once, then it is remembered): http://%s:%d/?k=%s" % (ip, a.http, TOKEN["v"]))
    print("dashboard: http://127.0.0.1:%d%s  (Ctrl-C to stop)" % (a.http, "/?k=" + TOKEN["v"] if TOKEN["v"] else ""))
    try:
        ThreadingHTTPServer((host, a.http), H).serve_forever()
    except KeyboardInterrupt:
        pass
