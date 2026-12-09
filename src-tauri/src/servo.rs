// Waveshare SC09 / Feetech SCS-series serial bus servo on the Pi UART (half-duplex, shared TX/RX line).
// Protocol: FF FF ID LEN INSTR PARAMS CHK, checksum = ~(ID+LEN+INSTR+params), two-byte values HIGH byte first
// (potentiometer series). Verified against Waveshare's Communication Protocol User Manual worked examples.
//
// Safety: nothing is ever written until the UI has armed moves (after a confirmation). In manual mode the poll loop only
// READS. Detent mode (a smart-switch feel: lock into a few positions, nod to snap to the next) is a port of the loop tuned
// on hardware in tests/servo_detents.py: bad position readings are rejected, a stalled horn drops torque, and every exit
// path (STOP, leaving the mode, an error) frees the servo and restores the torque limit.
use crate::config::ServoCfg;
use serde::Serialize;
use std::{
    collections::{BTreeMap, HashMap, VecDeque},
    io::{Read, Write},
    sync::{mpsc, Arc, Mutex},
    time::{Duration, Instant},
};

#[derive(Serialize, Clone)]
pub struct Detent { pub name: String, pub pos: u16 }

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
    pub presets: BTreeMap<String, u16>,
    /// "manual" | "detents" | "teach"
    pub mode: String,
    pub detents: Vec<Detent>,
    pub detent_idx: usize,
    /// "locked" | "snap"
    pub detent_state: String,
    pub detent_err: i32,
    pub detent_tq: u16,
}

enum Cmd { Move(u16, u16), Stop, Arm, Scan, Preset(String, u16), Detents(bool), Teach(bool), Save(String), GotoDetent(usize) }

#[derive(Clone)]
pub struct ServoHandle { pub state: Arc<Mutex<ServoState>>, tx: mpsc::Sender<Cmd>, cfg: ServoCfg }

impl ServoHandle {
    pub fn snapshot(&self) -> ServoState { self.state.lock().unwrap().clone() }
    fn send(&self, c: Cmd) -> Result<(), String> { self.tx.send(c).map_err(|e| e.to_string()) }
    pub fn arm(&self) -> Result<(), String> { self.send(Cmd::Arm) }
    pub fn stop(&self) -> Result<(), String> { self.send(Cmd::Stop) }
    pub fn scan(&self) -> Result<(), String> { self.send(Cmd::Scan) }
    pub fn detents(&self, on: bool) -> Result<(), String> { self.send(Cmd::Detents(on)) }
    pub fn teach(&self, on: bool) -> Result<(), String> { self.send(Cmd::Teach(on)) }
    pub fn save(&self, name: String) -> Result<(), String> { self.send(Cmd::Save(name)) }
    pub fn goto_detent(&self, idx: usize) -> Result<(), String> { self.send(Cmd::GotoDetent(idx)) }
    pub fn mv(&self, pos: u16, speed: u16) -> Result<(), String> {
        if pos < self.cfg.min_pos || pos > self.cfg.max_pos { return Err(format!("position {pos} outside soft limits {}-{}", self.cfg.min_pos, self.cfg.max_pos)); }
        self.send(Cmd::Move(pos, speed.clamp(10, self.cfg.max_speed)))
    }
    pub fn preset(&self, name: String, pos: u16) -> Result<(), String> {
        // desk / user / parked from the Servo page, plus named camera positions from the Post-it page ("cam-…")
        let ok_name = !name.is_empty() && name.len() <= 24 && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-' || c == '_');
        if !ok_name { return Err("preset names: 1-24 of a-z 0-9 - _".into()); }
        let n = self.state.lock().unwrap().presets.len();
        if n >= 16 && !self.state.lock().unwrap().presets.contains_key(&name) { return Err("too many presets (16)".into()); }
        if pos < self.cfg.min_pos || pos > self.cfg.max_pos { return Err("outside soft limits".into()); }
        self.send(Cmd::Preset(name, pos))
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
    /// Target position (clamped to the servo's safe range: the pot is unreliable beyond it) at a speed in steps/s.
    fn goto(&mut self, id: u8, pos: i32, speed: f64) -> bool {
        let p = pos.clamp(30, 990) as u16;
        let sp = speed.clamp(10.0, 1500.0) as u16;
        self.write(id, 0x2A, &[(p >> 8) as u8, p as u8, 0, 0, (sp >> 8) as u8, sp as u8])
    }
    fn torque_limit(&mut self, id: u8, v: f64) -> bool {
        let v = v.clamp(50.0, 1000.0) as u16;
        self.write(id, 0x10, &[(v >> 8) as u8, v as u8])
    }
    /// Make the servo safe: torque off, torque limit back to 1000. Retries: this must not fail silently.
    fn release(&mut self, id: u8) -> bool {
        let (mut a, mut b) = (false, false);
        for _ in 0..6 {
            a = a || self.write(id, 0x28, &[0]);
            b = b || self.write(id, 0x10, &[0x03, 0xE8]);
            if a && b { break; }
            std::thread::sleep(Duration::from_millis(20));
        }
        a && b
    }
}

/// Plain-text servo log for debugging over SSH: tail -f /tmp/bench-servo.log (kiosk stderr is not captured).
fn slog(msg: &str) {
    use std::io::Write;
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open("/tmp/bench-servo.log") {
        let _ = writeln!(f, "{t:.2} {msg}");
    }
}

// Manual-mode position hold: the camera's weight leaves the horn a few degrees short of the target (the servo's own
// controller has a deadband and gives up under load). Once it has really stopped (HOLD_SETTLE after the last command and
// two still readings), re-aim by the remaining error, at most HOLD_TRIES times. No trim is carried between moves: the
// error depends on which way the horn arrived (friction), so a carried trim overshoots on the next move the other way.
const HOLD_TOL: i32 = 4;            // ~1.2°: smaller errors are left alone (correcting them just wobbles the camera)
const HOLD_MAX_TRIM: i32 = 40;
const HOLD_TRIES: u8 = 2;
const HOLD_SETTLE: Duration = Duration::from_millis(450);

fn telemetry(bus: &mut Bus, id: u8) -> Option<(u16, i32, i32, f64, u8)> {
    let d = bus.read(id, 0x38, 8)?;
    let sgn = |v: u16, bit: u16| if v & bit != 0 { -((v & (bit - 1)) as i32) } else { v as i32 };
    Some((((d[0] as u16) << 8 | d[1] as u16) & 0x3FF, sgn((d[2] as u16) << 8 | d[3] as u16, 0x8000), sgn((d[4] as u16) << 8 | d[5] as u16, 0x400), d[6] as f64 / 10.0, d[7]))
}

// ---- detents -----------------------------------------------------------------------------------------------------
// Tuned on hardware (tests/servo_detents.py). This servo is ~2x slower toward higher positions than lower ones at the same
// command, so the downward snap is capped to make a 90 degree snap take the same time both ways.
const LOCK_TQ: f64 = 450.0;
const SNAP_TQ: f64 = 1000.0;
const TRIGGER: f64 = 10.0;     // steps out of a detent that commit to the next one (with nod speed, or 2x if slow)
const V_NOD: f64 = 40.0;       // steps/s
const MAX_UP: f64 = 1000.0;
const MAX_DOWN: f64 = 500.0;
const MIN_SPEED: f64 = 250.0;
const EASE: f64 = 70.0;        // soft landing distance, steps
const LOCKOUT_MS: u64 = 150;
const LOAD_MAX: i32 = 900;
const KI: f64 = 8.0;
const TRIM_MAX: f64 = 25.0;
const KT: f64 = 150.0;
const TQ_TRIM_MAX: f64 = 350.0;
const NOTCH: f64 = 5.0;

fn smooth(x: f64) -> f64 { let x = x.clamp(0.0, 1.0); x * x * (3.0 - 2.0 * x) }

#[derive(PartialEq, Clone, Copy)]
enum DS { Locked, Snap }

struct Det {
    idx: usize, goal: i32, st: DS, snap_t0: Instant, arrived: u32, lock_until: Instant,
    trim: f64, tq_trim: f64, cur_tq: f64, mem: HashMap<usize, (f64, f64)>,
    hist: VecDeque<(Instant, u16)>, last_good: (Instant, u16), prev_edge: bool, bad: Vec<u16>, bad_since: Option<Instant>,
    blocked: Option<Instant>, gentle: bool, last_loop: Instant, warm_until: Instant,
}

fn default_detents() -> Vec<Detent> {
    [("forward", 205u16), ("down", 512), ("back", 819)].iter().map(|(n, p)| Detent { name: n.to_string(), pos: *p }).collect()
}

fn load_detents() -> Vec<Detent> {
    let Ok(text) = std::fs::read_to_string(crate::config::detents_path()) else { return default_detents() };
    let Ok(v) = text.parse::<toml::Value>() else { return default_detents() };
    let Some(t) = v.get("detents").and_then(|d| d.as_table()) else { return default_detents() };
    let mut out: Vec<Detent> = t.iter().filter_map(|(k, v)| v.as_integer().map(|p| Detent { name: k.clone(), pos: p.clamp(30, 990) as u16 })).collect();
    if out.len() < 2 { return default_detents(); }
    out.sort_by_key(|d| d.pos);
    out
}

fn save_detents(d: &[Detent]) {
    let body: String = d.iter().map(|x| format!("{} = {}\n", x.name, x.pos)).collect();
    let _ = std::fs::write(crate::config::detents_path(), format!("# written by the bench app (Servo page, teach mode)\n[detents]\n{body}"));
}

/// Take over the servo for detent mode: set the hold target to where the horn is NOW and read it back before torque comes on.
fn start_det(bus: &mut Bus, id: u8, dets: &[Detent], pos: u16) -> Result<Det, String> {
    bus.write(id, 0x28, &[0]);
    bus.torque_limit(id, LOCK_TQ);
    let idx = (0..dets.len()).min_by_key(|&i| (dets[i].pos as i32 - pos as i32).abs()).unwrap_or(0);
    let goal = dets[idx].pos as i32;
    let mut ok = false;
    for _ in 0..5 {
        if !bus.goto(id, goal, 100.0) { continue; }
        if let Some(b) = bus.read(id, 0x2A, 2) { if (((b[0] as i32) << 8 | b[1] as i32) - goal).abs() <= 1 { ok = true; break; } }
    }
    if !ok { bus.release(id); return Err("could not confirm the hold target on the servo".into()); }
    let gentle = (pos as i32 - goal).abs() > 30;     // not near a detent: glide to the nearest one first, slowly
    if gentle { bus.torque_limit(id, SNAP_TQ); }
    bus.write(id, 0x28, &[1]);
    let now = Instant::now();
    Ok(Det {
        idx, goal, st: if gentle { DS::Snap } else { DS::Locked }, snap_t0: now, arrived: 0, lock_until: now, trim: 0.0, tq_trim: 0.0,
        cur_tq: if gentle { SNAP_TQ } else { LOCK_TQ }, mem: HashMap::new(), hist: VecDeque::new(), last_good: (now, pos), prev_edge: false,
        bad: vec![], bad_since: None, blocked: None, gentle, last_loop: now, warm_until: now + Duration::from_millis(500),
    })
}

fn start_snap(bus: &mut Bus, id: u8, d: &mut Det, dets: &[Detent], to: usize, now: Instant) {
    d.mem.insert(d.idx, (d.trim, d.tq_trim));
    d.idx = to; d.goal = dets[to].pos as i32; d.st = DS::Snap; d.snap_t0 = now; d.arrived = 0; d.trim = 0.0; d.tq_trim = 0.0;
    bus.torque_limit(id, SNAP_TQ); d.cur_tq = SNAP_TQ;
}

/// One sample of the detent loop. Err = something is wrong: the caller frees the servo and leaves the mode.
fn step_det(bus: &mut Bus, id: u8, d: &mut Det, dets: &[Detent], pos: u16, load: i32, now: Instant) -> Result<(), String> {
    let edge = pos <= 25 || pos >= 1000;      // beyond the servo's own angle limits the pot reading is unreliable
    let dt_good = now.duration_since(d.last_good.0).as_secs_f64();
    if !edge && now > d.warm_until && (pos as f64 - d.last_good.1 as f64).abs() > 30.0 + 1800.0 * dt_good + if d.prev_edge { 80.0 } else { 0.0 } {
        d.bad.push(pos); if d.bad.len() > 5 { d.bad.remove(0); }
        let since = *d.bad_since.get_or_insert(now);
        if d.bad.len() == 5 && d.bad.iter().max().unwrap() - d.bad.iter().min().unwrap() <= 15 {   // consistent: the horn really is there
            let mut b = d.bad.clone(); b.sort(); d.last_good = (now, b[2]); d.bad.clear(); d.bad_since = None;
            return Ok(());
        }
        if now.duration_since(since).as_secs_f64() > 0.4 { return Err(format!("position readings jumping ({} -> {pos})", d.last_good.1)); }
        return Ok(());
    }
    d.bad.clear(); d.bad_since = None; d.last_good = (now, pos); d.prev_edge = edge;
    let dt = now.duration_since(d.last_loop).as_secs_f64().max(1e-3); d.last_loop = now;
    if edge { d.hist.clear(); } else { d.hist.push_back((now, pos)); while d.hist.len() > 4 { d.hist.pop_front(); } }
    let v = if d.hist.len() == 4 {
        let (t0, p0) = d.hist[0]; let el = now.duration_since(t0).as_secs_f64();
        if el > 0.0 { (pos as f64 - p0 as f64) / el } else { 0.0 }
    } else { 0.0 };
    // blocked = high drive AND not moving (a hard snap legitimately runs at full drive while it is moving)
    if load.abs() > LOAD_MAX && v.abs() < 40.0 {
        let since = *d.blocked.get_or_insert(now);
        if now.duration_since(since).as_secs_f64() > 0.5 { return Err(format!("load {load} with no movement: something is blocking it")); }
    } else { d.blocked = None; }

    let det_pos = dets[d.idx].pos as f64;
    let err = pos as f64 - det_pos;
    if d.st == DS::Locked {
        let dirn: i32 = if err > 0.0 { 1 } else { -1 };
        let ni = d.idx as i32 + dirn;
        let has_next = ni >= 0 && (ni as usize) < dets.len();
        let nod = v.abs() >= V_NOD && v * dirn as f64 > 0.0;
        if has_next && now > d.lock_until && !edge && err.abs() >= TRIGGER && (nod || err.abs() >= 2.0 * TRIGGER) {
            start_snap(bus, id, d, dets, ni as usize, now);                                  // one nod = one step
        } else {
            // integral trims remove drift (the servo's own loop is PD only); only while still and close, never fighting a nod
            let win = if has_next { 2.0 * TRIGGER - 2.0 } else { 25.0 };
            let settled = v.abs() < 40.0 && now > d.lock_until + Duration::from_millis(200);
            if settled && err.abs() <= win && err.abs() > NOTCH { d.trim = (d.trim - KI * err * dt).clamp(-TRIM_MAX, TRIM_MAX); }
            else if err.abs() > win { d.trim *= (1.0 - 3.0 * dt).max(0.0); }
            let want = (det_pos + d.trim).round() as i32;
            if want != d.goal { d.goal = want; bus.goto(id, d.goal, 300.0); }
            if settled && err.abs() > NOTCH && err.abs() <= win { d.tq_trim = (d.tq_trim + KT * (err.abs() - NOTCH) * dt).min(TQ_TRIM_MAX); }
            d.tq_trim *= (1.0 - (if err.abs() > NOTCH { 0.15 } else { 0.6 }) * dt).max(0.0);
            let want_tq = (LOCK_TQ + d.tq_trim).min(SNAP_TQ);
            if (want_tq - d.cur_tq).abs() >= 20.0 { bus.torque_limit(id, want_tq); d.cur_tq = want_tq; }
        }
    }
    if d.st == DS::Snap {
        let dist = (pos as f64 - d.goal as f64).abs();
        let vmax = if d.goal as f64 > pos as f64 { MAX_UP } else { MAX_DOWN };
        let spd = MIN_SPEED + (vmax - MIN_SPEED) * smooth(dist / EASE);
        bus.goto(id, d.goal, if d.gentle { spd.min(300.0) } else { spd });
        d.arrived = if dist <= 5.0 { d.arrived + 1 } else { 0 };
        let timeout = if d.gentle { 3.0 } else { 0.8 };
        if d.arrived >= 3 || now.duration_since(d.snap_t0).as_secs_f64() > timeout {
            let (t, q) = d.mem.get(&d.idx).copied().unwrap_or((0.0, 0.0));    // start from what this detent needed last time
            d.trim = t; d.tq_trim = q; d.st = DS::Locked; d.lock_until = now + Duration::from_millis(LOCKOUT_MS); d.gentle = false;
            d.goal = (dets[d.idx].pos as f64 + d.trim).round() as i32; bus.goto(id, d.goal, 300.0);
            d.cur_tq = (LOCK_TQ + d.tq_trim).min(SNAP_TQ); bus.torque_limit(id, d.cur_tq);
        }
    }
    Ok(())
}

pub fn spawn(cfg: ServoCfg) -> ServoHandle {
    let mut presets = cfg.presets.clone();
    if let Ok(t) = std::fs::read_to_string(crate::config::presets_path()) {
        if let Ok(m) = toml::from_str::<BTreeMap<String, u16>>(&t) { presets.extend(m); }
    }
    let state = Arc::new(Mutex::new(ServoState {
        enabled: cfg.enabled, id: cfg.id, min_pos: cfg.min_pos, max_pos: cfg.max_pos, max_speed: cfg.max_speed, presets,
        mode: "manual".into(), detents: load_detents(), detent_state: "locked".into(), ..Default::default()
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
            let id = cfg.id;
            let mut last_ok = Instant::now() - Duration::from_secs(10);
            let mut armed = false;
            let mut det: Option<Det> = None;
            let mut pending: Option<Cmd> = None;
            let (mut goal, mut trim, mut tries, mut gspeed, mut last_log): (Option<u16>, i32, u8, u16, Instant) = (None, 0, 0, 100, Instant::now());
            let (mut t_cmd, mut still): (Instant, u8) = (Instant::now(), 0);
            loop {
                let mut cmds: Vec<Cmd> = pending.take().into_iter().collect();
                while let Ok(c) = rx.try_recv() { cmds.push(c); }
                for c in cmds {
                    match c {
                        Cmd::Arm => { armed = true; state.lock().unwrap().armed = true; slog("armed"); }
                        Cmd::Stop => {
                            let ok = bus.release(id); det = None; armed = false;
                            let mut s = state.lock().unwrap(); s.armed = false; s.mode = "manual".into();
                            eprintln!("servo: STOP, torque off (restored: {ok})");
                        }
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
                        Cmd::Move(pos, speed) if armed && det.is_none() && state.lock().unwrap().mode == "manual" => {
                            // hold the current position first so torque-on can't snap to a stale target
                            if let Some((cur, ..)) = telemetry(&mut bus, id) {
                                bus.write(id, 0x2A, &[(cur >> 8) as u8, cur as u8, 0, 0, (speed >> 8) as u8, speed as u8]);
                            }
                            bus.write(id, 0x28, &[1]);
                            trim = 0;
                            let cmd = pos;
                            let ok = bus.write(id, 0x2A, &[(cmd >> 8) as u8, cmd as u8, 0, 0, (speed >> 8) as u8, speed as u8]);
                            goal = Some(pos); tries = 0; gspeed = speed; t_cmd = Instant::now(); still = 0;
                            slog(&format!("move goal {pos} cmd {cmd} (trim {trim}) speed {speed} -> {ok}"));
                        }
                        Cmd::Move(p, _) => slog(&format!("move {p} refused: armed {armed}, detents {}, mode {}", det.is_some(), state.lock().unwrap().mode)),
                        Cmd::Detents(true) if armed => {
                            let dets = state.lock().unwrap().detents.clone();
                            match telemetry(&mut bus, id) {
                                Some((pos, ..)) => match start_det(&mut bus, id, &dets, pos) {
                                    Ok(d) => { det = Some(d); let mut s = state.lock().unwrap(); s.mode = "detents".into(); s.error.clear(); eprintln!("servo: detents on"); }
                                    Err(e) => { state.lock().unwrap().error = format!("detents: {e}"); }
                                },
                                None => { state.lock().unwrap().error = "detents: no reply from the servo".into(); }
                            }
                        }
                        Cmd::Detents(true) => eprintln!("servo: detents refused (not armed)"),
                        Cmd::Detents(false) => {
                            let ok = bus.release(id); det = None;
                            state.lock().unwrap().mode = "manual".into();
                            eprintln!("servo: detents off (torque off, limit restored: {ok})");
                        }
                        Cmd::Teach(true) if armed => {
                            let ok = bus.release(id); det = None;     // free, so the horn can be moved by hand to each position
                            state.lock().unwrap().mode = "teach".into();
                            eprintln!("servo: teach mode (torque off, limit restored: {ok})");
                        }
                        Cmd::Teach(true) => eprintln!("servo: teach refused (not armed)"),
                        Cmd::Teach(false) => { state.lock().unwrap().mode = "manual".into(); }
                        Cmd::Save(name) => {
                            let mut s = state.lock().unwrap();
                            if s.mode == "teach" && ["forward", "down", "back"].contains(&name.as_str()) && s.present {
                                let pos = s.pos.clamp(30, 990);
                                s.detents.retain(|d| d.name != name);
                                s.detents.push(Detent { name, pos });
                                s.detents.sort_by_key(|d| d.pos);
                                save_detents(&s.detents);
                            }
                        }
                        Cmd::GotoDetent(i) => {
                            if let Some(d) = det.as_mut() {
                                let dets = state.lock().unwrap().detents.clone();
                                if i < dets.len() && i != d.idx { start_snap(&mut bus, id, d, &dets, i, Instant::now()); }
                            }
                        }
                    }
                }
                match telemetry(&mut bus, id) {
                    Some((pos, speed, load, volts, temp)) => {
                        last_ok = Instant::now();
                        let mut fail: Option<String> = None;
                        if let Some(d) = det.as_mut() {
                            let dets = state.lock().unwrap().detents.clone();
                            if let Err(e) = step_det(&mut bus, id, d, &dets, pos, load, Instant::now()) { fail = Some(e); }
                        }
                        if let Some(e) = fail.take() {
                            let ok = bus.release(id); det = None;
                            let mut s = state.lock().unwrap();
                            s.mode = "manual".into(); s.error = format!("detents stopped: {e}");
                            eprintln!("servo: detents stopped: {e} (released: {ok})");
                        }
                        // position hold (manual mode only, after the horn has stopped)
                        let manual = armed && det.is_none() && state.lock().unwrap().mode == "manual";
                        if !manual { goal = None; }
                        if let Some(g) = goal {
                            let err = g as i32 - pos as i32;
                            still = if speed.abs() < 3 { still.saturating_add(1) } else { 0 };
                            if t_cmd.elapsed() >= HOLD_SETTLE && still >= 2 {
                                if err.abs() <= HOLD_TOL {
                                    slog(&format!("settled goal {g} pos {pos} trim {trim}"));
                                    goal = None;
                                } else if tries < HOLD_TRIES {
                                    trim = (trim + err).clamp(-HOLD_MAX_TRIM, HOLD_MAX_TRIM);
                                    let cmd = (g as i32 + trim).clamp(30, 990) as u16;
                                    bus.write(id, 0x2A, &[(cmd >> 8) as u8, cmd as u8, 0, 0, (gspeed >> 8) as u8, gspeed as u8]);
                                    tries += 1; t_cmd = Instant::now(); still = 0;
                                    slog(&format!("hold goal {g} pos {pos} err {err} -> cmd {cmd} (trim {trim}, try {tries})"));
                                } else {
                                    slog(&format!("gave up goal {g} pos {pos} err {err} trim {trim} load {load}"));
                                    // Blocked (end stop or a cable): hold where it actually is instead of pushing on. A stalled
                                    // servo draws its stall current, browns out the Pi and glitches the camera.
                                    bus.write(id, 0x2A, &[(pos >> 8) as u8, pos as u8, 0, 0, (gspeed >> 8) as u8, gspeed as u8]);
                                    slog(&format!("blocked: holding at {pos}"));
                                    goal = None;
                                }
                            }
                        }
                        if armed && last_log.elapsed() > Duration::from_secs(2) {
                            last_log = Instant::now();
                            slog(&format!("tele pos {pos} speed {speed} load {load} {volts:.1}V {temp}C mode {}", state.lock().unwrap().mode));
                        }
                        let mut s = state.lock().unwrap();
                        s.present = true; s.echo = bus.echo; s.pos = pos; s.speed = speed; s.load = load; s.volts = volts; s.temp = temp;
                        if let Some(d) = det.as_ref() {
                            s.detent_idx = d.idx; s.detent_state = if d.st == DS::Snap { "snap".into() } else { "locked".into() };
                            s.detent_err = pos as i32 - s.detents[d.idx].pos as i32; s.detent_tq = d.cur_tq as u16;
                        }
                    }
                    None => {
                        let mut s = state.lock().unwrap();
                        s.echo = bus.echo;
                        if last_ok.elapsed() > Duration::from_secs(2) {
                            s.present = false; s.mode = "manual".into(); det = None;
                            s.error = match bus.echo { Some(false) => "no echo: data line not reaching pin 10".into(), _ => "no reply".into() };
                        }
                    }
                }
                // detents run at ~300 Hz; otherwise 5 Hz (1 Hz with no servo). A command (e.g. STOP) wakes the loop at once.
                let wait = if det.is_some() { Duration::from_millis(3) } else if state.lock().unwrap().present { Duration::from_millis(200) } else { Duration::from_secs(1) };
                if let Ok(c) = rx.recv_timeout(wait) { pending = Some(c); }
            }
        }
    });
    h
}
