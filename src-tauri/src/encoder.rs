// Rotary encoder (Bourns PEC11R-4215F, 24 detents, push switch) on the Pi's GPIO, read through the GPIO character
// device (gpiocdev). Inputs only, internal pull-ups; nothing is ever driven. Wiring as tests/test_encoder.py:
// A = GPIO5 (pin 29), B = GPIO6 (pin 31), C = GND (pin 30), switch = GPIO13 (pin 33) to GND (pin 34).
// Each detent (one full A/B cycle, 4 state changes) and each press goes to the UI as a bench://encoder event.
use gpiocdev::line::{Bias, EdgeDetection, Value};
use gpiocdev::Request;
use serde::Deserialize;
use std::sync::mpsc::Sender;
use std::time::{Duration, Instant};

#[derive(Deserialize, Clone)]
pub struct EncoderCfg {
    #[serde(default = "yes")] pub enabled: bool,
    #[serde(default = "chip")] pub chip: String,
    #[serde(default = "pa")] pub a: u32,
    #[serde(default = "pb")] pub b: u32,
    #[serde(default = "psw")] pub sw: u32,
    #[serde(default)] pub reverse: bool,
}
impl Default for EncoderCfg { fn default() -> Self { Self { enabled: true, chip: chip(), a: pa(), b: pb(), sw: psw(), reverse: false } } }
fn yes() -> bool { true }
fn chip() -> String { "/dev/gpiochip0".into() }
fn pa() -> u32 { 5 }
fn pb() -> u32 { 6 }
fn psw() -> u32 { 13 }

#[derive(Clone, Copy, Debug)]
pub enum Ev { Turn(i32), Press, Release }

/// Quadrature step: +1 for A leading B (00 -> 10 -> 11 -> 01 -> 00), -1 the other way, 0 for no change or a skipped state.
pub fn quad(prev: u8, new: u8) -> i32 {
    const FWD: [(u8, u8); 4] = [(0b00, 0b10), (0b10, 0b11), (0b11, 0b01), (0b01, 0b00)];
    if FWD.contains(&(prev, new)) { 1 } else if FWD.contains(&(new, prev)) { -1 } else { 0 }
}

pub fn spawn(cfg: EncoderCfg, tx: Sender<Ev>) {
    if !cfg.enabled { return; }
    std::thread::spawn(move || loop {
        if let Err(e) = run(&cfg, &tx) { eprintln!("encoder: {e}"); }
        std::thread::sleep(Duration::from_secs(5));
    });
}

fn run(cfg: &EncoderCfg, tx: &Sender<Ev>) -> Result<(), String> {
    let req = Request::builder()
        .on_chip(&cfg.chip)
        .with_consumer("bench-encoder")
        .with_lines(&[cfg.a, cfg.b, cfg.sw])
        .as_input()
        .with_bias(Bias::PullUp)
        .with_edge_detection(EdgeDetection::BothEdges)
        .request()
        .map_err(|e| e.to_string())?;
    let read = |o: u32| -> Result<u8, String> { Ok(if req.value(o).map_err(|e| e.to_string())? == Value::Active { 1 } else { 0 }) };
    let mut state = (read(cfg.a)? << 1) | read(cfg.b)?;
    let (mut steps, mut sw_prev, mut sw_t) = (0i32, read(cfg.sw)?, Instant::now() - Duration::from_secs(1));
    loop {
        let _ev = req.read_edge_event().map_err(|e| e.to_string())?;
        let new = (read(cfg.a)? << 1) | read(cfg.b)?;
        steps += quad(state, new);
        state = new;
        if new == 0b11 && steps.abs() >= 2 {              // back at rest (a detent): one click per full cycle
            let clicks = if cfg.reverse { -steps.signum() } else { steps.signum() };
            steps = 0;
            if tx.send(Ev::Turn(clicks)).is_err() { return Ok(()); }
        } else if new == 0b11 { steps = 0; }
        let sw = read(cfg.sw)?;                           // switch to GND: 0 = pressed
        if sw != sw_prev && sw_t.elapsed() > Duration::from_millis(20) {
            sw_t = Instant::now();
            if tx.send(if sw == 0 { Ev::Press } else { Ev::Release }).is_err() { return Ok(()); }   // release lets the UI tell a hold from a click
            sw_prev = sw;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn full_cycles_count_both_ways() {
        let fwd = [0b11u8, 0b01, 0b00, 0b10, 0b11];
        // reading A<<1|B; 11 -> 01 -> 00 -> 10 -> 11 is the reverse of the FWD table walked backwards
        let s: i32 = fwd.windows(2).map(|w| quad(w[0], w[1])).sum();
        assert_eq!(s, 4);
        let back: i32 = fwd.windows(2).map(|w| quad(w[1], w[0])).sum();
        assert_eq!(back, -4);
        assert_eq!(quad(0b00, 0b11), 0);
    }
}
