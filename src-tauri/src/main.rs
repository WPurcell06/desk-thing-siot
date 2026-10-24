// Bench backend: one module per component, each pushes into a shared snapshot
// that is emitted to the UI at 10 Hz. A missing device shows grey, never a crash.
mod system;

use serde::Serialize;
use std::{collections::VecDeque, time::Duration};
use tauri::Emitter;

#[derive(Serialize, Clone)]
struct Tile { id: &'static str, name: &'static str, status: &'static str, headline: String }

#[derive(Serialize, Clone)]
struct Snapshot { tiles: Vec<Tile>, sys: system::SysInfo, logs: Vec<String> }

fn tile(id: &'static str, name: &'static str, status: &'static str, headline: &str) -> Tile {
    Tile { id, name, status, headline: headline.into() }
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut logs: VecDeque<String> = VecDeque::new();
                logs.push_back("bench started".into());
                let mut tick = tokio::time::interval(Duration::from_millis(100));
                let mut n: u64 = 0;
                let mut sys = system::read(true).await;
                loop {
                    tick.tick().await;
                    if n % 10 == 0 { sys = system::read(n % 50 == 0).await; }
                    n += 1;
                    if sys.undervolt && logs.back().map(|l| !l.contains("under-voltage")).unwrap_or(true) {
                        logs.push_back(format!("under-voltage flags {}", sys.throttled));
                        if logs.len() > 30 { logs.pop_front(); }
                    }
                    let tiles = vec![
                        tile("xiao", "XIAO link", "off", "Not connected"),
                        tile("radar", "Radar", "off", "No XIAO"),
                        tile("camera", "Camera", "off", "Off"),
                        tile("colour", "Colour sensor", "off", "Awaiting wiring"),
                        tile("servo", "Servo", "off", "Awaiting wiring"),
                        tile("radio", "Radio", "off", "Awaiting hardware"),
                        tile("touch", "Touch", "ok", "Multi-touch test"),
                        tile("system", "System", if sys.undervolt { "warn" } else { "ok" }, &format!("{:.0} °C", sys.cpu_temp)),
                    ];
                    let _ = handle.emit("bench://snapshot", Snapshot { tiles, sys: sys.clone(), logs: logs.iter().cloned().collect() });
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running bench");
}
