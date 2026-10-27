// Holtek BM5602-60-1 (BC5602 inside) 2.4 GHz radio over Linux spidev. READ-ONLY apart from a short whitelist of pin-config
// registers (IO1-IO3) that the UI asks the user to confirm. It NEVER transmits: the chip-enable register, FIFOs and strobe
// commands are not reachable from here.
// Protocol and register defaults: Holtek BC5602 datasheet Rev 1.20 (write 01 A5..A0, read 11 A5..A0, 0x9F = read chip
// version, 3 bytes, SPI mode 0, 3-wire via SDIO or 4-wire with SDO on a GIO pin). Written from the datasheet, not copied from
// the BenQ ScreenBar project (which has no licence).
use crate::config::RadioCfg;
use serde::Serialize;
use std::{
    fs::OpenOptions,
    io,
    os::unix::io::AsRawFd,
    sync::{mpsc, Arc, Mutex},
    time::Duration,
};

/// (address, name, power-on value, volatile?)
const REGS: &[(u8, &str, u8, bool)] = &[
    (0x00, "CFG1", 0x00, false), (0x01, "RC1", 0x90, true), (0x03, "MASK", 0x00, false), (0x04, "IRQ1", 0x0E, true), (0x05, "STATUS", 0x11, true),
    (0x06, "IO1", 0x40, false), (0x07, "IO2", 0x00, false), (0x08, "IO3", 0x7F, false), (0x09, "PKT1", 0x20, false), (0x0A, "PKT2", 0x36, false),
    (0x0B, "PKT3", 0x00, false), (0x0C, "PKT4", 0x00, true), (0x10, "RFCH", 0x02, false), (0x11, "DM1", 0xC0, false), (0x13, "RT1", 0x03, false),
    (0x14, "RT2", 0x00, true), (0x15, "CE", 0x00, false),
];
/// Registers the UI may write (with the user's confirmation): the GIO pin configuration only.
const WRITABLE: &[u8] = &[0x06, 0x07, 0x08];

#[derive(Serialize, Clone)]
pub struct Reg { pub addr: u8, pub name: String, pub value: u8, pub reset: u8, pub volatile: bool, pub matches: bool }

#[derive(Serialize, Clone, Default)]
pub struct RadioState {
    pub enabled: bool,
    pub present: bool,
    pub error: String,
    pub chip_version: String,
    pub regs: Vec<Reg>,
    pub match_ok: usize,
    pub match_total: usize,
    pub three_wire: bool,
    pub peek: Option<(u8, u8)>,
    pub last_write: String,
}

enum Cmd { Peek(u8), Write(u8, u8) }

#[derive(Clone)]
pub struct RadioHandle { pub state: Arc<Mutex<RadioState>>, tx: mpsc::Sender<Cmd> }
impl RadioHandle {
    pub fn snapshot(&self) -> RadioState { self.state.lock().unwrap().clone() }
    pub fn peek(&self, addr: u8) -> Result<(), String> {
        if addr > 0x3F { return Err("address out of range".into()); }
        self.tx.send(Cmd::Peek(addr)).map_err(|e| e.to_string())
    }
    pub fn write(&self, addr: u8, val: u8) -> Result<(), String> {
        if !WRITABLE.contains(&addr) { return Err(format!("register 0x{addr:02X} is not writable from the app (only IO1-IO3, the GIO pin setup)")); }
        self.tx.send(Cmd::Write(addr, val)).map_err(|e| e.to_string())
    }
}

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct XferC { tx_buf: u64, rx_buf: u64, len: u32, speed_hz: u32, delay_usecs: u16, bits_per_word: u8, cs_change: u8, tx_nbits: u8, rx_nbits: u8, word_delay_usecs: u8, pad: u8 }

struct Spi { f: std::fs::File, speed: u32, three_wire: bool }

impl Spi {
    fn open(c: &RadioCfg) -> io::Result<Spi> {
        let f = OpenOptions::new().read(true).write(true).open(format!("/dev/spidev{}.{}", c.spi_bus, c.cs))?;
        let fd = f.as_raw_fd();
        let mode: u8 = if c.three_wire { 0x10 } else { 0x00 };          // SPI mode 0 (+ SPI_3WIRE)
        let (bits, speed) = (8u8, c.speed_hz);
        unsafe {
            if libc::ioctl(fd, 0x40016B01, &mode) < 0 { return Err(io::Error::last_os_error()); }
            if libc::ioctl(fd, 0x40016B03, &bits) < 0 { return Err(io::Error::last_os_error()); }
            if libc::ioctl(fd, 0x40046B04, &speed) < 0 { return Err(io::Error::last_os_error()); }
        }
        Ok(Spi { f, speed: c.speed_hz, three_wire: c.three_wire })
    }
    /// One chip-select cycle: send `tx`, then read `nread` bytes. 3-wire = two half-duplex transfers, 4-wire = one full-duplex.
    fn msg(&self, tx: &[u8], nread: usize) -> io::Result<Vec<u8>> {
        let mut txb = tx.to_vec();
        let mut rxb = vec![0u8; tx.len() + nread];
        let mut x = [XferC::default(); 2];
        let n;
        if self.three_wire {
            x[0] = XferC { tx_buf: txb.as_ptr() as u64, len: tx.len() as u32, speed_hz: self.speed, ..Default::default() };
            n = if nread > 0 { x[1] = XferC { rx_buf: rxb.as_mut_ptr() as u64, len: nread as u32, speed_hz: self.speed, ..Default::default() }; 2 } else { 1 };
        } else {
            txb.resize(tx.len() + nread, 0);
            x[0] = XferC { tx_buf: txb.as_ptr() as u64, rx_buf: rxb.as_mut_ptr() as u64, len: (tx.len() + nread) as u32, speed_hz: self.speed, ..Default::default() };
            n = 1;
        }
        let req: libc::c_ulong = (1 << 30) | ((32 * n as libc::c_ulong) << 16) | (0x6B << 8);
        if unsafe { libc::ioctl(self.f.as_raw_fd(), req, x.as_ptr()) } < 0 { return Err(io::Error::last_os_error()); }
        Ok(if self.three_wire { rxb[..nread].to_vec() } else { rxb[tx.len()..tx.len() + nread].to_vec() })
    }
    fn chip_version(&self) -> io::Result<Vec<u8>> { self.msg(&[0x9F], 3) }
    fn read_reg(&self, a: u8) -> io::Result<u8> { Ok(self.msg(&[0xC0 | (a & 0x3F)], 1)?[0]) }
    fn write_reg(&self, a: u8, v: u8) -> io::Result<()> { self.msg(&[0x40 | (a & 0x3F), v], 0).map(|_| ()) }
}

pub fn spawn(cfg: RadioCfg) -> RadioHandle {
    let state = Arc::new(Mutex::new(RadioState { enabled: cfg.enabled, three_wire: cfg.three_wire, ..Default::default() }));
    let (tx, rx) = mpsc::channel::<Cmd>();
    let h = RadioHandle { state: state.clone(), tx };
    if !cfg.enabled { return h; }
    std::thread::spawn(move || loop {
        let fail = |msg: String| {
            let mut s = state.lock().unwrap();
            if s.error != msg { eprintln!("radio: {msg}"); }
            *s = RadioState { enabled: true, three_wire: cfg.three_wire, error: msg, ..Default::default() };
        };
        let spi = match Spi::open(&cfg) {
            Ok(s) => s,
            Err(e) => { fail(format!("cannot open /dev/spidev{}.{}: {e}", cfg.spi_bus, cfg.cs)); std::thread::sleep(Duration::from_secs(3)); continue; }
        };
        loop {
            // commands first
            while let Ok(c) = rx.try_recv() {
                match c {
                    Cmd::Peek(a) => if let Ok(v) = spi.read_reg(a) { state.lock().unwrap().peek = Some((a, v)); },
                    Cmd::Write(a, v) => {
                        let r = spi.write_reg(a, v).and_then(|_| spi.read_reg(a));
                        let msg = match r { Ok(b) => format!("wrote 0x{a:02X} = 0x{v:02X}, reads back 0x{b:02X}"), Err(e) => format!("write failed: {e}") };
                        eprintln!("radio: {msg}");
                        state.lock().unwrap().last_write = msg;
                    }
                }
            }
            let ver = match spi.chip_version() { Ok(v) => v, Err(e) => { fail(format!("SPI error: {e}")); break; } };
            if ver == [0, 0, 0] || ver == [0xFF, 0xFF, 0xFF] {
                fail("no answer from the radio (check wiring and 3V3)".into());
                std::thread::sleep(Duration::from_secs(2));
                continue;
            }
            let mut regs = vec![];
            for (a, n, reset, vol) in REGS {
                let Ok(v) = spi.read_reg(*a) else { continue };
                regs.push(Reg { addr: *a, name: n.to_string(), value: v, reset: *reset, volatile: *vol, matches: v == *reset });
            }
            let total = regs.iter().filter(|r| !r.volatile).count();
            let ok = regs.iter().filter(|r| !r.volatile && r.matches).count();
            {
                let mut s = state.lock().unwrap();
                s.present = true; s.error.clear(); s.chip_version = ver.iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(" ");
                s.regs = regs; s.match_ok = ok; s.match_total = total;
            }
            // 1 Hz; a command wakes the loop immediately
            if let Ok(c) = rx.recv_timeout(Duration::from_millis(1000)) {
                match c {
                    Cmd::Peek(a) => if let Ok(v) = spi.read_reg(a) { state.lock().unwrap().peek = Some((a, v)); },
                    Cmd::Write(a, v) => {
                        let r = spi.write_reg(a, v).and_then(|_| spi.read_reg(a));
                        let msg = match r { Ok(b) => format!("wrote 0x{a:02X} = 0x{v:02X}, reads back 0x{b:02X}"), Err(e) => format!("write failed: {e}") };
                        eprintln!("radio: {msg}");
                        state.lock().unwrap().last_write = msg;
                    }
                }
            }
        }
    });
    h
}
