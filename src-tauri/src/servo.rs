// Waveshare SC09 / Feetech SCS-series serial bus servo on the Pi UART (half-duplex, shared TX/RX line).
// Protocol: FF FF ID LEN INSTR PARAMS CHK, checksum = ~(ID+LEN+INSTR+params), two-byte values HIGH byte first
// (potentiometer series). Verified against Waveshare's Communication Protocol User Manual worked examples.
//
// Safety: nothing is ever written until the UI has armed moves (after a confirmation), positions are clamped to the
// soft limits from bench.toml and speed is capped. The poll loop only READS.
use crate::config::ServoCfg;
use serde::Serialize;
use std::{
    io::{Read, Write},
    sync::{mpsc, Arc, Mutex},
    time::{Duration, Instant},
};

#[derive(Serialize, Clone, Default)]
pub struct ServoState {
    pub enabled: bool,
    pub present: bool,
    pub id: u8,
    pub error: String,
    pub echo: Option<bool>, // did the Pi hear its own transmission (RX wiring OK)?
    pub pos: u16,
    pub speed: i32,
    pub load: i32,
    pub volts: f64,
    pub temp: u8,
    pub armed: bool,
    pub min_pos: u16,
    pub max_pos: u16,
    pub max_speed: u16,
    pub scan: Option<Vec<u8>>,
    pub presets: std::collections::BTreeMap<String, u16>,
}

enum Cmd { Move(u16, u16), Stop, Arm, Scan, Preset(String, u16) }

#[derive(Clone)]
pub struct ServoHandle { pub state: Arc<Mutex<ServoState>>, tx: mpsc::Sender<Cmd>, cfg: ServoCfg }

impl ServoHandle {
    pub fn snapshot(&self) -> ServoState { self.state.lock().unwrap().clone() }
    pub fn arm(&self) -> Result<(), String> { self.tx.send(Cmd::Arm).map_err(|e| e.to_string()) }
    pub fn stop(&self) -> Result<(), String> { self.tx.send(Cmd::Stop).map_err(|e| e.to_string()) }
    pub fn scan(&self) -> Result<(), String> { self.tx.send(Cmd::Scan).map_err(|e| e.to_string()) }
    pub fn mv(&self, pos: u16, speed: u16) -> Result<(), String> {
        if pos < self.cfg.min_pos || pos > self.cfg.max_pos { return Err(format!("position {pos} outside soft limits {}-{}", self.cfg.min_pos, self.cfg.max_pos)); }
        self.tx.send(Cmd::Move(pos, speed.clamp(10, self.cfg.max_speed))).map_err(|e| e.to_string())
    }
    pub fn preset(&self, name: String, pos: u16) -> Result<(), String> {
        if !["desk", "user", "parked"].contains(&name.as_str()) { return Err("unknown preset".into()); }
        if pos < self.cfg.min_pos || pos > self.cfg.max_pos { return Err("outside soft limits".into()); }
        self.tx.send(Cmd::Preset(name, pos)).map_err(|e| e.to_string())
    }
}

fn pkt(id: u8, instr: u8, params: &[u8]) -> Vec<u8> {
    let len = params.len() as u8 + 2;
    let mut v = vec![0xFF, 0xFF, id, len, instr];
    v.extend_from_slice(params);
    let sum: u32 = id as u32 + len as u32 + instr as u32 + params.iter().map(|&b| b as u32).sum::<u32>();
    v.push(!(sum as u8));
    v
}

/// Valid reply from `id` in `buf` -> (error byte, params).
fn parse(buf: &[u8], id: u8) -> Option<(u8, Vec<u8>)> {
    let mut i = 0;
    while i + 4 <= buf.len() {
        if buf[i] == 0xFF && buf[i + 1] == 0xFF {
            let (rid, ln) = (buf[i + 2], buf[i + 3] as usize);
            let end = i + 4 + ln;
            if end <= buf.len() && rid == id && ln >= 2 {
                let sum: u32 = buf[i + 2..end - 1].iter().map(|&b| b as u32).sum();
                if !(sum as u8) == buf[end - 1] { return Some((buf[i + 4], buf[i + 5..end - 1].to_vec())); }
            }
        }
        i += 1;
    }
    None
}

struct Bus { sp: Box<dyn serialport::SerialPort>, echo: Option<bool> }

impl Bus {
    /// Send a packet; the shared line echoes it back, so strip the echo before parsing the reply.
    fn xfer(&mut self, p: &[u8], id: u8, wait: Duration) -> Option<(u8, Vec<u8>)> {
        let _ = self.sp.clear(serialport::ClearBuffer::Input);
        self.sp.write_all(p).ok()?;
        let mut buf = Vec::new();
        let end = Instant::now() + wait;
        let mut tmp = [0u8; 64];
        while Instant::now() < end {
            match self.sp.read(&mut tmp) {
                Ok(n) if n > 0 => {
                    buf.extend_from_slice(&tmp[..n]);
                    let rest = if buf.starts_with(p) { &buf[p.len()..] } else { &buf[..] };
                    if parse(rest, id).is_some() { break; }
                }
                _ => {}
            }
        }
        let echoed = buf.starts_with(p);
        self.echo = Some(echoed);
        parse(if echoed { &buf[p.len()..] } else { &buf[..] }, id)
    }
    fn ping(&mut self, id: u8, wait_ms: u64) -> bool { self.xfer(&pkt(id, 0x01, &[]), id, Duration::from_millis(wait_ms)).is_some() }
    fn read(&mut self, id: u8, addr: u8, n: u8) -> Option<Vec<u8>> {
        self.xfer(&pkt(id, 0x02, &[addr, n]), id, Duration::from_millis(40)).map(|r| r.1).filter(|d| d.len() == n as usize)
    }
    fn write(&mut self, id: u8, addr: u8, data: &[u8]) -> bool {
        let mut params = vec![addr];
        params.extend_from_slice(data);
        self.xfer(&pkt(id, 0x03, &params), id, Duration::from_millis(40)).is_some()
    }
}

fn telemetry(bus: &mut Bus, id: u8) -> Option<(u16, i32, i32, f64, u8)> {
    let d = bus.read(id, 0x38, 8)?;
    let sgn = |v: u16, bit: u16| if v & bit != 0 { -((v & (bit - 1)) as i32) } else { v as i32 };
    Some((((d[0] as u16) << 8 | d[1] as u16) & 0x3FF, sgn((d[2] as u16) << 8 | d[3] as u16, 0x8000), sgn((d[4] as u16) << 8 | d[5] as u16, 0x400), d[6] as f64 / 10.0, d[7]))
}

pub fn spawn(cfg: ServoCfg) -> ServoHandle {
    let mut presets = cfg.presets.clone();
    if let Ok(t) = std::fs::read_to_string(crate::config::presets_path()) {
        if let Ok(m) = toml::from_str::<std::collections::BTreeMap<String, u16>>(&t) { presets.extend(m); }
    }
    let state = Arc::new(Mutex::new(ServoState {
        enabled: cfg.enabled, id: cfg.id, min_pos: cfg.min_pos, max_pos: cfg.max_pos, max_speed: cfg.max_speed, presets, ..Default::default()
    }));
    let (tx, rx) = mpsc::channel::<Cmd>();
    let h = ServoHandle { state: state.clone(), tx, cfg: cfg.clone() };
    if !cfg.enabled { return h; }
    std::thread::spawn(move || {
        loop {
            let sp = serialport::new(&cfg.port, cfg.baud).timeout(Duration::from_millis(5)).open();
            let mut bus = match sp {
                Ok(sp) => Bus { sp, echo: None },
                Err(e) => { state.lock().unwrap().error = e.to_string(); std::thread::sleep(Duration::from_secs(3)); continue; }
            };
            let mut last_ok = Instant::now() - Duration::from_secs(10);
            let mut armed = false;
            let mut pending: Option<Cmd> = None;
            loop {
                let mut cmds: Vec<Cmd> = pending.take().into_iter().collect();
                while let Ok(c) = rx.try_recv() { cmds.push(c); }
                {
                    for c in cmds {
                    match c {
                        Cmd::Arm => { armed = true; state.lock().unwrap().armed = true; eprintln!("servo: moves armed"); }
                        Cmd::Stop => { bus.write(cfg.id, 0x28, &[0]); armed = false; state.lock().unwrap().armed = false; eprintln!("servo: STOP, torque off"); }
                        Cmd::Scan => {
                            let found: Vec<u8> = (0u8..=253).filter(|&i| bus.ping(i, 6)).collect();
                            state.lock().unwrap().scan = Some(found);
                        }
                        Cmd::Preset(name, pos) => {
                            let mut s = state.lock().unwrap();
                            s.presets.insert(name, pos);
                            let body = toml::to_string(&s.presets).unwrap_or_default();
                            let _ = std::fs::write(crate::config::presets_path(), body);
                        }
                        Cmd::Move(pos, speed) if armed => {
                            // hold the current position first so torque-on can't snap to a stale target
                            if let Some((cur, ..)) = telemetry(&mut bus, cfg.id) {
                                bus.write(cfg.id, 0x2A, &[(cur >> 8) as u8, cur as u8, 0, 0, (speed >> 8) as u8, speed as u8]);
                            }
                            bus.write(cfg.id, 0x28, &[1]);
                            let ok = bus.write(cfg.id, 0x2A, &[(pos >> 8) as u8, pos as u8, 0, 0, (speed >> 8) as u8, speed as u8]);
                            eprintln!("servo: move to {pos} at {speed} steps/s -> {ok}");
                        }
                        Cmd::Move(..) => eprintln!("servo: move refused (not armed)"),
                    }
                    }
                }
                match telemetry(&mut bus, cfg.id) {
                    Some((pos, speed, load, volts, temp)) => {
                        last_ok = Instant::now();
                        let mut s = state.lock().unwrap();
                        s.present = true; s.error.clear(); s.echo = bus.echo; s.pos = pos; s.speed = speed; s.load = load; s.volts = volts; s.temp = temp;
                    }
                    None => {
                        let mut s = state.lock().unwrap();
                        s.echo = bus.echo;
                        if last_ok.elapsed() > Duration::from_secs(2) {
                            s.present = false;
                            s.error = match bus.echo { Some(false) => "no echo: data line not reaching pin 10".into(), _ => "no reply".into() };
                        }
                    }
                }
                // wake immediately when a command (e.g. STOP) arrives instead of finishing the sleep
                let wait = Duration::from_millis(if state.lock().unwrap().present { 200 } else { 1000 });
                if let Ok(c) = rx.recv_timeout(wait) { pending = Some(c); }
            }
        }
    });
    h
}
