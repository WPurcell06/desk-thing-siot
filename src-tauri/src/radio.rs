// TI CC2500 2.4 GHz transceiver over Linux spidev (4-wire), used as the transmitter for a BenQ ScreenBar Halo 2 lamp.
// The lamp's link is a Holtek BC5602 packet: preamble, 4-byte address, 9-bit PCF (length 6, PID 2, NO_ACK 1), payload, CRC-CCITT
// (poly 0x1021, start FFFF, over address+PCF+payload; BC5602 datasheet Rev 1.20). The CC2500 has no 9-bit header, so the frame is
// built here as raw bits: the first 16 bits (preamble + address byte 0) become the chip's sync word and the rest goes out as bytes.
// Register values and the frame format were worked out from the datasheets and from frames captured off the real remote; nothing is
// copied from the BenQ ScreenBar project (it has no licence). Power-on registers and the frame builder are checked by the tests below
// and by tests/halo2_tx.py --selftest.
//
// Safety: the app transmits ONLY after the user has armed it (hold-to-confirm in the UI) and only a frame at a time, at the power set
// in bench.toml (default -20 dBm). Nothing here receives; the lamp's ACKs are not listened for yet.
use crate::config::RadioCfg;
use serde::Serialize;
use std::{
    collections::VecDeque,
    fs::OpenOptions,
    io,
    os::unix::io::AsRawFd,
    sync::{mpsc, Arc, Mutex},
    time::{Duration, Instant},
};

const MAX_LOG: usize = 14;
const COPIES: u8 = 3;                     // each command goes out this many times, like the remote repeats its frames
const MAX_PAYLOAD: usize = 8;

#[derive(Serialize, Clone)]
pub struct LampLog { pub t: String, pub payload: String, pub pid: u8, pub copies: u8, pub ok: bool, pub note: String }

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
    pub b_min: u8, pub b_max: u8, pub ct_min: u8, pub ct_max: u8,
}

enum Cmd { Send(Vec<u8>) }

#[derive(Clone)]
pub struct RadioHandle { pub state: Arc<Mutex<RadioState>>, tx: mpsc::Sender<Cmd> }
impl RadioHandle {
    pub fn snapshot(&self) -> RadioState { self.state.lock().unwrap().clone() }
    pub fn arm(&self, on: bool) { self.state.lock().unwrap().armed = on; }
    pub fn send(&self, payload: Vec<u8>) -> Result<(), String> {
        if payload.is_empty() || payload.len() > MAX_PAYLOAD { return Err(format!("payload must be 1..{MAX_PAYLOAD} bytes")); }
        let s = self.state.lock().unwrap();
        if !s.enabled || !s.present { return Err("radio not ready".into()); }
        if !s.armed { return Err("transmit is not armed: hold the Arm button first".into()); }
        if s.busy { return Err("still sending the previous command".into()); }
        drop(s);
        self.tx.send(Cmd::Send(payload)).map_err(|e| e.to_string())
    }
}

// ---- frame building (pure functions, unit-tested) ----

fn crc16_ccitt(bits: &[u8]) -> u16 {
    let mut c: u16 = 0xFFFF;
    for &b in bits {
        let top = ((c >> 15) as u8 & 1) ^ b;
        c <<= 1;
        if top != 0 { c ^= 0x1021; }
    }
    c
}

fn bits_of(bytes: &[u8]) -> Vec<u8> { bytes.iter().flat_map(|b| (0..8).rev().map(move |i| (b >> i) & 1)).collect() }
fn push_n(v: &mut Vec<u8>, val: u32, n: u32) { for i in (0..n).rev() { v.push(((val >> i) & 1) as u8); } }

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
    let sync = [frame[..8].iter().fold(0u8, |a, b| a << 1 | b), frame[8..16].iter().fold(0u8, |a, b| a << 1 | b)];
    let mut rest = frame[16..].to_vec();
    while rest.len() % 8 != 0 { rest.push(0); }
    (sync, rest.chunks(8).map(|c| c.iter().fold(0u8, |a, b| a << 1 | b)).collect())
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

const SRES: u8 = 0x30; const STX: u8 = 0x35; const SIDLE: u8 = 0x36; const SFTX: u8 = 0x3B;
const PARTNUM: u8 = 0x30; const VERSION: u8 = 0x31; const MARCSTATE: u8 = 0x35;

fn configure(spi: &Spi, c: &RadioCfg) -> io::Result<()> {
    spi.strobe(SRES)?; std::thread::sleep(Duration::from_millis(20)); spi.strobe(SIDLE)?;
    let f = (c.freq_mhz as f64 * 1e6 * 65536.0 / 26e6).round() as u32;
    let a = c.addr();
    let (sync, _) = pack(&frame_bits(&a, 0, false, &[0]));
    // GFSK 125 kbaud (DRATE E12/M59), deviation ~165 kHz, 812 kHz filter, 16/16 sync word, fixed length, no CRC/whitening (we build those ourselves)
    let regs: &[(u8, u8)] = &[
        (0x00, 0x2E), (0x02, 0x2E), (0x03, 0x07), (0x04, sync[0]), (0x05, sync[1]), (0x06, 9), (0x07, 0x04), (0x08, 0x00), (0x09, 0x00), (0x0A, 0x00),
        (0x0B, 0x0A), (0x0C, 0x00), (0x0D, (f >> 16) as u8), (0x0E, (f >> 8) as u8), (0x0F, f as u8),
        (0x10, 0x0C), (0x11, 0x3B), (0x12, 0x12), (0x13, 0x22), (0x14, 0xF8), (0x15, 0x65), (0x16, 0x07),
        (0x17, 0x00), (0x18, 0x18),                                  // MCSM1: idle after TX; MCSM0: calibrate on idle -> TX
        (0x19, 0x1D), (0x1A, 0x1C), (0x1B, 0xC7), (0x1C, 0x00), (0x1D, 0xB0),
        (0x21, 0xB6), (0x22, 0x10), (0x23, 0xEA), (0x24, 0x0A), (0x25, 0x00), (0x26, 0x11), (0x29, 0x59), (0x2C, 0x88), (0x2D, 0x31), (0x2E, 0x0B),
    ];
    for (r, v) in regs { spi.write_reg(*r, *v)?; }
    spi.msg(&[0x3E, power_byte(c.power_dbm)], 0)?;                   // PATABLE[0]
    Ok(())
}

fn transmit(spi: &Spi, c: &RadioCfg, pid: u8, payload: &[u8]) -> Result<(), String> {
    let (sync, data) = pack(&frame_bits(&c.addr(), pid, false, payload));
    let e = |x: io::Error| x.to_string();
    spi.strobe(SIDLE).map_err(e)?;
    spi.write_reg(0x04, sync[0]).map_err(e)?; spi.write_reg(0x05, sync[1]).map_err(e)?; spi.write_reg(0x06, data.len() as u8).map_err(e)?;
    for copy in 0..COPIES {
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

pub fn spawn(cfg: RadioCfg) -> RadioHandle {
    let base = RadioState {
        enabled: cfg.enabled, address: cfg.addr().iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(" "), freq_mhz: cfg.freq_mhz, power_dbm: cfg.power_dbm,
        b_min: cfg.brightness_min, b_max: cfg.brightness_max, ct_min: cfg.ct_min, ct_max: cfg.ct_max, ..Default::default()
    };
    let state = Arc::new(Mutex::new(base.clone()));
    let (tx, rx) = mpsc::channel::<Cmd>();
    let h = RadioHandle { state: state.clone(), tx };
    if !cfg.enabled { return h; }
    std::thread::spawn(move || {
        let started = Instant::now();
        let mut log: VecDeque<LampLog> = VecDeque::new();
        let mut sent = 0u32; let mut pid = 0u8;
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
            loop {
                match chip(&spi) {
                    Ok(name) => {
                        if !configured {
                            match configure(&spi, &cfg) { Ok(()) => configured = true, Err(e) => { fail(format!("configuring the radio failed: {e}")); std::thread::sleep(Duration::from_secs(2)); continue; } }
                        }
                        let mut s = state.lock().unwrap();
                        if !s.present { eprintln!("radio: {name} ready"); }
                        s.present = true; s.error.clear(); s.chip = name;
                    }
                    Err(e) => { fail(e); configured = false; std::thread::sleep(Duration::from_secs(2)); continue; }
                }
                match rx.recv_timeout(Duration::from_millis(1000)) {
                    Ok(Cmd::Send(payload)) => {
                        state.lock().unwrap().busy = true;
                        pid = (pid + 1) & 3;
                        let r = transmit(&spi, &cfg, pid, &payload);
                        sent += 1;
                        let hex = payload.iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(" ");
                        eprintln!("radio: sent {hex} pid {pid} x{COPIES}: {}", r.as_ref().map(|_| "ok".to_string()).unwrap_or_else(|e| e.clone()));
                        log.push_front(LampLog { t: format!("{:.1}s", started.elapsed().as_secs_f32()), payload: hex, pid, copies: COPIES, ok: r.is_ok(), note: r.err().unwrap_or_default() });
                        log.truncate(MAX_LOG);
                        let mut s = state.lock().unwrap();
                        s.busy = false; s.sent = sent; s.pid = pid; s.log = log.iter().cloned().collect();
                    }
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => return,
                }
            }
        }
    });
    h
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

    fn hex(b: &[u8]) -> String { b.iter().map(|x| format!("{x:02x}")).collect() }
}
