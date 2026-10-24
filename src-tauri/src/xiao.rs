// Single owner of the XIAO's USB serial port.
//
// The device sends newline-delimited JSON plus binary camera frames:
//   "BNCH" | kind u8 | width u16 LE | height u16 LE | len u32 LE | JPEG bytes
// A missing device is normal (state.linked = false); we retry once a second.
use serde::Serialize;
use serde_json::Value;
use std::{
    collections::VecDeque,
    io::{Read, Write},
    sync::{mpsc, Arc, Mutex},
    time::{Duration, Instant},
};

#[derive(Serialize, Clone, Default)]
pub struct XiaoState {
    pub linked: bool,
    pub port: String,
    pub fw: String,
    pub error: String,
    pub radar: Option<Value>,
    pub radar_age_ms: u64,
    pub cfg: Option<Value>,
    pub cam_on: Option<bool>,
    pub lines: u64,
    pub frames: u64,
    pub bad: u64,
    pub cam_frames: u64,
}

#[derive(Clone)]
pub struct XiaoHandle {
    pub state: Arc<Mutex<XiaoState>>,
    pub events: Arc<Mutex<VecDeque<String>>>,
    tx: mpsc::Sender<String>,
}

impl XiaoHandle {
    pub fn send(&self, cmd: &str) -> Result<(), String> {
        let c = cmd.trim();
        if c.is_empty() || c.len() > 80 || c.contains(['\n', '\r']) { return Err("bad command".into()); }
        self.tx.send(c.to_string()).map_err(|e| e.to_string())
    }
    pub fn snapshot(&self) -> XiaoState { self.state.lock().unwrap().clone() }
    pub fn drain_events(&self) -> Vec<String> { self.events.lock().unwrap().drain(..).collect() }
}

pub fn spawn(port: String) -> XiaoHandle {
    let state = Arc::new(Mutex::new(XiaoState { port: port.clone(), ..Default::default() }));
    let events = Arc::new(Mutex::new(VecDeque::new()));
    let (tx, rx) = mpsc::channel::<String>();
    let h = XiaoHandle { state: state.clone(), events: events.clone(), tx };
    std::thread::spawn(move || run(port, state, events, rx));
    h
}

fn event(ev: &Arc<Mutex<VecDeque<String>>>, s: String) {
    eprintln!("{s}");  // journald via the service
    let mut e = ev.lock().unwrap();
    e.push_back(s);
    while e.len() > 50 { e.pop_front(); }
}

fn run(port: String, state: Arc<Mutex<XiaoState>>, ev: Arc<Mutex<VecDeque<String>>>, rx: mpsc::Receiver<String>) {
    loop {
        match serialport::new(&port, 115_200).timeout(Duration::from_millis(20)).open() {
            Err(e) => {
                let mut s = state.lock().unwrap();
                s.linked = false;
                let msg = if std::path::Path::new(&port).exists() { e.to_string() } else { "not connected".into() };
                if s.error != msg { eprintln!("xiao: {port}: {msg}"); }
                s.error = msg;
                drop(s);
                std::thread::sleep(Duration::from_secs(1));
            }
            Ok(mut sp) => {
                { let mut s = state.lock().unwrap(); s.linked = true; s.error.clear(); s.cam_on = None; }
                event(&ev, format!("xiao: opened {port}"));
                let _ = sp.write_all(b"hello\neng on\ncfg?\n");  // per-gate energies for the radar page
                session(&mut sp, &state, &ev, &rx);
                let mut s = state.lock().unwrap();
                s.linked = false; s.radar = None;
                drop(s);
                event(&ev, "xiao: link lost".into());
                std::thread::sleep(Duration::from_secs(1));
            }
        }
    }
}

fn session(sp: &mut Box<dyn serialport::SerialPort>, state: &Arc<Mutex<XiaoState>>, ev: &Arc<Mutex<VecDeque<String>>>, rx: &mpsc::Receiver<String>) {
    let mut buf: Vec<u8> = Vec::with_capacity(1 << 16);
    let mut tmp = [0u8; 8192];
    let mut last_radar = Instant::now();
    let mut last_rx = Instant::now();
    let mut last_ping = Instant::now();
    loop {
        while let Ok(c) = rx.try_recv() { if sp.write_all(format!("{c}\n").as_bytes()).is_err() { return; } }
        match sp.read(&mut tmp) {
            Ok(n) if n > 0 => { buf.extend_from_slice(&tmp[..n]); last_rx = Instant::now(); }
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::TimedOut => {}
            Err(_) => return,
        }
        drain(&mut buf, state, ev, &mut last_radar);
        if buf.len() > 1 << 18 { buf.clear(); }
        {
            let mut s = state.lock().unwrap();
            s.radar_age_ms = last_radar.elapsed().as_millis() as u64;
        }
        if last_rx.elapsed() > Duration::from_secs(4) { return; }  // device gone or wedged
        if last_ping.elapsed() > Duration::from_secs(2) { last_ping = Instant::now(); let _ = sp.write_all(b"ping\n"); }
    }
}

fn find(h: &[u8], n: &[u8]) -> Option<usize> { h.windows(n.len()).position(|w| w == n) }

fn drain(buf: &mut Vec<u8>, state: &Arc<Mutex<XiaoState>>, ev: &Arc<Mutex<VecDeque<String>>>, last_radar: &mut Instant) {
    loop {
        let nl = buf.iter().position(|&b| b == b'\n');
        let magic = find(buf, b"BNCH");
        match (nl, magic) {
            (Some(n), m) if m.map_or(true, |m| n < m) => {
                let line: Vec<u8> = buf.drain(..=n).collect();
                handle_line(&String::from_utf8_lossy(&line), state, ev, last_radar);
            }
            (_, Some(m)) => {
                if buf.len() < m + 13 { return; }
                let len = u32::from_le_bytes([buf[m + 9], buf[m + 10], buf[m + 11], buf[m + 12]]) as usize;
                if len > 1 << 20 { buf.drain(..m + 4); continue; }  // corrupt header: resync
                if buf.len() < m + 13 + len { return; }
                buf.drain(..m + 13 + len);  // camera page will consume these (step 4)
                state.lock().unwrap().cam_frames += 1;
            }
            _ => return,
        }
    }
}

fn handle_line(line: &str, state: &Arc<Mutex<XiaoState>>, ev: &Arc<Mutex<VecDeque<String>>>, last_radar: &mut Instant) {
    let t = line.trim();
    if !t.starts_with('{') { return; }
    let Ok(v) = serde_json::from_str::<Value>(t) else { return };
    let mut s = state.lock().unwrap();
    s.lines += 1;
    match v["type"].as_str().unwrap_or("") {
        "radar" => { s.radar = Some(v); *last_radar = Instant::now(); }
        "pong" => {
            s.bad = v["bad"].as_u64().unwrap_or(0); s.frames = v["frames"].as_u64().unwrap_or(0);
            s.cam_on = v["cam"].as_bool();
        }
        "hello" => { s.fw = format!("{} {}", v["fw"].as_str().unwrap_or("?"), v["version"].as_str().unwrap_or("?")); }
        "cfg" => { s.cfg = Some(v); }
        "ack" | "error" | "res" | "ares" | "filt" => { drop(s); event(ev, format!("xiao: {t}")); }
        _ => {}
    }
}
