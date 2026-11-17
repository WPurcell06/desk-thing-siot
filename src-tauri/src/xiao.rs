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

#[derive(Default)]
pub struct FrameSlot { pub seq: u64, pub w: u16, pub h: u16, pub jpeg: Vec<u8> }

#[derive(Serialize, Clone)]
pub struct SnapInfo { pub path: String, pub w: u16, pub h: u16, pub len: usize }

#[derive(Clone)]
pub struct XiaoHandle {
    pub state: Arc<Mutex<XiaoState>>,
    pub events: Arc<Mutex<VecDeque<String>>>,
    pub frame: Arc<Mutex<FrameSlot>>,
    pub snaps: Arc<Mutex<VecDeque<SnapInfo>>>,
    tx: mpsc::Sender<String>,
}

#[derive(Clone)]
struct Shared {
    state: Arc<Mutex<XiaoState>>,
    ev: Arc<Mutex<VecDeque<String>>>,
    frame: Arc<Mutex<FrameSlot>>,
    snaps: Arc<Mutex<VecDeque<SnapInfo>>>,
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

/// With `enabled = false` no thread is started and the port is never opened: the recorder owns the XIAO and the kiosk only
/// reads the recorder's data service. Commands to a disabled handle fail.
pub fn spawn(port: String, enabled: bool) -> XiaoHandle {
    let mut initial = XiaoState { port: port.clone(), ..Default::default() };
    if !enabled { initial.error = "disabled: the recorder owns the XIAO".into(); }
    let state = Arc::new(Mutex::new(initial));
    let events = Arc::new(Mutex::new(VecDeque::new()));
    let (tx, rx) = mpsc::channel::<String>();
    let frame = Arc::new(Mutex::new(FrameSlot::default()));
    let snaps = Arc::new(Mutex::new(VecDeque::new()));
    let h = XiaoHandle { state: state.clone(), events: events.clone(), frame: frame.clone(), snaps: snaps.clone(), tx };
    let sh = Shared { state, ev: events, frame, snaps };
    if enabled {
        std::thread::spawn(move || run(port, sh, rx));
    }
    h
}

fn event(ev: &Arc<Mutex<VecDeque<String>>>, s: String) {
    eprintln!("{s}");  // journald via the service
    let mut e = ev.lock().unwrap();
    e.push_back(s);
    while e.len() > 50 { e.pop_front(); }
}

fn run(port: String, sh: Shared, rx: mpsc::Receiver<String>) {
    let (state, ev) = (&sh.state, &sh.ev);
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
                event(ev, format!("xiao: opened {port}"));
                let _ = sp.write_all(b"cam off\nhello\neng on\ncfg?\n");  // camera always starts off; eng = per-gate energies
                session(&mut sp, &sh, &rx);
                let mut s = state.lock().unwrap();
                s.linked = false; s.radar = None;
                drop(s);
                event(ev, "xiao: link lost".into());
                std::thread::sleep(Duration::from_secs(1));
            }
        }
    }
}

fn session(sp: &mut Box<dyn serialport::SerialPort>, sh: &Shared, rx: &mpsc::Receiver<String>) {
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
        drain(&mut buf, sh, &mut last_radar);
        if buf.len() > 1 << 18 { buf.clear(); }
        {
            let mut s = sh.state.lock().unwrap();
            s.radar_age_ms = last_radar.elapsed().as_millis() as u64;
        }
        if last_rx.elapsed() > Duration::from_secs(4) { return; }  // device gone or wedged
        if last_ping.elapsed() > Duration::from_secs(2) { last_ping = Instant::now(); let _ = sp.write_all(b"ping\n"); }
    }
}

fn find(h: &[u8], n: &[u8]) -> Option<usize> { h.windows(n.len()).position(|w| w == n) }

fn drain(buf: &mut Vec<u8>, sh: &Shared, last_radar: &mut Instant) {
    loop {
        let nl = buf.iter().position(|&b| b == b'\n');
        let magic = find(buf, b"BNCH");
        match (nl, magic) {
            (Some(n), m) if m.map_or(true, |m| n < m) => {
                let line: Vec<u8> = buf.drain(..=n).collect();
                handle_line(&String::from_utf8_lossy(&line), sh, last_radar);
            }
            (_, Some(m)) => {
                if buf.len() < m + 13 { return; }
                let len = u32::from_le_bytes([buf[m + 9], buf[m + 10], buf[m + 11], buf[m + 12]]) as usize;
                if len > 1 << 20 { buf.drain(..m + 4); continue; }  // corrupt header: resync
                if buf.len() < m + 13 + len { return; }
                let (kind, w, h) = (buf[m + 4], u16::from_le_bytes([buf[m + 5], buf[m + 6]]), u16::from_le_bytes([buf[m + 7], buf[m + 8]]));
                let jpeg: Vec<u8> = buf[m + 13..m + 13 + len].to_vec();
                buf.drain(..m + 13 + len);
                sh.state.lock().unwrap().cam_frames += 1;
                if kind == 2 { save_snap(sh, jpeg, w, h); }
                else { let mut f = sh.frame.lock().unwrap(); f.seq += 1; f.w = w; f.h = h; f.jpeg = jpeg; }
            }
            _ => return,
        }
    }
}

fn save_snap(sh: &Shared, jpeg: Vec<u8>, w: u16, h: u16) {
    let home = std::env::var("HOME").unwrap_or_else(|_| ".".into());
    let dir = format!("{home}/bench-logs");
    let _ = std::fs::create_dir_all(&dir);
    let ts = std::process::Command::new("date").arg("+%Y%m%d-%H%M%S").output()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_else(|_| "snap".into());
    let path = format!("{dir}/snap-{ts}.jpg");
    match std::fs::write(&path, &jpeg) {
        Ok(_) => {
            event(&sh.ev, format!("camera: saved {path} ({w}x{h}, {} KB)", jpeg.len() / 1024));
            sh.snaps.lock().unwrap().push_back(SnapInfo { path, w, h, len: jpeg.len() });
        }
        Err(e) => event(&sh.ev, format!("camera: snapshot save failed: {e}")),
    }
}

fn handle_line(line: &str, sh: &Shared, last_radar: &mut Instant) {
    let (state, ev) = (&sh.state, &sh.ev);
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
        "ack" | "error" | "res" | "ares" | "filt" => {
            if let Some(on) = v["cam_on"].as_bool() { s.cam_on = Some(on); }
            drop(s); event(ev, format!("xiao: {t}"));
        }
        _ => {}
    }
}
