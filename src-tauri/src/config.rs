// bench.toml: wiring and limits. Only what the Rust side needs; Python tests read the same file.
use serde::Deserialize;

#[derive(Deserialize, Default)]
pub struct Config { #[serde(default)] pub xiao: XiaoCfg, #[serde(default)] pub colour: ColourCfg, #[serde(default)] pub servo: ServoCfg, #[serde(default)] pub radio: RadioCfg }

#[derive(Deserialize)]
pub struct XiaoCfg { #[serde(default = "port")] pub port: String }
impl Default for XiaoCfg { fn default() -> Self { Self { port: port() } } }
fn port() -> String { "/dev/xiao".into() }

pub fn load() -> Config {
    let path = std::env::var("BENCH_CONFIG").unwrap_or_else(|_| "bench.toml".into());
    std::fs::read_to_string(&path).ok().and_then(|t| toml::from_str(&t).ok()).unwrap_or_default()
}

#[derive(Deserialize)]
pub struct ColourCfg {
    #[serde(default = "yes")] pub enabled: bool,
    #[serde(default = "bus")] pub i2c_bus: u8,
    #[serde(default = "addr")] pub address: u16,
}
impl Default for ColourCfg { fn default() -> Self { Self { enabled: true, i2c_bus: 1, address: 0x44 } } }
fn yes() -> bool { true }
fn bus() -> u8 { 1 }
fn addr() -> u16 { 0x44 }

#[derive(Deserialize, Clone)]
pub struct ServoCfg {
    #[serde(default = "yes")] pub enabled: bool,
    #[serde(default = "sport")] pub port: String,
    #[serde(default = "sbaud")] pub baud: u32,
    #[serde(default = "sid")] pub id: u8,
    #[serde(default = "smin")] pub min_pos: u16,
    #[serde(default = "smax")] pub max_pos: u16,
    #[serde(default = "sspeed")] pub max_speed: u16,
    #[serde(default)] pub presets: std::collections::BTreeMap<String, u16>,
}
impl Default for ServoCfg {
    fn default() -> Self { Self { enabled: true, port: sport(), baud: sbaud(), id: 1, min_pos: 200, max_pos: 800, max_speed: 300, presets: Default::default() } }
}
fn sport() -> String { "/dev/serial0".into() }
fn sbaud() -> u32 { 1_000_000 }
fn sid() -> u8 { 1 }
fn smin() -> u16 { 200 }
fn smax() -> u16 { 800 }
fn sspeed() -> u16 { 300 }

/// Presets edited on the touchscreen are saved next to bench.toml so the hand-written config is never rewritten.
pub fn presets_path() -> String {
    let base = std::env::var("BENCH_CONFIG").unwrap_or_else(|_| "bench.toml".into());
    base.replace("bench.toml", "bench.presets.toml")
}

/// Detent positions (forward / down / back) live in bench.detents.toml next to bench.toml, shared with tests/servo_detents.py.
pub fn detents_path() -> String {
    let base = std::env::var("BENCH_CONFIG").unwrap_or_else(|_| "bench.toml".into());
    base.replace("bench.toml", "bench.detents.toml")
}

#[derive(Deserialize, Clone)]
pub struct RadioCfg {
    #[serde(default)] pub enabled: bool,
    #[serde(default)] pub spi_bus: u8,
    #[serde(default)] pub cs: u8,
    #[serde(default = "yes")] pub three_wire: bool,
    #[serde(default = "rspeed")] pub speed_hz: u32,
}
impl Default for RadioCfg { fn default() -> Self { Self { enabled: false, spi_bus: 0, cs: 0, three_wire: true, speed_hz: 1_000_000 } } }
fn rspeed() -> u32 { 1_000_000 }
