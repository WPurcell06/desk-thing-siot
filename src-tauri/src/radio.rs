// TI CC2500 2.4 GHz transceiver over Linux spidev (4-wire), used to control a BenQ ScreenBar Halo 2 lamp and read its state.
// The lamp's link is a Holtek BC5602 packet: preamble, 4-byte address, 9-bit PCF (length 6, PID 2, NO_ACK 1), payload, CRC-CCITT
// (poly 0x1021, start FFFF, over address+PCF+payload; BC5602 datasheet Rev 1.20). The CC2500 has no 9-bit header, so frames are
// built here as raw bits: for commands the first 16 bits (preamble + address byte 0) become the chip's sync word and the rest goes out
// as bytes; for polls the whole frame goes out as raw bytes (no sync word) behind a run of alternating bits, and the chip then keeps
// receiving for the same number of bytes, which is the window in which the lamp's reply arrives.
// Register values and the frame format were worked out from the datasheets and from frames captured off the real remote; nothing is
// copied from the BenQ ScreenBar project (it has no licence). Tests below and tests/halo2_tx.py --selftest check the frame builder.
//
// Safety: commands transmit ONLY after the user has armed the app (hold-to-confirm in the UI), at the power set in bench.toml
// (default -20 dBm). Polls (FD 00 / FE 00 / FF 00, the queries the real controller sends all the time) need no arming: at start-up, after
// each command and every poll_secs they ask the lamp for brightness, colour and flags so the UI can show its real state.
use crate::config::RadioCfg;
use serde::Serialize;
use std::{
    collections::VecDeque,
    sync::atomic::{AtomicUsize, Ordering},
    fs::OpenOptions,
    io,
    os::unix::io::AsRawFd,
    sync::{mpsc, Arc, Mutex},
    time::{Duration, Instant},
};

const MAX_LOG: usize = 14;
const MAX_PAYLOAD: usize = 8;
const POLL_LEN: usize = 40;               // bytes out (alternating fill + the poll frame) and then bytes in: about 2.5 ms of listening

#[derive(Serialize, Clone)]
pub struct LampLog { pub t: String, pub payload: String, pub pid: u8, pub copies: u8, pub ok: bool, pub note: String }

/// The lamp's own report, from its replies to the polls. Values are on the same scale as the commands.
#[derive(Serialize, Clone, Default)]
pub struct LampState {
    pub known: bool,
    pub brightness: Option<u8>,   // reply to FD 00: FB <value>
    pub colour: Option<u8>,       // reply to FE 00: FC <value>
    pub flags: Option<u8>,        // reply to FF 00: FA <value>
    pub on: Option<bool>,         // flags bit 7: power
    pub front: Option<bool>,      // flags bit 3: front light selected (kept while the lamp is off)
    pub back: Option<bool>,       // flags bit 4: back light selected (kept while the lamp is off)
    pub polls: u32,
    pub age_s: f32,               // filled in by snapshot()
    pub error: String,
}

#[derive(Serialize, Clone, Default)]
pub struct RadioState {
    pub enabled: bool,
    pub present: bool,
    pub armed: bool,
    pub busy: bool,
    pub error: String,
    pub chip: String,
    pub sent: u32,
    pub pid: u8,
    pub address: String,
    pub freq_mhz: f32,
    pub power_dbm: i32,
    pub log: Vec<LampLog>,
    pub lamp: LampState,
    pub b_min: u8, pub b_max: u8, pub ct_min: u8, pub ct_max: u8,
    #[serde(skip)] pub polled_at: Option<Instant>,
}

enum Cmd { Send(Vec<u8>), Poll }

#[derive(Clone)]
pub struct RadioHandle { pub state: Arc<Mutex<RadioState>>, tx: mpsc::Sender<Cmd>, queued: Arc<AtomicUsize> }
impl RadioHandle {
    pub fn snapshot(&self) -> RadioState {
        let mut s = self.state.lock().unwrap().clone();
        s.lamp.age_s = s.polled_at.map(|t| t.elapsed().as_secs_f32()).unwrap_or(-1.0);
        s
    }
    pub fn arm(&self, on: bool) { self.state.lock().unwrap().armed = on; }
    pub fn send(&self, payload: Vec<u8>) -> Result<(), String> {
        if payload.is_empty() || payload.len() > MAX_PAYLOAD { return Err(format!("payload must be 1..{MAX_PAYLOAD} bytes")); }
        let s = self.state.lock().unwrap();
        if !s.enabled || !s.present { return Err("radio not ready".into()); }
        if !s.armed { return Err("transmit is not armed: hold the Arm button first".into()); }
        drop(s);                                                  // a command waits in the queue behind a poll in progress (under a second); it is never refused
        self.queued.fetch_add(1, Ordering::SeqCst);
        self.tx.send(Cmd::Send(payload)).map_err(|e| e.to_string())
    }
    /// A command from a trusted remote client (the MQTT bridge, only when bench.toml says [mqtt] commands = true): same queue, no touchscreen arming.
    pub fn send_trusted(&self, payload: Vec<u8>) -> Result<(), String> {
        if payload.is_empty() || payload.len() > MAX_PAYLOAD { return Err(format!("payload must be 1..{MAX_PAYLOAD} bytes")); }
        let s = self.state.lock().unwrap();
        if !s.enabled || !s.present { return Err("radio not ready".into()); }
        drop(s);
        self.queued.fetch_add(1, Ordering::SeqCst);
        self.tx.send(Cmd::Send(payload)).map_err(|e| e.to_string())
    }
    pub fn poll(&self) -> Result<(), String> {
        let s = self.state.lock().unwrap();
        if !s.enabled || !s.present { return Err("radio not ready".into()); }
        if s.busy { return Ok(()); }
        drop(s);
        self.tx.send(Cmd::Poll).map_err(|e| e.to_string())
    }
}

// ---- frame building and parsing (pure functions, unit-tested) ----

fn crc16_ccitt(bits: &[u8]) -> u16 {
    let mut c: u16 = 0xFFFF;
    for &b in bits {
        let top = (((c >> 15) as u8) & 1) ^ b;
        c <<= 1;
        if top != 0 { c ^= 0x1021; }
    }
    c
}

fn bits_of(bytes: &[u8]) -> Vec<u8> { bytes.iter().flat_map(|b| (0..8).rev().map(move |i| (b >> i) & 1)).collect() }
fn push_n(v: &mut Vec<u8>, val: u32, n: u32) { for i in (0..n).rev() { v.push(((val >> i) & 1) as u8); } }
fn to_u32(bits: &[u8]) -> u32 { bits.iter().fold(0u32, |a, b| a << 1 | *b as u32) }
fn bytes_of(bits: &[u8]) -> Vec<u8> {
    let mut b = bits.to_vec();
    while b.len() % 8 != 0 { b.push(0); }
    b.chunks(8).map(|c| c.iter().fold(0u8, |a, x| a << 1 | x)).collect()
}

/// Preamble + address + PCF + payload + CRC as a bit string (MSB first), exactly as the BC5602 puts it on air.
pub fn frame_bits(addr: &[u8; 4], pid: u8, no_ack: bool, payload: &[u8]) -> Vec<u8> {
    let mut body = bits_of(addr);
    push_n(&mut body, payload.len() as u32, 6);
    push_n(&mut body, (pid & 3) as u32, 2);
    body.push(no_ack as u8);
    body.extend(bits_of(payload));
    let crc = crc16_ccitt(&body);
    let mut out = bits_of(&[if addr[0] & 0x80 == 0 { 0x55 } else { 0xAA }]);        // chosen by the first transmitted address bit
    out.extend(&body);
    push_n(&mut out, crc as u32, 16);
    out
}

/// The CC2500 sends its own 0xAA fill, a 16-bit sync word, then whole bytes. Use the first 16 frame bits as the sync word.
pub fn pack(frame: &[u8]) -> ([u8; 2], Vec<u8>) {
    let sync = [to_u32(&frame[..8]) as u8, to_u32(&frame[8..16]) as u8];
    (sync, bytes_of(&frame[16..]))
}

#[derive(Debug, PartialEq)]
pub struct Reply { pub len: usize, pub pid: u8, pub no_ack: bool, pub payload: Vec<u8> }

/// Complete, CRC-valid frames for `addr` anywhere in a raw demodulated stream, at every bit offset. The preamble is not required: the first
/// bits of a reply are damaged while the receiver settles, and the CRC (over address + PCF + payload) vouches for the frame.
pub fn find_frames(data: &[u8], addr: &[u8; 4]) -> Vec<Reply> {
    let (s, a) = (bits_of(data), bits_of(addr));
    let mut out = vec![];
    let mut i = 0;
    while i + 32 + 9 <= s.len() {
        if s[i..i + 32] == a[..] {
            let j = i + 32;
            let n = to_u32(&s[j..j + 6]) as usize;
            let end = j + 9 + 8 * n + 16;
            if n <= 32 && end <= s.len() && crc16_ccitt(&s[i..j + 9 + 8 * n]) == to_u32(&s[end - 16..end]) as u16 {
                out.push(Reply { len: n, pid: to_u32(&s[j + 6..j + 8]) as u8, no_ack: s[j + 8] == 1, payload: s[j + 9..j + 9 + 8 * n].chunks(8).map(|c| to_u32(c) as u8).collect() });
            }
        }
        i += 1;
    }
    out
}

/// The lamp's FLAGS word (reply FA xx to the FF 00 poll), decoded from the state-script run on 2026-10-29:
/// bit 7 = powered on, bit 4 = back light, bit 3 = front light (OFF 78 / 68, FRONT E8, BACK F0, BOTH F8). The light bits keep their value while the lamp is off.
pub fn decode_flags(v: u8) -> (bool, bool, bool) { (v & 0x80 != 0, v & 0x08 != 0, v & 0x10 != 0) }

/// What a command should make the lamp report afterwards, so the app can confirm it landed and resend if not.
#[derive(Debug, PartialEq)]
pub enum Expect { Lights { on: bool, front: Option<bool>, back: Option<bool> }, Brightness(u8) }

pub fn expectation(payload: &[u8]) -> Option<Expect> {
    match payload {
        [0x43, _] => Some(Expect::Lights { on: false, front: None, back: None }),
        [0xC2, _] => Some(Expect::Lights { on: true, front: Some(true), back: Some(false) }),
        [0x83, _] => Some(Expect::Lights { on: true, front: Some(false), back: Some(true) }),
        [0xC3, _] => Some(Expect::Lights { on: true, front: Some(true), back: Some(true) }),
        [0xC4, b] | [0xC5, b] | [0xC6, b] => Some(Expect::Brightness(*b)),
        _ => None,
    }
}

impl Expect {
    pub fn met(&self, l: &LampState) -> bool {
        match self {
            Expect::Lights { on, front, back } => l.on == Some(*on) && front.map_or(true, |f| l.front == Some(f)) && back.map_or(true, |b| l.back == Some(b)),
            Expect::Brightness(b) => l.brightness == Some(*b),
        }
    }
}

fn power_byte(dbm: i32) -> u8 {                                   // TI CC2500 datasheet Table 31 (nearest entry at or below)
    match dbm { i32::MIN..=-30 => 0x50, -29..=-20 => 0x46, -19..=-12 => 0xC6, -11..=-6 => 0x7F, -5..=-2 => 0xBB, _ => 0xFE }
}

// ---- SPI ----

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct XferC { tx_buf: u64, rx_buf: u64, len: u32, speed_hz: u32, delay_usecs: u16, bits_per_word: u8, cs_change: u8, tx_nbits: u8, rx_nbits: u8, word_delay_usecs: u8, pad: u8 }

struct Spi { f: std::fs::File, speed: u32 }

impl Spi {
    fn open(c: &RadioCfg) -> io::Result<Spi> {
        let f = OpenOptions::new().read(true).write(true).open(format!("/dev/spidev{}.{}", c.spi_bus, c.cs))?;
        let fd = f.as_raw_fd();
        let (mode, bits, speed) = (0u8, 8u8, c.speed_hz.min(2_000_000));    // SPI mode 0, 4-wire
        unsafe {
            if libc::ioctl(fd, 0x40016B01, &mode) < 0 { return Err(io::Error::last_os_error()); }
            if libc::ioctl(fd, 0x40016B03, &bits) < 0 { return Err(io::Error::last_os_error()); }
            if libc::ioctl(fd, 0x40046B04, &speed) < 0 { return Err(io::Error::last_os_error()); }
        }
        Ok(Spi { f, speed })
    }
    /// One chip-select cycle, full duplex: clock out `tx`, then `nread` more bytes; returns the bytes read after the header.
    fn msg(&self, tx: &[u8], nread: usize) -> io::Result<Vec<u8>> {
        let mut txb = tx.to_vec();
        txb.resize(tx.len() + nread, 0);
        let mut rxb = vec![0u8; txb.len()];
        let x = XferC { tx_buf: txb.as_ptr() as u64, rx_buf: rxb.as_mut_ptr() as u64, len: txb.len() as u32, speed_hz: self.speed, ..Default::default() };
        let req: libc::c_ulong = (1 << 30) | (32 << 16) | (0x6B << 8);
        if unsafe { libc::ioctl(self.f.as_raw_fd(), req, &x) } < 0 { return Err(io::Error::last_os_error()); }
        Ok(rxb[tx.len()..].to_vec())
    }
    fn strobe(&self, s: u8) -> io::Result<()> { self.msg(&[s], 0).map(|_| ()) }
    fn write_reg(&self, a: u8, v: u8) -> io::Result<()> { self.msg(&[a, v], 0).map(|_| ()) }
    fn status(&self, a: u8) -> io::Result<u8> { Ok(self.msg(&[0xC0 | a], 1)?[0]) }          // status registers need the burst bit
}

const SRES: u8 = 0x30; const STX: u8 = 0x35; const SIDLE: u8 = 0x36; const SFRX: u8 = 0x3A; const SFTX: u8 = 0x3B;
const PARTNUM: u8 = 0x30; const VERSION: u8 = 0x31; const MARCSTATE: u8 = 0x35; const RXBYTES: u8 = 0x3B;
const PKTLEN: u8 = 0x06; const MDMCFG2: u8 = 0x12; const MCSM1: u8 = 0x17;

fn configure(spi: &Spi, c: &RadioCfg) -> io::Result<()> {
    spi.strobe(SRES)?; std::thread::sleep(Duration::from_millis(20)); spi.strobe(SIDLE)?;
    let f = (c.freq_mhz as f64 * 1e6 * 65536.0 / 26e6).round() as u32;
    let (sync, _) = pack(&frame_bits(&c.addr(), 0, false, &[0]));
    // GFSK 125 kbaud (DRATE E12/M59), deviation ~165 kHz, 812 kHz filter, 16/16 sync word, fixed length, no CRC/whitening (we build those ourselves)
    let regs: &[(u8, u8)] = &[
        (0x00, 0x2E), (0x02, 0x2E), (0x03, 0x07), (0x04, sync[0]), (0x05, sync[1]), (PKTLEN, 9), (0x07, 0x04), (0x08, 0x00), (0x09, 0x00), (0x0A, 0x00),
        (0x0B, 0x0A), (0x0C, 0x00), (0x0D, (f >> 16) as u8), (0x0E, (f >> 8) as u8), (0x0F, f as u8),
        (0x10, 0x0C), (0x11, 0x3B), (MDMCFG2, 0x12), (0x13, 0x22), (0x14, 0xF8), (0x15, 0x65), (0x16, 0x07),
        (MCSM1, 0x00), (0x18, 0x18),                                 // MCSM1: idle after TX; MCSM0: calibrate on idle -> TX
        (0x19, 0x1D), (0x1A, 0x1C), (0x1B, 0xC7), (0x1C, 0x00), (0x1D, 0xB0),
        (0x21, 0xB6), (0x22, 0x10), (0x23, 0xEA), (0x24, 0x0A), (0x25, 0x00), (0x26, 0x11), (0x29, 0x59), (0x2C, 0x88), (0x2D, 0x31), (0x2E, 0x0B),
    ];
    for (r, v) in regs { spi.write_reg(*r, *v)?; }
    spi.msg(&[0x3E, power_byte(c.power_dbm)], 0)?;                   // PATABLE[0]
    Ok(())
}

fn transmit(spi: &Spi, c: &RadioCfg, pid: u8, payload: &[u8], copies: u8) -> Result<(), String> {
    let (sync, data) = pack(&frame_bits(&c.addr(), pid, false, payload));
    let e = |x: io::Error| x.to_string();
    spi.strobe(SIDLE).map_err(e)?;
    spi.write_reg(MDMCFG2, 0x12).map_err(e)?; spi.write_reg(MCSM1, 0x00).map_err(e)?;          // sync-word mode, idle after TX (a poll changes both)
    spi.write_reg(0x04, sync[0]).map_err(e)?; spi.write_reg(0x05, sync[1]).map_err(e)?; spi.write_reg(PKTLEN, data.len() as u8).map_err(e)?;
    for copy in 0..copies {
        spi.strobe(SIDLE).map_err(e)?; spi.strobe(SFTX).map_err(e)?;
        let mut fifo = vec![0x7F]; fifo.extend(&data);                // burst write to the TX FIFO
        spi.msg(&fifo, 0).map_err(e)?;
        spi.strobe(STX).map_err(e)?;
        let t0 = Instant::now();
        loop {                                                        // wait for the chip to fall back to IDLE (0x01) when the frame is out
            std::thread::sleep(Duration::from_millis(2));
            if spi.status(MARCSTATE).map_err(e)? & 0x1F == 0x01 { break; }
            if t0.elapsed() > Duration::from_millis(60) { return Err(format!("copy {} never finished (chip stuck in TX/calibrate)", copy + 1)); }
        }
        std::thread::sleep(Duration::from_millis(8));
    }
    Ok(())
}

/// Send one poll frame and return the lamp's CRC-valid replies heard in the 2.5 ms straight after it.
fn poll_once(spi: &Spi, c: &RadioCfg, pid: u8, which: u8) -> Result<Vec<Reply>, String> {
    let e = |x: io::Error| x.to_string();
    let fb = bytes_of(&frame_bits(&c.addr(), pid, false, &[which, 0x00]));
    let mut data = vec![0xAA; POLL_LEN - fb.len()];                   // long alternating fill, then the frame; the chip then receives POLL_LEN bytes
    data.extend(fb);
    spi.strobe(SIDLE).map_err(e)?;
    spi.write_reg(MDMCFG2, 0x10).map_err(e)?; spi.write_reg(MCSM1, 0x0F).map_err(e)?; spi.write_reg(PKTLEN, POLL_LEN as u8).map_err(e)?;   // GFSK, no sync word; TX -> RX
    spi.strobe(SFRX).map_err(e)?; spi.strobe(SFTX).map_err(e)?;
    let mut fifo = vec![0x7F]; fifo.extend(&data);
    spi.msg(&fifo, 0).map_err(e)?;
    spi.strobe(STX).map_err(e)?;
    let t0 = Instant::now();
    let got = loop {
        std::thread::sleep(Duration::from_micros(500));
        let rb = spi.status(RXBYTES).map_err(e)?;
        if rb & 0x80 != 0 { break None; }
        if (rb & 0x7F) as usize >= POLL_LEN + 2 { break Some(spi.msg(&[0xFF], POLL_LEN + 2).map_err(e)?); }
        if t0.elapsed() > Duration::from_millis(80) { break None; }
    };
    spi.strobe(SIDLE).map_err(e)?;
    spi.write_reg(MDMCFG2, 0x12).map_err(e)?; spi.write_reg(MCSM1, 0x00).map_err(e)?;
    Ok(got.map(|d| find_frames(&d[..POLL_LEN], &c.addr())).unwrap_or_default())
}

/// Ask for brightness (FD), colour (FE) and flags (FF); each is answered by a 2-byte frame whose first byte is FB / FC / FA.
fn poll_state(spi: &Spi, c: &RadioCfg, pid: &mut u8, prev: &LampState) -> LampState {
    let mut s = LampState { polls: prev.polls + 1, ..prev.clone() };
    let mut heard = 0;
    for (which, expect) in [(0xFDu8, 0xFBu8), (0xFE, 0xFC), (0xFF, 0xFA)] {
        for _attempt in 0..3 {
            *pid = (*pid + 1) & 3;
            match poll_once(spi, c, *pid, which) {
                Ok(frames) => {
                    if let Some(r) = frames.iter().find(|r| r.no_ack && r.len == 2 && r.payload[0] == expect) {
                        let v = Some(r.payload[1]);
                        match expect {
                            0xFB => s.brightness = v,
                            0xFC => s.colour = v,
                            _ => { s.flags = v; let (on, front, back) = decode_flags(r.payload[1]); s.on = Some(on); s.front = Some(front); s.back = Some(back); }
                        }
                        heard += 1;
                        break;
                    }
                }
                Err(e) => { s.error = e; return s; }
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }
    s.known = s.known || heard > 0;
    s.error = if heard == 0 { "no reply to the polls (is the lamp powered and in range?)".into() } else { String::new() };
    s
}

pub fn spawn(cfg: RadioCfg) -> RadioHandle {
    let base = RadioState {
        enabled: cfg.enabled, address: cfg.addr().iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(" "), freq_mhz: cfg.freq_mhz, power_dbm: cfg.power_dbm,
        b_min: cfg.brightness_min, b_max: cfg.brightness_max, ct_min: cfg.ct_min, ct_max: cfg.ct_max, ..Default::default()
    };
    let state = Arc::new(Mutex::new(base.clone()));
    let (tx, rx) = mpsc::channel::<Cmd>();
    let queued = Arc::new(AtomicUsize::new(0));
    let h = RadioHandle { state: state.clone(), tx, queued: queued.clone() };
    if !cfg.enabled { return h; }
    std::thread::spawn(move || {
        let started = Instant::now();
        let mut log: VecDeque<LampLog> = VecDeque::new();
        let mut sent = 0u32; let mut pid = 0u8;
        let mut lamp = LampState::default();
        loop {
            let fail = |msg: String| {
                let mut s = state.lock().unwrap();
                if s.error != msg { eprintln!("radio: {msg}"); }
                s.present = false; s.busy = false; s.error = msg;
            };
            let spi = match Spi::open(&cfg) {
                Ok(s) => s,
                Err(e) => { fail(format!("cannot open /dev/spidev{}.{}: {e}", cfg.spi_bus, cfg.cs)); std::thread::sleep(Duration::from_secs(3)); continue; }
            };
            let chip = |spi: &Spi| -> Result<String, String> {
                let (p, v) = (spi.status(PARTNUM).map_err(|e| e.to_string())?, spi.status(VERSION).map_err(|e| e.to_string())?);
                if p == 0x80 { Ok(format!("CC2500 v{v:02X}")) } else if p == 0 || p == 0xFF { Err("no answer from the radio (check wiring and 3V3)".into()) } else { Err(format!("unexpected chip PARTNUM {p:02X}")) }
            };
            let mut configured = false;
            let mut next_poll = Instant::now();                       // poll as soon as the radio is up
            let mut second_read: Option<Instant> = None;
            loop {
                match chip(&spi) {
                    Ok(name) => {
                        if !configured {
                            match configure(&spi, &cfg) { Ok(()) => { configured = true; next_poll = Instant::now(); } Err(e) => { fail(format!("configuring the radio failed: {e}")); std::thread::sleep(Duration::from_secs(2)); continue; } }
                        }
                        let mut s = state.lock().unwrap();
                        if !s.present { eprintln!("radio: {name} ready"); }
                        s.present = true; s.error.clear(); s.chip = name;
                    }
                    Err(e) => { fail(e); configured = false; std::thread::sleep(Duration::from_secs(2)); continue; }
                }
                let mut do_poll = false;
                match rx.recv_timeout(Duration::from_millis(500)) {
                    Ok(Cmd::Send(payload)) => {
                        queued.fetch_sub(1, Ordering::SeqCst);
                        state.lock().unwrap().busy = true;
                        pid = (pid + 1) & 3;
                        let toggles = payload.first() == Some(&0xE1);            // Auto brightness frames may toggle: send once, never repeat or verify
                        let copies = if toggles { 1 } else { cfg.tx_copies.max(1) };
                        let mut r = transmit(&spi, &cfg, pid, &payload, copies);
                        sent += 1;
                        // Closed loop: read the lamp back and resend (up to 3 tries) until it reports what the command should have done. While more commands are
                        // waiting (a slider being dragged) only the last one is checked.
                        let mut tries = 1; let mut verdict = String::new();
                        if r.is_ok() {
                            if let Some(exp) = expectation(&payload).filter(|_| !toggles && cfg.verify_tries > 0) {
                                loop {
                                    if queued.load(Ordering::SeqCst) > 0 { verdict = "superseded".into(); break; }
                                    std::thread::sleep(Duration::from_millis(350));
                                    lamp = poll_state(&spi, &cfg, &mut pid, &lamp);
                                    { let mut s = state.lock().unwrap(); s.lamp = lamp.clone(); s.polled_at = Some(Instant::now()); }
                                    if exp.met(&lamp) { verdict = if tries == 1 { "lamp confirmed".into() } else { format!("lamp confirmed after {tries} tries") }; break; }
                                    if tries >= cfg.verify_tries.max(1) { verdict = format!("lamp did NOT confirm after {tries} {}", if tries == 1 { "try" } else { "tries" }); break; }
                                    pid = (pid + 1) & 3; tries += 1;
                                    r = transmit(&spi, &cfg, pid, &payload, copies);
                                    if r.is_err() { break; }
                                }
                            }
                        }
                        let hex = payload.iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(" ");
                        let note = r.as_ref().err().cloned().unwrap_or(verdict.clone());
                        eprintln!("radio: sent {hex} pid {pid} x{copies}: {}", if note.is_empty() { "ok".to_string() } else { note.clone() });
                        let ok = r.is_ok() && !verdict.contains("NOT");
                        log.push_front(LampLog { t: format!("{:.1}s", started.elapsed().as_secs_f32()), payload: hex, pid, copies, ok, note });
                        log.truncate(MAX_LOG);
                        { let mut s = state.lock().unwrap(); s.busy = false; s.sent = sent; s.pid = pid; s.log = log.iter().cloned().collect(); }
                        if cfg.verify_tries > 0 { next_poll = Instant::now() + Duration::from_millis(1500); second_read = None; }
                        else { next_poll = Instant::now() + Duration::from_millis(400); second_read = Some(Instant::now() + Duration::from_millis(1800)); }   // plain read-back, no judging
                    }
                    Ok(Cmd::Poll) => do_poll = true,
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => return,
                }
                if cfg.poll_secs > 0 && Instant::now() >= next_poll { do_poll = true; }
                if let Some(t) = second_read { if Instant::now() >= t { do_poll = true; second_read = None; } }
                if do_poll && configured {
                    state.lock().unwrap().busy = true;
                    lamp = poll_state(&spi, &cfg, &mut pid, &lamp);
                    eprintln!("radio: lamp brightness {:?} colour {:?} flags {:?} {}", lamp.brightness, lamp.colour, lamp.flags, lamp.error);
                    { let mut s = state.lock().unwrap(); s.busy = false; s.lamp = lamp.clone(); s.polled_at = Some(Instant::now()); }
                    next_poll = Instant::now() + Duration::from_secs(cfg.poll_secs.max(2) as u64);
                }
            }
        }
    });
    h
}

/// Test helper: a handle with no radio behind it; the payloads of every command that would be transmitted come out of the receiver.
#[cfg(test)]
pub fn test_handle(state: RadioState) -> (RadioHandle, mpsc::Receiver<Vec<u8>>) {
    let (tx, rx) = mpsc::channel::<Cmd>();
    let (out_tx, out_rx) = mpsc::channel();
    std::thread::spawn(move || while let Ok(c) = rx.recv() { if let Cmd::Send(p) = c { let _ = out_tx.send(p); } });
    (RadioHandle { state: Arc::new(Mutex::new(state)), tx, queued: Arc::new(AtomicUsize::new(0)) }, out_rx)
}

#[cfg(test)]
mod tests {
    use super::*;
    const ADDR: [u8; 4] = [0x32, 0x96, 0x48, 0xB0];

    fn crc_of(pid: u8, no_ack: bool, payload: &[u8]) -> u16 { let f = frame_bits(&ADDR, pid, no_ack, payload); f[f.len() - 16..].iter().fold(0u16, |a, b| a << 1 | *b as u16) }

    #[test]
    fn crcs_match_frames_captured_from_the_real_lamp() {
        assert_eq!(crc_of(2, false, &[0xC5, 0xAB]), 0xA061);
        assert_eq!(crc_of(1, true, &[]), 0x14AF);
        assert_eq!(crc_of(3, false, &[0xC5, 0xAD]), 0xAEC7);
        assert_eq!(crc_of(0, true, &[]), 0x34ED);
    }

    #[test]
    fn frame_layout_and_packing() {
        let f = frame_bits(&ADDR, 2, false, &[0xC5, 0xBF]);
        assert_eq!(f.len(), 8 + 32 + 9 + 16 + 16);
        let (sync, data) = pack(&f);
        assert_eq!(sync, [0x55, 0x32]);                                   // preamble + first address byte
        assert_eq!(&data[..3], &[0x96, 0x48, 0xB0]);
        assert_eq!(data.len(), 9);                                        // matches the Python tool: 9 data bytes for a 2-byte payload
        assert_eq!(hex(&data), "9648b00a62dff96a00".to_string());       // same bytes `halo2_tx.py --dry-run --payload c5bf --pid 2` printed
    }

    #[test]
    fn preamble_follows_the_first_address_bit() {
        assert_eq!(pack(&frame_bits(&[0xE2, 0x08, 0x00, 0xB0], 0, false, &[1])).0[0], 0xAA);
        assert_eq!(pack(&frame_bits(&ADDR, 0, false, &[1])).0[0], 0x55);
    }

    #[test]
    fn finds_a_reply_at_any_bit_offset_even_with_a_damaged_preamble() {
        // the lamp's real replies, as captured: FD 00 -> FB FE, FE 00 -> FC 64, FF 00 -> FA F8 (frames built here, then shifted and corrupted at the front)
        for (payload, pid) in [([0xFBu8, 0xFEu8], 2u8), ([0xFC, 0x64], 0), ([0xFA, 0xF8], 2)] {
            for shift in 0..8 {
                let mut bits = [1u8, 1, 1, 0, 1, 1, 0, 0, 1, 0, 1, 1][..shift + 3].to_vec();      // junk before the frame
                let f = frame_bits(&ADDR, pid, true, &payload);
                bits.extend(&f[5..]);                                                 // preamble damaged: its first 5 bits are missing
                bits.extend([0, 1, 1, 0, 1]);
                let got = find_frames(&bytes_of(&bits), &ADDR);
                assert_eq!(got, vec![Reply { len: 2, pid, no_ack: true, payload: payload.to_vec() }], "shift {shift}");
            }
        }
    }

    #[test]
    fn flags_decode_matches_the_state_script_run() {
        // real replies from tests/halo2_state.py: (flags, on, front, back)
        for (v, want) in [(0x78u8, (false, true, true)), (0x68, (false, true, false)), (0xE8, (true, true, false)), (0xF0, (true, false, true)), (0xF8, (true, true, true))] {
            assert_eq!(decode_flags(v), want, "flags {v:02X}");
        }
    }

    #[test]
    fn commands_know_what_the_lamp_should_report() {
        let mut l = LampState::default();
        let (on, front, back) = decode_flags(0xE8); l.on = Some(on); l.front = Some(front); l.back = Some(back); l.brightness = Some(0x80);
        assert!(expectation(&[0xC2, 0x20]).unwrap().met(&l));       // front only, on
        assert!(!expectation(&[0xC3, 0x20]).unwrap().met(&l));      // both is not what it reports
        assert!(!expectation(&[0x43, 0x3A]).unwrap().met(&l));
        assert!(expectation(&[0xC4, 0x80]).unwrap().met(&l));
        assert_eq!(expectation(&[0xE1, 0x01]), None);               // Auto: nothing to verify yet
    }

    #[test]
    fn rejects_a_frame_with_a_bad_crc() {
        let mut f = frame_bits(&ADDR, 1, true, &[0xFB, 0x10]);
        let n = f.len(); f[n - 3] ^= 1;
        assert!(find_frames(&bytes_of(&f), &ADDR).is_empty());
    }

    fn hex(b: &[u8]) -> String { b.iter().map(|x| format!("{x:02x}")).collect() }
}
