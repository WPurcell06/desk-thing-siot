// bench.toml: wiring and limits. Only what the Rust side needs; Python tests read the same file.
use serde::Deserialize;

#[derive(Deserialize, Default)]
pub struct Config { #[serde(default)] pub xiao: XiaoCfg, #[serde(default)] pub colour: ColourCfg, #[serde(default)] pub servo: ServoCfg, #[serde(default)] pub radio: RadioCfg, #[serde(default)] pub mqtt: MqttCfg, #[serde(default)] pub encoder: crate::encoder::EncoderCfg }

#[derive(Deserialize)]
pub struct XiaoCfg { #[serde(default = "port")] pub port: String, #[serde(default = "yes")] pub enabled: bool }
impl Default for XiaoCfg { fn default() -> Self { Self { port: port(), enabled: true } } }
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
    #[serde(default = "rspeed")] pub speed_hz: u32,
    /// The lamp's 4-byte radio address, hex, on-air order (found by sniffing the remote).
    #[serde(default = "raddr")] pub address: String,
    #[serde(default = "rfreq")] pub freq_mhz: f32,
    #[serde(default = "rpower")] pub power_dbm: i32,
    /// Copies of each command frame sent back to back (1 = send once; the app then reads the lamp back and resends if it didn't apply).
    #[serde(default = "rcopies")] pub tx_copies: u8,
    /// Read the lamp back after each command and resend if it did not apply: 0 = off, 1 = check only, 2+ = resend up to that many tries (default 3: this is the version that worked on the real lamp).
    #[serde(default = "rtries")] pub verify_tries: u8,
    /// Seconds between automatic state polls (FD 00 / FE 00 / FF 00 queries); 0 turns polling off entirely.
    #[serde(default = "rpoll")] pub poll_secs: u32,
    /// Value bytes the remote sends for the ends of the dials (brightness frames start 0xC5, colour temperature 0xC3).
    #[serde(default = "rbmin")] pub brightness_min: u8,
    #[serde(default = "rbmax")] pub brightness_max: u8,
    #[serde(default = "rctmin")] pub ct_min: u8,
    #[serde(default = "rctmax")] pub ct_max: u8,
}
impl Default for RadioCfg {
    fn default() -> Self { Self { enabled: false, spi_bus: 0, cs: 0, speed_hz: 1_000_000, address: raddr(), freq_mhz: 2405.0, power_dbm: -20, tx_copies: 3, verify_tries: 3, poll_secs: 10, brightness_min: 0x4C, brightness_max: 0xFE, ct_min: 0x00, ct_max: 0x64 } }
}
impl RadioCfg {
    pub fn addr(&self) -> [u8; 4] {
        let v: Vec<u8> = self.address.split(|c: char| !c.is_ascii_hexdigit()).filter(|x| !x.is_empty()).filter_map(|x| u8::from_str_radix(x, 16).ok()).collect();
        if v.len() == 4 { [v[0], v[1], v[2], v[3]] } else { [0x32, 0x96, 0x48, 0xB0] }
    }
}
fn raddr() -> String { "32 96 48 B0".into() }
fn rfreq() -> f32 { 2405.0 }
fn rpower() -> i32 { -20 }
fn rpoll() -> u32 { 10 }
fn rcopies() -> u8 { 3 }
fn rtries() -> u8 { 3 }
fn rbmin() -> u8 { 0x4C }
fn rbmax() -> u8 { 0xFE }
fn rctmin() -> u8 { 0x00 }
fn rctmax() -> u8 { 0x64 }
fn rspeed() -> u32 { 1_000_000 }

/// MQTT bridge to Home Assistant / Alexa (see mqtt.rs). Off by default.
#[derive(Deserialize, Clone)]
pub struct MqttCfg {
    #[serde(default)] pub enabled: bool,
    #[serde(default = "mhost")] pub host: String,
    #[serde(default = "mport")] pub port: u16,
    #[serde(default)] pub username: String,
    #[serde(default)] pub password: String,
    #[serde(default = "mid")] pub client_id: String,
    #[serde(default = "mbase")] pub base: String,
    #[serde(default = "mdisc")] pub discovery_prefix: String,
    #[serde(default = "mname")] pub name: String,
    /// Act on commands received over MQTT (stands in for the touchscreen's hold-to-arm). Off by default: the bridge then only publishes state.
    #[serde(default)] pub commands: bool,
    /// Kelvin at the two ends of the colour dial (cool = value 0, warm = value 100). The BenQ spec says 2700-6500 K; the dial is assumed linear.
    #[serde(default = "mcool")] pub kelvin_cool: u32,
    #[serde(default = "mwarm")] pub kelvin_warm: u32,
}
impl Default for MqttCfg {
    fn default() -> Self { Self { enabled: false, host: mhost(), port: 1883, username: String::new(), password: String::new(), client_id: mid(), base: mbase(), discovery_prefix: mdisc(), name: mname(), commands: false, kelvin_cool: 6500, kelvin_warm: 2700 } }
}
fn mhost() -> String { "localhost".into() }
fn mport() -> u16 { 1883 }
fn mid() -> String { "desklamp-pi".into() }
fn mbase() -> String { "desklamp".into() }
fn mdisc() -> String { "homeassistant".into() }
fn mname() -> String { "Desk lamp".into() }
fn mcool() -> u32 { 6500 }
fn mwarm() -> u32 { 2700 }

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn xiao_is_enabled_by_default() {
        let c: Config = toml::from_str("[xiao]\nport = \"/dev/xiao\"\n").unwrap();
        assert!(c.xiao.enabled);
        assert!(Config::default().xiao.enabled);
    }
    #[test]
    fn xiao_can_be_disabled_for_the_recorder() {
        let c: Config = toml::from_str("[xiao]\nenabled = false\n").unwrap();
        assert!(!c.xiao.enabled);
        assert_eq!(c.xiao.port, "/dev/xiao");
    }
}
