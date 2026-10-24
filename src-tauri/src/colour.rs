// OPT4048 tristimulus colour sensor over I2C. Register map and CIE matrix verified against
// Adafruit_OPT4048 and the device ID (0x0821) read back from this bench's sensor.
// A missing sensor is normal: state.present = false and we retry every 2 s.
use serde::Serialize;
use std::{
    fs::{File, OpenOptions},
    io,
    os::unix::io::AsRawFd,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

const REG_CONFIG: u8 = 0x0A;
const REG_ID: u8 = 0x11;
const CONFIG: u16 = (12 << 10) | (8 << 6) | (3 << 4); // auto range, 100 ms, continuous
const M: [[f64; 3]; 3] = [
    [2.34892992e-04, -1.89652390e-05, 1.20811684e-05],
    [4.07467441e-05, 1.98958202e-04, -1.58848115e-05],
    [9.28619404e-05, -1.69739553e-05, 6.74021520e-04],
];

#[derive(Serialize, Clone, Default)]
pub struct ColourState {
    pub enabled: bool,
    pub present: bool,
    pub addr: u16,
    pub error: String,
    pub lux: f64,
    pub x: Option<f64>,
    pub y: Option<f64>,
    pub cct: Option<f64>,
    pub ch: [f64; 4],
    pub age_ms: u64,
}

#[repr(C)]
struct Msg { addr: u16, flags: u16, len: u16, buf: *mut u8 }
#[repr(C)]
struct Rdwr { msgs: *mut Msg, n: u32 }

fn transfer(f: &File, addr: u16, write: &[u8], read: &mut [u8]) -> io::Result<()> {
    let mut w = write.to_vec();
    let mut msgs = [
        Msg { addr, flags: 0, len: w.len() as u16, buf: w.as_mut_ptr() },
        Msg { addr, flags: 1, len: read.len() as u16, buf: read.as_mut_ptr() },
    ];
    let n = if read.is_empty() { 1 } else { 2 };
    let mut d = Rdwr { msgs: msgs.as_mut_ptr(), n };
    // I2C_RDWR = 0x0707: write then read in one transaction (repeated start)
    if unsafe { libc::ioctl(f.as_raw_fd(), 0x0707, &mut d as *mut Rdwr) } < 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
}

fn read16(f: &File, addr: u16, reg: u8) -> io::Result<u16> {
    let mut b = [0u8; 2];
    transfer(f, addr, &[reg], &mut b)?;
    Ok(u16::from_be_bytes(b))
}

fn read_all(f: &File, addr: u16) -> io::Result<ColourState> {
    let mut b = [0u8; 16];
    transfer(f, addr, &[0x00], &mut b)?;
    let mut ch = [0f64; 4];
    for i in 0..4 {
        let e = b[4 * i] >> 4;
        let mant = ((((b[4 * i] & 0xF) as u32) << 8 | b[4 * i + 1] as u32) << 8) | b[4 * i + 2] as u32;
        ch[i] = ((mant as u64) << e) as f64;
    }
    let xyz: Vec<f64> = (0..3).map(|k| (0..3).map(|i| ch[i] * M[i][k]).sum()).collect();
    let sum: f64 = xyz.iter().sum();
    let mut s = ColourState { present: true, addr, lux: ch[1] * 2.15e-3, ch, ..Default::default() };
    if sum > 0.0 {
        let (x, y) = (xyz[0] / sum, xyz[1] / sum);
        s.x = Some(x);
        s.y = Some(y);
        if y != 0.1858 {
            let n = (x - 0.3320) / (0.1858 - y);
            s.cct = Some(437.0 * n.powi(3) + 3601.0 * n.powi(2) + 6861.0 * n + 5517.0);
        }
    }
    Ok(s)
}

pub fn spawn(cfg: crate::config::ColourCfg) -> Arc<Mutex<ColourState>> {
    let state = Arc::new(Mutex::new(ColourState { enabled: cfg.enabled, addr: cfg.address, ..Default::default() }));
    if !cfg.enabled { return state; }
    let st = state.clone();
    std::thread::spawn(move || loop {
        let fail = |msg: String| {
            let mut s = st.lock().unwrap();
            if s.error != msg { eprintln!("colour: {msg}"); }
            *s = ColourState { enabled: true, addr: cfg.address, error: msg, ..Default::default() };
        };
        let f = match OpenOptions::new().read(true).write(true).open(format!("/dev/i2c-{}", cfg.i2c_bus)) {
            Ok(f) => f,
            Err(e) => { fail(format!("cannot open /dev/i2c-{}: {e}", cfg.i2c_bus)); std::thread::sleep(Duration::from_secs(2)); continue; }
        };
        match read16(&f, cfg.address, REG_ID) {
            Ok(id) if id & 0x0FFF == 0x0821 => {}
            Ok(id) => { fail(format!("unexpected device ID 0x{id:04x}")); std::thread::sleep(Duration::from_secs(2)); continue; }
            Err(_) => { fail("not detected".into()); std::thread::sleep(Duration::from_secs(2)); continue; }
        }
        let c = CONFIG.to_be_bytes();
        if transfer(&f, cfg.address, &[REG_CONFIG, c[0], c[1]], &mut []).is_err() { fail("config write failed".into()); std::thread::sleep(Duration::from_secs(2)); continue; }
        eprintln!("colour: OPT4048 at 0x{:02x}", cfg.address);
        let mut last_ok = Instant::now();
        loop {
            std::thread::sleep(Duration::from_millis(150));
            match read_all(&f, cfg.address) {
                Ok(mut r) => { r.enabled = true; last_ok = Instant::now(); *st.lock().unwrap() = r; }
                Err(_) => {
                    if last_ok.elapsed() > Duration::from_secs(2) { fail("read failed (wiring?)".into()); break; }
                }
            }
        }
        std::thread::sleep(Duration::from_secs(2));
    });
    state
}
