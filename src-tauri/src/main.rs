// Bench backend: one module per component, each pushes into a shared snapshot
// that is emitted to the UI at 10 Hz. A missing device shows grey, never a crash.
mod colour;
mod mqtt;
mod radio;
mod servo;
mod config;
mod encoder;
mod system;
mod xiao;

use serde::Serialize;
use std::{collections::VecDeque, time::Duration};
use base64::Engine;
use tauri::Emitter;

#[derive(Serialize, Clone)]
struct Tile { id: &'static str, name: &'static str, status: &'static str, headline: String }

#[derive(Serialize, Clone)]
struct Snapshot { tiles: Vec<Tile>, sys: system::SysInfo, logs: Vec<String>, xiao: xiao::XiaoState, colour: colour::ColourState, servo: servo::ServoState, radio: radio::RadioState }

#[tauri::command]
fn radio_arm(on: bool, h: tauri::State<radio::RadioHandle>) { h.arm(on) }
#[tauri::command]
fn radio_send(payload: Vec<u8>, h: tauri::State<radio::RadioHandle>) -> Result<(), String> { h.send(payload) }
#[tauri::command]
fn radio_poll(h: tauri::State<radio::RadioHandle>) -> Result<(), String> { h.poll() }
#[tauri::command]
fn servo_arm(h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.arm() }
#[tauri::command]
fn servo_stop(h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.stop() }
#[tauri::command]
fn servo_scan(h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.scan() }
#[tauri::command]
fn servo_move(pos: u16, speed: u16, h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.mv(pos, speed) }
#[tauri::command]
fn servo_detents(on: bool, h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.detents(on) }
#[tauri::command]
fn servo_teach(on: bool, h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.teach(on) }
#[tauri::command]
fn servo_save(name: String, h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.save(name) }
#[tauri::command]
fn servo_goto_detent(idx: usize, h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.goto_detent(idx) }
#[tauri::command]
fn servo_preset(name: String, pos: u16, h: tauri::State<servo::ServoHandle>) -> Result<(), String> { h.preset(name, pos) }

/// Touchscreen backlight (sysfs, writable by the kiosk user). Off remembers the level so On restores it.
static SAVED_LEVEL: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
fn backlight_dir() -> Option<std::path::PathBuf> {
    std::fs::read_dir("/sys/class/backlight").ok()?.flatten().map(|e| e.path()).next()
}
fn backlight_write(on: bool) -> Result<(), String> {
    use std::sync::atomic::Ordering;
    let d = backlight_dir().ok_or("no backlight device")?;
    let rd = |n: &str| std::fs::read_to_string(d.join(n)).ok().and_then(|t| t.trim().parse::<u32>().ok());
    let max = rd("max_brightness").ok_or("cannot read max_brightness")?;
    let cur = rd("brightness").unwrap_or(max);
    let level = if on { let s = SAVED_LEVEL.load(Ordering::SeqCst); if s == 0 { max } else { s.min(max) } } else { if cur > 0 { SAVED_LEVEL.store(cur, Ordering::SeqCst); } 0 };
    std::fs::write(d.join("brightness"), level.to_string()).map_err(|e| format!("backlight: {e}"))
}
/// Fire-and-forget POST /api/dial to the recorder on loopback; errors are ignored.
fn dial_ping() {
    use std::io::{Read, Write};
    let addr: std::net::SocketAddr = ([127, 0, 0, 1], 8765).into();
    if let Ok(mut s) = std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(150)) {
        let _ = s.set_read_timeout(Some(std::time::Duration::from_millis(300)));
        let _ = s.write_all(b"POST /api/dial HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        let mut buf = [0u8; 256]; let _ = s.read(&mut buf);
    }
}
#[tauri::command]
fn screen_set(on: bool) -> Result<(), String> { backlight_write(on) }
#[tauri::command]
fn xiao_cmd(cmd: String, h: tauri::State<xiao::XiaoHandle>) -> Result<(), String> { h.send(&cmd) }

fn tile(id: &'static str, name: &'static str, status: &'static str, headline: &str) -> Tile {
    Tile { id, name, status, headline: headline.into() }
}

fn radar_tile(x: &xiao::XiaoState) -> Tile {
    let Some(r) = x.radar.as_ref().filter(|_| x.linked && x.radar_age_ms < 2000) else {
        return tile("radar", "Radar", if x.linked { "err" } else { "off" }, if x.linked { "No radar data" } else { "No XIAO" });
    };
    let state = r["state"].as_str().unwrap_or("none");
    let d = r["dist_cm"].as_f64().unwrap_or(0.0) / 100.0;
    let head = if r["presence"].as_bool().unwrap_or(false) { format!("{state} {d:.1} m") } else { "Away".into() };
    tile("radar", "Radar", "ok", &head)
}

fn colour_tile(c: &colour::ColourState) -> Tile {
    if !c.enabled { return tile("colour", "Colour sensor", "off", "Disabled"); }
    if !c.present {
        let off = c.error.is_empty() || c.error == "not detected";
        return tile("colour", "Colour sensor", if off { "off" } else { "err" }, if off { "Not detected" } else { &c.error });
    }
    let h = match c.cct { Some(k) => format!("{:.0} lx · {:.0} K", c.lux, k), None => format!("{:.1} lx", c.lux) };
    tile("colour", "Colour sensor", "ok", &h)
}

fn servo_tile(s: &servo::ServoState) -> Tile {
    if !s.enabled { return tile("servo", "Servo", "off", "Disabled"); }
    if !s.present { return tile("servo", "Servo", "off", if s.echo == Some(false) { "Awaiting wiring" } else { "No reply" }); }
    let st = if s.volts < 4.5 || s.temp > 60 { "warn" } else { "ok" };
    tile("servo", "Servo", st, &format!("{} · {:.1} V", s.pos, s.volts))
}

fn radio_tile(r: &radio::RadioState) -> Tile {
    if !r.enabled { return tile("radio", "Radio", "off", "Awaiting hardware"); }
    if !r.present { return tile("radio", "Radio", if r.error.is_empty() { "off" } else { "err" }, if r.error.is_empty() { "Not detected" } else { &r.error }); }
    tile("radio", "Radio", if r.armed { "warn" } else { "ok" }, &format!("{}{}", r.chip, if r.armed { " · armed" } else { "" }))
}

fn camera_tile(x: &xiao::XiaoState) -> Tile {
    match (x.linked, x.cam_on) {
        (false, _) => tile("camera", "Camera", "off", "No XIAO"),
        (true, Some(true)) => tile("camera", "Camera", "ok", "Live"),
        _ => tile("camera", "Camera", "off", "Off"),
    }
}

fn main() {
    let cfg = config::load();
    let _ = backlight_write(true);   // a restart must never leave the screen dark
    let xh = xiao::spawn(cfg.xiao.port, cfg.xiao.enabled);
    let ch = colour::spawn(cfg.colour);
    let sh = servo::spawn(cfg.servo);
    let rh = radio::spawn(cfg.radio.clone());
    mqtt::spawn(cfg.mqtt.clone(), rh.clone());
    let (etx, erx) = std::sync::mpsc::channel::<encoder::Ev>();
    encoder::spawn(cfg.encoder.clone(), etx);
    tauri::Builder::default()
        .manage(xh.clone())
        .manage(sh.clone())
        .manage(rh.clone())
        .invoke_handler(tauri::generate_handler![xiao_cmd, servo_arm, servo_stop, servo_scan, servo_move, servo_preset, servo_detents, servo_teach, servo_save, servo_goto_detent, radio_arm, radio_send, radio_poll, screen_set])
        .setup(move |app| {
            let handle = app.handle().clone();
            // encoder clicks and presses go straight to the UI
            let eh = app.handle().clone();
            std::thread::spawn(move || {
                let mut last_dial: Option<std::time::Instant> = None;
                for ev in erx {
                    // Tell the recorder the dial moved (<= 1 per 200 ms) so the post-it watcher ignores knocks from turning it.
                    if !matches!(ev, encoder::Ev::Release) && last_dial.map_or(true, |t| t.elapsed() >= std::time::Duration::from_millis(200)) {
                        last_dial = Some(std::time::Instant::now());
                        std::thread::spawn(dial_ping);
                    }
                    let _ = match ev {
                        encoder::Ev::Turn(n) => eh.emit("bench://encoder", serde_json::json!({ "turn": n })),
                        encoder::Ev::Press => eh.emit("bench://encoder", serde_json::json!({ "press": true })),
                        encoder::Ev::Release => eh.emit("bench://encoder", serde_json::json!({ "release": true })),
                    };
                }
            });
            // camera frames (<= 15 Hz) and saved snapshots go out on their own events
            let (fh, xf) = (app.handle().clone(), xh.clone());
            tauri::async_runtime::spawn(async move {
                let mut seen = 0u64;
                let mut tick = tokio::time::interval(Duration::from_millis(66));
                loop {
                    tick.tick().await;
                    let out = { let f = xf.frame.lock().unwrap(); if f.seq != seen { seen = f.seq; Some((f.seq, f.w, f.h, f.jpeg.clone())) } else { None } };
                    if let Some((seq, w, h, jpeg)) = out {
                        let b64 = base64::engine::general_purpose::STANDARD.encode(&jpeg);
                        let _ = fh.emit("bench://frame", serde_json::json!({ "seq": seq, "w": w, "h": h, "len": jpeg.len(), "b64": b64 }));
                    }
                    for s in xf.snaps.lock().unwrap().drain(..) { let _ = fh.emit("bench://snap", s); }
                }
            });
            tauri::async_runtime::spawn(async move {
                let mut logs: VecDeque<String> = VecDeque::new();
                logs.push_back("bench started".into());
                let mut tick = tokio::time::interval(Duration::from_millis(100));
                let mut n: u64 = 0;
                let mut sys = system::read(true).await;
                loop {
                    tick.tick().await;
                    for e in xh.drain_events() { logs.push_back(e); if logs.len() > 30 { logs.pop_front(); } }
                    let x = xh.snapshot();
                    let col = ch.lock().unwrap().clone();
                    let srv = sh.snapshot();
                    let rad = rh.snapshot();
                    if n % 10 == 0 { sys = system::read(n % 50 == 0).await; }
                    n += 1;
                    if sys.undervolt && logs.back().map(|l| !l.contains("under-voltage")).unwrap_or(true) {
                        logs.push_back(format!("under-voltage flags {}", sys.throttled));
                        if logs.len() > 30 { logs.pop_front(); }
                    }
                    let tiles = vec![
                        tile("xiao", "XIAO link", if x.linked { "ok" } else { "off" }, &if x.linked { x.fw.clone() } else { x.error.clone() }),
                        radar_tile(&x),
                        camera_tile(&x),
                        colour_tile(&col),
                        servo_tile(&srv),
                        radio_tile(&rad),
                        tile("touch", "Touch", "ok", "Multi-touch test"),
                        tile("system", "System", if sys.undervolt { "warn" } else { "ok" }, &format!("{:.0} °C", sys.cpu_temp)),
                    ];
                    let _ = handle.emit("bench://snapshot", Snapshot { tiles, sys: sys.clone(), logs: logs.iter().cloned().collect(), xiao: x, colour: col, servo: srv, radio: rad });
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running bench");
}
