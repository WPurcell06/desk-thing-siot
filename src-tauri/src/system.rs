use serde::Serialize;
use tokio::process::Command;

#[derive(Serialize, Clone, Default)]
pub struct SysInfo {
    pub cpu_temp: f64, pub cpu_load: f64, pub ram_used_mb: f64, pub ram_total_mb: f64,
    pub throttled: String, pub undervolt: bool, pub ip: String, pub ssid: String, pub rssi: i32,
    pub uptime_s: f64, pub app_rss_mb: f64,
}

fn num(path: &str) -> Option<f64> { std::fs::read_to_string(path).ok()?.trim().parse().ok() }

async fn run(cmd: &str, args: &[&str]) -> String {
    Command::new(cmd).args(args).output().await.map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_default()
}

/// `slow` also refreshes the values that need subprocesses (vcgencmd, ip, iwgetid).
pub async fn read(slow: bool) -> SysInfo {
    static CACHE: std::sync::Mutex<Option<(String, String, String, i32)>> = std::sync::Mutex::new(None);
    let mut s = SysInfo::default();
    s.cpu_temp = num("/sys/class/thermal/thermal_zone0/temp").unwrap_or(0.0) / 1000.0;
    s.cpu_load = std::fs::read_to_string("/proc/loadavg").ok().and_then(|l| l.split(' ').next()?.parse::<f64>().ok()).unwrap_or(0.0) / 4.0;
    let mi = std::fs::read_to_string("/proc/meminfo").unwrap_or_default();
    let kb = |k: &str| mi.lines().find(|l| l.starts_with(k)).and_then(|l| l.split_whitespace().nth(1)?.parse::<f64>().ok()).unwrap_or(0.0);
    s.ram_total_mb = kb("MemTotal:") / 1024.0;
    s.ram_used_mb = (kb("MemTotal:") - kb("MemAvailable:")) / 1024.0;
    s.uptime_s = std::fs::read_to_string("/proc/uptime").ok().and_then(|l| l.split(' ').next()?.parse().ok()).unwrap_or(0.0);
    s.app_rss_mb = std::fs::read_to_string("/proc/self/status").ok()
        .and_then(|t| t.lines().find(|l| l.starts_with("VmRSS:"))?.split_whitespace().nth(1)?.parse::<f64>().ok()).unwrap_or(0.0) / 1024.0;
    if slow {
        let t = run("vcgencmd", &["get_throttled"]).await;
        let ip = run("hostname", &["-I"]).await.split(' ').next().unwrap_or("").to_string();
        let ssid = run("iwgetid", &["-r"]).await;
        let rssi = std::fs::read_to_string("/proc/net/wireless").ok()
            .and_then(|w| w.lines().nth(2)?.split_whitespace().nth(3)?.trim_end_matches('.').parse().ok()).unwrap_or(0);
        *CACHE.lock().unwrap() = Some((t.trim_start_matches("throttled=").to_string(), ip, ssid, rssi));
    }
    if let Some((t, ip, ssid, rssi)) = CACHE.lock().unwrap().clone() {
        s.undervolt = u32::from_str_radix(t.trim_start_matches("0x"), 16).map(|v| v & 0x1 != 0).unwrap_or(false);
        s.throttled = t; s.ip = ip; s.ssid = ssid; s.rssi = rssi;
    }
    s
}
