// bench.toml: wiring and limits. Only what the Rust side needs; Python tests read the same file.
use serde::Deserialize;

#[derive(Deserialize, Default)]
pub struct Config { #[serde(default)] pub xiao: XiaoCfg }

#[derive(Deserialize)]
pub struct XiaoCfg { #[serde(default = "port")] pub port: String }
impl Default for XiaoCfg { fn default() -> Self { Self { port: port() } } }
fn port() -> String { "/dev/xiao".into() }

pub fn load() -> Config {
    let path = std::env::var("BENCH_CONFIG").unwrap_or_else(|_| "bench.toml".into());
    std::fs::read_to_string(&path).ok().and_then(|t| toml::from_str(&t).ok()).unwrap_or_default()
}
