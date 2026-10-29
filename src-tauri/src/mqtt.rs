// MQTT bridge for the lamp: publishes its REAL state (read back from the lamp, not assumed) and takes commands, with Home Assistant MQTT
// discovery so the lamp shows up as a light (on/off, brightness, colour temperature) plus a "lights" selector (front / back / both).
// Off by default ([mqtt] enabled = false in bench.toml). Commands are only acted on when [mqtt] commands = true: that setting stands in for
// the touchscreen's hold-to-arm, because a remote client cannot hold a button.
//
// Topics (base = "desklamp" by default):
//   desklamp/status            "online" / "offline" (retained; last will)       the bridge is up
//   desklamp/lamp/available    "online" / "offline" (retained)                   the lamp answered a poll recently
//   desklamp/light/state       {"state":"ON","brightness":128,"color_mode":"color_temp","color_temp":4000}   retained
//   desklamp/light/set         {"state":"ON","brightness":128,"color_temp":4000}  (any subset)
//   desklamp/lights/state      "Front" | "Back" | "Both"                           retained
//   desklamp/lights/set        "Front" | "Back" | "Both"
// Home Assistant's JSON light schema with color_temp_kelvin: https://www.home-assistant.io/integrations/light.mqtt/
use crate::config::MqttCfg;
use crate::radio::{LampState, RadioHandle, RadioState};
use rumqttc::{Client, Event, LastWill, MqttOptions, Packet, QoS};
use serde_json::{json, Value};
use std::{
    sync::atomic::{AtomicBool, Ordering},
    sync::Arc,
    time::Duration,
};

// Frame bytes learned from the real lamp (see DECISIONS.md / docs/lamp-protocol.md): first byte picks the lights and the second is the colour
// temperature; brightness frames are C4 (front), C5 (both), C6 (back, unverified); 43 xx is off.
const OFF: [u8; 2] = [0x43, 0x3A];
fn select_fn(l: &str) -> u8 { match l { "front" => 0xC2, "back" => 0x83, _ => 0xC3 } }
fn bright_fn(l: &str) -> u8 { match l { "front" => 0xC4, "back" => 0xC6, _ => 0xC5 } }

fn lerp(v: f32, a: f32, b: f32) -> f32 { a + v.clamp(0.0, 1.0) * (b - a) }

/// Lamp brightness byte (b_min..b_max) <-> Home Assistant brightness (1..255).
pub fn brightness_to_ha(b: u8, b_min: u8, b_max: u8) -> u8 { lerp((b as f32 - b_min as f32) / ((b_max - b_min).max(1) as f32), 1.0, 255.0).round() as u8 }
pub fn ha_to_brightness(ha: u8, b_min: u8, b_max: u8) -> u8 { lerp((ha.max(1) as f32 - 1.0) / 254.0, b_min as f32, b_max as f32).round() as u8 }

/// Lamp colour value (ct_min cool .. ct_max warm) <-> Kelvin (kelvin_cool .. kelvin_warm), linear between the two ends.
pub fn colour_to_kelvin(v: u8, ct_min: u8, ct_max: u8, cool: u32, warm: u32) -> u32 { lerp((v as f32 - ct_min as f32) / ((ct_max - ct_min).max(1) as f32), cool as f32, warm as f32).round() as u32 }
pub fn kelvin_to_colour(k: u32, ct_min: u8, ct_max: u8, cool: u32, warm: u32) -> u8 {
    let f = (k as f32 - cool as f32) / (warm as f32 - cool as f32);
    lerp(f, ct_min as f32, ct_max as f32).round() as u8
}

/// "front" | "back" | "both" from the lamp's light flags (kept by the lamp while it is off).
pub fn lights_of(l: &LampState) -> Option<&'static str> {
    match (l.front, l.back) { (Some(true), Some(true)) => Some("both"), (Some(true), _) => Some("front"), (_, Some(true)) => Some("back"), _ => None }
}

pub fn state_json(r: &RadioState, c: &MqttCfg) -> Option<Value> {
    let l = &r.lamp;
    if !l.known || l.on.is_none() { return None; }
    let mut v = json!({ "state": if l.on == Some(true) { "ON" } else { "OFF" }, "color_mode": "color_temp" });
    if let Some(b) = l.brightness { v["brightness"] = json!(brightness_to_ha(b, r.b_min, r.b_max)); }
    if let Some(c2) = l.colour { v["color_temp"] = json!(colour_to_kelvin(c2, r.ct_min, r.ct_max, c.kelvin_cool, c.kelvin_warm)); }
    Some(v)
}

/// Frames (in order) that carry out a Home Assistant light command. Any subset of state / brightness / color_temp (Kelvin).
pub fn frames_for_light(cmd: &Value, r: &RadioState, c: &MqttCfg) -> Result<Vec<[u8; 2]>, String> {
    let l = &r.lamp;
    let state = cmd.get("state").and_then(|s| s.as_str());
    if state == Some("OFF") { return Ok(vec![OFF]); }
    let sel = lights_of(l).unwrap_or("both");
    let want_ct = cmd.get("color_temp").and_then(|k| k.as_f64()).map(|k| kelvin_to_colour(k as u32, r.ct_min, r.ct_max, c.kelvin_cool, c.kelvin_warm));
    let want_b = cmd.get("brightness").and_then(|b| b.as_f64()).map(|b| ha_to_brightness(b.round().clamp(1.0, 255.0) as u8, r.b_min, r.b_max));
    let mut frames = vec![];
    let turning_on = state == Some("ON") && l.on != Some(true);
    if want_ct.is_some() || turning_on { frames.push([select_fn(sel), want_ct.or(l.colour).unwrap_or(0x24)]); }      // a light-select frame also switches the lamp on
    if let Some(b) = want_b { frames.push([bright_fn(sel), b]); }
    Ok(frames)
}

/// Frames for the "lights" selector: Front / Back / Both (this also switches the lamp on, as the real controller does).
pub fn frames_for_select(name: &str, r: &RadioState) -> Result<Vec<[u8; 2]>, String> {
    let l = match name.to_ascii_lowercase().as_str() { "front" => "front", "back" => "back", "both" => "both", other => return Err(format!("unknown lights option {other:?}")) };
    Ok(vec![[select_fn(l), r.lamp.colour.unwrap_or(0x24)]])
}

/// Home Assistant discovery messages: (topic, payload). Retained, so HA finds the lamp whenever it starts.
pub fn discovery(c: &MqttCfg) -> Vec<(String, Value)> {
    let b = &c.base;
    let device = json!({ "identifiers": [format!("{}-lamp", c.client_id)], "name": c.name, "manufacturer": "BenQ", "model": "ScreenBar Halo 2 (via CC2500 gateway)" });
    let avail = json!([{ "topic": format!("{b}/status") }, { "topic": format!("{b}/lamp/available") }]);
    vec![
        (format!("{}/light/{}/config", c.discovery_prefix, c.client_id), json!({
            "name": c.name, "unique_id": format!("{}-light", c.client_id), "schema": "json", "device": device, "availability": avail, "availability_mode": "all",
            "command_topic": format!("{b}/light/set"), "state_topic": format!("{b}/light/state"),
            "brightness": true, "supported_color_modes": ["color_temp"], "color_temp_kelvin": true,
            "min_kelvin": c.kelvin_warm, "max_kelvin": c.kelvin_cool })),
        (format!("{}/select/{}-lights/config", c.discovery_prefix, c.client_id), json!({
            "name": format!("{} lights", c.name), "unique_id": format!("{}-lights", c.client_id), "device": device, "availability": avail, "availability_mode": "all",
            "command_topic": format!("{b}/lights/set"), "state_topic": format!("{b}/lights/state"), "options": ["Front", "Back", "Both"] })),
    ]
}

fn cap(s: &str) -> String { let mut c = s.chars(); c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default() }

pub fn spawn(c: MqttCfg, radio: RadioHandle) {
    if !c.enabled { return; }
    let mut o = MqttOptions::new(c.client_id.clone(), c.host.clone(), c.port);
    o.set_keep_alive(Duration::from_secs(30));
    if !c.username.is_empty() { o.set_credentials(c.username.clone(), c.password.clone()); }
    o.set_last_will(LastWill::new(format!("{}/status", c.base), "offline", QoS::AtLeastOnce, true));
    let (client, mut conn) = Client::new(o, 64);
    let republish = Arc::new(AtomicBool::new(true));

    // incoming: (re)connect set-up, commands
    {
        let (client, c, radio, republish) = (client.clone(), c.clone(), radio.clone(), republish.clone());
        std::thread::spawn(move || {
            for ev in conn.iter() {
                match ev {
                    Ok(Event::Incoming(Packet::ConnAck(_))) => {
                        eprintln!("mqtt: connected to {}:{}", c.host, c.port);
                        for (t, p) in discovery(&c) { let _ = client.publish(t, QoS::AtLeastOnce, true, p.to_string()); }
                        let _ = client.publish(format!("{}/status", c.base), QoS::AtLeastOnce, true, "online");
                        let _ = client.subscribe(format!("{}/light/set", c.base), QoS::AtLeastOnce);
                        let _ = client.subscribe(format!("{}/lights/set", c.base), QoS::AtLeastOnce);
                        republish.store(true, Ordering::SeqCst);
                    }
                    Ok(Event::Incoming(Packet::Publish(p))) => {
                        let snap = radio.snapshot();
                        let body = String::from_utf8_lossy(&p.payload).to_string();
                        let frames = if p.topic == format!("{}/light/set", c.base) {
                            serde_json::from_str::<Value>(&body).map_err(|e| e.to_string()).and_then(|v| frames_for_light(&v, &snap, &c))
                        } else if p.topic == format!("{}/lights/set", c.base) { frames_for_select(body.trim(), &snap) } else { continue };
                        match frames {
                            Ok(fs) if !c.commands => eprintln!("mqtt: ignored a command ({} frames): [mqtt] commands = false", fs.len()),
                            Ok(fs) => for f in fs { if let Err(e) = radio.send_trusted(f.to_vec()) { eprintln!("mqtt: command failed: {e}"); break; } },
                            Err(e) => eprintln!("mqtt: bad command {body:?}: {e}"),
                        }
                    }
                    Err(e) => { eprintln!("mqtt: {e}"); std::thread::sleep(Duration::from_secs(5)); }
                    _ => {}
                }
            }
        });
    }
    // outgoing: publish the lamp's state whenever it changes
    std::thread::spawn(move || {
        let (mut last_state, mut last_lights, mut last_avail) = (String::new(), String::new(), String::new());
        loop {
            std::thread::sleep(Duration::from_millis(500));
            let snap = radio.snapshot();
            let force = republish.swap(false, Ordering::SeqCst);
            if force { last_state.clear(); last_lights.clear(); last_avail.clear(); }
            let avail = if snap.present && snap.lamp.known && snap.lamp.age_s >= 0.0 && snap.lamp.age_s < 90.0 && snap.lamp.error.is_empty() { "online" } else { "offline" };
            if avail != last_avail { let _ = client.publish(format!("{}/lamp/available", c.base), QoS::AtLeastOnce, true, avail); last_avail = avail.into(); }
            if let Some(v) = state_json(&snap, &c) {
                let s = v.to_string();
                if s != last_state { let _ = client.publish(format!("{}/light/state", c.base), QoS::AtLeastOnce, true, s.clone()); last_state = s; }
            }
            if let Some(l) = lights_of(&snap.lamp) {
                let s = cap(l);
                if s != last_lights { let _ = client.publish(format!("{}/lights/state", c.base), QoS::AtLeastOnce, true, s.clone()); last_lights = s; }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cfg() -> MqttCfg { MqttCfg::default() }
    fn radio(on: bool, front: bool, back: bool, b: u8, colour: u8) -> RadioState {
        let mut r = RadioState { b_min: 0x4C, b_max: 0xFE, ct_min: 0, ct_max: 0x64, ..Default::default() };
        r.lamp = LampState { known: true, on: Some(on), front: Some(front), back: Some(back), brightness: Some(b), colour: Some(colour), ..Default::default() };
        r
    }

    #[test]
    fn brightness_maps_the_whole_range_both_ways() {
        assert_eq!(brightness_to_ha(0x4C, 0x4C, 0xFE), 1);
        assert_eq!(brightness_to_ha(0xFE, 0x4C, 0xFE), 255);
        assert_eq!(ha_to_brightness(1, 0x4C, 0xFE), 0x4C);
        assert_eq!(ha_to_brightness(255, 0x4C, 0xFE), 0xFE);
        for b in 0x4C..=0xFE { assert!((ha_to_brightness(brightness_to_ha(b, 0x4C, 0xFE), 0x4C, 0xFE) as i32 - b as i32).abs() <= 1, "{b}"); }
    }

    #[test]
    fn colour_maps_cool_to_6500_and_warm_to_2700() {
        assert_eq!(colour_to_kelvin(0, 0, 0x64, 6500, 2700), 6500);
        assert_eq!(colour_to_kelvin(0x64, 0, 0x64, 6500, 2700), 2700);
        assert_eq!(kelvin_to_colour(6500, 0, 0x64, 6500, 2700), 0);
        assert_eq!(kelvin_to_colour(2700, 0, 0x64, 6500, 2700), 0x64);
        assert_eq!(kelvin_to_colour(4600, 0, 0x64, 6500, 2700), 50);
    }

    #[test]
    fn state_reports_power_brightness_and_kelvin() {
        let v = state_json(&radio(true, true, true, 0xFE, 0), &cfg()).unwrap();
        assert_eq!(v, json!({ "state": "ON", "color_mode": "color_temp", "brightness": 255, "color_temp": 6500 }));
        assert_eq!(state_json(&radio(false, true, false, 0x80, 0x64), &cfg()).unwrap()["state"], "OFF");
        assert!(state_json(&RadioState::default(), &cfg()).is_none());            // unknown lamp: publish nothing
    }

    #[test]
    fn off_is_the_off_frame() {
        assert_eq!(frames_for_light(&json!({"state":"OFF"}), &radio(true, true, true, 0x80, 0x10), &cfg()).unwrap(), vec![[0x43, 0x3A]]);
    }

    #[test]
    fn turning_on_uses_the_lamps_remembered_lights_and_colour() {
        // lamp off but remembering "back": ON sends the back select frame with the current colour
        let r = radio(false, false, true, 0x80, 0x20);
        assert_eq!(frames_for_light(&json!({"state":"ON"}), &r, &cfg()).unwrap(), vec![[0x83, 0x20]]);
        // ON with brightness and colour: select frame (carries the colour) then the brightness frame for the same lights
        let f = frames_for_light(&json!({"state":"ON","brightness":255,"color_temp":2700}), &r, &cfg()).unwrap();
        assert_eq!(f, vec![[0x83, 0x64], [0xC6, 0xFE]]);
    }

    #[test]
    fn brightness_only_while_on_sends_just_the_brightness_frame() {
        let r = radio(true, true, true, 0x80, 0x20);
        assert_eq!(frames_for_light(&json!({"brightness":1}), &r, &cfg()).unwrap(), vec![[0xC5, 0x4C]]);
        assert!(frames_for_light(&json!({"state":"ON"}), &r, &cfg()).unwrap().is_empty());   // already on: nothing to send
    }

    #[test]
    fn selector_names_map_to_select_frames() {
        let r = radio(true, true, true, 0x80, 0x10);
        assert_eq!(frames_for_select("Front", &r).unwrap(), vec![[0xC2, 0x10]]);
        assert_eq!(frames_for_select("both", &r).unwrap(), vec![[0xC3, 0x10]]);
        assert!(frames_for_select("sideways", &r).is_err());
    }

    #[test]
    fn discovery_describes_a_tunable_white_light_and_a_selector() {
        let d = discovery(&cfg());
        assert_eq!(d.len(), 2);
        assert!(d[0].0.starts_with("homeassistant/light/"));
        assert_eq!(d[0].1["supported_color_modes"], json!(["color_temp"]));
        assert_eq!(d[0].1["color_temp_kelvin"], json!(true));
        assert_eq!(d[0].1["min_kelvin"], json!(2700));
        assert_eq!(d[0].1["max_kelvin"], json!(6500));
        assert_eq!(d[1].1["options"], json!(["Front", "Back", "Both"]));
    }

    /// Needs a broker: MQTT_TEST_HOST=<host> cargo test -- --ignored. Checks the real conversation: discovery, retained state, availability, and a command.
    #[test]
    #[ignore]
    fn broker_round_trip() {
        use rumqttc::{Client, Event, MqttOptions, Packet, QoS};
        let host = std::env::var("MQTT_TEST_HOST").expect("set MQTT_TEST_HOST");
        let mut c = cfg(); c.enabled = true; c.host = host.clone(); c.commands = true; c.base = format!("t{}", std::process::id()); c.client_id = format!("lamp-test-{}", std::process::id());
        let mut st = radio(true, true, true, 0xFE, 0);
        st.enabled = true; st.present = true; st.polled_at = Some(std::time::Instant::now());   // 'a poll just happened' => the lamp counts as available
        let (handle, sent) = crate::radio::test_handle(st);
        spawn(c.clone(), handle.clone());

        let mut o = MqttOptions::new(format!("watcher-{}", std::process::id()), host, 1883);
        o.set_keep_alive(Duration::from_secs(5));
        let (cl, mut conn) = Client::new(o, 64);
        cl.subscribe(format!("{}/#", c.base), QoS::AtLeastOnce).unwrap();
        cl.subscribe("homeassistant/#", QoS::AtLeastOnce).unwrap();
        let got = Arc::new(std::sync::Mutex::new(std::collections::HashMap::<String, String>::new()));
        { let got = got.clone(); std::thread::spawn(move || for ev in conn.iter() { if let Ok(Event::Incoming(Packet::Publish(p))) = ev { got.lock().unwrap().insert(p.topic.clone(), String::from_utf8_lossy(&p.payload).to_string()); } }); }

        let wait_for = |topic: String| { for _ in 0..60 { if got.lock().unwrap().contains_key(&topic) { return; } std::thread::sleep(Duration::from_millis(100)); } panic!("no message on {topic}; have {:?}", got.lock().unwrap().keys().collect::<Vec<_>>()); };
        wait_for(format!("{}/status", c.base));
        wait_for(format!("{}/light/state", c.base));
        wait_for(format!("{}/lamp/available", c.base));
        wait_for(format!("{}/lights/state", c.base));
        wait_for(format!("homeassistant/light/{}/config", c.client_id));
        let g = got.lock().unwrap();
        assert_eq!(g[&format!("{}/status", c.base)], "online");
        assert_eq!(g[&format!("{}/lamp/available", c.base)], "online");
        assert_eq!(g[&format!("{}/lights/state", c.base)], "Both");
        let state: Value = serde_json::from_str(&g[&format!("{}/light/state", c.base)]).unwrap();
        assert_eq!(state, json!({ "state": "ON", "color_mode": "color_temp", "brightness": 255, "color_temp": 6500 }));
        let disc: Value = serde_json::from_str(&g[&format!("homeassistant/light/{}/config", c.client_id)]).unwrap();
        assert_eq!(disc["command_topic"], json!(format!("{}/light/set", c.base)));
        drop(g);

        // a command: OFF -> the off frame; then ON with brightness and colour while the lamp is on -> select frame + brightness frame
        cl.publish(format!("{}/light/set", c.base), QoS::AtLeastOnce, false, r#"{"state":"OFF"}"#).unwrap();
        assert_eq!(sent.recv_timeout(Duration::from_secs(5)).unwrap(), vec![0x43, 0x3A]);
        cl.publish(format!("{}/light/set", c.base), QoS::AtLeastOnce, false, r#"{"brightness":128,"color_temp":4600}"#).unwrap();
        assert_eq!(sent.recv_timeout(Duration::from_secs(5)).unwrap(), vec![0xC3, 50]);
        assert_eq!(sent.recv_timeout(Duration::from_secs(5)).unwrap(), vec![0xC5, ha_to_brightness(128, 0x4C, 0xFE)]);
        cl.publish(format!("{}/lights/set", c.base), QoS::AtLeastOnce, false, "Back").unwrap();
        assert_eq!(sent.recv_timeout(Duration::from_secs(5)).unwrap()[0], 0x83);
        assert!(handle.snapshot().present);
    }
}
